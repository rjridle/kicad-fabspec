"""export.py -- export the Gerbers, drill files, IPC-D-356 netlist and schematic PDF of a board with kicad-cli

Runs the exports of the fabrication recipe into a temporary directory, compares the
result with fabrication/gerbers/ ignoring the date lines KiCad writes, reports which files
changed beyond their dates (and warns if copper, solder mask or the outline did), then
installs the WHOLE set, every run.  The schematic PDF goes to fabrication/<name>.pdf.

Defaults (the [export] table of fab_drawing.toml overrides them, see FORMAT.md):
  kicad-cli pcb export gerbers --board-plot-params -o fabrication/gerbers/ BOARD
  kicad-cli pcb export drill --format excellon --excellon-separate-th --generate-map
            --map-format gerberx2 [--drill-origin plot] -o fabrication/gerbers/ BOARD
  kicad-cli pcb export drill --format gerber --excellon-separate-th
            [--drill-origin plot] -o fabrication/gerbers/ BOARD
  kicad-cli pcb export ipcd356 -o fabrication/gerbers/<name>.d356 BOARD
  kicad-cli pcb export pos --format csv --units mm --side both --use-drill-file-origin
            -o fabrication/PnP/<name>-all-pos.csv BOARD            (only with [export] pnp = true)
`--drill-origin plot` is used when the board has (useauxorigin yes), unless [export] drill_origin
says "plot" or "absolute".  The IPC-D-356
netlist (the bare-board electrical test reference, IPC-9252) goes with the Gerbers, unless
[export] netlist = false.  The position file (pick-and-place) is written only with
[export] pnp = true, to fabrication/PnP/<name>-all-pos.csv with LF line endings.

Usage:
  from fabspec import export
  export.export_data(cli, pcb, cfg, report) -> warnings   export, compare, install the whole set
  export.stage_data(cli, pcb, cfg, tmp, report, gerbers=True, schematic=True) -> Staged
                                                          export into tmp without installing

Outputs:
  fabrication/gerbers/ (Gerbers, drill files and maps, <name>.d356, the whole set every run) and
  fabrication/<name>.pdf (the schematic) next to the board. Returns warnings (a list of
  str, including a changed copper, solder mask or outline); progress goes to report(str);
  FabError when kicad-cli fails.

Library: imported by package.py
"""
import re
import shutil
import tempfile
from pathlib import Path

from . import FabError
from .runner import replace_file

DEFAULT_GERBERS = ["--board-plot-params"]
DEFAULT_DRILLS = [["--format", "excellon", "--excellon-separate-th", "--generate-map", "--map-format", "gerberx2"],
                  ["--format", "gerber", "--excellon-separate-th"]]

# The lines KiCad stamps with the export time; they differ between two runs of the same board.
DATE_LINE = re.compile(rb'(%TF\.CreationDate,|G04 #@! TF\.CreationDate,|; #@! TF\.CreationDate,'
                       rb'|; DRILL file .* date |\s*"CreationDate":|G04 Created by KiCad .* date |/CreationDate \(D:)')
CRITICAL = re.compile(r"(_Cu|_Mask|Edge_Cuts)\.gbr$")


def strip_dates(data):
    """The lines of a file without its date lines (bytes in, list of bytes out)."""
    return [ln for ln in data.replace(b"\r\n", b"\n").split(b"\n") if not DATE_LINE.match(ln)]


def drill_origin_plot(pcb, cfg):
    """True if the drill files use the plot (aux) origin."""
    mode = cfg.get("drill_origin")
    if mode is not None:
        if mode not in ("plot", "absolute"):
            raise FabError(f"[export] drill_origin {mode!r}: use \"plot\" or \"absolute\"")
        return mode == "plot"
    return "(useauxorigin yes)" in Path(pcb).read_text(encoding="utf-8", errors="replace")


class Staged:
    """Exports waiting in a temporary directory.  install() moves them into fabrication/."""

    def __init__(self):
        self.pairs = []          # (staged file, destination)
        self.warnings = []

    def install(self):
        for src, dst in self.pairs:
            dst.parent.mkdir(parents=True, exist_ok=True)
            replace_file(src, dst)


