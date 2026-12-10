"""test_o_ddt_plot.py -- the drafted Design Data Table follows the board's plot settings (#85)

With no Gerbers in fabrication/gerbers/, the draft lists the Gerber layers the board's Plot settings
export (Generate runs `kicad-cli pcb export gerbers --board-plot-params`), so the first Generate no
longer stops at the zip step for a file the export never wrote.  Checks the layer selection read from
the board (set bits, no layerselection), the table the draft makes, the Gerbers-present path, and,
when kicad-cli is installed, that the table's .gbr names equal what the export writes.

Uses tests/fixtures/b/rect (layerselection with the User.Drawings and User.Comments bits clear).  The
fixture is never changed: each test edits a copy in a temporary folder.

Usage:
  python3 -m unittest tests.test_o_ddt_plot      (from the plugin tree root, PYTHONPATH=.)
  tests/run.sh                                   (runs every test file by discovery)

Outputs:
  unittest's report; scratch files only in temporary directories, removed afterwards.

Library: imported by tests/run.sh (unittest discovery)
"""
import re
import shutil
import tempfile
import tomllib
import unittest
from pathlib import Path

from fabspec import draft, drawing
from tests import boardfill

FX = Path(__file__).resolve().parent / "fixtures" / "b" / "rect"
PRESET = "nasa-gsfc-class3a-space"
CLI = shutil.which("kicad-cli")
SEL = re.compile(r"\(layerselection [^)]*\)")
USER = {"rect-User_Comments.gbr", "rect-User_Drawings.gbr"}
DEFAULT = {"rect-F_Cu.gbr", "rect-In1_Cu.gbr", "rect-In2_Cu.gbr", "rect-B_Cu.gbr",
           "rect-F_Mask.gbr", "rect-B_Mask.gbr", "rect-F_Silkscreen.gbr", "rect-B_Silkscreen.gbr",
           "rect-F_Paste.gbr", "rect-B_Paste.gbr", "rect-Edge_Cuts.gbr"}


def table_files(text):
    """-> the first cells of the Design Data Table's rows in a draft's toml."""
    found = []

    def walk(x):
        if isinstance(x, dict):
            if x.get("group") == "ddt":
                found.extend(r[0] for r in x["rows"])
            for v in x.values():
                walk(v)
        elif isinstance(x, list):
            for v in x:
                walk(v)
    walk(tomllib.loads(text))
    return found


