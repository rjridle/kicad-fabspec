"""test_f_pairs.py -- a drawing element and the note that belongs to it switch together

Finding 5 of the 2026-11-12 review: elements.toml `notes = [...]` pairs an element (Datum feature
symbols) with its note (Datums A, B and C); switching either in the window switches both.  A drawing
file that has a pair out of step is not rewritten when it is read: resolve warns naming both, and
the next change of either one saves them in step.  Uses the real library.

Usage:
  tests/run.sh -k test_f_pairs
  python3 -m unittest tests.test_f_pairs          # from the repo root

Outputs:
  unittest's report on stderr; exit status 0 when every test passes.  Writes only to
  temporary directories.

Library: imported by tests/run.sh (unittest discovery)
"""
import tempfile
import unittest
from pathlib import Path

from fabspec import FabError
from fabspec import spec
from tests import boardfill

FX = Path(__file__).resolve().parent / "fixtures" / "e"
GROUPS = {g: {1} for g in ("datums", "fcf", "drill_table", "hole_tags", "stackup", "notes", "view_titles")}
GROUPS["ddt"] = {1, 2}


class Pairs(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.lib = spec.load_library(Path(self._tmp.name))
        self.facts = boardfill.filled(spec.board_facts(FX / "board.kicad_pcb"))

    @staticmethod
    def text(s, nid):
        return next(n.text for n in s.notes if n.id == nid)

    def res(self, table):
        return spec.resolve(self.lib, table, self.facts, strict=False, groups=GROUPS)

    def element(self, table, eid, on):
        return spec.element_change(self.lib, table, self.facts, eid, on, GROUPS)

    def note(self, table, nid, want):
        return spec.note_change(self.lib, table, self.facts, nid, want, GROUPS)

    def test_the_pairs_are_data_in_the_library(self):
        pairs = {e["id"]: e["notes"] for e in self.lib.elements if e["notes"]}
        self.assertEqual(pairs["datums"], ["datum_frame", "datum_basic"])
        self.assertNotIn("fcf", pairs)                                  # the frames pair no note
        self.assertEqual(set(pairs["drill_table"]), {"datum_holes_table", "datum_holes_note"})
        self.assertEqual(pairs["ddt"], ["data"])
        self.assertEqual(self.lib.pair_el["datum_frame"], "datums")

    def test_a_pair_names_a_real_note_and_a_note_has_one_element(self):
        els = [dict(e) for e in self.lib.elements]
        els[0] = dict(els[0], notes=["no_such_note"])
        with self.assertRaisesRegex(FabError, "no_such_note"):
            spec.Library(self.lib.options, self.lib.notes, self.lib.presets, "", els)
        els = [dict(e) for e in self.lib.elements]
        els[0] = dict(els[0], notes=["datum_frame"])
        with self.assertRaisesRegex(FabError, "datum_frame.*one element"):
            spec.Library(self.lib.options, self.lib.notes, self.lib.presets, "", els)

    def test_the_default_drawing_is_in_step(self):
        s = self.res(spec.copy_table({}))
        self.assertEqual(s.out_of_step, [])
        self.assertTrue(s.note_on["datum_frame"])

    def test_switching_the_element_off_and_on_switches_its_note(self):
        t, msgs = self.element(spec.copy_table({}), "datums", False)
        s = self.res(t)
        self.assertFalse(s.note_on["datum_frame"])
        self.assertIn("datums", s.elements_off)
        self.assertEqual(s.out_of_step, [])
        self.assertTrue(any("Datums A, B and C" in m and "off" in m for m in msgs), msgs)
        t, msgs = self.element(t, "datums", True)
        s = self.res(t)
        self.assertTrue(s.note_on["datum_frame"])
        self.assertEqual(s.out_of_step, [])
        self.assertEqual(t["notes"]["off"], [])          # back to the default: nothing recorded

    def test_the_child_element_and_its_note_go_with_the_parent(self):
        t, _ = self.element(spec.copy_table({}), "datums", False)
        self.assertFalse(self.res(t).note_on["datum_basic"])            # the basic-dimensions note goes with datums
        t, _ = self.element(t, "datums", True)
        s = self.res(t)
        self.assertTrue(s.note_on["datum_basic"])
        self.assertEqual(s.out_of_step, [])

    def test_switching_the_note_off_and_on_switches_its_element(self):
        t, msgs = self.note(spec.copy_table({}), "datum_frame", False)
        s = self.res(t)
        self.assertIn("datums", s.elements_off)
        self.assertFalse(s.note_on["datum_frame"])
        self.assertEqual(s.out_of_step, [])
        self.assertTrue(any("Datum feature symbols" in m for m in msgs), msgs)
        t, _ = self.note(t, "datum_frame", True)
        s = self.res(t)
        self.assertNotIn("datums", s.elements_off)
        self.assertTrue(s.note_on["datum_frame"])
        self.assertEqual(s.out_of_step, [])

    def test_ticking_a_note_whose_element_and_parent_element_are_off_switches_both_on(self):
        t, _ = self.element(spec.copy_table({}), "datums", False)
        t, _ = self.note(t, "datum_basic", True)                        # a datums note
        s = self.res(t)
        self.assertEqual(s.elements_off, set())
        self.assertTrue(s.note_on["datum_basic"])
        self.assertTrue(s.note_on["datum_frame"])
        self.assertEqual(s.out_of_step, [])

    def test_the_basic_dimensions_note_does_not_depend_on_the_frames(self):
        t, _ = self.element(spec.copy_table({}), "fcf", False)
        s = self.res(t)
        self.assertTrue(s.note_on["datum_basic"])
        self.assertNotIn("FEATURE CONTROL FRAMES", self.text(s, "datum_basic"))
        self.assertEqual(s.out_of_step, [])
        self.assertEqual(s.conflicts, [])
        t, _ = self.element(t, "fcf", True)
        s = self.res(t)
        self.assertTrue(s.note_on["datum_basic"])
        self.assertNotIn("FEATURE CONTROL FRAMES", self.text(s, "datum_basic"))
        t, _ = self.element(t, "datums", False)                         # datums off takes fcf and the note off
        s = self.res(t)
        self.assertFalse(s.note_on["datum_basic"])

    def test_the_dropped_basic_tol_notes_setting_is_ignored_with_a_warning(self):
        self.assertNotIn("basic_tol_notes", [o["id"] for o in self.lib.options])
        self.assertNotIn("datum_basic_pos", [n["id"] for n in self.lib.notes])
        s = self.res({"values": {"basic_tol_notes": "position"}})
        self.assertTrue(any("'basic_tol_notes' is not an option" in w for w in s.warnings), s.warnings)
        self.assertTrue(s.note_on["datum_basic"])

    def test_the_position_note_names_the_gerber_files_with_the_design_data_table_on_and_off(self):
        t, _ = self.element(spec.copy_table({}), "ddt", False)
        for table, ddt in ((spec.copy_table({}), "on"), (t, "off")):
            s = self.res(table)
            self.assertEqual(("ddt" in s.elements_off), ddt == "off")
            self.assertTrue(s.note_on["datum_position"], ddt)
            self.assertIn("TRUE PROFILE DEFINED BY THE GERBER FILES", next(n.text for n in s.notes if n.id == "datum_position"), ddt)

    def test_the_drill_table_and_its_note_and_the_design_data_table_and_its_note(self):
        for eid, nid in (("drill_table", "datum_holes_table"), ("ddt", "data")):
            t, _ = self.element(spec.copy_table({}), eid, False)
            s = self.res(t)
            self.assertFalse(s.note_on[nid], nid)
            t, _ = self.note(t, nid, True)
            s = self.res(t)
            self.assertTrue(s.note_on[nid], nid)
            self.assertNotIn(eid, s.elements_off)

    def test_sheet_2_can_be_switched_off_and_on_while_sheet_2_has_items(self):
        s = self.res(spec.copy_table({}))                               # GROUPS: the Design Data Table is on sheets 1 and 2
        self.assertIn("sheet2", s.drawn)
        self.assertIsNone(spec.element_missing(s, "sheet2"))
        self.assertEqual(spec.element_lock(s, "sheet2"), "")
        t, _ = self.element(spec.copy_table({}), "sheet2", False)
        s = self.res(t)
        self.assertNotIn("sheet2", s.drawn)
        self.assertEqual(spec.element_lock(s, "sheet2"), "")            # off: it can be switched on again
        t, _ = self.element(t, "sheet2", True)
        self.assertNotIn("sheet2", self.res(t).elements_off)

    def test_sheet_2_with_no_items_keeps_the_not_drawn_lock(self):
        groups = {g: {1} for g in GROUPS}
        s = spec.resolve(self.lib, spec.copy_table({}), self.facts, strict=False, groups=groups)
        self.assertNotIn("sheet2", s.drawn)
        self.assertEqual(spec.element_missing(s, "sheet2"), "sheet2")
        self.assertTrue(spec.element_lock(s, "sheet2").startswith("Not drawn:"))

    def test_the_datum_note_says_b_and_c_are_toleranced_relative_to_the_datums_before_them(self):
        end = "DATUM FEATURE B IS TOLERANCED RELATIVE TO DATUM A ONLY, AND DATUM FEATURE C RELATIVE TO DATUMS A, B ONLY."
        custom = {"values": {"datum_bc": "DATUM B IS THE TBD SLOT."}}
        for table in ({}, custom):
            s = self.res(spec.copy_table(table))
            text = next(n.text for n in s.notes if n.id == "datum_frame")
            self.assertTrue(text.endswith(end), text)
            self.assertEqual(text.count(end), 1)
        self.assertIn("DATUM B IS THE TBD SLOT. " + end, text)

    def test_a_pair_out_of_step_in_a_file_warns_naming_both_and_is_not_rewritten(self):
        table = spec.copy_table({"elements": {"off": ["datums"]}, "notes": {"on": ["datum_frame"]}})
        before = spec.copy_table(table)
        s = self.res(table)
        self.assertEqual([e for e, _ in s.out_of_step], ["datums"])
        warn = [w for w in s.warnings if "go together" in w]
        self.assertEqual(len(warn), 1)
        self.assertIn("Datum feature symbols", warn[0])
        self.assertIn("Datums A, B and C", warn[0])
        self.assertEqual(table, before)                                  # resolving never edits the table

    def test_the_element_on_and_the_note_off_in_a_file_warns_too(self):
        s = self.res(spec.copy_table({"notes": {"off": ["datum_frame"]}}))
        self.assertEqual([e for e, _ in s.out_of_step], ["datums"])

    def test_the_element_off_with_only_one_of_its_two_notes_on_warns(self):
        s = self.res(spec.copy_table({"elements": {"off": ["datums"]}, "notes": {"on": ["datum_basic"]}}))
        self.assertEqual([e for e, _ in s.out_of_step], ["datums"])

    def test_a_change_of_either_saves_the_pair_in_step(self):
        stale = spec.copy_table({"elements": {"off": ["datums"]}, "notes": {"on": ["datum_frame"]}})
        for t in (self.element(stale, "datums", True)[0], self.note(stale, "datum_frame", False)[0]):
            self.assertEqual(self.res(t).out_of_step, [])

    def test_a_paired_note_does_not_lock_its_element_and_an_unpaired_one_still_does(self):
        t = spec.copy_table({"notes": {"on": ["datum_frame"]}})
        s = self.res(t)
        self.assertEqual(spec.element_lock(s, "datums"), "")
        t, _ = self.element(spec.copy_table({}), "datums", False)
        s = self.res(t)
        self.assertEqual(spec.note_lock(s, "datum_frame"), "")           # ticking it switches the element on


if __name__ == "__main__":
    unittest.main()
