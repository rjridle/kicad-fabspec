"""test_e_preview.py -- tests for fabtools.preview: the SVG of a drawing sheet from unsaved settings

Plots sheets of the fixture board (tests/fixtures/a) to SVG through kicad-cli: both sheets
render, switching an element group off changes the picture, the real board and project files
are byte-unchanged and no scratch folder is left behind.  Those need kicad-cli and KiCad's
settings folder and skip without them.  The rest (the kicad-cli arguments are the PDF plot's,
a failed plot or a bad request still removes the scratch folder, errors say what is wrong)
runs with a stand-in for kicad-cli.

Usage:
  python3 -m unittest tests.test_e_preview      (from the plugin tree root, PYTHONPATH=.)
  tests/run.sh                                  (runs every test file by discovery)

Outputs:
  unittest's report; scratch files only in temporary directories, removed afterwards.

Library: imported by tests/run.sh (unittest discovery)
"""
import hashlib
import re
import tempfile
import unittest
from pathlib import Path

from fabtools import FabError, plot, preview, spec
from fabtools.runner import Cli, kicad_config_dir
from tests import boardfill

FX = Path(__file__).resolve().parent / "fixtures" / "a"


def drawing_text():
    """The fixture drawing with its circles in the group drill_table."""
    text = (FX / "drawing_a.toml").read_text(encoding="utf-8")
    grouped = text.replace('[[sheet1]]\ntype = "circle"\n', '[[sheet1]]\ntype = "circle"\ngroup = "drill_table"\n')
    assert grouped != text
    return grouped


def table(off=()):
    t = spec.copy_table(None)
    for eid in off:
        t = spec.set_element(t, eid, False)
    return t


def listing(folder):
    return sorted((p.name, hashlib.sha256(p.read_bytes()).hexdigest()) for p in Path(folder).iterdir() if p.is_file())


def scratch_folders(folder):
    return [p.name for p in Path(folder).glob(".fabtools-*")]


def picture(svg):
    """An SVG's bytes without the lines that carry the time it was made."""
    return re.sub(rb"<title>.*?</title>", b"", Path(svg).read_bytes(), flags=re.S)


class Fake:
    """Stands in for kicad-cli: records the calls and writes the file named by -o."""

    def __init__(self, fail=False):
        self.calls, self.fail = [], fail

    def run(self, args, cwd):
        self.calls.append((list(args), Path(cwd)))
        if self.fail:
            raise FabError("kicad-cli: pretend failure")
        out = Path(cwd) / args[args.index("-o") + 1]
        out.write_bytes(b'<svg width="10mm" height="10mm"></svg>')
        return ""


