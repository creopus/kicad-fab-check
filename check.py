"""Check a KiCad board against the manufacturing files it should reproduce.

Usage: python -I check.py <design.toml> [--review]

The design file (TOML; docs/design-file.md) names the KiCad board and the reference files: Gerber layers and
Excellon drill files and, where there are any, an IPC-D-356 netlist and a pick-and-place file. The run

  1 aligns   exports the board's drill with KiCad 10's kicad-cli and finds the shift that brings its holes onto the
             reference's (or takes the design file's offset)
  2 exports  from a copy of the board whose drill and place origin carries that shift: every mapped layer, the drill,
             and the position file and IPC-D-356 netlist when there are references for them, all in the reference's
             coordinates. The board and the reference files are only read
  3 compares drill: every hole and slot; layers: rasterised at 0.01 mm per pixel, every difference explained by a
             rule or by the design file, or listed; netlist: pins, nets as pin sets, vias, unplated holes; placement:
             parts, side, position, rotation; and copper features under 0.01 mm
  4 reports  report.md and report.json in the run folder. The gate passes when every check agrees, apart from
             differences explained with a reason. With --review, a folder for checking the layers by eye in KiCad's
             Gerber viewer (lib/review.md gives the method)

The run folder is <runs root>/<name>, the runs root being $FAB_CHECK_RUNS or ~/fab-check-runs, unless the design file
names another (out). Each run clears the previous one; a folder this tool did not make is never cleared.
"""
import argparse
import datetime
import glob
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import time
import tomllib

HERE = os.path.dirname(os.path.abspath(__file__))
LIB = os.path.join(HERE, "lib")
MARK = ".fab-check-run"
SYNCED = ("onedrive", "dropbox", "icloud", "google drive", "googledrive")


def load(name):
    spec = importlib.util.spec_from_file_location(name, os.path.join(LIB, name + ".py"))
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


kicad_paths, drill_diff, align, rules = load("kicad_paths"), load("drill_diff"), load("align"), load("rules")
KICAD = kicad_paths.kicad_cli()


def run(args, timeout=3600):
    t = time.time()
    r = subprocess.run(args, capture_output=True, text=True, timeout=timeout)
    if r.returncode:
        raise SystemExit(f"FAILED ({r.returncode}) after {time.time() - t:.0f} s: {' '.join(args)}\n"
                         f"{r.stdout[-2000:]}\n{r.stderr[-2000:]}")
    return r.stdout


def layer_order(name):
    """copper top to bottom, then mask, paste, silkscreen (front before back), outline, anything else"""
    if name == "F.Cu":
        return (0, 0)
    m = re.fullmatch(r"In(\d+)\.Cu", name)
    if m:
        return (0, int(m.group(1)))
    if name == "B.Cu":
        return (0, 999)
    rank = {"F.Mask": 1, "B.Mask": 2, "F.Paste": 3, "B.Paste": 4, "F.SilkS": 5, "B.SilkS": 6, "Edge.Cuts": 7}
    return (rank.get(name, 8), 0)


def gerber_layer(path):
    """The KiCad layer a Gerber file holds, from its X2 file function (%TF.FileFunction), or None"""
    head = open(path, encoding="latin-1").read(4000)
    m = re.search(r"%TF\.FileFunction,([^*]*)\*%", head)
    if not m:
        return None
    f = [p.strip() for p in m.group(1).split(",")]
    side = f[2] if len(f) > 2 else (f[1] if len(f) > 1 else "")
    if f[0] == "Copper" and len(f) > 2:
        n = int(f[1].lstrip("L"))
        return "F.Cu" if f[2].startswith("Top") else "B.Cu" if f[2].startswith("Bot") else f"In{n - 1}.Cu"
    front = side.startswith("Top")
    kinds = {"Soldermask": "Mask", "Paste": "Paste", "Legend": "SilkS"}
    if f[0] in kinds:
        return ("F." if front else "B.") + kinds[f[0]]
    if f[0] == "Profile":
        return "Edge.Cuts"
    return None


def set_aux_origin(text, x, y):
    """The board text with its drill and place origin at (x, y) mm"""
    entry = f"(aux_axis_origin {x:.6f} {y:.6f})"
    new, n = re.subn(r"\(aux_axis_origin\s+[-\d.eE+]+\s+[-\d.eE+]+\)", entry, text, count=1)
    if n:
        return new
    i = text.find("(setup")
    if i < 0:
        raise SystemExit("the board has no (setup ...) block")
    return text[:i + len("(setup")] + "\n\t\t" + entry + text[i + len("(setup"):]


