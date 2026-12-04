"""Which pads and holes the copper joins, in the reference's files and in KiCad's, and where the two differ.

Usage: python -I connectivity.py <job.json>

check.py writes the job (the copper layers in stack order, both sets of drill holes, the end points to compare, the
frame and the resolution) and reads the result: one JSON line, the last this prints.

  copper    each copper layer of both sets is drawn in one frame, as lib/gerber_diff.py draws it. Copper inside a
            non-plated hole or slot is removed (the drill takes it away), and with the design file's
            outline_on_all_layers so is everything within the band round the outline (the reference draws the
            outline on its copper layers too, and that line would join everything along the edge)
  joined    the connected pieces of copper on each layer, joined through every plated hole and slot: copper on any
            layer that reaches a plated hole's wall (to within 2 pixels) is joined through it. Each set's copper is
            joined by its own drill
  compared  the end points (the reference's plated holes, and the pads it flashes on its outer copper layers) each
            fall in one group of joined copper in each set. A group of the reference whose end points fall in two or
            more of the board's groups has lost a connection; a group of the board whose end points fall in two or
            more of the reference's is a short. An end point the reference has no copper under is left out
  overlap   the copper is also matched by where it lies, piece by piece. Each group holding end points has a
            counterpart in the other set: the group most of its end points fall in. A piece of the board's copper
            that lies mostly (more than half of the copper it shares with the reference, and at least 0.05 mm2) on
            copper of a reference group other than its own group's counterpart is copper on another group: a pour
            refilled on another net, say, even when no end point changes group. And the same the other way round.
            A pour edge that moved (KiCad's pour reaching a little into what the reference gives another net) is a
            sliver of a piece that lies mostly on its own group's copper, and is not one
  limit     a gap or a neck of a pixel or two is at the limit of the drawing. The comparison is repeated with the
            copper of both sets thinned by a pixel (necks up to two pixels wide part) and thickened by one (gaps up to
            two pixels wide close). A finding that does not appear in all three is uncertain: it hangs on a feature
            at the limit of the grid
  places    when a connection changed, each copper difference (copper one set has and the other lacks, after the
            layer check's noise filter) is judged. A reference-only patch in a group that lost a connection, touching
            copper of two or more of the board's groups, breaks a connection; a board-only patch in a group that is a
            short, touching copper of two or more of the reference's groups, makes it. When no connection changed, no
            copper difference changes one
"""
import collections
import importlib.util
import json
import math
import os
import sys
import time
from typing import Any

import numpy as np
from PIL import Image, ImageDraw
from scipy import ndimage

SQUARE = np.ones((3, 3), bool)
WALL_PX = 2                     # copper this close to a plated hole's wall (pixels) is joined through the hole
VARIANTS = ("drawn", "thinned", "thickened")
SIDES = ("reference", "board")
SHOW = 6                        # end points named per part of a finding
OVERLAP_MM2 = 0.05              # copper two groups share before they count as matched by overlap


def load_module(path, name):
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def peak_mb():
    """the process's peak memory in MB, where the system says"""
    try:
        if os.name == "nt":
            import ctypes
            from ctypes import wintypes

            class Counters(ctypes.Structure):
                _fields_ = [("cb", wintypes.DWORD), ("PageFaultCount", wintypes.DWORD)] + [
                    (n, ctypes.c_size_t) for n in ("PeakWorkingSetSize", "WorkingSetSize", "QuotaPeakPagedPoolUsage",
                                                   "QuotaPagedPoolUsage", "QuotaPeakNonPagedPoolUsage",
                                                   "QuotaNonPagedPoolUsage", "PagefileUsage", "PeakPagefileUsage")]
            c = Counters()
            c.cb = ctypes.sizeof(c)
            k32, psapi = ctypes.windll.kernel32, ctypes.windll.psapi
            k32.GetCurrentProcess.restype = wintypes.HANDLE
            psapi.GetProcessMemoryInfo.argtypes = [wintypes.HANDLE, ctypes.POINTER(Counters), wintypes.DWORD]
            if psapi.GetProcessMemoryInfo(k32.GetCurrentProcess(), ctypes.byref(c), c.cb):
                return round(c.PeakWorkingSetSize / 2 ** 20)
            return None
        import resource
        rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        return round(rss / (2 ** 20 if sys.platform == "darwin" else 2 ** 10))
    except Exception:
        return None


