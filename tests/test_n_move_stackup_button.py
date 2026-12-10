"""test_n_move_stackup_button.py -- the window's Move stack-up button (issue #72), against a stand-in wx

Runs without KiCad or wx: fabspec.gui is imported with a stand-in wx (as tests/test_i_closing.py does),
and the dialog's methods run on stand-in objects, so no window is opened and no event is sent.  Checks
  * the button is shown while the last drawing warned that the stack-up meets the drill table
    (PreviewFeed.meets, set from the sentences the drawing said) and hidden without it;
  * it is off, with the reason as its hover text, while edits are unsaved (Apply enabled) or Generate runs;
  * Cancel changes nothing (the question is asked once; no file is written, nothing redrawn);
  * Move calls older_stackup.fix_file, reads the toml again, redraws the preview, and the button goes away;
  * the question says which lines change.
The fix itself is tested in tests/test_n_older_stackup.py.

Usage:
  python3 -m unittest tests.test_n_move_stackup_button   (from the plugin tree root, PYTHONPATH=.)
  tests/run.sh                                           (runs every test file by discovery)

Outputs:
  unittest's report; writes only into a temporary folder.

Library: imported by tests/run.sh (unittest discovery)
"""
import re
import shutil
import sys
import tempfile
import tomllib
import types
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from fabspec import drawing, older_stackup
from tests import boardfill
from tests.test_b_draft import FX, make

AT = r'(?m)^(at = \["TX \+ 22", )[^\]]*\]'


def stand_in_wx():
    """-> a module that answers every wx name with a class that accepts anything."""
    class Meta(type):
        def __or__(cls, other):
            return 0

        __ror__ = __or__

    class Dummy(metaclass=Meta):
        def __init__(self, *a, **k):
            pass

        def __getattr__(self, name):
            return Dummy()

        def __call__(self, *a, **k):
            return Dummy()

    wx = types.ModuleType("wx")
    wx.__getattr__ = lambda name: (type(name, (Dummy,), {}) if name[0].isupper() and not name.isupper()
                                   and not name.startswith("__") else 0)
    return wx


class Button:
    """The few things the dialog asks of a button."""

    def __init__(self):
        self.shown, self.enabled = False, True

    def IsShown(self):
        return self.shown

    def Show(self, shown=True):
        self.shown = shown

    def Enable(self, on=True):
        self.enabled = on


