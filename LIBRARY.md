# The FabSpec library

The FabSpec window's fields, its notes, its Drawing elements tree and its presets are data,
not code. They live in `fabtools/library/`. To change their wording or order, edit those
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
| The window's pages | `PAGES` in `fabtools/gui.py` lists the field pages and the `tab` values each one shows. Notes, Drawing elements and Outputs come after them. | Edit `PAGES` (this one is code). |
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
| `from_board` | A board fact that fills the field (it is then greyed out and follows the board). |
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

## After an edit

1. **Run the tests,** `tests/run.sh` (README, "Notes for developers"). They check the files'
   shape, that every placeholder resolves, and that every preset resolves without a conflict.
   They also check that the `nasa-gsfc-class3a-space` preset still prints the two acceptance
   fixtures in `tests/fixtures/d/` word for word. If that test fails, printed text changed. If
   you meant the change, update the fixture's expected text to match.
2. **Install again.** KiCad runs the installed copy, not your source folder: install the plugin
   again (README, "Install"). You can also edit the installed copy directly, in
   `<Documents>/KiCad/10.0/plugins/com.github.rjridle.kicad-fabspec/fabtools/library/`, but the
   next install or update overwrites it. The window reads the library each time it opens.
3. **Generate** to see a printed change on the drawing.

**For one board only,** leave the library alone:
- edit a note's wording on the Notes page (saved in `[spec.notes.edits]`);
- add a note there (`[spec.notes.custom]`);
- or use a project preset.
