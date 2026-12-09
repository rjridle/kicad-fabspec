"""test_l_stackup_hand_edit.py -- the stack-up hand-edit recipe in FORMAT.md puts it below the drill table (issue #6)

Runs without KiCad. Drafts a fixture board, puts the stack-up back where old drafts had it (a
fixed page position, no DT_BOTTOM name), then applies the recipe FORMAT.md gives ("Moving the
stack-up of an older drawing"): add DT_BOTTOM to [geometry] and write the stack-up's `at` y as
DT_BOTTOM + 16 + <n> * PITCH, <n> = the number of labels in its legend_primary. Checks, with the
drawing's own layout functions (Data.table_bottom, Data.pt), that
  * the old-position toml overlaps the drill table (so the test can fail);
  * the edited toml puts the stack-up's title below the drill table's bottom, the same distance
    under it as a new draft does, at the same place as a new draft.

Usage:
  python3 -m unittest tests.test_l_stackup_hand_edit      (from the plugin tree root, PYTHONPATH=.)
  tests/run.sh                                            (runs every test file by discovery)

Outputs:
  unittest's report; writes no file.

Library: imported by tests/run.sh (unittest discovery)
"""
import re
import tomllib
import unittest

from fabspec import drawing
from tests import boardfill
from tests.test_b_draft import board_text, make

OLD_Y = 60.0        # an old draft's fixed page y for the stack-up (the drill table runs further down)


def geometry_end(toml_text, line):
    """`line` as the last line of [geometry]: after the names the drill table's `at` uses (TX), as the recipe says."""
    m = re.search(r"(?m)^\[geometry\]\n(?:(?!\[).*\n)*?(?=\n*^\[)", toml_text)
    return toml_text[:m.end()].rstrip("\n") + "\n" + line + "\n" + toml_text[m.end():].lstrip("\n")


def recipe(toml_text):
    """FORMAT.md's recipe, step by step, applied to the text of a drawing toml."""
    d = tomllib.loads(toml_text)
    n = len(next(i for i in d["sheet1"] if i["type"] == "stackup").get("legend_primary", {}).get("labels", []))
    if not re.search(r"^DT_BOTTOM\s*=", toml_text, re.M):                       # step 1: the name
        toml_text = geometry_end(toml_text, "DT_BOTTOM = \"table_bottom('drill_table')\"\n")
    return re.sub(r'(?m)^(at = \["TX \+ 22", )[^\]]*\]', rf'\1"DT_BOTTOM + 16 + {n} * PITCH"]', toml_text, count=1)


class StackupHandEdit(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with boardfill.patch():
            cls.new, _ = make("rect")
        cls.old = re.sub(r'(?m)^DT_BOTTOM = .*\n', "", cls.new)
        cls.old = re.sub(r'(?m)^(at = \["TX \+ 22", )"DT_BOTTOM[^\]]*\]', rf"\g<1>{OLD_Y}]", cls.old, count=1)

    def layout(self, toml_text):
        """-> (stack-up title y, drill table bottom, stack-up at.x, stack-up at.y)."""
        d = tomllib.loads(toml_text)
        board = drawing.Board(board_text("rect").replace("\r\n", "\n"))
        draw = drawing.Draw(drawing.Out(drawing.PAPER["B"][0], dict(drawing.STYLE), mirror2=False))
        data = drawing.Data(board, d, drawing.PAPER["B"], draw)
        st = next(i for i in d["sheet1"] if i["type"] == "stackup")
        at = data.pt(st["at"])
        n_up = len(st.get("legend_primary", {}).get("labels", []))
        return at.y - 7.0 - n_up * data.ns["PITCH"], data.table_bottom(d, "drill_table"), at.x, at.y

    def test_old_position_overlaps_the_drill_table(self):
        self.assertNotIn("DT_BOTTOM", self.old.split("[notes]")[0])
        top, bottom, _, _ = self.layout(self.old)
        ntop, nbottom, _, _ = self.layout(self.new)
        self.assertLess(top, bottom)            # the title is inside the drill table's rows
        self.assertLess(top - bottom, ntop - nbottom)       # the unedited toml misses the margin a new draft gets

    def test_recipe_puts_it_below_the_drill_table_as_a_new_draft_does(self):
        edited = recipe(self.old)
        top, bottom, x, y = self.layout(edited)
        ntop, nbottom, nx, ny = self.layout(self.new)
        self.assertGreater(top, bottom)
        self.assertAlmostEqual(top - bottom, ntop - nbottom, places=2)     # the margin a new draft gets
        self.assertAlmostEqual(y, ny, places=2)
        self.assertEqual(x, nx)


if __name__ == "__main__":
    unittest.main()