def resolve(cfg, design):
    base = os.path.dirname(os.path.abspath(design))
    ab = lambda p, root=base: p if os.path.isabs(p) else os.path.normpath(os.path.join(root, p))
    cfg["board"] = ab(cfg["board"])
    ref = cfg["reference"]
    ref["dir"] = ab(ref.get("dir", "."))
    rd = ref["dir"]
    ref["drill"] = [ab(f, rd) if isinstance(f, str) else (ab(f["file"], rd), bool(f["plated"])) for f in ref["drill"]]
    ref["layers"] = {k: ab(v, rd) for k, v in ref.get("layers", {}).items()}
    for key in ("netlist", "placement"):
        if ref.get(key):
            ref[key] = ab(ref[key], rd)
    runs_root = os.environ.get("FAB_CHECK_RUNS") or os.path.join(os.path.expanduser("~"), "fab-check-runs")
    cfg["out"] = ab(cfg["out"]) if cfg.get("out") else os.path.normpath(os.path.join(runs_root, cfg["name"]))
    return cfg


def clear(out):
    if os.path.isdir(out) and os.listdir(out):
        if not os.path.exists(os.path.join(out, MARK)):
            raise SystemExit(f"{out} holds files this tool did not write; give the design file another out folder")
        for attempt in range(5):
            try:
                shutil.rmtree(out)
                break
            except OSError as e:
                if attempt == 4:
                    raise SystemExit(f"cannot clear {out} (a file in it may be open, in GerbView say): {e}")
                time.sleep(2)
    os.makedirs(out, exist_ok=True)
    open(os.path.join(out, MARK), "w").write("made by kicad-fab-check; cleared by each run\n")


