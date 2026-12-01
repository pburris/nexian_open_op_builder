import csv
import datetime as dt
import tempfile
import unittest
from pathlib import Path

from nexian import db, importers, query, travel, units, viz

FIX = Path(__file__).parent / "fixtures"


N = 244      # villages + oases in the sample capture


def FIXTURE_TEXT():
    return (FIX / "map_viewport_zoom2_sample.json").read_text(encoding="utf-8")


def load_map():
    return importers.parse_map_viewport((FIX / "map_viewport_zoom2_sample.json").read_text(encoding="utf-8"))


class Travel(unittest.TestCase):
    def test_distance_wraps(self):
        self.assertAlmostEqual(travel.distance(-149, 0, 150, 0), 1)       # across the edge
        self.assertAlmostEqual(travel.distance(0, 0, 3, 4), 5)

    def test_plain_time(self):
        # Legionnaire speed 6, x3 server = 18 fields/h; 36 fields = 2h
        self.assertEqual(travel.travel_seconds(36, 6, 3), 7200)

    def test_tournament_square_only_beyond_30(self):
        self.assertEqual(travel.travel_seconds(30, 6, 3, ts_level=10), travel.travel_seconds(30, 6, 3))
        # 60 fields at 18/h, TS10 (+100%): 30/18 h + 30/36 h = 2.5h
        self.assertAlmostEqual(travel.travel_seconds(60, 6, 3, ts_level=10), 9000)

    def test_matrix_is_full_product(self):
        a = [{"x": 0, "y": 0, "label": f"a{i}", "speed": 4, "unit": "Ram", "ts_level": 0} for i in range(3)]
        t = [{"x": 10, "y": 0, "label": f"t{i}"} for i in range(4)]
        rows = travel.matrix(a, t, land=dt.datetime(2026, 12, 1, 18, 0, 0))
        self.assertEqual(len(rows), 12)
        self.assertEqual(rows[0]["depart"], "2026-12-01 15:30:00")      # 10 fields / 4 per h = 2.5h


class Units(unittest.TestCase):
    def test_lookup_and_mixed_army(self):
        self.assertEqual(units.find_unit("teutons", "role:ram").speed, 4)
        self.assertEqual(units.find_unit(1, "Caesar's Rider").speed, 10)
        slow, _ = units.slowest(2, "Paladin+Catapult")
        self.assertEqual(slow.name, "Catapult")
        with self.assertRaises(ValueError):
            units.find_unit(2, "Legionnaire")

    def test_every_tribe_has_ten_units(self):
        self.assertTrue(all(len(t.units) == 10 for t in units.TRIBES.values()))


