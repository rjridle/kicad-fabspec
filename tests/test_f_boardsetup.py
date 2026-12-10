"""test_f_boardsetup.py -- Board Setup is the only source of the ten board settings; the window follows it

Findings 3, 9a and 6 of the 2026-11-12 review.
- 3: an option with `from_board` is Board Setup only: Board Setup leaving it unset is a refusal (strict
  resolve, so Refresh preview, Generate and the command line), listing each setting by KiCad's page and
  field names; a `[spec.values]` entry for it is ignored with a warning.
- 9a: a drawing file whose `checks` froze an old Board Setup value fails with a message that says what
  to do; the window shows it plainly.
- 6: a drawing item that cites a note that is not printed names the note, and a failed preview does not
  leave the last good drawing up.
- Issue 33: a kept value whose `requires` names a Board Setup setting that now says otherwise gives way
  (one line says so), Generate and the command line remove the stale entries from the drawing file (every
  other byte kept, a second run silent), and a contradiction between two user settings still refuses.

Window logic that needs wx runs only where wx exists (KiCad's Python); the rest is headless.

Usage:
  tests/run.sh -k test_f_boardsetup
  python3 -m unittest tests.test_f_boardsetup          # from the repo root

Outputs:
  unittest's report on stderr; exit status 0 when every test passes.  Writes only to
  temporary directories.

Library: imported by tests/run.sh (unittest discovery)
"""
import re
import shutil
import tempfile
import unittest
from pathlib import Path

from fabspec import FabError
from fabspec import draft, drawing, package, spec
from tests import boardfill

FX = Path(__file__).resolve().parent / "fixtures" / "e"
BOARD_B = Path(__file__).resolve().parent / "fixtures" / "b"
OWNED = ("layers", "thickness", "copper_outer_oz", "copper_inner_oz", "copper_finish", "mask_colour",
         "legend_colour", "base_material", "impedance", "ipc_type")

try:
    import wx  # noqa: F401
    from fabspec import gui
except ImportError:
    gui = None


