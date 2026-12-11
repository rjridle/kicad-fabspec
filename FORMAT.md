# fab_drawing.toml format

The owner of the `fabrication/fab_drawing.toml` format. `fabspec/drawing.py` reads it and
writes the fabrication drawing into the board; `fabspec/package.py`, `fabspec/export.py`
and `fabspec/assembly.py` read the `[spec]`, `[export]` and `[assembly]` tables.

The file lives at `<board dir>/fabrication/fab_drawing.toml`. A board that has none is
drafted from a preset first (Create draft in the FabSpec window, or `fab-package draft`).

## Drawing data

Everything below is the drawing description; drafted and hand-written files use
the same format. Expressions are Python and the toml is trusted project data.

```text
What it changes in BOARD, and nothing else (every other byte is kept, line
endings too):
- every top-level gr_*/dimension item on the three drawing layers is removed
  and regenerated: Dwgs.User = sheet 1 graphics, Cmts.User = sheet 1 notes
  (so the User_Comments Gerber carries the notes), Eco1.User = sheet 2;
- (paper ...) and (title_block ...).
Re-running it is safe: the output depends only on DATA and the board, and the
uuids are uuid5 of a fixed namespace and the item's sequence number.

By default sheet 2 is plotted mirrored (kicad-cli --mirror flips the page
about its center, x -> PAGE_W - x), so it shows the secondary side as seen
from there. Sheet-2 items are given in the reading frame of the plotted sheet;
the drawing code writes them at the mirrored x with (justify ... mirror), and native
dimension objects (whose text would read backwards) are never used: every
dimension is drawn from lines, arrowheads and text. With [page] sheet2_view =
"primary", sheet 2 is not mirrored: it shows the secondary side as seen from
the primary side, like the Gerber data (for notes that say all layers are
viewed from the primary side). The plot step reads which from the board.

DATA (TOML) holds everything specific to the board; fabspec/drawing.py holds the
drafting. Tables:
  [page]        paper = "B" (B, C or D, landscape); sheet2_view =
                "secondary" (default, mirrored) or "primary".
  [title_block] title, company, comment1 (three title lines), date, rev,
                comment2..comment9: DWG NO, last modified, hardware class,
                drawing file, designer, checker, mechanical engineer, PDL,
                as the drawing sheets print them.
  [style]       optional overrides of STYLE below (text sizes in mm).
  [geometry]    name = "expression", evaluated in order. Expressions are
                Python, evaluated with the board facts and helpers below plus
                every name defined before. DATA is trusted project data.
  checks        list of expressions that must all be true, e.g. that a
                diameter the notes quote matches the copper. Run first.
  [notes]       text: one note per line, "LABEL|TEXT". LABEL "1." starts a
                general note, "1.1." etc. a sub-note, "a." a list item.
                sheet1 = {heading, heading_at, at, width, bottom}: the column
                on sheet 1; notes that don't fit above `bottom` continue, from
                the next general note, in sheet2 = {heading, heading_at, at}
                (sheet 1 then ends "(NOTES CONTINUED ON SHEET 2)"). Sheet 2's
                column is as wide as sheet 1's: a `width` in sheet2 is ignored.
                The run stops if that column would be drawn over the board
                view on sheet 2 (one line pitch is kept clear).
                Or sheet1b = {at, width, bottom}, or a list of them: more
                columns on sheet 1 (no heading), filled in order, so every
                note stays on sheet 1 and in the User_Comments Gerber. A
                general note goes whole into the first column with room; one
                too tall for the next column is split between its entries.
                Notes that don't fit all the columns stop the run.
  [[sheet1]], [[sheet2]]
                drawing items, written in the order given, after the board
                outline (Edge.Cuts, copied at THICK width) that each sheet
                gets first. No [[sheet2]] means a one-sheet drawing.
Items (`type` = ...). Points are [x, y] page mm (each an expression or a
number) or an expression giving a P; numbers may be expressions; text
fields are Python f-strings ("Ø{inch(2 * R)}", "{D:.2f}"; {{ for a brace):
  text     s, at, size ("txt" | "head" | "view" | mm), just ("left",
           "right", plus "top"/"bottom"), rot
  line     a, b, width, dash          circle   c, r, width, dash
  leader   tip, knee, end (optional), arrow (default true)
  callout  tip, knee, side ("left"|"right"), text (string or list): a leader
           with a 3 mm shoulder and the text lines stacked at its end
  tag      text, at: a lettered circle (hole tags)
  fcf      at (top left), symbol ("position" | "profile"), tol, datums (at
           most 3), dia (default: true for "position", false for "profile"):
           a feature control frame. datum (optional,
           a letter) attaches that datum's feature symbol to the frame
           (ASME Y14.5 (datum feature symbol attached to a feature control frame)):
           triangle on the frame's edge under the first cell, box 6 mm out; datum_side "below" (default) or
           "above". A datum item with the same letter on that sheet is
           then not drawn, so it can stand in while the frame is off
  datum    letter, box (center), tip, base ("h" | "v"): datum feature symbol
  vdim     x_feat, y0, y1, x_line, label, ext_from (optional),
           label_dx, label_dy (optional)
  hdim     x0, x1, y_feat, y_line, label, label_dx, label_dy (optional)
           label_dx / label_dy move the label from its default place, in
           mm in sheet coordinates (+x right, +y down; absent = 0): use
           them when a label is longer than its span. An empty label
           draws no text.
  table    at, title, cols ([[header, width], ...]), rows, footer
  stackup  at, title, width, layers ([{h, fill = "solid" | "cross_hatch" |
           "hatch", labels}]), legend {labels} (the legend ink under
           the last layer), legend_primary {labels} (the same above the
           first layer, for ink on the primary side), thickness {label, from,
           to} and datum {letter, at, label}: `from`, `to`, `at` are layer
           indices whose top edge is meant (len(layers) = bottom edge).
           The datum is not drawn (symbol, extension line, label) while the
           `datums` drawing element is off; `fcf` off alone leaves it
  notes    the notes column of this sheet ([notes] above)

Board facts and helpers available to expressions:
  P(x, y)           point with .x .y, + - and * by a number
  polar(c, r, deg)  c + r at deg (KiCad screen angle: y down, clockwise)
  m(p)              p mirrored for sheet 2 (PAGE_W - x; p itself when
                    sheet2_view = "primary")
  inch(mm, nd=3)    "0.116" -> ".116"; IN = 25.4
  width(s, size)    text width in mm; fcf_width(tol, ndatums, dia=True)
  table_bottom(group, sheet=1)
                    y of the bottom of the first table of that group,
                    with its footer line when it has one: place an item
                    below a table whose rows may change, e.g. a geometry
                    name DT_BOTTOM = "table_bottom('drill_table')" (define
                    the table's own names, such as TX, before it)
  PAGE_W, PAGE_H, PITCH (notes line pitch), TXT, HEAD, VIEW, math
  origin            the aux (drill/plot) origin
  centre            centre of the Edge.Cuts bounding box; edge_bbox
                    (x0, y0, x1, y1); edge_arcs: [.c, .r] of Edge.Cuts arcs
  fp(ref)           footprint: .pos, .rot, .pads [.num, .pos, .size, .drill]
  vias              [.pos, .size, .drill], sorted by y then x
  circles(layer)    gr_circles on a layer: [.c, .r, .w], smallest r first
  zones(net)        zones of a net: [.name, .layer, .pts, .bbox, .c, .r]
                    (.pts samples arcs every 5 degrees; .r = half the
                    bounding-box width, the radius of a circular zone)
  holes()           every drilled hole, pads first, then vias: [.pos, .drill,
                    .slot (an oval's long size, else None), .plated, .via,
                    .ref, .num, .pad, .kind, .layers, .axis]
  count_holes(d, plated=None, via=None, slot=None)
                    how many holes have drill d (mm); True or False counts
                    only plated holes / vias or the others; slot=False only
                    round holes, slot=<length> only slots that long
  edge_lines        Edge.Cuts lines: [.a, .b], file order

Board Setup facts (a name the toml defines itself wins):
  thickness         board thickness, mm (None when unset)
  copper_layers     the number of copper layers
  copper_finish     the copper finish as KiCad names it (e.g. "ENIG"), or None
  stackup           every stack-up layer, top to bottom: [.name, .type,
                    .thickness (mm), .material, .colour]
  coppers           the copper layers of the stack-up, top to bottom
  dielectrics       the other layers between them (core, prepreg), top to
                    bottom, not mask, silkscreen or paste: same fields
  oz_text(mm)       a copper thickness as ounces: 0.035 -> "1", 0.0175 -> "1/2",
                    "TBD" when the thickness is unset
and, only with `[spec]`:
  mask_colour       the solder mask colour as the library words it, e.g.
  legend_colour     "BLACK"; the silkscreen ink colour; "" when Board Setup
                    leaves it unset
  finish            the surface finish as the library words it, e.g.
                    "ELECTROLESS NICKEL IMMERSION GOLD (ENIG)", not KiCad's "ENIG"
  copper_oz         outer and inner copper weight as Board Setup gives them
  copper_oz_inner   (a number of ounces, or None when unset)
  profile_tol       the profile and position tolerance options as the notes
  position_tol      print them, cut before " [" (the inch part: ".010" for
                    ".010 [0.25]"; "0.25 MM" as typed; "TBD" while TBD)
The first group is read from Board Setup, `profile_tol` and `position_tol` from the options, each when
the drawing is generated, so a label written with them ("{mask_colour} SOLDER MASK", "{oz_text(coppers[0].thickness)} OZ CU",
"{inch(dielectrics[1].thickness)} [{dielectrics[1].thickness:.2f}] NOM",
"FINISH: {finish},") follows a Board Setup change; an fcf's `tol = "{position_tol}"` follows the option the
same way. A new draft writes every
stack-up label that states a board fact this way. A label typed in words (an
older toml, or one edited by hand) is corrected to Board Setup instead: see
"Typed stack-up labels" below.
```

