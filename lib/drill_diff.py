"""Compare two sets of Excellon drill files, reference and candidate: every round hole and slot.

Usage: python -I drill_diff.py <dx> <dy> --ref <file>... --cand <file>...
(dx, dy) is added to candidate coordinates to reach reference coordinates (mm).
Plating: a file whose header declares "FileFunction,NonPlated", or whose name contains "NonPlated", "non-plated" or
"NPTH", holds non-plated holes; any other file plated ones (compare() also takes (file, plated) pairs).
Reads fixed-digit files (leading or trailing zeros omitted; slots as routed paths with M15/G01) and decimal ones
(slots as G85).
"""
import collections
import re
import sys

TOL = 0.005  # mm


def plating(path, text=None):
    """True for a file of plated holes, False for non-plated ones (from its header, else its name)"""
    text = text if text is not None else open(path, encoding="latin-1").read(4000)
    m = re.search(r"FileFunction,(Plated|NonPlated)", text)
    if m:
        return m.group(1) == "Plated"
    return not re.search(r"non-?plated|npth", path, re.I)


def parse(path, plated=None):
    """(holes [(x, y, diameter, plated)], slots [((x0, y0), (x1, y1), width, plated)]) in mm"""
    text = open(path, encoding="latin-1").read()
    plated = plating(path, text) if plated is None else plated
    unit, zeros, fmt = 1.0, "LZ", (4, 3)
    m = re.search(r"\b(METRIC|INCH)\s*(?:,\s*(LZ|TZ))?", text)
    if m:
        unit = 1.0 if m.group(1) == "METRIC" else 25.4
        zeros = m.group(2) or zeros
    m = re.search(r"FILE_FORMAT=(\d):(\d)", text)
    if m:
        fmt = (int(m.group(1)), int(m.group(2)))
    elif unit == 25.4:
        fmt = (2, 4)

    def num(s):
        if "." in s:
            return float(s) * unit
        neg = s.startswith("-")
        d = s.lstrip("+-")
        n = fmt[0] + fmt[1]
        d = d.ljust(n, "0") if zeros == "LZ" else d.rjust(n, "0")
        v = int(d) / 10 ** fmt[1] * unit
        return -v if neg else v

    tools, tool, x, y = {}, None, 0.0, 0.0
    holes, slots = [], []
    routing = False
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith(";"):
            continue
        m = re.match(r"T(\d+)(?:F\d+)?(?:S\d+)?C([\d.]+)", line)
        if m:
            tools[int(m.group(1))] = float(m.group(2)) * unit
            continue
        m = re.match(r"T(\d+)$", line)
        if m:
            tool = int(m.group(1))
            continue
        if line == "M15":
            routing = True
            continue
        if line in ("M16", "M17"):
            routing = False
            continue
        g85 = re.match(r"X([-+\d.]+)Y([-+\d.]+)G85X([-+\d.]+)Y([-+\d.]+)", line)
        if g85 and tool:
            a = (num(g85.group(1)), num(g85.group(2)))
            b = (num(g85.group(3)), num(g85.group(4)))
            slots.append((a, b, round(tools[tool], 3), plated))
            continue
        m = re.match(r"(G0[01])?(?:X([-+\d.]+))?(?:Y([-+\d.]+))?$", line)
        if m and (m.group(2) or m.group(3)) and tool:
            nx = num(m.group(2)) if m.group(2) else x
            ny = num(m.group(3)) if m.group(3) else y
            if m.group(1) == "G00":
                x, y = nx, ny
                continue
            if m.group(1) == "G01" or routing:
                if routing:
                    slots.append(((x, y), (nx, ny), round(tools[tool], 3), plated))
                x, y = nx, ny
                continue
            x, y = nx, ny
            holes.append((x, y, round(tools[tool], 3), plated))
    return holes, slots


def read(files):
    """Every hole and slot of a set of files; each file is a path or a (path, plated) pair"""
    holes, slots = [], []
    for f in files:
        path, plated = (f, None) if isinstance(f, str) else f
        h, s = parse(path, plated)
        holes += h
        slots += s
    return holes, slots


def key(x, y):
    return (round(x / TOL), round(y / TOL))