class Frame:
    def __init__(self, frame, S):
        self.xmin, self.ymin, self.xmax, self.ymax = frame
        self.S = S
        self.size = (int(round((self.xmax - self.xmin) * S)), int(round((self.ymax - self.ymin) * S)))   # W, H

    def px(self, x, y):
        """a point in mm as (column, row), continuous: pixel (c, r) spans [c, c + 1) x [r, r + 1)"""
        return (x - self.xmin) * self.S, (self.ymax - y) * self.S

    def box(self, sl):
        """a pair of slices (rows, columns) as [x0, y0, x1, y1] in mm"""
        return [round(self.xmin + sl[1].start / self.S, 3), round(self.ymax - sl[0].stop / self.S, 3),
                round(self.xmin + sl[1].stop / self.S, 3), round(self.ymax - sl[0].start / self.S, 3)]


def draw(gbras, path, fr):
    """a Gerber file in the frame, as lib/gerber_diff.py draws it: True where it has copper"""
    head = open(path, encoding="latin-1").read(4000)
    u = 25.4 if ("%MOIN" in head or "*MOIN*" in head) else 1.0
    img = gbras.render(path, lambda gx, gy: (gx - fr.xmin / u, fr.ymax / u - gy), fr.size, fr.S * u)
    m = np.array(img, dtype=bool)
    img.close()
    return m


def drill_mask(fr, holes, slots, grow_px=0.5):
    """True inside the given holes [(x, y, d)] and slots [(x0, y0, x1, y1, w)], grown by grow_px"""
    im = Image.new("1", fr.size, 0)
    dr = ImageDraw.Draw(im)
    for x, y, d in holes:
        r = d / 2 * fr.S + grow_px
        cx, cy = fr.px(x, y)
        dr.ellipse([cx - r, cy - r, cx + r, cy + r], fill=1)
    for x0, y0, x1, y1, w in slots:
        r = w / 2 * fr.S + grow_px
        (ax, ay), (bx, by) = fr.px(x0, y0), fr.px(x1, y1)
        dr.line([ax, ay, bx, by], fill=1, width=max(1, int(round(2 * r))))
        for cx, cy in ((ax, ay), (bx, by)):
            dr.ellipse([cx - r, cy - r, cx + r, cy + r], fill=1)
    m = np.array(im, dtype=bool)
    im.close()
    return m


def band_mask(gbras, path, fr, band_mm):
    """True within band_mm of what an outline Gerber draws (a square neighbourhood, as lib/gerber_diff.py uses)"""
    rb = max(1, int(round(band_mm * fr.S)))
    b = draw(gbras, path, fr).view(np.uint8)
    b = ndimage.maximum_filter1d(ndimage.maximum_filter1d(b, 2 * rb + 1, axis=0), 2 * rb + 1, axis=1)
    return b.view(bool)


def dilate(m):
    """m grown by one pixel in a 3 x 3 square (as ndimage.binary_dilation with a square structure, much faster)"""
    r = m.copy()
    r[:, 1:] |= m[:, :-1]
    r[:, :-1] |= m[:, 1:]
    c = r.copy()
    c[1:, :] |= r[:-1, :]
    c[:-1, :] |= r[1:, :]
    return c


def erode(m):
    """m shrunk by one pixel in a 3 x 3 square, the frame's edge counting as empty (as ndimage.binary_erosion)"""
    r = m.copy()
    r[:, 1:] &= m[:, :-1]
    r[:, :-1] &= m[:, 1:]
    r[:, 0] = r[:, -1] = False
    c = r.copy()
    c[1:, :] &= r[:-1, :]
    c[:-1, :] &= r[1:, :]
    c[0, :] = c[-1, :] = False
    return c


def label(m):
    """connected pieces (8-connected), in the smallest label type that holds them"""
    try:
        lab = np.empty(m.shape, np.uint16)
        ndimage.label(m, structure=SQUARE, output=lab)
        return lab
    except RuntimeError:
        lab, _ = ndimage.label(m, structure=SQUARE)  # type: ignore
        return lab


def labels_near(lab, cx, cy, rpx):
    """the labels of every copper pixel whose centre lies within rpx pixels of (cx, cy)"""
    H, W = lab.shape
    r = int(math.ceil(rpx)) + 1
    ix, iy = int(math.floor(cx)), int(math.floor(cy))
    x0, x1, y0, y1 = max(0, ix - r), min(W, ix + r + 1), max(0, iy - r), min(H, iy + r + 1)
    if x0 >= x1 or y0 >= y1:
        return []
    sub = lab[y0:y1, x0:x1]
    yy, xx = np.ogrid[y0:y1, x0:x1]
    v = sub[(xx + 0.5 - cx) ** 2 + (yy + 0.5 - cy) ** 2 <= rpx * rpx]
    v = v[v > 0]
    return np.unique(v).tolist() if v.size else []


