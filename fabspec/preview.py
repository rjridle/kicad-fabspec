"""preview.py -- plot a board's fab drawing sheet to SVG, as the dialog's settings would draw it

The FabSpec window shows what the drawing sheets will look like before anything is written.
This takes the board as last saved and the drawing file's text, puts the dialog's current
(unsaved) `[spec]` table in place of the saved one, writes the drawing into a COPY of the board
(`drawing.edit_text`), and plots that copy with the same kicad-cli arguments, layers, per-sheet
drawing-sheet copy (page counters filled in), color theme and mirror that `plot.py` uses for
the PDF, but to SVG.  The SVG has no background: the viewer paints the paper behind it.

The copy lives in a scratch folder `.fabspec-preview-XXXX.tmp` next to the board (kicad-cli
needs relative paths, see plot.py), holding the edited board and the board's `.kicad_pro` (its
text variables) and the drawing-sheet copy.  The real board and project are only read.  The
scratch folder is removed whether or not the plot worked.

Usage:
  from fabspec import preview
  text = preview.edit(pcb, toml_text, table)         # the board text with the drawing written
  preview.sheets(text)                               # 1 or 2: how many sheets it has
  preview.find_cli(exe=None)                         # a runner.Cli: `exe`, PATH, or beside this Python
  svg = preview.render(pcb, toml_text, table, sheet, report=print)    # a temporary .svg file
  (`table` is the `[spec]` table to use, or None for the toml's own; `sheet` is 1 or 2)

Outputs:
  The returned SVG file in the system temporary folder; the caller deletes it.  Raises FabError
  for no drawing file, an unreadable toml or board, a failed drawing check, a sheet the drawing
  does not have, a missing kicad-cli, or a kicad-cli failure.  Copies the color theme into
  KiCad's settings folder (colors/) like the PDF plot.

Library: imported by gui.py
"""
import os
import shutil
import sys
import tempfile
import tomllib
from pathlib import Path

from . import FabError, drawing, plot, spec
from .runner import Cli


def edit(pcb, toml_text, table=None, said=None):
    """The board `pcb` as last saved, with the drawing of `toml_text` (and `table` as its [spec],
    if given) written into it.  Nothing is written to disk: a typed stack-up label that disagrees
    with Board Setup is drawn corrected, and `said` (a list, if given) gets the sentence saying so
    and that the drawing file will be corrected at Generate (drawing.edit_text)."""
    if not str(toml_text).strip():
        raise FabError("this board has no drawing file yet, so there is no drawing to preview")
    try:
        data = tomllib.loads(toml_text)
    except tomllib.TOMLDecodeError as e:
        raise FabError(f"the drawing file can't be read: {e}")
    if table is not None:
        data = dict(data, spec=spec.copy_table(table))
    pcb = Path(pcb)
    try:
        raw = pcb.read_bytes().decode("utf-8")
    except OSError as e:
        raise FabError(f"{pcb}: {e.strerror or e}")
    return drawing.edit_text(data, raw, pcb, toml_text, said)[0]


def find_cli(exe=None):
    """A `runner.Cli`: for `exe` if given, else the kicad-cli on PATH, else the one beside the
    running Python (KiCad's own bin folder, which a plugin's PATH may not include)."""
    if exe:
        return Cli(exe)
    try:
        return Cli()
    except FabError:
        for name in ("kicad-cli.exe", "kicad-cli"):
            beside = Path(sys.executable).with_name(name)
            if beside.is_file():
                return Cli(beside)
        raise


def sheets(text):
    """How many sheets the edited board `text` draws: 1 or 2."""
    return plot.count_sheets(text)


def render(pcb, toml_text, table, sheet, report=lambda s: None, cli=None, config_dir=None, edited=None):
    """Plot sheet `sheet` (1 or 2) of the drawing to an SVG; -> its path (a new temporary file).

    `edited` is `edit()`'s result if the caller already has it."""
    pcb = Path(pcb).resolve()
    text = edit(pcb, toml_text, table) if edited is None else edited
    n = plot.count_sheets(text)
    if sheet not in (1, 2) or sheet > n:
        raise FabError(f"the drawing has {n} sheet{'s' if n > 1 else ''}, so there is no sheet {sheet}")
    cfg = plot.use_theme(config_dir)
    cli = cli or find_cli()
    tmp = Path(tempfile.mkdtemp(prefix=".fabspec-preview-", suffix=".tmp", dir=pcb.parent))
    try:
        board = tmp / pcb.name
        board.write_bytes(text.encode("utf-8"))
        pro = pcb.with_suffix(".kicad_pro")
        if pro.is_file():
            shutil.copyfile(pro, tmp / pro.name)
        name = f"s{sheet}"
        plot._sheet_copy(plot.S1 if sheet == 1 else plot.S2, tmp / f"{name}.kicad_wks", n, sheet)
        used, mirror = (plot.LAYERS1, False) if sheet == 1 else (plot.LAYERS2, plot.sheet2_mirrored(text))
        report(f"plotting sheet {sheet}")
        made = plot.plot_sheet(cli, "svg", tmp, name, used, mirror, board, cfg)
        fd, out = tempfile.mkstemp(prefix="fabspec-preview-", suffix=".svg")
        os.close(fd)
        shutil.copyfile(made, out)
        return Path(out)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
