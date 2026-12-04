"""Tests for the connectivity check: a small 4-layer board of our own, and copies of it with one fault each.

Usage: python -I tests/connectivity_tests.py [case ...]

The board (40 x 30 mm) is written here as text, its pours filled by KiCad (kicad-cli pcb drc --refill-zones), and its
Gerber and drill files exported as the reference. Each case is a copy of the board with one change, checked against
that reference with check.py; the test passes when the connectivity check finds what the change does, and nothing
else. Everything is written under <runs root>/connectivity-tests (the runs root as check.py uses it), which each run
clears.

  same         the board itself: the gate passes
  clearance    the top pour's clearance from 0.3 to 0.6 mm: the copper differs, every connection stays
  wrong_net    the top pour (GND) refilled on VCC: two GND pads that reached GND only through it are cut off, and
               the pour's copper joins VCC
  neck_cut     the bottom pour (SIG2) without the neck that joins its two halves: J1.1 parts from R3.1
  via_cut      the via that joins C1.1 to the VCC plane on no net (marked free, or KiCad would give it the net of the
               track it touches): the plane clears it, and C1.1 is cut off
  short        a track from SIG1 to the VCC via: SIG1 and VCC are joined
  thin_bridge  the same, 0.015 mm wide: a short at the limit of the grid, reported as uncertain
"""
import glob
import json
import os
import shutil
import subprocess
import sys
import uuid

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(ROOT, "lib"))
import kicad_paths  # noqa: E402

KICAD = kicad_paths.kicad_cli()
NETS = {"GND": 1, "VCC": 2, "SIG1": 3, "SIG2": 4}
COPPER = ["F.Cu", "In1.Cu", "In2.Cu", "B.Cu"]
_n = [0]


def uid():
    _n[0] += 1
    return str(uuid.uuid5(uuid.NAMESPACE_URL, f"kicad-fab-check/connectivity-tests/{_n[0]}"))


def net(name):
    return f'(net {NETS[name]} "{name}")' if name else '(net 0 "")'


def smd(ref, x, y, n1, n2):
    """a two-pad part: pads 1 mm x 1.3 mm at x - 1 and x + 1"""
    pads = "".join(f'\n\t\t(pad "{i}" smd roundrect (at {dx} 0) (size 1 1.3) (layers "F.Cu" "F.Paste" "F.Mask") '
                   f'(roundrect_rratio 0.25) {net(n)} (uuid "{uid()}"))' for i, dx, n in ((1, -1, n1), (2, 1, n2)))
    return (f'\t(footprint "tests:R" (layer "F.Cu") (uuid "{uid()}") (at {x} {y})\n'
            f'\t\t(property "Reference" "{ref}" (at 0 -1.6 0) (layer "F.Fab") (uuid "{uid()}") '
            f'(effects (font (size 0.8 0.8) (thickness 0.12))))\n'
            f'\t\t(property "Value" "R" (at 0 1.6 0) (layer "F.Fab") (uuid "{uid()}") '
            f'(effects (font (size 0.8 0.8) (thickness 0.12))))\n'
            f'\t\t(attr smd){pads}\n\t)\n')


def header(x, y, n1, n2):
    """J1: two through-hole pins, 1.7 mm pads on 1 mm holes, 2.54 mm apart"""
    pads = "".join(f'\n\t\t(pad "{i}" thru_hole {shape} (at 0 {dy}) (size 1.7 1.7) (drill 1) (layers "*.Cu" "*.Mask") '
                   f'{net(n)} (uuid "{uid()}"))' for i, shape, dy, n in ((1, "rect", 0, n1), (2, "circle", 2.54, n2)))
    return (f'\t(footprint "tests:Header" (layer "F.Cu") (uuid "{uid()}") (at {x} {y})\n'
            f'\t\t(property "Reference" "J1" (at 0 -2 0) (layer "F.Fab") (uuid "{uid()}") '
            f'(effects (font (size 0.8 0.8) (thickness 0.12))))\n'
            f'\t\t(property "Value" "Header" (at 0 4.5 0) (layer "F.Fab") (uuid "{uid()}") '
            f'(effects (font (size 0.8 0.8) (thickness 0.12))))\n'
            f'\t\t(attr through_hole){pads}\n\t)\n')


