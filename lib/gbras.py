# Minimal RS-274X rasterizer (enough for the Gerber output of common PCB tools and KiCad 10): apertures C/R/O/P and macros (primitives
# 1, 4, 5, 20, 21), draws and arcs (G01/G02/G03, G75), regions (G36/G37), polarity (LPD/LPC).
# Renders into a PIL bilevel image in KiCad board coordinates (mm, y down) via a caller-supplied transform.
import re, math
from PIL import Image, ImageDraw
from shapely.geometry import Polygon, Point, LineString, box
from shapely.ops import unary_union
from shapely import affinity


def _eval(expr, var):
    e = re.sub(r'\s+', '', expr).replace('x', '*').replace('X', '*')
    e = re.sub(r'\$(\d+)', lambda m: repr(var.get(int(m.group(1)), 0.0)), e)
    if not re.fullmatch(r'[\d.eE+\-*/() ]*', e):
        raise ValueError(expr)
    return float(eval(e, {'__builtins__': {}}, {}))


def _rot(g, deg):
    return affinity.rotate(g, deg, origin=(0, 0)) if deg else g


def macro_geom(body, params):
    var = {i + 1: p for i, p in enumerate(params)}
    dark, clear = [], []
    for st in body:
        st = st.strip()
        if not st or st.startswith('0'):
            continue
        m = re.match(r'\$(\d+)=(.*)', st)
        if m:
            var[int(m.group(1))] = _eval(m.group(2), var)
            continue
        f = st.split(',')
        code = int(f[0])
        a = [_eval(x, var) for x in f[1:]]
        if code == 1:
            exp, d, cx, cy = a[:4]
            g = _rot(Point(cx, cy).buffer(d / 2, 32), a[4] if len(a) > 4 else 0)
        elif code == 4:
            exp, n = a[0], int(a[1])
            pts = [(a[2 + 2 * i], a[3 + 2 * i]) for i in range(n + 1)]
            g = _rot(Polygon(pts).buffer(0), a[2 + 2 * (n + 1)])
        elif code == 5:
            exp, nv, cx, cy, d, r = a[:6]
            nv = int(nv)
            g = _rot(Polygon([(cx + d / 2 * math.cos(2 * math.pi * k / nv), cy + d / 2 * math.sin(2 * math.pi * k / nv)) for k in range(nv)]), r)
        elif code == 20:
            exp, w, x1, y1, x2, y2, r = a[:7]
            L = math.hypot(x2 - x1, y2 - y1) or 1e-9
            nx, ny = -(y2 - y1) / L * w / 2, (x2 - x1) / L * w / 2
            g = _rot(Polygon([(x1 + nx, y1 + ny), (x2 + nx, y2 + ny), (x2 - nx, y2 - ny), (x1 - nx, y1 - ny)]), r)
        elif code == 21:
            exp, w, h, cx, cy, r = a[:6]
            g = _rot(box(cx - w / 2, cy - h / 2, cx + w / 2, cy + h / 2), r)
        else:
            continue
        (dark if exp >= 1 else clear).append(g)
    g = unary_union(dark) if dark else Polygon()
    if clear:
        g = g.difference(unary_union(clear))
    return g


def std_geom(t, p):
    if t == 'C':
        return Point(0, 0).buffer(p[0] / 2, 32)
    if t == 'R':
        return box(-p[0] / 2, -p[1] / 2, p[0] / 2, p[1] / 2)
    if t == 'O':
        # obround (stadium) w x h. Fixed 2026-11-16: the old version kept the short side in the core box before
        # buffering, so every O aperture came out with its short side doubled.
        w, h = p[0], p[1]
        r = min(w, h) / 2
        if abs(w - h) < 1e-9:
            return Point(0, 0).buffer(r, 32)
        core = LineString([(-w / 2 + r, 0), (w / 2 - r, 0)]) if w > h else LineString([(0, -h / 2 + r), (0, h / 2 - r)])
        return core.buffer(r, 32)
    if t == 'P':
        d, n = p[0], int(p[1])
        r = p[2] if len(p) > 2 else 0
        return _rot(Polygon([(d / 2 * math.cos(2 * math.pi * k / n), d / 2 * math.sin(2 * math.pi * k / n)) for k in range(n)]), r)
    raise ValueError(t)