def label_at(lab, cx, cy, reach=3):
    """the label under a point, or the commonest within reach pixels of it; 0 for none"""
    H, W = lab.shape
    ix, iy = int(math.floor(cx)), int(math.floor(cy))
    if 0 <= iy < H and 0 <= ix < W and lab[iy, ix]:
        return int(lab[iy, ix])
    sub = lab[max(0, iy - reach):iy + reach + 1, max(0, ix - reach):ix + reach + 1]
    v = sub[sub > 0]
    if not v.size:
        return 0
    vals, counts = np.unique(v, return_counts=True)
    return int(vals[counts.argmax()])


class Joined:
    """union-find over pieces of copper (layer, label) and plated holes ("h", i) and slots ("s", i)"""

    def __init__(self):
        self.up = {}

    def find(self, a):
        up = self.up
        root = a
        while up.get(root, root) != root:
            root = up[root]
        while a != root:
            nxt = up.get(a, a)
            up[a] = root
            a = nxt
        return root

    def join(self, a, b):
        ra, rb = self.find(a), self.find(b)
        if ra != rb:
            self.up[ra] = rb


def join_through_holes(joined, lab, li, drill, fr, touched):
    """join the pieces of layer li that reach a plated hole's or slot's wall; touched: the holes and slots that
    reach copper somewhere"""
    for i, (x, y, d) in enumerate(drill["plated_holes"]):
        cx, cy = fr.px(x, y)
        for lb in labels_near(lab, cx, cy, d / 2 * fr.S + WALL_PX):
            joined.join(("h", i), (li, lb))
            touched.add(("h", i))
    for i, (x0, y0, x1, y1, w) in enumerate(drill["plated_slots"]):
        (ax, ay), (bx, by) = fr.px(x0, y0), fr.px(x1, y1)
        n = max(1, int(math.hypot(bx - ax, by - ay)))
        found = set()
        for k in range(n + 1):
            found.update(labels_near(lab, ax + (bx - ax) * k / n, ay + (by - ay) * k / n, w / 2 * fr.S + WALL_PX))
        for lb in found:
            joined.join(("s", i), (li, lb))
            touched.add(("s", i))


def layer_patches(li, a, b, la, lb, fr):
    """every copper difference of one layer after the noise filter (a 3 x 3 opening, as the layer check uses):
    [li, kind ("r" reference only, "c" board only), box mm, area mm2, its own piece's label, the labels of the other
    set's copper it touches (within 2 pixels)]"""
    out = []
    mm2 = 1.0 / (fr.S * fr.S)
    for kind, own, other, lo, lt in (("r", a, b, la, lb), ("c", b, a, lb, la)):
        diff = dilate(erode(own & ~other))
        plab, _ = ndimage.label(diff, structure=SQUARE)  # type: ignore
        del diff
        for k, sl in enumerate(ndimage.find_objects(plab)):
            if sl is None:
                continue
            pix = plab[sl] == k + 1
            vals, counts = np.unique(lo[sl][pix], return_counts=True)
            keep = vals > 0
            mine = int(vals[keep][counts[keep].argmax()]) if keep.any() else 0
            H, W = plab.shape
            g = (slice(max(0, sl[0].start - 3), min(H, sl[0].stop + 3)), slice(max(0, sl[1].start - 3), min(W, sl[1].stop + 3)))
            near = dilate(dilate(plab[g] == k + 1))
            touch = lt[g][near]
            touch = np.unique(touch[touch > 0]).tolist()
            out.append([li, kind, fr.box(sl), round(float(pix.sum()) * mm2, 4), mine, touch])
        del plab
    return out


def overlap_pairs(la, lb, rows=1024, step=2):
    """{(reference label, board label): pixels where both have copper}, counted on every step-th row and column
    (scaled back up: enough for areas of OVERLAP_MM2 and more), in strips of rows"""
    out = collections.Counter()
    la, lb = la[::step, ::step], lb[::step, ::step]
    for r0 in range(0, la.shape[0], rows):
        a, b = la[r0:r0 + rows], lb[r0:r0 + rows]
        m = (a > 0) & (b > 0)
        if not m.any():
            continue
        keys = (a[m].astype(np.uint64) << np.uint64(32)) | b[m].astype(np.uint64)
        u, c = np.unique(keys, return_counts=True)
        for k, n in zip(u.tolist(), c.tolist()):
            out[(k >> 32, k & 0xFFFFFFFF)] += n * step * step
    return out


