import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

from andrewsha_light.core.automation import Settings
from andrewsha_light.core.engine import Engine, animate
from andrewsha_light.core.profiles import DEVICE_ZONES, Scene, parse_profiles
from andrewsha_light.hardware.monitor import FI32Q, Monitor


class MonitorTest(unittest.TestCase):
    def setUp(self):
        def mocked(name, **kwargs):
            mock = patch("andrewsha_light.hardware.monitor." + name, **kwargs)
            self.addCleanup(mock.stop)
            return mock.start()

        self.check = mocked("_check_model")
        mocked("sleep")
        item = dict(path=b"fi32q", interface_number=0, usage_page=0xff89, usage=0xcc,
                    product_string=FI32Q.product, manufacturer_string=FI32Q.manufacturer)
        self.enum = mocked("hid.enumerate", return_value=[dict(item, usage=16), item])
        self.dev = mocked("hid.device").return_value
        self.dev.send_feature_report.side_effect = len
        self.info = bytes.fromhex("cc03000200000001") + bytes(40) + bytes.fromhex("00010200") + bytes(12)
        self.dev.get_feature_report.return_value = self.info
        self.monitor = Monitor()
        self.scene = Scene.solid("#123456")
        self.scene.colors["logo"] = ["#ff0000"]

    def packets(self):
        reports = [c.args[0] for c in self.dev.send_feature_report.call_args_list]
        self.assertTrue(all(len(p) == 64 and p[0] == 0xcc for p in reports))
        return reports

    def test_rejects_wrong_model_extra_hid_or_bad_info(self):
        self.check.side_effect = OSError
        with self.assertRaises(OSError):
            self.monitor.apply(self.scene)
        self.check.side_effect = None
        self.enum.return_value.append(self.enum.return_value[1])
        with self.assertRaises(OSError):
            self.monitor.apply(self.scene)
        self.dev.open_path.assert_not_called()
        self.enum.return_value.pop()
        for data in (self.info[:-1], bytes(64), self.info[:48] + bytes(16)):
            self.dev.get_feature_report.return_value = data
            with self.assertRaises(OSError):
                self.monitor.apply(self.scene)
        self.assertEqual(self.packets(), [b"\xcc\x60" + bytes(62)] * 3)
        self.assertEqual(self.dev.close.call_count, 3)

    def test_static_and_builtin_presets_preserve_logo(self):
        self.scene.brightness["monitor"] = 50
        for effect, mode, timing in (("static", 1, "000000000000"), ("rainbow", 9, "900190011000"),
                                     ("cycle", 4, "4c0484030000")):
            self.scene.effects["monitor"] = effect
            self.monitor.apply(self.scene)
            _, enter, logo, rear, apply = self.packets()[-5:]
            self.assertEqual(enter[:3], b"\xcc\x32\0")
            self.assertEqual(logo[:3], b"\xcc\x20\x01")
            self.assertEqual(logo[11:18], bytes.fromhex("01 64 00 00 00 80 00"))
            self.assertEqual(rear[:3], b"\xcc\x21\x02")
            self.assertEqual(rear[11], mode)
            self.assertEqual(rear[12], 100 if mode == 1 else 50)
            self.assertEqual(rear[14:17], bytes.fromhex("2b1a09") if mode == 1 else bytes(3))
            self.assertEqual(rear[22:28], bytes.fromhex(timing))
            self.assertEqual(rear[30], 0 if mode == 1 else 7)
            self.assertEqual(apply[:3], b"\xcc\x28\x03")
        self.scene.brightness["monitor"] = 0
        self.monitor.apply(self.scene)
        for p in self.packets()[-3:-1]:
            self.assertEqual(p[11], 1)
            self.assertEqual(p[14:17], bytes(3))

    def test_partial_presets_use_addressed_frames_and_leave_other_leds_static(self):
        self.scene.masks["monitor"] = {"rear": [0, 45]}
        for effect in ("cycle", "rainbow"):
            self.scene.effects["monitor"] = effect
            first = animate(self.scene, "monitor", 0)
            self.monitor.apply(first)
            self.assertEqual([p[1] for p in self.packets()[-3:]], [0x58] * 3)
            second = animate(self.scene, "monitor", 2)
            self.monitor.frame(second)
            data = b"".join(p[5:5+p[4]] for p in self.packets()[-3:])
            self.assertEqual(data[3:-3], bytes.fromhex("563412" * 44))
            self.assertNotEqual(first.colors["rear"][0], second.colors["rear"][0])
            self.assertEqual(data[:3] == data[-3:], effect == "cycle")
            self.assertEqual(second.rgb("logo"), self.scene.rgb("logo"))

    def test_one_addressed_drawing_and_streaming_error(self):
        self.scene.colors["rear"][45] = "#aabbcc"
        self.monitor.apply(self.scene)
        frames = self.packets()
        self.assertEqual([p[1] for p in frames], [0x60, 0x32, 0x20, 0x28, 0x58, 0x58, 0x58])
        self.assertEqual((frames[1][2], frames[3][2]), (1, 1))
        self.assertEqual([(int.from_bytes(p[2:4], "little"), p[4]) for p in frames[-3:]],
                         [(0, 57), (57, 57), (114, 24)])
        self.assertEqual(b"".join(p[5:5+p[4]] for p in frames[-3:]), bytes.fromhex("563412"*45 + "ccbbaa"))
        self.dev.close.assert_called_once()
        self.scene.effects["monitor"] = "gradient"
        self.monitor.apply(self.scene)
        self.dev.send_feature_report.reset_mock()
        self.monitor.frame(animate(self.scene, "monitor", 2))
        self.assertEqual([p[1] for p in self.packets()], [0x58] * 3)
        self.dev.send_feature_report.side_effect = [63]
        with self.assertRaises(OSError):
            self.monitor.frame(self.scene)
        self.assertIsNone(self.monitor.dev)

    def test_legacy_files_and_animation_scheduling(self):
        old = Scene.solid("#000000")
        old.colors["left"][0] = "#abc123"
        del old.colors["logo"], old.colors["rear"], old.effects["monitor"], old.brightness["monitor"]
        options = {"devices": {"keyboard": True, "case": False, "memory": True}}
        scenes = parse_profiles({"version": 2, "scenes": {"test": vars(old)}})
        settings = Settings.parse({"output": options}, scenes)
        with TemporaryDirectory() as folder:
            boot = Path(folder) / "boot.json"
            boot.write_text(json.dumps({**vars(old), "output": options}))
            outputs = {key: Mock() for key in DEVICE_ZONES}
            engine = Engine(boot, outputs)
            self.assertEqual(engine.scene, scenes["test"])
            self.assertEqual(engine.scene.colors["rear"], ["#abc123"] * 46)
            self.assertEqual(engine.options, settings.output)
            self.assertFalse(engine.options.devices["case"])
            for effect in ("gradient", "meteor", "double_meteor", "stars", "rain", "breath", "cycle", "rainbow"):
                self.scene.effects["monitor"] = effect
                engine.request({"op": "device", "device": "monitor", "scene": vars(self.scene)})
                self.assertEqual("monitor" in engine.next_frame, effect not in ("cycle", "rainbow"))
                frame = outputs["monitor"].call_args.args[0]
                self.assertEqual(frame.colors["logo"], ["#ff0000"])
                self.assertEqual(self.scene.colors["rear"], ["#123456"] * 46)
            outputs["keyboard"].assert_not_called()
            engine.suspend()
            outputs["monitor"].assert_called_with(Scene.solid("#000000"))
            self.scene.effects["keyboard"] = "rainbow"
            with self.assertRaises(ValueError):
                self.scene.validate()
