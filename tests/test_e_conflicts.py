"""test_e_conflicts.py -- unit tests of the spec model's locks, conflicts and board-first values

Covers locks and preset switches, custom values, board-first values, conflicts, note numbers
in drawing items and the newer board facts.  Uses the small library in tests/fixtures/e/lib.
The tests on real boards need a folder of boards: set FABSPEC_TEST_BOARDS to it (they are
skipped without), and they only ever read scratch copies.

Usage:
  tests/run.sh -k test_e_conflicts
  FABSPEC_TEST_BOARDS=BOARDS_DIR tests/run.sh -k test_e_conflicts

Outputs:
  unittest's report on stderr; exit status 0 when every test passes or skips.  Writes only
  to temporary directories.

Library: imported by tests/run.sh (unittest discovery)
"""
import os
import shutil
import tempfile
import tomllib
import unittest
from pathlib import Path

from fabspec import FabError, drawing, spec
from tests import boardfill

HERE = Path(__file__).resolve().parent
FX = HERE / "fixtures" / "e"
LIB = FX / "lib"
BOARDS = os.environ.get("FABSPEC_TEST_BOARDS", "")


class Base(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.addCleanup(self._tmp.cleanup)
        self.lib = spec.load_library(self.tmp, builtin=LIB)

    def res(self, table, facts=None, groups=None):
        return spec.resolve(self.lib, table, facts or {}, strict=False, groups=groups)

    def kinds(self, table, facts=None, groups=None):
        return sorted(c.kind for c in self.res(table, facts, groups).conflicts)


class TestLocksAndPresetSwitch(Base):
    TABLE = {
        "preset": "space", "locked": ["marking_ink"],
        "values": {"marking_ink": "BLUE", "outgassing": True, "qual_class": "3"},
        "custom": {}, "overrides": ["base_material"],
        "notes": {"on": ["coupons"], "off": ["thickness"],
                  "edits": {"finish": "MY FINISH."},
                  "custom": [{"after": "finish", "label": "", "text": "MINE."}]},
        "elements": {"off": ["marking"]}, "outputs": ["gerbers"],
    }

    def test_a_locked_key_survives_and_the_rest_reverts(self):
        t = spec.set_preset(self.lib, self.TABLE, {}, "plain")
        self.assertEqual(t["preset"], "plain")
        self.assertEqual(t["locked"], ["marking_ink"])
        self.assertEqual(t["values"], {"marking_ink": "BLUE"})
        self.assertEqual(self.res(t).values["marking_ink"], "BLUE")

    def test_overrides_and_hand_note_toggles_drop(self):
        t = spec.set_preset(self.lib, self.TABLE, {}, "plain")
        self.assertEqual(t["overrides"], [])
        self.assertEqual((t["notes"]["on"], t["notes"]["off"]), ([], []))

    def test_edits_custom_notes_elements_and_outputs_stay(self):
        t = spec.set_preset(self.lib, self.TABLE, {}, "plain")
        self.assertEqual(t["notes"]["edits"], {"finish": "MY FINISH."})
        self.assertEqual(t["notes"]["custom"], self.TABLE["notes"]["custom"])
        self.assertEqual(t["elements"], {"off": ["marking"]})
        self.assertEqual(t["outputs"], ["gerbers"])

    def test_the_input_table_is_not_changed(self):
        before = tomllib.loads(spec.emit_spec(self.TABLE))
        spec.set_preset(self.lib, self.TABLE, {}, "plain")
        self.assertEqual(tomllib.loads(spec.emit_spec(self.TABLE)), before)

    def test_a_lock_on_a_board_value_is_dropped(self):
        facts = {"copper_finish": "ENIG"}
        t = dict(self.TABLE, locked=["marking_ink", "finish"])
        self.assertEqual(spec.set_preset(self.lib, t, facts, "plain")["locked"], ["marking_ink"])

    def test_set_lock_writes_the_current_value(self):
        t = spec.set_lock(self.lib, {"preset": "space"}, {}, "finish", True)
        self.assertEqual((t["locked"], t["values"]), (["finish"], {"finish": "enig"}))
        t = spec.set_preset(self.lib, t, {}, "plain")
        self.assertEqual(self.res(t).values["finish"], "enig")
        t = spec.set_lock(self.lib, t, {}, "finish", False)
        self.assertEqual(t["locked"], [])

    def test_the_switch_report_lists_what_reverts(self):
        r = spec.preset_switch(self.lib, self.TABLE, {}, "plain")
        self.assertEqual([x[0] for x in r["reverts"]], ["NASA low outgassing"])
        self.assertEqual([x[0] for x in r["kept"]], ["Marking ink"])
        self.assertEqual(r["overrides"], ["Base material"])
        self.assertEqual(len(r["notes"]), 2)

    def test_a_kept_value_the_new_preset_requires_otherwise_is_a_clash(self):
        t = {"preset": "plain", "locked": ["base_material"], "values": {"base_material": "fr4"}}
        r = spec.preset_switch(self.lib, t, {}, "space")
        self.assertIn("required", [c.kind for c in r["clashes"]])


class TestCustomValues(Base):
    def test_a_custom_choice_is_resolved_and_printed(self):
        t = {"values": {"finish": "custom"}, "custom": {"finish": "GOLD OVER NICKEL"}}
        s = self.res(t)
        self.assertEqual((s.values["finish"], s.custom["finish"], s.shown("finish")),
                         ("custom", "GOLD OVER NICKEL", "GOLD OVER NICKEL"))
        self.assertIn("PLATED WITH GOLD OVER NICKEL.", spec.render_notes(s))

    def test_a_choice_that_forbids_custom_refuses_it(self):
        with self.assertRaises(FabError):
            spec.resolve(self.lib, {"values": {"base_material": "custom"},
                                    "custom": {"base_material": "X"}}, {})

    def test_suggest_and_custom_flags_are_kept(self):
        self.assertEqual(self.lib.option("colour")["suggest"], ["green", "black"])
        self.assertIs(self.lib.option("cert_no")["custom"], False)

    def test_a_custom_value_round_trips_and_the_rest_of_the_file_is_untouched(self):
        before = '# keep\n[title_block]\ntitle = "A"\n\n[spec]\npreset = "plain"\n\n[[sheet1]]\ntype = "circle"\n'
        p = self.tmp / "d.toml"
        p.write_bytes(before.encode())
        t = {"preset": "plain", "locked": ["finish"],
             "values": {"finish": "custom"}, "custom": {"finish": 'GOLD "X" \\ Ø'}}
        spec.write_spec(p, t)
        after = p.read_bytes().decode()
        self.assertEqual(tomllib.loads(after)["spec"], t)
        self.assertTrue(after.startswith('# keep\n[title_block]\ntitle = "A"\n\n[spec]\n'))
        self.assertTrue(after.endswith('\n[[sheet1]]\ntype = "circle"\n'))
        self.assertEqual(self.res(tomllib.loads(after)["spec"]).custom["finish"], 'GOLD "X" \\ Ø')


class TestBoardFirst(Base):
    def test_the_board_beats_a_value_and_says_where_it_is_set(self):
        s = self.res({"values": {"thickness": 0.1}}, {"thickness_in": 0.062})
        self.assertEqual((s.values["thickness"], s.source["thickness"]), (0.062, "board"))
        self.assertIn("thickness", s.board_hint)
        self.assertTrue(any("thickness" in w.lower() for w in s.warnings), s.warnings)

    def test_an_unstated_fact_is_unset_and_a_value_does_not_fill_it(self):
        s = self.res({"values": {"colour": "black"}}, {"mask_colour": None})
        self.assertEqual(s.source["colour"], "unset")
        self.assertEqual(s.values["colour"], "green", "the default stands in; the value is ignored")
        self.assertIn("colour", s.unset)
        self.assertTrue(any("'black' in the drawing file is ignored" in w for w in s.warnings), s.warnings)

    def test_an_unknown_board_text_becomes_custom_upper_case(self):
        s = self.res({}, {"copper_finish": "Electrolytic gold + ENIG"})
        self.assertEqual((s.values["finish"], s.custom["finish"]), ("custom", "ELECTROLYTIC GOLD + ENIG"))


class TestConflicts(Base):
    GROUPS = {"datums": {1}, "outline": {1}}

    def setUp(self):
        super().setUp()
        self.enterContext(boardfill.patch())

    def test_requires(self):
        self.assertEqual(self.kinds({"values": {"base_material": "fr4", "laminate_sheet": "41"}}), ["requires"])

    def test_required(self):
        t = {"preset": "space", "locked": ["qual_class"], "values": {"qual_class": "2"}}
        self.assertEqual(self.kinds(t), ["required"])

    def test_note_when(self):
        self.assertEqual(self.kinds({"notes": {"on": ["outgassing"]}}), ["note_when"])

    def test_alternatives(self):
        t = {"values": {"thick_tol": True}, "notes": {"on": ["thickness"]}}
        self.assertIn("alternatives", self.kinds(t))

    def test_elements(self):
        t = {"notes": {"on": ["datum_note"]}, "elements": {"off": ["datums"]}}
        self.assertEqual(self.kinds(t, groups=self.GROUPS), ["elements"])
        self.assertEqual(self.kinds({"notes": {"on": ["datum_note"]}}, groups=self.GROUPS), [])

    def test_note_ref(self):
        t = {"preset": "space", "notes": {"off": ["thickness"]}}
        self.assertEqual(self.kinds(t), ["note_ref"])

    def test_strict_resolve_raises_and_lists_them(self):
        t = {"notes": {"on": ["outgassing", "datum_note"]}, "elements": {"off": ["datums"]}}
        with self.assertRaises(FabError) as cm:
            spec.resolve(self.lib, t, {}, groups=self.GROUPS)
        msg = str(cm.exception)
        self.assertIn("contradicts itself", msg)
        self.assertIn("OUTGASSING", msg)
        self.assertIn("DATUMS ARE AS SHOWN", msg)

    def test_every_conflict_says_what_fixes_it(self):
        t = {"notes": {"on": ["outgassing", "datum_note"]}, "elements": {"off": ["datums"]},
             "values": {"base_material": "fr4", "laminate_sheet": "41"}}
        for c in self.res(t, groups=self.GROUPS).conflicts:
            self.assertTrue(c.message and c.fix and c.kind, c)

    def test_the_cli_refuses_a_contradicting_spec(self):
        # a requires conflict built from whichever choice of the built-in library has a `requires`
        board = self.tmp / "b" / "b.kicad_pcb"
        board.parent.mkdir()
        shutil.copy(FX / "board.kicad_pcb", board)
        boardfill.fill_file(board)
        lib = spec.load_library(board.parent)
        facts = spec.board_facts(board)
        table = None
        for opt in lib.options:
            for ch in opt.get("choice", []):
                for drv, want in (ch.get("requires") or {}).items():
                    want = want if isinstance(want, list) else [want]
                    other = [c["value"] for c in lib.option(drv).get("choice", []) if c["value"] not in want]
                    if other and drv not in spec.board_sourced(lib, facts) and opt["id"] not in spec.board_sourced(lib, facts):
                        cand = {"values": {drv: other[0], opt["id"]: ch["value"]}}
                        if "requires" in [c.kind for c in spec.resolve(lib, cand, facts, strict=False).conflicts]:
                            table = cand
                            break
                if table:
                    break
            if table:
                break
        if table is None:
            self.skipTest("the built-in library has no choice with a requires")
        toml = self.tmp / "b" / "fab_drawing.toml"
        toml.write_text('[title_block]\ntitle = "T"\n\n[page]\npaper = "B"\n\n[[sheet1]]\ntype = "notes"\n\n'
                        + spec.emit_spec(table), encoding="utf-8")
        before = board.read_bytes()
        with self.assertRaises(FabError) as cm:         # what the bin/ shim turns into exit 1
            drawing.edit_file(toml, board)
        self.assertIn("contradicts itself", str(cm.exception))
        self.assertEqual(board.read_bytes(), before)


class TestElementsAndLocks(Base):
    def test_the_drawn_set(self):
        g = {"outline": {1}, "marking": {1}, "datums": {1}, "fcf": {1}, "sheet2": {2}}
        self.assertEqual(spec.elements_drawn(self.lib, set(), g), {"outline", "marking", "datums", "fcf", "sheet2"})
        self.assertEqual(spec.elements_drawn(self.lib, {"datums"}, g), {"outline", "marking", "sheet2"})
        self.assertNotIn("sheet2", spec.elements_drawn(self.lib, {"sheet2"}, g))

    def test_children_follow_the_parent_and_the_tree_is_ordered(self):
        s = self.res({"elements": {"off": ["datums"]}})
        self.assertEqual(spec.elements_off(s), {"datums", "fcf"})
        ids = [e["id"] for e in spec.element_tree(self.lib, ["outline", "stray"])]
        self.assertEqual(ids, ["outline", "marking", "datums", "fcf", "sheet2", "stray"])

    def test_a_shown_note_pins_its_element(self):
        s = self.res({"notes": {"on": ["datum_note"]}}, groups={"datums": {1}})
        self.assertIn("refers to it", spec.element_lock(s, "datums"))
        self.assertEqual(spec.element_lock(self.res({}, groups={"datums": {1}}), "datums"), "")

    def test_a_child_cannot_come_on_under_an_off_parent(self):
        s = self.res({"elements": {"off": ["datums"]}})
        self.assertIn("first", spec.element_lock(s, "fcf"))

    def test_note_locks_say_why(self):
        s = self.res({"preset": "space"})
        self.assertIn("refers to it", spec.note_lock(s, "thickness"))        # class3 cites it
        self.assertIn("Shown when", spec.note_lock(self.res({}), "thickness_toleranced"))
        s = self.res({"values": {"thick_tol": True}})
        self.assertIn("Shown when", spec.note_lock(s, "thickness"))
        s = self.res({"elements": {"off": ["datums"]}}, groups={"datums": {1}})
        self.assertIn("Drawing elements", spec.note_lock(s, "datum_note"))

    def test_a_choice_that_needs_another_value_is_filtered(self):
        opts = {o["value"]: o for o in spec.choice_options(self.lib, {}, {}, "laminate_sheet")}
        self.assertTrue(opts["21"]["ok"])
        self.assertFalse(opts["41"]["ok"])
        self.assertIn("Base material", opts["41"]["reason"])

    def test_changing_a_driver_moves_what_depends_on_it(self):
        t, msgs = spec.change_value(self.lib, {"values": {"laminate_sheet": "21"}}, {}, "base_material", "polyimide")
        self.assertEqual(self.res(t).values["laminate_sheet"], "41")
        self.assertTrue(any("Laminate slash sheet" in m for m in msgs), msgs)

    def test_a_dependent_that_cannot_move_blocks_the_change(self):
        t = {"locked": ["laminate_sheet"], "values": {"laminate_sheet": "21"}}
        with self.assertRaises(spec.NotOffered):
            spec.change_value(self.lib, t, {}, "base_material", "polyimide")


class TestNoteNumbersInItems(Base):
    def setUp(self):
        super().setUp()
        self.enterContext(boardfill.patch())

    def test_note_numbers_map_ids_to_printed_numbers(self):
        n = spec.note_numbers(self.res({"preset": "plain"}))
        self.assertEqual((n["qualification"], n["material"], n["finish"]), ("1", "2", "4"))
        n = spec.note_numbers(self.res({"preset": "plain", "notes": {"off": ["material"]}}))
        self.assertEqual(n["finish"], "3")
        self.assertNotIn("material", n)

    def test_a_citation_in_an_item_follows_renumbering_and_a_literal_is_reported(self):
        # drawing.py loads the built-in library, so pick the notes from it at run time
        board = self.tmp / "b" / "b.kicad_pcb"
        board.parent.mkdir()
        shutil.copy(HERE / "fixtures" / "a" / "board_lf.kicad_pcb", board)
        raw = board.read_bytes().decode()
        lib = spec.load_library(board.parent)
        facts = spec.board_facts(board)
        found = None
        for pid in lib.presets:
            base = spec.resolve(lib, {"preset": pid}, facts, strict=False)
            if base.conflicts:
                continue
            nums = spec.note_numbers(base)
            tops = [n["id"] for n in lib.notes if n["id"] in nums and not n["parent"]]
            for first in tops[:-1]:
                t = {"preset": pid, "notes": {"off": [first]}}
                alt = spec.resolve(lib, t, facts, strict=False)
                last = tops[-1]
                if not alt.conflicts and last in spec.note_numbers(alt) and \
                        spec.note_numbers(alt)[last] != nums[last]:
                    found = (pid, first, last, nums[last], spec.note_numbers(alt)[last])
                    break
            if found:
                break
        if not found:
            self.skipTest("no preset of the built-in library renumbers cleanly")
        pid, first, last, n_before, n_after = found
        item = ('[title_block]\ntitle = "T"\n[page]\npaper = "B"\n'
                f'[[sheet1]]\ntype = "text"\ns = "SEE NOTE {{note[\'{last}\']}}"\nat = [10, 10]\n'
                '[[sheet1]]\ntype = "text"\ns = "ALSO NOTE 4"\nat = [10, 20]\n')
        for el in sorted({e for n in lib.notes for e in n.get("elements", [])}):     # items for what notes rely on
            item += f'[[sheet1]]\ntype = "text"\ns = "X"\nat = [10, 30]\ngroup = "{el}"\n'
        for off, want in (([], n_before), ([first], n_after)):
            data = tomllib.loads(item + spec.emit_spec({"preset": pid, "notes": {"off": off}}))
            text, msg = drawing.edit_text(data, raw, board)
            self.assertIn(f"SEE NOTE {want}", text)
            self.assertIn("warning", msg)
            self.assertIn("ALSO NOTE 4", msg)
        # without [spec] nothing is reported
        plain = tomllib.loads(item.replace("{note['%s']}" % last, "9"))
        self.assertNotIn("warning", drawing.edit_text(plain, raw)[1])


    def test_stackup_labels_follow_renumbering_and_literals_in_tables_and_stackups_are_reported(self):
        board = self.tmp / "b" / "b.kicad_pcb"
        board.parent.mkdir()
        shutil.copy(HERE / "fixtures" / "a" / "board_lf.kicad_pcb", board)
        raw = board.read_bytes().decode()
        lib = spec.load_library(board.parent)
        pid = next(p for p in lib.presets if not spec.resolve(lib, {"preset": p}, spec.board_facts(board),
                                                              strict=False).conflicts)
        nums = spec.note_numbers(spec.resolve(lib, {"preset": pid}, spec.board_facts(board), strict=False))
        nid = next(iter(nums))
        items = ('[title_block]\ntitle = "T"\n[page]\npaper = "B"\n'
                 '[[sheet1]]\ntype = "stackup"\nat = [60, 60]\ntitle = "STACK"\n'
                 'layers = [{ h = 3.0, fill = "solid", labels = ["LAYERLAB NOTE {note[\'%s\']}"] },'
                 ' { h = 3.0, fill = "hatch", labels = ["LAYERLIT NOTE 9"] }]\n'
                 'legend = { labels = ["LEGLIT NOTE 7"] }\n'
                 'thickness = { from = 0, to = 2, label = "THKLIT NOTE 6" }\n'
                 'datum = { at = 0, letter = "A", label = "DATLIT NOTE 5" }\n'
                 '[[sheet1]]\ntype = "table"\nat = [10, 120]\ntitle = "TBL"\ncols = [["COLHEAD NOTE 3", 30], ["B", 30]]\n'
                 'rows = [["ROWLIT NOTE 8", "x"]]\nfooter = "FOOTLIT NOTE 4"\n') % nid
        for el in sorted({e for n in lib.notes for e in n.get("elements", [])}):
            items += f'[[sheet1]]\ntype = "text"\ns = "X"\nat = [10, 30]\ngroup = "{el}"\n'
        data = tomllib.loads(items + spec.emit_spec({"preset": pid}))
        text, msg = drawing.edit_text(data, raw, board)
        self.assertTrue(f"LAYERLAB NOTE {nums[nid]}" in text, "a stack-up label is not numbered")   # goes through F
        refs = drawing.literal_note_refs(data)
        for lit in ("LAYERLIT NOTE 9", "LEGLIT NOTE 7", "THKLIT NOTE 6", "DATLIT NOTE 5",
                    "COLHEAD NOTE 3", "ROWLIT NOTE 8", "FOOTLIT NOTE 4"):
            self.assertIn(lit, refs)
            self.assertIn(lit, msg)
        self.assertFalse(any(r.startswith("LAYERLAB") for r in refs))        # a citation is not a literal


class TestAddendum3(Base):
    def test_a_run_of_whole_numbers_is_shortened(self):
        opt = {"type": "number", "label": "Copper layers", "id": "layers"}
        self.assertEqual(spec._names(opt, list(range(3, 33))), "3 to 32")
        self.assertEqual(spec._names(opt, [1, 2]), "1 or 2")
        self.assertEqual(spec._names(opt, [1, 3, 4, 5, 9]), "1 or 3 to 5 or 9")

    def test_a_hex_colour_counts_as_unset(self):
        self.assertIsNone(spec._stated("#2B6E3A"))
        self.assertIsNone(spec._stated("#2b6e3a80"))
        self.assertEqual(spec._stated("Green"), "Green")

    def test_mm_prints_the_mm_fact_for_a_board_thickness(self):
        lib = spec.load_library(self.tmp, builtin=LIB)
        opt = {"id": "thickness", "label": "T", "tab": "materials", "type": "number", "default": 0.062,
               "from_board": "thickness_in"}
        unit = {"id": "thickness_unit", "label": "U", "tab": "materials", "type": "choice", "default": "in",
                "choice": [{"value": "in", "text": '"'}, {"value": "mm", "text": " MM"}]}
        lib = spec.Library(list(lib.options) + [opt, unit], list(lib.notes), dict(lib.presets), "")
        facts = {"thickness": 1.6, "thickness_in": 0.063}
        self.assertEqual(spec.resolve(lib, {}, facts, strict=False).values["thickness"], 0.063)
        t = {"values": {"thickness_unit": "mm"}}
        self.assertEqual(spec.resolve(lib, t, facts, strict=False).values["thickness"], 1.6)


class TestRound4(Base):
    """Notes whose element is not drawn, the element cascade, and options no note uses."""

    def setUp(self):
        super().setUp()
        self.lib.note("datum_note")["default"] = True          # on by default, needs the datums element

    def test_a_default_note_whose_element_is_not_drawn_is_off_not_a_conflict(self):
        s = self.res({}, groups={"outline": {1}})
        self.assertEqual(s.conflicts, [])
        self.assertFalse(s.note_on["datum_note"])
        self.assertEqual(s.auto_off, {"datum_note": ["datums"]})
        self.assertIn("Not drawn", spec.note_lock(s, "datum_note"))

    def test_only_a_note_ticked_by_hand_is_a_conflict(self):
        self.lib.note("datum_note")["default"] = False
        self.assertEqual(self.kinds({"notes": {"on": ["datum_note"]}}, groups={"outline": {1}}), ["elements"])
        self.assertEqual(self.kinds({}, groups={"outline": {1}}), [])

    def test_switching_an_element_off_takes_the_default_notes_with_it(self):
        g = {"datums": {1}}
        s = self.res({}, groups=g)
        self.assertTrue(s.note_on["datum_note"])
        self.assertEqual(spec.element_lock(s, "datums"), "")
        t, msgs = spec.element_change(self.lib, {}, {}, "datums", False, g)
        self.assertEqual(t["elements"]["off"], ["datums"])
        self.assertTrue(msgs and "datum_note" not in msgs[0])
        self.assertIn(spec.note_title(self.lib, "datum_note"), msgs[0])
        self.assertEqual(self.res(t, groups=g).conflicts, [])
        t2, back = spec.element_change(self.lib, t, {}, "datums", True, g)
        self.assertTrue(self.res(t2, groups=g).note_on["datum_note"])
        self.assertIn("on again", back[0])

    def test_a_note_ticked_by_hand_still_blocks_its_element(self):
        self.lib.note("datum_note")["default"] = False
        g = {"datums": {1}}
        s = self.res({"notes": {"on": ["datum_note"]}}, groups=g)
        self.assertIn("refers to it", spec.element_lock(s, "datums"))

    def test_an_option_no_shown_note_prints_is_unused_and_keeps_its_value(self):
        t = {"values": {"cert_no": "AB-12"}}
        s = self.res(t)
        self.assertIn("cert_no", s.unused)
        self.assertEqual(s.values["cert_no"], "AB-12")             # the value is not dropped
        self.assertNotIn("marking_ink", s.unused)                   # the coupon note prints it
        self.assertNotIn("thick_tol", s.unused)                     # a `when` reads it

    def test_the_tg_is_unused_with_a_slash_sheet_and_used_without(self):
        lib = spec.load_library(self.tmp)                           # the built-in library
        t = {"values": {"laminate_tg": 170}}
        with_sheet = spec.resolve(lib, dict(t, values={"laminate_tg": 170, "laminate_sheet": "41"}), {},
                                  strict=False)
        self.assertIn("laminate_tg", with_sheet.unused)
        self.assertTrue(with_sheet.unused["laminate_tg"].startswith("Used only when"))
        self.assertEqual(with_sheet.values["laminate_tg"], 170)
        none = spec.resolve(lib, {"values": {"laminate_tg": 170, "laminate_sheet": "none"}}, {}, strict=False)
        self.assertNotIn("laminate_tg", none.unused)
        self.assertNotIn("laminate_sheet", none.unused)

    def test_the_options_the_stackup_prints_are_used_even_with_every_note_off(self):
        lib = spec.load_library(self.tmp)                           # the built-in library
        off = {"notes": {"off": [n["id"] for n in lib.notes]}}
        s = spec.resolve(lib, off, {}, strict=False)
        self.assertFalse(any(s.note_on.values()))
        for oid in ("mask_colour", "finish", "legend_colour"):
            self.assertIn(oid, s.values)
            self.assertNotIn(oid, s.unused)
        self.assertTrue(s.unused)                                   # the others are still reported

    def test_a_choice_in_a_condition_is_quoted_so_it_cannot_run_into_the_sentence(self):
        lib = spec.load_library(self.tmp)                           # the built-in library
        said = spec.describe_when(lib, "material_general")
        self.assertRegex(said, r'is "[^"]+"')


class TestRealBoards(unittest.TestCase):
    """Scratch copies of real boards (needs FABSPEC_TEST_BOARDS)."""

    def setUp(self):
        if not BOARDS or not Path(BOARDS).is_dir():
            self.skipTest("set FABSPEC_TEST_BOARDS to a folder of boards")
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name)

    def scratch(self, glob, fill=True):
        """A scratch copy of a board from FABSPEC_TEST_BOARDS; `fill` patches the COPY's stackup to state what Board Setup
        leaves unset (finish, mask and legend colour); the refusal test asks for the copy as it is."""
        hits = sorted(h for h in Path(BOARDS).glob(glob) if (h / "fabrication" / "fab_drawing.toml").exists())
        if not hits:
            self.skipTest(f"no board matching {glob}")
        dst = self.tmp / hits[0].name
        dst.mkdir()
        pcb = next(hits[0].glob("*.kicad_pcb"))
        shutil.copy(pcb, dst / pcb.name)
        toml = hits[0] / "fabrication" / "fab_drawing.toml"
        if toml.exists():
            shutil.copy(toml, dst / "fab_drawing.toml")
        if fill:
            boardfill.fill_file(dst / pcb.name)
        return dst / pcb.name, dst / "fab_drawing.toml"

    def test_a_board_with_no_spec_opens_without_conflicts(self):
        pcb, toml = self.scratch("*LANGMUIR*")
        data = tomllib.loads(toml.read_text(encoding="utf-8"))
        s = spec.resolve(spec.load_library(pcb.parent), data.get("spec") or {}, spec.board_facts(pcb),
                         strict=False, groups=spec.item_groups(data))
        self.assertEqual(s.conflicts, [])
        self.assertTrue(s.auto_off)

    def test_the_board_wins_over_a_value(self):
        pcb, toml = self.scratch("*SQ*")
        data = tomllib.loads(toml.read_text(encoding="utf-8"))
        lib = spec.load_library(pcb.parent)
        facts = spec.board_facts(pcb)
        data["spec"]["values"]["thickness"] = 0.2
        s = spec.resolve(lib, data["spec"], facts, strict=False)
        self.assertEqual(s.source["thickness"], "board")
        self.assertAlmostEqual(s.values["thickness"], facts["thickness_in"], places=3)

    def test_a_board_without_mask_colour_is_unset_and_refused(self):
        for glob in ("*SQ*", "*SPH*"):
            pcb, toml = self.scratch(glob, fill=False)
            lib = spec.load_library(pcb.parent)
            data = tomllib.loads(toml.read_text(encoding="utf-8"))
            facts = boardfill.raw(pcb)
            self.assertIsNone(facts["mask_colour"])
            s = spec.resolve(lib, data["spec"], facts, strict=False)
            self.assertEqual(s.source["mask_colour"], "unset")
            self.assertIn("mask_colour", s.unset)
            with self.assertRaises(FabError) as cm:
                spec.resolve(lib, data["spec"], facts)
            self.assertIn("Solder mask color", str(cm.exception))
            with self.assertRaises(FabError):                  # Generate's drawing step reads the same saved board
                drawing.edit_file(toml, pcb)

    def test_the_same_copy_with_its_stackup_filled_in_is_not_refused(self):
        for glob in ("*SQ*", "*SPH*"):
            pcb, toml = self.scratch(glob)
            data = tomllib.loads(toml.read_text(encoding="utf-8"))
            s = spec.resolve(spec.load_library(pcb.parent), data["spec"], spec.board_facts(pcb))
            self.assertEqual((s.source["mask_colour"], s.source["legend_colour"], s.source["finish"]),
                             ("board", "board", "board"))

    def test_a_finish_the_library_lacks_becomes_custom(self):
        pcb, _ = self.scratch("*LANGMUIR*")
        lib = spec.load_library(pcb.parent)
        s = spec.resolve(lib, {}, spec.board_facts(pcb), strict=False)
        self.assertEqual((s.values["finish"], s.source["finish"]), ("custom", "board"))
        self.assertEqual(s.custom["finish"], "ELECTROLYTIC GOLD (SENSOR/GUARD) + ENIG")

    def test_the_note_hook_does_not_change_the_board(self):
        """`{note['id']}` resolves to the number the spec prints: the drawing is the same bytes as
        from the same toml with those numbers typed in as literals, and edit_file still runs."""
        import re
        for glob in ("*SQ*", "*SPH*"):
            pcb, toml = self.scratch(glob)
            raw = pcb.read_bytes().decode("utf-8")
            data = drawing.load_data(toml)
            data.get("spec", {}).pop("elements", None)
            _, _, numbers = drawing.apply_spec(data, pcb)
            hits = []

            def literal(m):
                hits.append(m.group(1))
                return str(numbers[m.group(1)])

            text = re.sub(r"\{note\[['\"](\w+)['\"]\]\}", literal, toml.read_text(encoding="utf-8"))
            self.assertTrue(hits, f"{glob}: the toml cites no note, so the test would prove nothing")
            self.assertNotIn("{note[", text)
            literal_data = tomllib.loads(text)
            literal_data.get("spec", {}).pop("elements", None)
            with_hook, _ = drawing.edit_text(data, raw, pcb)
            typed_in, _ = drawing.edit_text(literal_data, raw, pcb)
            self.assertEqual(with_hook, typed_in)
            drawing.edit_file(toml, pcb)


