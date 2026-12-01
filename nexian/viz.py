"""Text output: aligned tables and an ASCII map. Pure functions returning strings."""

from .travel import distance

EMPTY, UNALLIED, CONTEXT, OASIS, FREE_OASIS, CENTER_EMPTY, CENTER_VILLAGE = "·", "#", "+", "o", "~", "X", "@"
UNKNOWN_COLOR = "░"      # grey shade block; plain (no-colour) output uses a blank instead
_LETTERS = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz"

# 256-colour foregrounds that stay readable on dark and light terminals; cycled per alliance rank
_PALETTE = [33, 208, 34, 201, 178, 99, 37, 160, 70, 130, 105, 167]
_GREY, _DIM, _RESET, _BOLD = "\x1b[38;5;244m", "\x1b[2m", "\x1b[0m", "\x1b[1m"


def _fg(n):
    return f"\x1b[38;5;{n}m"


def table(headers, rows):
    """Left-aligned text table; rows are lists of values."""
    rows = [["" if v is None else str(v) for v in r] for r in rows]
    widths = [max(len(h), *(len(r[i]) for r in rows)) if rows else len(h) for i, h in enumerate(headers)]
    lines = ["  ".join(h.upper().ljust(w) for h, w in zip(headers, widths)).rstrip()]
    lines += ["  ".join(v.ljust(w) for v, w in zip(r, widths)).rstrip() for r in rows]
    return "\n".join(lines)


def wrap_coord(c, size=300):
    """Same wrap as the game's wrapCoord(): range -(size/2 - 1) .. size/2."""
    c %= size
    return c - size if c > size // 2 else c


def wrap_delta(a, b, size=300):
    d = (a - b) % size
    return d - size if d > size // 2 else d


def window_axes(center, radius, map_size=300):
    """(xs west->east, ys north->south) of the tiles drawn for this centre and radius."""
    cx, cy = center
    return ([wrap_coord(cx + d, map_size) for d in range(-radius, radius + 1)],
            [wrap_coord(cy + d, map_size) for d in range(radius, -radius - 1, -1)])


def render_map(rows, center, radius, map_size=300, context=(), wide=False, covered=None, color=False):
    """ASCII map, north up, `center` in the middle, `radius` tiles each way.

    rows    : villages to draw, one letter per alliance (A = largest by population), # = no alliance, o = oasis
    context : other villages drawn as '+' so you can see where the filtered ones sit
    covered : set of (x, y) tiles that some capture has seen. Tiles outside it are "unknown" and drawn as
              grey blocks (or blanks without colour); covered tiles with nothing on them are drawn as a dot.
              None means coverage is not tracked: every tile counts as known.
    color   : emit ANSI colour codes
    """
    cx, cy = center
    shown = {(r["x"], r["y"]): r for r in rows}
    ctx = {(r["x"], r["y"]) for r in context}

    # letters and colours by total population of the alliance among the villages drawn
    pop = {}
    for r in rows:
        if r["kind"] == "village" and r.get("alliance"):
            pop[r["alliance"]] = pop.get(r["alliance"], 0) + (r["pop"] or 0)
    ranked = sorted(pop, key=lambda a: (-pop[a], a.lower()))
    letter = {a: (_LETTERS[i] if i < len(_LETTERS) else "*") for i, a in enumerate(ranked)}
    hue = {a: _fg(_PALETTE[i % len(_PALETTE)]) + _BOLD for i, a in enumerate(ranked)}

    def paint(text, style):
        return f"{style}{text}{_RESET}" if color and style else text

    centre_xy = (wrap_coord(cx, map_size), wrap_coord(cy, map_size))
    unknown_cell = UNKNOWN_COLOR if color else " "

    def glyph(x, y):
        r = shown.get((x, y))
        if (x, y) == centre_xy:
            return paint(CENTER_VILLAGE if r or (x, y) in ctx else CENTER_EMPTY, _BOLD + "\x1b[7m")
        if r:
            if r["kind"] == "oasis":
                return paint(OASIS, _fg(71)) if r.get("player") else paint(FREE_OASIS, _fg(65))
            a = r.get("alliance")
            return paint(letter.get(a, UNALLIED), hue.get(a, _BOLD))
        if (x, y) in ctx:
            return paint(CONTEXT, _fg(250))
        if covered is not None and (x, y) not in covered:
            return paint(unknown_cell, _GREY)
        return paint(EMPTY, _DIM)

    xs, ys = window_axes(center, radius, map_size)
    step = 2 if wide else 1
    header = [" "] * (len(xs) * step)
    for i, x in enumerate(xs):
        if x % 10 == 0:
            for j, ch in enumerate(str(x)):
                if i * step + j < len(header):
                    header[i * step + j] = ch
    lines = [" " * 6 + "".join(header).rstrip()]
    for y in ys:
        # a trailing pad after each glyph keeps --wide square; plain-mode blanks are rstripped per line
        cells = "".join(glyph(x, y) + (" " if wide else "") for x in xs)
        lines.append(f"{y:>5} " + (cells if color else cells.rstrip()))

    tiles = len(xs) * len(ys)
    known = sum(1 for x in xs for y in ys if covered is None or (x, y) in covered or (x, y) in shown)
    in_view = sum(1 for r in rows
                  if abs(wrap_delta(r["x"], cx, map_size)) <= radius and abs(wrap_delta(r["y"], cy, map_size)) <= radius)
    note = f"{in_view} of {len(rows)} in view" + ("; the rest are outside this window, try --of / --radius"
                                                  if in_view < len(rows) else "")
    legend = [f"centre {cx}|{cy}  radius {radius}  ({note})"]
    if rows and in_view == 0:
        near = min(rows, key=lambda r: distance(cx, cy, r["x"], r["y"], map_size))
        d = distance(cx, cy, near["x"], near["y"], map_size)
        what = near.get("name") or near.get("player") or "village"
        legend.append(f"no matching villages in this window; the nearest is {what} at {near['x']}|{near['y']}, "
                      f"{d:.0f} fields away (try --radius {int(d) + 2})")
    if covered is not None:
        legend.append(f"map data for {known} of {tiles} tiles in view ({100 * known // tiles}%); "
                      f"{paint(unknown_cell if color else '(blank)', _GREY)} = not captured yet")
    legend.append(f"{paint(CENTER_VILLAGE, _BOLD + chr(27) + '[7m')} centre village  "
                  f"{paint(CENTER_EMPTY, _BOLD + chr(27) + '[7m')} centre (empty)  "
                  f"{paint(UNALLIED, _BOLD)} no alliance  {paint(OASIS, _fg(71))} owned oasis  {paint(FREE_OASIS, _fg(65))} free oasis  "
                  f"{paint(CONTEXT, _fg(250))} other village (not matching filters)  "
                  f"{paint(EMPTY, _DIM)} known empty")
    for a in ranked[:len(_LETTERS) + 1]:
        n = sum(1 for r in rows if r.get("alliance") == a and r["kind"] == "village")
        legend.append(f"  {paint(letter[a], hue[a])}  {a}  ({n} villages, pop {pop[a]})")
    return "\n".join(lines + [""] + legend)
