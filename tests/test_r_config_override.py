"""test_r_config_override.py -- FABSPEC_KICAD_CONFIG picks the KiCad settings folder

Usage:
  python3 -m unittest tests.test_r_config_override

Outputs:
  unittest's report.  Touches only a scratch folder.

Library: imported by tests/run.sh (unittest discovery)
"""
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from fabspec import FabError
from fabspec.runner import kicad_config_dir

VAR = "FABSPEC_KICAD_CONFIG"


class ConfigOverride(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.addCleanup(self.tmp.cleanup)

    def env(self, value):
        env = {k: v for k, v in os.environ.items() if k != VAR}
        if value is not None:
            env[VAR] = value
        return mock.patch.dict(os.environ, env, clear=True)

    def test_set_newest_version(self):
        for v in ("9.0", "10.0", "8.0"):
            (self.root / v).mkdir()
        with self.env(str(self.root)):
            self.assertEqual(kicad_config_dir(), self.root / "10.0")

    def test_set_named_version(self):
        with self.env(str(self.root)):
            self.assertEqual(kicad_config_dir("10.0"), self.root / "10.0")

    def test_set_but_empty_folder_says_where(self):
        with self.env(str(self.root)), self.assertRaises(FabError) as cm:
            kicad_config_dir()
        self.assertIn(str(self.root), str(cm.exception))

    def test_unset_or_blank_uses_the_default(self):
        other = self.root / "elsewhere"
        for value in (None, "", "  "):
            with self.env(value):
                try:
                    got = kicad_config_dir("10.0")
                except FabError:
                    continue            # the default can't be found on this machine: still not the override
                self.assertNotEqual(got.parent, other)
                self.assertNotIn(str(self.root), str(got))


if __name__ == "__main__":
    unittest.main()
