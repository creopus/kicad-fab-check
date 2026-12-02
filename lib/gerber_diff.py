"""Compare two Gerber files of the same layer by rasterising both in one frame.

Usage: python -I gerber_diff.py <gbras.py> <ref.gbr> <cand.gbr> <dx> <dy> <xmin> <ymin> <xmax> <ymax> <px_per_mm>
                                 <out.png> [<label> [<tolerance mm> [<hints.json> | -]]]
(dx, dy): added to candidate Gerber coordinates to reach reference coordinates (mm).
Frame: reference Gerber coordinates in mm (Y up). Prints one JSON line with areas and every difference patch the
noise filter keeps, as [x0, y0, x1, y1, area mm2, kind]: kind "r" reference only, "c" candidate only, or with the
hints below "o" (the reference's board outline) or "h" (inside a drilled hole or slot).
Noise filter: a 3x3 opening removes differences narrower than 3 pixels. The same edge drawn by different primitives
(an arc as an arc and as short segments, a line whose width is rounded to whole pixels) lands up to a pixel apart,
so thinner differences are rasterisation, not geometry; the resolution sets what is seen: at 100 px/mm a difference
0.03 mm wide is reported, at 40 px/mm only from 0.075 mm.
With a tolerance, a pixel counts as missing only if the other file has nothing within that distance: a presence
check for features whose outlines may differ slightly (lettering drawn by different font renderers).
Hints (JSON): {"outline": {"gerber": path, "band": mm}}: the reference draws the board outline on this layer; a
reference-only patch lying wholly within the band round the outline that Gerber draws (a candidate file, shifted
like the candidate) is marked "o". {"holes": [[x, y, diameter], ...], "slots": [[x0, y0, x1, y1, width], ...]}: the
drill, in reference coordinates; a patch every pixel of which lies inside a hole or slot (grown by 2 pixels, the
drawing noise) is marked "h".
Writes a PNG at up to 50 px/mm (blocks of pixels pooled, a difference outranking copper): copper in both = grey,
reference only = red, candidate only = blue; thinner differences than the filter keeps show too.
"""
import importlib.util
import json
import math
import sys

import numpy as np
from PIL import Image
from scipy import ndimage

gbras_path, ref, cand = sys.argv[1:4]
dx, dy, xmin, ymin, xmax, ymax, S = (float(v) for v in sys.argv[4:11])
out = sys.argv[11]
label = sys.argv[12] if len(sys.argv) > 12 else ref
tol = float(sys.argv[13]) if len(sys.argv) > 13 else 0.0
hints = json.load(open(sys.argv[14])) if len(sys.argv) > 14 and sys.argv[14] != "-" else {}
PNG_MAX_PX_PER_MM = 50

spec = importlib.util.spec_from_file_location("gbras_saved", gbras_path)
assert spec and spec.loader
gbras = importlib.util.module_from_spec(spec)
spec.loader.exec_module(gbras)

size = (int(round((xmax - xmin) * S)), int(round((ymax - ymin) * S)))
CROSS = ndimage.generate_binary_structure(2, 1)
SQUARE = np.ones((3, 3), bool)


def draw(path, sx, sy):
    """Render a Gerber file in its own units (inch or mm) into the common mm frame.
    gbras draws aperture sizes in file units, so an inch file is drawn with px-per-inch."""
    head = open(path, encoding="latin-1").read(4000)
    u = 25.4 if ("%MOIN" in head or "*MOIN*" in head) else 1.0      # the unit may share the format block
    tf = lambda gx, gy: (gx + (sx - xmin) / u, (ymax - sy) / u - gy)
    img = gbras.render(path, tf, size, S * u)
    m = np.array(img, dtype=bool)
    img.close()
    return m


def grow(m, r):
    """m dilated by r pixels: an octagon within 8 % of a disc (diamond steps, then square steps), in time that
    does not grow with r the way a disc-shaped structuring element does"""
    if r <= 0:
        return m.copy()
    k2 = int(round(r * (math.sqrt(2) - 1)))
    k1 = r - k2
    g = ndimage.binary_dilation(m, structure=CROSS, iterations=k1)
    return ndimage.binary_dilation(g, structure=SQUARE, iterations=k2) if k2 else g


