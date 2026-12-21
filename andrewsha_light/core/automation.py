"""Decisions made in the interactive session. The service never inspects windows."""

import re
from dataclasses import asdict, dataclass, field
from pathlib import Path, PureWindowsPath

from ..platforms import MAC, MAC_DEVICES
from .dota import DotaOptions
from .profiles import DEVICE_ZONES, JARGB, MAX_LEDS, ZONE_SIZES, Scene
from .storage import read_json, write_json

FPS_CHOICES = (5, 10, 15, 30, 60, 120)
DEFAULT_FPS = {"keyboard": 15, "case": 30, "memory": 15, "monitor": 60}
SESSION_DEFAULTS = {"lock": "off", "unlock": "restore"}
POWER_DEFAULTS = {"sleep": "off", "wake": "restore", "shutdown": "off"}


@dataclass
class OutputOptions:
    off_sleep: bool = True
    off_shutdown: bool = True
    restore: bool = True
    repeat_seconds: int = 5
    devices: dict[str, bool] = field(default_factory=lambda: dict.fromkeys(DEVICE_ZONES, True))
    fps: dict[str, int] = field(default_factory=DEFAULT_FPS.copy)

    @classmethod
    def from_saved(cls, **values):
        # Migrate the retired preset in settings, backups and boot snapshots only.
        if "keyboard_fps" in values:
            keyboard = values.pop("keyboard_fps")
            if type(keyboard) is int and keyboard == 90:
                keyboard = 60
            values.setdefault("fps", {**DEFAULT_FPS, "keyboard": keyboard})
        return cls(**values)

    def __post_init__(self):
        if isinstance(self.devices, dict) and self.devices.keys() == DEVICE_ZONES.keys() - {"monitor"}:
            self.devices = {**self.devices, "monitor": True}
        if (not isinstance(self.devices, dict) or self.devices.keys() != DEVICE_ZONES.keys()
                or not all(type(x) is bool for x in (self.off_sleep, self.off_shutdown,
                                                     self.restore, *self.devices.values()))
                or type(self.repeat_seconds) is not int or not 0 <= self.repeat_seconds <= 60
                or not isinstance(self.fps, dict) or self.fps.keys() != DEVICE_ZONES.keys()
                or any(type(rate) is not int or rate not in FPS_CHOICES for rate in self.fps.values())):
            raise ValueError("Некорректные параметры службы")
        if MAC:
            self.devices = {key: enabled and key in MAC_DEVICES for key, enabled in self.devices.items()}


def exe_name(value):
    if MAC:
        name = Path(value.strip().strip('"')).name.casefold()
        if not re.fullmatch(r'[^/:\x00-\x1f]+\.app', name):
            raise ValueError("Укажи имя приложения с расширением .app")
        return name
    name = PureWindowsPath(value.strip().strip('"')).name.casefold()
    if not re.fullmatch(r'[^<>:"/\\|?*\x00-\x1f]+\.exe', name):
        raise ValueError("Укажи имя файла программы с расширением .exe")
    return name


@dataclass
class Settings:
    default: str
    rules: dict[str, str] = field(default_factory=dict)
    automatic: bool = True
    enabled: bool = True
    start_hidden: bool = True
    close_to_tray: bool = True
    remember_window: bool = True
    live: bool = False
    delay_ms: int = 180
    lengths: dict[str, int] = field(default_factory=lambda: {z: ZONE_SIZES[z] for z in JARGB})
    output: OutputOptions = field(default_factory=OutputOptions)
    idle_enabled: bool = False
    idle_minutes: int = 10
    idle_screen: bool = False
    dota: DotaOptions = field(default_factory=DotaOptions)
    session: dict[str, str] = field(default_factory=SESSION_DEFAULTS.copy)
    # Only actions not representable by the original three service flags.
    power: dict[str, str] = field(default_factory=dict)

    def power_actions(self):
        flags = {"sleep": self.output.off_sleep, "wake": self.output.restore, "shutdown": self.output.off_shutdown}
        return {key: self.power.get(key, action if flags[key] else "keep")
                for key, action in POWER_DEFAULTS.items()}

    def set_power_actions(self, actions):
        self.output.off_sleep = actions["sleep"] != "keep"
        self.output.restore = actions["wake"] != "keep"
        self.output.off_shutdown = actions["shutdown"] != "keep"
        self.power = {key: action for key, action in actions.items()
                      if action not in ("keep", POWER_DEFAULTS[key])}

    def power_frames(self, scenes):
        """Send validated output copies, never profile names or the user's library."""
        if not self.enabled:
            return {}
        frames = {}
        for key, action in self.power.items():
            name = self.session_profile(action)
            scene = scenes[name] if name else Scene.solid("#000000")
            frames[key] = vars(scene.for_output(self.lengths))
        return frames

    def session_profile(self, action):
        if not self.enabled or action == "off":
            return None
        return self.default if action == "default" else action.removeprefix("profile:")

    def resolve(self, process):
        if not self.enabled:
            return None
        if self.automatic and process:
            return self.rules.get(process.casefold(), self.default)
        return self.default

    def save(self, path: Path):
        write_json(path, asdict(self))

    @classmethod
    def load(cls, path, scenes):
        obj = read_json(path) if path.exists() else {}
        return cls.parse(obj, scenes)

    @classmethod
    def parse(cls, obj, scenes):
        fallback = "main" if "main" in scenes else next(iter(scenes))
        data = {"default": fallback, **obj}
        settings = cls(output=OutputOptions.from_saved(**data.pop("output", {})),
                       dota=DotaOptions.parse(data.pop("dota", {}), scenes), **data)
        if settings.default not in scenes:
            settings.default = fallback
        if not isinstance(settings.session, dict) or not isinstance(settings.power, dict):
            raise ValueError("Некорректные настройки событий")
        # Prefix names so profiles called "off" or "default" remain selectable.
        valid = {"off", "keep", "default", *("profile:" + name for name in scenes)}

        def checked(values, defaults):
            result = {}
            for event, default in defaults.items():
                action = values.get(event)
                result[event] = action if isinstance(action, str) and action in valid | {default} else default
            return result

        settings.session = checked(settings.session, SESSION_DEFAULTS)
        settings.set_power_actions(checked(settings.power_actions(), POWER_DEFAULTS))
        # A portable backup may contain rules for the other operating system.
        foreign = ".exe" if MAC else ".app"
        settings.rules = {exe_name(k): v for k, v in settings.rules.items()
                          if v in scenes and not k.casefold().endswith(foreign)}
        if (not all(type(flag) is bool for flag in (settings.automatic, settings.enabled,
                    settings.start_hidden, settings.close_to_tray, settings.remember_window, settings.live,
                    settings.idle_enabled, settings.idle_screen))
                or type(settings.idle_minutes) is not int or not 1 <= settings.idle_minutes <= 1440
                or type(settings.delay_ms) is not int or not 0 <= settings.delay_ms <= 5000
                or not isinstance(settings.lengths, dict) or set(settings.lengths) != set(JARGB)
                or not all(type(n) is int and 1 <= n <= MAX_LEDS for n in settings.lengths.values())):
            raise ValueError("Некорректные настройки автоматизации")
        return settings
