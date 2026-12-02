# Checking {title} by eye: the reference's files against KiCad's

Built {built} from the run of {run_date} (gate {gate}). A new run with `--review` rebuilds this folder; close GerbView
first, since the run clears the folder.

## What's here

| Folder or file | What it holds |
|---|---|
{files}

## Set up the viewer (once)

1. Start `1 Overlay - every layer (reference, then KiCad)` (the `.cmd` file on Windows, `.sh` elsewhere). It opens
   GerbView, KiCad's Gerber viewer, with each of the reference's layers followed by KiCad's.
2. Units in mm (the "mm" button in the left toolbar); View > Show Grid off (in XOR mode its dots show as ticks);
   View > Show in XOR Mode on.
3. In the Layers Manager: right-click > Hide All Layers, then tick one pair only.
4. Give both layers of the pair the same colour (double-click each colour box, e.g. white). Matching ink turns black;
   only differences stay. To see whose a leftover is, untick one of the two: if it stays, it is the layer still
   ticked.
5. **Click the reference's layer of the pair, so that it is the active layer** (the arrow in the Layers Manager points
   at it). In XOR mode GerbView loses the negative ("clear") shapes of the pair's base layer, which is the visible
   layer that is not active, or a layer shown alone: a pour whose clearances are cut with clear shapes then looks
   solid, and every clearance round a via or pad shows as a false difference. KiCad's files have no clear shapes,
   so they look right in any mode; some tools' files do. To look at a file with clear shapes alone, turn XOR mode
   off.

## For each pair

1. **Whole board:** Zoom to Fit (Home). Only the differences the run explains (below) should be left.
2. **Sweep:** zoom in until about 20 mm of board fills the screen and sweep it in rows, panning with the middle mouse
   button held down. Look for shapes, not single dots.
3. **Each candidate:** zoom in on it. A real difference keeps its size on the board, so it grows on screen; drawing
   noise stays a hairline or vanishes (two files can draw the same arc as an arc and as short straight segments, so
   their edges land a fraction of a pixel apart). Note the layer, the x and y from the status bar and what you see,
   and take a screenshot; check it against `differences.md`.

Coordinates: GerbView's status bar shows y DOWNWARD, while Gerber files count y upward: the same point has the
opposite y. Every coordinate in this folder is as the status bar shows it.

The images in `diff` are the run's own comparison: grey in both, red the reference's only, blue KiCad's only
(compared at {px} pixels per mm, drawn at up to 50; differences thinner than the check reports still show). That
colour key is for the images, not for the viewer.

## What the run found

The run compares every layer at {px} pixels per mm and reports any difference from {limit} mm wide; each is explained
by a rule or by the design file, or listed (`differences.md` gives every one with its place):

{found}

## What a person adds

- anything different in kind: a missing feature, a shape filled that should be open, lettering or a logo out of place;
- mask and paste openings round fine-pitch parts and odd-shaped pads;
- differences thinner than {limit} mm, which the comparison drops as drawing noise;
- whatever the reference draws outside the board (notes, frames, title blocks), which the comparison leaves out.

Outside the overlays: open the KiCad board (`{board}`) and check about ten parts' position, rotation and pin-1 mark
against the reference's assembly drawing, if there is one.
