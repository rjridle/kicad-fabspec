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

15. **The board thickness prints as `0.062" ±0.007"`,** not in the units format the other
    notes use (`.062 ±.007 [1.57 ±0.18]`), because it is a number field printed with its unit.
    - **Fix:** a `spec.py` formatter for the thickness and its plus/minus. Until then it is
      listed as an exception in `LIBRARY.md`.

## Found before the first review (small, fix next)

12. **Not yet checked in a running KiCad:** `board.save()` and `board.revert()` from Generate's
    worker thread; the board facts read through kipy (`get_stackup()`); whether `revert()` asks
    the user anything.
13. **A native crash in KiCad's wx** at a screenshot taken on a page's first show, in one smoke
    run only; not root-caused (the screenshot was dropped). Seen again once in round 8
    (2026-11-12): a dark-theme `gui_smoke --real` run died with exit 116 and an empty log; the
    rerun passed. In the GD&T round (2026-11-12, night), 3 of 5 `--real` runs died with a Windows
    access violation in `pump` (`gui_smoke.py` `run_window`, right after the Outputs page is
    selected), before that round's own scenario; not yet compared with the code before it.
    Also: when the preview is refused (Board Setup unset), `preview_checks` stops with a
    `TypeError` formatting a missing time instead of reporting the FAIL.
16. **The manifest schema tests rarely run.** `test_c_package` looks for KiCad's
    `api.v1.schema.json` and `pcm.v2.schema.json` in two fixed folders only: KiCad on a D: drive
    mounted in Linux, and `C:/Program Files/...`, a path only Windows Python can read. From Linux
    with KiCad on C:, neither matches, so both tests skip; a D: drive that is mounted but
    unreadable (a failing USB disk) raises `OSError` instead. **Fix:** find the newest KiCad under every
    drive's `Program Files`, as the install does, and treat an `OSError` as "not found".

## At the split into its own repo

6. **Finish the rename.**
   - **Already renamed:** the repo is **kicad-fabspec**, with identifier
     `com.github.rjridle.kicad-fabspec` and display name FabSpec.
   - **Still on the working name:** the Python package `fabtools` and the source folder.
   - **Rename them to `fabspec` at the split.** PyPI's `fabtools` is an unrelated project.