def track(x0, y0, x1, y1, name, width=0.25, layer="F.Cu"):
    return (f'\t(segment (start {x0} {y0}) (end {x1} {y1}) (width {width}) (layer "{layer}") (net {NETS[name]}) '
            f'(uuid "{uid()}"))\n')


def via(x, y, name):
    """a through via; one on no net is marked free, or KiCad gives it the net of the track it touches"""
    free = "" if name else " (free yes)"
    return (f'\t(via (at {x} {y}) (size 0.6) (drill 0.3) (layers "F.Cu" "B.Cu"){free} (net {NETS[name] if name else 0}) '
            f'(uuid "{uid()}"))\n')


def zone(name, layer, pts, clearance=0.3):
    xy = " ".join(f"(xy {x} {y})" for x, y in pts)
    return (f'\t(zone (net {NETS[name]}) (net_name "{name}") (layer "{layer}") (uuid "{uid()}") (hatch edge 0.5)\n'
            f'\t\t(connect_pads (clearance {clearance})) (min_thickness 0.25) (filled_areas_thickness no)\n'
            f'\t\t(fill yes (thermal_gap 0.3) (thermal_bridge_width 0.4))\n'
            f'\t\t(polygon (pts {xy}))\n\t)\n')


def rect(x0, y0, x1, y1):
    return [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]


def board(case):
    """the test board, with the change a case makes"""
    _n[0] = 0
    top_net = "VCC" if case == "wrong_net" else "GND"
    top_clearance = 0.6 if case == "clearance" else 0.3
    lobe_a, lobe_b = rect(119, 121, 124, 128), rect(131, 117, 138, 128)
    neck = [(119, 121), (124, 121), (124, 123.5), (131, 123.5), (131, 117), (138, 117), (138, 128), (131, 128),
            (131, 124.5), (124, 124.5), (124, 128), (119, 128)]
    items = [
        smd("R1", 125, 106, "SIG1", "VCC"), smd("C1", 125, 114, "VCC", "GND"), smd("C2", 108, 120, "GND", "SIG1"),
        smd("R2", 108, 108, "VCC", "GND"), smd("R3", 125, 124, "SIG2", "GND"), header(135, 120, "SIG2", "GND"),
        # SIG1: R1.1 to C2.2, on top
        track(124, 106, 121, 106, "SIG1"), track(121, 106, 121, 120, "SIG1"), track(121, 120, 109, 120, "SIG1"),
        # VCC: each pad to the In2.Cu plane through its own via
        track(126, 106, 128, 106, "VCC"), via(128, 106, "VCC"),
        track(124, 114, 122, 114, "VCC"), via(122, 114, None if case == "via_cut" else "VCC"),
        track(107, 108, 105, 108, "VCC"), via(105, 108, "VCC"),
        # GND: C1.2 and R3.2 through their own vias; R2.2 and C2.1 only through the top pour and its via
        track(126, 114, 128, 114, "GND"), via(128, 114, "GND"), via(103, 125, "GND"),
        track(126, 124, 127.5, 126, "GND"), via(127.5, 126, "GND"),
        # SIG2: R3.1 to a via into the bottom pour, whose neck reaches J1.1
        track(124, 124, 121.5, 124, "SIG2"), via(121.5, 124, "SIG2"),
        zone("GND", "In1.Cu", rect(100.5, 100.5, 139.5, 129.5)),
        zone("VCC", "In2.Cu", rect(100.5, 100.5, 139.5, 129.5)),
        zone(top_net, "F.Cu", rect(101, 101, 118, 129), top_clearance),
    ]
    items += [zone("SIG2", "B.Cu", lobe_a), zone("SIG2", "B.Cu", lobe_b)] if case == "neck_cut" else \
        [zone("SIG2", "B.Cu", neck)]
    if case in ("short", "thin_bridge"):
        items.append(track(121, 114, 122, 114, "SIG1", width=0.015 if case == "thin_bridge" else 0.25))
    layers = ('\t\t(0 "F.Cu" signal)\n\t\t(1 "In1.Cu" signal)\n\t\t(2 "In2.Cu" signal)\n\t\t(31 "B.Cu" signal)\n'
              + "".join(f'\t\t({n} "{name}" user)\n' for n, name in (
                  (34, "B.Paste"), (35, "F.Paste"), (36, "B.SilkS"), (37, "F.SilkS"), (38, "B.Mask"), (39, "F.Mask"),
                  (44, "Edge.Cuts"), (46, "B.CrtYd"), (47, "F.CrtYd"), (48, "B.Fab"), (49, "F.Fab"))))
    nets = "".join(f'\t(net {n} "{name}")\n' for name, n in [("", 0)] + sorted(NETS.items(), key=lambda kv: kv[1]))
    edge = (f'\t(gr_rect (start 100 100) (end 140 130) (stroke (width 0.1) (type default)) (fill none) '
            f'(layer "Edge.Cuts") (uuid "{uid()}"))\n')
    return ('(kicad_pcb\n\t(version 20240108)\n\t(generator "kicad-fab-check-tests")\n\t(generator_version "8.0")\n'
            '\t(general (thickness 1.6) (legacy_teardrops no))\n\t(paper "A4")\n'
            f'\t(layers\n{layers}\t)\n\t(setup (pad_to_mask_clearance 0))\n{nets}{edge}' + "".join(items) + ")\n")


