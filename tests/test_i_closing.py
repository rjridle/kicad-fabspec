"""test_i_closing.py -- the FabSpec window closes when its KiCad project is gone (issue #39)

Runs without KiCad and without wx: `fabspec.closing.ProjectWatch` gets stand-ins for the board
check, the Generate state and the popups.  Covers the decision (a running Generate finishes first;
unsaved edits are asked about once, saved or discarded; nothing unsaved closes silently and writes
nothing) and `ui.board_still_open` against a fake KiCad.  What only a running KiCad can show is
listed in the pull request.

Usage:
  python3 -m unittest tests.test_i_closing      (from the plugin tree root, PYTHONPATH=.)
  tests/run.sh                                  (runs every test file by discovery)

Outputs:
  unittest's report; writes no file.

Library: imported by tests/run.sh (unittest discovery)
"""
import sys
import types
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from fabspec import closing

try:
    import ui
except ImportError:                      # ui.py needs nothing of KiCad at import; skip if the tree lacks it
    ui = None


class Window:
    """What the real window is, as far as the watch cares, with popups stubbed."""

    def __init__(self, dirty=False, can_save=True, answer="save", save_ok=True):
        self.board_open, self.running, self.popup = True, False, False
        self.dirty, self.can_save, self.answer, self.save_ok = dirty, can_save, answer, save_ok
        self.asked, self.saved, self.closed, self.drawing_file = [], 0, 0, "as it was"
        self.watch = closing.ProjectWatch(lambda: self.board_open, lambda: self.running or self.popup,
                                          lambda: self.dirty, lambda: self.can_save, self.ask, self.save,
                                          self.close)

    def ask(self, can_save):
        self.asked.append(can_save)
        return self.answer

    def save(self):
        self.saved += 1
        if self.save_ok:
            self.drawing_file = "written"
        return self.save_ok

    def close(self):
        self.closed += 1

    def ticks(self, n):
        return [self.watch.tick() for _ in range(n)]