class MapImport(unittest.TestCase):
    def test_parse_sample(self):
        recs = load_map()
        self.assertEqual(len(recs), 5 + 239)                       # 5 villages + 7 owned + 232 free oases
        d = next(r for r in recs if r["name"] == "Demerit")
        self.assertEqual((d["vid"], d["x"], d["y"], d["pop"], d["tribe"], d["player"]),
                         (67877, -74, 76, 854, 2, "BlackBart"))
        self.assertEqual(sum(r["kind"] == "oasis" for r in recs), 239)
        self.assertEqual(sum(r["kind"] == "oasis" and r["player"] == "" for r in recs), 232)    # free
        self.assertEqual(d["alliance"], "⚔ ☠ ⚔")              # zero-width space stripped

    def test_vid_formula_matches_game(self):
        for r in load_map():
            self.assertEqual(importers.coords_to_vid(r["x"], r["y"]), r["vid"])

    def test_wrong_response_gives_hint(self):
        with self.assertRaises(importers.ImportError_) as cm:
            importers.parse_map_viewport('{"ok":true,"data":{"marks":[]}}')
        self.assertIn("marks", str(cm.exception))

    def test_no_duplicates_and_staleness(self):
        conn = db.connect(":memory:")

        def run(when, mutate=None):
            counts = {"new": 0, "changed": 0, "unchanged": 0, "stale": 0}
            for r in load_map():
                r = dict(r)
                if mutate and r["name"] == "Demerit":
                    r.update(mutate)
                counts[db.upsert_village(conn, "s1", r.pop("vid"), r.pop("x"), r.pop("y"), when, "t", **r)] += 1
            return counts

        self.assertEqual(run("2026-11-30T10:00:00Z")["new"], N)
        self.assertEqual(run("2026-11-30T11:00:00Z"), {"new": 0, "changed": 0, "unchanged": N, "stale": 0})
        self.assertEqual(run("2026-11-30T12:00:00Z", {"pop": 900, "alliance": "NEW"})["changed"], 1)
        self.assertEqual(conn.execute("SELECT COUNT(*) FROM villages").fetchone()[0], N)
        self.assertEqual(conn.execute("SELECT COUNT(*) FROM village_log").fetchone()[0], 2)
        # an older capture imported late does not roll data back
        self.assertEqual(run("2026-11-30T09:00:00Z")["stale"], N)
        self.assertEqual(conn.execute("SELECT pop FROM villages WHERE vid=67877").fetchone()[0], 900)

    def test_csv_roundtrip_merges(self):
        a, b = db.connect(":memory:"), db.connect(":memory:")
        for r in load_map():
            r = dict(r)
            db.upsert_village(a, "s1", r.pop("vid"), r.pop("x"), r.pop("y"), "2026-11-30T10:00:00Z", "t", **r)
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "out.csv"
            db.record_coverage(a, "s1", importers.viewport_coverage(FIXTURE_TEXT()), "2026-11-30T10:00:00Z", "t")
            self.assertEqual(db.export_csv(a, p), N)
            self.assertTrue(db.coverage_path(p).exists())
            first = db.import_csv(b, p)
            self.assertEqual((first["new"], first["coverage windows"]), (N, 1))
            self.assertEqual(b.execute("SELECT COUNT(*) FROM coverage").fetchone()[0], 1)
            self.assertEqual(db.import_csv(b, p)["unchanged"], N)
        self.assertEqual(b.execute("SELECT pop FROM villages WHERE name='Demerit'").fetchone()[0], 854)


class Browse(unittest.TestCase):
    def setUp(self):
        self.conn = db.connect(":memory:")
        profile, _ = importers.parse_profile((FIX / "profile_real_trimmed.html").read_text(encoding="utf-8"))
        for r in load_map() + profile:
            r = dict(r)
            db.upsert_village(self.conn, "s1", r.pop("vid"), r.pop("x"), r.pop("y"), "2026-11-30T10:00:00Z", "t", **r)

    def names(self, **kw):
        return sorted(r["name"] for r in query.fetch(self.conn, "s1", **kw))

    def test_alliance_and_population_filters(self):
        self.assertEqual(len(query.fetch(self.conn, "s1", alliances=["wc"])), 10)            # case-insensitive
        self.assertEqual(self.names(min_pop=800), ["0000", "Demerit", "R1"])
        self.assertEqual(self.names(min_pop=700, max_pop=800, alliances=["WC"]), ["000 Doggo", "R2"])
        self.assertEqual(len(query.fetch(self.conn, "s1", alliances=["none"])), 0)
        self.assertEqual(len(query.fetch(self.conn, "s1", kind="oasis")), 7)               # owned only
        self.assertEqual(len(query.fetch(self.conn, "s1", kind="free-oasis")), 232)
        self.assertEqual(len(query.fetch(self.conn, "s1", kind="all")), 244 + 10 - 0)    # + Kino's 10 villages

    def test_distance_filters_use_the_wrapping_map(self):
        got = query.fetch(self.conn, "s1", center=(-74, 76), within=10)
        self.assertEqual(sorted(r["name"] for r in got), ["Demerit", "Hard to Port", "Hoist da Colors", "Widdershins"])
        self.assertEqual(min(r["dist"] for r in got), 0)
        far = query.fetch(self.conn, "s1", center=(-74, 76), min_dist=100, alliances=["WC"])
        self.assertNotIn("R3", [r["name"] for r in far])        # R3 (-68|123) is only 47 away
        # R3 at y=123 and R2 at y=-125 are 52 apart across the map edge, not 248
        self.assertLess(query.fetch(self.conn, "s1", name="R3", center=(-40, -125))[0]["dist"], 60)

    def test_summary(self):
        g = query.summarize(query.fetch(self.conn, "s1"), "alliance")
        self.assertEqual([(x["group"], x["villages"], x["pop"]) for x in g], [("WC", 10, 5475), ("\u2694 \u2620 \u2694", 5, 2435)])

    def test_ascii_map(self):
        rows = query.fetch(self.conn, "s1", center=(-74, 76), within=10)
        out = viz.render_map(rows, (-74, 76), 8)
        lines = out.splitlines()
        grid = [l for l in lines if l[:5].strip().lstrip("-").isdigit()]
        self.assertEqual(len(grid), 17)                                    # radius 8 -> 17 rows
        self.assertEqual(grid[8][6 + 8], "@")                        # centre row, centre column
        self.assertEqual(sum(l[6:].count("A") for l in grid), 3)         # the other three (centre village shows as @)
        self.assertIn("4 of 4 in view", out)
        wide = viz.render_map(rows, (-74, 76), 8, wide=True)
        self.assertGreater(len(wide.splitlines()[1]), len(lines[1]))

    def test_wrap_coord_matches_game(self):
        self.assertEqual([viz.wrap_coord(c) for c in (150, 151, -149, -150, 300)], [150, -149, -149, 150, 0])


