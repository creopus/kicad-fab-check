"""IPC-D-356A netlists: read one, and compare the netlist KiCad exports from a board with a reference netlist.

An IPC-D-356A file (written for bare-board test by most PCB design tools) lists every test point: each component pin
(reference, pin, net, position, drill), each via, each unplated hole. Comparing the netlist KiCad exports from the
board (kicad-cli pcb export ipcd356) with the reference checks connectivity and drilling:

  pins    the same (reference, pin) in both, at the same position once the origins are aligned
  nets    compared as pin sets: same name, renamed, split, merged. A pin is unconnected when the file says N/C, or
          when it is alone on its net with no via (tools name such nets differently)
  vias    the same positions and drills, each on the corresponding net
  holes   unplated holes at the same positions with the same drills
Pads without a pin (fiducials, which some tools leave out) are counted, not compared. Drills are compared in the
English format's unit (0.0001 in), so a netlist in other units (an ODB++ job's, read by lib/odb.py) compares too.
A reference that lists no unplated holes (an ODB++ job) leaves them to the drill check.

The files' pin field holds 4 characters, so a longer pin name ("20-22") is cut short ("20-2").

Usage: python -I ipc356.py <reference.ipc> <board.ipc>
"""
import collections
import re
import statistics
import sys

XY = re.compile(r"X([+-]\d+)Y([+-]\d+)")
DRILL = re.compile(r"D(\d{4})([PU])")
TOL_NM = 2540                     # one unit of the English format (0.0001 in)


def read(path):
    """{"nm_per_unit", "records": [{op, net ('' = N/C), ref, pin, x, y, drill (nm), plated ('P', 'U', '')}]}"""
    nm, alias, raw = 2540, {}, []
    for line in open(path, encoding="latin-1"):
        line = line.rstrip("\r\n")
        if line.startswith("P  UNITS"):
            nm = 1000 if ("CUST 1" in line or " SI" in line) else 2540
        elif line.startswith("P  NNAME"):                      # long net name: "P  NNAME<alias> <name>"
            key, _, full = line[8:].strip().partition(" ")
            alias[key] = full.strip()
        elif line[:3] in ("317", "327", "367"):
            raw.append(line)
    recs = []
    for line in raw:
        net = line[3:17].strip()
        net = alias.get(net, net)
        m = XY.search(line, 40)
        d = DRILL.search(line, 31, 40)
        recs.append({"op": line[:3], "net": "" if net.upper() == "N/C" else net, "ref": line[20:26].strip(),
                     "pin": line[27:31].strip() if line[26:27] == "-" else "",
                     "x": int(m.group(1)) * nm if m else None, "y": int(m.group(2)) * nm if m else None,
                     "drill": int(d.group(1)) * nm if d else 0, "plated": d.group(2) if d else ""})
    return {"nm_per_unit": nm, "records": recs}


def kinds(ipc):
    """(pins {(ref, pin): record}, vias [records], unplated holes [records], pads without a pin [records])"""
    pins, vias, holes, other = {}, [], [], []
    for r in ipc["records"]:
        if r["plated"] == "U":
            holes.append(r)
        elif r["ref"] == "VIA":
            vias.append(r)
        elif r["ref"] and r["pin"]:
            pins.setdefault((r["ref"], r["pin"]), r)           # a pin listed for both sides counts once
        else:
            other.append(r)
    return pins, vias, holes, other


def pin_nets(ipc):
    """{(ref, pin): net}, '' for an unconnected pin: N/C, or alone on its net with nothing else on it"""
    pins, vias, _, other = kinds(ipc)
    on_net = collections.Counter(r["net"] for r in pins.values() if r["net"])
    extra = collections.Counter(r["net"] for r in vias + other if r["net"])
    return {k: ("" if not r["net"] or (on_net[r["net"]] == 1 and not extra[r["net"]]) else r["net"])
            for k, r in pins.items()}


def norm(name):
    return name.lstrip("/").upper()


def _offset(pairs):
    return (statistics.median(b["x"] - a["x"] for a, b in pairs), statistics.median(b["y"] - a["y"] for a, b in pairs))


