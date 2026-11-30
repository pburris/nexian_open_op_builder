"""Distance and travel-time maths. Pure functions, no I/O."""
import datetime as dt

TS_FREE_FIELDS = 30     # Tournament Square only speeds up the part of a trip beyond 30 fields
TS_BONUS_PER_LEVEL = 0.10


def distance(x1, y1, x2, y2, map_size=300):
    """Euclidean distance on the wrapping map (shortest way round each axis)."""
    dx = abs(x1 - x2) % map_size
    dy = abs(y1 - y2) % map_size
    dx = min(dx, map_size - dx)
    dy = min(dy, map_size - dy)
    return (dx * dx + dy * dy) ** 0.5


def travel_seconds(dist, unit_speed, troop_speed=1.0, ts_level=0):
    """Seconds to travel `dist` fields.

    unit_speed  : the unit's manual speed (fields/hour at x1)
    troop_speed : the server's troop-speed multiplier (NOT the resource/game speed)
    ts_level    : attacker's Tournament Square level; +10%/level beyond the first 30 fields
    """
    v = unit_speed * troop_speed
    if dist <= TS_FREE_FIELDS or ts_level <= 0:
        hours = dist / v
    else:
        hours = TS_FREE_FIELDS / v + (dist - TS_FREE_FIELDS) / (v * (1 + TS_BONUS_PER_LEVEL * ts_level))
    return hours * 3600


def fmt_duration(seconds):
    s = int(round(seconds))
    return f"{s // 3600}:{s % 3600 // 60:02d}:{s % 60:02d}"


def parse_time(text):
    return dt.datetime.fromisoformat(text.strip().replace("T", " "))


def matrix(attackers, targets, map_size=300, troop_speed=1.0, land=None):
    """Every attacker x every target.

    attackers: dicts with x, y, speed, ts_level, label, unit
    targets  : dicts with x, y, label
    land     : optional datetime; adds the departure time that lands every attack at that moment
    """
    rows = []
    for t in targets:
        for a in attackers:
            d = distance(a["x"], a["y"], t["x"], t["y"], map_size)
            secs = travel_seconds(d, a["speed"], troop_speed, a.get("ts_level", 0))
            row = {
                "target": t["label"], "tx": t["x"], "ty": t["y"],
                "attacker": a["label"], "ax": a["x"], "ay": a["y"],
                "unit": a["unit"], "distance": round(d, 2), "seconds": round(secs),
                "duration": fmt_duration(secs),
            }
            if land is not None:
                row["depart"] = (land - dt.timedelta(seconds=round(secs))).strftime("%Y-%m-%d %H:%M:%S")
            rows.append(row)
    return rows
