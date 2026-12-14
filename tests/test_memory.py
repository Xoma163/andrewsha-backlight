import unittest
from unittest.mock import Mock, patch

from andrewsha_light.core.profiles import Scene
from andrewsha_light.hardware.memory import MODEL, _Bus, _process


class MemoryTest(unittest.TestCase):
    def test_probe_never_sends_colors(self):
        bus = Mock()
        bus.identify.return_value = (MODEL, 8)
        self.assertEqual(_process(bus, None), {0x71: (MODEL, 8), 0x73: (MODEL, 8)})
        bus.show.assert_not_called()

    def test_mismatch_on_second_module_aborts_both(self):
        bus = Mock()
        bus.identify.side_effect = [(MODEL, 8), (MODEL, 7)]
        with self.assertRaises(RuntimeError):
            _process(bus, Scene.solid("#112233"))
        bus.show.assert_not_called()

    def test_wrong_signature_stops_before_register_selection(self):
        bus = _Bus(None)
        with patch.object(bus, "_transfer", return_value=42) as transfer:
            with self.assertRaises(RuntimeError):
                bus.identify(0x71)
            transfer.assert_called_once_with(0x71, 1, 0xA0, 2)

    def test_only_direct_lighting_data_and_rbg(self):
        bus = _Bus(None)
        with patch.object(bus, "call", return_value=b"") as call:
            bus.show(0x73, b"\x11\x22\x33" * 8)
        messages = [entry.args[1] for entry in call.call_args_list]
        self.assertEqual([m[:5] for m in messages[:5]], [
            (0x73, 0, 0, 3, 0x2080), (0x73, 0, 1, 2, 1),
            (0x73, 0, 0, 3, 0xa080), (0x73, 0, 1, 2, 1),
            (0x73, 0, 0, 3, 0x81),
        ])
        self.assertEqual(len(messages), 6)
        self.assertEqual(messages[-1][:4], (0x73, 0, 3, 5))
        payload = b"".join(x.to_bytes(8, "little") for x in messages[-1][4:])
        self.assertEqual(payload, b"\x18" + b"\x11\x33\x22" * 8 + bytes(15))

    def test_unexpected_address_blocked(self):
        with self.assertRaises(ValueError):
            _Bus(None).identify(0x50)
