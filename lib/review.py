"""Build a folder for checking a run's layers by eye in KiCad's Gerber viewer, GerbView.

The folder (<run>/review) holds the reference's files and KiCad's, layer by layer and numbered in pairs (layers),
launchers that open them in GerbView (.cmd on Windows, .sh elsewhere), the run's difference images (diff), every
difference the run found with its place in the viewer's coordinates (differences.md), and a README with the method
(from lib/review.md). check.py builds it with --review.
"""
import datetime
import importlib.util
import os
import shutil

HERE = os.path.dirname(os.path.abspath(__file__))
LAUNCHER = ".cmd" if os.name == "nt" else ".sh"


def _gerbview():
    spec = importlib.util.spec_from_file_location("kicad_paths", os.path.join(HERE, "kicad_paths.py"))
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod.gerbview()


def counted(c):
    """a connectivity result's findings in words, as check.py writes them"""
    n = lambda k: len(c[k])
    return (f"{n('lost')} lost connection{'' if n('lost') == 1 else 's'}, {n('shorts')} short"
            f"{'' if n('shorts') == 1 else 's'}, {n('moved')} piece{'' if n('moved') == 1 else 's'} of copper on another "
            "group")


def viewer(x, y):
    """a point as GerbView's status bar shows it: y counted downward"""
    return round(x, 3), round(-y, 3) + 0.0


def launcher(path, gerbview, files):
    if LAUNCHER == ".cmd":
        args = " ".join(f'"{f}"' for f in files)
        text = f'@echo off\r\ncd /d "%~dp0"\r\nstart "" "{gerbview}" {args}\r\n'
        open(path + LAUNCHER, "w", encoding="utf-8", newline="").write(text)
    else:
        args = " ".join("'" + f.replace("'", "'\\''") + "'" for f in files)
        open(path + LAUNCHER, "w", encoding="utf-8", newline="").write(
            f'#!/bin/sh\ncd "$(dirname "$0")"\n"{gerbview}" {args} >/dev/null 2>&1 &\n')
        os.chmod(path + LAUNCHER, 0o755)