def _multiset_diff(a, b, key_a, key_b, tol=TOL_NM):
    """Items of a and b matched by their keys (x, y, drill) exactly, then the rest within tol on x and y with the
    same drill: (matched pairs, only in a, only in b)"""
    exact = collections.defaultdict(list)
    for r in a:
        exact[key_a(r)].append(r)
    pairs, rest_b = [], []
    for r in b:
        k = key_b(r)
        if exact.get(k):
            pairs.append((exact[k].pop(), r))
        else:
            rest_b.append(r)
    grid = collections.defaultdict(list)
    for k, rs in exact.items():
        for r in rs:
            grid[(k[0] // tol, k[1] // tol)].append((k, r))
    only_b = []
    for r in rest_b:
        k = key_b(r)
        hit = None
        cells = [(gx, gy) for gx in range(k[0] // tol - 1, k[0] // tol + 2) for gy in range(k[1] // tol - 1, k[1] // tol + 2)]
        for cell in cells:
            for item in grid.get(cell, []):
                kc = item[0]
                if abs(kc[0] - k[0]) <= tol and abs(kc[1] - k[1]) <= tol and kc[2:] == k[2:]:
                    hit = (cell, item)
                    break
            if hit:
                break
        if hit:
            grid[hit[0]].remove(hit[1])
            pairs.append((hit[1][1], r))
        else:
            only_b.append(r)
    only_a = [r for items in grid.values() for _, r in items]
    return pairs, only_a, only_b


def compare(ref_path, board_path, examples=6):
    """(ok, lines): the board's netlist against the reference netlist; each a path, or what read() (or
    lib/odb.py's read()) returns"""
    ref = ref_path if isinstance(ref_path, dict) else read(ref_path)
    brd = board_path if isinstance(board_path, dict) else read(board_path)
    sp, sv, sh, so = kinds(ref)
    cp, cv, ch, co = kinds(brd)
    lines, ok = [], True
    only_s, only_c = sorted(set(sp) - set(cp)), sorted(set(cp) - set(sp))
    both = sorted(set(sp) & set(cp))
    located = [(sp[k], cp[k]) for k in both if sp[k]["x"] is not None and cp[k]["x"] is not None]
    ox, oy = _offset(located) if located else (0, 0)
    moved = [(k, max(abs(cp[k]["x"] - sp[k]["x"] - ox), abs(cp[k]["y"] - sp[k]["y"] - oy)))
             for k in both if sp[k]["x"] is not None and cp[k]["x"] is not None]
    moved = sorted([m for m in moved if m[1] > TOL_NM], key=lambda m: -m[1])
    ok &= not (only_s or only_c or moved)
    lines.append(f"pins: reference {len(sp)}, board {len(cp)}; only in the reference {len(only_s)}, only on the board "
                 f"{len(only_c)}; origin offset ({ox / 1e6:.4f}, {oy / 1e6:.4f}) mm; pins moved by more than "
                 f"{TOL_NM / 1000:.2f} um: {len(moved)}")
    lines += [f"   only in the reference: {r}.{p}" for r, p in only_s[:examples]]
    lines += [f"   only on the board: {r}.{p}" for r, p in only_c[:examples]]
    lines += [f"   moved: {r}.{p} by {d / 1000:.1f} um" for (r, p), d in moved[:examples]]
    # nets as pin sets
    sn_, cn_ = pin_nets(ref), pin_nets(brd)
    s_nets, c_nets = collections.defaultdict(set), collections.defaultdict(set)
    for k in both:
        if sn_[k]:
            s_nets[sn_[k]].add(k)
        if cn_[k]:
            c_nets[cn_[k]].add(k)
    c_of = {k: n for n, ks in c_nets.items() for k in ks}
    s_of = {k: n for n, ks in s_nets.items() for k in ks}
    same, renamed, split, merged, net_map = 0, [], [], [], {}
    for n, ks in s_nets.items():
        t = {c_of.get(k, "") for k in ks}
        if len(t) > 1:
            split.append((n, sorted(t)[:4]))
            continue
        net_map[n] = next(iter(t))
        if norm(net_map[n]) == norm(n):
            same += 1
        else:
            renamed.append((n, net_map[n]))
    for n, ks in c_nets.items():
        t = {s_of.get(k, "") for k in ks}
        if len(t) > 1:
            merged.append((n, sorted(t)[:4]))
    unconn = [k for k in both if bool(sn_[k]) != bool(cn_[k])]
    ok &= not (split or merged or unconn)
    lines.append(f"nets: {len(s_nets)} reference nets on shared pins: {same} same name, {len(renamed)} renamed, "
                 f"{len(split)} split; board nets that merge reference nets: {len(merged)}; unconnected pins: reference "
                 f"{sum(1 for k in both if not sn_[k])}, board {sum(1 for k in both if not cn_[k])}, differ {len(unconn)}")
    lines += [f"   SPLIT: {n!r} -> {t}" for n, t in split[:examples]]
    lines += [f"   MERGED: {n!r} <- {t}" for n, t in merged[:examples]]
    lines += [f"   unconnected on one side only: {k[0]}.{k[1]} reference {sn_[k] or 'N/C'!r}, board {cn_[k] or 'N/C'!r}"
              for k in unconn[:examples]]
    if renamed:
        lines.append(f"   renamed (first {min(examples, len(renamed))} of {len(renamed)}): "
                     + "; ".join(f"{a} -> {b}" for a, b in renamed[:examples]))

    # vias: position and drill, then net
    def shifted(r):
        return (r["x"] + ox, r["y"] + oy, round(r["drill"] / TOL_NM))

    def plain(r):
        return (r["x"], r["y"], round(r["drill"] / TOL_NM))
    pairs, only_sv, only_cv = _multiset_diff(sv, cv, shifted, plain)
    wrong_net = [(a, b) for a, b in pairs
                 if norm(a["net"]) != norm(b["net"]) and net_map.get(a["net"]) != b["net"] and (a["net"] or b["net"])]
    # a via on no net: a netlist that lists vias by net may leave it out; the drill check compares it
    no_net = [r for r in only_cv if not r["net"]]
    only_cv = [r for r in only_cv if r["net"]]
    ok &= not (only_sv or only_cv or wrong_net)
    lines.append(f"vias: reference {len(sv)}, board {len(cv)}; same position and drill {len(pairs)}, only in the "
                 f"reference {len(only_sv)}, only on the board {len(only_cv)}; on another net {len(wrong_net)}"
                 + (f"; on the board on no net, which the reference leaves out (the drill check compares them) "
                    f"{len(no_net)}" if no_net else ""))
    lines += [f"   via only in the reference at ({r['x'] / 1e6:.4f}, {r['y'] / 1e6:.4f}) mm, drill {r['drill'] / 1e6:.3f}"
              for r in only_sv[:examples]]
    lines += [f"   via only on the board at ({r['x'] / 1e6:.4f}, {r['y'] / 1e6:.4f}) mm, drill {r['drill'] / 1e6:.3f}"
              for r in only_cv[:examples]]
    lines += [f"   via at ({b['x'] / 1e6:.4f}, {b['y'] / 1e6:.4f}) mm: reference net {a['net']!r}, board {b['net']!r}"
              for a, b in wrong_net[:examples]]
    # unplated holes
    if not (ref.get("has_holes", True) and brd.get("has_holes", True)):
        lines.append("unplated holes: not compared (the reference netlist lists none; the drill check compares them)")
    else:
        pairs, only_sh, only_ch = _multiset_diff(sh, ch, shifted, plain)
        ok &= not (only_sh or only_ch)
        lines.append(f"unplated holes: reference {len(sh)}, board {len(ch)}; same position and drill {len(pairs)}, "
                     f"only in the reference {len(only_sh)}, only on the board {len(only_ch)}")
        lines += [f"   hole only in the reference at ({r['x'] / 1e6:.4f}, {r['y'] / 1e6:.4f}) mm, drill "
                  f"{r['drill'] / 1e6:.3f}" for r in only_sh[:examples]]
        lines += [f"   hole only on the board at ({r['x'] / 1e6:.4f}, {r['y'] / 1e6:.4f}) mm, drill "
                  f"{r['drill'] / 1e6:.3f}" for r in only_ch[:examples]]
    lines.append(f"pads without a pin (fiducials; not compared): reference {len(so)}, board {len(co)}")
    return ok, lines


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    ok, lines = compare(sys.argv[1], sys.argv[2])
    print("\n".join(lines))
    print("RESULT:", "netlists match" if ok else "differences found")