class Coverage(unittest.TestCase):
    def setUp(self):
        self.conn = db.connect(":memory:")
        self.cov = importers.viewport_coverage(FIXTURE_TEXT())
        db.record_coverage(self.conn, "s1", self.cov, "2026-11-30T10:00:00Z", "t")

    def test_window_read_from_response(self):
        self.assertEqual(self.cov, {"cx": -74, "cy": 76, "dx_lo": -30, "dx_hi": 30, "dy_lo": -30, "dy_hi": 30})

    def test_recording_is_idempotent_and_keeps_newest(self):
        db.record_coverage(self.conn, "s1", self.cov, "2026-11-30T12:00:00Z", "t")
        db.record_coverage(self.conn, "s1", self.cov, "2026-11-30T08:00:00Z", "t")
        rows = self.conn.execute("SELECT captured_at FROM coverage").fetchall()
        self.assertEqual([r[0] for r in rows], ["2026-11-30T12:00:00Z"])

    def test_covered_tiles(self):
        xs, ys = viz.window_axes((-74, 76), 40)
        got = query.covered_tiles(self.conn, "s1", xs, ys)
        self.assertEqual(len(got), 61 * 61)
        self.assertIn((-44, 76), got)
        self.assertNotIn((-43, 76), got)                       # one tile past the captured window
        self.assertEqual(query.covered_tiles(self.conn, "s1", xs, ys, max_age_hours=1), set())   # long stale

    def test_window_across_the_map_edge(self):
        conn = db.connect(":memory:")
        db.record_coverage(conn, "s1", {"cx": 150, "cy": 0, "dx_lo": -2, "dx_hi": 2, "dy_lo": 0, "dy_hi": 0}, "x", "t")
        xs, ys = viz.window_axes((150, 0), 4)
        self.assertEqual(sorted(x for x, _ in query.covered_tiles(conn, "s1", xs, ys)), [-149, -148, 148, 149, 150])

    def test_unknown_is_grey_or_blank(self):
        rows = []
        xs, ys = viz.window_axes((-74, 76), 40)
        covered = query.covered_tiles(self.conn, "s1", xs, ys)
        plain = viz.render_map(rows, (-74, 76), 40, covered=covered, color=False)
        coloured = viz.render_map(rows, (-74, 76), 40, covered=covered, color=True)
        self.assertNotIn("\x1b[", plain)
        self.assertNotIn(viz.UNKNOWN_COLOR, plain)
        self.assertIn(viz.UNKNOWN_COLOR, coloured)
        top = [l for l in plain.splitlines() if l.startswith("  116 ")][0]     # y=116 is above the captured window
        self.assertEqual(top.strip(), "116")                                   # a whole row of blanks
        mid = [l for l in plain.splitlines() if l.startswith("   76 ")][0]
        self.assertEqual(mid[6 + 10:6 + 71].count(viz.EMPTY) + mid[6 + 10:6 + 71].count(viz.CENTER_EMPTY), 61)
        self.assertEqual(mid[6:6 + 10].strip(), "")                            # west of the window: blank
        self.assertIn("map data for 3721 of 6561", plain)

    def test_colour_per_alliance_and_none_means_all_known(self):
        rows = query.fetch(db_with_map(), "s1")
        out = viz.render_map(rows, (-74, 76), 8, color=True)
        self.assertIn("\x1b[38;5;", out)
        self.assertNotIn(viz.UNKNOWN_COLOR, out)                              # covered=None: nothing is unknown
        self.assertNotIn("map data for", out)


