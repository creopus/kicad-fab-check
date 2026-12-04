---
name: kicad-fab-check
description: Check a KiCad board against the manufacturing files it should reproduce (Gerber layers, Excellon drill, a netlist in IPC-D-356 or ODB++, a pick-and-place file), including which pads and holes the copper joins, and review the differences by eye. Use when someone wants to verify a KiCad design against released fabrication files, check a converted or redrawn board, or confirm that a release still matches its KiCad source.
---

# Check a KiCad board against its manufacturing files

This repository exports a KiCad board's own fabrication files with KiCad 10 and compares them with reference files:
every layer, every hole and slot, which pads and holes the copper joins and, where there are references for them, the
netlist and the placement. A run ends in a gate that passes only when the two agree, or when every difference left is
explained with a reason.

The tool does the exporting and the comparing. Your part: find out what the board and the reference files are, write
the design file, run the check, read its report, and work through what it found with the user. Run every command from
the repository root, the folder holding `check.py` (three levels above this skill's folder, `${CLAUDE_SKILL_DIR}`).
Use `python` on Windows and `python3` where that is the name, always with `-I`.

Background, when you need it: `README.md`, `docs/design-file.md` (every key of the design file), `lib/review.md` (the
review by eye).

## Ground rules

1. **Everything stays on this computer.** The tool uploads nothing. Do not upload, post, commit or send design files,
   reports, images or exported files anywhere. What you read becomes part of this conversation, so for a design
   under NDA or other restrictive terms, confirm with the user before you read its files or reports, and read
   reports rather than design files where you can.
2. **The licence decides what may be shared.** Ask whose design it is and under which terms before anything else,
   write it in the design file's header comment, and follow it when the user wants to publish anything.
3. **Never change the board or the reference files.** The run exports from a copy of the board. Runs go to
   `~/fab-check-runs/<name>/` (or `$FAB_CHECK_RUNS`), never inside the repository, the design's folder or a synced
   folder (OneDrive, Dropbox, iCloud Drive): each run clears the previous one.
4. **Ask first** before installing anything (Python packages, KiCad) and before downloading anything (say what, from
   where, and how big). Never accept a licence, terms or a sign-up for the user.
5. **A failing check is a finding.** Never loosen a tolerance, make a layer report-only, or add an `[[explain]]`
   entry to make a run pass. A difference is explained only when you have shown the user what it is, where, and
   why, with evidence they can look at, and they agree.
6. **Report what the run says.** A gate that failed is reported as failed, with its reasons. Do not round a result up.

## 1. Understand the task

Ask in one message, and skip what the user already said:

- **The KiCad board:** where the `.kicad_pcb` is, and the design variant if there are several.
- **The reference files:** Gerbers and drill files, and a netlist (IPC-D-356, or an ODB++ job) and a pick-and-place
  file if there are any; where they come from (the design's own release, a fab's package, another revision) and how
  they were made.
- **Ownership and licence:** the user's own design, a public design under a licence (which one), or a design under
  NDA or restrictive terms.
- **What they want:** the gate, a review by eye, or both.

## 2. Check the tools

```
python --version                  # 3.11 or newer
python -I lib/kicad_paths.py      # where KiCad 10's kicad-cli and GerbView are
python -I -c "import numpy, shapely, scipy, PIL"
```

- Missing Python packages: suggest a virtual environment (`python -m venv .venv`, then `pip install -r
  requirements.txt` in it), and run it only once the user agrees. Not `pip install --user`: `python -I` ignores
  those packages.
- **KiCad 10** exports the board's files (https://www.kicad.org/download/). The user installs it; if it is somewhere
  unusual, set `KICAD_CLI` (and `GERBVIEW` for the review).
- Tested with KiCad 10.0.8 on Windows 11. On another version or system, say so, and let the checks show whether it
  matters.

## 3. Identify the reference files

| What | Usually |
| --- | --- |
| Gerber layers | A Gerber X2 file names its layer in a `%TF.FileFunction` line (`Copper,L1,Top`, `Soldermask,Bot`, `Legend,Top`, `Profile`). Older files: by extension (`.gtl`/`.gbl` top and bottom copper, `.g1`, `.g2`... or `.gp1`... inner layers, `.gts`/`.gbs` mask, `.gtp`/`.gbp` paste, `.gto`/`.gbo` silkscreen, `.gko`/`.gm1` outline) or by name |
| Drill (Excellon) | `.drl`, `.txt`, `.xln`, `.tap`; plated and non-plated holes often in separate files, round holes and slots sometimes too |
| Netlist | IPC-D-356 or 356A: `.ipc`, `.356`, `.ipc356`; or an ODB++ job (`.tgz`, `.tar`, `.zip`, or a folder holding `steps/<step>/eda/data`), which carries the netlist too |
| Pick-and-place | a `.csv` or `.txt` table with designator, x, y, rotation and side columns |

Confirm what each file is from its first lines, not from its name alone. Inner layers must be paired in stack order:
check them against the stack-up if the files come with one. Keep the inputs in a folder of their own outside the
repository, or under `examples/<name>/inputs/`, which git ignores.

## 4. Write the design file

Copy `examples/mb1936/design.toml` and put it beside the inputs (paths are relative to it). Start it with a comment
that says where the design and the reference files come from and under which licence. Every key is in
`docs/design-file.md`. What needs care:

- `[reference.layers]`: pair every layer you want checked with its reference file.
- `variant`: when the design has variants, the one the reference files were made for.
- `outline_on_all_layers = true` when the reference's copper and mask layers draw the board outline.
- Silkscreen: a tolerance of about 0.15 mm when the reference was made by another program, whose font renderer
  shapes lettering differently. If the lettering differs in kind (another font), tell the user, and only with their
  agreement make the layer report-only, with the reason.
- Placement: if the run says it cannot find the designator, x and y columns, name them in `placement_columns`.

## 5. Run

```
python -I check.py <design file> --review
```

The run aligns the board to the reference from the drill holes and says how many holes match: nearly all should.
If far fewer do, the drill files are probably of another revision, or the reference is mirrored or rotated; tell the
user before going on. Times: about 6 minutes for the example's 6-layer board at 0.01 mm per pixel,
most of it the layer comparisons. Start it in the background, follow its output, and tell the user it is running.

## 6. Read the report and act on it

Each run writes `report.md` and `report.json` in its run folder. Read the gate first, then every check that failed.
For each difference left, work out which case it is:

1. **Wrong setup:** reference files of another revision or variant, a layer paired with the wrong file, a wrong
   offset. Fix the design file and run again.
2. **The reference's own difference:** something the reference draws that is not a board feature (an outline on
   every layer, a frame, a note), or a reference made before a late change to the design. Show the user the
   evidence (both files at that place); with their agreement, record it as an `[[explain]]` entry whose reason
   names the evidence.
