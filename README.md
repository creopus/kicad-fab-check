# kicad-fab-check

Check a KiCad board against the manufacturing files it should reproduce.

Whenever a design is converted to KiCad, redrawn in it, or edited before a new release, the same question comes up:
does the KiCad board still make the board that the released files describe? kicad-fab-check exports the board's own
fabrication files with KiCad 10 and compares them with the reference files: every Gerber layer, every hole and slot,
which pads and holes the copper joins, and, where there are references for them, the netlist and the placement. A run
ends in a gate that passes when the two agree, or when every difference left has a stated reason.

It comes with a [Claude Code](https://claude.com/claude-code) skill that sets up a check, runs it, and goes through the
report with you.

## What it checks

| Check | Against | How |
| --- | --- | --- |
| Drill | Excellon files | Every round hole and slot: position, size, plating |
| Layers | Gerber files: copper, mask, paste, silkscreen, any other layer | Both files rasterised in one frame at 0.01 mm per pixel; every difference from 0.03 mm wide is explained by a rule or by the design file, or listed with its place, size and which file has it |
| Connectivity | The copper layers and plated holes of both sets | Which pads and holes the copper joins, worked out from the Gerber and drill files alone; a lost connection or a short is listed with the pads involved, and each copper difference is marked as changing a connection or not |
| Netlist | An IPC-D-356 or IPC-D-356A netlist, or the one in an ODB++ job (optional) | Pins, nets as pin sets (renamed, split, merged), vias, unplated holes |
| Placement | A pick-and-place file (optional) | Parts, side, position, rotation |
| Tiny copper | KiCad's own files | Copper features under 0.01 mm, which no fab can make; in a converted design they usually stand in for something the import could not represent |
| KiCad DRC | The board | A second opinion that does not decide the gate: KiCad's own check of the copper against the board's own nets, its unconnected items and shorts, with the project's own rules and without the violations it excludes as reviewed |

## What a run does

1. **Align.** KiCad exports the board's drill, and the run finds the shift that brings its holes onto the reference's.
   It reports how many holes land; nearly all should.
2. **Export.** KiCad exports from a copy of the board whose drill and place origin carries that shift, so everything
   lands in the reference's coordinates and lines up exactly, in the report and in a Gerber viewer:
   - Gerbers for every mapped layer, plus the outline;
   - the drill files;
   - the position file, when there's a reference placement file;
   - the IPC-D-356 netlist, when there's a reference netlist.
3. **Drill.** Every round hole and slot is compared: position, size and plating.
4. **Layers.** Each mapped layer is drawn from both files at 0.01 mm per pixel. Every difference at least 0.03 mm wide
   is explained by a rule, explained in the design file, or listed with its place. The rules cover copper inside a
   drilled hole, rounded mask corners, and the reference's outline drawn on every layer.
5. **Connectivity.** Runs when every copper layer is mapped and all holes go through the board; otherwise the report
   says why it was left out.
   - Both sets' copper is joined layer to layer through each set's own plated holes.
   - Lost connections, shorts and copper on another group are listed.
   - A finding that depends on a one- or two-pixel gap or neck is marked uncertain.
   - Each unexplained copper difference from step 4 is marked "changes a connection" or "connectivity unchanged".
6. **Netlist.** Only with a reference netlist (IPC-D-356 or ODB++). Compares pins, nets as sets of pins, and vias with
   their nets.
7. **Placement.** Only with a reference pick-and-place file. Compares parts, side, position and rotation.
8. **Tiny copper.** KiCad's own Gerbers are searched for copper features under 0.01 mm, which no fab can make.
9. **KiCad DRC.** KiCad's own check, with the project's rules and without its reviewed exclusions. It reports
   unconnected items and shorts.
10. **Gate and report.**
    - The gate passes only if steps 3 to 8 all agree or are explained. The DRC in step 9 is reported but doesn't
      count.
    - The run writes `report.md` and `report.json`.
    - With `--review`, it also builds the folder for checking the layers by eye in GerbView.

## How a difference is judged

A difference is not a fault when:

- it lies wholly inside a drilled hole or slot, on a copper or mask layer: the drill removes it;
- it is a corner of a rectangular pad's mask opening, which KiCad rounds by its mask expansion and other tools may
  leave square;
- the reference draws the board outline on every layer (`outline_on_all_layers`), and it lies along the outline;
- the design file explains it, with the reason.

Everything else is listed in the report. A layer can be given a tolerance (a presence check for features drawn
slightly differently, such as lettering from another font renderer) or be reported without deciding the gate, each
with the reason in the design file. Neither is a way to make a run pass: an explanation says what a difference is and
why it is not a fault, with evidence from both files.

On the copper layers, each difference left is also marked: it changes a connection, or connectivity is unchanged.
One that changes no connection still keeps the gate shut until it is explained, since a thinner pour still connects
but carries less current and heat; the connectivity result is then the evidence the explanation can cite.

The report says which difference is which, and `--review` builds a folder for checking the layers by eye in KiCad's
Gerber viewer: each reference layer next to KiCad's, launchers, the difference images, and every difference with its
place ([lib/review.md](lib/review.md) gives the method).

## How connectivity is checked

Each set's copper layers are drawn in one frame, and the pieces of copper on each layer are joined through the plated
holes and slots of that set's own drill. The end points are the reference's plated holes and the pads it flashes on
its outer copper layers; each falls in one group of joined copper in each set. A group of the reference whose end
points fall in two or more of the board's groups has lost a connection; a group of the board whose end points fall in
two or more of the reference's is a short. Each piece of copper is also matched by where it lies: a piece that lies
mostly on copper the reference gives to another group (a pour refilled on another net, say) is listed even when no pad
changes group, while a pour edge that moved a little is not. A gap or neck one or two pixels wide is at the limit of
the grid: a finding that depends on one is reported as uncertain, never as a pass.
([lib/connectivity.py](lib/connectivity.py) gives the details.)

## What it doesn't check

- Whether a design suits its application: it compares a board with the files it should reproduce, and judges no
  design choice.
- Whether copper that still connects is good enough: a pour neck refilled thinner still connects.
- The schematic, and anything else the manufacturing files don't describe.

## Use it with Claude Code

```
git clone https://github.com/creopus/kicad-fab-check
cd kicad-fab-check
claude
```

Then ask, for example, "check my KiCad board in D:\designs\widget against the Gerbers in D:\designs\widget\release",
or type `/kicad-fab-check`. The skill ([.claude/skills/kicad-fab-check/SKILL.md](.claude/skills/kicad-fab-check/SKILL.md))
checks your tools, asks what the board and the reference files are and under which licence, writes the design file,
runs the check, and goes through the report and the review with you.

## Use it by hand

You need:

- KiCad 10.0 (tested with 10.0.8);
- Python 3.11 or newer with the packages in `requirements.txt`, best in a virtual environment (`python -m venv .venv`,
  activate it, `pip install -r requirements.txt`). The commands run Python with `-I`, which ignores packages
  installed with `pip install --user`.

`python -I lib/kicad_paths.py` shows which KiCad programs the tool finds; set `KICAD_CLI` or `GERBVIEW` to point it
elsewhere.

Write a design file for your board (every key is in [docs/design-file.md](docs/design-file.md); the example is a
complete one) and run:

```
python -I check.py design.toml --review
```

The run writes `report.md`, `report.json`, the difference images and the review folder to
`~/fab-check-runs/<name>` (`$FAB_CHECK_RUNS` moves them). It only reads the board and the reference files.

`python -I tests/connectivity_tests.py` tests the connectivity check on a small 4-layer board the script writes itself,
and on six copies of it with one fault each (a pour refilled on another net, a pour's neck cut, a via cut off from its
plane, two shorts, one of them at the limit of the grid, and a pour refilled with another clearance, which changes the
copper but no connection). It takes about 20 minutes and writes to `~/fab-check-runs/connectivity-tests`.

## Example: STM32MP257F-EV1

[examples/mb1936/design.toml](examples/mb1936/design.toml) checks the KiCad project of STMicroelectronics'
STM32MP257F-EV1 evaluation board (MB1936 Rev E: 6 layers, 806 fitted parts), a community conversion published at
[creopus/stm32mp257f-ev1-kicad](https://github.com/creopus/stm32mp257f-ev1-kicad), against ST's own Rev E
manufacturing files from st.com. The design and the files are ST's, under ST's Open Platform License Agreement; the
design file says how to get them. The run takes about 16 minutes:

```
cd examples/mb1936
python -I ../../check.py design.toml --review
```

What it finds (December 2026, KiCad 10.0.8):

| Check | Result |
| --- | --- |
| Alignment | All 2,417 of the board's holes land on ST's |
| Drill | Identical: 2,417 holes and 13 slots |
| Masks | Identical, apart from differences the rules explain: ST's outline, 9 square pad corners that KiCad rounds, and 6 openings that lie inside non-plated holes |
| Pastes | Identical, apart from ST's outline |
| Placement | All 806 parts on the same side and turned the same way. 11 connectors whose position ST gives as the centre of their pins and KiCad as their footprint origin are explained in the design file; 5 more (CN1, CN25, SB1 to SB3) sit away from both and are listed |
| Copper | 0.12 to 0.75 % of each layer's copper area differs. The project's pours were refilled in KiCad, which fills them by its own rules: the largest differences are pour fingers that ST's pours fill and KiCad's do not, and pour edges round holes, cut-outs and keep-outs. Every difference is listed; apart from 3 in the In4.Cu strip below, none changes a connection |
| Connectivity | All 5,676 end points (2,399 plated holes and 3,297 pads) are joined as in ST's files, in 1,008 groups on each side. One piece of copper is on another group: on In4.Cu, a strip of about 1 mm2 from (90.3, 68.4) to (92.6, 69.3) is VDDGPU copper in ST's files and GND copper on the board. There KiCad's VDDGPU pour leaves empty the narrow gaps between vias that ST's pour fills, and its GND pour fills the strip |
| Netlist | From ST's ODB++ job: each of the 672 nets joins the same pins, and all 2,223 vias are in the same places on the same nets. Listed: 15 non-plated holes that ST numbers as pins and the board leaves unnumbered, and 38 pins for which the two netlists give different points of the same pad (pads the board has as two pads with one number, and the 13 two-pad links LNK1 to LNK13) |
| Silkscreen | The lettering differs: KiCad shapes the text with its own font renderer |
| KiCad DRC (not gated) | No shorts and no unconnected items, with the project's own rules and the violations it excludes as reviewed |

The gate does not pass, and that is what the example is for: the check confirms everything that matches, and shows
exactly where a converted board still differs from the original and by how much.

## Your own designs

- Everything runs on your computer, and the tool uploads nothing. Runs go to `~/fab-check-runs/<name>`, outside the
  repository, and `examples/*/inputs/` is ignored by git.
- Keep run folders out of synced folders (OneDrive, Dropbox, iCloud Drive): each run clears the previous one.
- Claude Code sends what it reads (reports, command output, any file it opens) to the model as part of the
  conversation. Check your organisation's rules and your Claude data settings before using the skill on a design
  under NDA. The tool itself needs no model: you can run it by hand.

## Limitations

- Tested with KiCad 10.0.8 on Windows 11. The macOS and Linux paths in `lib/kicad_paths.py` are not tested yet.
- The two sets of files must differ by a shift only: a reference that is mirrored or rotated is not aligned, and the
  run says so (few holes match).
- A reference layer drawn as a negative (the film draws the clearances and the copper is what is left) is compared as
  it is drawn, so it does not match; such layers are not supported yet.
- Excellon files must declare their tools (`T1C0.35`). An older kind of drill file that gives its hole sizes only in
  comments, and changes tools with program stops, is not read yet.
- Pours are compared as stored in the board. KiCad fills a pour by its own rules, so a pour KiCad refilled differs from
  another tool's pour along its edges; the check lists those differences like any other, and says whether each
  changes a connection.
- The connectivity check needs a reference file for every copper layer, and works on boards whose holes all go through
  the board: with blind or buried vias it says so and leaves connectivity out. Its end points are the plated holes and
  the pads the reference flashes on its outer layers; a pad drawn as a filled region is not an end point, though its
  copper still joins others. When the reference draws its outline on every layer, copper within 0.3 mm of the outline
  is left out of it. On the example's 6-layer board it takes about 4 minutes and 3.8 GB of memory at 100 pixels per
  mm; a coarser grid (`connectivity_px_per_mm`) needs less of both.
- The layer check reports differences from 0.03 mm wide at the default resolution; thinner ones are drawing noise to
  it. The review by eye is there for what the check cannot judge.

## Licence

[Apache License 2.0](LICENSE); see also [NOTICE](NOTICE). No design files are included.

Found a board it judges wrongly? Open an issue, with a public design that shows it.
