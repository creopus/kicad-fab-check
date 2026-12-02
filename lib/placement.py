"""Compare a board's placement (KiCad's own position file) with a reference pick-and-place file.

Usage: python -I placement.py <reference file> <KiCad position file.csv>

A pick-and-place file is a table: comma- or tab-separated, or columns aligned with spaces under a header row. Lines
before the header row (a title block, say) are skipped. The header row is the first that names a designator, an x
and a y column. Names are matched without case, spaces, punctuation or a unit in brackets, among those most tools
write (NAMES below); a design file can name others. Units: as given, else as the header states them ("X(mm)",
"Units used: mm", "(mil)"), else millimetres. A value may carry its own unit ("12.5mm", "500mil").

  parts      the same designators in both files
  side       the same side
  position   each part in the same place within 0.01 mm, once one offset is applied to the whole file: a pick-and-
             place file may count from another origin than the Gerbers, so the offset most parts share is taken, and
             reported
  rotation   one mapping per side fits every part: tools count bottom-side angles differently (the same, negated,
             180 minus, or plus 180 degrees); a part that does not fit is turned differently
"""
import csv
import re
import shlex
import statistics
import sys

NAMES = {
    "ref": ("designator", "ref", "refdes", "reference", "references", "part", "component", "comp", "partname"),
    "x": ("x", "posx", "centerx", "centrex", "midx", "refx", "locationx", "positionx", "xpos", "xlocation",
          "xcoord", "symx"),
    "y": ("y", "posy", "centery", "centrey", "midy", "refy", "locationy", "positiony", "ypos", "ylocation",
          "ycoord", "symy"),
    "rot": ("rotation", "rot", "angle", "orientation", "rotate", "symrotate"),
    "side": ("side", "layer", "tb", "boardside", "placement", "mirror", "mirrored", "symmirror"),
}
UNITS = {"mm": 1.0, "millimeters": 1.0, "millimetres": 1.0, "mil": 0.0254, "mils": 0.0254, "thou": 0.0254,
         "in": 25.4, "inch": 25.4, "inches": 25.4, "um": 0.001, "microns": 0.001}
TWO_WORD = ("mid", "ref", "pad", "center", "centre", "pos", "location", "position", "sym")
MAPS = {"the same": lambda a: a, "negated": lambda a: -a, "180 minus": lambda a: 180 - a,
        "plus 180": lambda a: a + 180}
TOL = 0.01      # mm


def norm(name):
    return re.sub(r"[^a-z0-9]", "", re.sub(r"\([^)]*\)", "", name.lower()))


def _unit_in(text):
    m = re.search(r"\(\s*(mm|mils?|thou|in|inch|inches|um|microns)\s*\)", text, re.I)
    return UNITS[m.group(1).lower()] if m else None


def _header_cells(line):
    """(cells, kind, starts): the header split as a CSV, TSV or space-aligned row; starts of the aligned columns"""
    if "," in line:
        return [c.strip() for c in next(csv.reader([line]))], "csv", None
    if "\t" in line:
        return [c.strip() for c in line.split("\t")], "tsv", None
    cells, starts = [], []
    toks = [(m.start(), m.group()) for m in re.finditer(r"\S+", line)]
    i = 0
    while i < len(toks):
        s, t = toks[i]
        if i + 1 < len(toks) and norm(t) in TWO_WORD and norm(toks[i + 1][1]) in ("x", "y"):
            cells.append(t + " " + toks[i + 1][1])
            starts.append(s)
            i += 2
            continue
        cells.append(t)
        starts.append(s)
        i += 1
    return cells, "aligned", starts


def _row_cells(line, kind, starts, n):
    if kind == "csv":
        return [c.strip() for c in next(csv.reader([line]))]
    if kind == "tsv":
        return [c.strip() for c in line.split("\t")]
    try:
        toks = shlex.split(line)
    except ValueError:
        toks = []
    if len(toks) == n:
        return toks
    bounds = list(starts) + [None]
    return [line[bounds[i]:bounds[i + 1]].strip() if bounds[i] < len(line) else "" for i in range(n)]


def _num(value, unit):
    m = re.match(r"\s*([-+]?(?:\d+\.?\d*|\.\d+))\s*([a-zA-Z]*)", value)
    if not m:
        return None
    u = UNITS.get(m.group(2).lower(), unit) if m.group(2) else unit
    return float(m.group(1)) * u


def _side(value, mirror_column):
    v = norm(value)
    if mirror_column:
        return "bottom" if v in ("yes", "y", "true", "1", "mirrored", "mirror") else "top"
    if v.startswith(("bot", "back", "solder")) or v in ("b", "bottomlayer", "bottomside"):
        return "bottom"
    return "top"


