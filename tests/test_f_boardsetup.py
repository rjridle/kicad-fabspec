"""test_f_boardsetup.py -- Board Setup is the only source of the ten board settings; the window follows it

Findings 3, 9a and 6 of the 2026-11-12 review.
- 3: an option with `from_board` is Board Setup only: Board Setup leaving it unset is a refusal (strict
  resolve, so Refresh preview, Generate and the command line), listing each setting by KiCad's page and
  field names; a `[spec.values]` entry for it is ignored with a warning.
- 9a: a drawing file whose `checks` froze an old Board Setup value fails with a message that says what
  to do; the window shows it plainly.
- 6: a drawing item that cites a note that is not printed names the note, and a failed preview does not
  leave the last good drawing up.

Window logic that needs wx runs only where wx exists (KiCad's Python); the rest is headless.

Usage:
  tests/run.sh -k test_f_boardsetup
  python3 -m unittest tests.test_f_boardsetup          # from the repo root

Outputs:
  unittest's report on stderr; exit status 0 when every test passes.  Writes only to
  temporary directories.

Library: imported by tests/run.sh (unittest discovery)
"""
import shutil
import tempfile
import unittest
from pathlib import Path

from fabspec import FabError
from fabspec import draft, drawing, spec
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
        self.assertIn("'data'", str(cm.exception))
        self.assertIn("not printed", str(cm.exception))

    def test_several_ids_give_the_first_one_that_prints(self):
        ns = drawing.NoteNumbers({"b": "4.2", "c": "4.3"})
        self.assertEqual(ns["a", "b", "c"], "4.2")
        self.assertEqual(ns["c"], "4.3")

    def test_none_of_several_ids_printing_is_refused(self):
        with self.assertRaisesRegex(FabError, "'a' or 'b'.*none of which is printed"):
            drawing.NoteNumbers({"c": "1"})["a", "b"]

    def test_a_note_whose_when_is_false_names_the_setting(self):
        ns = drawing.NoteNumbers({}, {"vias_open": 'Via protection (IPC-4761) is "Open"'}.get)
        with self.assertRaises(FabError) as cm:
            ns["vias_open"]
        msg = str(cm.exception)
        self.assertEqual(msg, "cites note 'vias_open', which is not printed: 'vias_open' is printed only when "
                              'Via protection (IPC-4761) is "Open". Change that setting, or take the citation out '
                              "of this item")

    def test_a_drawing_file_citing_a_note_the_setting_hides_names_the_setting(self):
        import tomllib
        from tests import boardfill
        fx = Path(__file__).resolve().parent / "fixtures" / "b" / "rect"
        pcb = fx / "rect.kicad_pcb"
        with boardfill.patch():
            text = draft.draft(pcb, "nasa-gsfc-class3a-space", "2026-01-02", lambda s: None)
            old = "{note['vias_open', 'vias_protected', 'vias_mask', 'drill']}"
            self.assertIn(old, text)
            data = tomllib.loads(text.replace(old, "{note['vias_protected']}"))     # the draft before issue 2
            data["spec"].setdefault("values", {})["via_protection"] = "open"
            with self.assertRaises(FabError) as cm:
                drawing.edit_text(data, pcb.read_bytes().decode("utf-8"), pcb)
        self.assertIn("Via protection", str(cm.exception))
        self.assertIn("Change that setting", str(cm.exception))

    def test_an_expression_citing_it_fails_with_that_message(self):
        class Fake:
            pass
        d = drawing.Data.__new__(drawing.Data)
        d.ns = {"note": drawing.NoteNumbers({})}
        with self.assertRaisesRegex(FabError, "'data'.*not printed"):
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
