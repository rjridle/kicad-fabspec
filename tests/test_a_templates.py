"""test_a_templates.py -- tests of the plugin's own drawing sheets and colour theme in templates/

The sheets in templates/ are the plugin's own files (no generator feeds them): they must be
CRLF, as KiCad writes .kicad_wks, and the colour theme must be JSON with the name plot.py asks for.

Usage:
  python3 -m unittest tests.test_a_templates      (from the plugin tree root, PYTHONPATH=.)
  tests/run.sh                        (runs every test file by discovery)

Outputs:
  unittest's report; nothing is written.

Library: imported by tests/run.sh (unittest discovery)
"""
import unittest
from pathlib import Path

TREE = Path(__file__).resolve().parent.parent
SHEETS = ("500-PG-8700.2.5-B-dimensioned.kicad_wks", "500-PG-8700.2.5-B-continuation.kicad_wks",
          "500-PG-8700.2.5.kicad_wks")


class TestSheets(unittest.TestCase):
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
