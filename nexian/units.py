"""Static tribe / unit table for nexian.world.

Source: https://nexian.world/manual (unit table). The page has no per-tribe headings, only a strip
of five tribe icons above one 50-row table, so the split into five blocks of ten is positional
(each block ends with that tribe's Settler). Tribe ids come from the map JS (nexian-map.js):
1 Romans, 2 Teutons, 3 Gauls, 6 Egyptians, 7 Huns (5 is Natars, not playable).

`speed` is the manual's Speed column, assumed to be fields per hour at x1 troop speed.
The server's troop-speed multiplier is applied on top of it in travel.py.

roles: infantry, cavalry, scout, ram, catapult, chief, settler
"""
from dataclasses import dataclass


@dataclass(frozen=True)
class Unit:
    name: str
    speed: int
    role: str


@dataclass(frozen=True)
class Tribe:
    id: int
    name: str
    units: tuple


def _t(id_, name, rows):
    return Tribe(id_, name, tuple(Unit(n, s, r) for n, s, r in rows))


TRIBES = {
    1: _t(1, "Romans", [
        ("Legionnaire", 6, "infantry"), ("Praetorian", 5, "infantry"), ("Hastatus", 7, "infantry"),
        ("Legate Rider", 16, "scout"), ("Imperial Rider", 14, "cavalry"), ("Caesar's Rider", 10, "cavalry"),
        ("Battering Ram", 4, "ram"), ("Fire Catapult", 3, "catapult"),
        ("Senator", 4, "chief"), ("Settler", 5, "settler")]),
    2: _t(2, "Teutons", [
        ("Clubber", 7, "infantry"), ("Spearman", 7, "infantry"), ("Axeman", 6, "infantry"),
        ("Scout", 9, "scout"), ("Paladin", 10, "cavalry"), ("Teutonic Knight", 9, "cavalry"),
        ("Ram", 4, "ram"), ("Catapult", 3, "catapult"),
        ("Chief", 4, "chief"), ("Settler", 5, "settler")]),
    3: _t(3, "Gauls", [
        ("Phalanx", 7, "infantry"), ("Swordsman", 6, "infantry"),
        ("Pathfinder", 17, "scout"), ("Taranis Thunder", 19, "cavalry"),
        ("Druid Rider", 16, "cavalry"), ("Lingonian", 13, "cavalry"),
        ("Ram", 4, "ram"), ("Trebuchet", 3, "catapult"),
        ("Chieftain", 5, "chief"), ("Settler", 5, "settler")]),
    6: _t(6, "Egyptians", [
        ("Slave Militia", 7, "infantry"), ("Ash Warden", 6, "infantry"), ("Khopesh Warrior", 7, "infantry"),
        ("Sopdu Explorer", 16, "scout"), ("Anhur Guard", 15, "cavalry"), ("Resheph Chariot", 10, "cavalry"),
        ("Ram", 4, "ram"), ("Stone Catapult", 3, "catapult"),
        ("Nomarch", 4, "chief"), ("Settler", 5, "settler")]),
    7: _t(7, "Huns", [
        ("Mercenary", 6, "infantry"), ("Bowman", 6, "infantry"),
        ("Spotter", 19, "scout"), ("Steppe Rider", 16, "cavalry"),
        ("Marksman", 15, "cavalry"), ("Marauder", 14, "cavalry"),
        ("Ram", 4, "ram"), ("Catapult", 3, "catapult"),
        ("Logades", 5, "chief"), ("Settler", 5, "settler")]),
}


def tribe_id(value):
    """Accept an id (2, "2") or a name ("teutons", "Teuton")."""
    s = str(value).strip().lower()
    if s.isdigit() and int(s) in TRIBES:
        return int(s)
    for t in TRIBES.values():
        if t.name.lower() == s or t.name.lower().rstrip("s") == s.rstrip("s"):
            return t.id
    raise ValueError(f"unknown tribe {value!r}; use one of: "
                     + ", ".join(f"{t.id}={t.name}" for t in TRIBES.values()))


def _norm(s):
    return s.lower().replace("'", "").replace("’", "").strip()


def find_unit(tribe, name):
    """Look up one unit in a tribe by name, or by `role:<role>` (e.g. role:ram) for the tribe's ram etc."""
    t = TRIBES[tribe_id(tribe)]
    key = _norm(name)
    if key.startswith("role:"):
        role = key[5:]
        hits = [u for u in t.units if u.role == role]
        if role == "infantry" or role == "cavalry":
            raise ValueError("role:infantry/cavalry is ambiguous, use a unit name")
        if hits:
            return hits[0]
    else:
        for u in t.units:
            if _norm(u.name) == key:
                return u
    raise ValueError(f"{t.name} has no unit {name!r}; units: " + ", ".join(u.name for u in t.units))


def slowest(tribe, units):
    """`units` is "Legionnaire" or "Legionnaire+Battering Ram": a mixed army moves at its slowest unit."""
    found = [find_unit(tribe, part) for part in units.split("+") if part.strip()]
    if not found:
        raise ValueError("no unit given")
    return min(found, key=lambda u: u.speed), found