def compare(ref_files, cand_files, dx=0.0, dy=0.0, examples=12):
    """{"ok", "lines", "holes": (reference, candidate), "slots": (reference, candidate)}"""
    rh, rs = read(ref_files)
    ch, cs = read(cand_files)
    ch = [(x + dx, y + dy, d, pl) for x, y, d, pl in ch]
    cs = [((p[0] + dx, p[1] + dy), (q[0] + dx, q[1] + dy), d, pl) for p, q, d, pl in cs]
    lines = [f"round holes: reference {len(rh)}, candidate {len(ch)}; slots: reference {len(rs)}, candidate {len(cs)}"]
    idx = collections.defaultdict(list)
    for n, (x, y, d, pl) in enumerate(ch):
        idx[key(x, y)].append(n)
    used, miss, wrong = set(), [], []
    for x, y, d, pl in rh:
        kx, ky = key(x, y)
        cands = [n for ox in (-1, 0, 1) for oy in (-1, 0, 1) for n in idx.get((kx + ox, ky + oy), []) if n not in used]
        exact = [n for n in cands if abs(ch[n][2] - d) < 0.001 and ch[n][3] == pl]
        if exact:
            used.add(exact[0])
        elif cands:
            used.add(cands[0])
            wrong.append(((x, y, d, pl), ch[cands[0]]))
        else:
            miss.append((x, y, d, pl))
    extra = [c for n, c in enumerate(ch) if n not in used]
    kind = lambda pl: "plated" if pl else "non-plated"
    lines.append(f"   matched exactly (position, size, plating): {len(rh) - len(miss) - len(wrong)}")
    lines.append(f"   same position, different size or plating: {len(wrong)}")
    lines += [f"      reference {r[2]} mm {kind(r[3])} at ({r[0]:.3f}, {r[1]:.3f}), candidate {c[2]} mm {kind(c[3])}"
              for r, c in wrong[:examples]]
    lines.append(f"   reference only: {len(miss)}; candidate only: {len(extra)}")
    lines += [f"      reference only: {r[2]} mm {kind(r[3])} at ({r[0]:.3f}, {r[1]:.3f})" for r in miss[:examples]]
    lines += [f"      candidate only: {c[2]} mm {kind(c[3])} at ({c[0]:.3f}, {c[1]:.3f})" for c in extra[:examples]]

    def near(p, q):
        return abs(p[0] - q[0]) <= TOL and abs(p[1] - q[1]) <= TOL
    used, sm, sw = set(), [], []
    for p, q, d, pl in rs:
        hit = None
        for n, (cp, cq, cd, cpl) in enumerate(cs):
            if n not in used and ((near(p, cp) and near(q, cq)) or (near(p, cq) and near(q, cp))):
                hit = n
                break
        if hit is None:
            sm.append((p, q, d, pl))
        else:
            used.add(hit)
            if abs(cs[hit][2] - d) > 0.001 or cs[hit][3] != pl:
                sw.append(((p, q, d, pl), cs[hit]))
    s_extra = [s for n, s in enumerate(cs) if n not in used]
    lines.append(f"   slots matched end to end: {len(rs) - len(sm)} (of which different width or plating: {len(sw)}); "
                 f"reference only: {len(sm)}; candidate only: {len(s_extra)}")
    lines += [f"      slot: reference {r[2]} mm {kind(r[3])}, candidate {c[2]} mm {kind(c[3])}, at ({r[0][0]:.3f}, "
              f"{r[0][1]:.3f})" for r, c in sw[:examples]]
    lines += [f"      slot reference only: {d} mm {kind(pl)} ({p[0]:.3f}, {p[1]:.3f}) to ({q[0]:.3f}, {q[1]:.3f})"
              for p, q, d, pl in sm[:examples]]
    lines += [f"      slot candidate only: {d} mm {kind(pl)} ({p[0]:.3f}, {p[1]:.3f}) to ({q[0]:.3f}, {q[1]:.3f})"
              for p, q, d, pl in s_extra[:examples]]
    ok = not (miss or extra or wrong or sm or sw or s_extra)
    return {"ok": ok, "lines": lines, "holes": (len(rh), len(ch)), "slots": (len(rs), len(cs))}


def main():
    a = sys.argv[1:]
    dx, dy = float(a[0]), float(a[1])
    i, j = a.index("--ref"), a.index("--cand")
    res = compare(a[i + 1:j], a[j + 1:], dx, dy)
    print("\n".join(res["lines"]))
    print("RESULT:", "drill files match" if res["ok"] else "differences found")


if __name__ == "__main__":
    main()
