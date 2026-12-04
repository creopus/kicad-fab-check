# The design file

Each check is described by one TOML file: the KiCad board, the reference files to check it against, and anything
the check should know about them. Paths are relative to the design file, or absolute; the reference files' paths
are relative to `[reference] dir`. [examples/mb1936/design.toml](../examples/mb1936/design.toml) is a complete one.

Start the file with a comment that says where the design and its reference files come from, and under which
licence.

## Top level

| Key | Meaning |
| --- | --- |
| `name` | Short name; the run folder is `<runs root>/<name>` |
| `title` | Shown in the report (default: the name) |
| `board` | The KiCad board (`.kicad_pcb`). Only read: the run works on a copy |
| `variant` | The design variant the reference files are for. Passed to KiCad's Gerber and position exports; the position file then leaves out the parts the variant does not fit |
| `out` | Another run folder. The default runs root is `$FAB_CHECK_RUNS`, or `~/fab-check-runs`. Keep it out of synced folders (OneDrive, Dropbox, iCloud Drive): each run clears the previous one. A folder this tool did not make is never cleared |
| `connectivity` | `false` to leave out the connectivity check (default `true`). It needs a reference file for every copper layer of the board, and works on boards whose holes all go through the board |
| `kicad_drc` | `false` to leave out KiCad's own design rule check, which the report shows as a second opinion that does not decide the gate (default `true`) |

## `[reference]`

| Key | Meaning |
| --- | --- |
| `dir` | The folder holding the reference files |
| `drill` | The Excellon drill files: a list of paths, or of `{file = "...", plated = false}` tables. Without `plated`, a file is non-plated when its header says `FileFunction,NonPlated` or its name contains `NonPlated`, `non-plated` or `NPTH` |
| `netlist` | The reference's netlist (optional): an IPC-D-356 or IPC-D-356A file, or an ODB++ job (a `.tgz`, `.tar`, `.zip` or a folder), whose components' pins and vias are read with their nets |
| `odb_step` | The step to read from an ODB++ job that has several (default: the one called `pcb`, or the only one) |
| `placement` | A pick-and-place file (optional): CSV, tab-separated, or columns aligned under a header row |
| `placement_columns` | The pick-and-place file's column names, when the reader does not recognise them: `{ref = "...", x = "...", y = "...", rot = "...", side = "..."}` (any of these) |
| `placement_units` | `"mm"`, `"mil"` or `"in"`, when the file does not say |
| `placement_tolerance` | How far a part may sit from the reference's position, in mm (default 0.01) |
| `offset` | `[dx, dy]` in mm: reference coordinates = KiCad's absolute plot coordinates + this. Normally left out: the run finds it from the drill holes |
| `outline_on_all_layers` | `true` when the reference draws the board outline on every layer (some Gerber setups do): a reference-only difference within 0.3 mm of KiCad's outline is then explained |
| `px_per_mm` | Raster resolution (default 100, that is 0.01 mm per pixel; a difference from 3 pixels wide is reported) |
| `connectivity_px_per_mm` | Raster resolution of the connectivity check (default: `px_per_mm`). A coarser grid takes less time and memory on a large board; a gap or neck up to two pixels wide is at its limit |

## `[reference.layers]`

KiCad layer name to reference file, one line each: `"F.Cu" = "gerbers/board-top.gbr"`. KiCad's inner copper layers
are `In1.Cu`, `In2.Cu` and on, in stack order; masks `F.Mask`, `B.Mask`; pastes `F.Paste`, `B.Paste`; silkscreens
`F.SilkS`, `B.SilkS`; the outline `Edge.Cuts`. A Gerber X2 file names its layer in a `%TF.FileFunction` line; an
older one usually in its extension or name.

## `[reference.tolerance]`

Layer to distance in mm. With a tolerance, ink counts as missing only when the other file has nothing within that
distance: a presence check for features drawn slightly differently, such as lettering in another font renderer.
About 0.15 mm suits silkscreen lettering.

## `[reference.report_only]`

Layer to reason: the layer is compared and every difference listed, but it does not decide the gate. Say why, for
example `"F.SilkS" = "the lettering uses a font KiCad does not have"`.

## `[[explain]]`

A difference that is not a fault, with the reason. Never add one to make a gate pass: first find out what the
difference is, where, and why, from both files.

For a layer:

```toml
[[explain]]
layer = "F.Cu"                  # or "*" for every layer
region = [x0, y0, x1, y1]       # optional: reference coordinates in mm; a difference whose centre lies inside
side = "reference"              # optional: which file has the extra ink, "reference" or "board"
reason = "..."
```

For placement:

```toml
[[explain]]
check = "placement"
parts = ["J1", "J2"]
reason = "..."
```
