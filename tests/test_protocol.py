import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from andrewsha_light.core.profiles import Scene, import_orp
from andrewsha_light.hardware.devices import (
    MSI,
    RAZER,
    KeyboardStream,
    apply_scene,
    case_reports,
    keyboard_reports,
)


class ProtocolTest(unittest.TestCase):
    def test_black_keyboard(self):
        frames = keyboard_reports(Scene.solid("#000000"))
        self.assertEqual(len(frames), 9)
        self.assertEqual([len(p) for p in frames], [91] * 9)
        self.assertEqual(frames[0][:14], bytes.fromhex("00 00 1f 00 00 00 4a 0f 03 00 00 00 00 16"))
        self.assertEqual(frames[0][-2:], b"\x50\x00")
        self.assertEqual(frames[-1][6:12], bytes.fromhex("0c 0f 02 00 00 08"))
        self.assertEqual(frames[-1][-2:], b"\x09\x00")

    def test_keys_and_sides(self):
        s = Scene.solid("#000000")
        s.colors["keys"][50] = "#11ff00"
        s.colors["left"][0] = "#00ff00"
        s.colors["right"][0] = "#123456"
        s.colors["right"][8] = "#ff0000"
        s.brightness["keyboard"] = 50
        frames = keyboard_reports(s)
        self.assertEqual(frames[2][26:29], b"\x09\x80\x00")
        self.assertEqual(frames[6][14:17], b"\x00\x80\x00")
        self.assertEqual(frames[6][41:44], b"\x80\x00\x00")
        self.assertEqual(frames[6][65:68], b"\x09\x1a\x2b")
        self.assertEqual(s.colors["right"][0], "#123456")
        self.assertEqual(frames[7][14:83], bytes(69))

    @patch("andrewsha_light.hardware.devices.Endpoint.locate", return_value=b"keyboard")
    @patch("andrewsha_light.hardware.devices.hid.device")
    def test_keyboard_stream_reuses_handle_and_closes_on_short_report(self, device, locate):
        stream = KeyboardStream()
        dev = device.return_value
        dev.send_feature_report.return_value = 91
        scene = Scene.solid("#776655")
        self.assertTrue(stream.frame(scene))
        self.assertFalse(stream.frame(scene))
        self.assertEqual(dev.send_feature_report.call_count, 9)
        scene.colors["keys"][50] = "#ffffff"
        self.assertTrue(stream.frame(scene))
        reports = keyboard_reports(scene)
        self.assertEqual(dev.send_feature_report.call_count, 11)
        self.assertEqual([c.args[0] for c in dev.send_feature_report.call_args_list[-2:]],
                         [reports[2], reports[-1]])
        locate.assert_called_once()
        dev.send_feature_report.return_value = 90
        scene.colors["left"][0] = "#ff0000"
        with self.assertRaises(OSError):
            stream.frame(scene)
        dev.close.assert_called_once()
        self.assertIsNone(stream.dev)
        dev.send_feature_report.return_value = 91
        dev.send_feature_report.reset_mock()
        stream.frame(scene)
        self.assertEqual(dev.send_feature_report.call_count, 9)
        stream.close()

    def test_msi(self):
        frames = case_reports(Scene.solid("#010203"))
        self.assertEqual([len(f) for f in frames], [727] * 4)
        self.assertEqual([f[6] for f in frames], [1, 24, 1, 1])
        self.assertEqual(frames[1][:7], bytes.fromhex("51 09 04 00 00 00 18"))
        self.assertEqual(frames[1][7:79], bytes([1, 2, 3]) * 24)
        self.assertFalse(any(frames[1][79:]))

    @patch("andrewsha_light.hardware.devices.hid.device")
    @patch("andrewsha_light.hardware.devices.hid.enumerate")
    def test_ambiguous_or_wrong_endpoint(self, enum, device):
        item = dict(product_string=RAZER.product, usage_page=1, usage=0, interface_number=3, path=b"x")
        for enum.return_value in ([], [item, item], [dict(item, interface_number=1)]):
            with self.assertRaises(OSError):
                apply_scene(RAZER, Scene.solid("#220011"))
        device.assert_not_called()

    def msi_device(self):
        def mocked(name, **kwargs):
            mock = patch("andrewsha_light.hardware.devices." + name, **kwargs)
            self.addCleanup(mock.stop)
            return mock.start()

        mocked("winreg.QueryValueEx", return_value=("MAG X870 TOMAHAWK WIFI (MS-7E51)", 1))
        mocked("winreg.OpenKey")
        mocked("sleep")
        mocked("hid.enumerate", return_value=[dict(product_string=MSI.product, usage_page=0xff00,
                                                  usage=1, interface_number=0, path=b"msi")])
        dev = mocked("hid.device").return_value
        dev.get_feature_report.return_value = (
            b"\x50" + bytes.fromhex("02 e6 e3 04 e6 e3 04 e6 e3 04 e6 e3 04 00 b5 1e") * 4
            + bytes(range(224)) + b"\0"
        )
        dev.send_feature_report.side_effect = len
        return dev

    def test_direct_restores_only_four_ports_then_skips_redundant_setup(self):
        dev = self.msi_device()
        original = dev.get_feature_report.return_value
        scene = Scene.solid("#001234").for_output({"argb1": 24, "argb2": 5, "argb3": 8})
        expected = b"\x50" + b"".join(
            b"\x09" + original[2:14] + bytes((3, 0x15, n)) for n in (24, 5, 8, 1)
        ) + original[65:]
        dev.get_feature_report.side_effect = [original, expected, expected]
        apply_scene(MSI, scene)
        apply_scene(MSI, scene)
        reports = [c.args[0] for c in dev.send_feature_report.call_args_list]
        self.assertEqual(reports, [expected] + case_reports(scene) * 2)
        self.assertEqual(dev.get_feature_report.call_count, 3)
        dev.get_feature_report.assert_called_with(0x50, 290)

    def test_msi_rejects_unknown_board_and_unsafe_setup(self):
        dev = self.msi_device()
        scene = Scene.solid("#123456")
        with (patch("andrewsha_light.hardware.devices.winreg.QueryValueEx", return_value=("Other", 1)),
              self.assertRaises(OSError)):
            apply_scene(MSI, scene)
        dev.open_path.assert_not_called()
        original = dev.get_feature_report.return_value
        for invalid in (original[:-1], b"\x51" + original[1:], original[:-1] + b"\x01", b"\x50" + bytes(289)):
            dev.get_feature_report.return_value = invalid
            with self.assertRaises(OSError):
                apply_scene(MSI, scene)
        dev.send_feature_report.assert_not_called()

    def test_msi_still_static_after_setup_is_an_error(self):
        dev = self.msi_device()
        with self.assertRaisesRegex(OSError, "не подтвердила"):
            apply_scene(MSI, Scene.solid("#123456"))
        dev.send_feature_report.assert_called_once()
        dev.close.assert_called_once()

    def test_short_write_aborts_and_closes(self):
        dev = self.msi_device()
        dev.send_feature_report.side_effect = None
        dev.send_feature_report.return_value = 1
        with self.assertRaises(OSError):
            apply_scene(MSI, Scene.solid("#111111"), check_direct=False)
        dev.get_feature_report.assert_not_called()
        dev.send_feature_report.assert_called_once()
        dev.close.assert_called_once()

    def test_bad_input(self):
        scene = Scene.solid("#000000")
        scene.colors["left"].pop()
        with self.assertRaises(ValueError):
            keyboard_reports(scene)
        with TemporaryDirectory() as folder:
            path = Path(folder) / "broken.orp"
            path.write_bytes(b"OPENRGB_PROFILE\0\x05\0\0\0" + bytes(32))
            with self.assertRaises(ValueError):
                import_orp(path)
