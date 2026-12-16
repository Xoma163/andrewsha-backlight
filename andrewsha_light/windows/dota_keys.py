"""Translate native Windows scan codes to physical BlackWidow keys, independent of language."""

SCAN_CODES = {
    **dict(enumerate("1234567890-=", 0x02)),
    **dict(enumerate("QWERTYUIOP[]", 0x10)),
    **dict(enumerate("ASDFGHJKL;'`", 0x1E)),
    **dict(enumerate("ZXCVBNM,./", 0x2C)),
    **{0x3B + i: f"F{i + 1}" for i in range(10)},
    0x0E: "Back", 0x0F: "Tab", 0x1C: "Enter", 0x1D: "Ctrl", 0x2A: "Shift", 0x2B: "\\",
    0x36: "RShift", 0x37: "*", 0x38: "Alt", 0x39: "Space", 0x3A: "Caps",
    0x45: "Pause", 0x46: "Scr", 0x47: "Num7", 0x48: "Num8", 0x49: "Num9", 0x4A: "−",
    0x4B: "Num4", 0x4C: "Num5", 0x4D: "Num6", 0x4E: "+", 0x4F: "Num1", 0x50: "Num2",
    0x51: "Num3", 0x52: "Num0", 0x53: "Num.", 0x57: "F11", 0x58: "F12",
    0xE010: "Prev", 0xE019: "Next", 0xE01C: "NumEnter", 0xE01D: "RCtrl", 0xE020: "Mute",
    0xE022: "Play", 0xE035: "Num/", 0xE037: "Prt", 0xE038: "RAlt", 0xE045: "Num",
    0xE047: "Home", 0xE048: "↑", 0xE049: "PgUp", 0xE04B: "←", 0xE04D: "→",
    0xE04F: "End", 0xE050: "↓", 0xE051: "PgDn", 0xE052: "Ins", 0xE053: "Del",
    0xE05B: "Win", 0xE05D: "Menu",
}