def main():
    ap = argparse.ArgumentParser(description="Check a KiCad board against the manufacturing files it should reproduce.")
    ap.add_argument("design")
    ap.add_argument("--review", action="store_true", help="also build the folder for checking the layers by eye")
    args = ap.parse_args()
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    t0 = time.time()
    cfg = resolve(tomllib.load(open(args.design, "rb")), args.design)
    ref, name, out = cfg["reference"], cfg["name"], cfg["out"]
    explain = cfg.get("explain", [])
    for f in [cfg["board"]] + [f if isinstance(f, str) else f[0] for f in ref["drill"]] + list(ref["layers"].values()) \
            + [ref[k] for k in ("netlist", "placement") if ref.get(k)]:
        if not os.path.exists(f):
            raise SystemExit(f"not found: {f}")
    clear(out)
    report = {"name": name, "title": cfg.get("title", name), "date": datetime.datetime.now().isoformat(timespec="seconds"),
              "design_file": os.path.abspath(args.design), "board": cfg["board"], "reference": ref["dir"],
              "kicad": run([KICAD, "version"]).strip(), "checks": {}, "notes": []}
    head = subprocess.run(["git", "-C", HERE, "rev-parse", "--short", "HEAD"], capture_output=True, text=True)
    dirty = subprocess.run(["git", "-C", HERE, "status", "--porcelain"], capture_output=True, text=True).stdout.strip()
    report["tool"] = (head.stdout.strip() + (" (with uncommitted changes)" if dirty else "")) if head.returncode == 0 else "not a git checkout"
    if any(s in out.lower() for s in SYNCED):
        report["notes"].append(f"the run folder {out} is in a synced folder; each run deletes the last one's files there")
    variant = ["--variant", cfg["variant"]] if cfg.get("variant") else []

    # 1 align: the board's holes in KiCad's own coordinates, against the reference's
    work = os.path.join(out, "align")
    os.makedirs(work)
    run([KICAD, "pcb", "export", "drill", "-o", work + os.sep, "--format", "excellon", "--excellon-units", "mm",
         "--excellon-oval-format", "route", "--excellon-separate-th", "--drill-origin", "absolute", cfg["board"]])
    k_holes, _ = drill_diff.read(sorted(glob.glob(os.path.join(work, "*.drl"))))
    r_holes, _ = drill_diff.read(ref["drill"])
    if ref.get("offset"):
        dx, dy = (float(v) for v in ref["offset"])
        how = "the design file's offset"
    else:
        found = align.best_shift(r_holes, k_holes)
        if not found:
            raise SystemExit("the board and the reference drill files share no hole size; give [reference] offset")
        dx, dy, _ = found
        how = "found from the drill holes"
    matched = align.matches(r_holes, k_holes, dx, dy)
    report["alignment"] = {"shift_mm": [round(dx, 6), round(dy, 6)], "how": how, "board_holes": len(k_holes),
                           "reference_holes": len(r_holes), "matched": matched}
    print(f"== align: KiCad's holes moved by ({dx:.4f}, {dy:.4f}) mm ({how}) land on the reference's: "
          f"{matched} of {len(k_holes)} matched")
    if matched < 0.9 * len(k_holes):
        report["notes"].append(f"only {matched} of the board's {len(k_holes)} holes land on the reference's: the drill "
                               "files may be of another revision, or the reference mirrored or rotated")

    # 2 export from a copy of the board, its drill and place origin at the shift: everything in reference coordinates
    bdir = os.path.join(out, "board")
    os.makedirs(bdir)
    stem = os.path.splitext(os.path.basename(cfg["board"]))[0]
    board = os.path.join(bdir, stem + ".kicad_pcb")
    text = open(cfg["board"], encoding="utf-8").read()
    open(board, "w", encoding="utf-8", newline="").write(set_aux_origin(text, -dx, dy))
    pro = os.path.splitext(cfg["board"])[0] + ".kicad_pro"
    if os.path.exists(pro):
        shutil.copy2(pro, os.path.join(bdir, stem + ".kicad_pro"))
    fab = os.path.join(out, "fab")
    os.makedirs(fab)
    layers = sorted(set(ref["layers"]) | {"Edge.Cuts"}, key=layer_order)
    run([KICAD, "pcb", "export", "gerbers", "-o", fab + os.sep, "--layers", ",".join(layers),
         "--use-drill-file-origin", *variant, board])
    run([KICAD, "pcb", "export", "drill", "-o", fab + os.sep, "--format", "excellon", "--excellon-units", "mm",
         "--excellon-oval-format", "route", "--excellon-separate-th", "--drill-origin", "plot", board])
    pos = os.path.join(fab, stem + "-pos.csv")
    if ref.get("placement"):
        run([KICAD, "pcb", "export", "pos", "-o", pos, "--format", "csv", "--units", "mm", "--side", "both",
             "--use-drill-file-origin", *variant] + (["--exclude-dnp"] if cfg.get("variant") else []) + [board])
    ipc = os.path.join(fab, stem + ".ipc")
    if ref.get("netlist"):
        run([KICAD, "pcb", "export", "ipcd356", "-o", ipc, board])
    ours = {}
    for f in sorted(glob.glob(os.path.join(fab, "*"))):
        if re.search(r"\.(drl|csv|ipc|gbrjob)$", f, re.I):
            continue
        lay = gerber_layer(f)
        if lay:
            ours[lay] = f
    missing = [lay for lay in layers if lay not in ours]
    if missing:
        raise SystemExit(f"KiCad wrote no Gerber for {missing}: is the layer name right, and is it in the board?")
    print(f"== export: {len(ours)} layers, drill" + (", position file" if ref.get("placement") else "")
          + (", netlist" if ref.get("netlist") else ""))
    gate = True

    # 3 compare. drill
    k_drill = sorted(glob.glob(os.path.join(fab, "*.drl")))
    d = drill_diff.compare(ref["drill"], k_drill)
    report["checks"]["drill"] = {"ok": d["ok"], "output": d["lines"]}
    gate &= d["ok"]
    print("== drill:", "match" if d["ok"] else "DIFFERENCES", "|", d["lines"][0])

    # layers
    x0, y0, x1, y1 = rules.bounds(ours["Edge.Cuts"])
    frame = [x0 - 1, y0 - 1, x1 + 1, y1 + 1]
    px = float(ref.get("px_per_mm", 100))
    r_round, r_slots = drill_diff.read(ref["drill"])
    drill_hint = {"holes": [[round(x, 4), round(y, 4), d] for x, y, d, _ in r_round],
                  "slots": [[round(p[0], 4), round(p[1], 4), round(q[0], 4), round(q[1], 4), w] for p, q, w, _ in r_slots]}
    diffs = os.path.join(out, "diff")
    os.makedirs(diffs)
    report_only = ref.get("report_only", {})
    results = {}
    for lay in sorted(ref["layers"], key=layer_order):
        rfile, kfile = ref["layers"][lay], ours[lay]
        tol = float(ref.get("tolerance", {}).get(lay, 0.0))
        hint = {}
        if ref.get("outline_on_all_layers") and lay != "Edge.Cuts":
            hint["outline"] = {"gerber": ours["Edge.Cuts"], "band": 0.3}
        if lay.endswith(".Cu") or lay.endswith(".Mask"):
            hint.update(drill_hint)
        hints = "-"
        if hint:
            hints = os.path.join(diffs, f"hints-{lay.replace('.', '_')}.json")
            json.dump(hint, open(hints, "w"))
        png = os.path.join(diffs, f"{lay.replace('.', '_')}.png")
        t = time.time()
        res = json.loads(run([sys.executable, "-I", os.path.join(LIB, "gerber_diff.py"), os.path.join(LIB, "gbras.py"),
                              rfile, kfile, "0", "0", *[str(v) for v in frame], str(px), png, lay, str(tol), hints]
                             ).strip().splitlines()[-1])
        corners = rules.rounded_corners(kfile) if lay.endswith(".Mask") else None
        reasons, left, done = {}, [], []
        for bx0, by0, bx1, by1, area, kind in res.pop("all"):
            why = rules.classify(explain, lay, (bx0, by0, bx1, by1), kind, corners)
            patch = {"kind": "KiCad only" if kind == "c" else "reference only", "area_mm2": area,
                     "centre_mm": [round((bx0 + bx1) / 2, 3), round((by0 + by1) / 2, 3)],
                     "size_mm": [round(bx1 - bx0, 3), round(by1 - by0, 3)]}
            if why:
                n, a = reasons.get(why, (0, 0.0))
                reasons[why] = (n + 1, a + area)
                done.append(dict(patch, reason=why))
            else:
                left.append(patch)
        left.sort(key=lambda p: -p["area_mm2"])
        gated = lay not in report_only
        ok = not left
        res.update({"ok": ok, "gated": gated, "kicad_file": os.path.basename(kfile), "reference_file": rfile,
                    "diff_image": png, "seconds": round(time.time() - t),
                    "explained": [{"reason": r, "patches": n, "area_mm2": round(a, 3)}
                                  for r, (n, a) in sorted(reasons.items(), key=lambda kv: -kv[1][0])],
                    "unexplained_count": len(left), "unexplained_area_mm2": round(sum(p["area_mm2"] for p in left), 3),
                    "unexplained": left, "explained_patches": done})
        if not gated:
            res["report_only"] = report_only[lay]
        results[lay] = res
        gate &= ok or not gated
        print(f"== layer {lay}: {'match' if res['patches'] == 0 else ('explained' if ok else 'DIFFERS')}, "
              f"{res['patches']} differences, {len(left)} unexplained ({res['unexplained_area_mm2']} mm2)"
              + ("" if gated else ", reported only") + f", {res['seconds']} s")
    report["checks"]["layers"] = results

    # netlist
    if ref.get("netlist"):
        ok, lines = load("ipc356").compare(ref["netlist"], ipc)
        report["checks"]["netlist"] = {"ok": ok, "output": lines}
        gate &= ok
        print("== netlist:", "match" if ok else "DIFFERENCES", "|", lines[0])

    # placement
    if ref.get("placement"):
        pl = load("placement")
        rparts, notes = pl.read(ref["placement"], ref.get("placement_columns"), ref.get("placement_units"))
        kparts, knotes = pl.read(pos)
        why = {p.upper(): e["reason"] for e in explain if e.get("check") == "placement" for p in e.get("parts", [])}
        ok, lines = pl.compare(rparts, kparts, why, float(ref.get("placement_tolerance", pl.TOL)))
        report["checks"]["placement"] = {"ok": ok, "output": notes + knotes + lines}
        gate &= ok
        print("== placement:", "match" if ok else "DIFFERENCES", "|", lines[0])

    # copper features no fab can make
    tiny = [f"{lay}: {t}" for lay in sorted(ours, key=layer_order) if lay.endswith(".Cu")
            for t in rules.tiny_features(ours[lay])]
    report["checks"]["tiny_features"] = {"ok": not tiny, "output": tiny or ["none"]}
    gate &= not tiny
    report["gate"] = gate
    report["seconds"] = round(time.time() - t0)
    json.dump(report, open(os.path.join(out, "report.json"), "w", encoding="utf-8"), indent=1)
    open(os.path.join(out, "report.md"), "w", encoding="utf-8").write(markdown(report))
    if args.review:
        kit = load("review").build(out, report, ours, ref, k_drill, sorted(ref["layers"], key=layer_order))
        print("== review folder:", kit)
    print(f"== GATE {'PASSED' if gate else 'NOT PASSED'} ({report['seconds']} s); report: {os.path.join(out, 'report.md')}")
    return 0 if gate else 1