class TestClosing(unittest.TestCase):
    def test_a_window_whose_project_is_open_stays_open(self):
        w = Window(dirty=True)
        self.assertEqual(set(w.ticks(10)), {closing.OPEN})
        self.assertEqual((w.closed, w.asked, w.saved), (0, [], 0))

    def test_nothing_unsaved_closes_silently_and_writes_nothing(self):
        w = Window()
        w.board_open = False
        self.assertEqual(w.ticks(2), [closing.UNSURE, closing.CLOSED])
        self.assertEqual((w.closed, w.asked, w.saved, w.drawing_file), (1, [], 0, "as it was"))

    def test_one_miss_is_not_enough_and_a_return_resets_the_count(self):
        w = Window()
        w.board_open = False
        self.assertEqual(w.ticks(1), [closing.UNSURE])
        w.board_open = True                              # KiCad answered again (e.g. after reloading the board)
        self.assertEqual(w.ticks(1), [closing.OPEN])
        w.board_open = False
        self.assertEqual(w.ticks(1), [closing.UNSURE])
        self.assertEqual(w.closed, 0)

    def test_unsaved_edits_are_asked_about_once_and_saved(self):
        w = Window(dirty=True, answer="save")
        w.board_open = False
        self.assertEqual(w.ticks(2), [closing.UNSURE, closing.SAVED])
        self.assertEqual((w.asked, w.saved, w.closed, w.drawing_file), ([True], 1, 1, "written"))

    def test_unsaved_edits_discarded_write_nothing(self):
        w = Window(dirty=True, answer="discard")
        w.board_open = False
        self.assertEqual(w.ticks(2), [closing.UNSURE, closing.DISCARDED])
        self.assertEqual((w.asked, w.saved, w.closed, w.drawing_file), ([True], 0, 1, "as it was"))

    def test_edits_that_cannot_be_saved_offer_only_discard(self):
        w = Window(dirty=True, can_save=False, answer="save")     # whatever the popup says, nothing is written
        w.board_open = False
        self.assertEqual(w.ticks(2), [closing.UNSURE, closing.DISCARDED])
        self.assertEqual((w.asked, w.saved, w.closed), ([False], 0, 1))

    def test_a_failed_save_keeps_the_window_and_does_not_ask_again(self):
        w = Window(dirty=True, answer="save", save_ok=False)
        w.board_open = False
        self.assertEqual(w.ticks(2), [closing.UNSURE, closing.KEPT])
        self.assertEqual(set(w.ticks(5)), {closing.BUSY})
        self.assertEqual((w.asked, w.saved, w.closed), ([True], 1, 0))

    def test_generate_and_refresh_stay_on_while_the_project_is_open_or_unsure(self):
        w = Window(dirty=True)
        self.assertEqual(closing.blocked(w.watch), "")
        w.ticks(3)
        w.board_open = False
        w.ticks(1)                                       # one miss: not gone yet
        self.assertEqual(closing.blocked(w.watch), "")
        self.assertEqual(closing.blocked(None), "")      # a window without a watch is never blocked

    def test_a_window_kept_open_after_its_project_is_gone_blocks_generate_and_refresh(self):
        w = Window(dirty=True, answer="save", save_ok=False)
        w.board_open = False
        self.assertEqual(w.ticks(2)[-1], closing.KEPT)
        self.assertEqual(closing.blocked(w.watch), closing.GONE_TIP)
        self.assertIn("no longer open in KiCad", closing.GONE_TIP)
        self.assertEqual(w.closed, 0)

    def test_a_running_generate_finishes_first_and_the_window_closes_after_it(self):
        w = Window(dirty=False)
        w.running = True
        w.board_open = False
        self.assertEqual(set(w.ticks(6)), {closing.RUNNING})      # however long it runs, nothing closes
        self.assertEqual(w.closed, 0)
        w.running = False                                          # Generate ends
        self.assertEqual(w.ticks(2), [closing.UNSURE, closing.CLOSED])    # then two sightings of the gone project
        self.assertEqual(w.closed, 1)

    def test_a_running_generate_with_unsaved_edits_asks_only_after_it_ends(self):
        w = Window(dirty=True, answer="discard")
        w.running = True
        w.board_open = False
        w.ticks(4)
        self.assertEqual((w.asked, w.closed), ([], 0))
        w.running = False
        w.ticks(2)
        self.assertEqual((w.asked, w.closed), ([True], 1))

    def test_a_popup_open_in_the_window_makes_the_watch_wait(self):
        w = Window()
        w.popup = True
        w.board_open = False
        self.assertEqual(set(w.ticks(4)), {closing.RUNNING})
        self.assertEqual(w.closed, 0)

    def test_the_question_popup_cannot_start_a_second_decision(self):
        w = Window(dirty=True)
        w.board_open = False
        again = []
        w.ask = lambda can: again.append(w.watch.tick()) or "discard"     # the timer fires inside the popup
        w.watch.ask = w.ask
        w.ticks(2)
        self.assertEqual((again, w.closed), ([closing.BUSY], 1))

    def test_after_closing_nothing_more_happens(self):
        w = Window()
        w.board_open = False
        w.ticks(2)
        self.assertEqual(set(w.ticks(3)), {closing.BUSY})
        self.assertEqual(w.closed, 1)


