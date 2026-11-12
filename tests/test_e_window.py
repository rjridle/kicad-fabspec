"""test_e_window.py -- tests for the FabSpec window's logic that sits outside wx

The outputs rules (the zip forces the fab PDF, Gerbers and schematic on), the window mode (no
drawing file yet, just drafted, normal), the reasons Generate is blocked and the PDFs the
Open PDF menu offers.  The window itself
is checked by tests/gui_smoke.py (KiCad's Python).

Usage:
  python3 -m unittest tests.test_e_window       (from the plugin tree root, PYTHONPATH=.)
  tests/run.sh                                  (runs every test file by discovery)

Outputs:
  unittest's report; nothing is written.

Library: imported by tests/run.sh (unittest discovery)
"""
import tempfile
import unittest
from pathlib import Path

from fabtools import spec


class TestOutputs(unittest.TestCase):
    def test_the_zip_forces_its_inputs_on(self):
        out, forced = spec.output_rules(["zip"])
        self.assertEqual(out, ["fab_pdf", "gerbers", "schematic", "zip"])
        self.assertEqual(forced, {"fab_pdf", "gerbers", "schematic"})

    def test_without_the_zip_nothing_is_forced_and_the_order_is_the_standard_one(self):
        out, forced = spec.output_rules(["assembly", "gerbers"])
        self.assertEqual(out, ["gerbers", "assembly"])
        self.assertEqual(forced, set())

    def test_unknown_names_are_dropped_and_none_ticked_makes_nothing(self):
        self.assertEqual(spec.output_rules(["nonsense"]), ([], set()))
        self.assertEqual(spec.output_rules([]), ([], set()))

    def test_all_five_stay_all_five(self):
        self.assertEqual(spec.output_rules(list(spec.OUTPUTS))[0], list(spec.OUTPUTS))


class TestMode(unittest.TestCase):
    def test_no_drawing_file_and_a_draft_to_make_is_draft_mode(self):
        self.assertEqual(spec.window_mode(False, True), "draft")

    def test_an_existing_file_or_no_way_to_draft_is_normal(self):
        self.assertEqual(spec.window_mode(True, True), "normal")
        self.assertEqual(spec.window_mode(True, False), "normal")
        self.assertEqual(spec.window_mode(False, False), "normal")      # the file is made on Save

    def test_after_the_draft_the_window_says_what_is_left(self):
        self.assertEqual(spec.window_mode(True, True, drafted=True), "drafted")


class TestBlocked(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.lib = spec.load_library(Path(self._tmp.name))

    def tearDown(self):
        self._tmp.cleanup()

    def test_each_reason_in_turn(self):
        s = spec.resolve(self.lib, {}, {}, strict=False)
        self.assertEqual(spec.generate_blocked(s, ["fab_pdf"], "normal"), "")
        self.assertEqual(spec.generate_blocked(s, ["fab_pdf"], "drafted"), "")
        self.assertIn("draft", spec.generate_blocked(s, ["fab_pdf"], "draft"))
        self.assertIn("at least one", spec.generate_blocked(s, [], "normal"))
        bad = spec.resolve(self.lib, {}, {}, strict=False)
        bad.conflicts.append(spec.Conflict(("x",), "it clashes", "change it", "requires"))
        self.assertIn("contradicts", spec.generate_blocked(bad, ["fab_pdf"], "normal"))


class TestOpenPdf(unittest.TestCase):
    def test_only_the_pdfs_that_exist_are_listed_in_the_menu_order(self):
        with tempfile.TemporaryDirectory() as tmp:
            pcb = Path(tmp) / "BRD.kicad_pcb"
            self.assertEqual(spec.output_pdfs(pcb), [])
            fab = Path(tmp) / "fabrication"
            fab.mkdir()
            for n in ("BRD.pdf", "BRD_FAB_DRAWING.pdf", "BRD_other.pdf"):
                (fab / n).write_bytes(b"%PDF")
            self.assertEqual(spec.output_pdfs(pcb), [("Fab drawing", fab / "BRD_FAB_DRAWING.pdf"),
                                                     ("Schematic", fab / "BRD.pdf")])
            (fab / "BRD_ASSEMBLY.pdf").write_bytes(b"%PDF")
            self.assertEqual([l for l, _ in spec.output_pdfs(pcb)], ["Fab drawing", "Assembly drawing", "Schematic"])


if __name__ == "__main__":
    unittest.main()