def db_with_map():
    conn = db.connect(":memory:")
    for r in load_map():
        r = dict(r)
        db.upsert_village(conn, "s1", r.pop("vid"), r.pop("x"), r.pop("y"), "2026-11-30T10:00:00Z", "t", **r)
    return conn


class Oases(unittest.TestCase):
    def test_free_and_owned_oases_get_different_glyphs(self):
        rows = query.fetch(db_with_map(), "s1", kind="all", center=(-74, 76), within=10)
        out = viz.render_map(rows, (-74, 76), 10)
        grid = "\n".join(l[6:] for l in out.splitlines() if l[:5].strip().lstrip("-").isdigit())
        self.assertIn(viz.FREE_OASIS, grid)
        self.assertIn(viz.OASIS, grid)
        self.assertIn("free oasis", out)

    def test_owner_clears_when_oasis_is_abandoned(self):
        conn = db.connect(":memory:")
        db.upsert_village(conn, "s1", 5, 0, 0, "2026-11-30T10:00:00Z", "t", kind="oasis", player="Bob", alliance="X")
        db.upsert_village(conn, "s1", 5, 0, 0, "2026-11-30T11:00:00Z", "t", kind="oasis", player="", alliance="")
        self.assertEqual(len(query.fetch(conn, "s1", kind="free-oasis")), 1)


class Specs(unittest.TestCase):
    def test_coordinate_spellings(self):
        from nexian import cli
        conn = db.connect(":memory:")
        cases = {"0|0": (0, 0), "(0|0)": (0, 0), "0,0": (0, 0), "0 0": (0, 0), "(0, 0)": (0, 0),
                 "-5,3": (-5, 3), "( -5 | 3 )": (-5, 3), "-74|76": (-74, 76), "10 -20": (10, -20)}
        for spec, want in cases.items():
            p = cli.resolve(conn, "s1", spec, 300)[0]
            self.assertEqual((p["x"], p["y"]), want, spec)

    def test_comma_coordinates_in_attacker_lists(self):
        from nexian import cli
        self.assertEqual(cli._read_list(["-74,76,Paladin,5"], None), [("-74|76", "Paladin", 5)])
        self.assertEqual(cli._read_list(["Demerit,Paladin"], None), [("Demerit", "Paladin", None)])

    def test_empty_window_points_at_nearest_village(self):
        rows = query.fetch(db_with_map(), "s1")
        out = viz.render_map(rows, (0, 0), 5)
        self.assertIn("0 of 5 in view", out)
        self.assertIn("the nearest is", out)
        self.assertIn("try --radius", out)


class Profile(unittest.TestCase):
    def load(self):
        return importers.parse_profile((FIX / "profile_real_trimmed.html").read_text(encoding="utf-8"))

    def test_real_profile_page(self):
        recs, info = self.load()
        self.assertEqual(info, {"player": "Kino", "alliance": "WC", "tribe": 2})
        self.assertEqual(len(recs), 10)
        self.assertEqual(sum(r["pop"] for r in recs), 5475)                 # the page's own Population total
        self.assertEqual((recs[0]["vid"], recs[0]["x"], recs[0]["y"], recs[0]["name"]), (87571, -9, -30, "R1"))
        self.assertTrue(all(importers.coords_to_vid(r["x"], r["y"]) == r["vid"] for r in recs))
        self.assertEqual(recs[2]["name"], "000 Doggo")                      # "(Capital)" label not in the name

    def test_wrong_page_gives_hint(self):
        with self.assertRaises(importers.ImportError_):
            importers.parse_profile("<html><body>nothing</body></html>")

    def test_profile_fills_but_does_not_wipe_map_data(self):
        conn = db.connect(":memory:")
        recs, _ = self.load()
        # pretend the map already knew one of Kino's villages, with a population the profile will update
        db.upsert_village(conn, "s1", 87571, -9, -30, "2026-11-30T10:00:00Z", "map", kind="village", name="R1",
                          player="Kino", alliance="WC", tribe=2, pop=800, terrain="b10")
        for r in recs:
            r = dict(r)
            db.upsert_village(conn, "s1", r.pop("vid"), r.pop("x"), r.pop("y"), "2026-11-30T11:00:00Z", "profile", **r)
        self.assertEqual(conn.execute("SELECT COUNT(*) FROM villages").fetchone()[0], 10)   # no duplicate
        row = conn.execute("SELECT pop, terrain, tribe FROM villages WHERE vid=87571").fetchone()
        self.assertEqual(tuple(row), (840, "b10", 2))                       # pop updated, terrain kept