def _rel(path, base):
    return path.relative_to(base).as_posix()


def stage_data(cli, pcb, cfg, tmp, report, gerbers=True, schematic=True):
    """Run the exports into `tmp` (a directory inside the board directory).  -> Staged."""
    pcb, tmp = Path(pcb), Path(tmp)
    bdir, name = pcb.parent, pcb.stem
    fab = bdir / "fabrication"
    st = Staged()
    if gerbers:
        gdir = tmp / "gerbers"
        gdir.mkdir(parents=True, exist_ok=True)
        out = ["-o", _rel(gdir, bdir) + "/", pcb.name]
        report("exporting Gerbers")
        cli.run(["pcb", "export", "gerbers", *cfg.get("gerbers", DEFAULT_GERBERS), *out], bdir)
        origin = ["--drill-origin", "plot"] if drill_origin_plot(pcb, cfg) else []
        for flags in cfg.get("drills", DEFAULT_DRILLS):
            report("exporting drill files")
            extra = [] if "--drill-origin" in flags else origin
            cli.run(["pcb", "export", "drill", *flags, *extra, *out], bdir)
        if cfg.get("netlist", True):
            report("exporting the IPC-D-356 netlist")
            cli.run(["pcb", "export", "ipcd356", "-o", _rel(gdir, bdir) + f"/{name}.d356", pcb.name], bdir)
        if cfg.get("pnp", False):
            report("exporting the pick-and-place file")
            raw = tmp / "PnP" / f"{name}-all-pos.csv"
            raw.parent.mkdir(parents=True, exist_ok=True)
            cli.run(["pcb", "export", "pos", "--format", "csv", "--units", "mm", "--side", "both",
                     "--use-drill-file-origin", "-o", _rel(raw, bdir), pcb.name], bdir)
            if not raw.is_file():
                raise FabError("kicad-cli wrote no position file")
            raw.write_bytes(raw.read_bytes().replace(b"\r\n", b"\n"))     # boards store .csv as LF
            st.pairs.append((raw, fab / "PnP" / raw.name))
        staged = sorted(p for p in gdir.iterdir() if p.is_file())
        if not staged:
            raise FabError("kicad-cli wrote no Gerber files")
        old = fab / "gerbers"
        changed, new = [], []
        for p in staged:
            dst = old / p.name
            if not dst.is_file():
                new.append(p.name)
            elif strip_dates(p.read_bytes()) != strip_dates(dst.read_bytes()):
                changed.append(p.name)
            st.pairs.append((p, dst))
        gone = sorted(q.name for q in old.iterdir() if q.is_file() and q.name not in {p.name for p in staged}) \
            if old.is_dir() else []
        if new and (changed or len(new) < len(staged)):
            report(f"new in the set: {', '.join(new)}")
        if changed:
            report(f"changed beyond their date lines: {', '.join(changed)}")
        for n in changed:
            if CRITICAL.search(n):
                st.warnings.append(f"{n} changed beyond its date line: the committed fabrication data differs from the board")
        if gone:
            report(f"left in place, not in the new set: {', '.join(gone)}")
        report(f"{len(staged)} Gerber, drill and netlist files exported; {len(changed)} changed beyond dates")
    if schematic:
        sch = pcb.with_suffix(".kicad_sch")
        if sch.is_file():
            report("exporting the schematic PDF")
            dst = tmp / f"{name}.pdf"
            cli.run(["sch", "export", "pdf", "-o", _rel(dst, bdir), sch.name], bdir)
            st.pairs.append((dst, fab / f"{name}.pdf"))
        else:
            report(f"no {sch.name}: schematic PDF skipped")
    return st


def export_data(cli, pcb, cfg, report):
    """Export, compare and install the whole set (Gerbers, drills, schematic PDF).  -> warnings."""
    pcb = Path(pcb)
    tmp = Path(tempfile.mkdtemp(prefix=".fabspec-", suffix=".tmp", dir=pcb.parent))
    try:
        st = stage_data(cli, pcb, cfg, tmp, report, schematic=cfg.get("schematic", True))
        st.install()
        return st.warnings
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