## Moving the stack-up of an older drawing

A new draft hangs the stack-up 16 mm (the top margin) below the drill table, so a longer table
pushes it down, and centres the view titles on `VT`. A toml drafted before that keeps the
stack-up at a fixed page position, where a growing drill table can reach it. Re-drafting would
overwrite the toml, so edit it by hand. FabSpec says so when it draws a drawing whose stack-up
title is inside the drill table, or closer to it than a new draft leaves (9 mm): the log and the
window's preview note name this section, and the window shows a **Move stack-up** button beside
Refresh preview that does the two steps below when you ask (after one question; it is off while the
window has unsaved changes). Nothing moves on its own.

1. In `[geometry]`, after the names the drill table's `at` uses (`TX`, if it has one), add
   `DT_BOTTOM = "table_bottom('drill_table')"`.
2. In the `type = "stackup"` item, change the y of `at` to `"DT_BOTTOM + 16 + <n> * PITCH"`,
   where `<n>` is the number of strings in the item's `legend_primary = { labels = [...] }`
   (the ink lines above the first layer; 0 when it has none). Keep the x.

```toml
# before                                  # after, legend_primary has 2 labels
at = [350.0, 72.0]                        at = [350.0, "DT_BOTTOM + 16 + 2 * PITCH"]
```

