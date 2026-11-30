"""SQLite store. One row per (server, vid); re-importing the same village updates it, never duplicates."""
import csv
import datetime as dt
import sqlite3
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS villages (
    server TEXT NOT NULL, vid INTEGER NOT NULL, x INTEGER NOT NULL, y INTEGER NOT NULL,
    kind TEXT, name TEXT, player TEXT, alliance TEXT, tribe INTEGER, pop INTEGER, terrain TEXT,
    first_seen TEXT, last_seen TEXT, source TEXT,
    PRIMARY KEY (server, vid)
);
CREATE INDEX IF NOT EXISTS villages_xy ON villages (server, x, y);
CREATE INDEX IF NOT EXISTS villages_player ON villages (server, player);
CREATE TABLE IF NOT EXISTS village_log (
    server TEXT, vid INTEGER, seen_at TEXT, field TEXT, old TEXT, new TEXT
);
CREATE TABLE IF NOT EXISTS coverage (
    server TEXT NOT NULL, cx INTEGER NOT NULL, cy INTEGER NOT NULL,
    dx_lo INTEGER NOT NULL, dx_hi INTEGER NOT NULL, dy_lo INTEGER NOT NULL, dy_hi INTEGER NOT NULL,
    captured_at TEXT, source TEXT,
    PRIMARY KEY (server, cx, cy, dx_lo, dx_hi, dy_lo, dy_hi)
);
CREATE VIEW IF NOT EXISTS players AS
    SELECT server, player, MAX(alliance) AS alliance, COUNT(*) AS villages, SUM(pop) AS pop
    FROM villages WHERE kind = 'village' AND player <> '' GROUP BY server, player;
"""

FIELDS = ("kind", "name", "player", "alliance", "tribe", "pop", "terrain")
CSV_COLUMNS = ("server", "vid", "x", "y") + FIELDS + ("first_seen", "last_seen")


def now_iso():
    return dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def connect(path):
    if str(path) != ":memory:":
        Path(path).parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA)
    return conn


def upsert_village(conn, server, vid, x, y, captured_at, source, first_seen=None, **fields):
    """Insert or update one village. Returns 'new', 'changed', 'unchanged' or 'stale'.

    Fields passed as None mean "not known from this source" and never overwrite stored values;
    '' means "known to be empty" (e.g. left the alliance) and does.
    A capture older than what is stored is ignored ('stale'), so files can be imported in any order.
    """
    fields = {k: v for k, v in fields.items() if k in FIELDS and v is not None}
    row = conn.execute("SELECT * FROM villages WHERE server=? AND vid=?", (server, vid)).fetchone()
    if row is None:
        cols = ["server", "vid", "x", "y", "first_seen", "last_seen", "source"] + list(fields)
        vals = [server, vid, x, y, first_seen or captured_at, captured_at, source] + list(fields.values())
        conn.execute(f"INSERT INTO villages ({','.join(cols)}) VALUES ({','.join('?' * len(cols))})", vals)
        return "new"
    if row["last_seen"] and captured_at < row["last_seen"]:
        if first_seen and (not row["first_seen"] or first_seen < row["first_seen"]):
            conn.execute("UPDATE villages SET first_seen=? WHERE server=? AND vid=?", (first_seen, server, vid))
        return "stale"
    changes = {k: v for k, v in fields.items() if row[k] != v}
    for k, v in changes.items():
        if row[k] is not None:  # first fill of an empty field is not a "change" worth logging
            conn.execute("INSERT INTO village_log VALUES (?,?,?,?,?,?)",
                         (server, vid, captured_at, k, str(row[k]), str(v)))
    sets = dict(changes, last_seen=captured_at, source=source)
    if first_seen and (not row["first_seen"] or first_seen < row["first_seen"]):
        sets["first_seen"] = first_seen
    conn.execute(f"UPDATE villages SET {','.join(k + '=?' for k in sets)} WHERE server=? AND vid=?",
                 list(sets.values()) + [server, vid])
    return "changed" if changes else "unchanged"


COVERAGE_COLUMNS = ("server", "cx", "cy", "dx_lo", "dx_hi", "dy_lo", "dy_hi", "captured_at")


def record_coverage(conn, server, cov, captured_at, source):
    """Remember that the window `cov` (see importers.viewport_coverage) was captured, so empty tiles in it
    count as known-empty rather than unknown. Re-capturing the same window keeps the newest time."""
    key = (server, cov["cx"], cov["cy"], cov["dx_lo"], cov["dx_hi"], cov["dy_lo"], cov["dy_hi"])
    row = conn.execute("SELECT captured_at FROM coverage WHERE server=? AND cx=? AND cy=? AND dx_lo=? AND dx_hi=? "
                       "AND dy_lo=? AND dy_hi=?", key).fetchone()
    if row is None:
        conn.execute("INSERT INTO coverage VALUES (?,?,?,?,?,?,?,?,?)", key + (captured_at, source))
    elif (row[0] or "") < captured_at:
        conn.execute("UPDATE coverage SET captured_at=?, source=? WHERE server=? AND cx=? AND cy=? AND dx_lo=? "
                     "AND dx_hi=? AND dy_lo=? AND dy_hi=?", (captured_at, source) + key)


def coverage_path(path):
    """Coverage rides in a sibling file: villages.csv -> villages_coverage.csv"""
    path = Path(path)
    return path.with_name(path.stem + "_coverage" + path.suffix)


def export_csv(conn, path, server=None):
    q, args = "SELECT * FROM villages", ()
    if server:
        q, args = q + " WHERE server=?", (server,)
    rows = conn.execute(q + " ORDER BY server, x, y", args).fetchall()
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(CSV_COLUMNS)
        for r in rows:
            w.writerow(["" if r[c] is None else r[c] for c in CSV_COLUMNS])
    q2, a2 = "SELECT * FROM coverage", ()
    if server:
        q2, a2 = q2 + " WHERE server=?", (server,)
    with open(coverage_path(path), "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(COVERAGE_COLUMNS)
        for r in conn.execute(q2 + " ORDER BY server, cx, cy", a2):
            w.writerow([r[c] for c in COVERAGE_COLUMNS])
    return len(rows)


def import_csv(conn, path):
    """Merge a CSV made by export_csv (someone else's dataset). Newest last_seen wins per village."""
    counts = {"new": 0, "changed": 0, "unchanged": 0, "stale": 0}
    with open(path, newline="", encoding="utf-8") as f:
        for r in csv.DictReader(f):
            def num(k):
                return int(r[k]) if r.get(k, "") != "" else None
            fields = {k: r.get(k, "") for k in ("kind", "name", "player", "alliance", "terrain")}
            fields["tribe"], fields["pop"] = num("tribe"), num("pop")
            res = upsert_village(conn, r["server"], int(r["vid"]), int(r["x"]), int(r["y"]),
                                 r.get("last_seen") or now_iso(), "csv",
                                 first_seen=r.get("first_seen") or None, **fields)
            counts[res] += 1
    cov = coverage_path(path)
    if cov.exists():
        with open(cov, newline="", encoding="utf-8") as f:
            n = 0
            for r in csv.DictReader(f):
                record_coverage(conn, r["server"], {k: int(r[k]) for k in COVERAGE_COLUMNS[1:7]},
                                r.get("captured_at") or now_iso(), "csv")
                n += 1
        counts["coverage windows"] = n
    conn.commit()
    return counts
