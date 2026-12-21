"""Serialize scene changes, with independent device transfers in the Windows service."""

import json
import logging
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from dataclasses import asdict
from functools import partial
from pathlib import Path
from threading import Event, RLock
from time import perf_counter as monotonic
from time import sleep

from ..hardware.devices import MSI, RAZER, KeyboardStream, apply_scene
from ..platforms import MAC
from .automation import FPS_CHOICES, POWER_DEFAULTS, OutputOptions
from .effects import animate
from .profiles import DEVICE_ZONES, JARGB, Scene

OFF = Scene.solid("#000000")
OUTPUTS = {"keyboard": lambda s: apply_scene(RAZER, s)}
if not MAC:
    from ..hardware.memory import apply_memory
    from ..hardware.monitor import Monitor
    OUTPUTS.update(case=lambda s: apply_scene(MSI, s), memory=apply_memory)
# Animation ticks and pre-suspend blackout only need the color packets.
FRAME_OUTPUTS = OUTPUTS.copy()
if not MAC:
    FRAME_OUTPUTS["case"] = lambda s: apply_scene(MSI, s, check_direct=False)


def decode(data):
    scene = Scene(**data)
    scene.validate()
    return scene


def decode_power(data, base, *, saved=False):
    if not isinstance(data, dict) or not data.keys() <= POWER_DEFAULTS.keys():
        raise ValueError("Некорректный список событий питания")
    frames = {}
    for event, values in data.items():
        scene = Scene.from_saved(**values) if saved else decode(values)
        if any(len(scene.colors[z]) != len(base.colors[z]) for z in JARGB):
            raise ValueError("Длина лент профиля события отличается от основной")
        frames[event] = scene
    return frames


def final_frame(scene):
    # Software animations cannot run during sleep. Render once without opening a stream.
    for device in DEVICE_ZONES:
        if scene.animated(device):
            scene = animate(scene, device, 0)
            scene.effects = {**scene.effects, device: "static"}
    return scene


