"""test_r_note_dependencies.py -- the Notes page shows which notes depend on others (issue #89)

Runs without KiCad or wx: fabspec.gui is imported with a stand-in wx (as tests/test_n_move_stackup_button.py
does) and its plain functions and `_note_order` are called on the real library and the draft's drawing.
Covers: a note with a parent shows under it whatever its group, and no heading is left empty; the hover
lines ("Goes with", "Shown while", "Unticking this also switches off"); the drill table's citation locks
Drilling and names the table.

Usage:
  python3 -m unittest tests.test_r_note_dependencies      (from the plugin tree root, PYTHONPATH=.)
  tests/run.sh                                            (runs every test file by discovery)

Outputs:
  unittest's report; writes no file.

Library: imported by tests/run.sh (unittest discovery)
"""
import sys
import tempfile
import tomllib
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from fabspec import draft, spec
from tests import boardfill
from tests.test_n_move_stackup_button import stand_in_wx

PCB = Path(__file__).resolve().parent / "fixtures" / "b" / "rect" / "rect.kicad_pcb"
VIAS = ["vias_open", "vias_protected", "vias_mask", "via_fill", "via_fill_general", "via_cap", "via_cap_general"]


class NoteDependencies(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import fabspec
        had = "gui" in vars(fabspec)
        patch = mock.patch.dict(sys.modules, {"wx": stand_in_wx()})
        patch.start()
        sys.modules.pop("fabspec.gui", None)
        from fabspec import gui
        cls.gui = gui

        def undo():
            patch.stop()
            sys.modules.pop("fabspec.gui", None)
            if not had and "gui" in vars(fabspec):
                delattr(fabspec, "gui")
        cls.addClassCleanup(undo)
        tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        cls.lib = spec.load_library(Path(tmp.name))
        with boardfill.patch():
            text = draft.draft(PCB, "nasa-gsfc-class3a-space", "2026-01-02", lambda s: None)
            cls.facts = boardfill.filled(spec.board_facts(PCB))
        cls.data = tomllib.loads(text)

    def resolve(self, notes_off=()):
        table = {k: v for k, v in self.data["spec"].items()}
        notes = dict(table.get("notes", {}))
        notes["off"] = list(notes_off)
        table["notes"] = notes
        return spec.resolve(self.lib, table, self.facts, strict=False, groups=spec.item_groups(self.data))

    def order(self):
        me = SimpleNamespace(lib=self.lib, table={"notes": {"custom": []}})
        return self.gui.SpecDialog._note_order(me)

    def test_the_via_notes_sit_under_drilling_and_no_heading_is_left_empty(self):
        rows = self.order()
        level = {nid: lv for _, nid, lv in rows if nid}
        at = [nid for _, nid, _ in rows if nid]
        for v in VIAS:
            self.assertEqual(level[v], 1, v)
            self.assertEqual(self.lib._note[v]["parent"], "drill")
        self.assertEqual(level["drill"], 0)
        i = at.index("drill")
        self.assertTrue(set(VIAS) <= set(at[i + 1:i + 1 + 12]), at[i:i + 12])
        headings = [h for h, nid, _ in rows if h]
        stand_alone_vias = [n for n in self.lib.notes if n["group"] == "vias" and not n["parent"]]
        self.assertEqual("Vias" in headings, bool(stand_alone_vias), headings)
        for k, (h, nid, lv) in enumerate(rows[:-1]):
            if h:
                self.assertIsNone(rows[k + 1][0], headings)

    def test_every_note_is_listed_once(self):
        ids = [nid for _, nid, _ in self.order() if nid]
        self.assertEqual(sorted(ids), sorted(n["id"] for n in self.lib.notes))

    def test_hover_lines_of_a_child_note(self):
        s = self.resolve()
        lines = self.gui.note_hover(s, "vias_open", self.gui.TAB_TITLES, [])
        self.assertTrue(lines[0].startswith("Goes with: note 'Drilling'"), lines)
        self.assertTrue(any(ln.startswith("Shown while: ") for ln in lines), lines)

    def test_unticking_drilling_lists_the_via_notes_that_are_on(self):
        s = self.resolve()
        gone = self.gui.goes_off_with(s, "drill")
        self.assertTrue(gone)
        self.assertTrue(all(s.note_on.get(n) for n in gone), gone)
        self.assertTrue(set(gone) & set(VIAS), gone)
        line = self.gui.note_hover(s, "drill", self.gui.TAB_TITLES, gone)[-1]
        self.assertTrue(line.startswith("Unticking this also switches off: "), line)

    def test_a_note_with_nothing_to_report_has_no_hover_lines(self):
        s = self.resolve()
        plain = next(n["id"] for n in self.lib.notes
                     if not n["parent"] and not n.get("elements") and n["id"] not in self.lib._when
                     and not any(o["parent"] == n["parent"] and o["order"] == n["order"] and o["id"] != n["id"]
                                 for o in self.lib.notes))
        self.assertEqual(self.gui.note_hover(s, plain, self.gui.TAB_TITLES, []), [])

    def test_the_drill_table_locks_drilling_and_names_itself(self):
        s = self.resolve()
        cites = self.gui.drawing_cites(s, self.data)
        self.assertTrue(any("drill" in ids for ids, _, _ in cites), cites)
        why = self.gui.cite_lock(s, "drill", cites)
        self.assertTrue(why.startswith("Locked: the Drill table cites it (row "), why)
        self.assertEqual(self.gui.cite_lock(s, "no_such_note", cites), "")

    def test_no_lock_while_another_cited_note_stays_on(self):
        s = self.resolve()
        cites = [(("a", "b"), "Drill table", "V")]
        s.note_on = {"a": True, "b": True}
        s.lib = SimpleNamespace(notes=[])
        self.assertEqual(self.gui.cite_lock(s, "a", cites), "")
        s.note_on = {"a": True}
        self.assertTrue(self.gui.cite_lock(s, "a", cites).startswith("Locked: the Drill table cites it"))

    def test_an_element_switched_off_cites_nothing(self):
        s = self.resolve()
        group = next(it["group"] for it in self.data["sheet1"] if it.get("type") == "table" and
                     any("drill" in str(r) for r in it.get("rows", [])))
        s.elements_off = [group]
        self.assertEqual(self.gui.cite_lock(s, "drill", self.gui.drawing_cites(s, self.data)), "")


if __name__ == "__main__":
    unittest.main()