class Refusal(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name)
        self.lib = spec.load_library(self.tmp)
        self.raw = spec.board_facts(FX / "board.kicad_pcb")
        self.bare = dict(self.raw, mask_colour=None, legend_colour=None, copper_finish=None)
        self.good = boardfill.filled(self.raw)

    def test_the_ten_owned_options_are_the_from_board_ones(self):
        owned = [o["id"] for o in self.lib.options if o.get("from_board")]
        self.assertEqual(sorted(owned), sorted(("layers", "thickness", "copper_outer_oz", "copper_inner_oz",
                                                "finish", "mask_colour", "legend_colour", "base_material",
                                                "impedance", "ipc_type")))

    def test_the_ipc_type_is_derived_locked_and_never_refuses_when_it_can_be_derived(self):
        self.assertEqual(self.good["ipc_type"], "3")
        s = spec.resolve(self.lib, {"values": {"ipc_type": "4"}}, self.good)
        self.assertEqual(s.source["ipc_type"], "board")
        self.assertEqual(s.values["ipc_type"], "3")                    # a [spec.values] entry does not move it
        self.assertNotIn("ipc_type", s.unset)
        self.assertIn("ipc_type", spec.DERIVED_FACTS)
        self.assertIn("worked out from", s.board_hint["ipc_type"])
        self.assertIn("Copper layers", s.board_hint["ipc_type"])

    def test_the_ipc_type_refuses_only_when_it_cannot_be_derived(self):
        facts = dict(self.good, ipc_type=None)
        with self.assertRaises(FabError) as cm:
            spec.resolve(self.lib, {}, facts)
        self.assertIn("Board type", str(cm.exception))
        self.assertIn("Copper layers", str(cm.exception))

    def test_strict_resolve_refuses_and_lists_each_setting_by_kicads_names(self):
        with self.assertRaises(FabError) as cm:
            spec.resolve(self.lib, {}, self.bare)
        msg = str(cm.exception)
        self.assertTrue(msg.startswith(spec.UNSET_START), msg)
        self.assertIn("Board Setup > ", msg)
        for label in ("Legend (silkscreen) ink color", "Solder mask color"):
            self.assertIn(label.split()[0], msg)

    def test_non_strict_resolve_shows_the_unset_state_and_keeps_the_option_locked(self):
        s = spec.resolve(self.lib, {}, self.bare, strict=False)
        self.assertTrue(s.unset)
        for k in s.unset:
            self.assertEqual(s.source[k], "unset")
            self.assertIn(k, s.board_hint)

    def test_a_board_that_states_everything_is_not_refused(self):
        s = spec.resolve(self.lib, {}, self.good)
        self.assertEqual(s.unset, [])
        self.assertEqual(s.source["finish"], "board")

    def test_a_spec_values_entry_for_an_owned_key_is_ignored_with_a_warning(self):
        s = spec.resolve(self.lib, {"values": {"finish": "immersion_silver"}}, self.good)
        self.assertEqual(s.source["finish"], "board")
        self.assertNotEqual(s.values["finish"], "immersion_silver")
        self.assertTrue(any("ignored" in w and "immersion_silver" in w for w in s.warnings), s.warnings)

    def test_an_entry_does_not_fill_the_gap_either(self):
        with self.assertRaises(FabError):
            spec.resolve(self.lib, {"values": {"mask_colour": "green"}}, self.bare)

    def test_generate_blocked_gives_the_same_message(self):
        s = spec.resolve(self.lib, {}, self.bare, strict=False)
        self.assertTrue(spec.generate_blocked(s, list(spec.OUTPUTS), "ready").startswith(spec.UNSET_START))

    def test_the_command_line_refuses_the_same_way(self):
        board = self.tmp / "b" / "b.kicad_pcb"
        board.parent.mkdir()
        text = (FX / "board.kicad_pcb").read_text()
        board.write_text(text)
        if not spec.resolve(self.lib, {}, spec.board_facts(board), strict=False).unset:
            self.skipTest("the fixture board states everything")
        with self.assertRaises(FabError) as cm:
            drawing.apply_spec({"spec": {}}, board)
        self.assertTrue(str(cm.exception).startswith(spec.UNSET_START))

    def test_empty_facts_mean_library_only_resolution(self):
        self.assertEqual(spec.resolve(self.lib, {}, {}).unset, [])


