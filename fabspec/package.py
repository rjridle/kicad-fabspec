"""package.py -- run the fabrication steps for a board: drawing, PDF, Gerbers, schematic, zip, assembly

Steps (STEPS), each optional:
  drawing    write fabrication/fab_drawing.toml into the board (drawing.edit_file), after removing the
             [spec] entries Board Setup has made stale from it (spec.follow_board; reported)
  fab_pdf    plot the drawing to fabrication/<name>_FAB_DRAWING.pdf
  gerbers    export the Gerber and drill set to fabrication/gerbers/ (whole set, every run)
  schematic  export the schematic PDF to fabrication/<name>.pdf
  zip        zip the files of README.txt's FILES section into fabrication/<zip name>;
             forces fab_pdf, gerbers and schematic on
  assembly   build fabrication/<name>_ASSEMBLY.pdf (assembly.build); with no BOM CSV and no schematic it
             refuses when chosen alone, and is skipped with a log line in a run of other outputs
The drawing step writes the board first.  Everything else is staged in a temporary
directory (.fabspec-XXXX.tmp) and installed only when every requested step succeeded.

The zip holds the lines of README.txt's FILES section (indented two spaces, first token
starting with the board name (after an optional subfolder such as PnP/) and ending in .gbr, .drl,
.gbrjob, .d356, .pdf or .csv, up to the first blank line), looked up in gerbers/ and then
fabrication/, then README.txt; a line of the board with any other type stops the run, naming it.  Without a
README.txt it holds the files in the fab drawing's Design Data Table and the fab drawing
PDF instead, and says so.  The name is the toml's [export] zip, default
"{name}_fab_{date}.zip" ({date} = today, YYYY-MM-DD).

Usage:
  from fabspec import package
  package.run(pcb, cli, steps, on_board_written=None, report=lambda s: None) -> warnings
  package.STEPS, package.zip_name(pcb, cfg, today), package.build_zip(pcb, data, dst, report)

Outputs:
  Per requested step, under the board directory: the board file itself and the stale
  [spec] entries of fabrication/fab_drawing.toml (drawing),
  fabrication/<name>_FAB_DRAWING.pdf, fabrication/gerbers/, fabrication/<name>.pdf,
  fabrication/<zip name>, fabrication/<name>_ASSEMBLY.pdf. Returns warnings (and spec
  override lines); progress goes to report(str); FabError for an unknown step or anything
  the user can fix.

Library: imported by the fab-package shim and the plugin's actions
"""
import datetime
import re
import shutil
import tempfile
import zipfile
from pathlib import Path

from . import FabError
from . import drawing, export, plot
from .runner import replace_file

STEPS = ("drawing", "fab_pdf", "gerbers", "schematic", "zip", "assembly")
FILE_TYPES = (".gbr", ".drl", ".gbrjob", ".d356", ".pdf", ".csv")


def zip_name(pcb, cfg, today):
    """Name of the fab zip: the toml's [export] zip, default "{name}_fab_{date}.zip"."""
    pattern = cfg.get("zip", "{name}_fab_{date}.zip")
    try:
        return pattern.format(name=Path(pcb).stem, date=today)
    except (KeyError, IndexError, ValueError) as e:
        raise FabError(f"[export] zip = {pattern!r}: only {{name}} and {{date}} are allowed ({e})")


def _listed(token, name):
    """True if `token` names a file of the board: `<name>...`, or `<folder>/<name>...` (no `..`)."""
    parts = token.split("/")
    return parts[-1].startswith(name) and ".." not in parts


def readme_files(readme_text, name, rejected=None):
    """The file names of README.txt's FILES section, in order.  A name of the board with a type the
    zip does not take is appended to the list `rejected`, if one is given."""
    out, inside = [], False
    for ln in readme_text.splitlines():
        if not inside:
            inside = ln.startswith("FILES")
            continue
        if not ln.strip():
            break
        m = re.match(r"  (\S+)", ln)
        if m and _listed(m.group(1), name):
            if not m.group(1).endswith(FILE_TYPES):
                if rejected is not None and m.group(1) not in rejected:
                    rejected.append(m.group(1))
            elif m.group(1) not in out:
                out.append(m.group(1))
    return out


def table_files(data, name):
    """The file cells of the Design Data Table(s) in the toml, in order."""
    out = []
    for key in ("sheet1", "sheet2"):
        for it in data.get(key, []):
            for row in it.get("rows", []):
                cell = str(row[0]) if row else ""
                if _listed(cell, name) and cell.endswith(FILE_TYPES) and cell not in out:
                    out.append(cell)
    return out