The y is the top of the first layer; the stack-up's title sits `<n>` lines (and 7 mm) above it,
so its top clears the table by 9 mm, as in a new draft. To move the view titles too, add
`VT = "C.x"` to `[geometry]` and write `"VT"` as the x of the four `view_titles` items (their `at`
is `["VT", "Y1 + 14"]` or `["VT", "Y1 + 20"]`). A new draft adds a fixed offset to `C.x` when a
title would reach into the notes column: `C.x + 12`, say.

## Typed stack-up labels

A stack-up label whose typed words state a board fact that disagrees with Board Setup is
corrected on every run, with or without `[spec]`: the value is replaced by Board Setup's, in
the words a label prints, and the rest of the label (a tolerance after the value, a note
citation, a material specification) stays as typed. Only the parts outside `{}` are read.

| Fact | The value replaced | Example |
|---|---|---|
| Board thickness | the inch and mm nominals of the `inch [mm]` the thickness label starts with; a tolerance after either is kept | `.062 [1.57] ±10%` -> `.063 [1.60] ±10%`; `.063 ±.007 [1.60 ±0.18]` -> `.094 ±.007 [2.40 ±0.18]` |
| A dielectric's thickness | the same, in a layer's `NOM` label | `.048 [1.21] NOM` -> `.050 [1.26] NOM` |
| Copper weight | the ounces before `OZ` in an `L<n>` label (layer n of the stack-up) | `L1 PRIMARY: 2 OZ CU` -> `L1 PRIMARY: 1 OZ CU` |
| Solder mask colour | the colour word of a `SOLDER MASK` label | `GREEN SOLDER MASK, NOTE {note['solder_mask']}` -> `BLACK SOLDER MASK, NOTE {note['solder_mask']}` |
| Legend colour | the colour word of a `LEGEND` label | `LEGEND: WHITE,` -> `LEGEND: YELLOW,` |
| Finish | the finish right after `FINISH:`: the library's words for one or a KiCad finish name (`ENIG`), else a run of finish words (`FUSED TIN-LEAD`, `TIN/LEAD`) up to a comma; a bracket right after it that holds only a composition or a finish word (`(63/37)`, `(ENIG)`) goes with it | `FINISH: ENIG PER IPC-4552B,` -> `FINISH: ORGANIC SOLDERABILITY PRESERVATIVE (OSP) PER IPC-4552B,`; `FINISH: TIN/LEAD (63/37),` -> `FINISH: ELECTROLESS NICKEL IMMERSION GOLD (ENIG),` |