class FollowsBoardSetup(unittest.TestCase):
    """Issue 33: Board Setup changed, so a value kept for a setting that depends on it gives way."""
    REPORTED = {"preset": "ipc-6012-class3", "values": {"finish": "custom", "finish_spec": "ipc_4552b"},
                "custom": {"finish": "TYPED FINISH"}}
    REPORTED_LINE = ("Finish specification was IPC-4552B (ENIG); Board Setup's Surface finish is now HASL "
                     "(hot-air solder leveling), tin-lead 63/37, so it is None named.")
    # a hand-kept drawing file: comments, spacing and a lock that must all survive the clean-up
    FILE = ('# hand-kept drawing file\n[title_block]\ntitle = "T"\n\n[page]\npaper = "B"\n\n[notes]\n'
            'sheet1 = { heading = "NOTES:", heading_at = [20, 20], at = [20, 26], width = 95, bottom = 140 }\n'
            'sheet1b = [{ at = [125, 26], width = 95, bottom = 140 }, { at = [230, 26], width = 95, bottom = 140 }]\n\n'
            '[spec]\npreset = "ipc-6012-class3"   # chosen for the vendor\nlocked = [ "finish_spec",  "mask_class" ]\n\n'
            '[spec.values]\n# the finish was typed in Board Setup\nfinish = "custom"\n"finish_spec"   =  "ipc_4552b"  # kept\n'
            'mask_class = "H"\n\n[spec.custom]\nfinish = "TYPED FINISH"\n\n[[sheet1]]\ntype = "notes"\n')
    CLEANED = FILE.replace('"finish_spec",  ', "").replace('finish = "custom"\n', "").replace(
        '"finish_spec"   =  "ipc_4552b"  # kept\n', "").replace('finish = "TYPED FINISH"\n', "")
    REMOVED = ("Removed from fab_drawing.toml, so it follows Board Setup: [spec.values] finish, [spec.values] "
               "finish_spec, [spec.custom] finish, finish_spec in [spec] locked.")

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name)
        self.lib = spec.load_library(self.tmp)
        self.good = boardfill.filled(spec.board_facts(FX / "board.kicad_pcb"))
        self.hasl = dict(self.good, copper_finish="HAL SnPb")

    def test_the_reported_case_follows_board_setup_and_says_so(self):
        s = spec.resolve(self.lib, self.REPORTED, self.hasl)            # strict: no refusal
        self.assertEqual((s.values["finish"], s.values["finish_spec"], s.conflicts), ("hasl_snpb", "none", []))
        self.assertEqual(s.followed, [self.REPORTED_LINE])
        self.assertEqual(s.stale, [("values", "finish"), ("values", "finish_spec"), ("custom", "finish")])
        notes = spec.render_notes(s)
        self.assertIn("HOT-AIR SOLDER LEVELED (HASL) WITH TIN-LEAD (63/37) SOLDER", notes)
        self.assertNotIn("IPC-4552B", notes)                         # no specification: the finish sets none
        s = spec.resolve(self.lib, self.REPORTED, dict(self.good, copper_finish="ENEPIG"))
        self.assertEqual(s.values["finish_spec"], "ipc_4556a")      # this finish sets one: it is named
        self.assertIn("IPC-4556A", spec.render_notes(s))
        self.assertTrue(s.followed[0].endswith("so it is IPC-4556A (ENEPIG)."), s.followed)

    @staticmethod
    def outside(bopt, want):
        """-> (board fact, the value it gives) for board option `bopt` that is not one of `want`."""
        if bopt["type"] == "choice":
            ch = next(c for c in bopt["choice"] if c["value"] not in want and c.get("board"))
            return ch["board"][0], ch["value"]
        if bopt["type"] == "number":
            n = next(n for n in (2, 1, 4) if n not in want)
            return n, n
        return not want[0], not want[0]

    def test_each_requires_on_a_board_setting_gives_way(self):
        owned = {o["id"]: o for o in self.lib.options if o.get("from_board")}
        cases = []
        for opt in self.lib.options:
            for ch in opt.get("choice", []):
                for b, want in (ch.get("requires") or {}).items():
                    if b in owned:
                        cases.append((opt, ch, owned[b], want if isinstance(want, list) else [want]))
        self.assertTrue({c[0]["id"] for c in cases} >= {"finish_spec", "laminate_sheet", "ipc_type"})
        for opt, ch, bopt, want in cases:
            k = opt["id"]
            with self.subTest(option=k, choice=ch["value"], board=bopt["id"]):
                fact, bvalue = self.outside(bopt, want)
                facts = dict(self.good, **{bopt["from_board"]: fact})
                if k in owned:                   # stated by the board too (ipc_type): in step with it
                    facts[opt["from_board"]] = next(c["value"] for c in opt["choice"]
                                                    if not spec._unmet(c, {bopt["id"]: bvalue}))
                s = spec.resolve(self.lib, {"values": {k: ch["value"]}}, facts)      # strict: no refusal
                self.assertNotEqual(s.values[k], ch["value"])
                self.assertEqual(spec._unmet(self.lib.choice(opt, s.values[k]), s.values), [])
                self.assertIn(("values", k), s.stale)
                if k in owned:                   # its own entry is ignored and removed; nothing derived again
                    self.assertEqual(s.followed, [])
                else:
                    self.assertEqual(s.followed, [
                        f"{opt['label']} was {spec._name(opt, ch['value'])}; Board Setup's {bopt['label']} is "
                        f"now {spec._name(bopt, bvalue)}, so it is {spec._name(opt, s.values[k])}."])

    def test_a_value_ruled_out_after_deriving_again_stays_a_conflict(self):
        facts = dict(self.good, material="FR408-HR")          # Custom: its default slash sheet needs FR-4 too
        t = {"values": {"laminate_sheet": "24"}}
        s = spec.resolve(self.lib, t, facts, strict=False)
        self.assertEqual((s.values["laminate_sheet"], s.followed, s.stale), ("24", [], []))
        self.assertEqual([c.kind for c in s.conflicts], ["requires"])
        self.assertIn("FR408-HR", s.conflicts[0].message)
        self.assertIn("in Board Setup", s.conflicts[0].fix)
        with self.assertRaises(FabError) as cm:
            spec.resolve(self.lib, t, facts)
        self.assertIn("contradicts itself", str(cm.exception))

    def test_a_contradiction_between_two_user_settings_still_refuses(self):
        t = {"values": {"qual_class": "none", "acceptability": "ipc_a_600"}}
        s = spec.resolve(self.lib, t, self.hasl, strict=False)
        self.assertEqual((s.values["acceptability"], s.followed, s.stale), ("ipc_a_600", [], []))
        self.assertEqual({c.kind for c in s.conflicts}, {"requires"})       # the class, and the design class it sets
        self.assertTrue(s.conflicts[0].fix.startswith("Change IPC-6012 performance class to Class 1"), s.conflicts)
        self.assertFalse(any("Board Setup" in c.fix for c in s.conflicts), s.conflicts)
        with self.assertRaises(FabError) as cm:
            spec.resolve(self.lib, t, self.hasl)
        self.assertIn("contradicts itself", str(cm.exception))

    def test_a_preset_requirement_refuses_and_a_preset_value_gives_way(self):
        presets = self.tmp / "fab_presets"
        presets.mkdir()
        (presets / "req.toml").write_text('id = "req"\nrequired = ["finish_spec"]\n[values]\nfinish_spec = "ipc_4552b"\n')
        (presets / "opt.toml").write_text('id = "opt"\n[values]\nfinish_spec = "ipc_4552b"\n')
        lib = spec.load_library(self.tmp)
        for t in ({"preset": "req"}, {"preset": "req", "locked": ["finish_spec"], "values": {"finish_spec": "ipc_4552b"}}):
            with self.subTest(table=t), self.assertRaises(FabError) as cm:
                spec.resolve(lib, t, self.hasl)
            self.assertIn("contradicts itself", str(cm.exception))
        for t in ({"preset": "opt"}, {"preset": "req", "overrides": ["finish_spec"]}):
            with self.subTest(table=t):
                s = spec.resolve(lib, t, self.hasl)
                self.assertEqual((s.values["finish_spec"], s.followed, s.stale), ("none", [self.REPORTED_LINE], []))

    def test_a_locked_value_gives_way_and_its_lock_with_it(self):
        t = {"locked": ["finish_spec"], "values": {"finish_spec": "ipc_4552b"}}
        s = spec.resolve(self.lib, t, self.hasl)
        self.assertEqual(s.values["finish_spec"], "none")
        self.assertNotIn("finish_spec", s.locked)
        self.assertEqual(s.stale, [("values", "finish_spec"), ("locked", "finish_spec")])

    def test_no_empty_name_in_a_list_of_allowed_values(self):
        self.assertEqual(spec._names(self.lib.option("finish"), ["enig", "custom"]),
                         "ENIG: electroless nickel immersion gold or Custom")
        for opt in self.lib.options:
            for ch in opt.get("choice", []):
                for k, want in (ch.get("requires") or {}).items():
                    names = spec._names(self.lib.option(k), want if isinstance(want, list) else [want])
                    self.assertTrue(all(p.strip() for p in names.split(" or ")), (opt["id"], ch["value"], names))

    def test_the_file_loses_only_the_stale_entries_and_a_second_run_is_silent(self):
        for eol in ("\n", "\r\n"):
            with self.subTest(eol=eol):
                toml = self.tmp / "fab_drawing.toml"
                toml.write_bytes(self.FILE.replace("\n", eol).encode())
                data = drawing.load_data(toml)
                self.assertEqual(spec.follow_board(toml, self.lib, self.hasl, data), [self.REPORTED_LINE, self.REMOVED])
                self.assertEqual(toml.read_bytes(), self.CLEANED.replace("\n", eol).encode())
                self.assertEqual(spec.follow_board(toml, self.lib, self.hasl, drawing.load_data(toml)), [])
                self.assertEqual(toml.read_bytes(), self.CLEANED.replace("\n", eol).encode())

    def test_an_entry_that_cannot_be_removed_safely_leaves_the_file_alone(self):
        toml = self.tmp / "fab_drawing.toml"
        for text in (self.FILE.replace('locked = [ "finish_spec",  "mask_class" ]', 'locked = [\n  "finish_spec",\n]'),
                     '[spec]\nvalues = { finish_spec = "ipc_4552b" }\n'):
            with self.subTest(text=text):
                toml.write_text(text, encoding="utf-8")
                lines = spec.follow_board(toml, self.lib, self.hasl, drawing.load_data(toml))
                self.assertIn("fab_drawing.toml is left as it is", lines[-1])
                self.assertIn("remove them by hand", lines[-1])
                self.assertEqual(toml.read_text(encoding="utf-8"), text)

    def board(self, finish):
        """A copy of a drawing fixture board whose Board Setup states everything, its finish `finish`."""
        pcb = self.tmp / "b" / "b.kicad_pcb"
        (pcb.parent / "fabrication").mkdir(parents=True, exist_ok=True)
        shutil.copy(Path(__file__).resolve().parent / "fixtures" / "a" / "board_lf.kicad_pcb", pcb)
        boardfill.fill_file(pcb)
        text = pcb.read_text(encoding="utf-8")
        pcb.write_text(re.sub(r'\(copper_finish "[^"]*"\)', f'(copper_finish "{finish}")', text), encoding="utf-8")
        return pcb

    def test_generate_and_the_command_line_bring_the_file_into_step(self):
        pcb = self.board("HAL SnPb")
        toml = pcb.parent / "fabrication" / "fab_drawing.toml"
        toml.write_text(self.FILE, encoding="utf-8")
        said = []
        package.run(pcb, None, ["drawing"], report=said.append)       # what Generate and fab-package run
        self.assertEqual(said[:2], [self.REPORTED_LINE, self.REMOVED])
        self.assertEqual(toml.read_text(encoding="utf-8"), self.CLEANED)
        self.assertIn("HOT-AIR", pcb.read_text(encoding="utf-8"))
        said = []
        package.run(pcb, None, ["drawing"], report=said.append)
        self.assertEqual(len(said), 1, said)                          # only the board summary
        self.assertEqual(toml.read_text(encoding="utf-8"), self.CLEANED)

    def test_the_preview_shows_the_result_and_writes_nothing(self):
        pcb = self.board("HAL SnPb")
        toml = pcb.parent / "fabrication" / "fab_drawing.toml"
        toml.write_text(self.FILE, encoding="utf-8")
        new, _ = drawing.edit_text(drawing.load_data(toml), pcb.read_text(encoding="utf-8"), pcb)
        self.assertIn("HOT-AIR", new)
        self.assertEqual(toml.read_text(encoding="utf-8"), self.FILE)


