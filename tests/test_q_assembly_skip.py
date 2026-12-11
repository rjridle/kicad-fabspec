"""Generate skips the Assembly output when the board has no BOM CSV and no schematic (issue #97).

Library: imported by tests/run.sh (unittest discovery)
"""
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from fabspec import FabError, assembly, package, plot
from tests.test_a_package import FakeCli


class AssemblySkip(unittest.TestCase):
    def board(self, bom=False, sch=False):
        d = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, d, True)
        pcb = d / "bd.kicad_pcb"
        pcb.write_text("(kicad_pcb\r\n\t(general)\r\n)\r\n", encoding="utf-8", newline="")
        (d / "fabrication").mkdir()
        if bom:
            (d / "fabrication" / "bd_BOM.csv").write_text("Reference\n")
        if sch:
            (d / "bd.kicad_sch").write_text("x")
        return pcb

    def run_steps(self, pcb, steps):
        msgs, built = [], []

        def sheet(cli, fmt, folder, name, layers, mirror, board, cfg):
            p = Path(folder) / f"{name}.{fmt}"
            p.write_text("x")
            return p

        with mock.patch.object(plot, "plot_sheet", sheet), \
                mock.patch.object(plot.pdf, "merge", lambda pages, out, title=None: Path(out).write_text("m")), \
                mock.patch.object(plot, "use_theme", lambda c: Path(".")), \
                mock.patch.object(assembly, "build", lambda *a: built.append(a)):
            package.run(pcb, FakeCli(), steps, report=msgs.append)
        return msgs, built

    def test_generate_skips_it_with_a_log_line(self):
        msgs, built = self.run_steps(self.board(), ["fab_pdf", "assembly"])
        self.assertEqual(built, [])
        self.assertTrue(any("assembly drawing skipped" in m for m in msgs), msgs)

    def test_a_bom_csv_still_builds_it(self):
        _, built = self.run_steps(self.board(bom=True), ["fab_pdf", "assembly"])
        self.assertEqual(len(built), 1)

    def test_a_schematic_still_builds_it(self):
        _, built = self.run_steps(self.board(sch=True), ["fab_pdf", "assembly"])
        self.assertEqual(len(built), 1)

    def test_chosen_alone_it_is_still_asked_for(self):
        _, built = self.run_steps(self.board(), ["assembly"])
        self.assertEqual(len(built), 1)

    def test_chosen_alone_the_real_build_refuses(self):
        pcb = self.board()
        # (package.run's rule: assembly is the only output chosen, besides the always-on drawing)
        with self.assertRaisesRegex(FabError, "no fabrication/bd_BOM.csv"):
            assembly.export_bom(None, pcb.parent, "bd", "x.csv")


if __name__ == "__main__":
    unittest.main()