@unittest.skipIf(ui is None, "ui.py not importable")
class TestBoardStillOpen(unittest.TestCase):
    """ui.board_still_open against a fake KiCad whose kipy types are stand-ins."""

    PCB = Path("/work/proj/board.kicad_pcb")

    def setUp(self):
        types = SimpleNamespace(DocumentType=SimpleNamespace(DOCTYPE_PCB=3))
        for name in ("kipy", "kipy.proto", "kipy.proto.common", "kipy.proto.common.types"):
            p = mock.patch.dict(sys.modules, {name: types if name.endswith("types") else mock.Mock()})
            p.start()
            self.addCleanup(p.stop)

    @staticmethod
    def doc(folder, name):
        return SimpleNamespace(project=SimpleNamespace(path=folder), board_filename=name)

    def kicad(self, docs=None, error=None):
        def get(kind):
            self.kind = kind
            if error:
                raise error
            return docs
        return SimpleNamespace(get_open_documents=get)

    def test_the_boards_document_in_the_list_is_open(self):
        k = self.kicad([self.doc("/work/proj", "board.kicad_pcb")])
        self.assertTrue(ui.board_still_open(k, self.PCB))
        self.assertEqual(self.kind, 3)                         # asked for PCB documents

    def test_no_pcb_editor_open_is_not_open(self):
        self.assertFalse(ui.board_still_open(self.kicad([]), self.PCB))

    def test_another_project_in_its_place_is_not_open(self):
        self.assertFalse(ui.board_still_open(self.kicad([self.doc("/work/other", "board.kicad_pcb")]), self.PCB))
        self.assertFalse(ui.board_still_open(self.kicad([self.doc("/work/proj", "other.kicad_pcb")]), self.PCB))

    def test_a_failing_call_is_not_open(self):
        self.assertFalse(ui.board_still_open(self.kicad(error=ConnectionError("KiCad quit")), self.PCB))


@unittest.skipIf(ui is None, "ui.py not importable")
class TestGenerateIsPinnedToItsBoard(unittest.TestCase):
    """ui._run_package saves and reloads the window's own board, and refuses when it is not open."""

    PCB = Path("/work/proj/board.kicad_pcb")

    def run_package(self, still_open):
        self.kicad = mock.Mock(name="kicad")                   # kicad.get_board() must never be asked
        self.board = mock.Mock(name="the window's board")
        self.log, self.said, self.steps = [], [], []

        def package_run(pcb, cli, steps, on_board_written=None, report=None):
            self.steps.append(steps)
            on_board_written()
            return []
        with mock.patch.object(ui, "board_still_open", lambda k, p: still_open), \
                mock.patch.object(ui, "generate_board", lambda b, log: b), \
                mock.patch("fabspec.package.run", package_run), \
                mock.patch.object(ui, "changed_files", lambda pcb, start: []):
            return ui._run_package(self.kicad, self.board, "kicad-cli", self.PCB, ["gerbers"], self.log,
                                   self.said.append)

    def test_it_saves_and_reloads_the_captured_board_not_whichever_is_open(self):
        self.run_package(True)
        self.board.save.assert_called_once_with()
        self.board.revert.assert_called_once_with()
        self.assertEqual(self.kicad.method_calls, [])          # no get_board(), nothing asked of KiCad here

    def run_closing(self, answers, revert_error=None):
        """Generate on a board that is open before the save; `answers` are board_still_open's replies in
        order (before the save, before the reload, after a failed reload); the package run writes the
        drawing, calls the reload hook, then still has its other steps to do."""
        self.kicad = mock.Mock(name="kicad")
        self.board = mock.Mock(name="the window's board")
        self.board.revert.side_effect = revert_error
        self.log, self.said, self.did = [], [], []
        replies = iter(answers)

        def package_run(pcb, cli, steps, on_board_written=None, report=None):
            self.did.append("drawing written")
            on_board_written()
            self.did += ["fab pdf", "gerbers", "zip"]       # the steps after the reload
            return []
        with mock.patch.object(ui, "board_still_open", lambda k, p: next(replies)), \
                mock.patch.object(ui, "generate_board", lambda b, log: b), \
                mock.patch("fabspec.package.run", package_run), \
                mock.patch.object(ui, "changed_files", lambda pcb, start: []):
            self.text = ui._run_package(self.kicad, self.board, "kicad-cli", self.PCB, ["zip"], self.log,
                                        self.said.append)

    GONE = "board.kicad_pcb was closed in KiCad during Generate, so it was not reloaded; the file on disk has the new drawing."

    def test_the_board_closed_during_generate_skips_the_reload_and_finishes_every_step(self):
        self.run_closing([True, False])
        self.assertEqual(self.did, ["drawing written", "fab pdf", "gerbers", "zip"])
        self.board.revert.assert_not_called()                   # nothing sent to a board seen closed
        self.assertIn(self.GONE, self.said)
        self.assertIn(self.GONE, self.log)
        self.assertEqual(self.log[-1], "Done.")
        self.assertNotIn("Traceback", "\n".join(self.log))

    def test_the_board_closing_between_the_check_and_the_reload_is_the_same_outcome(self):
        err = ConnectionError("no handler available for request of type RevertDocument")
        self.run_closing([True, True, False], revert_error=err)
        self.board.revert.assert_called_once_with()
        self.assertEqual(self.did, ["drawing written", "fab pdf", "gerbers", "zip"])
        self.assertIn(self.GONE, self.log)

    def test_a_reload_that_fails_on_a_board_still_open_is_still_an_error(self):
        with self.assertRaises(RuntimeError):
            self.run_closing([True, True, True], revert_error=RuntimeError("KiCad refused"))
        self.assertEqual(self.did, ["drawing written"])

    def test_an_open_board_is_reloaded_and_nothing_is_said(self):
        self.run_closing([True, True])
        self.board.revert.assert_called_once_with()
        self.assertNotIn(self.GONE, self.log)

    def test_a_board_that_is_no_longer_open_is_refused_and_nothing_is_changed(self):
        with self.assertRaises(ui.FabError) as e:
            self.run_package(False)
        self.assertIn("no longer open in KiCad", str(e.exception))
        self.assertIn("board.kicad_pcb", str(e.exception))
        self.assertEqual((self.board.method_calls, self.kicad.method_calls, self.steps, self.said),
                         ([], [], [], []))                       # no save, no steps, no reload, not even "Saving..."