class MoveButton(unittest.TestCase):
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
        fill = boardfill.patch()
        fill.start()
        try:
            new, _ = make("rect")
        finally:
            fill.stop()
        new = new.replace("\r\n", "\n")
        old = re.sub(r'(?m)^DT_BOTTOM = .*\n', "", new)
        cls.old = re.sub(AT, r"\g<1>60.0]", old, count=1)        # an older drawing: overlaps the drill table
        cls.new = new

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        shutil.copytree(FX / "rect", tmp.name, dirs_exist_ok=True)
        self.pcb = Path(tmp.name) / "rect.kicad_pcb"
        boardfill.fill_file(self.pcb)                            # the copy only
        self.toml = Path(tmp.name) / "fab_drawing.toml"
        self.toml.write_bytes(self.old.encode("utf-8"))
        self.tips = []
        p = mock.patch.object(self.gui, "_tip", lambda text, *w: self.tips.append(text))
        p.start()
        self.addCleanup(p.stop)

    # -- stand-ins
    def said(self, toml_text):
        """What the preview's drawing says about `toml_text` (edit_text's `said`), as PreviewFeed._work passes it on."""
        said = []
        drawing.edit_text(tomllib.loads(toml_text), self.pcb.read_bytes().decode("utf-8"), self.pcb, toml_text, said)
        return " ".join(s[:1].upper() + s[1:] + "." for s in said)

    def drawn(self, toml_text):
        """A PreviewFeed that has just drawn `toml_text`."""
        feed = self.gui.PreviewFeed(lambda: (None, "", {}))
        feed.active = True
        feed.running = 1
        feed._done(1, 0, b"<svg/>", 1, "", self.said(toml_text))
        return feed

    def dialog(self, feed, answer=True, unsaved=False, running=False):
        gui, test = self.gui, self
        dlg = SimpleNamespace(running=running, feed=feed, pcb=self.pcb, toml_path=self.toml, draw=None, asked=[],
                              redrawn=[], refreshed=[], _unsaved=lambda: unsaved)
        dlg._toml_text = lambda: gui.SpecDialog._toml_text(dlg)
        dlg.move_off = lambda: gui.SpecDialog.move_off(dlg)
        dlg.confirm = lambda title, text, yes=None, no=None: dlg.asked.append((title, text, yes, no)) or answer
        dlg.refresh = lambda: dlg.refreshed.append(1)
        feed.refresh_now = lambda pressed=False: dlg.redrawn.append(1)
        feed.move_off, feed.move = dlg.move_off, lambda: gui.SpecDialog.on_move_stackup(dlg)
        return dlg

    def pane(self, feed):
        pane = SimpleNamespace(btn_move=Button(), feed=feed, layouts=[])
        pane.Layout = lambda: pane.layouts.append(1)
        return pane

    def sync(self, pane):
        self.gui.SheetPane._sync_move(pane)

    # -- shown or hidden
    def test_shown_with_the_warning_and_hidden_without_it(self):
        pane = self.pane(self.drawn(self.old))
        self.assertTrue(pane.feed.meets)
        self.sync(pane)
        self.assertTrue(pane.btn_move.shown)
        self.assertEqual(self.tips[-1], self.gui.MOVE_TIP)
        for text in (self.new, older_stackup.fix_text(self.old, older_stackup.find(self.pcb, self.old))):
            pane.feed = self.drawn(text)                         # a fresh draft, a moved drawing: no warning
            self.assertFalse(pane.feed.meets)
            self.sync(pane)
            self.assertFalse(pane.btn_move.shown)
            pane.feed = self.drawn(self.old)
            self.sync(pane)
            self.assertTrue(pane.btn_move.shown)

    def test_a_failed_drawing_hides_it(self):
        feed = self.drawn(self.old)
        feed.running = 1
        feed._done(1, 0, None, 1, "the drawing could not be made", "")
        self.assertFalse(feed.meets)

    def test_the_enlarged_window_has_no_button(self):
        pane = self.pane(self.drawn(self.old))
        pane.btn_move = None
        self.sync(pane)                                          # nothing to do, and no error

    # -- off while edits are pending
    def test_off_with_its_reason_while_edits_are_unsaved(self):
        feed = self.drawn(self.old)
        pane, dlg = self.pane(feed), self.dialog(feed, unsaved=True)
        self.sync(pane)
        self.assertTrue(pane.btn_move.shown)
        self.assertFalse(pane.btn_move.enabled)
        self.assertEqual(self.tips[-1], self.gui.MOVE_UNSAVED)
        dlg._unsaved = lambda: False                             # Apply was pressed
        self.sync(pane)
        self.assertTrue(pane.btn_move.enabled)
        self.assertEqual(self.tips[-1], self.gui.MOVE_TIP)

    def test_off_while_generate_runs(self):
        feed = self.drawn(self.old)
        pane = self.pane(feed)
        self.dialog(feed, running=True)
        self.sync(pane)
        self.assertFalse(pane.btn_move.enabled)
        self.assertEqual(self.tips[-1], "Generate is running.")

    def test_pressing_it_while_off_does_nothing(self):
        feed = self.drawn(self.old)
        dlg = self.dialog(feed, unsaved=True)
        feed.move()
        self.assertEqual((dlg.asked, dlg.redrawn), ([], []))
        self.assertEqual(self.toml.read_bytes().decode("utf-8"), self.old)

    # -- Cancel and Move
    def test_cancel_changes_nothing(self):
        feed = self.drawn(self.old)
        dlg = self.dialog(feed, answer=False)
        with mock.patch.object(older_stackup, "fix_file") as fix:
            feed.move()
        fix.assert_not_called()
        self.assertEqual(len(dlg.asked), 1)
        self.assertEqual(dlg.asked[0][0::2], ("Move stack-up", "Move"))
        self.assertEqual(dlg.asked[0][3], "Cancel")
        self.assertEqual(self.toml.read_bytes().decode("utf-8"), self.old)
        self.assertEqual((dlg.redrawn, dlg.refreshed, dlg.draw), ([], [], None))
        self.assertTrue(feed.meets)
        pane = self.pane(feed)
        self.sync(pane)
        self.assertTrue(pane.btn_move.shown)                     # the warning and the button stay

    def test_move_writes_the_fix_reads_the_toml_redraws_and_the_button_goes(self):
        feed = self.drawn(self.old)
        pane, dlg = self.pane(feed), self.dialog(feed)
        self.sync(pane)
        self.assertTrue(pane.btn_move.shown)
        with mock.patch.object(older_stackup, "fix_file", wraps=older_stackup.fix_file) as fix:
            feed.move()
        fix.assert_called_once()
        self.assertEqual(fix.call_args[0][0], self.toml)
        self.assertEqual(len(dlg.asked), 1)                      # asked once
        on_disk = self.toml.read_bytes().decode("utf-8")
        self.assertEqual(on_disk, older_stackup.fix_text(self.old, older_stackup.find(self.pcb, self.old)))
        self.assertEqual(dlg.draw.text, on_disk)                 # the window holds what is on disk now
        self.assertFalse(dlg.draw.changed)
        self.assertEqual((len(dlg.redrawn), len(dlg.refreshed)), (1, 1))
        self.sync(pane)
        self.assertFalse(pane.btn_move.shown)                    # gone at once
        feed.running = 1
        feed._done(1, 1, b"<svg/>", 1, "", self.said(on_disk))   # the redraw says nothing: still gone
        self.assertFalse(feed.meets)
        self.sync(pane)
        self.assertFalse(pane.btn_move.shown)

    def test_move_changes_two_lines_and_nothing_else(self):
        feed = self.drawn(self.old)
        self.dialog(feed)
        feed.move()
        old, new = self.old.splitlines(), self.toml.read_bytes().decode("utf-8").splitlines()
        self.assertEqual(len(new), len(old) + 1)
        self.assertEqual(sum(1 for a in old if a not in new), 1)
        self.assertEqual(sum(1 for b in new if b not in old), 2)

    def test_a_move_that_fails_leaves_the_file_and_the_button(self):
        feed = self.drawn(self.old)
        dlg = self.dialog(feed)
        with mock.patch.object(older_stackup, "fix_file", side_effect=self.gui.FabError("denied")):
            feed.move()
        self.assertEqual(self.toml.read_bytes().decode("utf-8"), self.old)
        self.assertEqual((dlg.redrawn, dlg.draw), ([], None))
        self.assertTrue(feed.meets)

    # -- the question
    def test_the_question_says_which_lines_change(self):
        rows = older_stackup.find(self.pcb, self.old)
        q = older_stackup.question(self.old, rows)
        self.assertEqual(q, "Move the stack-up below the drill table? Two lines of fab_drawing.toml change: "
                            "DT_BOTTOM is added to [geometry], and the stack-up's y is rewritten. "
                            "Nothing else is touched.")
        named = self.old.replace("[geometry]\n", "[geometry]\nDT_BOTTOM = \"table_bottom('drill_table')\"\n", 1)
        self.assertEqual(older_stackup.question(named, rows),
                         "Move the stack-up below the drill table? One line of fab_drawing.toml changes: "
                         "the stack-up's y is rewritten. Nothing else is touched.")

    def test_the_warning_starts_with_what_the_window_looks_for(self):
        self.assertIn(older_stackup.LEAD, older_stackup.warning(older_stackup.find(self.pcb, self.old)))


if __name__ == "__main__":
    unittest.main()
