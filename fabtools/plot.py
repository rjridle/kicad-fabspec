"""plot.py -- plot a board's fabrication drawing (as drawing.py wrote it) to one PDF

Plots on the B-size GSFC 500-PG-8700.2.5G sheets in templates/:
- Sheet 1: 500-PG-8700.2.5-B-dimensioned.kicad_wks with layers1 (default
  F.Cu,F.SilkS,Dwgs.User,Cmts.User,Edge.Cuts: both sheets show their side's silkscreen,
  the legend location the drawing should give).
- Sheet 2, if the board has Eco1.User items: 500-PG-8700.2.5-B-continuation.kicad_wks with
  layers2 (default B.Cu,B.SilkS,Edge.Cuts,Eco1.User), plotted --mirror (flipped about the
  page center, so it reads as seen from the secondary side), unless its texts aren't
  mirrored: drawing.py writes them so for sheet2_view = "primary" (sheet 2 seen from the
  primary side, like the Gerbers).
- Colors: the theme templates/colors/fab-drawing.json, which is copied into KiCad's
  settings folder (colors/) each run, because kicad-cli finds a theme only there, by file
  name or meta.name.  An unknown --theme plots the PCB Editor's colors, saying so only on
  stdout ("Color theme ... not found"), so this fails on that line.
- kicad-cli plots one page per call, so ${#} and ${##} are replaced in per-sheet copies of
  the sheets.  Those go in a temporary directory (.fabtools-XXXX.tmp) inside the board
  directory, because --drawing-sheet must be a relative path: through a Windows kicad-cli
  reached from WSL an absolute one silently plots the board's own embedded sheet instead.
- The PDF Title is the title block's TITLE, COMPANY and COMMENT1 lines.
- If the board's .kicad_pro points at a project copy of one of the sheets
  (${KIPRJMOD}/...), a copy that differs from the template is returned as a warning, since
  the KiCad GUI would then show a different sheet from the plot.

Usage:
  from fabtools import plot
  plot.plot_fab_drawing(cli, pcb, out, layers1=..., layers2=..., config_dir=None, report=...)
                                  -> warnings
  plot.pdf_title(lines)
  plot.use_theme(config_dir=None) -> the settings folder, with the color theme copied into it
  plot.count_sheets(text), plot.sheet2_mirrored(text)     what a board's text needs plotted
  plot.sheet_args(fmt, folder, name, layers, mirror, pcb_name) -> kicad-cli arguments for one sheet
  plot.plot_sheet(cli, fmt, folder, name, layers, mirror, board, cfg) -> the file written
  (preview.py plots the same sheets as SVG through these)

Outputs:
  The PDF `out`. Copies the color theme into KiCad's settings folder (colors/) each run.
  The temporary directory .fabtools-XXXX.tmp in the board directory is removed afterwards.
  Returns warnings (a list of str); progress goes to report(str), one "plotted sheet N" line
  per sheet and no "wrote" line (`out` is often a scratch path; the caller, package.py, reports
  where the PDF was installed); FabError when the board is missing or the theme is not found.

Library: imported by package.py, preview.py and the fab-drawing-plot shim
"""
import re
import shutil
import tempfile
from pathlib import Path

from . import FabError
from . import pdf
from .runner import TEMPLATES, kicad_config_dir, replace_file

S1 = "500-PG-8700.2.5-B-dimensioned.kicad_wks"
S2 = "500-PG-8700.2.5-B-continuation.kicad_wks"
THEME = "fab-drawing"
LAYERS1 = "F.Cu,F.SilkS,Dwgs.User,Cmts.User,Edge.Cuts"
LAYERS2 = "B.Cu,B.SilkS,Edge.Cuts,Eco1.User"


def _install_theme(config_dir):
    dst = Path(config_dir) / "colors" / f"{THEME}.json"
    src = TEMPLATES / "colors" / f"{THEME}.json"
    if not dst.is_file() or dst.read_bytes() != src.read_bytes():
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(src, dst)


def use_theme(config_dir=None):
    """Copy the color theme into KiCad's settings folder (`config_dir`, else the newest one);
    -> that folder.  FabError if it can't be written."""
    cfg = Path(config_dir) if config_dir else kicad_config_dir()
    try:
        _install_theme(cfg)
    except OSError as e:
        raise FabError(f"can't install the color theme into {cfg / 'colors'}: {e.strerror or e}")
    return cfg


def _project_copy_warnings(pcb):
    """Project copies of the sheets (${KIPRJMOD}/...) that differ from the templates."""
    pro = pcb.with_suffix(".kicad_pro")
    if not pro.is_file():
        return []
    text = pro.read_text(encoding="utf-8", errors="replace")
    out = []
    for ref in sorted(set(re.findall(r'\$\{KIPRJMOD\}/([^"]*\.kicad_wks)', text))):
        copy = pcb.parent / ref
        tmpl = TEMPLATES / Path(ref).name
        if tmpl.is_file() and (not copy.is_file() or copy.read_bytes() != tmpl.read_bytes()):
            out.append(f"{copy} differs from the template {tmpl.name} (the KiCad GUI shows the copy)")
    return out


