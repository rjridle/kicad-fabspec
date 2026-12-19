# FabSpec for KiCad

A KiCad 10 plugin that turns a finished board into a fabrication package and an
assembly drawing, from one **FabSpec** button in the PCB editor's toolbar. From one text file
(`fabrication/fab_drawing.toml`) it:

- writes a **fabrication drawing** into the board: the dimensioned sheet and the notes
  sheet, on the **B-size GSFC 500-PG-8700.2.5** drawing sheets (title block, revision
  block and Design Data Table), whose templates ship with the plugin;
- plots that drawing to `fabrication/<board>_FAB_DRAWING.pdf`;
- exports the **Gerber and drill files** and the **IPC-D-356 netlist** (`<name>.d356`, the reference for a Class 3 board's bare-board electrical test) with the Gerbers (and the schematic PDF);
- **zips the fab package**: the files listed in the board's `README.txt`;
- builds a four-page **assembly drawing** for the technician
  (`fabrication/<board>_ASSEMBLY.pdf`): notes and the INSTALL / DO NOT INSTALL parts
  tables, the top and bottom assembly views, and 3D renders;
- has one **FabSpec window** to set all of this and generate it: a spec editor with
  presets (General PCB, IPC-6012 Class 2 / 3, NASA GSFC Class 3/A space) that writes the
  drawing's notes for you, the choice of outputs, and a Generate button.

Everything it runs is `kicad-cli` from your KiCad install. Licence: MIT.
Author and contact: Ryan Ridley, ryan.j.ridley@nasa.gov.

Status: version 0.4.0, **testing**. Tested on **Windows** with KiCad 10.0.8 only.
**Linux and macOS are untested**: the plugin is written to work there, but nobody has
run it.

## Requirements

- **KiCad 10.0.x.** The plugin uses KiCad's IPC API, which older versions don't have.
- **Internet access on the first run.** KiCad makes a private Python environment for the
  plugin and installs its dependencies into it (`pypdf`, `reportlab`, `kicad-python`;
  see `requirements.txt`). Later runs are offline.
- **A Python 3.11 or newer interpreter that has wxPython.** On Windows and macOS use
  the Python that comes with KiCad (`bin\pythonw.exe` on Windows); it already has
  wxPython. On Linux KiCad doesn't bundle Python: use the system Python 3.11+ and
  install its wxPython package (for example `python3-wxgtk4.0` on Debian or Ubuntu),
  because the plugin's environment must see it.

## Install

### Plugin and Content Manager (all platforms)

1. Download `com.github.rjridle.kicad-fabspec-0.4.0.zip` from the
   [latest release](https://github.com/rjridle/kicad-fabspec/releases/latest) (or build it: see
   [Notes for developers](#notes-for-developers)).
2. KiCad's main window: **Plugin and Content Manager** → **Install from File...** →
   pick the zip → **Apply Pending Changes**.
3. Restart KiCad.

### Manual copy

Copy the whole plugin folder (the one holding `plugin.json`) to a folder named
`com.github.rjridle.kicad-fabspec` inside KiCad's plugins folder, then restart KiCad.

| System | Plugins folder |
|---|---|
| Windows | `<Documents>\KiCad\10.0\plugins\` (usually `C:\Users\<you>\Documents\KiCad\10.0\plugins\`) |
| macOS (untested) | `~/Documents/KiCad/10.0/plugins/` |
| Linux (untested) | `~/.local/share/kicad/10.0/plugins/` (some installs: `~/.var/app/org.kicad.KiCad/data/kicad/10.0/plugins/`) |

If you are not sure, **Preferences → Configure Paths** and the PCM install above avoid
the question.

### From a clone of the repository (WSL only: Windows KiCad)

**This installer is WSL-only, by design:** it finds Windows KiCad and its `pythonw.exe` from
inside WSL, and there is no native Linux or macOS installer. On every other setup install with
the Plugin and Content Manager above (Install from File today; the PCM repository once it is
published) or the manual copy.

`tools/install.py` copies the plugin from a clone into KiCad's plugins folder and sets KiCad's
API interpreter and server, so a `git pull` and a re-run bring the plugin up to date:

    python3 tools/install.py [--check] PLUGINS_DIR CONFIG_DIR PYTHONW BACKUP_DIR [SOURCE_DIR]

`PLUGINS_DIR` is the plugins folder (`<Documents>/KiCad/10.0/plugins`), `CONFIG_DIR` KiCad's
settings folder for that version (`.../AppData/Roaming/kicad/10.0`), `PYTHONW` the Windows
path of KiCad's `pythonw.exe`, `BACKUP_DIR` where `kicad_common.json` is copied before it
changes, and `SOURCE_DIR` the plugin tree (default: the clone the script is in). `--check`
changes nothing and exits 1 if anything would. It copies the same files as the zip holds (both
read `package-exclude.txt`, and from a git checkout both take only the files git tracks), writes
only what changed, and removes the
files an earlier run installed that have left the repo. A session-start script can run it on
every machine this way.

**A KiCad settings folder other than the default** (a KiCad started with its own
`KICAD_CONFIG_HOME`, for example a Linux AppImage): set `FABSPEC_KICAD_CONFIG` to that folder, the
one that holds the version folders (`10.0/`). The `fab-*` commands and the plugin then read and write
KiCad's settings there. Unset (or empty), the default is used as before. `tools/install.py` takes
its folder as an argument and does not read the variable.

The command-line commands `fab-package`, `fab-drawing-plot` and `fab-drawing-edit.py` are in
`bin/` of the clone, not in the plugin or the zip; link them into a folder on your `PATH`.

## Turn the API on and pick the interpreter

Once, in KiCad's main window: **Preferences → Preferences... → Plugins**.

1. Tick **Enable KiCad API**.
2. **Python interpreter**: the Python from the requirements above. On Windows,
   `C:\Program Files\KiCad\10.0\bin\pythonw.exe` (use `pythonw.exe`, not `python.exe`,
   so no console window opens).
3. OK, then restart KiCad.

## First run

Open a board in the **PCB editor**. The toolbar has one button, **FabSpec...**. It opens the
FabSpec window (see [The FabSpec window](#the-fabspec-window)): everything is changed,
updated and generated there. A board with no `fab_drawing.toml` yet opens it in draft mode.
Only one FabSpec window opens per board: clicking the button again brings the open window
to the front (Windows may flash its taskbar button instead; on other systems than Windows, it
says the window is already open). The window's title names the board file.

The first time the button runs, KiCad creates the plugin's environment and installs the
dependencies. This takes a minute or two and needs internet. If it fails, see
[Troubleshooting](#troubleshooting).

## Setting up a board

Everything lives next to the board, in a `fabrication/` folder:

```
my-board/
  my-board.kicad_pro
  my-board.kicad_pcb
  my-board.kicad_sch                  needed for the BOM export and the schematic PDF
  fab_presets/                        optional project presets (or in a parent folder)
  fabrication/
    fab_drawing.toml                  the drawing description (you write it, or Create draft does)
    README.txt                        lists the files the zip should hold (below)
    my-board_BOM.csv                  the bill of materials (exported on demand, below)
    assembly_overrides.csv            optional: build deviations (below)
    PnP/*-all-pos.csv                 optional: KiCad's position file; says which side each part is on
    gerbers/                          written by Generate
    my-board_FAB_DRAWING.pdf          written
    my-board.pdf                      written (schematic)
    my-board_ASSEMBLY.pdf             written
    my-board_fab_2026-11-11.zip       written
    fabspec.log                      written: what the last runs did
```

(`fab_presets/` is looked up in the board folder and each parent up to the folder that
holds `.git`, so one set of presets can serve many boards.)

Temporary files go in a `.fabspec-XXXX.tmp/` folder inside the board folder and are
removed when the run ends. Add `*.tmp` and `*.log` to your `.gitignore`.

**If you have no `fab_drawing.toml`:** open the FabSpec window and choose a preset, then
**Create draft**. It measures the board and writes a starter `fab_drawing.toml`. It refuses to overwrite an existing one,
and tells you the exact move if the board outline doesn't fit on the sheet.

**Title block:** the sheets print the board's title block (Title, Company, Revision,
Date, Comments 1–9). The toml sets them; Generate writes them into the board.
To see the same sheet while you edit the board, set **File → Page Settings → Drawing
sheet** to the plugin's `templates/500-PG-8700.2.5-B-dimensioned.kicad_wks`. This is
only for viewing: the plot steps always pass the plugin's own sheets to `kicad-cli`.

**`README.txt` and the zip:** the zip holds the files listed in the `FILES` section of
`fabrication/README.txt`: the lines indented by two spaces whose first word starts with
the board's name and ends in `.gbr`, `.drl`, `.gbrjob`, `.d356`, `.pdf` or `.csv` (after an optional subfolder such as `PnP/`), up to the first
blank line. A line of the board with any other type stops the run with a message naming it. Each is
looked up in `gerbers/` and then `fabrication/`. `README.txt` itself is
added last. With no `README.txt` it uses the files named in the drawing's Design Data
Table, plus the fab drawing PDF, and says so.

**The BOM:** the assembly drawing reads `fabrication/<board>_BOM.csv`. If that file is
missing it is exported from the schematic with `kicad-cli` (columns: Reference, Qty,
Value, Footprint, Datasheet, Manufacturer, Package, Description, URL, MPN, Digikey,
Part Type, Tolerance, Voltage Rating, Mounting Type, Power Rating, DNP; a symbol field
that doesn't exist is left blank). To control the BOM yourself, export your own with
those headings and keep it there. With neither the CSV nor the schematic, Generate skips the
assembly drawing with a log line (as it does the schematic PDF); choosing Assembly drawing PDF
as the only output stops with a message instead.

**`assembly_overrides.csv`:** columns `Reference,Value,Description,Manufacturer,MPN,Note`.
Each row *installs* a part the BOM marks Do Not Populate, with the fields given, and puts
its Note in the drawing's notes. Use it for a build deviation that isn't in the schematic
yet.

### The toml's tables

[FORMAT.md](FORMAT.md) describes the whole file. Besides the drawing description it can
hold three optional tables:

- **`[spec]`**: the choices the spec editor makes (preset, values, notes on and off).
- **`[export]`**: overrides for the Gerber, drill and netlist export and the zip name
  (`zip = "{name}_fab_{date}.zip"` is the default).
- **`[assembly]`**: the assembly drawing. Every key is optional:

  | Key | Default | Meaning |
  |---|---|---|
  | `paper` | `"A3"` | paper of the four pages (`A0`–`A5`, `A`–`E`) |
  | `scale` | `3` | plot scale of the two assembly views |
  | `min_ref_mm` | `0.7` | smallest height for reference designators on the Fab layer |
  | `high_z_parts` | `[]` | value prefixes of high-impedance parts |
  | `high_z_note` | `""` | note text for them; `{refs}` becomes their references. No note unless both are set |
  | `workmanship` | `""` | closing line of the notes. None unless set |
  | `dwg_no` | `""` | the assembly drawing's own drawing number, printed in the DWG NO box of the top and bottom views. Empty: those views show the board's number (the fab drawing's) |
  | `frames` | every DNP part whose outline encloses another part | references of the DNP parts drawn as frames: outlined without an X, so the fitted parts inside stay readable. Set it when a DNP part that should be crossed out (a connector, say) encloses fitted parts |
  | `polarized` | `SOIC\|SOT\|TO-\|Diode\|LED\|CP_\|Tantalum\|MMCX` | regex of footprints that get the "mind the orientation" note |
  | `to_can` | `TO-(18\|46\|5\|39)\b` | regex of footprints that get the metal-can note |

## The FabSpec window

One toolbar button, **FabSpec...**, opens one window. The spec, the outputs and the
generating all happen there; the window stays open while it generates. The command line
(`fab-package all|drawing|assembly|draft`) is separate and unchanged.

**Pages:** Standard and preset, Materials and finish, Vias and holes, Other, Notes,
Drawing elements (with a preview of the sheet) and **Outputs**. The first six are
described under [Spec and presets](#spec-and-presets). Outputs says what Generate makes.
Each line has hover text and a one-line description:

- the fab drawing: written into the board, plus its PDF;
- Gerber and drill files (by default the Gerber layers are the ones the board's Plot settings select), with the IPC-D-356 netlist (`gerbers/<name>.d356`, turned off by `[export] netlist = false`), and, with `[export] pnp = true`, the pick-and-place file (`PnP/<name>-all-pos.csv`);
- the schematic PDF;
- the zip, which forces its inputs on (shown grayed out);
- the assembly drawing.

The choice is saved in the toml's `[spec].outputs`.

**Preview.** The Drawing elements page shows, next to the element tree, the drawing sheet
the board would get from the settings on these pages. It is made from the board as last
saved, with your settings as they are now, even unsaved; the real board is never touched.
It updates about a second and a half after your last change, and takes a few seconds,
because KiCad's command line plots it. **Refresh preview** updates it at once; the old
picture stays, marked "Updating preview…", until the new one is ready. If the drawing has
two sheets, choose which one to show. Double-click the preview, or press **Enlarge**, for
a window you can resize and maximise: zoom with the buttons or the mouse wheel, drag to
move, **Fit to window** to go back, Escape to close. A problem shows as one line under
the preview. When an older drawing's stack-up meets the drill table, the line says so and a **Move
stack-up** button appears beside Refresh preview: it asks once, then applies FORMAT.md's hand edit
("Moving the stack-up of an older drawing") to the drawing file, and nothing else moves.

**When the board's project closes.** The window checks every two seconds that its board is
still open in KiCad. When you close the project (or open another in its place, close the PCB
editor or quit KiCad), the window closes by itself within a few seconds. With nothing unsaved
it writes nothing; with unsaved changes it asks once whether to save or discard them. A Generate
that is running finishes first. If the save fails, the window stays open with Generate and Refresh preview off,
because KiCad may now have another board open.

**Board Setup.** Ten settings come from KiCad's Board Setup and nowhere else: the layer
count, thickness, outer and inner copper weight, surface finish, solder mask and legend
colour, base material, impedance control and the IPC board type (see
[Spec and presets](#spec-and-presets)). The window reads the board again whenever you come
back to it from KiCad and before Refresh preview and Generate, from the open board when
KiCad is running, else from the saved file, so a change in Board Setup shows at once. The
sheet preview and Generate draw from the saved file: after changing Board Setup, save the
board in KiCad (the window says so when the saved file still lacks a setting).

**Hover text.** Every control has hover text. It stays while the pointer is on the control
and goes when the pointer leaves it: it is drawn by the window, not by Windows, whose own
tooltips disappear after about 30 seconds.

**Buttons.** **Generate** and **Open PDF** are on the left; **OK**, **Cancel** and
**Apply** are on the right.

- OK and Apply save `[spec]` (and the sample items you switched on). Cancel discards unsaved
  changes.
- Generate saves them if they changed, then asks once per window: "Generate saves the
  board in KiCad, writes the drawing into it and reloads it. Continue?". It then runs the
  outputs you ticked in a worker thread and keeps the window open: a progress bar, the
  steps as they happen in the status box, every button disabled while it runs, and a
  question if you close the window meanwhile. The summary (warnings, files written) ends
  up in the status box.
- Failures: the error appears in the error tint in the status box with an **Open log**
  button (`fabrication/fabspec.log`).
- Generate is disabled while the spec has conflicts, as OK and Apply are, and while no output is
  ticked. Its hover text says why.
- **Open PDF** lists the PDFs that exist for this board (the fab drawing, the assembly
  drawing, the schematic) and opens the one you choose in your PDF viewer. Nothing opens
  by itself after Generate. It is disabled while none exists and while Generate runs.

Generate **saves the board**, writes the drawing items into it and has KiCad reload it
(your undo history is lost). Nothing is overwritten until every step you asked for has
succeeded. The drawing is always written first, whatever the outputs.

**No `fab_drawing.toml` yet (draft mode).** The window opens on Standard and preset with
the banner "This board has no fabrication drawing yet. Choose a preset, then Create
draft". Every other page is disabled until the draft exists. **Create draft** writes the
toml (it never overwrites one) and the window loads it and works normally. The banner
then points at the TODO items in the toml (datums, frames, hole tags) and
[FORMAT.md](FORMAT.md). What the draft holds: [Drafting a fab drawing](#drafting-a-fab-drawing).

Without KiCad: `fabspec` is plain Python. `fabspec.package.run(pcb, runner.Cli(), steps)`
does what Generate does, given the dependencies and a `kicad-cli` on `PATH`.

## Drafting a fab drawing

**Create draft** in the FabSpec window, on a board with no toml, takes the preset you chose
and writes a starter `fabrication/fab_drawing.toml`, ready for Generate.

**Reads:**

- the board: its outline, holes, vias, physical stack-up and title block;
- the presets;
- the `.kicad_pro`, for the report below; it is never edited;
- the files already in `fabrication/gerbers/`, if any, for the Design Data Table (with none, the board's Plot settings: the table lists the Gerber layers they export; KiCad keeps a change in its Plot dialog only when you press Plot, and the draft reads the saved board).

**Writes:** only the toml. If `fabrication/fab_drawing.toml` exists, it stops and changes
nothing: move the file away to draft again. The board and the project are not touched.
Before writing, the draft runs the whole drawing in memory, so a fresh draft always
draws.

**The draft holds:**

- the title block, with TBD for what the board doesn't say;
- `[spec]`: the preset, plus what the board says that differs from it. The datum and
  tolerance notes are switched off there (`[spec.notes] off`, named in the summary), because
  the draft only has the datum symbols and frames as commented-out TODO items. Tick Datum
  feature symbols on the Drawing elements page (or the note "Datums A, B and C") and the window
  uncomments those sample items, switches the notes back on and says what is still TBD;
- the overall dimensions, and radius, chamfer and cut-out callouts;
- the drill table. Vias are tagged V, or V1, V2… for several sizes. Holes are tagged
  D, E, F…, skipping I, O and Q, because A, B and C are the datums. Every quantity is
  guarded by a `checks` entry, so a board change the table doesn't follow stops the run;
- the stack-up, with datum A on the primary side;
- the Design Data Table;
- the notes layout.

**Positions are offsets from board features** (the outline, `fp()`, `vias`, the board
center), so the drawing follows a board you move; the notes and tables stay in their
columns, and a check stops the run if the board moves into them.

**"The board is not placed for the drawing".** The 1:1 view goes between the notes column
and the tables, clear of the title and revision blocks. If the outline (with room for its
dimensions) doesn't fit there, Create draft refuses and gives the move, on the 2.54 mm grid. To
apply it:

1. Select everything, then **Edit → Move Exactly** by that amount.
2. Set the drill/place file origin to the coordinates the message gives (the old origin
   plus the move).
3. Tick **Use drill/place file origin** in **File → Plot** (`useauxorigin`), so the
   Gerber and drill coordinates don't change, and press **Plot**: KiCad keeps the change
   only then.
4. Save, then draft again.

A board too big for a B sheet at 1:1 is refused: draw it by hand.

**The project report** (in the summary and `fabspec.log`). Create draft doesn't fix any of these
itself:

- **Text variables:** it names the ones the B sheet uses that the project doesn't define,
  such as `SCALE`, `NEXT_ASSY` and `UNITS_INCH`. Define them, empty if unused, or the
  sheet prints them as `${...}`. The drawing always gives millimetres in brackets after the
  inch values, so it is a hybrid drawing in GSFC 500-PG-8700.2.5G's sense (units box, entry 17):
  set `UNITS_HYBRID` to `X` and leave `UNITS_INCH` and `UNITS_METRIC` empty.
- **Drawing sheet:** to see the B sheet while you edit, copy
  `templates/500-PG-8700.2.5-B-dimensioned.kicad_wks` into `fabrication/` and point the
  drawing sheet (`page_layout_descr_file`) at
  `${KIPRJMOD}/fabrication/500-PG-8700.2.5-B-dimensioned.kicad_wks`.

**Left to you:**

- The commented-out TODO items at the end of sheet 1: datums B and C (on two sample
  mounting holes), the position and profile feature control frames, and a hole tag with
  its leader per drill-table row. The two frames go off the board, 1 mm clear of the other
  items and of any footprint graphics past the edge: the profile frame under a one-line
  "BOARD PROFILE, ALL AROUND" callout, the position frame carrying datum B's symbol, with one
  leader to datum B's hole (with the frames off, datum B's own symbol stands on the hole). A
  frame's leader crosses the board only on its last stretch, from the edge nearest its hole. The
  hole tags go off the board too, after the frames: each with one straight leader to a hole of
  its row (a slot: to the slot's outline), crossing one edge at most 45° off square, shortest
  first. Two leaders on the same hole keep 0.5 mm there. When no
  spot is clear, the draft says so and the item's comment does too: move it by hand. Switch the element on in the window (Drawing elements page,
  or tick its note) to uncomment them, or uncomment them by hand. Either way, check the
  positions by eye and fill the TBD values in `[spec.values]`. The frames print the
  position and profile tolerances the notes print, so they follow a change of either (a frame's `tol` is
  `{profile_tol}` or `{position_tol}`; a 0.4.0 file's sample, still switched off, gets the name when you switch
  it on, but a frame already switched on keeps the figure it had: write those names in its `tol` to have it
  follow the options). An element with no items and
  no sample (an old or hand-made toml) shows off and locked, with the reason.
- The TBD title-block fields.
- The drill table's REMARKS, which are guessed from the reference prefix.
- The `# TODO` comments for slots and blind vias.
- **Final placement and overlaps.** Look at the PDF; items move by editing their
  expressions, or `TX` (the table column) in `[geometry]`.

**Groups:** every item has a `group`, so the spec editor can switch whole elements off:
`outline_dims`, `view_titles`, `drill_table`, `stackup`, `list_of_material`, `ddt` and
`notes`, plus `datums`, `fcf` and `hole_tags` for the TODO items.

Without KiCad: `fabspec.draft.draft(pcb, preset_id, today, report)` returns the toml
text and writes nothing. The `fab-package draft BOARD_DIR --preset ID` command-line
wrapper (not part of the plugin) writes it to `fabrication/fab_drawing.toml`, and also
never overwrites.

## Fab drawing format

Each board's drawing lives in `fabrication/fab_drawing.toml`: the title block, the views,
dimensions and callouts, the drill table, the stack-up, the notes and their layout on the
two B-size sheets, with sizes and counts written as expressions over the board's own
geometry (`X0..Y1`, `C`, `holes()`, `count_holes(...)`) and `checks` that stop a run
when the board no longer matches the drawing. Items can carry a `group` (for example
`drill_table`, `stackup`, `ddt`, `notes`) so the spec editor can turn whole elements off.
Each run **removes every graphic and dimension on the three drawing layers** (Dwgs.User for
sheet 1, Cmts.User for its notes, Eco1.User for sheet 2) and draws them again, and sets the
paper and title block; every other byte of the board is kept. Don't keep your own artwork
on those layers. [FORMAT.md](FORMAT.md) is the full reference.

## Spec and presets

The window's first pages pick the standards and fabrication parameters; the notes
follow from them. Its pages: Standard and preset, Materials and finish, Vias and holes,
Other, Notes (tick notes on and off, edit a note's text, add your own; a numbered
preview shows them as drawn; a note that depends on another sits under it, and its hover text
says what it goes with, what it is shown while, and what unticking it also switches off;
a note the drawing cites is locked, and the lock names the drawing element that cites it)
and Drawing elements (the element groups, as a tree). OK
and Apply write only the toml's `[spec]` tables (and uncomment the sample items you switched
on); the rest of the file is kept byte for
byte, and inside those tables only the changed values are edited where that is safe, so
their comments stay. A board whose toml has literal notes and no `[spec]` keeps them until you save a
spec (you see the old and new notes side by side first).

- **The catalogue** is `fabspec/library/`: `options.toml` (each parameter, its choices
  and what each choice sets or switches on), `notes.toml` (each note's text, the
  condition that shows it, and its `cite`, the standard and clause it rests on; cites
  are for traceability and not printed) and `elements.toml` (the Drawing elements tree).
  Notes renumber themselves, and a reference such as "PER NOTE 5" follows its note.
- **Changing the wording or the order** of fields, choices, notes or drawing elements is an
  edit to those files, with no code change. [LIBRARY.md](LIBRARY.md) lists their fields,
  says which wording is printed and which is only on screen, and where each order comes
  from.
- **Built-in presets:** `general-pcb` (General PCB: no IPC or other standard invoked,
  the vendor's standard practice), `ipc-6012-class2`, `ipc-6012-class3`, and
  `nasa-gsfc-class3a-space` (IPC-6012F Class 3/A with the 6012FS space addendum,
  polyimide, NASA low outgassing, per GSFC-STD-8001). A preset sets values and lists
  `required` ones, which the window marks **Required**: changing one takes an explicit
  **Override**, which is recorded in `[spec]` and listed in every run's summary.
- **Your own preset** (a mission's or a project's): a TOML file in a `fab_presets/`
  folder in the board's folder or any folder above it, up to the repository root. Copy a
  built-in preset from `fabspec/library/presets/` and change `id`, `name`, `values` and
  `required`. A project preset with the same `id` as a built-in one replaces it.
- **Board Setup is the only source for ten settings** (the options with `from_board` in
  `options.toml`): `layers`, `thickness`, `copper_outer_oz`, `copper_inner_oz`, `finish`,
  `mask_colour`, `legend_colour`, `base_material`, `impedance` and `ipc_type`. They are
  always locked in the window, with no Override, and show the board's value; hover text
  names the Board Setup page and field. When Board Setup leaves one unspecified, the field
  says "Not set in Board Setup" and stays locked, and **Refresh preview** and **Generate**
  refuse, and so does `fab-package`, with one message listing each setting to fill in. The
  value order is therefore: Board Setup for those ten; for every other option the
  `[spec.values]` entry, the preset, what a choice sets, then the default. A `[spec.values]`
  entry for one of the ten (from an older file) is ignored, with a warning, and is left in
  the file untouched. `IPC type` has no field of its own in Board Setup: FabSpec works it out from the
  copper layer count and the via types the board uses (1 or 2 layers: type 1 or 2; more:
  type 3, or type 4 with blind, buried or micro vias), shows it locked, and its hover text
  says how it was worked out. It never causes the refusal unless it cannot be worked out
  (a board with no copper layers). Types 5 and 6 (metal core) cannot be chosen, because
  KiCad's stackup cannot show a metal core.
- **The finish specification follows the finish.** The surface finish comes from Board Setup,
  and the specification it is called out to (IPC-4552B for ENIG, IPC-4556A for ENEPIG, none
  for HASL) follows it, so Finish specification is locked and shows that value. Tick its
  **Override** to choose another specification or type one (Custom…); untick it and the
  field follows the finish again. A preset can still state one (General PCB names none).
- **A drawing element and its note go together.** `elements.toml` can pair an element with
  the notes that belong to it (`notes = [...]`): Datum feature symbols with "Datums A, B
  and C" and the basic-dimension note, the Drill table with the
  hole-size note, the Design data table with the design-data note. Switching either one
  on or off switches the other; a toml that has a pair out of step is not rewritten, the
  window warns naming both, and the next change of either one saves them in step.
- **Rigid boards only** for now (IPC-6012); flex and rigid-flex (IPC-6013) are not covered.

## Troubleshooting

- **First: read `fabrication/fabspec.log`.** Every run appends to it (an error before the
  window opens opens it for you; after a failed Generate, press **Open log**).
- **Nothing happens, or the button is missing.** Check Preferences → Plugins: API
  enabled and the interpreter path set (restart KiCad after changing either). The
  plugin only appears in the **PCB editor**, with a board open.
- **"pypdf/reportlab not found", or a pip error on the first run.** The plugin's
  environment couldn't install its dependencies: check the internet connection (and any
  proxy), then click FabSpec again. KiCad keeps the environment in
  `python-environments/<identifier>`. On Windows with KiCad 10.0.8 that is
  `%LOCALAPPDATA%\KiCad\10.0\python-environments\com.github.rjridle.kicad-fabspec`; Linux and
  macOS have not been checked. Deleting that folder makes KiCad rebuild it.
  The installs run with `--only-binary :all:`, so a Python version that has no prebuilt
  wheels for the pins in `requirements.txt` fails: use the Python 3.11 that ships with
  KiCad.
- **"No module named wx" or no dialogs.** The interpreter has no wxPython (a Linux
  system Python without the wxPython package). The plugin then falls back to plain
  message boxes on Windows and to the console elsewhere, and the FabSpec window can't open.
- **"FabSpec reached a different KiCad instance than the one it was started from".** Two
  KiCad 10 instances are open, and FabSpec can't run from the second: it reaches the API of the
  KiCad opened first, which refuses it (seen on Windows). Use FabSpec from the KiCad opened
  first; or close that KiCad, then turn the KiCad API off and on in this one (Preferences →
  Preferences… → Plugins → Enable KiCad API: untick, OK, tick, OK). Closing the first KiCad alone
  is not enough: the second keeps no API until it is toggled (error "Connection refused").
- **"Could not reach the open board in KiCad ... Connection refused".** The board is not open
  in the PCB editor, the KiCad API is off, or another KiCad was open when this one started and
  holds the API. Turn the KiCad API off and on as above.
- **The icons are dark on a dark toolbar (or light on light).** The plugin ships both
  themes and KiCad picks one by its own theme setting; if it picks wrong, flip
  Preferences → Appearance → Theme and restart.
- **"... is open in another program: close it."** A PDF or the zip is open in a viewer
  (Windows locks it). Close it and run again; nothing was overwritten.
- **"... is read-only: clear Properties > Read-only".** The file's read-only attribute is set.
  Clear it (on Linux and macOS: `chmod u+w`), then save or run again.
- **A `kicad-cli` error in the log.** The log holds the exact command and its last
  lines. Common: the board file fails to load in `kicad-cli`, or there is no `.kicad_sch`
  (needed for the BOM export and the schematic PDF). Run the same command in a terminal from the board folder to see it.
- **"... lists files that are in neither fabrication/gerbers/ nor fabrication/" from the zip.**
  The Design Data Table (or `README.txt`) names a Gerber the export didn't write: by default the
  export writes the layers ticked in **File → Plot**. Tick the layer there and press **Plot** (KiCad
  keeps a Plot-dialog change only then), save the board and Generate again; or remove the line.
- **"the board is not placed for the drawing" from Create draft.** The outline is larger than the drawing
  area, or sits outside it; the message gives the move to make.
- **The board changed under me.** Generate rewrites the drawing layers
  (`Dwgs.User`, `Cmts.User`, `Eco1.User`), the paper size and the title block, and nothing
  else. Re-running with unchanged inputs leaves the board file untouched.

## Uninstall

PCM: **Plugin and Content Manager**, find *FabSpec* under Installed, **Uninstall**,
Apply. Manual: delete the `com.github.rjridle.kicad-fabspec` folder from the plugins
folder. Your boards' `fabrication/` folders are yours and stay as they are. The plugin's
environment folder (above) can be deleted too.

## Notes for developers

- The tree is self-contained: `fabspec/` (the library), `ui.py` and `action_fabspec.py` (the
  KiCad entry point), `templates/` (the GSFC sheets, the plugin's own copies), `icons/`.
  The rest is the repo's own and is not part of the plugin: `bin/` (the command-line
  commands), `tools/install.py` (the installer above), `tests/`, `build-pcm.py` and the repo's
  working documents (`CLAUDE.md`, `CONTRIBUTING.md`, `RELEASING.md`; README, FORMAT and LIBRARY
  ship). **`package-exclude.txt` is the one list of what stays out** of the zip and of
  `tools/install.py`'s copy.
- **Tests:** `tests/check.sh` is the gate before a pull request: the unit tests (under
  Python 3.11 and the `pypdf`/`reportlab` pins when `uv` is installed), the installer's test
  on scratch folders, and a compile of every Python file. `tests/run.sh` runs the unit tests
  alone; they need `pypdf` and `reportlab` (and `kicad-cli` for the integration tests; those
  skip themselves when it is missing).
- **Build the PCM zip:** `python3 build-pcm.py` → `dist/com.github.rjridle.kicad-fabspec-<version>.zip`.
  It prints the zip's size and SHA-256 (what a PCM repository entry needs as
  `download_size` and `download_sha256`). To release, follow `RELEASING.md` (the build checks
  that the versions in `metadata.json` and `fabspec/__init__.py` agree).
- **Icons:** `python3 icons/make-icons.py` redraws them (no dependencies). They are
  original artwork under the same MIT licence.
- **Fonts:** the assembly drawing's PDFs embed DejaVu Sans (`fabspec/fonts/`, licence in
  that folder) because the built-in PDF fonts lack Ω and µ.
- Library code never prints (the plugin runs under `pythonw`, which has no console): it
  reports through a callback and raises `fabspec.FabError` for problems the user can fix.
- Needs Python 3.11 compatible code (the interpreter KiCad bundles).
- Planned work, bugs and their reasons are GitHub Issues
  (<https://github.com/rjridle/kicad-fabspec/issues>); how an issue becomes a change is in
  `CONTRIBUTING.md`, and how a release is cut in `RELEASING.md`.
- The library files (fields, notes, drawing elements, presets): [LIBRARY.md](LIBRARY.md).
- **Not yet verified against a running KiCad 10** (the plugin is written so that a "no"
  fails visibly): whether `board.revert()` asks the user anything, whether the Board
  handle is still usable after it (the plugin fetches a fresh one), whether
  kipy's `board.save()` and `board.revert()` work from the window's worker thread (read from
  its source: one pynng socket, no locks, no thread affinity), and where KiCad puts the
  plugin's environment on Linux and macOS (Windows: see Troubleshooting).

## Licence and contact

MIT, see [LICENSE](LICENSE). The font files in `fabspec/fonts/` are under their own
licence (`LICENSE-DejaVu.txt`). Ryan Ridley, ryan.j.ridley@nasa.gov.