def markdown(r):
    c = r["checks"]
    a = r["alignment"]
    md = [f"# {r['title']}: fabrication check", "",
          f"{r['date']} · kicad-fab-check `{r['tool']}` · KiCad {r['kicad'].splitlines()[0]} · "
          f"design file `{os.path.basename(r['design_file'])}`", "",
          f"Board: `{r['board']}`  ", f"Reference: `{r['reference']}`  ",
          f"Alignment: KiCad's holes moved by ({a['shift_mm'][0]:.4f}, {a['shift_mm'][1]:.4f}) mm ({a['how']}) land on "
          f"the reference's: " + (f"{a['matched']} of {a['board_holes']} matched." if a["matched"] is not None
                                  else "not verified from the holes."), ""]
    md += [f"Note: {n}" for n in r["notes"]] + ([""] if r["notes"] else [])
    md += [f"**Gate: {'PASSED' if r['gate'] else 'NOT PASSED'}**", "", "| Check | Result |", "| --- | --- |",
           f"| Drill | {'match' if c['drill']['ok'] else '**differences**'} |"]
    for lay, x in c["layers"].items():
        if x["patches"] == 0:
            verdict = "match"
        elif x["ok"]:
            verdict = f"all {x['patches']} differences explained"
        else:
            verdict = f"**{x['unexplained_count']} unexplained** of {x['patches']} differences ({x['unexplained_area_mm2']} mm2)"
        if not x["gated"]:
            verdict += "; reported, not gated"
        md.append(f"| {lay} ({x['kicad_file']} vs {os.path.basename(x['reference_file'])}"
                  + (f", tolerance {x['tolerance_mm']} mm" if x["tolerance_mm"] else "") + f") | {verdict} |")
    for key, label in (("netlist", "Netlist (IPC-D-356)"), ("placement", "Placement")):
        if key in c:
            md.append(f"| {label} | {'match' if c[key]['ok'] else '**differences**'} |")
    md.append(f"| Copper features under 0.01 mm | {'none' if c['tiny_features']['ok'] else '**found**'} |")
    if c["layers"]:
        px = next(iter(c["layers"].values()))["px_per_mm"]
        md += ["", f"Coordinates are the reference files' (mm, y up). Layers are compared at {px:g} pixels per mm; a "
               f"difference narrower than {3 / px:g} mm is drawing noise and is not reported."]
    md += ["", "## Drill", "", "```"] + c["drill"]["output"] + ["```", "", "## Layers", ""]
    for lay, x in c["layers"].items():
        md.append(f"### {lay}")
        md.append("")
        md.append(f"Reference {x['ref_area_mm2']} mm2, KiCad {x['cand_area_mm2']} mm2 of ink; {x['patches']} differences."
                  + (f" Reported, not gated: {x['report_only']}" if not x["gated"] else "")
                  + f" Image: `{os.path.relpath(x['diff_image'], os.path.dirname(os.path.dirname(x['diff_image'])))}`")
        md.append("")
        for e in x["explained"]:
            md.append(f"- explained, {e['patches']} ({e['area_mm2']} mm2): {e['reason']}")
        for p in x["unexplained"][:15]:
            md.append(f"- **{p['kind']}** at ({p['centre_mm'][0]}, {p['centre_mm'][1]}), {p['size_mm'][0]} x "
                      f"{p['size_mm'][1]} mm, {p['area_mm2']} mm2")
        if x["unexplained_count"] > 15:
            md.append(f"- ... and {x['unexplained_count'] - 15} more unexplained (report.json lists every one)")
        md.append("")
    for key, label in (("netlist", "Netlist"), ("placement", "Placement"), ("tiny_features", "Copper features under 0.01 mm")):
        if key in c:
            md += [f"## {label}", "", "```"] + c[key]["output"] + ["```", ""]
    md.append(f"Run time {r['seconds']} s.")
    return "\n".join(md) + "\n"


if __name__ == "__main__":
    sys.exit(main())
