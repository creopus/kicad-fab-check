"""The rules that explain a layer difference, and other checks on KiCad's own Gerber files.

A difference patch (a box in reference coordinates, and which file has the extra ink) is not a fault when:
  outline        the reference draws the board outline on this layer (the design file says so), and the patch lies
                 wholly within a band round KiCad's outline
  mask corner    a corner of a rectangular pad's mask opening: KiCad grows the pad by its mask expansion with rounded
                 corners, the reference with square ones; only the corner sliver differs
  inside a hole  (copper and mask layers) the patch lies wholly inside a drilled hole or slot: the drill removes
                 that copper or mask, so the two files make the same board there (paste is not covered: paste
                 printed over a hole is a real difference)
  explained      the design file explains it: a layer (or every layer), optionally a region and which file has it,
                 and the reason
Anything else is listed.
"""
import re

OUTLINE = "the reference draws the board outline on this layer (its Gerber setup); not a board feature"
CORNER = ("a corner of a rectangular pad's mask opening: KiCad grows the pad by its mask expansion with rounded corners, "
          "the reference with square ones")
INSIDE_HOLE = "inside a drilled hole or slot: the drill removes that {what}, so both files make the same board there"


def bounds(path):
    """xmin, ymin, xmax, ymax of every coordinate of a Gerber file, in mm"""
    s = open(path, encoding="latin-1").read()
    fs = re.search(r"%FS[LT]?AX(\d)(\d)Y(\d)(\d)\*", s)
    k = 10.0 ** -int(fs.group(2)) if fs else 1e-6
    u = 25.4 if ("%MOIN" in s[:5000] or "*MOIN*" in s[:5000]) else 1.0
    xs, ys = [], []
    for m in re.finditer(r"X(-?\d+)Y(-?\d+)", s):
        xs.append(int(m.group(1)) * k * u)
        ys.append(int(m.group(2)) * k * u)
    return min(xs), min(ys), max(xs), max(ys)


def flashes(path):
    """[(x, y, (aperture template, [parameters in mm]))]: every flash of a Gerber file, outside regions"""
    s = open(path, encoding="latin-1").read()
    fs = re.search(r"%FS[LT]?AX(\d)(\d)Y(\d)(\d)\*", s)
    assert fs, f"{path}: no format statement"
    k = 10.0 ** -int(fs.group(2))
    u = 25.4 if ("%MOIN" in s[:5000] or "*MOIN*" in s[:5000]) else 1.0
    aps = {}
    for m in re.finditer(r"%ADD(\d+)([A-Za-z_][\w.$]*),?([^*]*)\*%", s):
        aps[int(m.group(1))] = (m.group(2), [float(v) * u for v in m.group(3).split("X") if v.strip()])
    out, ap, x, y, region = [], None, 0.0, 0.0, False
    for st in re.sub(r"%[^%]*%", "", s).split("*"):
        st = st.strip()
        if st in ("G36", "G37"):
            region = st == "G36"
            continue
        m = re.match(r"(?:G54)?D(\d+)$", st)
        if m and int(m.group(1)) >= 10:
            ap = int(m.group(1))
            continue
        m = re.match(r"(?:G0?[123])?(?:X(-?\d+))?(?:Y(-?\d+))?(?:I-?\d+)?(?:J-?\d+)?D0?([123])$", st)
        if m:
            if m.group(1):
                x = int(m.group(1)) * k * u
            if m.group(2):
                y = int(m.group(2)) * k * u
            if m.group(3) == "3" and not region:
                out.append((x, y, aps.get(ap)))
    return out


def rounded_corners(mask_gerber, slack=0.02):
    """Where KiCad's mask openings are rounder than a square-cornered opening: the corner of every rounded-rectangle
    flash (KiCad's opening of a rectangular pad grown by its expansion r), grown by the slack (2 px at 100 px/mm),
    prepared for containment tests; None when there are none"""
    from shapely import affinity
    from shapely.geometry import Polygon
    from shapely.ops import unary_union
    from shapely.prepared import prep
    pieces = []
    for x, y, ap in flashes(mask_gerber):
        if not ap or ap[0] != "RoundRect" or len(ap[1]) < 9 or ap[1][0] <= 0:
            continue
        p = ap[1]
        core = Polygon([(p[i], p[i + 1]) for i in range(1, 9, 2)])
        if not core.is_valid or core.area <= 0:
            continue
        # square corners (mitre) less KiCad's round ones: a sliver at each corner, whose bounding square is the corner
        slivers = core.buffer(p[0], join_style="mitre").difference(core.buffer(p[0], 64))
        g = unary_union([s.minimum_rotated_rectangle for s in getattr(slivers, "geoms", [slivers]) if not s.is_empty])
        if len(p) > 9 and p[9]:
            g = affinity.rotate(g, p[9], origin=(0, 0))
        pieces.append(affinity.translate(g, x, y))
    return prep(unary_union(pieces).buffer(slack)) if pieces else None


def classify(explain, layer, bbox, kind, corners=None):
    """Why a difference patch is not a fault, or None. bbox in reference mm; kind "r" reference only, "c" KiCad only,
    "o" the reference's outline, "h" wholly inside a drilled hole or slot (lib/gerber_diff.py marks these, pixel by
    pixel, on the layers it is given the drill for: copper and mask); corners: rounded_corners() of KiCad's file on a
    mask layer; explain: the design file's [[explain]] entries"""
    x0, y0, x1, y1 = bbox
    cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
    if kind == "o":
        return OUTLINE
    if kind == "h":
        return INSIDE_HOLE.format(what="copper" if layer.endswith(".Cu") else "mask")
    if kind == "r" and corners is not None:
        from shapely.geometry import box
        if corners.contains(box(x0, y0, x1, y1)):
            return CORNER
    for e in explain:
        if e.get("check", "layers") != "layers" or e.get("layer", "*") not in (layer, "*"):
            continue
        side = e.get("side")
        if side and side != ("reference" if kind == "r" else "board"):
            continue
        rx0, ry0, rx1, ry1 = e.get("region", [-1e9, -1e9, 1e9, 1e9])
        if rx0 <= cx <= rx1 and ry0 <= cy <= ry1:
            return e["reason"]
    return None


def tiny_features(path, limit=0.01):
    """Flashes and tracks drawn with a round aperture under `limit` mm: no fab can make them, and in a converted
    design they usually stand in for something the import could not represent. KiCad selects a 0 mm aperture
    before each filled region; region outlines are not features of their own and are skipped."""
    text = open(path, encoding="latin-1").read()
    small = {int(m.group(1)): float(m.group(2)) for m in re.finditer(r"%ADD(\d+)C,([\d.]+)\*%", text)
             if float(m.group(2)) < limit}
    used, cur, region = {}, None, False
    for line in text.splitlines():
        s = line.strip()
        if s in ("G36*", "G37*"):
            region = s == "G36*"
            continue
        m = re.fullmatch(r"(?:G54)?D(\d+)\*", s)
        if m and int(m.group(1)) >= 10:
            cur = int(m.group(1))
            continue
        if not region and cur in small and re.search(r"D0[13]\*$", s):
            used[cur] = used.get(cur, 0) + 1
    return [f"D{c} ({small[c]} mm) used {n} times" for c, n in sorted(used.items())]