@unittest.skipIf(ui is None, "ui.py not importable")
class TestKiCadBusy(unittest.TestCase):
    """Round 6: KiCad answers AS_BUSY (a transient "KiCad is busy and cannot respond to API requests right
    now") to the save or the reload: wait and retry, never a traceback, and the run finishes."""

    PCB = Path("/work/proj/board.kicad_pcb")
    AS_BUSY = 7

    class Busy(Exception):
        code = 7

    def setUp(self):
        status = SimpleNamespace(ApiStatusCode=SimpleNamespace(AS_BUSY=self.AS_BUSY))
        for name, mod in (("kipy", mock.Mock()), ("kipy.proto", mock.Mock()), ("kipy.proto.common", status)):
            p = mock.patch.dict(sys.modules, {name: mod})
            p.start()
            self.addCleanup(p.stop)
        self.slept = []
        p = mock.patch.object(ui.time, "sleep", self.slept.append)       # no real waiting
        p.start()
        self.addCleanup(p.stop)

    def run_generate(self, save=(None,), revert=(None,), looks=()):
        """`save` and `revert` are what board.save / board.revert do on each call (an exception is raised,
        None succeeds; the last entry repeats); `looks` are board_still_open's answers in order, True after."""
        self.did, self.log, self.said = [], [], []
        self.board = mock.Mock(name="the window's board")
        self.saves, self.reverts = list(save), list(revert)

        def step(seq):
            def call():
                what = seq.pop(0) if len(seq) > 1 else seq[0]
                if isinstance(what, Exception):
                    raise what
            return call
        self.board.save.side_effect, self.board.revert.side_effect = step(self.saves), step(self.reverts)
        answers = iter(looks)

        def package_run(pcb, cli, steps, on_board_written=None, report=None):
            self.did.append("drawing written")
            on_board_written()
            self.did += ["fab pdf", "gerbers", "zip"]
            return []
        self.kicad, self.asked = mock.Mock(name="the short-timeout kicad"), []

        def look(k, p):
            self.asked.append(k)
            return next(answers, True)
        with mock.patch.object(ui, "board_still_open", look), \
                mock.patch.object(ui, "generate_board", lambda b, log: b), \
                mock.patch("fabspec.package.run", package_run), \
                mock.patch.object(ui, "changed_files", lambda pcb, start: []):
            self.text = ui._run_package(self.kicad, self.board, "kicad-cli", self.PCB, ["zip"], self.log,
                                        self.said.append)

    def test_a_save_that_is_busy_and_then_ok_goes_on(self):
        self.run_generate(save=[self.Busy(), self.Busy(), None])
        self.assertEqual(self.board.save.call_count, 3)
        self.assertEqual(self.did, ["drawing written", "fab pdf", "gerbers", "zip"])
        self.assertEqual(self.slept, [0.25, 0.5])                 # short backoff, nothing else slept
        self.assertEqual(self.log[-1], "Done.")

    def test_a_save_that_stays_busy_is_refused_before_anything_changed(self):
        with self.assertRaises(ui.FabError) as e:
            self.run_generate(save=[self.Busy()])
        self.assertIn("nothing was saved or changed", str(e.exception))
        self.assertIn("busy", str(e.exception))
        self.assertEqual(self.did, [])                            # the drawing was never written
        self.board.revert.assert_not_called()
        self.assertAlmostEqual(sum(self.slept), ui.BUSY_WAIT, delta=3)   # bounded: about 30 s, then stop

    def test_a_save_that_is_busy_and_then_the_board_is_closed_is_refused(self):
        with self.assertRaises(ui.FabError) as e:
            self.run_generate(save=[self.Busy()], looks=[True, False, False])
        self.assertIn("no longer open in KiCad", str(e.exception))
        self.assertEqual(self.did, [])

    def test_a_save_that_fails_another_way_is_raised_at_once(self):
        with self.assertRaises(RuntimeError):
            self.run_generate(save=[RuntimeError("disk full")])
        self.assertEqual((self.slept, self.board.save.call_count), ([], 1))

    def test_a_reload_that_is_busy_and_then_ok_is_silent(self):
        self.run_generate(revert=[self.Busy(), self.Busy(), None])
        self.assertEqual(self.board.revert.call_count, 3)
        self.assertEqual(self.did, ["drawing written", "fab pdf", "gerbers", "zip"])
        self.assertNotIn("Revert", "\n".join(self.log) + self.text)
        self.assertEqual(self.text, "Done.")

    def test_a_reload_that_stays_busy_does_not_fail_the_run_and_says_to_revert(self):
        self.run_generate(revert=[self.Busy()])
        self.assertEqual(self.did, ["drawing written", "fab pdf", "gerbers", "zip"])   # every step ran
        self.assertIn("File > Revert", self.text)                 # the summary the window shows
        self.assertIn("overwrite the new drawing", self.text)
        self.assertTrue(any(l.startswith("warning:") and "File > Revert" in l for l in self.log))
        self.assertIn("Done.", self.log)
        self.assertNotIn("Traceback", "\n".join(self.log))
        self.assertAlmostEqual(sum(self.slept), ui.BUSY_WAIT, delta=3)

    def test_a_reload_that_is_busy_and_then_the_board_is_closed_is_the_closed_outcome(self):
        self.run_generate(revert=[self.Busy()], looks=[True, True, False, False])
        self.assertEqual(self.did, ["drawing written", "fab pdf", "gerbers", "zip"])
        self.assertIn(TestGenerateIsPinnedToItsBoard.GONE, self.log)
        self.assertNotIn("File > Revert", self.text)

    def test_one_failed_look_while_busy_is_not_a_closed_board(self):
        self.run_generate(revert=[self.Busy(), self.Busy(), None], looks=[True, True, False, True])
        self.assertEqual(self.board.revert.call_count, 3)         # kept trying; the board was never "closed"
        self.assertNotIn(TestGenerateIsPinnedToItsBoard.GONE, self.log)

    def test_a_save_that_times_out_is_refused_and_says_it_may_or_may_not_have_saved(self):
        with self.assertRaises(ui.FabError) as e:
            self.run_generate(save=[ConnectionError("Error receiving reply from KiCad: Timed out")])
        self.assertIn("may or may not have saved", str(e.exception))
        self.assertIn("The drawing was not written", str(e.exception))
        self.assertEqual((self.did, self.slept, self.board.save.call_count), ([], [], 1))   # no retry, no steps

    def test_a_reload_that_times_out_finishes_the_run_with_the_revert_warning(self):
        self.run_generate(revert=[ConnectionError("Error receiving reply from KiCad: Timed out")])
        self.assertEqual(self.did, ["drawing written", "fab pdf", "gerbers", "zip"])
        self.assertEqual((self.board.revert.call_count, self.slept), (1, []))            # unknown outcome: no retry
        self.assertIn("did not confirm the reload", self.text)
        self.assertIn("File > Revert", self.text)
        self.assertTrue(any(l.startswith("warning:") and "File > Revert" in l for l in self.log))
        self.assertNotIn("Traceback", "\n".join(self.log))

    def test_busy_then_timeout_is_a_timeout(self):
        self.run_generate(revert=[self.Busy(), ConnectionError("Timed out")])
        self.assertEqual(self.board.revert.call_count, 2)
        self.assertIn("did not confirm the reload", self.text)

    def test_the_watch_and_the_facts_keep_the_short_connection(self):
        self.run_generate()
        self.assertTrue(self.asked and all(k is self.kicad for k in self.asked))        # board_still_open: the 2 s one


