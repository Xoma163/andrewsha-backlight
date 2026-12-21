"""Dota GSI snapshots and temporary keyboard overlays. No I/O or player identity."""

import re
from dataclasses import dataclass, field

from .keymap import LABELS
from .profiles import Scene

HERO = re.compile(r"[a-z0-9_]{1,64}")
KEYS = {label: i for i, label in reversed(LABELS.items())}
# The numeric keypad shares labels with the main keyboard.
KEYS.update({"/": 4 * 23 + 13, "RShift": 4 * 23 + 15, "RCtrl": 5 * 23 + 15, "RAlt": 5 * 23 + 12})
KEYS.update({"Num" + text: i for i, text in LABELS.items()
             if i // 23 and i % 23 >= 19 and text in (*"0123456789/.", "Enter")})
DEFAULT_KEYS = list("QWEDGRZXCVBNFT")
ITEMS = ("slot0", "slot1", "slot2", "slot3", "slot4", "slot5", "neutral0", "teleport0")
ACTIVE = ("DOTA_GAMERULES_STATE_PRE_GAME", "DOTA_GAMERULES_STATE_GAME_IN_PROGRESS")
STALE_SECONDS = 3

# Base costs from scripts/npc/heroes. GSI's can_cast alone does not explain why a spell is blocked.
MANA = {
    "dazzle_poison_touch": (125, 130, 135, 140),
    "dazzle_shallow_grave": (90, 100, 110, 120),
    "dazzle_shadow_wave": (90,),
    "dazzle_nothl_projection": (100, 150, 200),
    "legion_commander_overwhelming_odds": (90, 105, 120, 135),
    "legion_commander_press_the_attack": (90,),
    "legion_commander_duel": (80, 100, 120),
    "phoenix_fire_spirits": (100,),
    "phoenix_sun_ray": (90, 105, 120, 135),
    "phoenix_supernova": (150, 200, 250),
}


@dataclass
class DotaOptions:
    enabled: bool = False
    heroes: dict[str, str] = field(default_factory=dict)
    keys: list[str] = field(default_factory=DEFAULT_KEYS.copy)

    @classmethod
    def parse(cls, data, scenes):
        opts = cls(**data)
        if (type(opts.enabled) is not bool or not isinstance(opts.heroes, dict)
                or not all(isinstance(k, str) and HERO.fullmatch(k) and isinstance(v, str)
                           for k, v in opts.heroes.items())
                or not isinstance(opts.keys, list) or len(opts.keys) != len(DEFAULT_KEYS)
                or not all(isinstance(k, str) and (not k or k in KEYS) for k in opts.keys)):
            raise ValueError("Некорректные настройки Dota 2")
        opts.heroes = {k: v for k, v in opts.heroes.items() if v in scenes}
        return opts


def _number(value, default=0):
    return value if type(value) in (float, int) and 0 <= value <= 1_000_000 else default


def _fraction(hero, key):
    maximum = _number(hero.get("max_" + key))
    value = _number(hero.get(key), None)
    if maximum and value is not None:
        return min(1, value / maximum)
    pct = _number(hero.get(key + "_percent"), None)
    return min(1, pct / 100) if pct is not None else None


def _object(value):
    return value if isinstance(value, dict) else {}


@dataclass(frozen=True)
class Slot:
    name: str
    seconds: float
    peak: float
    blocked: bool
    low_mana: bool


@dataclass(frozen=True)
class Match:
    hero: str
    match_id: str
    health: float | None
    mana: float | None
    alive: bool
    respawn: float
    longest: float
    slots: dict[int, Slot]


def _slots(data):
    # GSI may omit hidden slots: the ultimate isn't necessarily ability5.
    for key, raw in _object(data.get("abilities")).items():
        if not re.fullmatch(r"ability[0-9]{1,2}", key):
            continue
        entry = _object(raw)
        name = entry.get("name")
        if (not isinstance(name, str) or name.startswith(("plus_", "special_bonus_", "generic_"))
                or entry.get("ability_active") is False or not _number(entry.get("level", 1))):
            continue
        index = int(key[7:])
        if entry.get("ultimate") is True:
            yield 5, entry
        elif index < 5 or index == 5 and "ultimate" not in entry:
            yield index, entry
    items = _object(data.get("items"))
    for index, key in enumerate(ITEMS, 6):
        yield index, _object(items.get(key))


def parse_match(data, previous=None):
    """Only accept the flat local-player form. Observer/replay teams are nested."""
    world, player, hero = (_object(data.get(k)) for k in ("map", "player", "hero"))
    name = hero.get("name")
    if (world.get("game_state") not in ACTIVE or player.get("activity") != "playing"
            or player.get("team_name") not in ("radiant", "dire")
            or any("team2" in obj or "team3" in obj for obj in (player, hero))
            or any(obj.get(k) for obj in (data, world, player)
                   for k in ("is_spectator", "spectating", "is_replay", "replay"))
            or not isinstance(name, str) or not name.startswith("npc_dota_hero_")
            or type(hero.get("alive")) is not bool):
        return None
    name = name.removeprefix("npc_dota_hero_")
    if not HERO.fullmatch(name):
        return None
    match_id = world.get("matchid", "")
    if type(match_id) not in (str, int) or len(str(match_id)) > 32:
        return None
    match_id = str(match_id)
    if previous and (previous.hero, previous.match_id) != (name, match_id):
        previous = None
    alive = hero["alive"]
    respawn = 0 if alive else _number(hero.get("respawn_seconds"))
    longest = max(respawn, previous.longest if previous and not alive else 0)
    mana = _number(hero.get("mana"), None)
    disabled = hero.get("stunned") is True or hero.get("hexed") is True
    slots = {}
    for index, entry in _slots(data):
        skill = entry.get("name")
        if (not isinstance(skill, str) or not HERO.fullmatch(skill) or skill == "empty"
                or entry.get("passive") is True):
            continue
        remaining = _number(entry.get("cooldown"))
        old = previous.slots.get(index) if previous else None
        peak = max(remaining, old.peak) if remaining and old and old.name == skill else remaining
        blocked = (hero.get("silenced" if index < 6 else "muted") is True
                   or (disabled and not remaining and entry.get("can_cast") is not True))
        costs = MANA.get(skill, (0,))
        level = max(1, int(_number(entry.get("level"), 1)))
        cost = _number(entry.get("mana_cost"), costs[min(level, len(costs)) - 1])
        low = (mana is not None and mana < cost and entry.get("can_cast") is not True
               and not hero.get("stunned") and not hero.get("hexed"))
        slots[index] = Slot(skill, remaining, peak, blocked, low)
    return Match(name, match_id, _fraction(hero, "health"), _fraction(hero, "mana"),
                 alive, respawn, longest, slots)


def _dim(color, amount):
    return "#" + bytes(round(v * amount) for v in bytes.fromhex(color[1:])).hex()


def overlay(profile, match, bindings):
    """Construct a keyboard-only device request, leaving the profile and its effects untouched."""
    scene = Scene.solid("#000000")
    scene.brightness["keyboard"] = profile.brightness["keyboard"]
    scene.effects["keyboard"] = profile.effects["keyboard"]
    if "keyboard" in profile.gradients:
        scene.gradients["keyboard"] = profile.gradients["keyboard"]
    cells = profile.effect_cells("keyboard")
    for zone in ("keys", "left", "right"):
        scene.colors[zone] = profile.colors[zone].copy()

    def paint(zone, index, color):
        scene.colors[zone][index] = color
        cells.discard((zone, index))

    for zone, fraction, color in (("left", match.health, "#26ff5a"), ("right", match.mana, "#168aff")):
        if fraction is not None:
            for i in range(9):
                paint(zone, 8 - i, _dim(color, min(1, max(0, fraction * 9 - i))))
    if not match.alive:
        for i in range(12):
            remaining = match.respawn / match.longest if match.longest else 0
            paint("keys", KEYS[f"F{i + 1}"], "#ff392b" if i < 12 * remaining else "#000000")
    else:
        for index, slot in match.slots.items():
            if not bindings[index]:
                continue
            key = KEYS[bindings[index]]
            color = profile.colors["keys"][key]
            if slot.blocked:
                color = "#ff1010"
            elif slot.seconds:
                color = _dim(color, 1 - 0.94 * slot.seconds / slot.peak)
            elif slot.low_mana:
                color = "#126aff"
            paint("keys", key, color)
    if cells and scene.effects["keyboard"] != "static":
        scene.set_effect_cells("keyboard", cells)
    else:
        scene.effects["keyboard"] = "static"
    return scene