class TestNewBoardFacts(Base):
    def facts(self, edit=lambda t: t):
        p = self.tmp / "b.kicad_pcb"
        p.write_text(edit((FX / "board.kicad_pcb").read_text(encoding="utf-8")), encoding="utf-8", newline="")
        return spec.board_facts(p)

    def test_defaults_on_the_plain_fixture(self):
        f = self.facts()
        self.assertEqual((f["impedance_controlled"], f["edge_plating"], f["castellated_pads"]), (False, False, False))
        self.assertEqual((f["edge_connector"], f["blind_buried_vias"], f["micro_vias"]), (None, 0, 0))
        self.assertEqual((f["mask_colour"], f["legend_colour"], f["ipc_type"]), (None, None, "3"))

    def test_stackup_flags_and_colours(self):
        def edit(t):
            t = t.replace("(dielectric_constraints no)",
                          "(dielectric_constraints yes)\n\t\t\t(edge_connector bevelled)\n\t\t\t(edge_plating yes)")
            return t.replace('(type "Top Silk Screen")', '(type "Top Silk Screen")\n\t\t\t\t(color "White")')
        f = self.facts(edit)
        self.assertEqual((f["impedance_controlled"], f["edge_plating"], f["edge_connector"]), (True, True, "bevelled"))
        self.assertEqual(f["legend_colour"], "White")
        self.assertIsNone(f["legend_colour_bottom"])

    def test_via_counts_castellated_pads_and_ipc_type(self):
        def edit(t):
            return t.replace("\t(footprint", '\t(via blind\n\t\t(at 1 1)\n\t)\n\t(via micro\n\t\t(at 2 2)\n\t)\n'
                             '\t(via\n\t\t(at 3 3)\n\t)\n\t(footprint', 1).replace(
                '(layers "F.Cu" "F.Mask")', '(layers "F.Cu" "F.Mask")\n\t\t(pad "1" smd rect (property pad_prop_castellated))')
        f = self.facts(edit)
        self.assertEqual((f["blind_buried_vias"], f["micro_vias"], f["castellated_pads"]), (1, 1, True))
        self.assertEqual(f["ipc_type"], "4")

    def test_ipc_type_by_layer_count(self):
        p = self.tmp / "b.kicad_pcb"
        for layers, want in (('(0 "F.Cu" signal)', "1"), ('(0 "F.Cu" signal) (2 "B.Cu" signal)', "2")):
            p.write_text(f'(kicad_pcb (version 1) (general (thickness 1.6)) (layers {layers}))', encoding="utf-8")
            self.assertEqual(spec.board_facts(p)["ipc_type"], want)
        p.write_text("(kicad_pcb (version 1) (general (thickness 1.6)) (layers))", encoding="utf-8")
        self.assertIsNone(spec.board_facts(p)["ipc_type"])

    def test_every_fact_has_a_source_text(self):
        f = self.facts()
        for key in f:
            if key not in ("stackup", "copper_thickness"):
                self.assertIn(key, spec.FACT_SOURCES, key)


if __name__ == "__main__":
    unittest.main()