An inch value within .001 of Board Setup's agrees (`.062` for a 1.6 mm board); a millimetre value
agrees to two decimals. A finish label is never judged when Board Setup's finish is free text
(not one of KiCad's listed finishes): free text may name more than one finish, so a label that
names one of them is not wrong.

Generate and the command line (`fab-package`, `fab-drawing-edit.py`) write the corrected labels
into the drawing file, changing only those label strings, and their message lists each
correction: the label, the fact, the old value and the new. Refresh preview draws the corrected
labels and says the drawing file will be corrected at Generate; it writes nothing. A run with
nothing to correct says nothing about the stack-up. A label is left as typed, with a warning to
edit it by hand, when its value cannot be isolated (two colour words, a second finish word, more
than the finish before the comma of a run of finish words, a thickness label that starts with an
inch value in another form such as `.063` alone, the thickness after a `{}` part), when an `L<n>`
label cannot be paired with the board's layer n
(the stack-up's highest L number is not the board's number of copper layers), when the same text
stands at two places that Board Setup now gives different values, or when its string is written
with an escape or over several lines.
Not checked: material names, labels that name none of these, a "none" legend, and a thickness
label when the number of layers differs from the stack-up's (its layers cannot be paired).

### A changed number of copper layers

A stack-up drawn for another number of copper layers cannot be corrected label by label. The
draft guards it with the check `copper_layers == N`; when that check fails and the stack-up is
drawn, the run stops and says so. Re-draft the stack-up:

1. Draft the board again into another file: `fab-package draft BOARD_DIR --preset NAME -o
   new.toml` (NAME is `[spec] preset` in the drawing file).
2. In `fabrication/fab_drawing.toml`, replace the `[[sheet1]]` item with `type = "stackup"` by
   the one in `new.toml` (with any `[geometry]` name it uses that the file lacks, such as
   `DT_BOTTOM`), and the `copper_layers == N` check by its new one.
3. Generate again; delete `new.toml`.

## `group` (any `[[sheet1]]` / `[[sheet2]]` item)

An item may carry `group = "<name>"`. When the `[spec]` table switches that group off
(`[spec.elements] off = ["marking"]`), the item is skipped. Items without `group` are always
drawn, and `group` means nothing to the renderer otherwise. `"sheet2"` is a group name too:
switching it off gives a one-sheet drawing.

## Notes that continue on sheet 2

If the notes overflow sheet 1 into `[notes.sheet2]`, a `[[sheet2]]` item with
`type = "notes"` must exist, or the run stops with an error (the lines would vanish).

## `[spec]`

The spec tables replace `[notes].text` with the notes the preset and the board's facts resolve
to. The `[notes]` layout keys (`sheet1`, `sheet1b`, `sheet2`) stay as written. The FabSpec
window writes these tables; the ids they use (fields, choices, notes, elements, presets) are
defined in the library, described in [LIBRARY.md](LIBRARY.md).

| Key | Holds |
|---|---|
| `preset` | The preset id. |
| `locked` | Field ids kept when the preset changes ("Keep on preset change"). |
| `overrides` | Fields the preset requires that you chose to change anyway. |
| `outputs` | What Generate makes (the Outputs page). |
| `[spec.values]` | Field values that differ from what the preset, the board or the defaults give. |
| `[spec.custom]` | The typed text of a field set to Custom…. |
| `[spec.notes]` | `on` and `off`: note ids ticked or unticked by hand. `custom`: added notes, `{ after = "<note id>", label = "", text = "..." }` (an empty `label` is numbered automatically). |
| `[spec.notes.edits]` | `<note id> = "..."`: replacement wording for one note on this board. |
| `[spec.elements]` | `off`: the drawing element groups switched off (`"sheet2"` too). |

**Where a field's value comes from,** first match wins:
1. Board Setup, for the fields with `from_board` (layers, thickness, copper weights, finish,
   mask and legend colour, base material, impedance, IPC type): it is their only source. They
   can't be changed here, and a `[spec.values]` or `[spec.custom]` entry for one that says
   otherwise is ignored with a warning. A fact Board Setup leaves unset refuses the run (change
   it in Board Setup);
   for every other field:
2. `[spec.values]` and `[spec.custom]`;
3. the preset's values;
4. a `sets` of another chosen choice;
5. the field's `default`.

**Board Setup decides.** A value from step 2 or 3 whose choice `requires` a Board Setup field
to be something it no longer is gives way: the field is worked out again as if the value were
not there (the preset's value if Board Setup allows it, else step 4 or 5), and the run says so
in one line, for example "Finish specification was IPC-4552B (ENIG); Board Setup's Surface
finish is now HASL (hot-air solder leveling), tin-lead 63/37, so it is None named." It does not
give way when the preset requires it (no override), or when the value worked out again is ruled
out too: both are refused as a contradiction. A `requires` between two fields that are not
Board Setup's is refused as before.

Generate and `fab-package` then bring the file into step: they remove the value that gave way
(its `[spec.values]` line, and its id from `locked`) and the step-1 entries Board Setup
overrides, and say what they removed. Nothing else in the file changes; an entry that is not
on a line of its own in `[spec.values]` / `[spec.custom]` (or in a one-line `locked`) is not
removed, the file is left as it is and the run says so. The window and Refresh preview show
the result and write nothing; the window lists what Generate will remove. A second run says
nothing (only a preset's value that gives way is told on every run: it is not in the file).

A board finish of KiCad's "User defined" states nothing, so Board Setup leaves `finish` unset
and the run is refused until a finish is chosen there; an entry in `[spec.values]` or
`[spec.custom]` does not stand in for it. The half profile tolerance `profile_tol_half` is
worked out from `profile_tol` unless it is in `[spec.values]`.

**Which notes are shown:** a note is on when its `when` is true and it isn't `default = false`.
Then the chosen choices' `notes_on`/`notes_off` apply, then the preset's, then
`[spec.notes] on`/`off`. A note whose drawing elements aren't drawn is switched off, and a
sub-note is shown only with its parent. A spec that contradicts itself (a `requires` not met,
a note ticked on whose `when` is false, a `{note:id}` that points at a hidden note) is refused,
with the list of conflicts.

With `[spec]`, an item's text (a table's cells and a stack-up's labels too) can cite a note by id: `"SEE NOTE {note['material']}"` prints the
number the note has in this drawing, so the citation follows when notes are switched on or off.
`note['vias_open', 'vias_protected', 'vias_mask']` (several ids) prints the number of the first of those notes that is printed, for a
citation that must follow a setting (the draft's via row uses it); it is refused only when none of them prints.
A note that is not shown cannot be cited: the run stops, names the item and the notes by their Notes-page titles, and says the one change that makes a cited note print (a note unticked, a drawing element switched off, a condition that is false: it names the setting), or the few changes it takes when no single one is enough; when a parent note is off it names the parent. Switch it on, or take the citation out of the item. And a literal `NOTE 2` in any item that prints
is reported as one warning in the run's summary (an item whose group is switched off is not reported). Without `[spec]` there is no `note` name.

## `[export]`

Optional. Without it the Gerbers, drills and schematic PDF are exported with the defaults
below (`fabspec/export.py`); `--drill-origin plot` is the default when the board has
`(useauxorigin yes)`; `drill_origin` below overrides it.

```toml
[export]
gerbers = ["--board-plot-params"]      # replaces the gerber flags
drills = [["--format","excellon","--excellon-separate-th","--generate-map","--map-format","gerberx2"],
          ["--format","gerber","--excellon-separate-th"]]
drill_origin = "plot"                  # "plot" | "absolute"; default from useauxorigin
schematic = true                       # also export the schematic PDF (default true)
netlist = true                         # also export the IPC-D-356 netlist (default true)
pnp = false                            # also export the position (pick-and-place) file (default false)
zip = "{name}_fab_{date}.zip"          # {name} board name, {date} YYYY-MM-DD
```

`gerbers` is the argument list given to `kicad-cli pcb export gerbers` (after `-o` and before
the board); `drills` is a list of argument lists, one `kicad-cli pcb export drill` call each
(the output dir, `--drill-origin` and the board are added). The whole Gerber set is rewritten
on every run.

`netlist` adds `kicad-cli pcb export ipcd356`, which writes `fabrication/gerbers/<name>.d356`:
the IPC-D-356 netlist a fabricator tests a Class 3 board against (the 100% bare-board
electrical test of IPC-9252). `netlist = false` leaves it out.

`pnp = true` adds `kicad-cli pcb export pos --format csv --units mm --side both
--use-drill-file-origin`, which writes `fabrication/PnP/<name>-all-pos.csv` on every run that
exports the data files (the `gerbers` step, and so `package`). The file is written with LF line
endings, so an unchanged board gives a byte-identical file. It goes into the zip only when
`README.txt` lists it (see below).

## `[assembly]`

Optional; passed as is to `fabspec/assembly.py`, which documents its keys. One is `dwg_no`, the
assembly drawing's own drawing number (a string): when set, the DWG NO box of the top and bottom
views prints it instead of the board's number (`[title_block] comment2`); when empty or absent they
print the board's. The README's `[assembly]` table lists the other keys.

## The zip

`package` zips the files listed in `fabrication/README.txt`'s FILES section: the lines
indented two spaces whose first token starts with the board name and ends in `.gbr`, `.drl`,
`.gbrjob`, `.d356`, `.pdf` or `.csv`, up to the first blank line. The token may start with a
subfolder of `fabrication/`, such as `PnP/<name>-all-pos.csv`. Each is looked up in
`fabrication/gerbers/`, then `fabrication/`; `README.txt` goes last. A name inside the zip is flat
(no folders). A line that names a file of the board with any other type stops the run with an
error naming it, as a listed file that is not found does. Without a `README.txt` the Design Data Table's
file cells, plus the fab drawing PDF, are used and a message says so.