def run(args):
    r = subprocess.run(args, capture_output=True, text=True)
    if r.returncode:
        raise SystemExit(f"FAILED ({r.returncode}): {' '.join(args)}\n{r.stdout[-3000:]}\n{r.stderr[-3000:]}")
    return r


def make(path, case):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    open(path, "w", encoding="utf-8", newline="\n").write(board(case))
    run([KICAD, "pcb", "drc", "--refill-zones", "--save-board", "--format", "json", "-o", path + ".drc.json", path])


def expect(case, rep):
    """[what went wrong] for a case's report"""
    c = rep["checks"].get("connectivity", {})
    lost, shorts, extra = c.get("lost", []), c.get("shorts", []), c.get("only_at_the_grid_limit", [])
    moved = c.get("moved", [])
    bad = []
    if c.get("ok") is None:
        return [f"connectivity not checked: {c.get('output')}"]
    if case == "same":
        if not rep["gate"]:
            bad.append("the gate did not pass")
        if not c["ok"]:
            bad.append("connectivity differs")
    elif case == "clearance":
        if not c["ok"]:
            bad.append(f"connectivity differs: lost {len(lost)}, shorts {len(shorts)}, extra {len(extra)}")
        top = rep["checks"]["layers"]["F.Cu"]
        if not top["unexplained"]:
            bad.append("the top copper does not differ")
        if any(p.get("connectivity") != "connectivity unchanged" for p in top["unexplained"]):
            bad.append("a top copper difference is marked as changing a connection")
    elif case == "wrong_net":
        if len(lost) != 1 or not lost[0]["certain"]:
            bad.append(f"expected one certain lost connection (R2.2 and C2.1 cut off): lost {len(lost)}")
        if len(moved) != 1 or "F.Cu" not in moved[0]["area_mm2"]:
            bad.append(f"expected the top pour's copper on another group: {len(moved)} found")
        if not c["patches"]:
            bad.append("no copper difference marked as changing a connection")
    elif case in ("neck_cut", "via_cut"):
        if len(lost) != 1 or not lost[0]["certain"] or shorts or moved:
            bad.append(f"expected one certain lost connection and nothing else: lost {len(lost)}, shorts "
                       f"{len(shorts)}, moved {len(moved)}")
    elif case == "short":
        if len(shorts) != 1 or not shorts[0]["certain"] or lost or moved:
            bad.append(f"expected one certain short and nothing else: shorts {len(shorts)}, lost {len(lost)}, "
                       f"moved {len(moved)}")
    elif case == "thin_bridge":
        if len(shorts) != 1 or shorts[0]["certain"] or lost or moved:
            bad.append(f"expected one uncertain short and nothing else: shorts {[f['certain'] for f in shorts]}, "
                       f"lost {len(lost)}, moved {len(moved)}")
    if case not in ("same", "clearance") and c.get("ok"):
        bad.append("connectivity reported the same")
    return bad