def render(path, tf, size, scale, regions=True, other=True):
    """tf(gx, gy) -> (x, y) board mm; size (W, H) px; scale px/mm with origin given by tf output already shifted."""
    s = open(path, encoding='latin-1').read()
    # some tools write format and units in one block (%FSLAX25Y25*MOIN*%), so the block may go on; some write no
    # zero-omission flag (%FSAX55Y55*: every digit written), which reads the same
    fs = re.search(r'%FS([LT]?)AX(\d)(\d)Y(\d)(\d)\*', s)
    if fs.group(1) == 'T':
        raise ValueError(f'{path}: trailing-zero omission is not supported')
    dec = int(fs.group(3))
    k = 10.0 ** -dec
    macros = {m.group(1): m.group(2).split('*') for m in re.finditer(r'%AM([^*]+)\*(.*?)%', s, re.S)}
    aps = {}
    for m in re.finditer(r'%ADD(\d+)([A-Za-z_][A-Za-z0-9_.$]*),?([^*]*)\*%', s):
        name, prm = m.group(2), [float(v) for v in m.group(3).split('X') if v.strip()]
        g = std_geom(name, prm) if name in ('C', 'R', 'O', 'P') else macro_geom(macros[name], prm)
        aps[int(m.group(1))] = (name, prm, g)
    img = Image.new('1', size, 0)
    dr = ImageDraw.Draw(img)
    pol = 1
    ap = None
    mode = 'G01'
    x = y = 0.0
    region = None
    contour = []

    def P(gx, gy):
        bx, by = tf(gx, gy)
        return (bx * scale, by * scale)

    def poly_draw(g, dx, dy, fill):
        for part in getattr(g, 'geoms', [g]):
            if part.is_empty:
                continue
            pts = [P(dx + px, dy + py) for px, py in part.exterior.coords]
            if len(pts) > 2:
                dr.polygon(pts, fill=fill)

    def arc_pts(x0, y0, x1, y1, i, j, cw):
        cx, cy = x0 + i, y0 + j
        r = math.hypot(x0 - cx, y0 - cy)
        a0, a1 = math.atan2(y0 - cy, x0 - cx), math.atan2(y1 - cy, x1 - cx)
        if cw:
            if a1 >= a0 - 1e-12:
                a1 -= 2 * math.pi
        else:
            if a1 <= a0 + 1e-12:
                a1 += 2 * math.pi
        n = max(8, int(abs(a1 - a0) * r / 0.02) + 1)
        return [(cx + r * math.cos(a0 + (a1 - a0) * t / n), cy + r * math.sin(a0 + (a1 - a0) * t / n)) for t in range(1, n + 1)]

    def stroke(pts, fill):
        name, prm, g = aps[ap]
        if name == 'C' or (name not in ('R', 'O') and g.geom_type == 'Polygon' and abs(g.area - math.pi * (g.bounds[2] - g.bounds[0]) ** 2 / 4) < 1e-3):
            w = (prm[0] if name == 'C' else g.bounds[2] - g.bounds[0])
            wpx = max(1, int(round(w * scale)))
            q = [P(a, b) for a, b in pts]
            if len(q) > 1:
                dr.line(q, fill=fill, width=wpx)
            r = w * scale / 2
            for (px, py) in q:
                dr.ellipse((px - r, py - r, px + r, py + r), fill=fill)
        else:
            for (a, b), (c, d) in zip(pts, pts[1:]):
                hull = unary_union([affinity.translate(g, a, b), affinity.translate(g, c, d)]).convex_hull
                poly_draw(hull, 0, 0, fill)

    for blk in re.sub(r'%[^%]*%', lambda m: '\x00' + m.group(0) + '*', s).split('*'):
        blk = blk.strip().replace('\n', '').replace('\r', '')
        if not blk:
            continue
        if blk.startswith('\x00%LP'):
            pol = 1 if blk[4] == 'D' else 0
            continue
        if blk.startswith('\x00') or blk.startswith('G04') or blk.startswith('%'):
            continue
        g = re.match(r'G0?([123])$', blk)
        if g:
            mode = 'G0' + g.group(1)
            continue
        if blk in ('G75', 'G74', 'M02', 'G70', 'G71', 'G90', 'G91'):
            continue
        if blk == 'G36':
            region, contour = True, []
            continue
        if blk == 'G37':
            if contour and len(contour) > 2 and regions:
                dr.polygon([P(a, b) for a, b in contour], fill=pol)
            region, contour = None, []
            continue
        m = re.match(r'(?:G54)?D(\d+)$', blk)
        if m and int(m.group(1)) >= 10:
            ap = int(m.group(1))
            continue
        m = re.match(r'(?:G0?([123]))?(?:X(-?\d+))?(?:Y(-?\d+))?(?:I(-?\d+))?(?:J(-?\d+))?D0?([123])$', blk)
        if not m:
            continue
        if m.group(1):
            mode = 'G0' + m.group(1)
        nx = int(m.group(2)) * k if m.group(2) is not None else x
        ny = int(m.group(3)) * k if m.group(3) is not None else y
        i = int(m.group(4)) * k if m.group(4) else 0.0
        j = int(m.group(5)) * k if m.group(5) else 0.0
        op = m.group(6)
        if op == '2':
            if region:
                if contour and len(contour) > 2 and regions:
                    dr.polygon([P(a, b) for a, b in contour], fill=pol)
                contour = [(nx, ny)]
        elif op == '1':
            pts = [(nx, ny)] if mode == 'G01' else arc_pts(x, y, nx, ny, i, j, mode == 'G02')
            if region:
                if not contour:
                    contour = [(x, y)]
                contour += pts
            elif other:
                stroke([(x, y)] + pts, pol)
        elif op == '3' and other:
            poly_draw(aps[ap][2], nx, ny, pol)
        x, y = nx, ny
    return img
