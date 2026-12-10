"""test_n_older_stackup.py -- an older drawing's stack-up that meets the drill table is warned about and can be moved (issue #72)

Runs without KiCad.  Drafts a fixture board, puts the stack-up back where old drafts had it (a fixed
page position, no DT_BOTTOM name, as tests/test_l_stackup_hand_edit.py does), and checks
  * the warning: an older toml whose stack-up overlaps the drill table, or sits closer than the
    draft's 16 mm top margin, gets it (in the drawing's stack-up sentences, so in the log and the
    window); a fresh draft, a toml already using DT_BOTTOM, and one with no drill table get none;
  * the fix (older_stackup.fix_text / fix_file): the same stack-up position as a new draft, no
    other line of the file changed, comments and line endings kept, nothing written when there is
    nothing to fix, and a refusal (the file untouched) when the toml is not laid out as the edit expects.

Usage:
  python3 -m unittest tests.test_n_older_stackup      (from the plugin tree root, PYTHONPATH=.)
  tests/run.sh                                        (runs every test file by discovery)

Outputs:
  unittest's report; the file tests write only into a temporary folder.

Library: imported by tests/run.sh (unittest discovery)
"""
import difflib
import re
import tempfile
import tomllib
import unittest
from pathlib import Path

from fabspec import FabError, draft, drawing, older_stackup
from tests import boardfill
from tests.test_b_draft import FX, board_text, make

PCB = FX / "rect" / "rect.kicad_pcb"
AT = r'(?m)^(at = \["TX \+ 22", )[^\]]*\]'


def stackup_y(toml_text):
    """-> (the stack-up's `at` y on the page, the drill table's bottom), by the drawing's own layout functions."""
    d = tomllib.loads(toml_text)
    board = drawing.Board(board_text("rect").replace("\r\n", "\n"))
    draw = drawing.Draw(drawing.Out(drawing.PAPER["B"][0], dict(drawing.STYLE), mirror2=False))
    data = drawing.Data(board, d, drawing.PAPER["B"], draw)
    st = next(i for i in d["sheet1"] if i["type"] == "stackup")
    return data.pt(st["at"]).y, data.table_bottom(d, "drill_table")


def drawn(toml_text):
    """-> the stack-up sentences the drawing of `toml_text` on the fixture board says (edit_text's `said`)."""
    said = []
    drawing.edit_text(tomllib.loads(toml_text), board_text("rect"), PCB, toml_text, said)
    return said


def changed_lines(a, b):
    """-> (the lines only `a` has, the lines only `b` has)."""
    gone, new = [], []
    for ln in difflib.ndiff(a.splitlines(), b.splitlines()):
        if ln.startswith("- "):
            gone.append(ln[2:])
        elif ln.startswith("+ "):
            new.append(ln[2:])
    return gone, new


