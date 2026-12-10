# The FabSpec library

The FabSpec window's fields, its notes, its Drawing elements tree and its presets are data,
not code. They live in `fabspec/library/`. To change their wording or order, edit those
files; no Python changes. This file is the reference for them. The per-board `[spec]`
tables that the window writes into `fab_drawing.toml` are described in
[FORMAT.md](FORMAT.md).

| File | Holds |
|---|---|
| `options.toml` | Every field of the window: its page, its type, its choices, and what each choice prints, sets and switches on. |
| `notes.toml` | The note catalogue: each note's printed text, the condition that shows it, and where it sits in the numbering. |
| `elements.toml` | The Drawing elements tree. Each element is a `group` name used by the items in a `fab_drawing.toml`. |
| `presets/*.toml` | The built-in presets: General PCB (`general-pcb`), IPC-6012F Class 2 (`ipc-6012-class2`), IPC-6012F Class 3 (`ipc-6012-class3`), NASA GSFC Class 3/A space (`nasa-gsfc-class3a-space`). |

## What is printed, and what is only on screen

| Printed on the drawing (it goes to the vendor) | Only in the window | Nowhere (traceability) |
|---|---|---|
| a note's `text`; a choice's `text`; the value of a number, text or bool field; Custom text | an option's `label` and `help`; a choice's or suggestion's `label`; a note's `title`; an element's `label` and `help`; a preset's `name` and `description` | `cite` |