def _sheet_copy(template, dst, n_pages, this_page):
    data = (TEMPLATES / template).read_bytes()
    dst.write_bytes(data.replace(b"${##}", str(n_pages).encode()).replace(b"${#}", str(this_page).encode()))


def _eco_mirrored(lines):
    """Port of the awk in the original script: None if no gr_text sits on Eco1.User, else
    whether any of them is mirrored."""
    n = m = 0
    in_text = eco = mir = False
    for ln in lines:
        if ln.startswith("\t(gr_text "):
            in_text, eco, mir = True, False, False
            continue
        if in_text and ln.startswith('\t\t(layer "Eco1.User")'):
            eco = True
        if in_text and re.search(r"\(justify[^)]*mirror", ln):
            mir = True
        if in_text and ln == "\t)":
            in_text = False
            if eco:
                n += 1
                m += mir
    return None if not n else bool(m)


def _field(lines, key):
    """A title-block field, as the file spells it (sed in the original script)."""
    out, inside = "", False
    for ln in lines:
        if ln.startswith("\t(title_block"):
            inside = True
        if inside:
            m = re.fullmatch(r'\t\t\(' + re.escape(key) + r' "(.*)"\)', ln)
            if m:
                out = m.group(1)
            if ln == "\t)":
                break
    return out


def count_sheets(text):
    """2 if the board text has anything on Eco1.User (sheet 2), else 1."""
    return 2 if re.search(r'^\t\t\(layer "Eco1\.User"\)', text, re.M) else 1


def sheet2_mirrored(text):
    """Whether sheet 2 is plotted --mirror: unless it has Eco1.User texts and none is mirrored
    (sheet2_view = "primary")."""
    return _eco_mirrored(text.replace("\r\n", "\n").split("\n")) is not False


def sheet_args(fmt, folder, name, layers, mirror, pcb_name):
    """The kicad-cli arguments that plot one sheet: `fmt` "pdf" or "svg"; the sheet's copy
    `folder`/`name`.kicad_wks (a relative path: see the header) -> `folder`/`name`.`fmt`."""
    args = ["pcb", "export", fmt, "--mode-single"]
    args += ["--ibt"] if fmt == "pdf" else ["--page-size-mode", "0"]
    args += ["--theme", THEME, "--drawing-sheet", f"{folder}/{name}.kicad_wks"]
    if mirror:
        args.append("--mirror")
    return args + ["-l", layers, "-o", f"{folder}/{name}.{fmt}", pcb_name]


def plot_sheet(cli, fmt, folder, name, layers, mirror, board, cfg):
    """Plot one sheet of `board` with kicad-cli run in the folder holding `folder` (a scratch
    folder next to the board, or the board's own folder), every path relative; -> the file written."""
    cwd = folder.parent
    log = cli.run(sheet_args(fmt, folder.name, name, layers, mirror, board.relative_to(cwd).as_posix()), cwd)
    if f"Color theme '{THEME}' not found" in log:
        raise FabError(f"kicad-cli didn't find the theme in {cfg / 'colors'}")
    return folder / f"{name}.{fmt}"


def pdf_title(lines):
    title = " ".join((_field(lines, "title"), _field(lines, "company"), _field(lines, "comment 1")))
    return re.sub(" +", " ", title).strip(" ")


def plot_fab_drawing(cli, pcb, out, layers1=LAYERS1, layers2=LAYERS2, config_dir=None,
                     report=lambda s: None):
    """Plot the drawing of `pcb` to the PDF `out`.  -> warnings."""
    pcb, out = Path(pcb).resolve(), Path(out)
    if not pcb.is_file():
        raise FabError(f"no board {pcb}")
    cfg = use_theme(config_dir)
    warnings = _project_copy_warnings(pcb)

    text = pcb.read_bytes().decode("utf-8")
    sheets = count_sheets(text)
    lines = text.replace("\r\n", "\n").split("\n")

    tmp = Path(tempfile.mkdtemp(prefix=".fabtools-", suffix=".tmp", dir=pcb.parent))
    try:
        def plot(sheet, layers, name, mirror=False):
            out = plot_sheet(cli, "pdf", tmp, name, layers, mirror, pcb, cfg)
            report(f"plotted sheet {sheet}")
            return out

        _sheet_copy(S1, tmp / "s1.kicad_wks", sheets, 1)
        pages = [plot(1, layers1, "s1")]
        if sheets == 2:
            _sheet_copy(S2, tmp / "s2.kicad_wks", 2, 2)
            # unmirrored if the board has Eco1.User texts and none is mirrored (sheet2_view = "primary")
            pages.append(plot(2, layers2, "s2", mirror=sheet2_mirrored(text)))
        merged = tmp / "all.pdf"
        pdf.merge(pages, merged, pdf_title(lines) or None)
        replace_file(merged, out)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    return warnings
