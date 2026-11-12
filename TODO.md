# TODO

Planned work, not started. Each item says why it is needed and where it lands.

## Drawing

1. **C and D sheets, for boards too big for B.**
   - **Why:** the drawing is full size, because it is drawn in the board file itself, so it
     can't be scaled down. Only the B sheets ship.
   - **Where the limit is fixed:**
     - `plot.py` always plots `500-PG-8700.2.5-B-dimensioned` and `-B-continuation`.
     - `draft.py`'s placement gate and sheet zones (`BORDER`, `TITLE_BLOCK`, `REV_BLOCK`,
       `NOTES_X`, `TABLE_X`, `TABLE_X_MAX`, `MARGIN`) are measured for B.
   - **Effect:** a board larger than about 125 x 145 mm is refused (about 57 x 222 mm if it
     is narrow).
   - **Needed:**
     - C and D sheets, dimensioned and continuation, in the same 500-PG-8700.2.5 format, in
       `templates/`;
     - the plot step choosing the sheets from `[page] paper`;
     - per-paper sheet zones in the draft, with the draft picking the smallest paper the
       board fits.

2. **An "add callout" picker.**
   - **Why:** new drawing items are written by hand in `fab_drawing.toml` today; the Fab spec
     dialog can only switch element groups on and off.
   - **Wanted:** an action that takes the PCB editor's selection (a footprint, a pad, a via,
     or two of them) and adds one of these items:
     - a hole callout;
     - a hole tag;
     - a datum symbol;
     - a feature control frame;
     - a horizontal or vertical dimension between two features.
   - **Rules for each item:**
     - written as offsets from the selected features, so it follows the board when it moves;
     - carries a `group`;
     - adds a `checks` line for any number its text quotes;
     - shown in a preview before it is saved.
   - **Related limit:** dimensions are horizontal or vertical only, and an `hdim` starts both
     extension lines at one height. A picker for two features at different heights needs an
     aligned dimension, or an `hdim` with an extension start per side.

## Library and spec

3. **Metal-core boards (IPC-2222 types 5 and 6).**
   - **Why:** `ipc_type` comes from the board, and KiCad's stack-up can't show a metal core.
     So a metal-core board is locked to type 3 or 4.
   - **Fix:** let the user override a board-stated `ipc_type`, with a recorded reason.

4. **`mask_product` and `finish_spec` run into the text around them** in the board-summary
   note (`{v:finish}{v:finish_spec}`, `({v:mask_product}MEETING`).
   - **Fix:** split the note so that a typed product prints with its own separator. This
     changes no current output.

5. **`profile_tol_half` is typed separately from `profile_tol`.**
   - **Fix:** derive it as half of `profile_tol`. Until then, the help text and the paired
     suggestions keep the two consistent.

## Found before the first review (small, fix next)

7. **The draft writes literal note numbers.** `draft.py`'s `note()` returns `NOTE 13.1`, so a
   drafted stack-up label such as "VIAS, NOTE 13.1" doesn't follow renumbering, and the draft's
   own output gets the literal-note warning. Write `{note['<id>']}` instead.
8. **The old name "Fab spec"** is left in `draft.py`'s messages ("switch them back on in Fab
   spec"), `preview.py`'s docstring, and the "Fab specification" title of `gui.edit_spec`.
9. **Dead code after the one-window change:** `gui.edit_spec`, `gui.choose_outputs` and
   `OutputsDialog`. Only `tests/gui_smoke.py`'s older checks still use them.
10. **A test that no longer tests much:** `test_e_conflicts`'s
    `test_the_note_hook_does_not_change_the_board` compares a board's output with itself when the
    toml cites notes by id. Compare it with the same toml with the literal numbers put back.
11. **The enlarged preview** leaves a grey band at the bottom when zoomed in.
12. **Not yet checked in a running KiCad:** `board.save()` and `board.revert()` from Generate's
    worker thread; the board facts read through kipy (`get_stackup()`); whether `revert()` asks
    the user anything.
13. **A native crash in KiCad's wx** at a screenshot taken on a page's first show, in one smoke
    run only; not root-caused (the screenshot was dropped).
14. **Two tests reach outside the tree.** `test_e_conflicts`'s
    `test_the_cli_refuses_a_contradicting_spec` and `test_the_note_hook_does_not_change_the_board`
    run `../bin/fab-drawing-edit.py`, so they fail in the tree on its own (at the split, or a
    `git archive` of `kicad/fabtools-plugin`). Run the CLI from inside the tree, or skip when it
    isn't there, as `test_a_templates` does for `gen_wks.py`.

## At the split into its own repo

6. **Finish the rename.**
   - **Already renamed:** the repo is **kicad-fabspec**, with identifier
     `com.github.rjridle.kicad-fabspec` and display name FabSpec.
   - **Still on the working name:** the Python package `fabtools` and the source folder.
   - **Rename them to `fabspec` at the split.** PyPI's `fabtools` is an unrelated project.