@unittest.skipIf(ui is None, "ui.py not importable")
class TestGenerateConnection(unittest.TestCase):
    """Round 7: Generate's save and reload use a second KiCad connection with a long reply timeout."""

    def stand_ins(self):
        self.made, self.boards = [], []

        class KiCad:
            def __init__(me, **kw):
                self.made.append(kw)
                me._client = SimpleNamespace(name="long client")

        class Board:
            def __init__(me, client, document):
                me.client, me.document = client, document
                self.boards.append(me)
        mods = {"kipy": SimpleNamespace(KiCad=KiCad), "kipy.board": SimpleNamespace(Board=Board)}
        p = mock.patch.dict(sys.modules, mods)
        p.start()
        self.addCleanup(p.stop)

    def test_the_second_connection_has_a_long_timeout_on_the_same_document(self):
        self.stand_ins()
        board = SimpleNamespace(document="the document")
        log = []
        long = ui.generate_board(board, log)
        self.assertEqual(self.made, [{"timeout_ms": ui.GENERATE_TIMEOUT_MS}])
        self.assertGreaterEqual(ui.GENERATE_TIMEOUT_MS, 30000)
        self.assertEqual((long.document, long.client.name, log), ("the document", "long client", []))
        self.assertIsNot(long, board)

    def test_the_windows_own_connection_is_still_the_default_two_seconds(self):
        self.stand_ins()
        kicad = sys.modules["kipy"].KiCad
        kicad.get_board = lambda me: SimpleNamespace(document=SimpleNamespace(project=SimpleNamespace(path="/w"),
                                                                              board_filename="b.kicad_pcb"))
        with mock.patch.object(ui, "board_path", lambda b: Path("/w/b.kicad_pcb")):
            ui._connect()
        self.assertEqual(self.made, [{}])                       # KiCad() with no timeout_ms: kipy's 2000

    def test_when_the_second_connection_cannot_be_made_the_own_board_is_used_and_the_log_says_so(self):
        board, log = SimpleNamespace(document="d"), []
        with mock.patch.dict(sys.modules, {"kipy": None}):      # import fails
            self.assertIs(ui.generate_board(board, log), board)
        self.assertEqual(len(log), 1)
        self.assertIn("second KiCad connection", log[0])


