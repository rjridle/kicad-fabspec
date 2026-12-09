"""test_j_readonly.py -- a read-only or locked destination: the right message, no leftover .tmp (issue #61)

Runs without KiCad.  Windows raises PermissionError from os.replace for both a read-only file and a
file another program holds open; here os.replace is made to raise it, and the destination's own
read-only attribute is set with chmod (which Windows maps to the attribute), so no Windows-only call
is needed.  Covers `spec._replace_text` (fab_drawing.toml) and `runner.replace_file`.

Usage:
  python3 -m unittest tests.test_j_readonly      (from the plugin tree root, PYTHONPATH=.)
  tests/run.sh                                   (runs every test file by discovery)

Outputs:
  unittest's report; writes only in temporary folders.

Library: imported by tests/run.sh (unittest discovery)
"""
import os
import stat
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from fabspec import FabError, runner, spec


def _denied(*a, **k):
    raise PermissionError(13, "Permission denied")


class WriteDenied(unittest.TestCase):
    def setUp(self):
        td = tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        self.dir = Path(td.name)
        self.dst = self.dir / "fab_drawing.toml"
        self.dst.write_text("[spec]\n", encoding="utf-8")
        self.addCleanup(lambda: self.dst.exists() and os.chmod(self.dst, stat.S_IWRITE | stat.S_IREAD))

    def read_only(self):
        os.chmod(self.dst, stat.S_IREAD)

    def spec_write(self):
        spec._replace_text(self.dst, "[spec]\nx = 1\n")

    def runner_write(self):
        src = self.dir / "new.toml"
        src.write_text("new\n", encoding="utf-8")
        runner.replace_file(src, self.dst)

    def check(self, write, leftover, read_only):
        if read_only:
            self.read_only()
        with mock.patch("os.replace", _denied), mock.patch("shutil.copyfile", _denied):
            with self.assertRaises(FabError) as cm:
                write()
        msg = str(cm.exception)
        if read_only:
            self.assertIn("read-only", msg)
            self.assertIn("Properties > Read-only", msg)
            self.assertNotIn("another program", msg)
        else:
            self.assertIn("is open in another program: close it", msg)
            self.assertNotIn("read-only", msg)
        self.assertFalse(leftover.exists(), f"{leftover.name} left behind")
        self.assertEqual(self.dst.read_text(encoding="utf-8"), "[spec]\n")

    def test_spec_read_only(self):
        self.check(self.spec_write, self.dir / "fab_drawing.toml.tmp", True)

    def test_spec_locked(self):
        self.check(self.spec_write, self.dir / "fab_drawing.toml.tmp", False)

    def test_runner_read_only(self):
        self.check(self.runner_write, self.dir / "new.toml", True)

    def test_runner_locked(self):
        self.check(self.runner_write, self.dir / "new.toml", False)

    def test_runner_copy_fallback_read_only(self):
        """os.replace fails with another OSError (other file system), the copy is then denied."""
        self.read_only()
        src = self.dir / "new.toml"
        src.write_text("new\n", encoding="utf-8")
        with mock.patch("os.replace", side_effect=OSError(18, "cross-device")), \
                mock.patch("shutil.copyfile", _denied):
            with self.assertRaises(FabError) as cm:
                runner.replace_file(src, self.dst)
        self.assertIn("read-only", str(cm.exception))
        self.assertFalse(src.exists())

    def test_spec_other_error_cleans_up(self):
        with mock.patch("os.replace", side_effect=OSError(28, "No space left on device")):
            with self.assertRaises(FabError) as cm:
                self.spec_write()
        self.assertIn("No space left", str(cm.exception))
        self.assertFalse((self.dir / "fab_drawing.toml.tmp").exists())

    def test_success_leaves_no_tmp(self):
        self.spec_write()
        self.assertEqual(self.dst.read_text(encoding="utf-8"), "[spec]\nx = 1\n")
        self.assertEqual(sorted(p.name for p in self.dir.iterdir()), ["fab_drawing.toml"])


if __name__ == "__main__":
    unittest.main()
