"""The shift that brings a board's drill holes onto the reference's.

Each pair of holes of one size, one from each file, proposes a shift; the shift most of them agree on is checked
against every hole and then averaged over every hole it matches, which averages out the files' rounding of
coordinates. Only translation is found: a reference that is mirrored or rotated matches few holes, and the run
says so.
"""
import collections
import statistics

BIN = 0.01        # mm: shifts that agree within this vote together
TOL = 0.01        # mm: a hole matches when it lies this close to a reference hole of the same size


def matches(ref, cand, dx, dy):
    """how many candidate holes, moved by (dx, dy), lie on a reference hole of the same size"""
    grid = collections.defaultdict(list)
    for x, y, d, *_ in ref:
        grid[(round(x / TOL), round(y / TOL))].append((x, y, round(d, 2)))
    n = 0
    for x, y, d, *_ in cand:
        gx, gy = round((x + dx) / TOL), round((y + dy) / TOL)
        n += any(abs(rx - x - dx) <= TOL and abs(ry - y - dy) <= TOL and rd == round(d, 2)
                 for ox in (-1, 0, 1) for oy in (-1, 0, 1) for rx, ry, rd in grid.get((gx + ox, gy + oy), []))
    return n


def best_shift(ref, cand):
    """(dx, dy, matched) from candidate to reference holes [(x, y, diameter, ...)], or None without a common size"""
    by_r, by_c = collections.defaultdict(list), collections.defaultdict(list)
    for x, y, d, *_ in ref:
        by_r[round(d, 2)].append((x, y))
    for x, y, d, *_ in cand:
        by_c[round(d, 2)].append((x, y))
    sizes = sorted((d for d in by_r if d in by_c), key=lambda d: len(by_r[d]) * len(by_c[d]))
    votes, exact = collections.Counter(), collections.defaultdict(list)
    for d in sizes[:4]:                                   # the rarest sizes: fewest pairs, sharpest vote
        for rx, ry in by_r[d][:300]:
            for cx, cy in by_c[d][:300]:
                k = (round((rx - cx) / BIN), round((ry - cy) / BIN))
                votes[k] += 1
                exact[k].append((rx - cx, ry - cy))
    if not votes:
        return None
    (kx, ky), _ = votes.most_common(1)[0]
    near = [s for ox in (-1, 0, 1) for oy in (-1, 0, 1) for s in exact.get((kx + ox, ky + oy), [])]
    dx, dy = statistics.median(s[0] for s in near), statistics.median(s[1] for s in near)
    grid = collections.defaultdict(list)
    for x, y, d, *_ in ref:
        grid[(round(x / TOL), round(y / TOL))].append((x, y, round(d, 2)))
    pairs = []
    for x, y, d, *_ in cand:
        gx, gy = round((x + dx) / TOL), round((y + dy) / TOL)
        hits = [(rx, ry) for ox in (-1, 0, 1) for oy in (-1, 0, 1)
                for rx, ry, rd in grid.get((gx + ox, gy + oy), []) if rd == round(d, 2)]
        if hits:
            rx, ry = min(hits, key=lambda h: (h[0] - x - dx) ** 2 + (h[1] - y - dy) ** 2)
            pairs.append((rx - x, ry - y))
    if pairs:
        dx, dy = statistics.fmean(p[0] for p in pairs), statistics.fmean(p[1] for p in pairs)
    return dx, dy, len(pairs)