class Base(unittest.TestCase):
    def setUp(self):
        self.enterContext(boardfill.patch())
        self.tmp = Path(tempfile.mkdtemp(prefix="fabspec-o-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.pcb = self.tmp / "rect.kicad_pcb"
        shutil.copy(FX / "rect.kicad_pcb", self.pcb)

    def selection(self, repl):
        """Set the copy's layerselection to the text `repl` ("" removes the line)."""
        t = self.pcb.read_text(encoding="utf-8")
        self.assertEqual(len(SEL.findall(t)), 1)
        self.pcb.write_text(SEL.sub(repl, t), encoding="utf-8", newline="")

    def gbr(self):
        text = draft.draft(self.pcb, PRESET, "2026-01-02", lambda s: None)
        return [f for f in table_files(text) if f.endswith(".gbr")], text


class PlotLayers(Base):
    def names(self):
        return draft.plot_layers(drawing.parse(self.pcb.read_text(encoding="utf-8")))

    def test_the_fixture_selects_no_user_layer(self):
        n = self.names()
        self.assertNotIn("Dwgs.User", n)
        self.assertNotIn("Cmts.User", n)
        self.assertEqual(n, {"F.Cu", "In1.Cu", "In2.Cu", "B.Cu", "F.Mask", "B.Mask", "F.SilkS", "B.SilkS",
                             "F.Paste", "B.Paste", "Edge.Cuts"})

    def test_bits_17_and_19_select_the_two_user_layers(self):
        self.selection("(layerselection 0x00000000_00000000_55555555_575df5ff)")      # bit 19
        self.assertIn("Cmts.User", self.names())
        self.assertNotIn("Dwgs.User", self.names())
        self.selection("(layerselection 0x00000000_00000000_55555555_575ff5ff)")      # bits 17 and 19
        self.assertTrue({"Dwgs.User", "Cmts.User"} <= self.names())

    def test_the_last_group_holds_bits_0_to_31(self):
        self.selection("(layerselection 0x00000000_00000000_00000000_00000021)")      # bits 0 and 5
        self.assertEqual(self.names(), {"F.Cu", "F.SilkS"})

    def test_no_layerselection_is_the_kicad_10_default(self):
        self.selection("")
        self.assertEqual(self.names(), {"F.Cu", "In1.Cu", "In2.Cu", "B.Cu", *draft.DEFAULT_PLOT})
        self.assertEqual(len(draft.DEFAULT_PLOT), 7)


class Table(Base):
    def test_rect_as_it_is_lists_no_user_rows(self):
        files, text = self.gbr()
        self.assertEqual(set(files), DEFAULT)
        self.assertIn("the Gerber layers the board's Plot settings export", text)

    def test_the_drill_job_and_netlist_rows_stay(self):
        _, text = self.gbr()
        rows = table_files(text)
        for f in ("rect-PTH.drl", "rect-NPTH.drl", "rect-job.gbrjob", "rect.d356"):
            self.assertIn(f, rows)

    def test_both_user_bits_set_lists_both_rows(self):
        self.selection("(layerselection 0x00000000_00000000_55555555_575ff5ff)")
        files, _ = self.gbr()
        self.assertEqual(set(files), DEFAULT | USER)

    def test_one_layer_unticked_drops_its_row(self):
        self.selection("(layerselection 0x00000000_00000000_55555555_5755f5df)")      # F.SilkS off
        files, _ = self.gbr()
        self.assertEqual(set(files), DEFAULT - {"rect-F_Silkscreen.gbr"})

    def test_no_layerselection_lists_the_default_set(self):
        self.selection("")
        files, _ = self.gbr()
        self.assertEqual(set(files), DEFAULT)

    def test_gerbers_present_keeps_the_files_in_the_folder(self):
        g = self.tmp / "fabrication" / "gerbers"
        g.mkdir(parents=True)
        for f in ("rect-F_Cu.gbr", "rect-B_Cu.gbr", "rect-User_Drawings.gbr", "rect-F_CrtYd.gbr"):
            (g / f).write_text("")
        files, text = self.gbr()
        self.assertEqual(set(files), {"rect-F_Cu.gbr", "rect-B_Cu.gbr", "rect-User_Drawings.gbr"})
        self.assertIn("the files in fabrication/gerbers/", text)


@unittest.skipUnless(CLI, "kicad-cli not found")
class WithKicad(Base):
    def exported(self):
        from fabspec import export, runner
        out = self.tmp / "out"
        out.mkdir()
        runner.Cli().run(["pcb", "export", "gerbers", *export.DEFAULT_GERBERS, "-o", "out/", self.pcb.name],
                         self.tmp)
        return {p.name for p in out.iterdir() if p.suffix == ".gbr"}

    def test_the_table_names_what_the_export_writes(self):
        for sel in ("(layerselection 0x00000000_00000000_55555555_5755f5ff)",
                    "(layerselection 0x00000000_00000000_55555555_575ff5ff)",
                    "(layerselection 0x00000000_00000000_55555555_5755f5df)", ""):
            with self.subTest(selection=sel):
                self.selection(sel)
                shutil.rmtree(self.tmp / "out", True)
                files, _ = self.gbr()
                self.assertEqual(set(files), self.exported())
                self.pcb.write_bytes((FX / "rect.kicad_pcb").read_bytes())


if __name__ == "__main__":
    unittest.main()
