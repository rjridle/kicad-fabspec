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

    def res(self, table):
        return spec.resolve(self.lib, table, self.facts, strict=False, groups=GROUPS)

    def element(self, table, eid, on):
        return spec.element_change(self.lib, table, self.facts, eid, on, GROUPS)

    def note(self, table, nid, want):
        return spec.note_change(self.lib, table, self.facts, nid, want, GROUPS)

    def test_the_pairs_are_data_in_the_library(self):
        pairs = {e["id"]: e["notes"] for e in self.lib.elements if e["notes"]}
        self.assertEqual(pairs["datums"], ["datum_frame"])
        self.assertEqual(set(pairs["fcf"]), {"datum_basic", "datum_basic_pos"})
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
        self.assertFalse(self.res(t).note_on["datum_basic"])            # the frames' note, with fcf below datums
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
        t, _ = self.note(t, "datum_basic", True)                        # fcf, below datums
        s = self.res(t)
        self.assertEqual(s.elements_off, set())
        self.assertTrue(s.note_on["datum_basic"])
        self.assertTrue(s.note_on["datum_frame"])
        self.assertEqual(s.out_of_step, [])

    def test_an_alternative_note_that_does_not_apply_is_not_part_of_the_pair(self):
        # basic_tol_notes = all: datum_basic applies, datum_basic_pos does not
        t, _ = self.element(spec.copy_table({}), "fcf", False)
        self.assertNotIn("datum_basic_pos", t["notes"]["on"] + t["notes"]["off"])
        self.assertEqual(self.res(t).out_of_step, [])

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

    def test_the_dropped_dim_units_setting_is_ignored_and_the_data_note_keeps_its_last_sentence(self):
        s = self.res({"values": {"dim_units": "in_only"}})
        self.assertTrue(any("'dim_units' is not an option" in w for w in s.warnings), s.warnings)
        data = next(n.text for n in s.notes if n.id == "data")
        self.assertTrue(data.endswith("METRIC DIMENSIONS [MM] ARE SHOWN FOR REFERENCE ONLY."), data)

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