def main():
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    cases = sys.argv[1:] or ["same", "clearance", "wrong_net", "neck_cut", "via_cut", "short", "thin_bridge"]
    runs_root = os.environ.get("FAB_CHECK_RUNS") or os.path.join(os.path.expanduser("~"), "fab-check-runs")
    work = os.path.join(runs_root, "connectivity-tests")
    if os.path.isdir(work):
        shutil.rmtree(work)
    os.makedirs(work)
    base = os.path.join(work, "base", "base.kicad_pcb")
    make(base, "base")
    ref = os.path.join(work, "reference")
    os.makedirs(ref)
    run([KICAD, "pcb", "export", "gerbers", "-o", ref + os.sep, "--layers", ",".join(COPPER + ["Edge.Cuts"]), base])
    run([KICAD, "pcb", "export", "drill", "-o", ref + os.sep, "--format", "excellon", "--excellon-units", "mm",
         "--excellon-separate-th", base])
    files = {lay: glob.glob(os.path.join(ref, f"*-{lay.replace('.', '_')}.*"))[0] for lay in COPPER}
    drills = sorted(glob.glob(os.path.join(ref, "*.drl")))
    failed = 0
    for case in cases:
        path = os.path.join(work, case, case + ".kicad_pcb")
        make(path, "base" if case == "same" else case)
        design = os.path.join(work, case, "design.toml")
        fwd = lambda p: p.replace("\\", "/")
        open(design, "w", encoding="utf-8").write(
            f'name = "connectivity-test-{case}"\nboard = "{fwd(path)}"\nout = "{fwd(os.path.join(work, case, "run"))}"\n'
            f'[reference]\ndir = "{fwd(ref)}"\ndrill = [{", ".join(chr(34) + fwd(d) + chr(34) for d in drills)}]\n'
            "[reference.layers]\n" + "".join(f'"{lay}" = "{fwd(f)}"\n' for lay, f in files.items()))
        r = subprocess.run([sys.executable, "-I", os.path.join(ROOT, "check.py"), design], capture_output=True, text=True)
        rp = os.path.join(work, case, "run", "report.json")
        if not os.path.exists(rp):
            print(f"FAIL {case}: the run wrote no report\n{r.stdout[-2000:]}\n{r.stderr[-2000:]}")
            failed += 1
            continue
        rep = json.load(open(rp, encoding="utf-8"))
        bad = expect(case, rep)
        c = rep["checks"]["connectivity"]
        summary = (f"lost {len(c.get('lost', []))}, shorts {len(c.get('shorts', []))}, moved {len(c.get('moved', []))}, "
                   f"grid limit {len(c.get('only_at_the_grid_limit', []))}, gate {'passed' if rep['gate'] else 'not passed'}")
        print(f"{'ok  ' if not bad else 'FAIL'} {case}: {summary}" + "".join(f"\n     - {b}" for b in bad))
        if bad:
            print("     " + "\n     ".join(c.get("output", [])))
        failed += bool(bad)
    print(f"{len(cases) - failed} of {len(cases)} passed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
