"""test_i_standard_revision.py -- the title block and the drafting note name the standard alike

The drawing sheets print "DRAWING INTERPRETED PER 500-PG-8700.2.5<revision>" in the title block;
the note library's drafting note prints "DRAFTING: NASA/GSFC 500-PG-8700.2.5<revision>". Both must
name the same document and revision (issue 26), so a new revision is changed in both places.

Usage:
  python3 -m unittest tests.test_i_standard_revision      (from the plugin tree root, PYTHONPATH=.)
  tests/run.sh                        (runs every test file by discovery)

Outputs:
  unittest's report; nothing is written.

Library: imported by tests/run.sh (unittest discovery)
"""
import re
import tomllib
import unittest
from pathlib import Path

TREE = Path(__file__).resolve().parent.parent
# the title-block line is on the sheets that carry a "DRAWING INTERPRETED PER" text
SHEETS = ("500-PG-8700.2.5-B-dimensioned.kicad_wks", "500-PG-8700.2.5.kicad_wks")
STANDARD = re.compile(r"500-PG-\d+\.\d+\.\d+[A-Z]?")


def note_text():
    """The drafting option's choice for the GSFC standard: its label and text."""
    with open(TREE / "fabspec" / "library" / "options.toml", "rb") as fh:
        opts = tomllib.load(fh)["option"]
    for o in opts:
        for c in o.get("choice", []):
            if c.get("value") == "gsfc_500_pg_8700_2_5":
                return c
    raise AssertionError("no gsfc_500_pg_8700_2_5 choice in options.toml")


class StandardRevision(unittest.TestCase):
    def test_the_note_names_a_revision(self):
        c = note_text()
        self.assertEqual(c["label"], c["text"])
        self.assertRegex(c["text"], r"500-PG-8700\.2\.5[A-Z]$", "the note carries the revision letter")

    def test_every_sheet_names_the_standard_as_the_note_does(self):
        note = STANDARD.search(note_text()["text"]).group(0)
        for name in SHEETS:
            text = (TREE / "templates" / name).read_text(encoding="utf-8")
            line = re.search(r'\(tbtext "(DRAWING INTERPRETED PER(?:\\n| )[^"]*)"', text)
            self.assertIsNotNone(line, name)
            self.assertEqual(STANDARD.findall(line.group(1)), [note], name)


if __name__ == "__main__":
    unittest.main()
