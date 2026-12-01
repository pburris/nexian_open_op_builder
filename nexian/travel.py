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


def parse_bump(text):
    """'-5:00' -> -300, '+0:30' -> 30, '2' -> 120 (a bare number is minutes), '1:00:00' -> 3600. Returns seconds."""
    t = str(text).strip().replace("\u2212", "-")
    sign = -1 if t.startswith("-") else 1
    parts = t.lstrip("+-").split(":")
    try:
        nums = [int(p) for p in parts]
    except ValueError:
        nums = []
    if not 1 <= len(nums) <= 3 or any(n < 0 for n in nums):
        raise ValueError(f"bad offset {text!r}; use e.g. -5:00 (minutes:seconds), +0:30 or -1:00:00")
    secs = {1: lambda n: n[0] * 60, 2: lambda n: n[0] * 60 + n[1], 3: lambda n: n[0] * 3600 + n[1] * 60 + n[2]}[len(nums)](nums)
    return sign * secs


def fmt_bump(seconds):
    s = abs(int(seconds))
    body = f"{s // 3600}:{s % 3600 // 60:02d}:{s % 60:02d}" if s >= 3600 else f"{s // 60}:{s % 60:02d}"
    return ("-" if seconds < 0 else "+") + body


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
                "player": a.get("player"), "unit": a["unit"], "distance": round(d, 2), "seconds": round(secs),
                "duration": fmt_duration(secs),
            }
            if land is not None:
                t_land = land + dt.timedelta(seconds=t.get("bump") or 0)   # per-target offset from the op landing
                row["landing"] = t_land.strftime("%Y-%m-%d %H:%M:%S")
                row["bump"] = t.get("bump") or 0
                row["depart"] = (t_land - dt.timedelta(seconds=round(secs))).strftime("%Y-%m-%d %H:%M:%S")
            rows.append(row)
    return rows


CLOSE_SECONDS = 180          # two sends by one player closer than this -> yellow warning
EARLY_SECONDS = 2 * 3600     # a send this much (or more) before the operation's median send time -> red warning


def flag_sends(rows, close_seconds=CLOSE_SECONDS, early_seconds=EARLY_SECONDS):
    """Add row["warnings"] = [(level, text)] to rows that have a "depart" and "player".

    yellow: the same player has another send less than `close_seconds` before or after this one (both rows flagged)
    red   : this send is `early_seconds` or more before the median send time of the whole operation
    """
    if not rows:
        return rows
    when = [dt.datetime.strptime(r["depart"], "%Y-%m-%d %H:%M:%S") for r in rows]
    ordered = sorted(w.timestamp() for w in when)
    n = len(ordered)
    median = ordered[n // 2] if n % 2 else (ordered[n // 2 - 1] + ordered[n // 2]) / 2
    by_player = {}
    for i, r in enumerate(rows):
        r["warnings"] = []
        by_player.setdefault(r["player"], []).append(i)
    for idx in by_player.values():
        idx.sort(key=lambda i: when[i])
        for a, b in zip(idx, idx[1:]):
            gap = (when[b] - when[a]).total_seconds()
            if gap < close_seconds:
                for i in (a, b):
                    rows[i]["warnings"].append(("yellow", f"sends {int(gap) // 60}m{int(gap) % 60:02d}s apart"))
    for i, r in enumerate(rows):
        early = median - when[i].timestamp()
        if early >= early_seconds:
            r["warnings"].append(("red", f"{fmt_duration(early)} before median send"))
    return rows
