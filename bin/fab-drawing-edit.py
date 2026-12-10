#!/usr/bin/env python3
"""fab-drawing-edit.py -- write a PWB fabrication drawing into a KiCad 10 board's drawing layers

Command-line shim over fabspec.drawing. DATA.toml holds
everything specific to the board; its format is documented in
FORMAT.md. Then plot the result with fab-drawing-plot (same
directory). The recipe, with the checks to make on the result, is the knowledge-base
file ee-reference/eda-tools/kicad-file-formats/kicad-fab-drawing-recipe.md.

What it changes in BOARD, and nothing else (every other byte is kept, line endings
too): every top-level gr_*/dimension item on the three drawing layers is removed and
regenerated (Dwgs.User = sheet 1 graphics, Cmts.User = sheet 1 notes, Eco1.User =
sheet 2), and (paper ...) and (title_block ...). What it changes in DATA.toml: only a
typed stack-up label whose value disagrees with Board Setup, corrected to Board Setup's
value (FORMAT.md, "Typed stack-up labels"); every other byte is kept. Re-running it is
safe: the output depends only on DATA.toml and the board. Needs Python 3.11+ (tomllib).

Usage:
  fab-drawing-edit.py DATA.toml BOARD.kicad_pcb
  fab-drawing-edit.py -h | --help

Outputs:
  BOARD.kicad_pcb rewritten in place, only if its bytes change; DATA.toml rewritten
  in place only to correct its typed stack-up labels. Prints
  "fab-drawing-edit: BOARD: removed N drawing items, wrote M..." on stdout, with each
  correction listed. On an error it prints "fab-drawing-edit: MESSAGE" on stderr,
  leaves BOARD untouched and exits 1; a wrong number of arguments prints the usage line on
  stderr and exits 1 too.
"""
import sys
from pathlib import Path

if sys.argv[1:2] in (["-h"], ["--help"]):
    print(__doc__)
    sys.exit(0)

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))


def main():
    if len(sys.argv) != 3:
        print("usage: fab-drawing-edit.py DATA.toml BOARD.kicad_pcb", file=sys.stderr)
        return 1
    from fabspec import FabError
    from fabspec.drawing import edit_file
    try:
        _, summary = edit_file(Path(sys.argv[1]), Path(sys.argv[2]))
    except FabError as e:
        print(f"fab-drawing-edit: {e}", file=sys.stderr)
        return 1
    print(f"fab-drawing-edit: {sys.argv[2]}: {summary}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