def compare(gr, gb, ends):
    """the findings of one variant: (lost, shorts), each a list of parts (lists of end points, largest first)"""
    by_r, by_b = collections.defaultdict(list), collections.defaultdict(list)
    for t in ends:
        by_r[gr[t]].append(t)
        by_b[gb[t] if gb[t] is not None else ("none", t)].append(t)
    lost, shorts = [], []
    for ts in by_r.values():
        parts = collections.defaultdict(list)
        for t in ts:
            parts[gb[t] if gb[t] is not None else ("none", t)].append(t)
        if len(parts) > 1:
            lost.append(sorted(parts.values(), key=lambda p: (-len(p), p)))
    for key, ts in by_b.items():
        if key[0] == "none":
            continue
        parts = collections.defaultdict(list)
        for t in ts:
            parts[gr[t]].append(t)
        if len(parts) > 1:
            shorts.append(sorted(parts.values(), key=lambda p: (-len(p), p)))
    return lost, shorts


def cut_off(findings):
    """the end points of every part but the largest, over a list of findings"""
    return {t for parts in findings for part in parts[1:] for t in part}


def main():
    job = json.load(open(sys.argv[1], encoding="utf-8"))
    t0 = time.time()
    gbras = load_module(job["gbras"], "gbras_saved")
    fr = Frame(job["frame"], float(job["px_per_mm"]))
    layers, drill, ends = job["layers"], job["drill"], job["end_points"]
    band = band_mask(gbras, job["outline"]["gerber"], fr, job["outline"]["band"]) if job.get("outline") else None
    cut = {}
    for s in SIDES:
        c = drill_mask(fr, drill[s]["npth_holes"], drill[s]["npth_slots"])
        cut[s] = c | band if band is not None else c
    del band

    # the board's plated hole at each of the reference's, matched by position
    grid = collections.defaultdict(list)
    for j, (x, y, d) in enumerate(drill["board"]["plated_holes"]):
        grid[(round(x / 0.02), round(y / 0.02))].append((j, x, y))
    board_hole = {}
    for e in ends:
        if e.get("hole") is not None:
            i = e["hole"]
            x, y, _ = drill["reference"]["plated_holes"][i]
            kx, ky = round(x / 0.02), round(y / 0.02)
            hits = [(abs(hx - x) + abs(hy - y), j) for ox in (-1, 0, 1) for oy in (-1, 0, 1)
                    for j, hx, hy in grid.get((kx + ox, ky + oy), []) if abs(hx - x) <= 0.02 and abs(hy - y) <= 0.02]
            board_hole[i] = min(hits)[1] if hits else None

    joined = {v: {s: Joined() for s in SIDES} for v in VARIANTS}
    touched = {v: {s: set() for s in SIDES} for v in VARIANTS}
    node: dict[str, dict[str, list[Any]]] = {v: {s: [None] * len(ends) for s in SIDES} for v in VARIANTS}
    for v in VARIANTS:
        for t, e in enumerate(ends):
            if e.get("hole") is not None:
                node[v]["reference"][t] = ("h", e["hole"])
                if board_hole[e["hole"]] is not None:
                    node[v]["board"][t] = ("h", board_hole[e["hole"]])
    patches, shared, timing = [], [], []
    for li, L in enumerate(layers):
        t1 = time.time()
        a = draw(gbras, L["reference"], fr)
        a &= ~cut["reference"]
        b = draw(gbras, L["board"], fr)
        b &= ~cut["board"]
        for v in VARIANTS:
            labs = {}
            for s, m in (("reference", a), ("board", b)):
                if v == "thinned":
                    m = erode(m)
                elif v == "thickened":
                    m = dilate(m)
                lab = label(m)
                del m
                join_through_holes(joined[v][s], lab, li, drill[s], fr, touched[v][s])
                for t, e in enumerate(ends):
                    if e.get("layer") == li or (e.get("hole") is not None and s == "board" and node[v][s][t] is None):
                        cx, cy = fr.px(e["x"], e["y"])
                        lb = label_at(lab, cx, cy)
                        if lb:
                            node[v][s][t] = (li, lb)
                if v == "drawn":
                    labs[s] = lab
                del lab
            if v == "drawn":
                for (x, y), n in overlap_pairs(labs["reference"], labs["board"]).items():
                    shared.append((li, x, y, n))
            del labs
        del a, b
        timing.append([L["name"], round(time.time() - t1)])

    # each end point's group; an end point the reference has no copper under is left out
    group: dict[str, dict[str, list[Any]]] = {v: {s: [None] * len(ends) for s in SIDES} for v in VARIANTS}
    for v in VARIANTS:
        for s in SIDES:
            for t, n in enumerate(node[v][s]):
                if n is None or (n[0] in ("h", "s") and n not in touched[v][s]):
                    continue
                group[v][s][t] = joined[v][s].find(n)
    used = [t for t in range(len(ends)) if group["drawn"]["reference"][t] is not None]
    found = {}
    for v in VARIANTS:
        gr = group[v]["reference"]
        found[v] = compare(gr, group[v]["board"], [t for t in used if gr[t] is not None])
    lost, shorts = found["drawn"]
    sure_lost = cut_off(found["thinned"][0]) & cut_off(found["thickened"][0])
    sure_short = cut_off(found["thinned"][1]) & cut_off(found["thickened"][1])

    def name(t):
        e = ends[t]
        where = f"({e['x']:.3f}, {e['y']:.3f})"
        return f"{e['name']} {where}" if e.get("name") else ("hole " if e.get("hole") is not None else "pad ") + where

    def describe(parts, sure):
        cut = {t for p in parts[1:] for t in p}
        return {"certain": cut <= sure, "sizes": [len(p) for p in parts],
                "parts": [[name(t) for t in p[:SHOW]] + ([f"and {len(p) - SHOW} more"] if len(p) > SHOW else [])
                          for p in parts]}
    result: dict[str, Any] = {"lost": [dict(describe(p, sure_lost), how="end points") for p in lost],
                              "shorts": [dict(describe(p, sure_short), how="end points") for p in shorts]}

    # matched by where the copper lies, piece by piece: copper on another group
    jr, jb = joined["drawn"]["reference"], joined["drawn"]["board"]
    gr_d, gb_d = group["drawn"]["reference"], group["drawn"]["board"]
    members_r, members_b = collections.defaultdict(list), collections.defaultdict(list)
    for t in used:
        members_r[gr_d[t]].append(t)
        if gb_d[t] is not None:
            members_b[gb_d[t]].append(t)
    # each group's counterpart: the other set's group most of its end points fall in
    twin_b = {k: collections.Counter(gr_d[t] for t in ts).most_common(1)[0][0] for k, ts in members_b.items()}
    twin_r = {g: c.most_common(1)[0][0] for g, ts in members_r.items()
              for c in [collections.Counter(gb_d[t] for t in ts if gb_d[t] is not None)] if c}
    mm2 = 1.0 / (fr.S * fr.S)
    on_r = collections.defaultdict(collections.Counter)         # board piece: {reference group: pixels shared}
    on_b = collections.defaultdict(collections.Counter)         # reference piece: {board group: pixels shared}
    for li, x, y, n in shared:
        on_r[(li, y)][jr.find((li, x))] += n
        on_b[(li, x)][jb.find((li, y))] += n
    found_pairs = set()                     # (board group, reference group) of what the end points already show
    for parts in shorts:
        found_pairs |= {(gb_d[parts[0][0]], gr_d[p[0]]) for p in parts}
    for parts in lost:
        found_pairs |= {(gb_d[p[0]], gr_d[parts[0][0]]) for p in parts if gb_d[p[0]] is not None}
    moved = {}                                                  # (board group, reference group): {layer: pixels}
    moved_pieces = {"r": set(), "c": set()}                     # the pieces themselves, by the set they are in
    moved_where = {}                                            # (board group, reference group): [(li, set, label)]
    for pieces, find, twin, other_members, board_side in (
            (on_r, jb.find, twin_b, members_r, True), (on_b, jr.find, twin_r, members_b, False)):
        for (li, lab), cnt in pieces.items():
            mine = find((li, lab))
            if mine not in twin:
                continue                                        # copper of no group holding end points
            other, n = cnt.most_common(1)[0]
            if other == twin[mine] or other not in other_members or n * mm2 < OVERLAP_MM2 or 2 * n <= sum(cnt.values()):
                continue
            key = (mine, other) if board_side else (other, mine)
            if key not in found_pairs:
                # the area as each set's pieces show it; the larger is reported, not their sum
                moved.setdefault(key, (collections.Counter(), collections.Counter()))[board_side][layers[li]["name"]] += n
                moved_pieces["c" if board_side else "r"].add((li, lab))
                moved_where.setdefault(key, []).append((li, "c" if board_side else "r", lab))
    result["moved"] = []
    for (k, g), (in_r, in_b) in sorted(moved.items(), key=lambda kv: -sum((kv[1][0] | kv[1][1]).values())):
        d = describe([sorted(members_b[k]), sorted(members_r[g])], set())
        d.update(certain=True, area_mm2={lay: round(n * mm2, 3) for lay, n in sorted((in_r | in_b).items())},
                 pieces=moved_where[(k, g)])
        result["moved"].append(d)
    lost_groups = {gr_d[parts[0][0]] for parts in lost}
    short_groups = {gb_d[parts[0][0]] for parts in shorts}

    # findings that appear only when the copper is thinned or thickened by a pixel
    extra = []
    drawn_lost, drawn_short = cut_off(lost), cut_off(shorts)
    for v in ("thinned", "thickened"):
        for kind, fl, have in (("lost", found[v][0], drawn_lost), ("short", found[v][1], drawn_short)):
            for parts in fl:
                if {t for p in parts[1:] for t in p} - have:
                    d = describe(parts, set())
                    d.update(kind=kind, only_when=v)
                    extra.append(d)
    result["only_at_the_grid_limit"] = extra

    # the copper differences that break or make a connection: judged only when a connection changed, in a second pass
    # over the layers (drawn and labelled as before, so the labels are the same)
    boxes = {}                                                  # (li, set, label) of a piece on another group: box
    wanted = {p for f in result["moved"] for p in f["pieces"]}
    if result["lost"] or result["shorts"] or result["moved"]:
        for li, L in enumerate(layers):
            a = draw(gbras, L["reference"], fr)
            a &= ~cut["reference"]
            b = draw(gbras, L["board"], fr)
            b &= ~cut["board"]
            la, lb = label(a), label(b)
            patches += layer_patches(li, a, b, la, lb, fr)
            for side, lab in (("r", la), ("c", lb)):
                mine = [p for p in wanted if p[0] == li and p[1] == side]
                if mine:
                    objs = ndimage.find_objects(lab, max_label=max(p[2] for p in mine))
                    boxes.update({p: fr.box(objs[p[2] - 1]) for p in mine if objs[p[2] - 1] is not None})
            del a, b, la, lb
    for f in result["moved"]:
        f["pieces"] = [{"layer": layers[li]["name"], "in": "the reference" if side == "r" else "the board",
                        "box_mm": boxes.get((li, side, lab))} for li, side, lab in f["pieces"]]
    tagged = []
    for li, kind, box, area, mine, touch in patches:
        if mine and (li, mine) in moved_pieces[kind]:
            tagged.append({"layer": layers[li]["name"], "kind": "reference only" if kind == "r" else "KiCad only",
                           "box_mm": box, "area_mm2": area, "effect": "copper on another group"})
        elif kind == "r" and mine and jr.find((li, mine)) in lost_groups:
            if len({jb.find((li, x)) for x in touch}) >= 2:
                tagged.append({"layer": layers[li]["name"], "kind": "reference only", "box_mm": box, "area_mm2": area,
                               "effect": "breaks a connection"})
        elif kind == "c" and mine and jb.find((li, mine)) in short_groups:
            if len({jr.find((li, x)) for x in touch}) >= 2:
                tagged.append({"layer": layers[li]["name"], "kind": "KiCad only", "box_mm": box, "area_mm2": area,
                               "effect": "makes a short"})
    no_copper = [name(t) for t in used if group["drawn"]["board"][t] is None]
    result.update({
        "end_points": {"holes": sum(1 for e in ends if e.get("hole") is not None),
                       "pads": sum(1 for e in ends if e.get("hole") is None), "used": len(used)},
        "groups": {"reference": len({group["drawn"]["reference"][t] for t in used}),
                   "board": len({group["drawn"]["board"][t] for t in used if group["drawn"]["board"][t] is not None})},
        "no_copper_on_board": no_copper[:50], "no_copper_on_board_count": len(no_copper),
        "patches": tagged, "patches_judged": len(patches), "px_per_mm": fr.S, "seconds": round(time.time() - t0),
        "seconds_per_layer": timing, "peak_mb": peak_mb()})
    result["ok"] = not (result["lost"] or result["shorts"] or result["moved"] or extra)
    print(json.dumps(result))


if __name__ == "__main__":
    main()
