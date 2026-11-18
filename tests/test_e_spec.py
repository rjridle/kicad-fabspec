"""test_e_spec.py -- unit tests of fabspec/spec.py: resolution, notes, the safe `when`, write_spec

Covers resolution of options and presets, the note catalogue, the safe `when` language,
write_spec (every other byte of the toml kept) and board_facts.  Uses the small library in
tests/fixtures/e/lib, not the real one (TestFollows uses the real one: `follows` is its finish
specification's).

Usage:
  tests/run.sh -k test_e_spec
  python3 -m unittest tests.test_e_spec          # from the repo root

Outputs:
  unittest's report on stderr; exit status 0 when every test passes.  Writes only to
  temporary directories.

Library: imported by tests/run.sh (unittest discovery)
"""
import shutil
import tempfile
import tomllib
import unittest
from pathlib import Path

from fabspec import FabError
from fabspec import spec
from tests import boardfill

FX = Path(__file__).resolve().parent / "fixtures" / "e"
LIB = FX / "lib"


class Base(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.addCleanup(self._tmp.cleanup)
        self.lib = spec.load_library(self.tmp, builtin=LIB)
        self.facts = boardfill.filled(spec.board_facts(FX / "board.kicad_pcb"))   # the fixture leaves two colours unset

    def res(self, table=None, facts=None, strict=True):
        """`facts`: None = the fixture board's; {} = none (library only); else those laid over the board's."""
        use = self.facts if facts is None else ({**self.facts, **facts} if facts else {})
        return spec.resolve(self.lib, table or {}, use, strict=strict)

    def lines(self, table=None, facts=None):
        return spec.render_notes(self.res(table, facts)).splitlines()


class TestResolution(Base):
    def test_default_when_nothing_else(self):
        s = self.res({}, facts={})
        self.assertEqual(s.values["finish"], "hasl_snpb")
        self.assertEqual(s.source["finish"], "default")
        self.assertEqual(s.values["thickness"], 0.062)

    def test_board_beats_default(self):
        s = self.res({})
        self.assertEqual((s.values["finish"], s.source["finish"]), ("hasl_snpb", "board"))
        self.assertEqual((s.values["base_material"], s.source["base_material"]), ("polyimide", "board"))
        self.assertAlmostEqual(s.values["thickness"], 0.062, places=4)
        # an unrecognised board finish becomes a custom value (upper-cased), still from the board
        s = self.res({}, facts={"copper_finish": "Gold Leaf"})
        self.assertEqual((s.values["finish"], s.source["finish"], s.custom["finish"]),
                         ("custom", "board", "GOLD LEAF"))
        # an option with custom = false falls back to the default and says so
        s = self.res({}, facts={"material": "Unobtainium"}, strict=False)
        self.assertEqual((s.source["base_material"], s.unset), ("unset", ["base_material"]))
        self.assertTrue(any("Unobtainium" in w for w in s.warnings))
        # a fact KiCad leaves unstated does not count: the option is unset (nothing else fills it)
        with self.assertRaises(FabError):
            self.res({}, facts={"copper_finish": "None", "mask_colour": "Not specified"})
        s = self.res({}, facts={"copper_finish": "None", "mask_colour": "Not specified"}, strict=False)
        self.assertEqual((s.source["finish"], s.source["colour"]), ("unset", "unset"))

    def test_sets_beat_board_and_default(self):
        s = self.res({"values": {"qual_class": "3A"}})
        self.assertEqual((s.values["outgassing"], s.source["outgassing"]), (True, "sets"))

    def test_preset_beats_sets_and_values_beat_preset(self):
        t = {"preset": "space", "values": {"outgassing": False}}
        s = self.res(t, facts={})
        self.assertEqual(s.values["qual_class"], "3A")
        self.assertEqual((s.values["outgassing"], s.source["outgassing"]), (False, "values"))
        self.assertEqual(s.source["finish"], "preset")
        s = self.res({"preset": "space", "values": {"finish": "hasl_snpb"}}, facts={})
        self.assertEqual((s.values["finish"], s.source["finish"]), ("hasl_snpb", "values"))

    def test_sets_do_not_override_explicit_values(self):
        s = self.res({"values": {"qual_class": "3A", "outgassing": False}})
        self.assertFalse(s.values["outgassing"])

    def test_required_value_ignored_without_override(self):
        t = {"preset": "space", "values": {"base_material": "fr4"}}
        s = self.res(t, facts={})
        self.assertEqual(s.values["base_material"], "polyimide")
        self.assertEqual(s.required, {"qual_class", "base_material"})
        self.assertEqual(s.overridden, set())
        self.assertTrue(any("requires it" in w for w in s.warnings), s.warnings)
        self.assertEqual(s.override_lines(), [])

    def test_required_value_used_with_override(self):
        t = {"preset": "space", "overrides": ["base_material"],
             "values": {"base_material": "fr4", "laminate_sheet": "21"}}
        s = self.res(t, facts={})
        self.assertEqual((s.values["base_material"], s.source["base_material"]), ("fr4", "values"))
        self.assertEqual(s.overridden, {"base_material"})
        self.assertEqual(s.override_lines(),
                         ["spec override: Base material = FR-4 (preset space requires POLYIMIDE)"])
        self.assertEqual(s.warnings, [])

    def test_override_of_unlocked_key_is_reported(self):
        s = self.res({"preset": "space", "overrides": ["finish"]})
        self.assertTrue(any("does not require" in w for w in s.warnings), s.warnings)

    def test_bad_values_raise(self):
        with self.assertRaises(FabError):
            self.res({"values": {"finish": "gold"}}, facts={})
        with self.assertRaises(FabError):
            self.res({"values": {"thickness": "thick"}}, facts={})
        with self.assertRaises(FabError):
            self.res({"preset": "nope"})

    def test_unknown_value_key_warns(self):
        s = self.res({"values": {"nope": 1}})
        self.assertTrue(any("'nope'" in w for w in s.warnings))

    def test_outputs_and_elements(self):
        s = self.res({"outputs": ["gerbers", "zip"], "elements": {"off": ["marking", "sheet2"]}})
        self.assertEqual(s.outputs, ["gerbers", "zip"])
        self.assertEqual(spec.elements_off(s), {"marking", "sheet2"})
        s = self.res({})
        self.assertEqual(s.outputs, list(spec.OUTPUTS))
        self.assertEqual(spec.elements_off(s), set())


class TestNotes(Base):
    def test_numbering_and_placeholders(self):
        got = self.lines({"preset": "plain"}, facts={})
        self.assertEqual(got, [
            "1.|BOARD IN ACCORDANCE WITH CLASS 2.",
            "2.|MATERIAL SPECIFICATION:",
            "a.|FR-4 CORE.",
            "b.|FR-4 PREPREG.",
            "3.|FINISHED THICKNESS 0.062{dblquote}.",
            "4.|ALL EXPOSED COPPER PLATED WITH TIN/LEAD (63/37). {unknown} {slash}",
            "4.1.|SECOND SUB-NOTE OF 4.",
            "5.|COUPONS: WHITE INK.",
        ])

    def test_when_and_options_and_preset(self):
        got = self.lines({"preset": "space"}, facts={})
        text = "\n".join(got)
        self.assertIn("CLASS 3/A", text)
        self.assertIn("OUTGASSING", text)                       # when: outgassing (set by 3A)
        self.assertIn("CLASS 3 ONLY", text)                     # when: qual_class in (...)
        self.assertNotIn("COUPONS", text)                       # preset notes_off
        self.assertIn("ENIG GOLD", text)                        # finish enig: notes_on
        s = self.res({"preset": "space"}, facts={})
        self.assertTrue(s.note_auto["enig_thickness"])

    def test_option_notes_off(self):
        s = self.res({"values": {"via_type": "tented"}}, facts={})
        self.assertFalse(s.note_on["coupons"])

    def test_manual_off_on_and_renumber(self):
        # "CLASS 3 ONLY" refers to {note:thickness}: switching thickness off alone is an error
        with self.assertRaises(FabError) as cm:
            self.lines({"preset": "space", "notes": {"off": ["thickness"]}}, facts={})
        self.assertIn("CLASS 3 ONLY", str(cm.exception))
        self.assertIn("refers to note 'FINISHED THICKNESS", str(cm.exception))
        t = {"preset": "space", "notes": {"off": ["thickness", "class3"]}}
        got = self.lines(t, facts={})
        self.assertTrue(got[4].startswith("3.|ALL EXPOSED COPPER"), got)     # finish was 4, now 3
        self.assertIn("SEE NOTE 3", "\n".join(got))                         # {note:finish} follows
        # on: switch on a note the preset turned off
        got = self.lines({"preset": "space", "notes": {"on": ["coupons"]}}, facts={})
        self.assertIn("COUPONS", "\n".join(got))

    def test_sub_note_follows_parent(self):
        t = {"preset": "space", "notes": {"off": ["finish", "class3"]}}
        text = "\n".join(self.lines(t, facts={}))
        self.assertNotIn("SUB-NOTE", text)
        self.assertNotIn("ENIG GOLD", text)

    def test_note_reference_follows_numbers(self):
        a = self.lines({"preset": "space"}, facts={})
        b = self.lines({"preset": "space", "notes": {"off": ["material"]}}, facts={})
        self.assertIn("FINISH PER NOTE 4,", "\n".join(a))
        self.assertIn("FINISH PER NOTE 3,", "\n".join(b))
        self.assertNotIn("PREPREG", "\n".join(b))

    def test_sub_numbers(self):
        a = self.lines({"preset": "space"}, facts={})
        self.assertIn("4.1.|ENIG GOLD 2-4 MICROINCHES (SEE NOTE 4).", a)
        self.assertIn("4.2.|SECOND SUB-NOTE OF 4.", a)

    def test_edits_replace_text_keep_number(self):
        t = {"preset": "plain", "notes": {"edits": {"thickness": "THICKNESS {v:thickness} PER NOTE {note:finish}."}}}
        got = self.lines(t, facts={})
        self.assertIn("3.|THICKNESS 0.062 PER NOTE 4.", got)

    def test_custom_notes(self):
        t = {"preset": "plain", "notes": {"custom": [
            {"after": "thickness", "label": "", "text": "BAG EACH BOARD."},
            {"after": "thickness", "label": "", "text": "SECOND CUSTOM, SEE NOTE {note:finish}."},
            {"after": "mat_core", "label": "", "text": "EXTRA ITEM."},
            {"after": "finish_sub2", "label": "", "text": "EXTRA SUB."},
            {"after": "nowhere", "label": "", "text": "LAST."},
        ]}}
        s = self.res(t, facts={})
        got = spec.render_notes(s).splitlines()
        self.assertEqual(got[2:5], ["a.|FR-4 CORE.", "b.|EXTRA ITEM.", "c.|FR-4 PREPREG."])
        i = got.index("4.|BAG EACH BOARD.")
        self.assertEqual(got[i - 1][:2], "3.")
        self.assertEqual(got[i + 1], "5.|SECOND CUSTOM, SEE NOTE 6.")
        self.assertIn("6.1.|SECOND SUB-NOTE OF 6.", got)
        self.assertIn("6.2.|EXTRA SUB.", got)
        self.assertEqual(got[-1], "8.|LAST.")
        self.assertTrue(any("nowhere" in w for w in s.warnings))

    def test_custom_label_is_literal(self):
        t = {"preset": "plain", "notes": {"custom": [{"after": "coupons", "label": "X.", "text": "ODD."}]}}
        self.assertEqual(self.lines(t, facts={})[-1], "X.|ODD.")

    def test_unknown_placeholders_raise(self):
        for text, what in (("{v:nope}", "nope"), ("{note:nope}", "nope"), ("{v:}", "{v:}"),
                           ("{note:coupons}", "switched off")):
            t = {"preset": "space", "notes": {"edits": {"finish": text}}}
            with self.assertRaises(FabError) as cm:
                self.lines(t, facts={})
            self.assertTrue("finish" in str(cm.exception) or "ALL EXPOSED" in str(cm.exception))
            self.assertIn(what, str(cm.exception))

    def test_literal_braces_pass_through(self):
        t = {"preset": "plain", "notes": {"edits": {"finish": "A {dblquote} B {slash} C {x:y} {} {note}"}}}
        self.assertIn("4.|A {dblquote} B {slash} C {x:y} {} {note}", self.lines(t, facts={}))

    def test_multiline_edit_becomes_one_line(self):
        t = {"preset": "plain", "notes": {"edits": {"finish": "LINE ONE\nLINE TWO"}}}
        self.assertIn("4.|LINE ONE LINE TWO", self.lines(t, facts={}))


class TestInlineAndRequires(Base):
    def test_inline_runs_children_into_parent(self):
        t = {"preset": "plain", "values": {"material_layout": "inline"}}
        s = self.res(t, facts={})
        got = spec.render_notes(s).splitlines()
        self.assertIn("2.|MATERIAL SPECIFICATION: FR-4 CORE. FR-4 PREPREG.", got)
        self.assertFalse(any(g.startswith("a.|") and "CORE" in g for g in got))
        self.assertEqual(s.inlined, {"mat_core": "material", "mat_prepreg": "material"})
        self.assertTrue(s.note_on["mat_core"])
        self.assertEqual([ln.number for ln in s.notes][:3], ["1", "2", "3"])        # the parent keeps its number

    def test_inline_off_keeps_the_list(self):
        got = self.lines({"preset": "plain"}, facts={})
        self.assertIn("a.|FR-4 CORE.", got)
        self.assertEqual(self.res({"preset": "plain"}, facts={}).inlined, {})

    def test_only_shown_children_are_run_on(self):
        t = {"values": {"material_layout": "inline"}, "notes": {"off": ["mat_prepreg"]}}
        got = self.lines(t, facts={})
        self.assertIn("2.|MATERIAL SPECIFICATION: FR-4 CORE.", got)

    def test_note_ref_to_inlined_child_is_error(self):
        t = {"values": {"material_layout": "inline"},
             "notes": {"edits": {"thickness": "SEE {note:mat_core}"}}}
        with self.assertRaises(FabError) as cm:
            self.res(t, facts={})
        self.assertIn("run on into the line of note 'MATERIAL SPECIFICATION:'", str(cm.exception))

    def test_inline_when_is_checked_at_load(self):
        with tempfile.TemporaryDirectory() as d:
            lib = Path(d) / "lib"
            shutil.copytree(LIB, lib)
            n = lib / "notes.toml"
            n.write_text(n.read_text().replace("material_layout == 'inline'", "nonesuch == 1"))
            with self.assertRaises(FabError) as cm:
                spec.load_library(d, builtin=lib)
            self.assertIn("nonesuch", str(cm.exception))

    def test_requires_is_a_conflict_and_changes_nothing(self):
        t = {"values": {"base_material": "fr4", "laminate_sheet": "41"}}
        s = spec.resolve(self.lib, t, {}, strict=False)
        self.assertEqual(s.values["laminate_sheet"], "41")
        self.assertEqual([c.kind for c in s.conflicts], ["requires"])
        self.assertIn("Laminate slash sheet", s.conflicts[0].message)
        self.assertIn("Base material", s.conflicts[0].message)
        with self.assertRaises(FabError) as cm:
            spec.resolve(self.lib, t, {})
        self.assertIn("contradicts itself", str(cm.exception))
        ok = self.res({"values": {"base_material": "fr4", "laminate_sheet": "21"}}, facts={})
        self.assertEqual(ok.conflicts, [])


class TestWarnings(Base):
    def test_warnings_are_not_repeated(self):
        s = self.res({"values": {"nonesuch": 1}}, facts={"material": "Unobtainium", "mask_colour": "Pink"}, strict=False)
        self.assertGreaterEqual(len(s.warnings), 2)
        self.assertEqual(len(s.warnings), len(set(s.warnings)), s.warnings)
        self.assertEqual(sum("Base material" in w for w in s.warnings), 1, s.warnings)

    def test_warning_order_is_first_seen(self):
        s = self.res({"values": {"nonesuch": 1, "alsonot": 2}})
        self.assertEqual([w for w in s.warnings if "not an option" in w],
                         ["[spec.values] 'nonesuch' is not an option: ignored",
                          "[spec.values] 'alsonot' is not an option: ignored"])


class TestWhen(unittest.TestCase):
    NAMES = {"a", "b"}

    def ok(self, expr, **vals):
        return spec.eval_when(spec.compile_when(expr, self.NAMES), vals, expr)

    def test_allowed(self):
        self.assertTrue(self.ok("a in ('x', 'y') and not b", a="x", b=False))
        self.assertTrue(self.ok("a >= 2 or b == [1, 2]", a=3, b=None))
        self.assertTrue(self.ok("1 < a <= 5", a=5, b=0))
        self.assertFalse(self.ok("a not in ['x']", a="x", b=0))

    def test_refused(self):
        for expr in ("a.upper()", "__import__('os')", "a.b", "a[0]", "(lambda: 1)()", "len(a)",
                     "a + 1", "-a", "a if b else 1", "[x for x in a]", "{1: 2}", "b'x'", "a == ...",
                     "c == 1", "a ==", "f'{a}'"):
            with self.assertRaises(FabError, msg=expr):
                self.ok(expr, a=1, b=2)

    def test_runtime_error_is_faberror(self):
        with self.assertRaises(FabError):
            self.ok("a < 3", a="x", b=0)

    def test_library_with_bad_when_refuses(self):
        with tempfile.TemporaryDirectory() as d:
            lib = Path(d) / "lib"
            shutil.copytree(LIB, lib)
            n = lib / "notes.toml"
            n.write_text(n.read_text().replace('when = "outgassing"', 'when = "outgassing.real"'))
            with self.assertRaises(FabError) as cm:
                spec.load_library(d, builtin=lib)
            self.assertIn("outgassing", str(cm.exception))


class TestLibrary(Base):
    def test_presets_listed(self):
        self.assertEqual(sorted(self.lib.presets), ["plain", "space"])

    def test_project_presets_win_and_parents_are_searched(self):
        root = self.tmp / "repo"
        board = root / "boards" / "b1"
        board.mkdir(parents=True)
        (root / ".git").mkdir()
        (root / "fab_presets").mkdir()
        (root / "fab_presets" / "mine.toml").write_text('id = "mine"\nname = "Root"\n')
        (root / "fab_presets" / "plain.toml").write_text('id = "plain"\nname = "Root plain"\n')
        (board / "fab_presets").mkdir()
        (board / "fab_presets" / "mine.toml").write_text('id = "mine"\nname = "Board"\n')
        (self.tmp / "fab_presets").mkdir()
        (self.tmp / "fab_presets" / "above.toml").write_text('id = "above"\nname = "Above git root"\n')
        lib = spec.load_library(board, builtin=LIB)
        self.assertEqual(lib.presets["mine"]["name"], "Board")           # nearest wins
        self.assertEqual(lib.presets["plain"]["name"], "Root plain")     # beats the built-in
        self.assertEqual(lib.presets["space"]["name"], "Space class (test)")
        self.assertNotIn("above", lib.presets)                           # stops at the git root

    def test_missing_library_is_faberror(self):
        with self.assertRaises(FabError):
            spec.load_library(self.tmp, builtin=self.tmp / "nothing")

    def test_bad_note_parent(self):
        lib = self.tmp / "lib"
        shutil.copytree(LIB, lib)
        (lib / "notes.toml").write_text('[[note]]\nid="x"\nparent="zz"\nkind="sub"\ntext="t"\n')
        with self.assertRaises(FabError):
            spec.load_library(self.tmp, builtin=lib)


class TestHelpers(Base):
    def test_set_value_drops_entries_equal_to_default(self):
        t = spec.set_value(self.lib, {"preset": "plain"}, {}, "finish", "enig")
        self.assertEqual(t["values"], {"finish": "enig"})
        t = spec.set_value(self.lib, t, {}, "finish", "hasl_snpb")              # = the default
        self.assertEqual(t["values"], {})

    def test_set_value_leaves_a_board_value_alone(self):
        t = spec.set_value(self.lib, {"preset": "plain"}, self.facts, "finish", "enig")
        self.assertEqual(t["values"], {})
        self.assertEqual(spec.set_lock(self.lib, {}, self.facts, "finish", True)["locked"], [])

    def test_override_and_preset_change(self):
        t = spec.set_override({"preset": "space"}, "base_material", True)
        t = spec.set_value(self.lib, t, {}, "base_material", "fr4")
        self.assertEqual((t["overrides"], t["values"]), (["base_material"], {"base_material": "fr4"}))
        t2 = spec.set_override(t, "base_material", False)
        self.assertEqual((t2["overrides"], t2["values"]), ([], {}))
        t3 = spec.set_preset(self.lib, t, {}, "plain")
        self.assertEqual((t3["preset"], t3["overrides"], t3["values"]), ("plain", [], {}))
        t4 = spec.set_preset(self.lib, {"preset": "plain", "values": {"base_material": "fr4"}}, {}, "space")
        self.assertEqual(t4["values"], {})                          # not locked, so it reverts

    def test_toggle_note_records_only_differences(self):
        s = self.res({"preset": "space"}, facts={})
        t = spec.toggle_note({"preset": "space"}, s, "coupons", True)    # auto off -> on
        self.assertEqual(t["notes"]["on"], ["coupons"])
        t = spec.toggle_note(t, s, "coupons", False)
        self.assertEqual((t["notes"]["on"], t["notes"]["off"]), ([], []))
        t = spec.toggle_note(t, s, "thickness", False)
        self.assertEqual(t["notes"]["off"], ["thickness"])

    def test_element_groups(self):
        d = tomllib.loads((FX / "drawing.toml").read_text())
        self.assertEqual(spec.element_groups(d), ["outline", "marking"])


TOML = """\
# header comment
[title_block]
title = "A"  # trailing

[notes]
text = '''
1.|FIRST
[spec]
2.|NOT A TABLE (inside a multi-line string)
'''

{SPEC}
# comment about the sheet
[[sheet1]]
type = "circle"
group = "x"
"""
SPEC = """\
[spec]
preset = "space"  # keep?
overrides = [
  "a",   # c
  "b",
]
[spec.values]
finish = "enig"

[spec.notes]
off = ["coupons"]
"""


class TestWriteSpec(Base):
    def path(self, text, crlf=False):
        p = self.tmp / "fab_drawing.toml"
        data = text.replace("\n", "\r\n") if crlf else text
        p.write_bytes(data.encode("utf-8"))
        return p

    def table(self):
        return {"preset": "space", "overrides": ["finish"], "outputs": ["gerbers", "zip"],
                "values": {"finish": "enig", "thickness": 0.0625, "marking_ink": 'WHITE "EPOXY" \\ Ø\ttab'},
                "notes": {"off": ["coupons"], "on": ["x"],
                          "custom": [{"after": "edges", "label": "", "text": 'BAG "EACH".'},
                                     {"after": "edges", "label": "7.", "text": "TWO"}],
                          "edits": {"datums": "DATUM A\nLINE \"2\" \\ end"}},
                "elements": {"off": ["marking"]}}

    def test_round_trip_through_tomllib(self):
        p = self.path("")
        spec.write_spec(p, self.table())
        got = tomllib.loads(p.read_text(encoding="utf-8"))["spec"]
        self.assertEqual(got, self.table())

    def test_empty_parts_left_out(self):
        p = self.path("")
        spec.write_spec(p, {"preset": "x", "overrides": [], "values": {}, "notes": {"off": [], "edits": {}}})
        self.assertEqual(p.read_text(), '[spec]\npreset = "x"\n')

    def test_replace_keeps_every_other_byte(self):
        for crlf in (False, True):
            before = TOML.replace("{SPEC}", SPEC)
            p = self.path(before, crlf)
            spec.write_spec(p, self.table())
            after = p.read_bytes().decode("utf-8")
            eol = "\r\n" if crlf else "\n"
            if crlf:
                self.assertEqual(after.count("\n"), after.count("\r\n"))     # no bare LF
            head, tail = TOML.split("{SPEC}")
            self.assertTrue(after.startswith(head.replace("\n", eol)))
            self.assertTrue(after.endswith(tail.replace("\n", eol)))
            self.assertEqual(tomllib.loads(after)["spec"], self.table())
            self.assertEqual(tomllib.loads(after)["notes"]["text"], tomllib.loads(before)["notes"]["text"])
            # a second write changes nothing, not even the mtime
            m = p.stat().st_mtime_ns
            spec.write_spec(p, self.table())
            self.assertEqual(p.read_bytes().decode("utf-8"), after)
            self.assertEqual(p.stat().st_mtime_ns, m)

    def test_append_when_absent(self):
        for crlf in (False, True):
            before = TOML.replace("{SPEC}\n", "")
            p = self.path(before, crlf)
            spec.write_spec(p, {"preset": "space"})
            eol = "\r\n" if crlf else "\n"
            self.assertEqual(p.read_bytes().decode("utf-8"),
                             before.replace("\n", eol) + eol + '[spec]\npreset = "space"\n'.replace("\n", eol))

    def test_append_after_file_without_final_newline(self):
        p = self.path("a = 1")
        spec.write_spec(p, {"preset": "p"})
        self.assertEqual(p.read_text(), 'a = 1\n\n[spec]\npreset = "p"\n')

    def test_separate_spec_runs_collapse_into_one(self):
        text = '[spec]\npreset = "a"\n\n[other]\nk = 1\n\n[spec.values]\nfinish = "enig"\n'
        p = self.path(text)
        spec.write_spec(p, {"preset": "b"})
        self.assertEqual(p.read_text(), '[spec]\npreset = "b"\n\n[other]\nk = 1\n\n')

    def test_bad_value_type(self):
        p = self.path("")
        with self.assertRaises(FabError):
            spec.write_spec(p, {"values": {"x": object()}})
        self.assertEqual(p.read_text(), "")


class TestBoardFacts(Base):
    def test_facts(self):
        f = spec.board_facts(FX / "board.kicad_pcb")
        self.assertEqual(f["copper_layers"], 4)
        self.assertEqual(f["thickness"], 1.5748)
        self.assertEqual(f["thickness_in"], 0.062)
        self.assertEqual(f["copper_finish"], "HAL SnPb")
        self.assertEqual(f["copper_thickness"], {"F.Cu": 0.035, "In1.Cu": 0.07, "In2.Cu": 0.035, "B.Cu": 0.035})
        self.assertEqual((f["copper_oz"], f["copper_oz_inner"]), (1.0, 2.0))
        self.assertEqual(f["material"], "Polyimide")
        names = [r["name"] for r in f["stackup"]]
        self.assertEqual(names, ["F.SilkS", "F.Cu", "dielectric 1", "In1.Cu", "dielectric 2", "In2.Cu", "B.Cu"])
        d1 = f["stackup"][2]
        self.assertEqual((d1["type"], d1["thickness"], d1["material"], d1["epsilon_r"], d1["loss_tangent"]),
                         ("prepreg", 0.1, "Polyimide", 4.0, 0.015))

    def test_crlf_gives_the_same_facts(self):
        p = self.tmp / "b.kicad_pcb"
        p.write_bytes((FX / "board.kicad_pcb").read_bytes().replace(b"\n", b"\r\n"))
        self.assertEqual(spec.board_facts(p), spec.board_facts(FX / "board.kicad_pcb"))

    def test_board_without_stackup(self):
        p = self.tmp / "b.kicad_pcb"
        p.write_text('(kicad_pcb (version 1) (general (thickness 1.6)) (layers (0 "F.Cu" signal) (2 "B.Cu" signal)))')
        f = spec.board_facts(p)
        self.assertEqual((f["copper_layers"], f["thickness"], f["copper_finish"], f["stackup"]), (2, 1.6, None, []))

    def test_missing_board(self):
        with self.assertRaises(FabError):
            spec.board_facts(self.tmp / "none.kicad_pcb")


class TestFollows(unittest.TestCase):
    """Issue 37: a field with `follows` (the finish specification follows the finish) is locked in the
    window while nothing sets it by hand; Override is that hand-set value in `[spec.values]`."""
    K = "finish_spec"

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.lib = spec.load_library(Path(self._tmp.name))                # the real library
        facts = boardfill.filled(spec.board_facts(FX / "board.kicad_pcb"))
        self.enig, self.hasl = dict(facts, copper_finish="ENIG"), dict(facts, copper_finish="HAL SnPb")
        self.table = {"preset": "ipc-6012-class3"}

    def res(self, table, facts):
        return spec.resolve(self.lib, table, facts, strict=False)

    def test_the_finish_specification_follows_the_finish_and_nothing_else_follows(self):
        self.assertEqual({o["id"]: o["follows"] for o in self.lib.options if o.get("follows")}, {self.K: "finish"})
        for facts, value, source in ((self.enig, "ipc_4552b", "sets"), (self.hasl, "none", "default")):
            s = self.res(self.table, facts)
            self.assertEqual((s.values[self.K], s.source[self.K]), (value, source))
            self.assertEqual(spec.followed_field(s, self.K), "finish")
        self.assertIsNone(spec.followed_field(s, "laminate_sheet"))
        s = self.res({"preset": "general-pcb"}, self.enig)                # a preset's value is followed too
        self.assertEqual((s.values[self.K], s.source[self.K], spec.followed_field(s, self.K)),
                         ("none", "preset", "finish"))

    def test_override_keeps_the_value_by_hand_and_no_override_follows_again(self):
        t = spec.set_by_hand(self.lib, self.table, self.enig, self.K, True)
        self.assertEqual(t["values"], {self.K: "ipc_4552b"})              # the value it had, now kept by hand
        self.assertEqual(self.res(t, self.enig).source[self.K], "values")
        t, _ = spec.change_value(self.lib, t, self.enig, self.K, "custom", "MY FINISH SPECIFICATION")
        s = self.res(t, self.enig)
        self.assertEqual((s.values[self.K], s.custom[self.K]), ("custom", "MY FINISH SPECIFICATION"))
        self.assertIn("MY FINISH SPECIFICATION", spec.render_notes(s))
        t, _ = spec.change_value(self.lib, t, self.enig, self.K, "ipc_4552b")
        self.assertEqual(t["values"], {self.K: "ipc_4552b"})              # what it would follow to: still by hand
        self.assertEqual(t["custom"], {})
        t["locked"].append(self.K)
        t = spec.set_by_hand(self.lib, t, self.enig, self.K, False)
        self.assertEqual((t["values"], t["custom"], t["locked"]), ({}, {}, []))
        self.assertEqual(self.res(t, self.enig).source[self.K], "sets")

    def test_override_of_a_typed_value_keeps_its_text(self):
        preset = {"id": "typed", "name": "Typed", "values": {self.K: "custom"}, "custom": {self.K: "PRESET TEXT"}}
        self.lib.presets["typed"] = preset
        t = spec.set_by_hand(self.lib, {"preset": "typed"}, self.enig, self.K, True)
        self.assertEqual((t["values"], t["custom"]), ({self.K: "custom"}, {self.K: "PRESET TEXT"}))

    def test_a_file_with_a_hand_set_value_prints_what_it_printed(self):
        t = {"preset": "ipc-6012-class3", "values": {self.K: "none"}}
        s = self.res(t, self.enig)
        self.assertEqual((s.values[self.K], s.source[self.K]), ("none", "values"))
        self.assertNotIn("IPC-4552B", spec.render_notes(s))

    def test_a_field_the_preset_requires_keeps_the_presets_override(self):
        self.lib.presets["req"] = {"id": "req", "name": "Req", "required": [self.K], "values": {self.K: "none"}}
        s = self.res({"preset": "req"}, self.enig)
        self.assertIn(self.K, s.required)
        self.assertIsNone(spec.followed_field(s, self.K))

    def test_follows_must_name_a_field(self):
        ok = [{"id": "a", "type": "text"}, {"id": "b", "type": "text", "follows": "a"}]
        self.assertEqual(spec._check_options(ok, "options.toml"), ok)
        for bad in ("zz", "b"):
            with self.subTest(follows=bad), self.assertRaises(FabError) as cm:
                spec._check_options([{"id": "a", "type": "text"}, {"id": "b", "type": "text", "follows": bad}],
                                    "options.toml")
            self.assertIn("follows", str(cm.exception))


if __name__ == "__main__":
    unittest.main()
