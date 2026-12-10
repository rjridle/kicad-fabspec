"""test_m_single.py -- the one-FabSpec-per-board guard of fabspec/single.py (issue #81)

No wx, no KiCad and no window: `key_for`, `window_title`, `acquire` in one process, and the real
thing in three headless processes (the first takes the lock and holds it, the second is refused, the
first is killed, the third gets it: the kernel frees a dead process's lock).  `raise_open`'s Windows
body needs a desktop and is left to the hands-on check; its other-system branch is tested here.

Usage:
  python3 -m unittest tests.test_m_single      (from the plugin tree root, PYTHONPATH=.)
  tests/run.sh                                 (runs every test file by discovery)

Outputs:
  unittest's report; the lock files it makes are removed afterwards.

Library: imported by tests/run.sh (unittest discovery)
"""
import os
import subprocess
import sys
import tempfile
import unittest
import uuid
from pathlib import Path
from unittest import mock

from fabspec import single

ROOT = Path(__file__).resolve().parent.parent

# what each child process runs (python -I ignores PYTHONPATH, so the plugin tree is put on sys.path)
CHILD = """
import sys
sys.path.insert(0, sys.argv[1])
from fabspec import single
got = single.acquire(sys.argv[2])
print("got=%s" % got, flush=True)
if sys.argv[3] == "hold":
    sys.stdin.read()
"""


def fresh_name():
    return "FabSpec-test-" + uuid.uuid4().hex[:12]


def remove_lock_file(name):
    try:
        os.remove(os.path.join(tempfile.gettempdir(), name + ".lock"))
    except OSError:
        pass


class KeyFor(unittest.TestCase):
    def test_stable_and_safe_as_a_mutex_or_file_name(self):
        k = single.key_for("/a/b/board.kicad_pcb")
        self.assertEqual(k, single.key_for("/a/b/board.kicad_pcb"))
        self.assertRegex(k, r"^FabSpec-[0-9a-f]{16}$")
        self.assertNotIn("\\", single.key_for("C:\\Users\\x\\board.kicad_pcb"))

    def test_different_boards_have_different_keys(self):
        self.assertNotEqual(single.key_for("/a/one.kicad_pcb"), single.key_for("/a/two.kicad_pcb"))
        self.assertNotEqual(single.key_for("/a/x/one.kicad_pcb"), single.key_for("/a/y/one.kicad_pcb"))

    def test_a_path_and_a_pathlib_path_agree(self):
        self.assertEqual(single.key_for("/a/b/board.kicad_pcb"), single.key_for(Path("/a/b/board.kicad_pcb")))

    def test_the_case_is_folded_on_windows_only(self):
        same = single.key_for("C:/Users/X/Board.kicad_pcb") == single.key_for("c:/users/x/board.kicad_pcb")
        self.assertEqual(same, os.name == "nt")

    def test_a_link_and_its_target_agree(self):
        with tempfile.TemporaryDirectory() as d:
            real = Path(d) / "board.kicad_pcb"
            real.write_text("x", encoding="utf-8")
            link = Path(d) / "link.kicad_pcb"
            try:
                link.symlink_to(real)
            except (OSError, NotImplementedError):
                self.skipTest("no symlinks here")
            self.assertEqual(single.key_for(link), single.key_for(real))


class WindowTitle(unittest.TestCase):
    def test_it_is_the_title_gui_gives_the_window(self):
        self.assertEqual(single.window_title("/x/y/demo.kicad_pcb"), "FabSpec \u2014 demo.kicad_pcb")
        gui = (ROOT / "fabspec" / "gui.py").read_text(encoding="utf-8")
        self.assertIn('title=f"FabSpec \u2014 {Path(pcb).name}"', gui)


class Acquire(unittest.TestCase):
    def setUp(self):
        self.held = len(single._HELD)
        self.name = fresh_name()
        self.addCleanup(self.release)

    def release(self):
        for h in single._HELD[self.held:]:
            if hasattr(h, "close"):
                h.close()
        del single._HELD[self.held:]
        for name in (self.name, self.name + "-other"):
            remove_lock_file(name)

    def test_the_first_gets_it_and_a_second_for_the_same_name_does_not(self):
        self.assertTrue(single.acquire(self.name))
        self.assertFalse(single.acquire(self.name))

    def test_another_name_is_free(self):
        self.assertTrue(single.acquire(self.name))
        self.assertTrue(single.acquire(self.name + "-other"))

    @unittest.skipIf(os.name == "nt", "the Windows guard does not use the temp folder")
    def test_a_failing_guard_says_free(self):
        with mock.patch.object(single.tempfile, "gettempdir", side_effect=RuntimeError("no temp")):
            self.assertTrue(single.acquire(self.name))


class RaiseOpen(unittest.TestCase):
    def test_elsewhere_it_says_so_once(self):
        said = []
        with mock.patch.object(single.os, "name", "posix"):
            single.raise_open("FabSpec \u2014 demo.kicad_pcb", said.append)
        self.assertEqual(said, ["FabSpec is already open for this board."])

    def test_it_never_raises(self):
        def boom(text):
            raise RuntimeError(text)
        with mock.patch.object(single.os, "name", "posix"):
            single.raise_open("t", boom)


class ThreeProcesses(unittest.TestCase):
    """The real thing, no wx: a lock is freed when its owner dies."""

    def run_child(self, name, mode):
        return subprocess.Popen([sys.executable, "-I", "-c", CHILD, str(ROOT), name, mode],
                                stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)

    def test_first_holds_second_refused_first_killed_third_gets_it(self):
        name = fresh_name()
        self.addCleanup(remove_lock_file, name)
        first = self.run_child(name, "hold")
        self.addCleanup(first.wait)
        self.addCleanup(first.kill)
        self.addCleanup(first.stdin.close)
        self.addCleanup(first.stdout.close)
        self.assertEqual(first.stdout.readline().strip(), "got=True")
        second = self.run_child(name, "check")
        out, _ = second.communicate(timeout=60)
        self.assertEqual(out.strip(), "got=False")
        first.kill()
        first.wait(timeout=60)
        third = self.run_child(name, "check")
        out, _ = third.communicate(timeout=60)
        self.assertEqual(out.strip(), "got=True")


if __name__ == "__main__":
    unittest.main()