a = draw(ref, 0.0, 0.0)
b = draw(cand, dx, dy)
px = 1.0 / (S * S)  # mm2 per pixel
if tol > 0:
    r = max(1, int(tol * S + 0.5))
    only_a = a & ~grow(b, r)
    only_b = b & ~grow(a, r)
else:
    only_a, only_b = a & ~b, b & ~a
xor = only_a | only_b
xor_raw = int(xor.sum())
filt = ndimage.binary_opening(xor, structure=SQUARE)
del xor
lab, n = ndimage.label(filt, structure=SQUARE)
filt_sum = int(filt.sum())
del filt
band = None
if hints.get("outline"):
    # the reference draws the board outline on this layer: a band round the candidate's outline (drawn from the
    # outline Gerber; a square neighbourhood, by running maxima along rows and columns), within which a reference-
    # only patch is the outline, pixel by pixel
    o = hints["outline"]
    rb = max(1, int(round(o["band"] * S)))
    band = draw(o["gerber"], dx, dy).view(np.uint8)
    band = ndimage.maximum_filter1d(ndimage.maximum_filter1d(band, 2 * rb + 1, axis=0), 2 * rb + 1, axis=1).view(bool)

drilled = None
if hints.get("holes") or hints.get("slots"):
    # the drill as a mask: a hole's pixels, grown by 2 pixels for the drawing noise of the files' edges
    from PIL import ImageDraw
    grown = 2.0 / S
    im = Image.new("1", (size[0], size[1]), 0)
    dr = ImageDraw.Draw(im)
    pxy = lambda x, y: ((x - xmin) * S, (ymax - y) * S)
    for x, y, d in hints.get("holes", []):
        r = (d / 2 + grown) * S
        cx, cy = pxy(x, y)
        dr.ellipse([cx - r, cy - r, cx + r, cy + r], fill=1)
    for x0, y0, x1, y1, w in hints.get("slots", []):
        r = (w / 2 + grown) * S
        (ax, ay), (bx, by) = pxy(x0, y0), pxy(x1, y1)
        dr.line([ax, ay, bx, by], fill=1, width=max(1, int(round(2 * r))))
        for cx, cy in ((ax, ay), (bx, by)):
            dr.ellipse([cx - r, cy - r, cx + r, cy + r], fill=1)
    drilled = np.array(im, bool)
    im.close()

every = []
if n:
    # pixel counts per patch, and of those reference only (bincount: no full-frame float copies)
    areas = np.bincount(lab.ravel(), minlength=n + 1)[1:]
    ra = np.bincount(lab[only_a], minlength=n + 1)[1:]
    for k, sl in enumerate(ndimage.find_objects(lab)):
        kind = "r" if ra[k] > areas[k] / 2 else "c"
        pix = lab[sl] == k + 1
        if band is not None and kind == "r" and band[sl][pix].all():
            kind = "o"
        elif drilled is not None and drilled[sl][pix].all():
            kind = "h"
        every.append([round(xmin + sl[1].start / S, 3), round(ymax - sl[0].stop / S, 3), round(xmin + sl[1].stop / S, 3),
                      round(ymax - sl[0].start / S, 3), round(float(areas[k]) * px, 4), kind])
rep = {
    "layer": label,
    "px_per_mm": S,
    "ref_area_mm2": round(float(a.sum()) * px, 1),
    "cand_area_mm2": round(float(b.sum()) * px, 1),
    "xor_raw_mm2": round(xor_raw * px, 2),
    "xor_filtered_mm2": round(filt_sum * px, 3),
    "patches": int(n),
    "tolerance_mm": tol,
    "all": every,
}
del lab, band, drilled
# the image: 0 neither, 1 both, 2 candidate only, 3 reference only; pooled in blocks of f x f pixels by the maximum
code = (a & b).view(np.uint8)
code[only_b] = 2
code[only_a] = 3
f = max(1, math.ceil(S / PNG_MAX_PX_PER_MM))
if f > 1:
    h, w = code.shape
    code = np.pad(code, ((0, -h % f), (0, -w % f)))
    code = code.reshape(code.shape[0] // f, f, code.shape[1] // f, f).max(axis=(1, 3))
img = Image.fromarray(code)
img.putpalette([255, 255, 255, 170, 170, 170, 0, 60, 230, 220, 0, 0])      # makes it a palette image
img.save(out)
print(json.dumps(rep))
