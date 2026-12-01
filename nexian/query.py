"""Filtering the village dataset. Returns plain dicts; no printing here."""
import datetime as dt

from . import units
from .travel import distance


def fetch(conn, server, *, kind="village", alliances=None, players=None, tribes=None, min_pop=None,
          max_pop=None, name=None, center=None, within=None, min_dist=None, map_size=300):
    """Villages matching every given filter (filters of different kinds AND together).

    alliances/players: case-insensitive exact names; the alliance "none" means no alliance.
    center: (x, y) enables a `dist` field and the within / min_dist filters (wrap-aware).
    """
    where, args = ["server=?"], [server]
    if kind == "oasis":                      # owned oases
        where.append("kind='oasis' AND player<>'' AND player IS NOT NULL")
    elif kind == "free-oasis":
        where.append("kind='oasis' AND (player IS NULL OR player='')")
    elif kind != "all":
        where.append("kind=?")
        args.append(kind)
    if alliances:
        names = [a.lower() for a in alliances if a.lower() != "none"]
        parts = []
        if names:
            parts.append(f"lower(alliance) IN ({','.join('?' * len(names))})")
            args += names
        if len(names) != len(alliances):
            parts.append("(alliance IS NULL OR alliance='')")
        where.append("(" + " OR ".join(parts) + ")")
    if players:
        where.append(f"lower(player) IN ({','.join('?' * len(players))})")
        args += [p.lower() for p in players]
    if tribes:
        ids = [units.tribe_id(t) for t in tribes]
        where.append(f"tribe IN ({','.join('?' * len(ids))})")
        args += ids
    if min_pop is not None:
        where.append("pop>=?")
        args.append(min_pop)
    if max_pop is not None:
        where.append("pop<=?")
        args.append(max_pop)
    if name:
        where.append("lower(name) LIKE ?")
        args.append(f"%{name.lower()}%")

    rows = [dict(r) for r in conn.execute("SELECT * FROM villages WHERE " + " AND ".join(where), args)]
    if center is not None:
        for r in rows:
            r["dist"] = round(distance(center[0], center[1], r["x"], r["y"], map_size), 2)
        if within is not None:
            rows = [r for r in rows if r["dist"] <= within]
        if min_dist is not None:
            rows = [r for r in rows if r["dist"] >= min_dist]
    return rows


SORTS = {
    "dist": lambda r: (r.get("dist", 0), r["x"], r["y"]),
    "pop": lambda r: (-(r["pop"] or 0), r["x"], r["y"]),
    "name": lambda r: ((r["name"] or "").lower(), r["x"], r["y"]),
    "player": lambda r: ((r["player"] or "").lower(), -(r["pop"] or 0)),
    "alliance": lambda r: ((r["alliance"] or "").lower(), (r["player"] or "").lower(), -(r["pop"] or 0)),
}


def summarize(rows, by):
    """Group rows by alliance / player / tribe: villages, distinct players, total population."""
    groups = {}
    for r in rows:
        key = r.get(by)
        if by == "tribe":
            t = units.TRIBES.get(key)
            key = t.name if t else "?"
        key = key if key not in (None, "") else "(none)"
        g = groups.setdefault(key, {"group": key, "villages": 0, "players": set(), "pop": 0})
        g["villages"] += 1
        g["players"].add(r["player"])
        g["pop"] += r["pop"] or 0
    out = [dict(g, players=len(g["players"])) for g in groups.values()]
    return sorted(out, key=lambda g: (-g["pop"], str(g["group"]).lower()))


def covered_tiles(conn, server, xs, ys, map_size=300, max_age_hours=None):
    """Tiles of the window (x in xs, y in ys) that some map capture has seen. With max_age_hours, captures
    older than that don't count (the map changes: new villages appear)."""
    xs_set, ys_set = set(xs), set(ys)
    cutoff = None
    if max_age_hours is not None:
        cutoff = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(hours=max_age_hours)).strftime("%Y-%m-%dT%H:%M:%SZ")

    def wrap(c):
        c %= map_size
        return c - map_size if c > map_size // 2 else c
    out = set()
    for r in conn.execute("SELECT * FROM coverage WHERE server=?", (server,)):
        if cutoff and (r["captured_at"] or "") < cutoff:
            continue
        cxs = [x for x in (wrap(r["cx"] + d) for d in range(r["dx_lo"], r["dx_hi"] + 1)) if x in xs_set]
        cys = [y for y in (wrap(r["cy"] + d) for d in range(r["dy_lo"], r["dy_hi"] + 1)) if y in ys_set]
        out.update((x, y) for x in cxs for y in cys)
    return out
