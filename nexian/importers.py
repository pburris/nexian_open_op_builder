"""Parsers that turn saved game data into village records (dicts). No database access here."""
import html as html_mod
import json
import re


class ImportError_(Exception):
    pass


_INVISIBLE = re.compile("[\u200b-\u200d\u2060\ufeff]")


def clean(text):
    """Drop zero-width characters (the game puts some in alliance names) and tidy whitespace."""
    return " ".join(_INVISIBLE.sub("", text).split()) if isinstance(text, str) else text


def coords_to_vid(x, y, map_size=300):
    """Same formula as coordsToVid() in the game's nexian-map.js."""
    return (x % map_size) * map_size + (y % map_size) + 1


def parse_map_viewport(text, map_size=300):
    """Parse the JSON answer of `action=map_viewport` (ajax_nexian_tools.php), zoom 0-2.

    Tile layout: "x,y": [vid, css, hasPlayer, isOasis, tribe, pop, village, player, alliance]
    (5 fields for empty land / free oases). Occupied tiles and free oases are returned; empty land is not.
    """
    try:
        j = json.loads(text)
    except ValueError as e:
        raise ImportError_(f"not JSON ({e}). Save the *Response* body of the map_viewport request.")
    if not isinstance(j, dict) or not j.get("ok"):
        raise ImportError_("response has no ok:true")
    if "tiles" not in j:
        what = "map_mark_list (your own marks)" if "data" in j and "marks" in j.get("data", {}) else \
               "the zoom=3 whole-world grid (no player/village names)" if "grid" in j else "something else"
        raise ImportError_(f"no 'tiles' in this response; it looks like {what}. "
                           "Need the map_viewport response with zoom=0, 1 or 2.")
    out = []
    for key, v in j["tiles"].items():
        oasis = str(v[1]).startswith("o")
        if len(v) < 9 or not v[2]:
            if oasis and v[0]:
                # free oasis: no owner. '' (not None) so a later capture of an abandoned oasis clears the owner.
                x, y = (int(p) for p in key.split(","))
                out.append({"vid": v[0], "x": x, "y": y, "kind": "oasis", "terrain": v[1], "tribe": None,
                            "pop": None, "name": "", "player": "", "alliance": ""})
            continue
        x, y = (int(p) for p in key.split(","))
        out.append({
            "vid": v[0] or coords_to_vid(x, y, map_size), "x": x, "y": y,
            "kind": "oasis" if oasis else "village", "terrain": v[1],
            "tribe": None if oasis else v[4], "pop": None if oasis else v[5],
            "name": clean(v[6]), "player": clean(v[7]), "alliance": clean(v[8]),
        })
    return out


def viewport_coverage(text, map_size=300):
    """The window of tiles a map_viewport response describes, as offsets from its centre.

    Every tile in the window is present in the answer (empty land included), so this is what lets us tell
    "known empty" from "never captured". Offsets are wrap-aware so a window over the map edge is fine.
    """
    j = json.loads(text)
    cx, cy = j["cx"], j["cy"]

    def delta(a, b):
        d = (a - b) % map_size
        return d - map_size if d > map_size // 2 else d
    dxs, dys = [], []
    for key in j["tiles"]:
        x, y = (int(p) for p in key.split(","))
        dxs.append(delta(x, cx))
        dys.append(delta(y, cy))
    return {"cx": cx, "cy": cy, "dx_lo": min(dxs), "dx_hi": max(dxs), "dy_lo": min(dys), "dy_hi": max(dys)}


# --- player profile page (profile.php?uid=N) -----------------------------------------------------
# Written against a real saved page. Relevant markup:
#   <table id="profile"> ... <span class="nx-pr-word">player </span>NAME ...
#       <tr class="nx-pr-tribe nx-pr-t2"><th>Tribe:</th><td>Teutons</td></tr>
#       <tr class="nx-pr-ally"> ... <a href=".../alliance.php?id=5">TAG</a>
#   <table id="villages"> rows: <td class="nam"><a href="village3.php?id=VID">NAME</a>
#       <td class="hab">POP</td> <td class="aligned_coords"><div class="cox">(-9</div>...<div class="coy">-30)</div>

_TR = re.compile(r"<tr\b[^>]*>(.*?)</tr>", re.S | re.I)
_VROW = re.compile(
    r'village3\.php\?id=(\d+)[^>]*>(.*?)</a>.*?class="hab"[^>]*>\s*([\d.,]*).*?'
    r'class="cox"[^>]*>\s*\(?\s*(-?\d+).*?class="coy"[^>]*>\s*(-?\d+)', re.S | re.I)


def _text(fragment):
    return clean(html_mod.unescape(re.sub(r"<[^>]+>", " ", fragment)))


def parse_profile(html, player=None, map_size=300):
    """Return (records, info) for a saved player profile page. Every record carries the player's tribe."""
    m = re.search(r'<table[^>]*\bid="villages"[^>]*>(.*?)</table>', html, re.S | re.I)
    if not m:
        raise ImportError_("no villages table (id=\"villages\") on this page; save a profile.php?uid=N page")
    if not player:
        m_name = re.search(r'class="nx-pr-word"[^>]*>.*?</span>(.*?)(?:<span|</th>)', html, re.S | re.I)
        player = _text(m_name.group(1)) if m_name else None
        player = re.sub(r"[\u2605\u2606]+$", "", player or "").strip() or None
    if not player:
        raise ImportError_("could not find the player name on the page; pass it explicitly (--player)")

    tribe = None
    m_tribe = re.search(r'nx-pr-tribe[^"]*\bnx-pr-t(\d+)', html)
    if m_tribe:
        tribe = int(m_tribe.group(1))
    alliance = None
    m_ally = re.search(r'class="nx-pr-ally"[^>]*>(.*?)</tr>', html, re.S | re.I)
    if m_ally:
        link = re.search(r"<a\b[^>]*>(.*?)</a>", m_ally.group(1), re.S)
        alliance = _text(link.group(1)) if link else ""     # row present but no link: no alliance

    out = []
    for row in _TR.findall(m.group(1)):
        r = _VROW.search(row)
        if not r:
            continue
        vid, name, pop, x, y = int(r.group(1)), _text(r.group(2)), r.group(3), int(r.group(4)), int(r.group(5))
        out.append({"vid": vid, "x": x, "y": y, "kind": "village", "name": name or None, "player": player,
                    "tribe": tribe, "alliance": alliance, "pop": int(re.sub(r"\D", "", pop)) if pop else None})
    if not out:
        raise ImportError_("villages table found but no village rows could be read")
    return out, {"player": player, "alliance": alliance, "tribe": tribe}