def read(path, columns=None, units=None):
    """{designator: {"x", "y" (mm), "rot" (degrees or None), "side"}} and notes on how the file was read.
    columns: {"ref"|"x"|"y"|"rot"|"side": header name} for names NAMES does not know; units: "mm", "mil", "in"..."""
    lines = open(path, encoding="utf-8-sig", errors="replace").read().splitlines()
    want = {k: ({norm(columns[k])} if columns and columns.get(k) else set(NAMES[k])) for k in NAMES}
    unit_line = None
    for i, line in enumerate(lines):
        m = re.search(r"units?(?:\s+used)?\s*[:=]\s*(mm|mils?|thou|inch(?:es)?|in|um|microns)\b", line, re.I)
        if m:
            unit_line = UNITS[m.group(1).lower()]
        if not line.strip():
            continue
        cells, kind, starts = _header_cells(line)
        names = [norm(c) for c in cells]
        idx = {k: next((j for j, nm in enumerate(names) if nm in want[k]), None) for k in NAMES}
        if idx["ref"] is None or idx["x"] is None or idx["y"] is None:
            continue
        unit = UNITS[units.lower()] if units else (_unit_in(cells[idx["x"]]) or unit_line or 1.0)
        mirror = names[idx["side"]] in ("mirror", "mirrored", "symmirror") if idx["side"] is not None else False
        parts = {}
        for row in lines[i + 1:]:
            if not row.strip():
                continue
            vals = _row_cells(row, kind, starts, len(cells))
            if len(vals) <= max(v for v in idx.values() if v is not None):
                continue
            ref = vals[idx["ref"]].strip().strip('"').upper()
            x, y = _num(vals[idx["x"]], unit), _num(vals[idx["y"]], unit)
            if not ref or x is None or y is None:
                continue
            rot = _num(vals[idx["rot"]], 1.0) if idx["rot"] is not None else None
            side = _side(vals[idx["side"]], mirror) if idx["side"] is not None else "top"
            parts[ref] = {"x": x, "y": y, "rot": rot, "side": side}
        notes = [f"{path}: header row {i + 1}, columns " + ", ".join(f"{k}={cells[j]!r}" for k, j in idx.items()
                                                                       if j is not None)
                 + f"; {len(parts)} parts; unit {unit:g} mm"]
        return parts, notes
    raise SystemExit(f"{path}: no header row naming a designator, an x and a y column; name them in the design file")


def angle_diff(a, b):
    return abs((a - b + 180) % 360 - 180)


def compare(ref, board, explained=None, tol=TOL, examples=8):
    """(ok, lines): the board's parts (KiCad's position file) against the reference's. explained: {designator:
    reason} for parts whose differences the design file explains."""
    explained = {k.upper(): v for k, v in (explained or {}).items()}
    lines = []
    only_r = sorted(set(ref) - set(board))
    only_b = sorted(set(board) - set(ref))
    both = sorted(set(ref) & set(board))
    ox = statistics.median(ref[r]["x"] - board[r]["x"] for r in both) if both else 0.0
    oy = statistics.median(ref[r]["y"] - board[r]["y"] for r in both) if both else 0.0
    moved = sorted(((max(abs(ref[r]["x"] - board[r]["x"] - ox), abs(ref[r]["y"] - board[r]["y"] - oy)), r)
                    for r in both), reverse=True)
    moved = [(d, r) for d, r in moved if d > tol]
    side = [r for r in both if ref[r]["side"] != board[r]["side"]]
    odd = []
    rot_lines = []
    for s in ("top", "bottom"):
        rs = [r for r in both if ref[r]["side"] == s == board[r]["side"]
              and ref[r]["rot"] is not None and board[r]["rot"] is not None]
        if not rs:
            continue
        fits = {name: {r for r in rs if angle_diff(board[r]["rot"], f(ref[r]["rot"])) < 0.5} for name, f in MAPS.items()}
        best = max(fits, key=lambda n: len(fits[n]))
        odd += [(r, s) for r in rs if r not in fits[best]]
        rot_lines.append(f"rotation, {s}: KiCad's angle is the reference's {best} for {len(fits[best])} of {len(rs)} parts")
    found = {"only in the reference": only_r, "only on the board": only_b, "moved": [r for _, r in moved],
             "other side": side, "turned differently": [r for r, _ in odd]}
    left = {k: [r for r in v if r not in explained] for k, v in found.items()}
    ok = not any(left.values())
    lines.append(f"parts: reference {len(ref)}, board {len(board)}; only in the reference {len(only_r)}, only on the board "
                 f"{len(only_b)}; offset of the reference file ({ox:.4f}, {oy:.4f}) mm; moved by more than "
                 f"{tol * 1000:g} um {len(moved)}; on the other side {len(side)}; turned differently {len(odd)}")
    lines += rot_lines
    dist = dict((r, d) for d, r in moved)
    for k, v in left.items():
        for r in v[:examples]:
            extra = ""
            if k == "moved":
                extra = f" by {dist[r] * 1000:.0f} um"
            elif k == "turned differently":
                extra = f": reference {ref[r]['rot']:g}, board {board[r]['rot']:g}"
            elif k == "other side":
                extra = f": reference {ref[r]['side']}, board {board[r]['side']}"
            lines.append(f"   {k}: {r}{extra}")
        if len(v) > examples:
            lines.append(f"   ... and {len(v) - examples} more {k}")
    shown = sorted({r for v in found.values() for r in v if r in explained})
    by_reason = {}
    for r in shown:
        by_reason.setdefault(explained[r], []).append(r)
    for reason, rs in by_reason.items():
        lines.append(f"   explained, {len(rs)} ({', '.join(rs[:12])}{', ...' if len(rs) > 12 else ''}): {reason}")
    return ok, lines


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    ref, notes_r = read(sys.argv[1])
    brd, notes_b = read(sys.argv[2])
    ok, lines = compare(ref, brd)
    print("\n".join(notes_r + notes_b + lines))
    print("RESULT:", "placement matches" if ok else "differences found")
