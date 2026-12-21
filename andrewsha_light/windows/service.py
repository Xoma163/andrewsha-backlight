"""Windows SCM entry point. No Qt dependencies and no interactive desktop access."""

import json
import logging
import sys
from dataclasses import asdict
from logging.handlers import RotatingFileHandler
from pathlib import Path
from threading import Thread

import servicemanager
import win32con
import win32gui
import win32gui_struct
import win32service as scm
import win32serviceutil

from andrewsha_light import CONTROLLER_DESCRIPTION, CONTROLLER_TITLE
from andrewsha_light.core.automation import OutputOptions, Settings
from andrewsha_light.core.engine import Engine
from andrewsha_light.core.profiles import DEVICE_ZONES, Scene
from andrewsha_light.core.storage import load_profiles
from andrewsha_light.hardware.devices import RAZER
from andrewsha_light.platforms import package_data_dir
from andrewsha_light.windows.ipc import create_pipe, serve

GUID_DEVINTERFACE_HID = "{4D1E55B2-F16F-11CF-88CB-001111000030}"
KEYBOARD_INTERFACE = f"VID_{RAZER.vid:04X}&PID_{RAZER.pid:04X}&MI_{RAZER.interface:02X}"


class LightingService(win32serviceutil.ServiceFramework):
    _svc_name_ = "AndrewshaLight"
    _svc_display_name_ = CONTROLLER_TITLE
    _svc_description_ = CONTROLLER_DESCRIPTION

    def __init__(self, args):
        super().__init__(args)
        root = Path(sys.executable).parent
        logging.basicConfig(
            handlers=[RotatingFileHandler(root / "service.log", maxBytes=250000, backupCount=2, encoding="utf-8")],
            level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s",
        )
        self.engine = Engine(root / "boot.json")
        self.pipe = create_pipe((root / "owner.txt").read_text(encoding="ascii").strip())

    def GetAcceptedControls(self):
        return super().GetAcceptedControls() | scm.SERVICE_ACCEPT_POWEREVENT | scm.SERVICE_ACCEPT_PRESHUTDOWN

    def SvcStop(self):
        self.ReportServiceStatus(scm.SERVICE_STOP_PENDING, waitHint=2000)
        with self.engine.lock:
            self.engine.stopping = True
            self.engine.wake.set()

    def SvcOtherEx(self, control, event_type, data):
        if control == scm.SERVICE_CONTROL_PRESHUTDOWN:
            self.ReportServiceStatus(scm.SERVICE_STOP_PENDING, waitHint=2000)
            self.engine.suspend(shutdown=True)
        elif control == scm.SERVICE_CONTROL_DEVICEEVENT:
            if event_type in (win32con.DBT_DEVICEARRIVAL, win32con.DBT_DEVICEREMOVECOMPLETE) and data:
                info = win32gui_struct.UnpackDEV_BROADCAST(data)
                # BlackWidow exposes multiple HID collections. Only MI_03 carries lighting.
                if info.devicetype == win32con.DBT_DEVTYP_DEVICEINTERFACE:
                    hardware_id = info.name.partition("#")[2].partition("#")[0].upper()
                    if hardware_id == KEYBOARD_INTERFACE or hardware_id.startswith(KEYBOARD_INTERFACE + "&"):
                        self.engine.keyboard_event(event_type == win32con.DBT_DEVICEARRIVAL)
        elif control == scm.SERVICE_CONTROL_POWEREVENT:
            if event_type == win32con.PBT_APMSUSPEND:
                self.engine.suspend()
            elif event_type in (win32con.PBT_APMRESUMEAUTOMATIC, win32con.PBT_APMRESUMESUSPEND,
                                win32con.PBT_APMRESUMECRITICAL):
                self.engine.resume(critical=event_type == win32con.PBT_APMRESUMECRITICAL)
        return 0

    def SvcDoRun(self):
        interface = win32gui_struct.PackDEV_BROADCAST_DEVICEINTERFACE(GUID_DEVINTERFACE_HID)
        notification = win32gui.RegisterDeviceNotification(
            self.ssh, interface, win32con.DEVICE_NOTIFY_SERVICE_HANDLE
        )
        try:
            logging.info("Listening for BlackWidow HID changes")
            Thread(target=serve, args=(self.pipe, self.engine), daemon=True).start()
            self.engine.run()
        finally:
            win32gui.UnregisterDeviceNotification(notification)


def prepare_boot(folder, path):
    """Installer only: read the owner's profile before SCM starts the service."""
    scenes = load_profiles(folder / "profiles")
    if scenes:
        policy = Settings.load(folder / "automation.json", scenes)
        base = scenes[policy.default] if policy.enabled else Scene.solid("#000000")
        scene = base.for_output(policy.lengths)
        output = policy.output
    else:
        # The first editor launch will supply imported or built-in profiles.
        scene = Scene.solid("#000000")
        output = OutputOptions(devices=dict.fromkeys(DEVICE_ZONES, False))
    scene.validate()
    tmp = path.with_suffix(".tmp")
    snapshot = {**vars(scene), "output": asdict(output)}
    if scenes and (frames := policy.power_frames(scenes)):
        snapshot["power"] = frames
    tmp.write_text(json.dumps(snapshot), encoding="utf-8")
    tmp.replace(path)


def prepare_install(package):
    root = Path(sys.executable).parent
    if (not getattr(sys, "frozen", False) or not (root / "owner.txt").is_file()
            or (root / "boot.json").exists()):
        raise RuntimeError("Подготовка доступна только при новой установке службы.")
    prepare_boot(package_data_dir(package), root / "boot.json")
    manager = scm.OpenSCManager(None, None, scm.SC_MANAGER_CONNECT)
    try:
        service = scm.OpenService(manager, LightingService._svc_name_, scm.SERVICE_CHANGE_CONFIG)
        try:
            scm.ChangeServiceConfig2(service, scm.SERVICE_CONFIG_PRESHUTDOWN_INFO, 2000)
        finally:
            scm.CloseServiceHandle(service)
    finally:
        scm.CloseServiceHandle(manager)


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "--prepare-install":
        prepare_install(Path(sys.argv[2]))
    elif sys.argv[1:] == ["--service"]:
        # Only the registered service starts the dispatcher. A double-click does nothing.
        servicemanager.Initialize()
        servicemanager.PrepareToHostSingle(LightingService)
        servicemanager.StartServiceCtrlDispatcher()
