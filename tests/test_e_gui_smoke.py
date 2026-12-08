"""test_e_gui_smoke.py -- tests for tests/gui_smoke.py's checks, run against stand-ins for wx

gui_smoke.py needs wx and opens real windows, so it is run by hand.  Its preview checks are
tried here against stand-ins for wx and the dialog: a preview refused because Board Setup
leaves settings unset is one FAIL naming the refusal, not a TypeError (issue #4), with and
without the deep checks.

Usage:
  python3 -m unittest tests.test_e_gui_smoke    (from the plugin tree root, PYTHONPATH=.)
  tests/run.sh                                  (runs every test file by discovery)

Outputs:
  unittest's report; writes no file.

Library: imported by tests/run.sh (unittest discovery)
"""
import contextlib
import io
import unittest
from types import SimpleNamespace

from tests import gui_smoke

REFUSAL = "Board Setup leaves settings unset (the messages under the pages list them)."


class Loop:
    """An event loop with nothing pending: all gui_smoke.pump needs of wx.GUIEventLoop."""

    def Pending(self):
        return False

    def Dispatch(self):
        pass

    def ProcessIdle(self):
        pass


WX = SimpleNamespace(GUIEventLoop=Loop, EventLoopActivator=lambda loop: None,
                     GetApp=lambda: SimpleNamespace(ProcessPendingEvents=lambda: None))


def refused_dialog():
    """The dialog as gui.py leaves it when Board Setup leaves settings unset: nothing drawn, no error."""
    page = object()
    return SimpleNamespace(
        elements_page=page,
        book=SimpleNamespace(GetPageCount=lambda: 1, GetPage=lambda i: page, SetSelection=lambda i: None),
        feed=SimpleNamespace(refuse=REFUSAL, error="", current=lambda sheet: False),
        pane=SimpleNamespace(view=SimpleNamespace(bundle=None)))


class RefusedPreview(unittest.TestCase):
    def test_one_fail_naming_the_refusal(self):
        for deep in (True, False):
            with self.subTest(deep=deep):
                gui_smoke.FAILS.clear()
                self.addCleanup(gui_smoke.FAILS.clear)
                shots = []
                with contextlib.redirect_stdout(io.StringIO()):
                    gui_smoke.preview_checks(WX, refused_dialog(), lambda d, name: shots.append(name), "t", deep=deep)
                self.assertEqual(len(gui_smoke.FAILS), 1, gui_smoke.FAILS)
                self.assertIn(REFUSAL, gui_smoke.FAILS[0])
                self.assertEqual(shots, ["real-preview-t.png"])


if __name__ == "__main__":
    unittest.main()
