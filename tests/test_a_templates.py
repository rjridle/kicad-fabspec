"""test_a_templates.py -- tests that the plugin's drawing sheets match what gen_wks.py generates

Tests for templates/: the plugin's drawing sheets match what gen_wks.py generates.

gen_wks.py lives in the repository that carries this tree (kicad/templates/
drawing_sheet_templates/); the tests skip when this tree is used on its own.

Usage:
  python3 -m unittest tests.test_a_templates      (from the plugin tree root, PYTHONPATH=.)
  tests/run.sh                        (runs every test file by discovery)

Outputs:
  unittest's report; scratch files only in temporary directories, removed afterwards.

Library: imported by tests/run.sh (unittest discovery)
"""
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

TREE = Path(__file__).resolve().parent.parent
GEN_DIR = TREE.parent / "templates" / "drawing_sheet_templates"
SHEETS = ("500-PG-8700.2.5-B-dimensioned.kicad_wks", "500-PG-8700.2.5-B-continuation.kicad_wks",
          "500-PG-8700.2.5.kicad_wks")


@unittest.skipUnless((GEN_DIR / "gen_wks.py").is_file(), "gen_wks.py is not next to this tree")
class TestSheetCopies(unittest.TestCase):
    def test_both_copies_are_identical(self):
        for n in SHEETS:
            with self.subTest(n):
                self.assertEqual((TREE / "templates" / n).read_bytes(), (GEN_DIR / n).read_bytes())

    def test_generator_reproduces_the_plugin_copies(self):
        with tempfile.TemporaryDirectory() as out:
            r = subprocess.run([sys.executable, "-I", str(GEN_DIR / "gen_wks.py"), out],
                               capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stderr)
            for n in SHEETS[:2]:
                with self.subTest(n):
                    self.assertEqual((Path(out) / n).read_bytes(), (TREE / "templates" / n).read_bytes())

    def test_sheets_are_crlf(self):
        for n in SHEETS:
            data = (TREE / "templates" / n).read_bytes()
            self.assertIn(b"\r\n", data, n)
            self.assertNotIn(b"\n", data.replace(b"\r\n", b""), n)


class TestTheme(unittest.TestCase):
    def test_theme_is_json(self):
        import json
        t = json.loads((TREE / "templates" / "colors" / "fab-drawing.json").read_text(encoding="utf-8"))
        self.assertEqual(t["meta"]["name"], "fab-drawing")


if __name__ == "__main__":
    unittest.main()
