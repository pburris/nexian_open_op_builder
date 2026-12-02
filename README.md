# nexian_open_op_builder (NOOB)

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

## 3. Browse and visualize

All three commands share the same filters: `--alliance` (repeatable; `none` = unallied), `--player`,
`--tribe`, `--min-pop`, `--max-pop`, `--name` (contains), `--kind village|oasis|free-oasis|all` (default `village`; `oasis` = owned, `free-oasis` = unowned), and a distance
filter `--of <village or x|y>` (`x|y`, `x,y` or `x y`, quoted; the point does not need a village on it) with `--within N` / `--min-dist N` (wrap-aware).

```
python -m nexian list --of Demerit --within 30                 # table, nearest first
python -m nexian list --alliance WC --min-pop 500 --sort pop   # --csv for a spreadsheet
python -m nexian summary --by alliance                         # or player / tribe: villages, players, pop
python -m nexian map --of Demerit --radius 20 --context        # ASCII map, north up
```
On the map, each alliance gets a letter and a colour (A = largest by population), `#` is unallied, `@` the
centre, `+` (with `--context`) villages that don't match your filters, `o` owned oases, `~` free oases. The map shows villages and oases by default (`--kind village` for villages only). `--wide` doubles the
columns for a squarer picture. Without `--of` the map fits itself around the results (capped at radius 75).

**Known vs unknown areas.** Every `import-map` also records which window of the map the capture covered.
Tiles inside a captured window with nothing on them are drawn as a dim `·` (known empty). Tiles never
captured are a grey `░` in colour mode, or a blank with `--color never`, and the legend reports what
percentage of the view you have data for. `--max-age HOURS` treats older captures as unknown again (new
villages appear over time). Coverage travels with the shared dataset: `export-csv villages.csv` also
writes `villages_coverage.csv`, and `import-csv villages.csv` reads it back if it sits alongside.
Captures imported before coverage tracking existed have no window recorded; re-import them (safe, no
duplicates) to add it. Villages that came from a profile page are drawn, but don't mark the area around them as known.

`--color auto` (default) only colours a real terminal and honours `NO_COLOR`; use `always` when piping
into `less -R`, or `never`.

## 4. Travel times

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

## Planning a coordinated attack

Build a short list of attackers and a short list of targets (saved in `data/lists.json`, so share that file
with your team if you like), then ask for sending times for one landing moment:

```
python -m nexian attackers add "-74|76" "player:Kino"      # x|y, vid:N, player:Name or a village name
python -m nexian attackers add "-24|48" --ts 5             # optional Tournament Square level / --unit
python -m nexian targets add "6|18" "0|1"
python -m nexian attackers list                            # also: remove <spec>, clear
python -m nexian plan --land "2026-12-05 20:00:00"         # add --csv for a spreadsheet
```

Every attacker x target pair is calculated at **catapult speed** by default (`--unit role:ram`, a unit name or
`A+B` overrides it). The output has one section per attacking player, each sorted by sending time, with the
columns attacking village, target, distance, travel time, sending time. The landing time is in game time.

`plan` adds a WARNING column: a yellow ⚠ when one player has two sends less than 3 minutes apart (both rows are
flagged), and a red ⚠ when a send is 2 hours or more before the median send time of the whole operation. The
warning text is also printed without colour and included in `--csv`. The thresholds are `CLOSE_SECONDS` and
`EARLY_SECONDS` in `nexian/travel.py`.

**Landing offsets per target.** Give a target its own landing time relative to the operation landing time with
`--bump` (minutes:seconds, or hours:minutes:seconds; a bare number is minutes):

```
python -m nexian targets add "-66|46" --bump=-5:00     # lands 5 min before the op landing time
python -m nexian targets add "6|18" --bump=+0:30       # lands 30 s after it
```

Re-adding a target replaces its offset (`--bump=0` clears it). `target` and `attacker` work as singular aliases.
When any target has an offset, the plan table gets a LANDING column, and sending times, the 3-minute check and the
median are all based on the offset landing times.
