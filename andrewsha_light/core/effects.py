"""Time-based RGB frames shared by the Windows service and the editor preview."""

from math import cos, hypot, sin, tau

from .keymap import KEY_RECTS
from .profiles import DEFAULT_PALETTE, DEFAULT_TRANSITION_MS, DEVICE_ZONES, JARGB, MONITOR_PRESETS, Scene

KEY_POINTS = {i: ((x + w / 2) / 24, (y + h / 2) / 6.3)
              for i, (x, y, w, h) in KEY_RECTS.items()}
PALETTES = {
    "aurora": ((18, 9, 72), (120, 35, 232), (15, 92, 205), (0, 220, 166), (135, 255, 196)),
    "fire": ((46, 0, 0), (162, 6, 0), (255, 48, 0), (255, 131, 5), (255, 230, 97)),
}
SPECTRUM = ((255, 0, 0), (255, 255, 0), (0, 255, 0), (0, 255, 255),
            (0, 0, 255), (255, 0, 255), (255, 0, 0))


def _gradient(palette, value):
    position = min(1, max(0, value)) * (len(palette) - 1)
    i = min(int(position), len(palette) - 2)
    mix = position - i
    channels = zip(palette[i], palette[i + 1], strict=True)
    return "#" + bytes(round(a + mix * (b - a)) for a, b in channels).hex()


def gradient_color(colors, transition_ms, elapsed, phase=0):
    """The last stop fades back into the first. Phase is a fraction of a full loop."""
    position = (elapsed * 1000 / transition_ms + phase * len(colors)) % len(colors)
    step = int(position)
    index = step % len(colors)
    blend = 0.5 - 0.5 * cos((position - step) * tau / 2)
    pair = (bytes.fromhex(colors[index][1:]), bytes.fromhex(colors[(index + 1) % len(colors)][1:]))
    return _gradient(pair, blend)


def wave_vector(angle, stops):
    """Project normalized LED coordinates in physical key units, clockwise from right."""
    radians = angle * tau / 360
    dx, dy = 24 * cos(radians), 6.3 * sin(radians)
    # Leave at least two keys per color even for a vertical wave with many stops.
    period = max(abs(dx) + abs(dy) + 1, 2 * stops)
    return dx / period, dy / period


def wave_phase(zone, index, count, vector):
    x, y = _point(zone, index, count)
    if zone in JARGB or zone == "jaf":
        y = (DEVICE_ZONES["case"].index(zone) + 0.5) / 4
    elif zone == "rear":
        y = 1 - x  # Bottom to top on both mirrored strips.
    # Subtract distance so that later frames move in the chosen direction.
    return (0.5 - x) * vector[0] + (0.5 - y) * vector[1]


def _point(zone, index, count):
    if zone == "keys":
        return KEY_POINTS[index]
    pos = index / (count - 1) if count > 1 else 0.5
    if zone in ("left", "right"):
        return (0 if zone == "left" else 1), pos
    # Treat the two DIMMs as parallel strips. FI32Q numbers run bottom to top.
    if zone == "ram71":
        return pos, 0.3
    if zone == "ram73":
        return pos, 0.7
    return pos, 0.5


def _pixel(effect, color, zone, i, count, t):
    phase = t / 4
    pos = i / count
    if effect == "breath":
        level = 0.6 + 0.4 * cos(tau * phase)
    elif effect in MONITOR_PRESETS:
        # A hardware preset cannot leave individual rear LEDs untouched.
        return _gradient(SPECTRUM, (t / 10 - (pos if effect == "rainbow" else 0)) % 1)
    elif effect in ("meteor", "double_meteor"):
        distance = (phase - pos) % (0.5 if effect == "double_meteor" else 1)
        level = max(0, 1 - 4 * distance) ** 2
    elif effect == "stars":
        level = (0.5 + 0.5 * cos(tau * (phase * (1 + i % 3) - i * 0.618))) ** 6
    elif effect == "rain":
        # Downward trails with staggered heads and a rotating palette.
        trail = (pos * 5 + phase * 2) % 1
        level = max(0, 1 - trail * 1.7) ** 2
        color = ("#ff526a", "#ffa832", "#59ffc5", "#349fff", "#bb65ff")[int(pos * 5 + phase * 2) % 5]
    else:
        if zone == "keys" and i not in KEY_POINTS:
            return color  # Empty slots in the HID matrix.
        x, y = _point(zone, i, count)
        if effect == "scanner":
            head = 0.5 - 0.5 * cos(tau * phase)
            level = 0.08 + 0.92 * max(0, 1 - abs(x - head) / 0.24) ** 2
        elif effect == "ripples":
            radius = hypot(2 * x - 1, (2 * y - 1) * 0.26)
            level = 0.12 + 0.88 * (0.5 + 0.5 * cos(tau * (t / 2.8 - radius))) ** 2
        else:
            return _palette_pixel(effect, x, y, t)
    return "#" + bytes(round(v * level) for v in bytes.fromhex(color[1:])).hex()


def _palette_pixel(effect, x, y, t):
    if effect == "aurora":
        fold = sin(4 * x + 1.8 * y + 0.7 * t)
        value = 0.5 + 0.34 * sin(7 * x - 0.8 * t + fold) + 0.16 * sin(15 * x + t + y)
    elif effect == "fire":
        heat = 0.28 + 0.46 * y
        value = heat + 0.23 * sin(18 * x + 6 * y + 4 * t) + 0.14 * sin(39 * x - 3 * t + sin(7 * t))
    else:
        raise ValueError("Неизвестный эффект")
    return _gradient(PALETTES[effect], value)


def animate(scene, device, elapsed):
    if not scene.animated(device):
        return scene
    effect = scene.effects[device]
    mask = scene.masks.get(device)
    frame = Scene(scene.colors.copy(), scene.brightness.copy(), scene.effects, scene.masks, scene.gradients)
    vector = None
    if effect == "gradient":
        settings = scene.gradients.get(device, {})
        colors = settings.get("colors", DEFAULT_PALETTE)
        duration = settings.get("transition_ms", DEFAULT_TRANSITION_MS)
        if settings.get("mode") == "wave":
            vector = wave_vector(settings.get("angle", 0), len(colors))
        else:
            color = gradient_color(colors, duration, elapsed)
    if effect == "breath" and device != "monitor" and mask is None:
        frame.brightness[device] = round(scene.brightness[device] * (0.6 + 0.4 * cos(tau * elapsed / 4)))
        return frame
    for zone in DEVICE_ZONES[device]:
        if zone == "logo" or (mask is not None and zone not in mask):
            continue
        pixels = scene.colors[zone]
        if effect == "gradient" and vector is None and mask is None:
            frame.colors[zone] = [color] * len(pixels)
            continue
        frame.colors[zone] = pixels.copy()
        for i in mask[zone] if mask is not None else range(len(pixels)):
            if vector is not None:
                if zone == "keys" and i not in KEY_POINTS:
                    continue
                phase = wave_phase(zone, i, len(pixels), vector)
                frame.colors[zone][i] = gradient_color(colors, duration, elapsed, phase)
            elif effect == "gradient":
                frame.colors[zone][i] = color
            else:
                frame.colors[zone][i] = _pixel(effect, pixels[i], zone, i, len(pixels), elapsed)
    return frame
