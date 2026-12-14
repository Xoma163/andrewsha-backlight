"""BlackWidow V4 key geometry in key units, shared by the editor and the service."""

ROWS = (
    "_ M6 Esc _ F1 F2 F3 F4 F5 F6 F7 F8 F9 F10 F11 F12 Prt Scr Pause Prev Play Next Mute",
    "_ M5 ` 1 2 3 4 5 6 7 8 9 0 - = Back Ins Home PgUp Num / * −",
    "_ M4 Tab Q W E R T Y U I O P [ ] \\ Del End PgDn 7 8 9 +",
    "_ M3 Caps A S D F G H J K L ; ' _ Enter _ _ _ 4 5 6 _",
    "_ M2 Shift _ Z X C V B N M , . / _ Shift _ ↑ _ 1 2 3 Enter",
    "_ M1 Ctrl Win Alt _ _ _ Space _ _ _ Alt Fn Menu Ctrl ← ↓ → _ 0 . _",
)
LABELS = {r * 23 + c: text for r, row in enumerate(ROWS)
          for c, text in enumerate(row.split()) if text != "_"}
WIDTHS = {
    (1, 15): 2, (2, 2): 1.5, (2, 15): 1.5, (3, 2): 1.75, (3, 15): 2.25,
    (4, 2): 2.25, (4, 15): 2.75, (5, 8): 6.25, (5, 20): 2,
}


def _key_rects():
    for row in range(6):
        x = 0.0
        for col in range(1, 23):
            key = row * 23 + col
            if key not in LABELS:
                continue
            if col == 2:
                x = 1.3
            if row == 0 and col in (4, 8, 12):
                x += 0.67
            if 16 <= col <= 18:
                x = 16.65 + col - 16
            if col >= 19:
                x = 20 + col - 19
                if row == 5 and col == 20:
                    x = 20
            w = WIDTHS.get((row, col), 1.25 if row == 5 and 2 <= col <= 15 else 1)
            h = 2 if col == 22 and row in (2, 4) else 1
            y = row + (0.3 if row else 0)
            yield key, (x, y, w, h)
            x += w


KEY_RECTS = dict(_key_rects())
