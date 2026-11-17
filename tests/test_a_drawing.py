"""test_a_drawing.py -- tests that fabspec.drawing writes boards byte-identical to the golden boards

Output boards are byte-identical to the golden boards.  The golden boards were made by the
original fab-drawing-edit.py script, before it was moved into fabspec.drawing, from the
fixtures in tests/fixtures/a/.

Usage:
  python3 -m unittest tests.test_a_drawing      (from the plugin tree root, PYTHONPATH=.)
  tests/run.sh                                  (runs every test file by discovery)

Outputs:
  unittest's report; scratch files only in temporary directories, removed afterwards.

Library: imported by tests/run.sh (unittest discovery)
"""
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from fabspec import FabError
from fabspec import drawing

FX = Path(__file__).resolve().parent / "fixtures" / "a"
TREE = Path(__file__).resolve().parent.parent
SHIM = TREE / "bin" / "fab-drawing-edit.py"
CASES = (("drawing_a.toml", "board_crlf", "a_crlf"),
         ("drawing_b.toml", "board_lf", "b_lf"),
         ("drawing_c.toml", "board_lf", "c_lf"))


class Scratch(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.addCleanup(self._tmp.cleanup)

    def board(self, name):
        dst = self.tmp / f"{name}.kicad_pcb"
        shutil.copyfile(FX / f"{name}.kicad_pcb", dst)
        return dst


class TestGolden(Scratch):
    def test_output_is_byte_identical_to_golden(self):
        for toml, board, gold in CASES:
            with self.subTest(gold):
                pcb = self.board(board)
                changed, summary = drawing.edit_file(FX / toml, pcb)
                self.assertTrue(changed)
                self.assertEqual(pcb.read_bytes(), (FX / f"{gold}.golden.kicad_pcb").read_bytes())
                self.assertIn("removed", summary)

    def test_rerun_changes_nothing(self):
        for toml, board, gold in CASES:
            with self.subTest(gold):
                pcb = self.board(board)
                drawing.edit_file(FX / toml, pcb)
                first = pcb.read_bytes()
                mtime = pcb.stat().st_mtime_ns
                changed, _ = drawing.edit_file(FX / toml, pcb)
                self.assertFalse(changed)
                self.assertEqual(pcb.read_bytes(), first)
                self.assertEqual(pcb.stat().st_mtime_ns, mtime)      # not even rewritten

    def test_line_endings_kept(self):
        crlf = (FX / "a_crlf.golden.kicad_pcb").read_bytes()
        lf = (FX / "b_lf.golden.kicad_pcb").read_bytes()
        self.assertEqual(crlf.count(b"\n"), crlf.count(b"\r\n"))
        self.assertNotIn(b"\r", lf)
        self.assertEqual((FX / "board_crlf.kicad_pcb").read_bytes().count(b"\n"),
                         (FX / "board_crlf.kicad_pcb").read_bytes().count(b"\r\n"))

    def test_edit_text_returns_text_in_the_same_endings(self):
        data = drawing.load_data(FX / "drawing_c.toml")
        for board in ("board_crlf", "board_lf"):
            raw = (FX / f"{board}.kicad_pcb").read_bytes().decode("utf-8")
            new, _ = drawing.edit_text(data, raw)
            self.assertEqual("\r\n" in new, "\r\n" in raw)
            self.assertEqual(new.count("\n"), new.count("\r\n") if "\r\n" in raw else new.count("\n"))


class TestStackupLegendPrimary(Scratch):
    def edited(self, **extra):
        data = drawing.load_data(FX / "drawing_a.toml")
        for it in data["sheet1"]:
            if it.get("type") == "stackup":
                it.update(extra)
        raw = (FX / "board_crlf.kicad_pcb").read_bytes().decode("utf-8")
        return drawing.edit_text(data, raw)[0]

    def test_legend_primary_adds_its_labels(self):
        plain = self.edited()
        up = self.edited(legend_primary={"labels": ["PRIMARY INK", "WHITE"]})
        self.assertNotIn("PRIMARY INK", plain)
        self.assertIn("PRIMARY INK", up)
        self.assertIn("WHITE", up)
        self.assertIn("LEGEND INK", up)                  # the secondary legend is still drawn


class TestFailures(Scratch):
    def run_expecting_error(self, toml_text, board="board_lf"):
        toml = self.tmp / "bad.toml"
        toml.write_text(toml_text, encoding="utf-8")
        pcb = self.board(board)
        before = pcb.read_bytes()
        with self.assertRaises(FabError) as cm:
            drawing.edit_file(toml, pcb)
        self.assertEqual(pcb.read_bytes(), before)
        return str(cm.exception)

    def test_failed_check_names_the_expression(self):
        msg = self.run_expecting_error('checks = ["1 + 1 == 3"]\n')
        self.assertIn("check failed: 1 + 1 == 3", msg)

    def test_bad_expression(self):
        msg = self.run_expecting_error('[geometry]\nX = "nope + 1"\n')
        self.assertIn("nope", msg)

    def test_unknown_item_type(self):
        msg = self.run_expecting_error('[[sheet1]]\ntype = "banana"\n')
        self.assertIn("banana", msg)

    def test_bad_paper(self):
        self.assertIn("paper", self.run_expecting_error('[page]\npaper = "Z"\n'))

    def test_toml_parse_error(self):
        self.assertIn("bad.toml", self.run_expecting_error("this is = = not toml\n"))

    def test_checks_inside_geometry(self):
        self.assertIn("checks", self.run_expecting_error('[geometry]\nchecks = ["True"]\n'))

    def test_no_outline(self):
        pcb = self.tmp / "empty.kicad_pcb"
        text = (FX / "board_lf.kicad_pcb").read_bytes().decode("utf-8")
        pcb.write_text(text.replace('(layer "Edge.Cuts")', '(layer "Eco2.User")'), encoding="utf-8", newline="")
        before = pcb.read_bytes()
        with self.assertRaises(FabError):
            drawing.edit_file(FX / "drawing_c.toml", pcb)
        self.assertEqual(pcb.read_bytes(), before)

    def test_unknown_footprint(self):
        self.assertIn("ZZ9", self.run_expecting_error('[geometry]\nX = "fp(\'ZZ9\')"\n'))

    def test_notes_overflowing_to_sheet2_without_a_notes_item(self):
        toml = FX / "drawing_overflow_bad.toml"
        pcb = self.board("board_lf")
        before = pcb.read_bytes()
        with self.assertRaises(FabError) as cm:
            drawing.edit_file(toml, pcb)
        self.assertIn("sheet 2", str(cm.exception))
        self.assertEqual(pcb.read_bytes(), before)


class TestHooks(Scratch):
    def test_group_off_needs_a_spec_table(self):
        # without [spec] nothing is switched off, and `group` is ignored
        plain = drawing.load_data(FX / "drawing_c.toml")
        grouped = dict(plain, sheet1=[dict(it, group="marking") for it in plain["sheet1"]])
        raw = (FX / "board_lf.kicad_pcb").read_bytes().decode("utf-8")
        self.assertEqual(drawing.edit_text(plain, raw), drawing.edit_text(grouped, raw))

    def test_spec_table_without_board_path_is_an_error(self):
        data = dict(drawing.load_data(FX / "drawing_c.toml"), spec={"preset": "x"})
        raw = (FX / "board_lf.kicad_pcb").read_bytes().decode("utf-8")
        with self.assertRaises(FabError):
            drawing.edit_text(data, raw)

    def test_spec_hooks_with_a_stub(self):
        """[spec] fills notes.text and switches element groups (and sheet 2) off."""
        import types
        calls = {}
        stub = types.ModuleType("fabspec.spec")
        stub.load_library = lambda board_dir: calls.update(dir=board_dir) or "lib"
        stub.board_facts = lambda pcb: {"pcb": pcb}
        stub.resolve = lambda lib, tbl, facts, groups=None: ("spec", tbl)
        stub.item_groups = lambda d: {}
        stub.note_numbers = lambda s: {}
        stub.board_words = lambda s, facts: {}
        stub.render_notes = lambda s: "1.|SPEC NOTE ONE.\n2.|SPEC NOTE TWO."
        stub.elements_off = lambda s: {"marking", "sheet2"}
        import fabspec
        from fabspec import spec as real          # put the real module back afterwards: others hold it
        sys.modules["fabspec.spec"] = stub
        fabspec.spec = stub
        self.addCleanup(lambda: (sys.modules.__setitem__("fabspec.spec", real), setattr(fabspec, "spec", real)))
        data = drawing.load_data(FX / "drawing_b.toml")
        data["spec"] = {"preset": "p"}
        data["sheet1"] = [dict(it, group="marking") if it["type"] == "hdim" else it for it in data["sheet1"]]
        pcb = self.board("board_lf")
        raw = pcb.read_bytes().decode("utf-8")
        new, _ = drawing.edit_text(data, raw, pcb)
        self.assertEqual(calls["dir"], pcb.parent)
        self.assertIn("SPEC NOTE ONE.", new)
        self.assertNotIn("QUICK BROWN FOX", new)                 # [notes].text was replaced
        self.assertNotIn("SECONDARY SIDE, SEEN FROM THE PRIMARY SIDE", new)     # sheet 2 is off
        # the hdim (group "marking") is gone: fewer items than without the spec table
        plain, _ = drawing.edit_text(drawing.load_data(FX / "drawing_b.toml"), raw)
        self.assertLess(len(new), len(plain))
        self.assertTrue(data["notes"]["text"].startswith("1.|NOTE 1."))       # the input dict is untouched


class TestDimLabel(unittest.TestCase):
    """label_dx / label_dy move a vdim / hdim label from its default; an empty label writes no text."""

    def texts(self, kind, label="L", **kw):
        draw = drawing.Draw(drawing.Out(432.0, dict(drawing.STYLE)))
        if kind == "v":
            draw.vdim(1, 10, 20, 40, 30, label, **kw)
        else:
            draw.hdim(1, 20, 40, 10, 30, label, **kw)
        return [m for m in re.findall(r'\(gr_text "(.*?)"\s+\(at ([-\d.]+) ([-\d.]+)', "".join(draw.o.items))]

    def test_vdim_offset(self):
        (_, x, y), = [t for t in self.texts("v")]
        self.assertEqual((float(x), float(y)), (28.4, 30.0))
        (_, x, y), = self.texts("v", label_dx=-1.516)
        self.assertEqual((float(x), float(y)), (28.4 - 1.516, 30.0))
        (_, x, y), = self.texts("v", label_dy=2)
        self.assertEqual((float(x), float(y)), (28.4, 32.0))

    def test_hdim_offset(self):
        (_, x, y), = self.texts("h")
        self.assertEqual((float(x), float(y)), (30.0, 28.2))
        (_, x, y), = self.texts("h", label_dx=-1.516)
        self.assertEqual((float(x), float(y)), (30.0 - 1.516, 28.2))
        (_, x, y), = self.texts("h", label_dy=2)
        self.assertEqual((float(x), float(y)), (30.0, 30.2))

    def test_offset_moves_only_the_label(self):
        for kind in "vh":
            a, b = (drawing.Draw(drawing.Out(432.0, dict(drawing.STYLE))) for _ in "ab")
            for d, kw in ((a, {}), (b, dict(label_dx=3, label_dy=-2))):
                (d.vdim(1, 10, 20, 40, 30, "L", **kw) if kind == "v" else d.hdim(1, 20, 40, 10, 30, "L", **kw))
            strip = lambda d: [i for i in d.o.items if "gr_text" not in i]
            self.assertEqual(strip(a), strip(b))

    def test_empty_label_writes_no_text(self):
        self.assertEqual(self.texts("v", label=""), [])
        self.assertEqual(self.texts("h", label=""), [])

    def test_toml_item_to_label(self):
        class Data:                               # the evaluator render_item needs, with one name
            ns = {"K": 2.0}
            ev = drawing.Data.ev
            num = drawing.Data.num
            fmt = drawing.Data.fmt
            pt = drawing.Data.pt
        def label(**kw):
            draw = drawing.Draw(drawing.Out(432.0, dict(drawing.STYLE)))
            it = dict(type="vdim", x_feat=10, y0=20, y1=40, x_line=30, label="L", **kw)
            drawing.render_item(draw, Data(), None, 1, it)
            (_, x, y), = re.findall(r'\(gr_text "(.*?)"\s+\(at ([-\d.]+) ([-\d.]+)', "".join(draw.o.items))
            return float(x), float(y)
        self.assertEqual(label(), (28.4, 30.0))
        self.assertEqual(label(label_dx=-1.5), (26.9, 30.0))
        self.assertEqual(label(label_dx="-K * 0.75", label_dy="K"), (26.9, 32.0))


class TestShim(Scratch):
    def run_shim(self, *args):
        return subprocess.run([sys.executable, "-I", str(SHIM), *map(str, args)], capture_output=True, text=True)

    def test_help(self):
        r = self.run_shim("-h")
        self.assertEqual(r.returncode, 0)
        self.assertIn("Usage:", r.stdout)
        self.assertEqual(self.run_shim("--help").stdout, r.stdout)

    def test_edit_matches_golden_and_prints_the_old_message(self):
        pcb = self.board("board_crlf")
        r = self.run_shim(FX / "drawing_a.toml", pcb)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(pcb.read_bytes(), (FX / "a_crlf.golden.kicad_pcb").read_bytes())
        self.assertEqual(r.stdout.strip(), f"fab-drawing-edit: {pcb}: removed 14 drawing items, wrote 162; "
                         "notes: 41 lines on sheet 1 (+ 45 in its other columns), 0 on sheet 2")

    def test_error_exits_1_with_prefix(self):
        toml = self.tmp / "bad.toml"
        toml.write_text('checks = ["False"]\n', encoding="utf-8")
        pcb = self.board("board_lf")
        r = self.run_shim(toml, pcb)
        self.assertEqual(r.returncode, 1)
        self.assertEqual(r.stderr.strip(), "fab-drawing-edit: check failed: False")

    def test_wrong_args_exit_1(self):
        self.assertEqual(self.run_shim().returncode, 1)


if __name__ == "__main__":
    unittest.main()