class TestNoRequestWhileClosing(unittest.TestCase):
    """Round 4: once the board may be closing, nothing is sent to KiCad to read its facts."""

    def test_may_ask_only_when_no_miss_was_seen_and_the_board_is_open_right_now(self):
        w = Window()
        self.assertTrue(w.watch.may_ask())
        w.board_open = False
        self.assertFalse(w.watch.may_ask())                    # asked KiCad, which says it is not open

    def test_after_a_miss_nothing_is_asked_of_kicad_at_all(self):
        w = Window()
        w.board_open = False
        w.ticks(1)                                              # one miss
        asked = []
        w.watch.is_open = lambda: asked.append(1) or True       # even if it would now say yes
        self.assertFalse(w.watch.may_ask())
        self.assertEqual(asked, [])                             # no request, not even the open-documents one

    def test_a_gone_or_finished_watch_never_asks(self):
        w = Window(dirty=True, answer="save", save_ok=False)
        w.board_open = False
        w.ticks(2)                                              # gone, kept open
        w.board_open = True
        self.assertFalse(w.watch.may_ask())

    def test_a_clean_look_resets_the_miss(self):
        w = Window()
        w.board_open = False
        w.ticks(1)
        w.board_open = True
        w.ticks(1)
        self.assertTrue(w.watch.may_ask())


