"""Command line interface:  python -m nexian <command> --help"""
import argparse
import csv
import datetime as dt
import json
import os
import re
import sys
from pathlib import Path

from . import db, importers, travel, units

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_DB = ROOT / "data" / "nexian.db"
_XY = re.compile(r"^\(?\s*(-?\d+)\s*\|\s*(-?\d+)\s*\)?$")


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
        recs = importers.parse_map_viewport(Path(path).read_text(encoding="utf-8"), cfg["map_size"])
        when = a.captured_at or _mtime_iso(path)
        counts = {"new": 0, "changed": 0, "unchanged": 0, "stale": 0}
        for r in recs:
            r = dict(r)
            counts[db.upsert_village(conn, a.server, r.pop("vid"), r.pop("x"), r.pop("y"), when,
                                     "map_viewport", **r)] += 1
        conn.commit()
        print(f"{path}: {len(recs)} occupied tiles -> {_summary(counts)}")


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
    print(f"wrote {n} rows to {a.out}")


# ---- lookups -----------------------------------------------------------------------------------

def resolve(conn, server, spec, map_size):
    """Turn one spec into a list of {x, y, label, tribe}.

    Forms: "x|y"  |  "vid:123"  |  "player:Name"  |  "alliance:Name"  |  village name.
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


# ---- travel ------------------------------------------------------------------------------------

def cmd_travel(a):
    conn = db.connect(a.db)
    cfg = server_cfg(a.server, a.troop_speed, a.map_size)
    default_tribe = units.tribe_id(a.tribe) if a.tribe else None
    froms = _read_list(a.attackers, a.attackers_file)
    tos = _read_list(a.targets, a.targets_file)
    if not froms or not tos:
        raise SystemExit("need at least one attacker (--from / --from-file) and one target (--to / --to-file)")

    attackers = []
    for spec, unit_name, ts in froms:
        for p in resolve(conn, a.server, spec, cfg["map_size"]):
            tribe = p["tribe"] or _player_tribe(conn, a.server, p.get("player")) or default_tribe
            if not tribe:
                raise SystemExit(f"tribe of {p['label']} is unknown; pass --tribe <name|id>")
            slow, parts = units.slowest(tribe, unit_name or a.unit)
            attackers.append({"x": p["x"], "y": p["y"], "label": p["label"], "speed": slow.speed,
                              "unit": "+".join(u.name for u in parts),
                              "ts_level": ts if ts is not None else a.ts_level})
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

    s = sub.add_parser("find", help="look up villages: x|y, vid:N, player:Name, alliance:Name or village name")
    s.add_argument("specs", nargs="+")
    s.set_defaults(fn=cmd_find)

    s = sub.add_parser("units", help="print the tribe/unit speed table")
    s.add_argument("--tribe")
    s.set_defaults(fn=cmd_units)

    s = sub.add_parser("travel", help="travel times for every attacker x target combination")
    s.add_argument("--from", dest="attackers", action="append", metavar="SPEC",
                   help="attacking village(s); repeatable or ';'-separated")
    s.add_argument("--from-file", dest="attackers_file", action="append", metavar="FILE",
                   help="lines of: spec[,unit[,ts_level]]")
    s.add_argument("--to", dest="targets", action="append", metavar="SPEC")
    s.add_argument("--to-file", dest="targets_file", action="append", metavar="FILE")
    s.add_argument("--unit", default="role:ram",
                   help="unit name, 'A+B' for a mixed army (slowest wins), or role:ram|catapult|chief|settler|scout")
    s.add_argument("--tribe", help="tribe for attackers not in the database (name or id)")
    s.add_argument("--ts-level", type=int, default=0, help="default Tournament Square level of attackers")
    s.add_argument("--troop-speed", type=float, help="troop speed multiplier (default from servers.json)")
    s.add_argument("--land", help="landing time 'YYYY-MM-DD HH:MM:SS' (game time) -> adds departure times")
    s.add_argument("--csv", action="store_true", help="CSV output")
    s.set_defaults(fn=cmd_travel)
    return p


_SPEC_FLAGS = ("--from", "--to")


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
    return out


def main(argv=None):
    argv = _protect_negative_coords(list(sys.argv[1:] if argv is None else argv))
    args = build_parser().parse_args(argv)
    try:
        args.fn(args)
    except (importers.ImportError_, ValueError) as e:
        raise SystemExit(f"error: {e}")
