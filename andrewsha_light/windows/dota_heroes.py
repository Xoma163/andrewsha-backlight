"""Offline hero names and GSI identifiers, checked against Dota's scripts/npc/heroes."""

_NAMES = (
    "Abaddon", "Alchemist", "Ancient Apparition", "Anti-Mage", "Arc Warden", "Axe",
    "Bane", "Batrider", "Beastmaster", "Bex", "Bloodseeker", "Bounty Hunter", "Brewmaster",
    "Bristleback", "Broodmother", "Centaur Warrunner", "Chaos Knight", "Chen", "Clinkz",
    "Clockwerk", "Crystal Maiden", "Dark Seer", "Dark Willow", "Dawnbreaker", "Dazzle",
    "Death Prophet", "Disruptor", "Doom", "Dragon Knight", "Drow Ranger", "Earth Spirit",
    "Earthshaker", "Elder Titan", "Ember Spirit", "Enchantress", "Enigma", "Faceless Void",
    "Grimstroke", "Gyrocopter", "Hoodwink", "Huskar", "Invoker", "Io", "Jakiro", "Juggernaut",
    "Keeper of the Light", "Kez", "Kunkka", "Largo", "Legion Commander", "Leshrac", "Lich",
    "Lifestealer", "Lina", "Lion", "Lone Druid", "Luna", "Lycan", "Magnus", "Marci", "Mars",
    "Medusa", "Meepo", "Mirana", "Monkey King", "Morphling", "Muerta", "Naga Siren",
    "Nature's Prophet", "Necrophos", "Night Stalker", "Nyx Assassin", "Ogre Magi", "Omniknight",
    "Oracle", "Outworld Devourer", "Pangolier", "Phantom Assassin", "Phantom Lancer", "Phoenix",
    "Primal Beast", "Puck", "Pudge", "Pugna", "Queen of Pain", "Razor", "Riki", "Ring Master",
    "Rubick", "Sand King", "Shadow Demon", "Shadow Fiend", "Shadow Shaman", "Silencer", "Skywrath Mage",
    "Slardar", "Slark", "Snapfire", "Sniper", "Spectre", "Spirit Breaker", "Storm Spirit", "Sven",
    "Techies", "Templar Assassin", "Terrorblade", "Tidehunter", "Timbersaw", "Tinker", "Tiny",
    "Treant Protector", "Troll Warlord", "Tusk", "Underlord", "Undying", "Ursa", "Vengeful Spirit",
    "Venomancer", "Viper", "Visage", "Void Spirit", "Warlock", "Weaver", "Windranger",
    "Winter Wyvern", "Witch Doctor", "Wraith King", "Zeus",
)

_IDS = {
    "Anti-Mage": "antimage", "Centaur Warrunner": "centaur", "Clockwerk": "rattletrap",
    "Doom": "doom_bringer", "Io": "wisp", "Lifestealer": "life_stealer", "Magnus": "magnataur",
    "Nature's Prophet": "furion", "Necrophos": "necrolyte", "Outworld Devourer": "obsidian_destroyer",
    "Queen of Pain": "queenofpain", "Ring Master": "ringmaster", "Shadow Fiend": "nevermore",
    "Timbersaw": "shredder", "Treant Protector": "treant", "Underlord": "abyssal_underlord",
    "Vengeful Spirit": "vengefulspirit", "Windranger": "windrunner", "Wraith King": "skeleton_king",
    "Zeus": "zuus",
}
HERO_NAMES = {_IDS.get(name, name.lower().replace(" ", "_")): name for name in _NAMES}
ALIASES = {"dazzle": "дазл даззл", "legion_commander": "легионка лк lc", "phoenix": "феникс"}
