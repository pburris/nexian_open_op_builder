# nexian_ops

Local map dataset + travel-time / coordinated-attack planner for nexian.world.
Python 3.9+, standard library only. Nothing here talks to the game: you save data from your own
browser, and the tools read those files. (Game rule 2.1 forbids scripts that click/send/refresh for you.)

## 1. Get map data into the dataset

In the game open `map.php`, press F12 → **Network**, filter `ajax_nexian_tools`, pan/zoom the map,
click a request whose Payload says `action=map_viewport` (zoom 0-2), then **Response** tab → copy all →
save as a `.json` file (use `data/raw/`, which is git-ignored). Each capture covers ~61×61 fields.
Don't share raw HARs: they hold cookies and session keys. The response body alone is fine.

```
python -m nexian import-map data/raw/*.json                 # --server s1 is the default
python -m nexian import-profile data/raw/player.html         # experimental, see below
```
Re-importing is safe. Villages are keyed by (server, village id); the id is a function of the
coordinates, so it never changes. Unchanged rows just refresh `last_seen`; changes (owner, alliance,
name, population) update the row and are recorded in `village_log`. An older capture imported
after a newer one is ignored ("stale"), so import order doesn't matter.

**Profile pages**: save a player's `profile.php?uid=N` page (browser "Save page as", HTML only is enough) and
```
python -m nexian import-profile data/raw/Kino.html
```
It reads the player name, tribe, alliance and the full village list (id, name, population, coordinates), so
it also gives you every village of a player you haven't mapped yet, plus the tribe the travel command needs.
It only fills fields the page provides, never blanks what the map import knew, and matches existing villages
by id, so nothing is duplicated. Saved pages contain your session data: keep them in `data/raw/`.

## 2. Share the dataset

```
python -m nexian export-csv data/villages.csv        # commit/share this
python -m nexian import-csv  theirs.csv              # merge: newest last_seen wins per village
```

## 3. Travel times

```
python -m nexian units                               # the speed table
python -m nexian travel --from "player:BlackBart" --to "Tidewraith" --to "-66|46" --unit role:ram
python -m nexian travel --from-file attackers.txt --to-file targets.txt --land "2026-12-01 18:00:00"
```
Every attacker × every target is calculated. Village specs: `x|y` or `(x|y)`, `vid:123`, a village name,
`player:Name`, `alliance:Name` (expands to all their villages; needs them in the dataset).
Files have one spec per line: `spec[,unit[,tournament_square_level]]` (`#` comments). Inline `--from`
accepts the same, separated by `;`.
`--unit` is a unit name, `Paladin+Catapult` (mixed army moves at the slowest), or `role:ram|catapult|chief|scout|settler`.
Attacker tribe comes from the dataset (or another village of the same player); otherwise pass `--tribe`.
`--land` adds the departure time that makes every trip land at that moment. `--csv` for spreadsheets.

Formula: `hours = distance / (unit_speed × troop_speed)`; Tournament Square only speeds the part beyond
30 fields (+10% per level). Distance is Euclidean on the 300×300 wrapping map. Results round to the second.

## Things to verify before trusting an operation
- **Server troop speed** is in `data/servers.json`. `s1` is set to x3 on the *assumption* it is Prime Realm.
- **Speed unit** (fields/hour) is assumed; the manual doesn't say. Compare one `travel` result with the
  game's own distance calculator (`nexian_tools.php?tool=distance_calculator`) or a real march.
- **Unit-to-tribe table** (`nexian/units.py`) came from the manual's single flat table split into five
  blocks of ten; the page has no tribe headings. Teuton speeds match the expected values.
- Tribe ids (1 Romans, 2 Teutons, 3 Gauls, 6 Egyptians, 7 Huns) come from the map JS.
- Times are game server time; pass `--land` in that same clock.

Tests: `python -m unittest discover -s tests -t .`