def build_zip(pcb, data, dst, report):
    """Write the fab zip to `dst`."""
    pcb = Path(pcb)
    name = pcb.stem
    fab = pcb.parent / "fabrication"
    readme = fab / "README.txt"
    if readme.is_file():
        rejected = []
        names = readme_files(readme.read_text(encoding="utf-8", errors="replace"), name, rejected)
        if rejected:
            raise FabError("README.txt lists files of a type the zip does not take "
                           f"({', '.join(FILE_TYPES)}): " + ", ".join(rejected))
        extra = [readme]
        what = "README.txt"
    else:
        names = table_files(data, name)
        pdf = f"{name}_FAB_DRAWING.pdf"
        if pdf not in names:
            names.append(pdf)
        extra = []
        what = "the Design Data Table"
        report(f"no fabrication/README.txt: zipping the files of {what}")
    if not names:
        raise FabError(f"no files to zip: {what} lists none starting with {name}")
    files, missing = [], []
    for n in names:
        for d in (fab / "gerbers", fab):     # n may carry a subfolder, e.g. PnP/<name>-all-pos.csv
            if (d / n).is_file():
                files.append(d / n)
                break
        else:
            missing.append(n)
    if missing:
        raise FabError(f"{what} lists files that are in neither fabrication/gerbers/ nor fabrication/: "
                       + ", ".join(missing))
    with zipfile.ZipFile(dst, "w", zipfile.ZIP_DEFLATED) as z:
        for f in files + extra:
            z.write(f, f.name)       # flat: the folder of a listed name is not kept
    report(f"zipped {len(files) + len(extra)} files ({what})")


def _spec_overrides(pcb, data):
    """The "spec override: ..." lines for the board's [spec] table (spec.Spec.override_lines)."""
    table = data.get("spec")
    if not table or not table.get("overrides"):
        return []
    from . import spec            # imported late: a toml without [spec] never needs it
    s = spec.resolve(spec.load_library(pcb.parent), table, spec.board_facts(pcb), strict=False)
    return s.override_lines()


def run(pcb, cli, steps, on_board_written=None, report=lambda s: None):
    """Run `steps` (a subset of STEPS) for the board `pcb`.  -> warnings (and spec override lines)."""
    pcb = Path(pcb).resolve()
    for s in steps:
        if s not in STEPS:
            raise FabError(f"unknown step {s!r}: use {', '.join(STEPS)}")
    want = set(steps)
    if "zip" in want:
        want |= {"fab_pdf", "gerbers", "schematic"}
    if not pcb.is_file():
        raise FabError(f"no board {pcb}")
    name, fab = pcb.stem, pcb.parent / "fabrication"
    toml = fab / "fab_drawing.toml"
    if toml.is_file():
        data = drawing.load_data(toml)
    elif "drawing" in want or "zip" in want and not (fab / "README.txt").is_file():
        raise FabError(f"no {toml}")
    else:
        data = {}
    cfg = data.get("export", {})
    warnings = []

    if "drawing" in want:
        if data.get("spec"):                     # Board Setup decides: the drawing file follows it first
            from . import spec
            for line in spec.follow_board(toml, spec.load_library(pcb.parent), spec.board_facts(pcb), data):
                report(line)
            data = drawing.load_data(toml)
        changed, summary = drawing.edit_file(toml, pcb)
        report(summary if changed else f"board already up to date: {summary}")
        if changed and on_board_written:
            on_board_written()

    tmp = Path(tempfile.mkdtemp(prefix=".fabspec-", suffix=".tmp", dir=pcb.parent))
    try:
        installs = []      # (staged file, destination)
        if "fab_pdf" in want:
            staged = tmp / f"{name}_FAB_DRAWING.pdf"
            warnings += plot.plot_fab_drawing(cli, pcb, staged, report=report)
            installs.append((staged, fab / staged.name))
            pdf_dst = fab / staged.name
        if "gerbers" in want or "schematic" in want:
            st = export.stage_data(cli, pcb, cfg, tmp, report, gerbers="gerbers" in want,
                                   schematic="schematic" in want and cfg.get("schematic", True))
            warnings += st.warnings
            installs += st.pairs
        for src, dst in installs:
            dst.parent.mkdir(parents=True, exist_ok=True)
            replace_file(src, dst)
        if "fab_pdf" in want:      # the PDF is plotted into tmp: say where it is now, not where it was staged
            sheets = plot.count_sheets(pcb.read_bytes().decode("utf-8"))
            report(f"wrote {pdf_dst} ({sheets} sheets)")
        if "zip" in want:
            today = datetime.date.today().isoformat()
            staged = tmp / "fab.zip"
            build_zip(pcb, data, staged, report)
            dst = fab / zip_name(pcb, cfg, today)
            replace_file(staged, dst)
            report(f"wrote {dst}")
        if "assembly" in want and want - {"drawing", "assembly"} and not (
                (fab / f"{name}_BOM.csv").is_file() or pcb.with_suffix(".kicad_sch").is_file()):
            # nothing to build it from: a run of other outputs skips it, as it does the schematic PDF;
            # Assembly chosen alone still refuses (assembly.export_bom's message)
            report(f"no fabrication/{name}_BOM.csv and no {name}.kicad_sch: assembly drawing skipped")
        elif "assembly" in want:
            try:
                from . import assembly
            except ImportError as e:
                raise FabError(f"the assembly step needs fabspec/assembly.py and its dependencies: {e}")
            assembly.build(cli, pcb, data.get("assembly", {}), report)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    return warnings + _spec_overrides(pcb, data)