class Engine:
    def __init__(self, path: Path | None, outputs=None):
        self.path = path
        self.monitor = None if MAC else Monitor()
        self.keyboard = KeyboardStream()
        self.sent = {key: deque(maxlen=1250) for key in DEVICE_ZONES}
        self.test_devices = set()
        self.sample = None
        self.last_test = {}
        self.test_until = None
        self.test_fps = None
        self.outputs = outputs or OUTPUTS.copy()
        self.frame_outputs = outputs or {**FRAME_OUTPUTS, "keyboard": self.keyboard.frame}
        if self.monitor is not None and not outputs:
            self.outputs["monitor"] = self.monitor.apply
            self.frame_outputs["monitor"] = self.monitor.frame
        self.lock = RLock()
        self.wake = Event()
        self.workers = {}
        self.pending = {}
        self.sleeping = False
        self.stopping = False
        # The macOS process receives the initial profile from its own editor.
        snapshot = json.loads(path.read_text(encoding="utf-8")) if path else vars(Scene.solid("#000000"))
        self.options = OutputOptions.from_saved(**snapshot.pop("output", {}))
        power = snapshot.pop("power", {})
        self.scene = Scene.from_saved(**snapshot)
        self.power = decode_power(power, self.scene, saved=True)
        self.temporary = False
        self.epoch = monotonic()
        self.errors = {}
        self.connected = set()
        self.retry = {}
        self.next_frame = {}
        self.keyboard_events = deque(maxlen=1)
        self.keyboard_ready_at = None
        self.reapply_at = self.epoch if path else None
        self.second_pass = True

    def _sent_fps(self, device):
        if device not in self.next_frame:
            return None
        sent = self.sent[device]
        if len(sent) < 2 or sent[-1] - sent[0] < 0.5:
            return 0
        return round((len(sent) - 1) / (sent[-1] - sent[0]), 1)

    def _cancel_test(self):
        self.test_devices.clear()
        self.test_until = self.test_fps = self.sample = None

    def _test(self, target, fps, now):
        if type(fps) is not int or fps not in (0, *FPS_CHOICES):
            raise ValueError("Некорректная частота кадров")
        if target != "all" and target not in self.outputs:
            raise ValueError("Неизвестное устройство")
        selected = {d for d in self.outputs if self.options.devices[d] and target in ("all", d)}
        if fps and not selected:
            raise RuntimeError("Управление устройством отключено")
        self._drain(self.test_devices | (selected if fps else set()))
        previous = self.test_devices.copy()
        self._cancel_test()
        if fps:
            self.last_test.clear()
            self.test_devices = selected
            self.test_fps = fps
            lengths = {z: len(self.scene.colors[z]) for z in JARGB}
            self.sample = Scene.solid("#62eaff").for_output(lengths)
            self.sample.effects.update(dict.fromkeys(selected, "scanner"))
            self.sample.colors["logo"] = ["#" + self.scene.rgb("logo").hex()]
        changed = previous | self.test_devices
        self._write([d for d in DEVICE_ZONES if d in changed], now)
        if self.test_devices:
            # Exclude initial HID setup and the full first frame from the benchmark.
            start = monotonic()
            self.test_until = start + 10
            for d in self.test_devices:
                self.sent[d].clear()
                if d == "keyboard" and self.keyboard_ready_at is not None:
                    continue
                self.next_frame[d] = start + 1 / fps
        self.wake.set()
        return {"errors": {d: self.errors[d] for d in changed if d in self.errors}}

    def drop_test_device(self, device):
        self.test_devices.discard(device)
        if not self.test_devices:
            self._cancel_test()

    def keyboard_event(self, present):
        # Never block Windows' device callback on a HID transfer or the SMBus lock.
        if not self.sleeping and not self.stopping and "keyboard" in self.outputs and self.options.devices["keyboard"]:
            self.keyboard_events.append(present)
            self.wake.set()

    @property
    def keyboard_pending(self):
        # A notification can arrive during an IPC write, before the next scheduler tick.
        return bool(self.keyboard_events) or self.keyboard_ready_at is not None

    def _handle_keyboard_event(self, now):
        if not self.keyboard_events:
            return
        present = self.keyboard_events.pop()
        if not self.options.devices["keyboard"]:
            return
        self._drain(("keyboard",))
        self.keyboard.close()
        self.drop_test_device("keyboard")
        self.next_frame.pop("keyboard", None)
        self.retry.pop("keyboard", None)
        self.connected.discard("keyboard")
        if present:
            # Unlike error backoff, enumeration cannot be bypassed by an explicit write.
            self.keyboard_ready_at = now + 0.35
            self.errors.pop("keyboard", None)
            logging.info("BlackWidow connected; scheduling lighting restore")
        else:
            self.keyboard_ready_at = None
            self.errors["keyboard"] = "Клавиатура отключена"
            logging.info("BlackWidow disconnected")

    def _transfer(self, device, source, elapsed, streaming, final, animation, *, deadline=None):
        """Worker side: no scheduler lock or mutable control state needed to finish."""
        if device == "keyboard" and not animation:
            self.keyboard.close()
        frame = source if final else animate(source, device, elapsed)
        if device == "keyboard" and streaming:
            # Seed the row cache with the very first frame, including after KVM.
            send = self.frame_outputs[device]
        elif final and device in ("monitor", "keyboard"):
            # A built-in preset must exit before the blackout can take effect.
            # Use a one-shot keyboard write so no stream stays open during sleep.
            send = self.outputs[device]
        else:
            send = (self.frame_outputs if final or animation else self.outputs)[device]
        sent = send(frame)
        completed = monotonic()
        if deadline is not None:
            # Pace short waits on this output's worker. A coarse scheduler wait
            # while other devices are busy can otherwise miss the next frame.
            remaining = deadline - completed
            if 0 < remaining <= 0.034:
                sleep(remaining)
        return sent, completed

    def _complete(self, device, result, streaming):
        try:
            sent, completed = result()
        except Exception as e:
            self.drop_test_device(device)
            if device == "keyboard":
                self.keyboard.close()
            self.connected.discard(device)
            if device not in self.errors:
                logging.exception("Output unavailable: %s", device)
            self.errors[device] = str(e)[:180]
            self.next_frame.pop(device, None)
            delay = min(30, self.retry.get(device, (0, 0.5))[1] * 2)
            self.retry[device] = (monotonic() + delay, delay)
            return
        self.connected.add(device)
        if self.errors.pop(device, None):
            logging.info("%s recovered", device)
        self.retry.pop(device, None)
        if streaming:
            times = self.sent[device]
            if sent is not False:
                times.append(completed)
            if device not in self.test_devices:
                while times and completed - times[0] > 2:
                    times.popleft()

    def _drain(self, devices):
        # Only the scheduler changes state. Workers never wait for the scheduler.
        for device in tuple(devices):
            job = self.pending.pop(device, None)
            if job is not None:
                future, streaming = job
                self._complete(device, future.result, streaming)

    def _write(self, devices, now, *, final=None, animation=False, background=False):
        if not background:
            self._drain(devices)
        for device in devices:
            if device in self.pending or device not in self.outputs or not self.options.devices[device]:
                continue
            if device == "keyboard":
                # The notification may race the scheduler or an IPC request. Keep only
                # the current scene; the first eligible write consumes the KVM deadline.
                if self.keyboard_events or (self.keyboard_ready_at is not None and now < self.keyboard_ready_at):
                    continue
                self.keyboard_ready_at = None
            testing = device in self.test_devices
            if not animation and not testing:
                self.sent[device].clear()
            source = final if final is not None else (self.sample if testing else self.scene)
            streaming = final is None and source.animated(device)
            if streaming:
                period = 1 / (self.test_fps if testing else self.options.fps[device])
                # Compensate small wake-up delays, never catch up with a burst.
                due = self.next_frame.get(device, now)
                start = due if animation and 0 <= now - due < period / 2 else now
                self.next_frame[device] = start + period
            else:
                self.next_frame.pop(device, None)
            transfer = partial(self._transfer, device, source, now - self.epoch, streaming, final is not None, animation)
            if not self.workers:
                self._complete(device, transfer, streaming)
                continue
            deadline = self.next_frame.get(device) if animation else None
            future = self.workers[device].submit(transfer, deadline=deadline)
            self.pending[device] = future, streaming
            if background:
                future.add_done_callback(lambda _: self.wake.set())
        if not background:
            self._drain(devices)

    def request(self, msg):
        with self.lock:
            if msg == {"op": "status"}:
                rates = {d: self._sent_fps(d) for d in self.outputs}
                return {"errors": self.errors.copy(), "sleeping": self.sleeping,
                        "keyboard_pending": self.keyboard_pending,
                        "sent_fps": rates, "test_devices": sorted(self.test_devices),
                        "test_fps": self.test_fps, "last_test": self.last_test.copy(),
                        "keyboard_sent_fps": rates.get("keyboard"),
                        "keyboard_test_fps": self.test_fps if "keyboard" in self.test_devices else None,
                        "connected": sorted(self.connected), "output": asdict(self.options)}
            if self.sleeping or self.stopping:
                raise RuntimeError("Служба приостанавливает работу")
            self._handle_keyboard_event(monotonic())
            if msg.get("op") == "device" and msg.keys() == {"op", "device", "test_fps"}:
                return self._test(msg["device"], msg["test_fps"], monotonic())
            scene = decode(msg["scene"])
            if "power" in msg and (msg["op"] != "profile" or "base" not in msg):
                raise ValueError("Профили событий требуют основного профиля")
            if "temporary" in msg and type(msg["temporary"]) is not bool:
                raise ValueError("Некорректный признак временной сцены")
            if msg["op"] == "profile":
                self._drain(self.pending)
                now = monotonic()
                # Only the base profile survives a reboot. A focused game is transient.
                if "base" in msg:
                    base = decode(msg["base"])
                    options = OutputOptions(**msg["output"]) if "output" in msg else self.options
                    power = decode_power(msg.get("power", {}), base)
                    if self.path is not None:
                        tmp = self.path.with_suffix(".tmp")
                        snapshot = {**vars(base), "output": asdict(options)}
                        if power:
                            snapshot["power"] = {key: vars(frame) for key, frame in power.items()}
                        tmp.write_text(json.dumps(snapshot), encoding="utf-8")
                        tmp.replace(self.path)
                    elif self.second_pass:
                        self.second_pass = False
                        self.reapply_at = now + options.repeat_seconds if options.repeat_seconds else None
                    self.options = options
                    self.power = power
                    if not options.devices["keyboard"]:
                        self.keyboard_events.clear()
                        self.keyboard_ready_at = None
                    if self.monitor is not None and not options.devices["monitor"]:
                        self.monitor.close()
                    for device, enabled in options.devices.items():
                        if not enabled:
                            self.connected.discard(device)
                            self.errors.pop(device, None)
                            self.retry.pop(device, None)
                            self.next_frame.pop(device, None)
                    if not options.repeat_seconds:
                        self.reapply_at = None
                self.scene = scene
                self.temporary = msg.get("temporary", False)
                self._cancel_test()
                self.epoch = now
                devices = tuple(DEVICE_ZONES)
            elif msg["op"] == "device":
                device = msg["device"]
                if device not in self.outputs or not self.options.devices[device]:
                    raise RuntimeError("Управление устройством отключено")
                self._drain((device,))
                if "temporary" in msg:
                    self.temporary = msg["temporary"]
                now = monotonic()
                self.drop_test_device(device)
                # Other devices may still be reading the previous scene.
                self.scene = Scene(self.scene.colors.copy(), self.scene.brightness.copy(),
                                   self.scene.effects.copy(), self.scene.masks.copy(), self.scene.gradients.copy())
                for zone in DEVICE_ZONES[device]:
                    self.scene.colors[zone] = scene.colors[zone]
                self.scene.brightness[device] = scene.brightness[device]
                self.scene.effects[device] = scene.effects[device]
                for current, incoming in ((self.scene.masks, scene.masks), (self.scene.gradients, scene.gradients)):
                    if device in incoming:
                        current[device] = incoming[device]
                    else:
                        current.pop(device, None)
                devices = (device,)
            else:
                raise ValueError("Неизвестная команда")
            if not self.options.devices["keyboard"]:
                self.keyboard.close()
            self._write(devices, now)
            self.wake.set()
            reply = {"errors": {d: self.errors[d] for d in devices if d in self.errors}}
            if "keyboard" in devices and self.keyboard_pending:
                reply["keyboard_pending"] = True
            if "power" in msg:
                reply["power_ready"] = True
            return reply

    def suspend(self, shutdown=False):
        with self.lock:
            self.sleeping = True
            self.stopping |= shutdown
            self.wake.set()
            self._handle_keyboard_event(monotonic())
            self._drain(self.pending)
            self.next_frame.clear()
            self._cancel_test()
            self.keyboard.close()
            if self.monitor is not None:
                self.monitor.close()
            self.keyboard_events.clear()
            self.retry.clear()
            self.reapply_at = None
            if not (self.options.off_shutdown if shutdown else self.options.off_sleep):
                return
            event = "shutdown" if shutdown else "sleep"
            frame = self.power.get(event)
            if frame is None:
                frame = OFF.for_output({z: len(self.scene.colors[z]) for z in JARGB})
            self._write(DEVICE_ZONES, monotonic(), final=final_frame(frame))
            logging.info("Power event: %s; errors=%s", event, list(self.errors))

    def resume(self, *, critical=False):
        with self.lock:
            # Windows can send two resume notifications for the same suspend.
            # Critical resume may arrive without any preceding suspend notice.
            if self.stopping or not (self.sleeping or critical):
                return
            self.sleeping = False
            self.retry.clear()
            if self.options.restore and "wake" in self.power and not self.temporary:
                self.scene = self.power["wake"]
                self.epoch = monotonic()
            self.reapply_at = monotonic() if self.options.restore else None
            self.second_pass = True
            self.wake.set()

    def tick(self):
        """Process due work on the owning thread and return seconds until the next deadline."""
        if self.sleeping or self.stopping:
            return None
        self._drain(d for d, (future, _) in self.pending.items() if future.done())
        now = monotonic()
        self._handle_keyboard_event(now)
        if self.test_until is not None and now >= self.test_until:
            self._drain(self.test_devices)
            self.last_test = {d: self._sent_fps(d) for d in self.test_devices}
            self._test("all", 0, now)
        if self.reapply_at is not None and now >= self.reapply_at:
            self._write(DEVICE_ZONES, now)
            delay = self.options.repeat_seconds
            self.reapply_at = now + delay if self.second_pass and delay else None
            self.second_pass = False
            logging.info("Restore complete; errors=%s", list(self.errors))
        if self.keyboard_ready_at is not None and now >= self.keyboard_ready_at:
            self._write(("keyboard",), now, background=True)
        self._write([d for d, (t, _) in self.retry.items() if now >= t], now, background=True)
        self._write([d for d, t in self.next_frame.items() if now >= t], now,
                    animation=True, background=True)
        deadlines = [t for d, (t, _) in self.retry.items() if d not in self.pending]
        deadlines.extend(t for d, t in self.next_frame.items() if d not in self.pending)
        if self.keyboard_ready_at is not None:
            deadlines.append(self.keyboard_ready_at)
        if self.test_until is not None:
            deadlines.append(self.test_until)
        if self.reapply_at is not None:
            deadlines.append(self.reapply_at)
        if deadlines:
            return max(0.0002, min(deadlines) - monotonic())
        return None

    def run(self):
        # Only the Windows service runs this loop. MacController owns USB and calls tick directly.
        with ExitStack() as stack:
            with self.lock:
                self.workers = {d: stack.enter_context(ThreadPoolExecutor(1, thread_name_prefix=d))
                                for d in self.outputs}
            try:
                self._loop()
            finally:
                with self.lock:
                    self._drain(self.pending)
                    self.workers.clear()
                    self.keyboard.close()
                    if self.monitor is not None:
                        self.monitor.close()

    def _loop(self):
        while True:
            with self.lock:
                if self.stopping:
                    return
                self.wake.clear()
                timeout = self.tick()
                precise = bool(self.next_frame) and not self.pending
            # Short frame waits need sub-millisecond precision on Windows.
            if precise and timeout is not None and timeout <= 0.034:
                sleep(timeout)
            else:
                self.wake.wait(timeout)