**Never rename an id** (an option's `id`, a choice's `value`, a note's `id`, an element's `id`,
a preset's `id`). Boards store them in their `[spec]` tables, and drawing items name them in
`group = "..."` and `{note['id']}`. A board that still uses an old id loses that setting,
with a warning, and a drawing item that cites an old note id stops the run with an error.
Wording and order are safe to change.

## Where each order comes from

| What | Its order | To change it |
|---|---|---|
| The window's pages | `PAGES` in `fabspec/gui.py` lists the field pages and the `tab` values each one shows. Notes, Drawing elements and Outputs come after them. | Edit `PAGES` (this one is code). |
| The fields on a page | The order of the `[[option]]` blocks in `options.toml`, among the options whose `tab` the page shows. | Move the `[[option]]` block. |
| A dropdown | The order of the option's `[[option.choice]]` blocks (or its `suggest` list), then **Custom…** last. A choice whose `requires` the current values don't meet is left out. | Move the `[[option.choice]]` block, or the `suggest` entry. |
| The Drawing elements tree | The order of the `[[element]]` blocks in `elements.toml`. Each element is followed by its children (the elements whose `parent` is its id), wherever they are in the file. | Move the `[[element]]` block. |
| The Notes page | The order of the `[[note]]` blocks in `notes.toml`, under one heading per `group`. The headings come in the order of each group's first note, and a sub-note sits under its parent. | Move the `[[note]]` block. |
| **The printed note numbers** | `order`, lowest first, among the notes with the same `parent`. The numbers are given after notes are switched on and off. | Change `order`. **This changes the drawing.** |
| The preset dropdown | Project presets first (`fab_presets/`, the board's folder first), then the built-in ones. Within a folder, by file name. | Rename the file. |

Moving a block changes only the window. Changing `order` or any printed text changes the
drawings of every board that uses the note.

### Example: Fabrication notes first on the Drawing elements page

In `elements.toml`, move the `notes` element (with its child `list_of_material`, for
readability) above `outline_dims`:

```toml
[[element]]
id = "notes"
label = "Fabrication notes"
help = "The numbered notes column. While it is off, the Notes page is not drawn."

[[element]]
id = "list_of_material"
label = "List of material"
parent = "notes"
help = "The list-of-material entry, which points to the material note (SEE NOTE n)."

[[element]]
id = "outline_dims"
...
```

The page then lists Fabrication notes, List of material, then Board outline dimensions and the
rest. No drawing changes.

## `options.toml`: the fields

One `[[option]]` block per field:

| Field | Meaning |
|---|---|
| `id` | Lower case, digits and `_`. The name used by `{v:id}`, by `when`, and in `[spec.values]`. |
| `label` | The field's name in the window. |
| `tab` | The page: `standards`, `materials`, `vias`, `holes` or `other` (see `PAGES`). |
| `type` | `choice` (a dropdown of `[[option.choice]]`), `number`, `text` or `bool` (a check box). |
| `default` | The value when nothing else sets it (see FORMAT.md, `[spec]`, for the full order). |
| `unit` | For a number: `in`, `mm`, `oz` or `%`. |
| `help` | The hover text. |
| `cite` | The standard and clause. Never printed. |
| `from_board` | A board fact that fills the field. Board Setup is then the field's only source: the field is locked, with no Override, and follows the board. A fact Board Setup leaves unset shows "Not set in Board Setup", stays locked, and refuses Generate, Refresh preview and `fab-package` until it is set. A `[spec.values]` entry for such a field is ignored, with a warning. |
| `follows` | The id of another field that this one's value comes from (the finish specification follows the finish, through the finish's `sets`). The field is locked in the window and shows that value, with an **Override** box: ticked, the field can be chosen or typed by hand and the value is kept in `[spec.values]`; unticked, the hand-set value is removed and the field follows again. A drawing file that already holds a hand-set value opens with Override ticked. The value order does not change. A field the preset requires keeps the preset's Required and Override. |
| `board_when` | An expression like `layers > 2`, over other fields. The field applies, and so must be set in Board Setup, only while it is true (the inner copper weight is only needed with more than two layers). |
| `custom = false` | The dropdown offers no Custom…. Used where the value drives logic that typed text can't. |
| `suggest` | For number and text fields: `[ { value = ..., label = "...", cite = "..." }, ... ]`, the dropdown's entries. |

One `[[option.choice]]` block per dropdown entry of a `choice` field:

| Field | Meaning |
|---|---|
| `value` | The stored value, and what `when` compares against. |
| `label` | The entry's name in the dropdown. |
| `text` | What `{v:id}` prints. Printed exactly as written, so KiCad escapes such as `{dblquote}` pass through. |
| `board` | KiCad's names for this choice, used to match a board fact. |
| `sets` | `{ other_id = "value" }`: values this choice implies, unless set some other way. |
| `requires` | `{ other_id = "value" }` or `{ other_id = ["v1", "v2"] }`: only valid with that value, or one of the list. |
| `notes_on`, `notes_off` | Note ids this choice switches on or off. |
| `cite` | As above. |

## `notes.toml`: the note catalogue

One `[[note]]` block per note:

| Field | Meaning |
|---|---|
| `id` | Unique. Used by `{note:id}`, by drawing items (`{note['id']}`), and in `[spec.notes]`. |
| `title` | A short name for the Notes page. |
| `parent` | Empty for a top-level note; otherwise the id of the note it belongs to. |
| `kind` | `note` (top level: `1.`), `sub` (`12.1.`, nested by depth) or `item` (a list entry: `a.`). |
| `order` | The sort key among notes with the same parent: it sets the printed number. Two notes with the same parent and the same `order` are alternatives, whose `when` conditions exclude each other. |
| `group` | The heading the note sits under on the Notes page. |
| `when` | A condition on the field values (below). No `when` means always shown. |
| `default = false` | Off unless a choice, the preset or the user switches it on. |
| `inline_when` | A condition: when it is true, the note's shown children run on after its own text, on one line, with no labels of their own. |
| `elements` | The drawing elements its text refers to (`elements.toml` ids). The note is switched off while one of them isn't drawn, unless you ticked it by hand: then the element can't be switched off. |
| `text` | The printed text. |
| `cite` | As above. |

**Placeholders in `text`:**
- `{v:id}` prints the field's value: a choice's `text`, a number or text value as typed, a bool
  as `YES` or `NO`.
- `{dim:thickness}` prints the board thickness and its plus/minus (`thickness_tol_abs`) as
  `.062 ±.007 [1.57 ±0.18]`, whatever unit (`thickness_unit`) the values are in.
- `{note:id}` prints that note's number in this drawing (`12`, `12.1`, or `2a` for a list item),
  so it follows renumbering.
- **Any other `{...}` is printed as written,** so KiCad's escapes (`{dblquote}`, `{slash}`)
  work.

**`when`** is a small expression over the field ids, for example
`qual_class in ('3', '3A') and outgassing`. Allowed: names, strings, numbers, `True`/`False`,
`==`, `!=`, `in`, `not in`, `<`, `<=`, `>`, `>=`, `and`, `or`, `not`, tuples and lists. Anything
else is refused when the library loads.

## `elements.toml`: the Drawing elements tree

One `[[element]]` block per element: `id` (the `group` name the drawing items carry), `label`,
`help` (the hover text) and an optional `parent`. A child can be on only while its parent is on.
A `group` that a board's toml uses but this file doesn't define is shown under its own name.

| Field | Meaning |
|---|---|
| `notes` | Optional list of note ids that belong to this element. The element and those notes are on together or off together: switching either in the window switches the other. A drawing file with a pair out of step is not rewritten on load; the window warns, naming both, and saves them in step after the next change. A listed note whose `when` is false is not part of the pair at that moment. A note belongs to at most one element. |

An element is shown on only while its items are drawn. One with no items in the drawing file shows off and cannot be ticked, unless the file still has the draft's commented-out sample items for it (under the `TODO (sheet 1)` header): ticking the element, or a note paired with it, then uncomments them in the file when it is saved (see `README.md`).

## `presets/*.toml`

| Field | Meaning |
|---|---|
| `id`, `name`, `description` | The preset's id, its name in the dropdown, and its hover text. |
| `cite` | As above. |
| `required` | Field ids the preset requires. Changing one takes **Override** in the window. |
| `notes_on`, `notes_off` | Note ids the preset switches on or off. |
| `[values]` | The preset's field values. |

For a mission's or a project's own preset, don't edit these: copy one into a `fab_presets/`
folder (README, "Spec and presets").

## Wording: the terms every printed string uses

A note's `text`, a choice's `text` and the suggestions use these terms, and so do the draft's
labels and tables. Labels and help on screen use them too. Ids keep their old spelling (never
rename an id), so `mask_colour` stays.

| Term | Replaces | Why |
|---|---|---|
| PRIMARY SIDE, SECONDARY SIDE | TOP, BOTTOM; COMPONENT SIDE, SOLDER SIDE | The primary side is datum A and layer 1; "top" depends on how the board is viewed, and a part may sit on either side. |
| LEGEND (what is printed on the board); EPOXY MARKING INK (what it is printed with) | SILKSCREEN | Silkscreen is one way to print a legend; the vendor may print by inkjet. The requirement is the ink, A-A-56032 Type II. |
| MARKING | (the legend) | Kept for identification marks: serial number, date code, CAGE code (the `marking` field). |
| LAND | PAD, LAND AREA | The IPC term for the copper a part is soldered to (IPC-2221B 9.1, Table 9-1). |
| IAW | IN ACCORDANCE WITH | One form throughout; it fits the notes column. |
| PROCURING ACTIVITY | PROCURING AGENT, PROCURING-AGENT | The organization that buys the boards and approves changes; one term throughout. |
| SHALL, SHALL NOT | SHOULD, SHOULD NOT | A drawing note is a requirement: SHOULD is only a recommendation. |
| OR EQUIVALENT APPROVED BY THE PROCURING ACTIVITY | OR SIMILAR | "Similar" can't be inspected; this clause names who decides. |
| US spelling: COLOR, LEVELED, CENTER | COLOUR, LEVELLED, CENTRE | US drawing practice (ASME). |
| `.062 [1.57]`: inch, no leading zero, then mm in brackets | `0.062 in`, `1.57mm` | One format for dimensions and tolerances. Exception: percent tolerances. |
| PLATED, NON-PLATED | PTH, NPTH, UNPLATED (in notes and callouts) | Spelled out; PTH and NPTH stay only in file names. |
| FINISHED | FINAL, COMPLETED | After plating and the surface finish: a finished hole size is measured after the finish note's finish. |
| STARTING COPPER FOIL | COPPER WEIGHT | The foil weight before plating: outer layers end thicker. |
| TIN-LEAD | TIN/LEAD | IPC-6012F's form. |

## Drawing callouts: the GD&T conventions

The Draft action (`fabspec/draft.py`) and the notes follow these. Hand-written frames on a
board's drawing should too.

- **Profile for the outline and cut-outs, position for features of size.** The board outline,
  a cut-out and the conductor pattern take a profile tolerance; holes take position.
- **One control per feature.** A cut-out with a profile frame is not also in the position
  note's list, and the outline's size tolerance and its profile are not both applied to one
  edge.
- **No datum C on a feature coaxial with datum B.** C only clocks rotation about B, so a
  feature centered on B (a center cut-out on a round board) is referenced to A, B.
- **A datum feature does not reference itself.** The datum holes' position frame is to A
  only (a datum C hole may also take B).
- **Datum B's form is stated in the datums note,** for example PERPENDICULAR TO DATUM A
  WITHIN Ø.005 [0.13], unless the drawing carries a frame for it.
- **Holes on a bolt circle: the note-based form.** The basic-dimensions note says that true
  positions not dimensioned on the drawing are defined by the drill data, so the angular
  spacing needs no drawn `NX 45° BASIC`. Draw one where the angle matters to the reader.

## Values worked out from others

- `profile_tol_half` is half of `profile_tol` (`.010 [0.25]` gives `.005 [0.13]`) unless a
  value is typed; a typed value that is not half gives a warning. TBD stays TBD.
- A board whose copper finish is KiCad's **User defined** states no finish, so the run is
  refused until a finish is chosen in Board Setup; a `[spec.values]` entry does not stand in
  for it (FORMAT.md, `[spec]`). A finish in Board Setup that matches no choice's `value` or
  `board` names shows as Custom, with that name as its text.

## After an edit

1. **Run the tests,** `tests/run.sh` (README, "Notes for developers"). They check the files'
   shape, that every placeholder resolves, and that every preset resolves without a conflict.
   They also check that the `nasa-gsfc-class3a-space` preset still prints the two acceptance
   fixtures in `tests/fixtures/d/` word for word. If that test fails, printed text changed. If
   you meant the change, update the fixture's expected text to match.
2. **Install again.** KiCad runs the installed copy, not your source folder: install the plugin
   again (README, "Install"). You can also edit the installed copy directly, in
   `<Documents>/KiCad/10.0/plugins/com.github.rjridle.kicad-fabspec/fabspec/library/`, but the
   next install or update overwrites it. The window reads the library each time it opens.
3. **Generate** to see a printed change on the drawing.

**For one board only,** leave the library alone:
- edit a note's wording on the Notes page (saved in `[spec.notes.edits]`);
- add a note there (`[spec.notes.custom]`);
- or use a project preset.
