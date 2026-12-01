"""Command line interface:  python -m nexian <command> --help"""
import argparse
import csv
import datetime as dt
import json
import os
import re
import sys
from pathlib import Path

from . import db, importers, lists, query, travel, units, viz

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_DB = ROOT / "data" / "nexian.db"
DEFAULT_LISTS = ROOT / "data" / "lists.json"
_XY = re.compile(r"^\(?\s*(-?\d+)\s*[|,\s]\s*(-?\d+)\s*\)?$")   # x|y, x,y, x y, with or without ( )


def server_cfg(server, troop_speed=None, map_size=None):
    cfg = {"troop_speed": 1.0, "map_size": 300}
    try:
        data = json.loads((ROOT / "data" / "servers.json").read_text(encoding="utf-8"))
        cfg.update(data.get("default", {}))
        cfg.update(data.get(server, {}))
    except (OSError, ValueError):
        pass
    if troop_speed is not None:
        cfg["troop_speed"] = troop_speed
    if map_size is not None:
        cfg["map_size"] = map_size
    return cfg


def _mtime_iso(path):
    return dt.datetime.fromtimestamp(os.path.getmtime(path), dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _summary(counts):
    return ", ".join(f"{v} {k}" for k, v in counts.items())


# ---- import / export ---------------------------------------------------------------------------

def cmd_import_map(a):
    conn = db.connect(a.db)
    cfg = server_cfg(a.server, map_size=a.map_size)
    for path in a.files:
        text = Path(path).read_text(encoding="utf-8")
        recs = importers.parse_map_viewport(text, cfg["map_size"])
        when = a.captured_at or _mtime_iso(path)
        counts = {"new": 0, "changed": 0, "unchanged": 0, "stale": 0}
        for r in recs:
            r = dict(r)
            counts[db.upsert_village(conn, a.server, r.pop("vid"), r.pop("x"), r.pop("y"), when,
                                     "map_viewport", **r)] += 1
        db.record_coverage(conn, a.server, importers.viewport_coverage(text, cfg["map_size"]), when, "map_viewport")
        conn.commit()
        print(f"{path}: {len(recs)} villages and oases -> {_summary(counts)}")


def cmd_import_profile(a):
    conn = db.connect(a.db)
    cfg = server_cfg(a.server, map_size=a.map_size)
    for path in a.files:
        recs, info = importers.parse_profile(Path(path).read_text(encoding="utf-8"), a.player, cfg["map_size"])
        when = a.captured_at or _mtime_iso(path)
        counts = {"new": 0, "changed": 0, "unchanged": 0, "stale": 0}
        for r in recs:
            r = dict(r)
            counts[db.upsert_village(conn, a.server, r.pop("vid"), r.pop("x"), r.pop("y"), when,
                                     "profile", **r)] += 1
        conn.commit()
        print(f"{path}: player {info['player']!r}, {len(recs)} villages -> {_summary(counts)}")


def cmd_import_csv(a):
    conn = db.connect(a.db)
    for path in a.files:
        print(f"{path}: {_summary(db.import_csv(conn, path))}")


def cmd_export_csv(a):
    n = db.export_csv(db.connect(a.db), a.out, a.server)
    print(f"wrote {n} villages to {a.out} and the map coverage to {db.coverage_path(a.out)}")


# ---- lookups -----------------------------------------------------------------------------------

def resolve(conn, server, spec, map_size):
    """Turn one spec into a list of {x, y, label, tribe}.

    Forms: "x|y" (also "x,y" or "x y")  |  "vid:123"  |  "player:Name"  |  "alliance:Name"  |  village name.
    """
    spec = spec.strip()
    m = _XY.match(spec)
    if m:
        x, y = int(m.group(1)), int(m.group(2))
        row = conn.execute("SELECT * FROM villages WHERE server=? AND x=? AND y=?", (server, x, y)).fetchone()
        return [_point(row)] if row else [{"x": x, "y": y, "label": f"{x}|{y}", "tribe": None, "player": None}]
    low = spec.lower()
    if low.startswith("vid:"):
        q, args = "vid=?", (int(spec[4:]),)
    elif low.startswith("player:"):
        q, args = "kind='village' AND lower(player)=?", (low[7:].strip(),)
    elif low.startswith("alliance:"):
        q, args = "kind='village' AND lower(alliance)=?", (low[9:].strip(),)
    else:
        q, args = "kind='village' AND lower(name)=?", (low,)
    rows = conn.execute(f"SELECT * FROM villages WHERE server=? AND {q} ORDER BY x, y", (server,) + args).fetchall()
    if not rows:
        raise SystemExit(f"no village found for {spec!r} on server {server!r} (import data first, or use x|y)")
    if not (low.startswith("player:") or low.startswith("alliance:")) and len(rows) > 1:
        raise SystemExit(f"{spec!r} matches {len(rows)} villages; use x|y or vid:<id>")
    return [_point(r) for r in rows]


def _point(r):
    label = f"{r['name']} ({r['x']}|{r['y']})" if r["name"] else f"{r['x']}|{r['y']}"
    return {"x": r["x"], "y": r["y"], "label": label, "tribe": r["tribe"], "player": r["player"]}


def _player_tribe(conn, server, player):
    """A village imported from a profile page has no tribe; a player's other villages know it."""
    if not player:
        return None
    row = conn.execute("SELECT tribe FROM villages WHERE server=? AND player=? AND tribe IS NOT NULL LIMIT 1",
                       (server, player)).fetchone()
    return row[0] if row else None


def _read_list(items, files):
    """Rows of (spec, unit, ts_level) from repeated args (';'-separated) and files; each is spec[,unit[,ts]]."""
    rows, lines = [], []
    for item in items or []:
        lines += [s for s in item.split(";") if s.strip()]
    for f in files or []:
        lines += Path(f).read_text(encoding="utf-8").splitlines()
    for line in lines:
        line = line.split("#", 1)[0].strip()
        if not line or line.lower().startswith(("village,", "spec,")):
            continue
        c = [p.strip() for p in next(csv.reader([line]))]
        if len(c) >= 2 and re.fullmatch(r"-?\d+", c[0]) and re.fullmatch(r"-?\d+", c[1]):
            c = [f"{c[0]}|{c[1]}"] + c[2:]          # "-74,76,Paladin,5": the first two fields were x and y
        rows.append((c[0], (c[1] if len(c) > 1 and c[1] else None), (int(c[2]) if len(c) > 2 and c[2] else None)))
    return rows


def cmd_find(a):
    conn = db.connect(a.db)
    cfg = server_cfg(a.server, map_size=a.map_size)
    for spec in a.specs:
        for p in resolve(conn, a.server, spec, cfg["map_size"]):
            t = units.TRIBES.get(p["tribe"])
            print(f"{p['label']}  tribe={t.name if t else '?'}")


def cmd_units(a):
    for t in units.TRIBES.values():
        if a.tribe and units.tribe_id(a.tribe) != t.id:
            continue
        print(f"{t.id} {t.name}")
        for u in t.units:
            print(f"    {u.name:<18} {u.speed:>3}  {u.role}")


# ---- browsing the dataset ----------------------------------------------------------------------

def _filters(a, conn, cfg):
    """Run the shared filters. Returns (rows, center) where center is (x, y) or None."""
    center = None
    if a.of:
        pts = resolve(conn, a.server, a.of, cfg["map_size"])
        if len(pts) != 1:
            raise SystemExit(f"--of must be one village or coordinate, {a.of!r} matched {len(pts)}")
        center = (pts[0]["x"], pts[0]["y"])
    if (a.within is not None or a.min_dist is not None) and center is None:
        raise SystemExit("--within / --min-dist need a centre: add --of <village or x|y>")
    rows = query.fetch(conn, a.server, kind=a.kind, alliances=a.alliance, players=a.player, tribes=a.tribe,
                       min_pop=a.min_pop, max_pop=a.max_pop, name=a.name, center=center, within=a.within,
                       min_dist=a.min_dist, map_size=cfg["map_size"])
    return rows, center


def cmd_list(a):
    conn = db.connect(a.db)
    cfg = server_cfg(a.server, map_size=a.map_size)
    rows, center = _filters(a, conn, cfg)
    sort = a.sort or ("dist" if center else "pop")
    if sort == "dist" and center is None:
        raise SystemExit("--sort dist needs --of")
    rows.sort(key=query.SORTS[sort])
    total = len(rows)
    if a.limit:
        rows = rows[:a.limit]
    headers = (["dist"] if center else []) + ["x|y", "village", "player", "alliance", "tribe", "pop"]
    body = []
    for r in rows:
        t = units.TRIBES.get(r["tribe"])
        body.append(([f"{r['dist']:g}"] if center else []) +
                    [f"{r['x']}|{r['y']}", r["name"] or ("(oasis)" if r["kind"] == "oasis" else ""),
                     r["player"], r["alliance"], t.name if t else "", r["pop"]])
    if a.csv:
        w = csv.writer(sys.stdout)
        w.writerow(headers)
        w.writerows(body)
        return
    print(viz.table(headers, body))
    pop = sum(r["pop"] or 0 for r in rows)
    print(f"\n{len(rows)} of {total} matching" + (f", total pop {pop}" if a.kind != "oasis" else ""))


def cmd_summary(a):
    conn = db.connect(a.db)
    cfg = server_cfg(a.server, map_size=a.map_size)
    rows, _ = _filters(a, conn, cfg)
    groups = query.summarize(rows, a.by)
    if a.limit:
        groups = groups[:a.limit]
    print(viz.table([a.by, "villages", "players", "pop"],
                    [[g["group"], g["villages"], g["players"], g["pop"]] for g in groups]))


def cmd_map(a):
    conn = db.connect(a.db)
    cfg = server_cfg(a.server, map_size=a.map_size)
    rows, center = _filters(a, conn, cfg)
    if center is None:
        if not rows:
            raise SystemExit("nothing matches those filters")
        center = ((min(r["x"] for r in rows) + max(r["x"] for r in rows)) // 2,
                  (min(r["y"] for r in rows) + max(r["y"] for r in rows)) // 2)
    radius = a.radius
    if radius is None:
        radius = 20 if a.of else max([10] + [max(abs(r["x"] - center[0]), abs(r["y"] - center[1])) + 2 for r in rows])
    radius = min(radius, 75)
    xs, ys = viz.window_axes(center, radius, cfg["map_size"])
    covered = query.covered_tiles(conn, a.server, xs, ys, cfg["map_size"], a.max_age)
    context = []
    if a.context:
        context = [dict(r) for r in conn.execute("SELECT x, y FROM villages WHERE server=? AND kind='village'",
                                                 (a.server,))]
    color = a.color == "always" or (a.color == "auto" and sys.stdout.isatty() and "NO_COLOR" not in os.environ)
    print(viz.render_map(rows, center, radius, cfg["map_size"], context, a.wide, covered, color))


# ---- travel ------------------------------------------------------------------------------------

def _build_attackers(conn, a, cfg, froms):
    default_tribe = units.tribe_id(a.tribe) if a.tribe else None
    attackers = []
    for spec, unit_name, ts in froms:
        for p in resolve(conn, a.server, spec, cfg["map_size"]):
            tribe = p["tribe"] or _player_tribe(conn, a.server, p.get("player")) or default_tribe
            if not tribe:
                raise SystemExit(f"tribe of {p['label']} is unknown; pass --tribe <name|id>")
            slow, parts = units.slowest(tribe, unit_name or a.unit)
            attackers.append({"x": p["x"], "y": p["y"], "label": p["label"], "speed": slow.speed,
                              "unit": "+".join(u.name for u in parts), "player": p.get("player"),
                              "ts_level": ts if ts is not None else a.ts_level})
    return attackers


def cmd_list_edit(a):
    """attackers / targets  add | remove | list | clear"""
    kind = a.kind_name
    if a.action == "add":
        if kind == "targets" and (a.unit or a.ts):
            raise SystemExit("--unit / --ts only apply to attackers")
        if kind == "attackers" and a.bump:
            raise SystemExit("--bump only applies to targets")
        bump = travel.parse_bump(a.bump) if a.bump else None
        for spec in a.specs:
            for s in spec.split(";"):
                if s.strip():
                    new = lists.add(a.lists, a.server, kind, s.strip(), a.unit, a.ts, bump)
                    print(("added " if new else "updated ") + s.strip())
    elif a.action == "remove":
        for spec in (s.strip() for s in a.specs):
            print(("removed " if lists.remove(a.lists, a.server, kind, spec) else "not in list: ") + spec)
    elif a.action == "clear":
        lists.clear(a.lists, a.server, kind)
        print(f"cleared {kind}")
    items = lists.get(a.lists, a.server, kind)
    print(f"\n{kind} on {a.server} ({len(items)}):")
    for e in items:
        extra = ", ".join(x for x in (e.get("unit") and f"unit {e['unit']}", e.get("ts") is not None and
                                      f"TS {e['ts']}", e.get("bump") and f"lands {travel.fmt_bump(e['bump'])}")
                          if x)
        print(f"  {e['spec']}" + (f"   [{extra}]" if extra else ""))


def cmd_plan(a):
    """Departure times for the saved attackers x targets so every attack lands at --land."""
    conn = db.connect(a.db)
    cfg = server_cfg(a.server, a.troop_speed, a.map_size)
    froms = [(e["spec"], e.get("unit"), e.get("ts")) for e in lists.get(a.lists, a.server, "attackers")]
    tos = [(e["spec"], e.get("bump") or 0) for e in lists.get(a.lists, a.server, "targets")]
    if not froms or not tos:
        raise SystemExit("add attackers and targets first:\n  python -m nexian attackers add \"x|y\"\n"
                         "  python -m nexian targets add \"x|y\"")
    attackers = _build_attackers(conn, a, cfg, froms)
    targets = [dict(p, bump=bump) for spec, bump in tos for p in resolve(conn, a.server, spec, cfg["map_size"])]
    land = travel.parse_time(a.land)
    rows = travel.matrix(attackers, targets, cfg["map_size"], cfg["troop_speed"], land)
    rows.sort(key=lambda r: ((r["player"] or "(unknown player)").lower(), r["depart"], r["attacker"], r["target"]))
    travel.flag_sends(rows)

    color = a.color == "always" or (a.color == "auto" and sys.stdout.isatty() and "NO_COLOR" not in os.environ)
    paint = {"yellow": "\x1b[33m", "red": "\x1b[31;1m"}

    def warn(r, colored):
        out = []
        for level, text in r["warnings"]:
            s = f"\u26a0 {text}"
            out.append(f"{paint[level]}{s}\x1b[0m" if colored else s)
        return "  ".join(out)

    bumped = any(r["bump"] for r in rows)
    cols = (["player", "attacking village", "target", "distance", "travel time"] + (["landing"] if bumped else [])
            + ["sending time", "warning"])
    body = []
    for r in rows:
        cells = [r["player"] or "(unknown player)", r["attacker"], r["target"], f"{r['distance']:g}", r["duration"]]
        if bumped:
            cells.append(r["landing"] + (f" ({travel.fmt_bump(r['bump'])})" if r["bump"] else ""))
        body.append(cells + [r["depart"], warn(r, False)])
    if a.csv:
        w = csv.writer(sys.stdout)
        w.writerow(cols)
        w.writerows(body)
        return
    flagged = {lvl: sum(1 for r in rows for l, _ in r["warnings"] if l == lvl) for lvl in paint}
    print(f"# server={a.server} troop_speed=x{cfg['troop_speed']:g}  landing {a.land}  "
          f"{len(attackers)} attackers x {len(targets)} targets = {len(rows)} sends")
    yel, red, off = (paint["yellow"], paint["red"], "\x1b[0m") if color else ("", "", "")
    print(f"# warnings: {yel}\u26a0 yellow{off} = same player sends < {travel.CLOSE_SECONDS // 60} min apart "
          f"({flagged['yellow']});  {red}\u26a0 red{off} = {travel.EARLY_SECONDS // 3600}h+ before the median "
          f"send time ({flagged['red']})")
    widths = [max(len(c), *(len(r[i]) for r in body)) for i, c in enumerate(cols[1:-1], 1)]
    last = None
    for r, row in zip(body, rows):
        if r[0] != last:
            n = sum(1 for b in body if b[0] == r[0])
            print(f"\n== {r[0]}  ({n} send{'s' if n != 1 else ''}) ==")
            print("  ".join(c.upper().ljust(w) for c, w in zip(cols[1:-1], widths)) + "  " + cols[-1].upper())
            last = r[0]
        print(("  ".join(v.ljust(w) for v, w in zip(r[1:-1], widths)) + "  " + warn(row, color)).rstrip())


def cmd_travel(a):
    conn = db.connect(a.db)
    cfg = server_cfg(a.server, a.troop_speed, a.map_size)
    froms = _read_list(a.attackers, a.attackers_file)
    tos = _read_list(a.targets, a.targets_file)
    if not froms or not tos:
        raise SystemExit("need at least one attacker (--from / --from-file) and one target (--to / --to-file)")

    attackers = _build_attackers(conn, a, cfg, froms)
    targets = [p for spec, _, _ in tos for p in resolve(conn, a.server, spec, cfg["map_size"])]

    land = travel.parse_time(a.land) if a.land else None
    rows = travel.matrix(attackers, targets, cfg["map_size"], cfg["troop_speed"], land)
    rows.sort(key=lambda r: (r["target"], r["seconds"]))

    cols = ["target", "attacker", "unit", "distance", "duration"] + (["depart"] if land else [])
    if a.csv:
        w = csv.writer(sys.stdout)
        w.writerow(cols + ["seconds"])
        for r in rows:
            w.writerow([r[c] for c in cols] + [r["seconds"]])
        return
    print(f"# server={a.server} troop_speed=x{cfg['troop_speed']:g} map={cfg['map_size']} "
          f"{len(attackers)} attackers x {len(targets)} targets = {len(rows)} trips"
          + (f"; landing {a.land}" if land else ""))
    widths = [max(len(c), *(len(str(r[c])) for r in rows)) for c in cols]
    print("  ".join(c.upper().ljust(w) for c, w in zip(cols, widths)))
    last = None
    for r in rows:
        if last is not None and r["target"] != last:
            print()
        last = r["target"]
        print("  ".join(str(r[c]).ljust(w) for c, w in zip(cols, widths)))


# ---- argument parsing --------------------------------------------------------------------------

def build_parser():
    p = argparse.ArgumentParser(prog="nexian", description="nexian.world map data + travel-time planner")
    p.add_argument("--db", default=str(DEFAULT_DB), help="SQLite file (default data/nexian.db)")
    p.add_argument("--lists", default=str(DEFAULT_LISTS), help="saved attacker/target lists (default data/lists.json)")
    p.add_argument("--server", default="s1", help="world subdomain, e.g. s1 (keys the data; default s1)")
    p.add_argument("--map-size", type=int, default=None, help="override map size (default from servers.json, 300)")
    sub = p.add_subparsers(dest="cmd", required=True)

    s = sub.add_parser("import-map", help="import saved map_viewport JSON response(s)")
    s.add_argument("files", nargs="+")
    s.add_argument("--captured-at", help="UTC ISO time of the capture (default: file modified time)")
    s.set_defaults(fn=cmd_import_map)

    s = sub.add_parser("import-profile", help="import a saved player profile HTML page (experimental)")
    s.add_argument("files", nargs="+")
    s.add_argument("--player", help="player name (default: page heading)")
    s.add_argument("--captured-at")
    s.set_defaults(fn=cmd_import_profile)

    s = sub.add_parser("import-csv", help="merge a CSV made by export-csv (newest data wins)")
    s.add_argument("files", nargs="+")
    s.set_defaults(fn=cmd_import_csv)

    s = sub.add_parser("export-csv", help="write the shareable CSV dataset")
    s.add_argument("out")
    s.set_defaults(fn=cmd_export_csv)

    def add_filters(sp):
        sp.add_argument("--alliance", action="append", help="alliance name (repeatable); 'none' = unallied")
        sp.add_argument("--player", action="append", help="player name (repeatable)")
        sp.add_argument("--tribe", action="append", help="tribe name or id (repeatable)")
        sp.add_argument("--min-pop", type=int)
        sp.add_argument("--max-pop", type=int)
        sp.add_argument("--name", help="village name contains")
        sp.add_argument("--kind", choices=["village", "oasis", "free-oasis", "all"], default="village",
                        help="oasis = owned oases; free-oasis = unowned (map default: all)")
        sp.add_argument("--of", metavar="SPEC", help="centre for distance filters: x|y, vid:N or a village name")
        sp.add_argument("--within", type=float, metavar="FIELDS", help="only villages within this distance of --of")
        sp.add_argument("--min-dist", type=float, metavar="FIELDS", help="only villages at least this far from --of")

    s = sub.add_parser("list", help="table of villages, filtered and sorted")
    add_filters(s)
    s.add_argument("--sort", choices=sorted(query.SORTS), help="default: dist if --of, else pop")
    s.add_argument("--limit", type=int)
    s.add_argument("--csv", action="store_true")
    s.set_defaults(fn=cmd_list)

    s = sub.add_parser("summary", help="totals grouped by alliance, player or tribe")
    add_filters(s)
    s.add_argument("--by", choices=["alliance", "player", "tribe"], default="alliance")
    s.add_argument("--limit", type=int)
    s.set_defaults(fn=cmd_summary)

    s = sub.add_parser("map", help="ASCII map of the filtered villages (letter per alliance)")
    add_filters(s)
    s.add_argument("--radius", type=int, help="tiles each way from the centre (default 20 with --of, else fit; max 75)")
    s.add_argument("--context", action="store_true", help="also show villages that don't match the filters as '+'")
    s.add_argument("--wide", action="store_true", help="two columns per tile (squarer on most terminals)")
    s.add_argument("--color", choices=["auto", "always", "never"], default="auto",
                   help="ANSI colour (auto: only on a terminal; honours NO_COLOR)")
    s.add_argument("--max-age", type=float, metavar="HOURS",
                   help="treat map captures older than this as unknown (default: any age counts)")
    s.set_defaults(fn=cmd_map, kind="all")

    s = sub.add_parser("find", help="look up villages: x|y, vid:N, player:Name, alliance:Name or village name")
    s.add_argument("specs", nargs="+")
    s.set_defaults(fn=cmd_find)

    s = sub.add_parser("units", help="print the tribe/unit speed table")
    s.add_argument("--tribe")
    s.set_defaults(fn=cmd_units)

    for kind in ("attackers", "targets"):
        s = sub.add_parser(kind, aliases=[kind[:-1]], help=f"manage the saved {kind} list used by 'plan'")
        s.add_argument("action", choices=["add", "remove", "list", "clear"])
        s.add_argument("specs", nargs="*", help="x|y, vid:N, player:Name or village name (';' separates several)")
        if kind == "attackers":
            s.add_argument("--unit", help="unit for these villages (default: catapult speed); name, 'A+B' or role:ram")
            s.add_argument("--ts", type=int, help="Tournament Square level of these villages")
        else:
            s.add_argument("--bump", metavar="[+-]M:SS",
                           help="land this target earlier/later than the operation landing time, e.g. --bump=-5:00")
            s.set_defaults(unit=None, ts=None)
        if kind == "attackers":
            s.set_defaults(bump=None)
        s.set_defaults(fn=cmd_list_edit, kind_name=kind)

    s = sub.add_parser("plan", help="sending times for the saved attackers x targets to land at one moment")
    s.add_argument("--land", required=True, help="landing time 'YYYY-MM-DD HH:MM:SS' (game time)")
    s.add_argument("--unit", default="role:catapult", help="default unit (default: role:catapult)")
    s.add_argument("--tribe", help="tribe for attackers not in the database (name or id)")
    s.add_argument("--ts-level", type=int, default=0, help="default Tournament Square level of attackers")
    s.add_argument("--troop-speed", type=float, help="troop speed multiplier (default from servers.json)")
    s.add_argument("--csv", action="store_true")
    s.add_argument("--color", choices=["auto", "always", "never"], default="auto", help="colour the warnings")
    s.set_defaults(fn=cmd_plan)

    s = sub.add_parser("travel", help="travel times for every attacker x target combination")
    s.add_argument("--from", dest="attackers", action="append", metavar="SPEC",
                   help="attacking village(s); repeatable or ';'-separated")
    s.add_argument("--from-file", dest="attackers_file", action="append", metavar="FILE",
                   help="lines of: spec[,unit[,ts_level]]")
    s.add_argument("--to", dest="targets", action="append", metavar="SPEC")
    s.add_argument("--to-file", dest="targets_file", action="append", metavar="FILE")
    s.add_argument("--unit", default="role:catapult",
                   help="unit name, 'A+B' for a mixed army (slowest wins), or role:ram|catapult|chief|settler|scout "
                        "(default: role:catapult)")
    s.add_argument("--tribe", help="tribe for attackers not in the database (name or id)")
    s.add_argument("--ts-level", type=int, default=0, help="default Tournament Square level of attackers")
    s.add_argument("--troop-speed", type=float, help="troop speed multiplier (default from servers.json)")
    s.add_argument("--land", help="landing time 'YYYY-MM-DD HH:MM:SS' (game time) -> adds departure times")
    s.add_argument("--csv", action="store_true", help="CSV output")
    s.set_defaults(fn=cmd_travel)
    return p


_SPEC_FLAGS = ("--from", "--to", "--of", "--bump")


def _protect_negative_coords(argv):
    """argparse reads `--to -66|46` as a flag; rewrite it to `--to=-66|46`."""
    out, i = [], 0
    while i < len(argv):
        if argv[i] in _SPEC_FLAGS and i + 1 < len(argv):
            out.append(f"{argv[i]}={argv[i + 1]}")
            i += 2
        else:
            out.append(argv[i])
            i += 1
    return _protect_list_specs(out)


_NEG_SPEC = re.compile(r"^-\d+\s*[|,]")


def _protect_list_specs(argv):
    """`attackers add -74|76`: argparse would read the spec as a flag; a leading space makes it a plain value."""
    for i, tok in enumerate(argv):
        if tok in ("attackers", "targets", "attacker", "target"):
            return argv[:i + 1] + [" " + t if _NEG_SPEC.match(t) else t for t in argv[i + 1:]]
    return argv


def main(argv=None):
    argv = _protect_negative_coords(list(sys.argv[1:] if argv is None else argv))
    args = build_parser().parse_args(argv)
    try:
        args.fn(args)
    except (importers.ImportError_, ValueError, OSError) as e:
        raise SystemExit(f"error: {e}")
