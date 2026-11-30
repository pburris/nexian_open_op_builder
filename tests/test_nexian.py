import csv
import datetime as dt
import tempfile
import unittest
from pathlib import Path

from nexian import db, importers, travel, units

FIX = Path(__file__).parent / "fixtures"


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
        self.assertEqual(len(recs), 12)
        d = next(r for r in recs if r["name"] == "Demerit")
        self.assertEqual((d["vid"], d["x"], d["y"], d["pop"], d["tribe"], d["player"]),
                         (67877, -74, 76, 854, 2, "BlackBart"))
        self.assertEqual(sum(r["kind"] == "oasis" for r in recs), 7)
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

        self.assertEqual(run("2026-11-30T10:00:00Z")["new"], 12)
        self.assertEqual(run("2026-11-30T11:00:00Z"), {"new": 0, "changed": 0, "unchanged": 12, "stale": 0})
        self.assertEqual(run("2026-11-30T12:00:00Z", {"pop": 900, "alliance": "NEW"})["changed"], 1)
        self.assertEqual(conn.execute("SELECT COUNT(*) FROM villages").fetchone()[0], 12)
        self.assertEqual(conn.execute("SELECT COUNT(*) FROM village_log").fetchone()[0], 2)
        # an older capture imported late does not roll data back
        self.assertEqual(run("2026-11-30T09:00:00Z")["stale"], 12)
        self.assertEqual(conn.execute("SELECT pop FROM villages WHERE vid=67877").fetchone()[0], 900)

    def test_csv_roundtrip_merges(self):
        a, b = db.connect(":memory:"), db.connect(":memory:")
        for r in load_map():
            r = dict(r)
            db.upsert_village(a, "s1", r.pop("vid"), r.pop("x"), r.pop("y"), "2026-11-30T10:00:00Z", "t", **r)
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "out.csv"
            self.assertEqual(db.export_csv(a, p), 12)
            self.assertEqual(db.import_csv(b, p)["new"], 12)
            self.assertEqual(db.import_csv(b, p)["unchanged"], 12)
        self.assertEqual(b.execute("SELECT pop FROM villages WHERE name='Demerit'").fetchone()[0], 854)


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