class OlderStackup(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.fill = boardfill.patch()
        cls.fill.start()                    # the fixture board leaves Board Setup facts unset, as test_b_draft fills them
        cls.addClassCleanup(cls.fill.stop)
        cls.new, _ = make("rect")
        cls.new = cls.new.replace("\r\n", "\n")
        cls.old = re.sub(r'(?m)^DT_BOTTOM = .*\n', "", cls.new)
        cls.old = re.sub(AT, r"\g<1>60.0]", cls.old, count=1)      # an old draft's fixed y, inside the drill table
        _, cls.bottom = stackup_y(cls.new)

    def near(self, clearance):
        """The old toml with the stack-up's y set so its title is `clearance` mm below the drill table (DT_BOTTOM absent)."""
        d = tomllib.loads(self.new)
        st = next(i for i in d["sheet1"] if i["type"] == "stackup")
        n = len(st.get("legend_primary", {}).get("labels", []))
        y = self.bottom + clearance + older_stackup.TITLE_UP + n * drawing.LINE * drawing.STYLE["TXT"]
        return re.sub(AT, rf"\g<1>{y!r}]", self.old, count=1)

    # ---- the warning
    def test_margin_is_the_drafts(self):
        self.assertEqual(older_stackup.GAP, draft.MARGIN[1])

    def test_format_section_exists(self):
        with open(Path(drawing.__file__).parent.parent / "FORMAT.md", encoding="utf-8") as fh:
            self.assertIn("## " + older_stackup.SECTION, fh.read())

    def test_overlapping_older_toml_is_warned_about(self):
        rows = older_stackup.find(PCB, self.old)
        self.assertEqual([(r[0], r[1]) for r in rows], [("sheet1", next(
            i for i, it in enumerate(tomllib.loads(self.old)["sheet1"]) if it["type"] == "stackup"))])
        self.assertLess(rows[0][2], 0)                     # the title is inside the table's rows
        said = [s for s in drawn(self.old) if "meets the drill table" in s]
        self.assertEqual(len(said), 1)
        self.assertTrue(said[0].startswith("warning: "))
        self.assertIn(f'FORMAT.md, "{older_stackup.SECTION}"', said[0])
        self.assertIn("inside the drill table", said[0])

    def test_close_but_clear_older_toml_is_warned_about(self):
        toml_text = self.near(4.0)                          # below the table, but under the 9 mm a draft leaves
        rows = older_stackup.find(PCB, toml_text)
        self.assertEqual(len(rows), 1)
        self.assertAlmostEqual(rows[0][2], 4.0, places=2)
        self.assertIn("only 4.0 mm below the drill table", older_stackup.warning(rows))
        self.assertTrue(any("meets the drill table" in s for s in drawn(toml_text)))

    def test_the_margin_a_draft_leaves_is_not_warned_about(self):
        self.assertEqual(older_stackup.find(PCB, self.near(older_stackup.GAP - older_stackup.TITLE_UP)), [])
        self.assertNotEqual(older_stackup.find(PCB, self.near(older_stackup.GAP - older_stackup.TITLE_UP - 0.1)), [])

    def test_fresh_draft_gets_no_warning(self):
        self.assertEqual(older_stackup.find(PCB, self.new), [])
        self.assertFalse([s for s in drawn(self.new) if "drill table" in s])

    def test_no_drill_table_no_warning(self):
        d = tomllib.loads(self.old)
        no_table = dict(d, sheet1=[it for it in d["sheet1"] if it.get("group") != "drill_table"])
        data = drawing.Data(drawing.Board(board_text("rect").replace("\r\n", "\n")), d, drawing.PAPER["B"],
                            drawing.Draw(drawing.Out(drawing.PAPER["B"][0], dict(drawing.STYLE), mirror2=False)))
        self.assertEqual(older_stackup.check(no_table, set(), False, data), [])
        self.assertEqual(len(older_stackup.check(d, set(), False, data)), 1)
        self.assertEqual(older_stackup.check(d, {"drill_table", "stackup"}, False, data), [])    # switched off: not drawn

    # ---- the fix
    def test_fix_gives_a_new_drafts_position_and_changes_no_other_line(self):
        rows = older_stackup.find(PCB, self.old)
        fixed = older_stackup.fix_text(self.old, rows)
        y, bottom = stackup_y(fixed)
        ny, nbottom = stackup_y(self.new)
        self.assertAlmostEqual(y, ny, places=2)
        self.assertAlmostEqual(y - bottom, ny - nbottom, places=2)
        self.assertEqual(older_stackup.find(PCB, fixed), [])
        self.assertFalse([s for s in drawn(fixed) if "drill table" in s])
        self.assertEqual(tomllib.loads(fixed)["geometry"]["DT_BOTTOM"], "table_bottom('drill_table')")
        gone, new = changed_lines(self.old, fixed)
        self.assertEqual(len(gone), 1)
        self.assertTrue(gone[0].startswith('at = ["TX + 22", '))
        self.assertEqual(len(new), 2)
        self.assertIn('DT_BOTTOM = "table_bottom(\'drill_table\')"', new)
        self.assertEqual(len(fixed.splitlines()), len(self.old.splitlines()) + 1)

    def test_fix_matches_the_hand_edit_recipe(self):
        from tests.test_l_stackup_hand_edit import recipe
        rows = older_stackup.find(PCB, self.old)
        self.assertEqual(tomllib.loads(older_stackup.fix_text(self.old, rows)), tomllib.loads(recipe(self.old)))

    def test_fix_near_miss_with_the_name_already_there(self):
        near = older_stackup.fix_text(self.old, older_stackup.find(PCB, self.old)).replace(
            "DT_BOTTOM + 16", "DT_BOTTOM + 5")                  # DT_BOTTOM is used, but the y is too small
        rows = older_stackup.find(PCB, near)
        self.assertEqual(len(rows), 1)
        fixed = older_stackup.fix_text(near, rows)
        gone, new = changed_lines(near, fixed)
        self.assertEqual((len(gone), len(new)), (1, 1))        # no second DT_BOTTOM line
        self.assertEqual(older_stackup.find(PCB, fixed), [])
        self.assertEqual(fixed.count("DT_BOTTOM ="), 1)

    def test_fix_twice_changes_nothing(self):
        fixed = older_stackup.fix_text(self.old, older_stackup.find(PCB, self.old))
        self.assertEqual(older_stackup.fix_text(fixed, older_stackup.find(PCB, fixed)), fixed)
        self.assertEqual(older_stackup.fix_text(self.old, []), self.old)

    def test_fix_file_keeps_crlf_and_comments(self):
        text = self.old.replace("\n", "\r\n")
        text = re.sub(AT, lambda m: "# the stack-up\r\n" + m.group(0).rstrip() + "   # kept\r\n", text, count=1, flags=re.M)
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "fab_drawing.toml"
            p.write_bytes(text.encode("utf-8"))
            rows = older_stackup.find(PCB, text)
            self.assertTrue(older_stackup.fix_file(p, rows))
            out = p.read_bytes().decode("utf-8")
            self.assertEqual(out.count("\n"), out.count("\r\n"))
            self.assertIn("# the stack-up\r\n", out)
            self.assertRegex(out, r'at = \["TX \+ 22", "DT_BOTTOM \+ 16 \+ \d+ \* PITCH"\]   # kept\r\n')
            gone, new = changed_lines(text, out)
            self.assertEqual((len(gone), len(new)), (1, 2))
            before = p.stat().st_mtime_ns
            self.assertFalse(older_stackup.fix_file(p, older_stackup.find(PCB, out)))      # nothing to fix: not written
            self.assertEqual(p.stat().st_mtime_ns, before)
            self.assertFalse(list(Path(tmp).glob("*.tmp")))

    # ---- layouts the edit must handle or refuse (no board needed: rows are given)
    ROWS = [("sheet1", 0, -1.0)]

    def test_no_geometry_table_gets_one(self):
        text = '[[sheet1]]\ntype = "stackup"\nat = [350.0, 72.0]\n'
        out = older_stackup.fix_text(text, self.ROWS)
        self.assertEqual(tomllib.loads(out), {"sheet1": [{"type": "stackup", "at": [350.0, "DT_BOTTOM + 16 + 0 * PITCH"]}],
                                              "geometry": {"DT_BOTTOM": "table_bottom('drill_table')"}})

    def test_multiline_at_and_legend_lines(self):
        text = ('[geometry]\nTX = 247\n# note\n\n[[sheet1]]\ntype = "stackup"\nat = [\n  350.0,\n  72.0,\n]\n'
                'legend_primary = { labels = ["A", "B"] }\n')
        out = older_stackup.fix_text(text, self.ROWS)
        self.assertEqual(tomllib.loads(out)["sheet1"][0]["at"], [350.0, "DT_BOTTOM + 16 + 2 * PITCH"])
        self.assertIn("TX = 247\nDT_BOTTOM = ", out)
        self.assertIn("  350.0,\n", out)

    def test_a_toml_not_laid_out_as_expected_is_refused_and_unchanged(self):
        for text in ('sheet1 = [{type = "stackup", at = [350.0, 72.0]}]\n',                    # inline: no [[sheet1]]
                     '[[sheet1]]\ntype = "stackup"\nat = "P(350, 72)"\n',                      # not [x, y]
                     '[[sheet1]]\ntype = "view"\nat = [350.0, 72.0]\n',                        # not a stack-up
                     'geometry = {TX = 1}\n[[sheet1]]\ntype = "stackup"\nat = [350.0, 72.0]\n'):   # inline geometry
            with self.subTest(text=text), self.assertRaises(FabError):
                older_stackup.fix_text(text, self.ROWS)


if __name__ == "__main__":
    unittest.main()