class TestWindowReads(unittest.TestCase):
    """gui.SpecDialog.reload_facts (and so on_activate, Refresh preview and Generate, which all go
    through it) against a stand-in wx: the facts reader is a stub that counts its calls."""

    @classmethod
    def setUpClass(cls):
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
        import fabspec
        had = "gui" in vars(fabspec)
        patch = mock.patch.dict(sys.modules, {"wx": wx})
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

    def window(self, facts_change=True):
        self.reads = []
        w = Window()
        self.w = w
        dlg = SimpleNamespace(
            closed=False, running=False, facts={"a": 1}, note="", watch=w.watch,
            refresh=lambda: None, feed=SimpleNamespace(stale=lambda: None))
        dlg.read_facts = lambda: self.reads.append(1) or {"a": 2}
        return dlg

    def test_an_open_board_is_read(self):
        dlg = self.window()
        self.assertTrue(self.gui.SpecDialog.reload_facts(dlg))
        self.assertEqual(self.reads, [1])

    def test_a_board_that_is_not_open_is_not_read(self):
        dlg = self.window()
        self.w.board_open = False
        self.assertFalse(self.gui.SpecDialog.reload_facts(dlg))
        self.assertEqual(self.reads, [])

    def test_after_a_miss_activation_and_refresh_preview_read_nothing(self):
        dlg = self.window()
        self.w.board_open = False
        self.w.ticks(1)                                  # the first miss
        self.w.board_open = True                         # (a stale "yes" must not matter)
        self.gui.SpecDialog.reload_facts(dlg)            # what Refresh preview and Generate call
        evt = SimpleNamespace(Skip=lambda: None, GetActive=lambda: True)
        dlg.spec, dlg.busy, dlg.reload_facts = object(), False, lambda: self.gui.SpecDialog.reload_facts(dlg)
        self.gui.SpecDialog.on_activate(dlg, evt)        # what Windows does when KiCad's windows close
        self.assertEqual(self.reads, [])

    def test_a_window_without_a_watch_reads_as_before(self):
        dlg = self.window()
        dlg.watch = None
        self.gui.SpecDialog.reload_facts(dlg)
        self.assertEqual(self.reads, [1])


if __name__ == "__main__":
    unittest.main()
