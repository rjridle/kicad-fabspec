"""test_a_plot.py -- tests for fabtools.plot: helpers, a missing theme, and a real plot

Tests for fabtools.plot: helpers, failure on a missing theme, and a real plot.

The real plot needs kicad-cli, KiCad's settings folder and pypdf, and skips without them.
Pixel identity with the original script is checked by the regression script in the
repository that carries this tree.

Usage:
  python3 -m unittest tests.test_a_plot      (from the plugin tree root, PYTHONPATH=.)
  tests/run.sh                        (runs every test file by discovery)

Outputs:
  unittest's report; scratch files only in temporary directories, removed afterwards.

Library: imported by tests/run.sh (unittest discovery)
"""
import shutil
import tempfile
import unittest
from pathlib import Path

from fabtools import FabError, plot
from fabtools.runner import Cli, kicad_config_dir

FX = Path(__file__).resolve().parent / "fixtures" / "a"


def lines(name):
    return (FX / name).read_bytes().decode("utf-8").replace("\r\n", "\n").split("\n")


class TestHelpers(unittest.TestCase):
    def test_title_comes_from_the_title_block(self):
        self.assertEqual(plot.pdf_title(lines("a_crlf.golden.kicad_pcb")), "FIXTURE BOARD A TEST CO ROUND, FOUR LAYER")

    def test_sheet2_mirror_detection(self):
        self.assertTrue(plot._eco_mirrored(lines("a_crlf.golden.kicad_pcb")))      # default sheet2_view
        self.assertFalse(plot._eco_mirrored(lines("b_lf.golden.kicad_pcb")))       # sheet2_view = "primary"
        self.assertIsNone(plot._eco_mirrored(lines("c_lf.golden.kicad_pcb")))      # one sheet

    def test_sheet_copy_fills_the_page_counters(self):
        with tempfile.TemporaryDirectory() as tmp:
            dst = Path(tmp) / "s.kicad_wks"
            plot._sheet_copy(plot.S2, dst, 2, 2)
            data = dst.read_bytes()
            self.assertNotIn(b"${#}", data)
            self.assertNotIn(b"${##}", data)


class FakeCli:
    def __init__(self, log):
        self.log, self.calls = log, []

    def run(self, args, cwd):
        self.calls.append((args, cwd))
        return self.log


class TestFailures(unittest.TestCase):
    def test_missing_theme_line_fails(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            pcb = tmp / "b.kicad_pcb"
            shutil.copyfile(FX / "c_lf.golden.kicad_pcb", pcb)
            with self.assertRaises(FabError) as cm:
                plot.plot_fab_drawing(FakeCli("Color theme 'fab-drawing' not found"), pcb, tmp / "o.pdf",
                                      config_dir=tmp / "cfg")
            self.assertIn("theme", str(cm.exception))
            self.assertEqual([p.name for p in tmp.glob(".fabtools-*")], [])      # temp dir removed
            self.assertTrue((tmp / "cfg" / "colors" / "fab-drawing.json").is_file())

    def test_relative_paths_and_cwd(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            pcb = tmp / "b.kicad_pcb"
            shutil.copyfile(FX / "c_lf.golden.kicad_pcb", pcb)
            cli = FakeCli("Color theme 'fab-drawing' not found")
            with self.assertRaises(FabError):
                plot.plot_fab_drawing(cli, pcb, tmp / "o.pdf", config_dir=tmp / "cfg")
            args, cwd = cli.calls[0]
            self.assertEqual(cwd, tmp.resolve())
            self.assertTrue(args[args.index("--drawing-sheet") + 1].startswith(".fabtools-"))
            self.assertEqual(args[-1], "b.kicad_pcb")

    def test_no_board(self):
        with self.assertRaises(FabError):
            plot.plot_fab_drawing(FakeCli(""), Path("/nonexistent/x.kicad_pcb"), Path("o.pdf"), config_dir=Path("."))


def _real_env():
    try:
        import pypdf  # noqa: F401
        kicad_config_dir()
        Cli()
    except (ImportError, FabError):
        return False
    return True


@unittest.skipUnless(_real_env(), "needs kicad-cli, KiCad settings and pypdf")
class TestRealPlot(unittest.TestCase):
    def test_two_sheet_plot(self):
        import pypdf
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            pcb = tmp / "a.kicad_pcb"
            shutil.copyfile(FX / "a_crlf.golden.kicad_pcb", pcb)
            before = pcb.read_bytes()
            warnings = plot.plot_fab_drawing(Cli(), pcb, tmp / "out.pdf")
            self.assertEqual(warnings, [])
            r = pypdf.PdfReader(str(tmp / "out.pdf"))
            self.assertEqual(len(r.pages), 2)
            self.assertEqual(r.metadata.title, "FIXTURE BOARD A TEST CO ROUND, FOUR LAYER")
            self.assertEqual(pcb.read_bytes(), before)
            self.assertEqual([p.name for p in tmp.glob(".fabtools-*")], [])

    def test_one_sheet_plot(self):
        import pypdf
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            pcb = tmp / "c.kicad_pcb"
            shutil.copyfile(FX / "c_lf.golden.kicad_pcb", pcb)
            plot.plot_fab_drawing(Cli(), pcb, tmp / "out.pdf")
            self.assertEqual(len(pypdf.PdfReader(str(tmp / "out.pdf")).pages), 1)


if __name__ == "__main__":
    unittest.main()
