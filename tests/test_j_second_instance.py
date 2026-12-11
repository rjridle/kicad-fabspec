"""test_j_second_instance.py -- the connect message when KiCad refuses FabSpec's token (issue #63)

Runs without KiCad: kipy is stubbed, and `ui._connect` is given the error KiCad answered with when
FabSpec was started from a second KiCad instance but reached the first one's API socket. Covers: a
token mismatch (recognised by kipy's status code, or by KiCad's text when there is no code) says FabSpec
reached a different KiCad instance and what to do; every other connect error keeps the old message.

Usage:
  python3 -m unittest tests.test_j_second_instance      (from the plugin tree root, PYTHONPATH=.)
  tests/run.sh                                          (runs every test file by discovery)

Outputs:
  unittest's report; writes no file.

Library: imported by tests/run.sh (unittest discovery)
"""
import sys
import unittest
from types import SimpleNamespace
from unittest import mock

from fabspec.spec import FabError

try:
    import ui
except ImportError:                      # ui.py needs nothing of KiCad at import; skip if the tree lacks it
    ui = None

TOKEN_MISMATCH = 6                       # the stub's own number: only equality with the stub's constant counts
TOKEN_TEXT = "KiCad returned error: the provided kicad_token did not match this KiCad instance's token"


class Refused(Exception):
    """kipy's ApiError, as far as _connect cares: a message and a status code."""

    def __init__(self, message, code=None):
        super().__init__(message)
        if code is not None:
            self.code = code


@unittest.skipIf(ui is None, "ui.py not in this tree")
class TestConnectMessage(unittest.TestCase):

    def connect_failing_with(self, error, with_code_module=True):
        class KiCad:
            def get_board(me):
                raise error
        mods = {"kipy": SimpleNamespace(KiCad=KiCad)}
        if with_code_module:
            mods["kipy.proto"] = SimpleNamespace()
            mods["kipy.proto.common"] = SimpleNamespace(
                ApiStatusCode=SimpleNamespace(AS_TOKEN_MISMATCH=TOKEN_MISMATCH, AS_BAD_REQUEST=1))
        with mock.patch.dict(sys.modules, mods):
            with self.assertRaises(FabError) as caught:
                ui._connect()
        return str(caught.exception)

    def assert_different_instance(self, message):
        self.assertIn("different KiCad instance than the one it was started from", message)
        self.assertIn("opened first", message)
        self.assertIn("close that KiCad, then turn the KiCad API off and on in this one", message)
        self.assertIn("untick, OK, tick, OK", message)
        self.assertNotIn("close the other KiCad instances", message)    # the fix that didn't work (#98)
        self.assertNotIn("Open the board in the PCB editor", message)

    def test_a_token_mismatch_status_code_says_a_different_instance_was_reached(self):
        # the text is deliberately not KiCad's, so only the code can have recognised it
        self.assert_different_instance(self.connect_failing_with(Refused("refused", TOKEN_MISMATCH)))

    def test_kicads_token_text_is_recognised_when_the_error_has_no_code(self):
        self.assert_different_instance(self.connect_failing_with(Refused(TOKEN_TEXT)))

    def test_the_text_is_recognised_when_the_status_code_module_cannot_be_imported(self):
        self.assert_different_instance(self.connect_failing_with(Refused(TOKEN_TEXT, TOKEN_MISMATCH),
                                                                 with_code_module=False))

    def test_the_message_keeps_kicads_own_words(self):
        self.assertIn("did not match this KiCad instance's token",
                      self.connect_failing_with(Refused(TOKEN_TEXT, TOKEN_MISMATCH)))

    def test_any_other_error_keeps_the_old_message(self):
        for error in (Refused("KiCad returned error: no PCB editor", 1), Refused("no code here"),
                      ConnectionError("Failed to connect to KiCad")):
            message = self.connect_failing_with(error)
            self.assertTrue(message.startswith("Could not reach the open board in KiCad. Open the board "
                                               "in the PCB editor and enable Preferences -> Plugins -> "
                                               "Enable KiCad API. "), message)
            self.assertIn("If another KiCad was open when this one started, turn the KiCad API off and on here",
                          message)
            self.assertIn("untick, OK, tick, OK", message)
            self.assertNotIn("different KiCad instance", message)


if __name__ == "__main__":
    unittest.main()