class FrozenCheck(unittest.TestCase):
    """Finding 9a: the draft froze the thickness in a check; Board Setup then said something else."""

    def test_the_check_names_itself(self):
        board = BOARD_B / "rect" / "rect.kicad_pcb"
        data = {"page": {"paper": "B"}, "checks": ["inch(thickness) == '.001'"], "sheet1": []}
        with self.assertRaises(FabError) as cm:
            drawing.edit_text(data, board.read_text(), board)
        self.assertIn("check failed: inch(thickness) == '.001'", str(cm.exception))

    @unittest.skipIf(gui is None, "needs wx (KiCad's Python)")
    def test_the_window_says_what_failed_and_what_to_do(self):
        text = gui.plain_error("check failed: inch(thickness) == '.062'")
        self.assertIn("inch(thickness) == '.062'", text)
        self.assertIn("Board Setup", text)
        self.assertIn("fab_drawing.toml", text)
        self.assertEqual(gui.plain_error("something else"), "something else")


class NotesThatAreOff(unittest.TestCase):
    """Finding 6: an item that cites a note that is not printed."""

    def test_the_error_names_the_note(self):
        ns = drawing.NoteNumbers({"material": "5"})
        self.assertEqual(ns["material"], "5")
        with self.assertRaises(FabError) as cm:
            ns["data"]
        self.assertIn('"data"', str(cm.exception))
        self.assertIn("not printed", str(cm.exception))

    def test_several_ids_give_the_first_one_that_prints(self):
        ns = drawing.NoteNumbers({"b": "4.2", "c": "4.3"})
        self.assertEqual(ns["a", "b", "c"], "4.2")
        self.assertEqual(ns["c"], "4.3")

    def test_none_of_several_ids_printing_is_refused(self):
        with self.assertRaisesRegex(FabError, '"a" or "b".*none of which is printed'):
            drawing.NoteNumbers({"c": "1"})["a", "b"]

    def test_a_note_whose_when_is_false_names_the_setting(self):
        b = spec.Blocker("when", "vias_open", '"Vias open" is printed only when Via protection (IPC-4761) is "Open"',
                         "change that setting")
        ns = drawing.NoteNumbers({}, lambda nid: [b], lambda nid: "Vias open")
        with self.assertRaises(FabError) as cm:
            ns["vias_open"]
        self.assertEqual(str(cm.exception), 'cites the note "Vias open", which is not printed: "Vias open" is '
                                            'printed only when Via protection (IPC-4761) is "Open". Change that '
                                            "setting, or take the citation out of this item")

    def test_the_fewest_changes_are_named_and_a_note_unticked_by_hand_comes_first(self):
        hand = spec.Blocker("hand", "a", '"A" is switched off on the Notes page', "switch it on")
        when = spec.Blocker("when", "b", '"B" is printed only when X is 1', "change that setting")
        two = [spec.Blocker("when", "c", '"C" is printed only when Y is 2', "change that setting"), hand]
        ns = drawing.NoteNumbers({}, {"a": [hand], "b": [when], "c": two}.get, lambda nid: nid.upper())
        self.assertIn('"B" is printed only when X is 1. Change that setting, or take',
                      ns.refusal(("b", "c")))                  # the shortest plan
        self.assertIn('"A" is switched off on the Notes page. Switch it on, or take',
                      ns.refusal(("b", "a", "c")))             # tied: the hand-unticked one is preferred
        self.assertEqual(ns.refusal(("c",)), 'cites the note "C", which is not printed: "C" is printed only when '
                         'Y is 2 (change that setting); "A" is switched off on the Notes page (switch it on). '
                         "Make each of those changes, or take the citation out of this item")

    def test_without_a_cause_the_refusal_still_says_what_to_do(self):
        self.assertEqual(drawing.NoteNumbers({}).refusal(("x", "y")),
                         'cites the notes "x" or "y", none of which is printed (it is switched off, perhaps with '
                         "the drawing element it belongs to): switch it on, or take the citation out of this item")

    def _refused(self, cite=None, notes_off=(), elements_off=(), values=None):
        """The refusal of the draft's via row (the drill table), after the changes: [spec.notes] off, [spec.elements]
        off and [spec.values], citing `cite` where the draft cites the via notes."""
        import tomllib
        from tests import boardfill
        pcb = Path(__file__).resolve().parent / "fixtures" / "b" / "rect" / "rect.kicad_pcb"
        with boardfill.patch():
            text = draft.draft(pcb, "nasa-gsfc-class3a-space", "2026-01-02", lambda s: None)
            old = "{note['vias_open', 'vias_protected', 'vias_mask', 'drill']}"
            self.assertIn(old, text)
            data = tomllib.loads(text.replace(old, cite) if cite else text)
            sp = data["spec"]
            if notes_off:
                sp.setdefault("notes", {})["off"] = list(notes_off)
            if elements_off:
                sp.setdefault("elements", {})["off"] = list(elements_off)
            if values:
                sp.setdefault("values", {}).update(values)
            with self.assertRaises(FabError) as cm:
                drawing.edit_text(data, pcb.read_bytes().decode("utf-8"), pcb)
        return str(cm.exception)

    TAIL = ", or take the citation out of this item"
    ROW = 'The "Drill table" item (table, row "V") cites '

    def test_a_drawing_file_citing_a_note_the_setting_hides_names_the_setting(self):
        msg = self._refused("{note['vias_protected']}", values={"via_protection": "open"})
        self.assertIn("Via protection", msg)
        self.assertIn("Change that setting", msg)
        self.assertTrue(msg.startswith(self.ROW + 'the note "Via protection (IPC-4761 type)", which is not printed: '))
        self.assertNotIn("text:", msg)

    def test_drilling_switched_off_is_the_only_cause_named_for_the_via_row(self):        # issue 88
        msg = self._refused(notes_off=["drill"])
        self.assertEqual(msg, self.ROW + 'the notes "Vias open (no protection)" or "Via protection (IPC-4761 type)" '
                              'or "Vias covered by solder mask" or "Drilling", none of which is printed: '
                              '"Drilling" is switched off on the Notes page. Switch it on' + self.TAIL)

    def test_a_cited_note_unticked_by_hand_is_named(self):
        msg = self._refused("{note['vias_protected']}", notes_off=["vias_protected"])
        self.assertTrue(msg.endswith('"Via protection (IPC-4761 type)" is switched off on the Notes page. '
                                     "Switch it on" + self.TAIL))

    def test_a_cited_note_whose_parent_is_off_names_the_parent(self):
        msg = self._refused("{note['vias_protected']}", notes_off=["drill"])
        self.assertTrue(msg.endswith('which is not printed: "Drilling" is switched off on the Notes page. '
                                     "Switch it on" + self.TAIL))

    def test_a_cited_note_whose_drawing_element_is_off_names_the_element(self):
        msg = self._refused("{note['data']}", elements_off=["ddt"])
        self.assertTrue(msg.endswith('"Design data and dimensions" goes with \'Design data table\', which is '
                                     "switched off on the Drawing elements page. Switch it on there" + self.TAIL))

    def test_when_no_one_change_is_enough_each_is_named(self):
        msg = self._refused("{note['vias_protected']}", notes_off=["drill"], values={"via_protection": "open"})
        self.assertIn('"Drilling" is switched off on the Notes page (switch it on); "Via protection (IPC-4761 type)" '
                      "is printed only when Via protection (IPC-4761) is not one of", msg)
        self.assertTrue(msg.endswith("Make each of those changes" + self.TAIL))

    def test_an_expression_citing_it_fails_with_that_message(self):
        d = drawing.Data.__new__(drawing.Data)
        d.ns = {"note": drawing.NoteNumbers({})}
        with self.assertRaisesRegex(FabError, '"data".*not printed'):
            d.ev("f\"NOTE {note['data']}\"", "text")

    @unittest.skipIf(gui is None, "needs wx (KiCad's Python)")
    def test_a_failed_drawing_does_not_leave_the_last_good_one_up(self):
        feed = gui.PreviewFeed(lambda: (None, "", {}))
        feed.images = {1: (0, b"old"), 2: (0, b"old2")}
        feed.running = 1
        feed._done(1, 1, None, 2, "text: boom")
        self.assertNotIn(1, feed.images)
        self.assertIn(2, feed.images)
        self.assertEqual(feed.error, "text: boom")

    @unittest.skipIf(gui is None, "needs wx (KiCad's Python)")
    def test_the_preview_says_what_generate_will_correct(self):      # issue 7
        feed = gui.PreviewFeed(lambda: (None, "", {}))
        feed.running = 1
        feed._done(1, 1, b"svg", 1, "", "Stack-up labels corrected to Board Setup in the drawing; the drawing file "
                                        "will be corrected at Generate: ...")
        self.assertIn("will be corrected at Generate", feed.status())
        feed.running = 1
        feed._done(1, 2, None, 1, "text: boom", "")
        self.assertNotIn("Generate", feed.status())


if __name__ == "__main__":
    unittest.main()