class Base(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.pcb = self.tmp / "b.kicad_pcb"
        self.pcb.write_bytes((FX / "board_crlf.kicad_pcb").read_bytes())
        boardfill.fill_file(self.pcb)              # the copy states what Board Setup leaves unset
        (self.tmp / "b.kicad_pro").write_text('{"text_variables": {"REV": "2"}}', encoding="utf-8")
        self.toml = drawing_text()
        self.cfg = self.tmp / "cfg"

    def tearDown(self):
        self._tmp.cleanup()


class TestWithoutKicad(Base):
    def test_the_dialogs_table_replaces_the_saved_one_and_nothing_is_written(self):
        before = listing(self.tmp)
        on = preview.edit(self.pcb, self.toml, table())
        off = preview.edit(self.pcb, self.toml, table(["drill_table"]))
        self.assertNotEqual(on, off)
        self.assertEqual(preview.sheets(on), 2)
        self.assertEqual(listing(self.tmp), before)

    def test_it_plots_the_sheets_with_the_pdfs_arguments(self):
        for sheet, layers in ((1, plot.LAYERS1), (2, plot.LAYERS2)):
            fake = Fake()
            svg = preview.render(self.pcb, self.toml, table(), sheet, cli=fake, config_dir=self.cfg)
            svg.unlink()
            args, cwd = fake.calls[0]
            self.assertEqual(cwd, self.tmp.resolve())
            edited = preview.edit(self.pcb, self.toml, table())
            scratch = args[args.index("--drawing-sheet") + 1].split("/")[0]
            self.assertEqual(args, plot.sheet_args("svg", scratch, f"s{sheet}", layers,
                                                   sheet == 2 and plot.sheet2_mirrored(edited),
                                                   f"{scratch}/b.kicad_pcb"))
            self.assertIn("--theme", args)
            self.assertEqual(args[args.index("--theme") + 1], plot.THEME)
            self.assertEqual("--mirror" in args, sheet == 2 and plot.sheet2_mirrored(edited))
        pdf_args = plot.sheet_args("pdf", "t", "s1", plot.LAYERS1, False, "b.kicad_pcb")
        svg_args = plot.sheet_args("svg", "t", "s1", plot.LAYERS1, False, "b.kicad_pcb")
        strip = lambda a: [x for x in a if x not in ("pdf", "svg", "--ibt", "--page-size-mode", "0", "t/s1.pdf", "t/s1.svg")]
        self.assertEqual(strip(pdf_args), strip(svg_args))

    def test_the_pdf_plot_builds_its_arguments_the_same_way(self):
        class Stop(Fake):
            def run(self, args, cwd):
                self.calls.append((list(args), Path(cwd)))
                return "Color theme 'fab-drawing' not found"
        fake = Stop()
        with self.assertRaises(FabError):
            plot.plot_fab_drawing(fake, self.pcb, self.tmp / "o.pdf", config_dir=self.cfg)
        args, _ = fake.calls[0]
        scratch = args[args.index("--drawing-sheet") + 1].split("/")[0]
        self.assertEqual(args, plot.sheet_args("pdf", scratch, "s1", plot.LAYERS1, False, "b.kicad_pcb"))

    def test_the_scratch_folder_holds_the_board_and_project_and_goes_away(self):
        seen = {}

        class Look(Fake):
            def run(self, args, cwd):
                folder = Path(cwd) / args[args.index("--drawing-sheet") + 1].split("/")[0]
                seen["files"] = sorted(p.name for p in folder.iterdir())
                return super().run(args, cwd)
        preview.render(self.pcb, self.toml, table(), 1, cli=Look(), config_dir=self.cfg).unlink()
        self.assertEqual(seen["files"], ["b.kicad_pcb", "b.kicad_pro", "s1.kicad_wks"])
        self.assertEqual(scratch_folders(self.tmp), [])

    def test_a_failed_plot_removes_the_scratch_folder_and_leaves_the_board_alone(self):
        before = listing(self.tmp)
        with self.assertRaises(FabError) as cm:
            preview.render(self.pcb, self.toml, table(), 1, cli=Fake(fail=True), config_dir=self.cfg)
        self.assertIn("pretend failure", str(cm.exception))
        self.assertEqual(scratch_folders(self.tmp), [])
        self.assertEqual([x for x in listing(self.tmp) if x[0] != "cfg"], before)

    def test_requests_that_cannot_be_drawn_say_why(self):
        with self.assertRaisesRegex(FabError, "no drawing file"):
            preview.edit(self.pcb, "  \n")
        with self.assertRaisesRegex(FabError, "can't be read"):
            preview.edit(self.pcb, "this is = not toml [")
        one = "(kicad_pcb)\n"
        with self.assertRaisesRegex(FabError, "only has|has 1 sheet"):
            preview.render(self.pcb, self.toml, table(), 2, cli=Fake(), config_dir=self.cfg, edited=one)
        self.assertEqual(scratch_folders(self.tmp), [])


def _kicad():
    try:
        kicad_config_dir()
        Cli()
    except FabError:
        return False
    return True


@unittest.skipUnless(_kicad(), "needs kicad-cli and KiCad's settings folder")
class TestWithKicad(Base):
    def test_both_sheets_render_to_svg(self):
        for sheet in (1, 2):
            svg = preview.render(self.pcb, self.toml, table(), sheet)
            try:
                head = svg.read_bytes()[:3000]
                self.assertIn(b"<svg", head)
                self.assertRegex(head, rb'width="[\d.]+mm"')
            finally:
                svg.unlink()
        self.assertEqual(scratch_folders(self.tmp), [])

    def test_switching_a_group_off_changes_the_sheet(self):
        a = preview.render(self.pcb, self.toml, table(), 1)
        b = preview.render(self.pcb, self.toml, table(), 1)
        c = preview.render(self.pcb, self.toml, table(["drill_table"]), 1)
        try:
            self.assertEqual(picture(a), picture(b))              # the same settings draw the same sheet
            self.assertNotEqual(picture(a), picture(c))
        finally:
            for f in (a, b, c):
                f.unlink()

    def test_the_real_board_and_project_are_byte_unchanged_and_nothing_is_left(self):
        before = listing(self.tmp)
        names = {p.name for p in self.tmp.iterdir()}
        for sheet in (1, 2):
            preview.render(self.pcb, self.toml, table(["drill_table"]), sheet).unlink()
        self.assertEqual(listing(self.tmp), before)
        self.assertEqual({p.name for p in self.tmp.iterdir()}, names)


if __name__ == "__main__":
    unittest.main()