def build(out, report, ours, ref, k_drill, order):
    """the review folder of a run; ours {layer: KiCad's Gerber}, ref the design file's [reference] (resolved),
    k_drill KiCad's drill files, order the layers in viewer order"""
    kit = os.path.join(out, "review")
    lay_dir = os.path.join(kit, "layers")
    os.makedirs(lay_dir)
    os.makedirs(os.path.join(kit, "diff"))
    ref_files, kicad_files, both = [], [], []
    n = 0
    for lay in order:
        n += 1
        r = f"{n:02d} {lay} reference{os.path.splitext(ref['layers'][lay])[1]}"
        k = f"{n:02d} {lay} KiCad{os.path.splitext(ours[lay])[1]}"
        shutil.copy2(ref["layers"][lay], os.path.join(lay_dir, r))
        shutil.copy2(ours[lay], os.path.join(lay_dir, k))
        ref_files.append(os.path.join("layers", r))
        kicad_files.append(os.path.join("layers", k))
        both += [ref_files[-1], kicad_files[-1]]
    n += 1
    drill_r = [f if isinstance(f, str) else f[0] for f in ref["drill"]]
    for i, f in enumerate(drill_r, 1):
        name = f"{n:02d} drill reference" + (f" {i}" if len(drill_r) > 1 else "") + ".drl"
        shutil.copy2(f, os.path.join(lay_dir, name))
        ref_files.append(os.path.join("layers", name))
        both.append(ref_files[-1])
    for f in k_drill:
        kind = "NPTH" if "NPTH" in os.path.basename(f).upper() else "PTH"
        name = f"{n:02d} drill KiCad {kind}.drl"
        shutil.copy2(f, os.path.join(lay_dir, name))
        kicad_files.append(os.path.join("layers", name))
        both.append(kicad_files[-1])
    gerbview = _gerbview()
    launcher(os.path.join(kit, "1 Overlay - every layer (reference, then KiCad)"), gerbview, both)
    launcher(os.path.join(kit, "2 Reference only - every layer"), gerbview, ref_files)
    launcher(os.path.join(kit, "3 KiCad only - every layer"), gerbview, kicad_files)
    layers = report["checks"]["layers"]
    for lay, x in layers.items():
        shutil.copy2(x["diff_image"], os.path.join(kit, "diff", os.path.basename(x["diff_image"])))

    # every difference, in the viewer's coordinates
    dm = [f"# Differences found by the run of {report['date']}", "",
          "Coordinates as GerbView's status bar shows them (mm; y counted downward). Kind: which file has the extra ink.",
          ""]
    for lay, x in layers.items():
        dm += [f"## {lay}", "", f"{x['patches']} differences; {x['unexplained_count']} unexplained"
               + ("" if x["gated"] else f" (reported, not gated: {x['report_only']})"), ""]
        rows = [(p, "**unexplained**" + (f", **{p['connectivity']}**" if p.get("connectivity") == "changes a connection"
                                          else f", {p['connectivity']}" if p.get("connectivity") else ""))
                for p in x["unexplained"]] + [(p, p["reason"]) for p in x.get("explained_patches", [])]
        if rows:
            dm += ["| # | Kind | Centre x, y | Size mm | Area mm2 | Why |", "|---|---|---|---|---|---|"]
            for i, (p, why) in enumerate(rows, 1):
                vx, vy = viewer(*p["centre_mm"])
                dm.append(f"| {i} | {p['kind']} | {vx}, {vy} | {p['size_mm'][0]} x {p['size_mm'][1]} | "
                          f"{p['area_mm2']} | {why} |")
            dm.append("")
    conn = report["checks"].get("connectivity")
    if conn and conn.get("ok") is not None:
        dm += ["## Connectivity", "",
               "same: every end point joined as in the reference" if conn["ok"] else
               f"{counted(conn)}, {len(conn['only_at_the_grid_limit'])} more at the limit of the grid. The end "
               "points involved are in report.md (coordinates there are the Gerber files', y up). The copper "
               "differences that change a connection:", ""]
        if conn["patches"]:
            dm += ["| # | Layer | Kind | Centre x, y | Size mm | Effect |", "|---|---|---|---|---|---|"]
            for i, p in enumerate(conn["patches"], 1):
                b = p["box_mm"]
                vx, vy = viewer((b[0] + b[2]) / 2, (b[1] + b[3]) / 2)
                dm.append(f"| {i} | {p['layer']} | {p['kind']} | {vx}, {vy} | {b[2] - b[0]:.3f} x {b[3] - b[1]:.3f} | "
                          f"{p['effect']} |")
            dm.append("")
    open(os.path.join(kit, "differences.md"), "w", encoding="utf-8").write("\n".join(dm) + "\n")

    # README
    px = next(iter(layers.values()))["px_per_mm"] if layers else 100
    found = []
    for lay, x in layers.items():
        if x["patches"] == 0:
            line = f"- **{lay}:** no difference."
        else:
            line = (f"- **{lay}:** {x['patches']} differences, {x['unexplained_count']} unexplained"
                    + (f" ({x['unexplained_area_mm2']} mm2)" if x["unexplained_count"] else "") + ".")
            line += "".join(f" {e['patches']} explained: {e['reason']}." for e in x["explained"])
            if x.get("unexplained_count") and "changes_a_connection" in x:
                line += (f" {x['changes_a_connection']} of the unexplained change a connection." if
                         x["changes_a_connection"] else " None of the unexplained changes a connection.")
        if not x["gated"]:
            line += f" Reported, not gated: {x['report_only']}"
        found.append(line)
    if conn and conn.get("ok") is not None:
        found.append("- **Connectivity:** " + ("every end point joined as in the reference." if conn["ok"] else
                                               counted(conn) + "."))
    files = [f"| `1 Overlay - every layer (reference, then KiCad){LAUNCHER}` | Opens every pair in GerbView |",
             f"| `2 Reference only - every layer{LAUNCHER}` | The reference's files alone |",
             f"| `3 KiCad only - every layer{LAUNCHER}` | KiCad's files alone |",
             "| `layers` | The files, numbered in pairs: each reference layer, then KiCad's; the drill files last |",
             "| `diff` | The run's difference image of each layer |",
             "| `differences.md` | Every difference the run found, with its place and why it is explained |"]
    text = open(os.path.join(HERE, "review.md"), encoding="utf-8").read().format(
        title=report["title"], built=datetime.date.today().isoformat(), run_date=report["date"],
        gate="passed" if report["gate"] else "NOT passed", files="\n".join(files), px=f"{px:g}",
        limit=f"{3 / px:g}", found="\n".join(found), board=report["board"])
    open(os.path.join(kit, "README.md"), "w", encoding="utf-8").write(text)
    return kit