if __name__ == "__main__":
    unittest.main()


class PlanLists(unittest.TestCase):
    def test_list_add_replace_remove(self):
        import tempfile, os
        from nexian import lists
        path = os.path.join(tempfile.mkdtemp(), "l.json")
        self.assertTrue(lists.add(path, "s1", "attackers", "1|2"))
        self.assertFalse(lists.add(path, "s1", "attackers", "1|2", ts=5))   # same spec: replaced, not duplicated
        self.assertEqual(lists.get(path, "s1", "attackers"), [{"spec": "1|2", "unit": None, "ts": 5}])
        self.assertTrue(lists.remove(path, "s1", "attackers", "1|2"))
        self.assertEqual(lists.get(path, "s1", "attackers"), [])

    def test_matrix_carries_player_and_departure(self):
        from nexian import travel
        import datetime as dt
        a = [{"x": 0, "y": 0, "speed": 10, "label": "A", "unit": "Catapult", "player": "P"}]
        rows = travel.matrix(a, [{"x": 30, "y": 0, "label": "T"}], 300, 1.0, dt.datetime(2026, 1, 1, 12))
        self.assertEqual((rows[0]["player"], rows[0]["duration"], rows[0]["depart"]), ("P", "3:00:00", "2026-01-01 09:00:00"))

    def test_warnings(self):
        from nexian import travel
        def row(player, depart):
            return {"player": player, "depart": depart}
        rows = [row("A", "2026-01-01 10:00:00"), row("A", "2026-01-01 10:02:59"), row("A", "2026-01-01 10:06:00"),
                row("B", "2026-01-01 10:00:30"), row("B", "2026-01-01 06:00:00"), row("C", "2026-01-01 10:30:00"),
                row("C", "2026-01-01 11:00:00")]
        travel.flag_sends(rows)
        levels = [[l for l, _ in r["warnings"]] for r in rows]
        # A: first two are 2m59s apart (yellow), the third is 3m01s after the second (fine); B differs by hours, not close
        self.assertEqual(levels[:3], [["yellow"], ["yellow"], []])
        self.assertEqual(levels[3], [])            # same player as the 06:00 send, but 4h apart
        self.assertEqual(levels[4], ["red"])       # median is 10:02:59; 06:00 is about 4h early
        self.assertEqual(levels[5:], [[], []])

    def test_bump(self):
        from nexian import travel
        import datetime as dt
        self.assertEqual([travel.parse_bump(t) for t in ("-5:00", "+0:30", "2", "1:00:00", "-0:10")],
                         [-300, 30, 120, 3600, -10])
        self.assertEqual(travel.fmt_bump(-300), "-5:00")
        with self.assertRaises(ValueError):
            travel.parse_bump("abc")
        a = [{"x": 0, "y": 0, "speed": 10, "label": "A", "unit": "Catapult", "player": "P"}]
        t = [{"x": 30, "y": 0, "label": "T", "bump": -300}]
        r = travel.matrix(a, t, 300, 1.0, dt.datetime(2026, 1, 1, 12))[0]
        self.assertEqual((r["landing"], r["depart"]), ("2026-01-01 11:55:00", "2026-01-01 08:55:00"))