3. **A real difference on the board:** the KiCad board does not make what the reference describes. That is the
   finding: describe it exactly (layer, place, size, which file has what), look at the difference image, and help
   the user decide whether the board or the reference is right.
4. **Edge noise:** the noise filter handles it. A patch that stays a hairline when zoomed in is noise; one that grows
   is real. Never decide this without looking.

Show the user the images you base a conclusion on (`<run>/diff/*.png`). Never claim a pass the report does not show.

**Connectivity.** The run works out which pads and plated holes the copper joins, in the reference's files and in
KiCad's, and compares the two (`lib/connectivity.py` says how):

- A **lost connection** (joined in the reference, apart on the board) or a **short** (apart in the reference, joined
  on the board) is a real finding, found either from the end points (pads and holes) or from where the copper lies
  (a pour refilled on another net). Name the pads involved (the report names them from the netlist when there is
  one), find the copper differences marked "changes a connection", and show the user both.
- **Uncertain** findings hang on a gap or neck one or two pixels wide. Look at the place before judging; a finer grid
  (`connectivity_px_per_mm`) or the review by eye settles it.
- Each unexplained copper difference is marked **changes a connection** or **connectivity unchanged**. The second is
  not a pass: a thinner pour still connects but carries less current and heat. With the user's agreement, it may be
  explained in the design file, citing the connectivity result as the evidence.
- **KiCad DRC** is a second opinion that does not decide the gate: KiCad's own check of the board's copper against
  the board's own nets. Some items it lists may be open in the original too (solder jumpers, for example); the
  connectivity check tells those apart.

## 7. Review by eye

With `--review` the run builds `<run>/review`. Its README gives the method: the launchers open the reference's layers
and KiCad's in pairs in GerbView, the reference's as the active layer in XOR mode, and `differences.md` lists every
difference the run found with its place. Walk the user through the first pair.

## 8. Hand over

- Tell the user what the gate says, every difference that was explained and why, and every one that was not; and
  whether the copper joins the same pads and holes as the reference's.
- Point them to `report.md`, the difference images and the review folder.
- Sharing: only as the design's licence allows; a proprietary or NDA design is not shared at all without its owner's
  permission.
