"""test_c_move.py -- a drafted drawing follows a board that is moved

For each board test_b_draft drafts (rect, round, arcs) and, when FABSPEC_TEST_BOARDS is set,
each Trailblazer board (copied to a scratch folder with its fab_drawing.toml removed): draft
it, uncomment the TODO items (so their formulas are tested too), draw it (board A), move the
board with tests/boardmove.py and draw the same toml again (board B).  Every drawing item must
move by the board's delta, or stay: the items that stay are the sheet furniture (the notes,
the drill table, the stack-up, the Design Data Table, the list of material).  Nothing may be
changed or unpaired.  Also tests boardmove: shifting back gives the original bytes, the board
facts move by exactly the delta, and the view-clearance check stops a board moved into the
notes column.

Usage:
  python3 -m unittest tests.test_c_move       (from the plugin tree root, PYTHONPATH=.)
  FABSPEC_TEST_BOARDS=DIR tests/run.sh       (DIR holds the Trailblazer board folders)

Outputs:
  unittest's report; scratch copies only in temporary directories, removed afterwards.

Library: imported by tests/run.sh (unittest discovery)
"""
import os
import re
import shutil
import tempfile
import tomllib
import unittest
from pathlib import Path
from unittest import mock

from fabspec import FabError, draft, drawing, facts
from tests import boardfill, boardmove

FX = Path(__file__).resolve().parent / "fixtures" / "b"
BOARDS = os.environ.get("FABSPEC_TEST_BOARDS", "")
PRESET = "nasa-gsfc-class3a-space"
FIXTURES = ("rect", "round", "arcs")
DELTAS = [(2.54, 5.08), (-5.08, 0.0), (-2.54, -5.08), (5.08, 0.0)]       # tried in this order
FURNITURE = {"notes", "drill_table", "stackup", "ddt", "list_of_material"}


def read(p):
    with open(p, encoding="utf-8", newline="") as fh:
        return fh.read()


def uncomment_todo(text):
    """The toml with the commented-out TODO items switched on."""
    a = re.search(r"^# -+ TODO \(sheet 1\)$", text, re.M).start()
    b = re.search(r"^# -+ sheet 2$", text, re.M).start()
    body = re.sub(r"^# (\[\[sheet1\]\]|[a-z_]+ = .*)$", r"\1", text[a:b], flags=re.M)
    return text[:a] + body + text[b:]


def draw(data, raw, pcb):
    """-> (board text, {uuid: toml group}) for the toml `data` drawn on the board `raw`."""
    groups = {}
    real = drawing.render_item

    def spy(dr, d, notes, sh, it):
        n = len(dr.o.items)
        real(dr, d, notes, sh, it)
        for s in dr.o.items[n:]:
            for u in re.findall(r'\(uuid "([^"]+)"\)', s):
                groups[u] = it.get("group")

    with mock.patch.object(drawing, "render_item", spy):
        out, _ = drawing.edit_text(data, raw, pcb)
    return out, groups


class Scratch(unittest.TestCase):
    def setUp(self):
        # the fixture boards are read in place or rewritten after the copy, so their unset Board Setup
        # settings are filled by the mock; the Trailblazer copies are patched in their stackup (folder())
        self.enterContext(boardfill.patch())

    def folder(self, src, name, pcb_name=None):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        dst = Path(tmp.name) / name
        shutil.copytree(src, dst, ignore=shutil.ignore_patterns("fab_drawing.toml", "analysis", "datasheets", "*.png",
                                                              "*.pdf", "heritage_pics", "_sourcing", "PADS", "docs"))
        (dst / "fabrication").mkdir(exist_ok=True)
        shutil.copyfile(Path(draft.__file__).resolve().parent.parent / "templates" / draft.WKS,
                        dst / "fabrication" / draft.WKS)
        for t in (dst / "fabrication").glob("fab_drawing.toml"):
            t.unlink()
        return boardfill.fill_file(dst / (pcb_name or name + ".kicad_pcb"))   # the copy states what Board Setup leaves unset


def trailblazer():
    if not BOARDS or not Path(BOARDS).is_dir():
        return []
    return sorted(p for p in Path(BOARDS).iterdir() if (p / (p.name + ".kicad_pcb")).is_file())


class Shift(Scratch):
    def boards(self):
        return [FX / n / f"{n}.kicad_pcb" for n in FIXTURES + ("offsheet",)] + \
               sorted((Path(__file__).resolve().parent / "fixtures" / "a").glob("*.kicad_pcb")) + \
               [p / (p.name + ".kicad_pcb") for p in trailblazer()]

    def test_shifting_back_gives_the_same_bytes(self):
        for pcb in self.boards():
            raw = read(pcb)
            for dx, dy in ((2.54, 5.08), (-5.08, 0), (0.1234, -17.5)):
                if pcb.parent.name in FIXTURES + ("offsheet",) and dx == 0.1234:
                    continue                     # a padded file keeps 4 places: a 4-place delta is ambiguous
                with self.subTest(pcb.name, dx=dx, dy=dy):
                    moved = boardmove.shift(raw, dx, dy)
                    self.assertNotEqual(moved, raw)
                    self.assertEqual(boardmove.shift(moved, -dx, -dy), raw)

    def test_only_numbers_change(self):
        raw = read(FX / "rect" / "rect.kicad_pcb")
        moved = boardmove.shift(raw, 2.54, 5.08)
        num = re.compile(r"-?\d+(?:\.\d+)?")
        self.assertEqual(num.sub("#", moved), num.sub("#", raw))

    def test_the_facts_move_by_exactly_the_delta(self):
        for pcb in self.boards():
            raw = read(pcb).replace("\r\n", "\n")
            if "(footprint" not in raw:
                continue
            for dx, dy in ((2.54, 5.08), (-5.08, 0.0)):
                with self.subTest(pcb.name, dx=dx, dy=dy):
                    a = drawing.Board(raw)
                    b = drawing.Board(boardmove.shift(raw, dx, dy))

                    def same(p, q):
                        self.assertAlmostEqual(q[0] - p[0], dx, places=6)
                        self.assertAlmostEqual(q[1] - p[1], dy, places=6)
                    for i in range(4):
                        self.assertAlmostEqual(b.edge_bbox[i] - a.edge_bbox[i], dx if i % 2 == 0 else dy, places=6)
                    same(a.centre, b.centre)
                    self.assertEqual(sorted(a.footprints), sorted(b.footprints))
                    for ref, fp in a.footprints.items():
                        same(fp.pos, b.footprints[ref].pos)
                        for p, q in zip(fp.pads, b.footprints[ref].pads):
                            same(p.pos, q.pos)
                    self.assertEqual(len(a.vias), len(b.vias))
                    for p, q in zip(a.vias, b.vias):
                        same(p.pos, q.pos)
                    for p, q in zip(a.edge_arcs, b.edge_arcs):
                        same(p.c, q.c)
                    ha, hb = (facts.read(x.root)["holes"]() for x in (a, b))
                    self.assertEqual(len(ha), len(hb))
                    for p, q in zip(ha, hb):
                        same(p.pos, q.pos)
                    if "(aux_axis_origin" in raw:
                        same(a.origin, b.origin)
                    else:
                        self.assertEqual(tuple(a.origin), tuple(b.origin))        # nothing to move

    def test_a_footprint_s_children_are_relative(self):
        """the board bytes: pads, fp_* items and properties are not shifted, only the footprint's (at)"""
        raw = read(FX / "rect" / "rect.kicad_pcb")
        moved = boardmove.shift(raw, 10, 20)
        a, b = drawing.parse(raw.replace("\r\n", "\n")), drawing.parse(moved.replace("\r\n", "\n"))
        for fa, fb in zip(drawing.kids(a, "footprint"), drawing.kids(b, "footprint")):
            self.assertNotEqual(drawing.kid(fa, "at"), drawing.kid(fb, "at"))
            for name in ("pad", "property", "fp_line", "fp_text"):
                self.assertEqual(drawing.kids(fa, name), drawing.kids(fb, name))

    def test_compare_cli(self):
        import contextlib
        import io
        pcb = FX / "rect" / "rect.kicad_pcb"
        raw = read(pcb)
        text = draft.draft(pcb, PRESET, "2026-01-02")
        data = tomllib.loads(text)
        a, _ = drawing.edit_text(data, raw, pcb)
        b, _ = drawing.edit_text(data, boardmove.shift(raw, 2.54, 5.08), pcb)
        with tempfile.TemporaryDirectory() as tmp:
            pa, pb, po = (Path(tmp) / n for n in ("a.kicad_pcb", "b.kicad_pcb", "o.kicad_pcb"))
            pa.write_text(a, encoding="utf-8", newline="")
            pb.write_text(b, encoding="utf-8", newline="")
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                self.assertEqual(boardmove.main(["compare", str(pa), str(pb), "--expect", "2.54", "5.08"]), 0)
                self.assertEqual(boardmove.main(["compare", str(pa), str(pb), "--expect", "1", "5.08"]), 1)
                self.assertEqual(boardmove.main(["shift", str(pa), str(po), "2.54", "5.08"]), 0)
            self.assertIn("moved by the expected delta:", out.getvalue())
            self.assertIn("stayed:", out.getvalue())
            self.assertEqual(read(po), boardmove.shift(a, 2.54, 5.08))

    def test_shift_in_place_keeps_the_board(self):
        """boardmove.py shift X X ... reads X completely before it opens X for writing"""
        raw = read(FX / "rect" / "rect.kicad_pcb")
        with tempfile.TemporaryDirectory() as tmp:
            x = Path(tmp) / "x.kicad_pcb"
            x.write_text(raw, encoding="utf-8", newline="")
            self.assertEqual(boardmove.main(["shift", str(x), str(x), "7.62", "-2.54"]), 0)
            self.assertGreater(len(read(x)), 0)
            self.assertEqual(read(x), boardmove.shift(raw, 7.62, -2.54))
            self.assertEqual(boardmove.main(["shift", str(x), str(x), "-7.62", "2.54"]), 0)
            self.assertEqual(read(x), raw)


class Follows(Scratch):
    """The drafted drawing, every TODO item on, follows a moved board."""

    def check(self, pcb):
        raw = read(pcb)
        try:
            text = draft.draft(pcb, PRESET, "2026-01-02")
        except FabError as e:                      # a board not placed on the sheet: make the move the gate asks for
            m = re.search(r"move it by \(([-\d.]+), ([-\d.]+)\) mm", str(e))
            if not m:
                raise
            raw = boardmove.shift(raw, m.group(1), m.group(2))
            with open(pcb, "w", encoding="utf-8", newline="") as fh:
                fh.write(raw)
            text = draft.draft(pcb, PRESET, "2026-01-02")
        text = uncomment_todo(text)
        data = tomllib.loads(text)
        a, groups = draw(data, raw, pcb)
        done = 0
        for dx, dy in DELTAS:
            if done == 2:
                break
            try:
                b, groups_b = draw(data, boardmove.shift(raw, dx, dy), pcb)
            except FabError as e:
                self.assertIn("check failed: X0 - ", str(e))                    # the view-clearance check
                continue
            done += 1
            with self.subTest(pcb=pcb.name, delta=(dx, dy)):
                self.assertEqual(groups, groups_b)
                s2 = boardmove.sheet2_delta(a, dx, dy)
                self.assertEqual(s2, (dx, dy))                                  # the draft views sheet 2 from the primary side
                moved, stayed, other = boardmove.classify(boardmove.displacements(a, b), (dx, dy), s2)
                self.assertEqual([boardmove._line(i) + " " + str(groups.get(i.uuid)) for i in other], [])
                self.assertTrue(moved)
                self.assertEqual({groups.get(i.uuid, "outline") for i in stayed} - FURNITURE, set())
                moved_groups = {groups.get(i.uuid, "outline") for i in moved}
                self.assertEqual(moved_groups & FURNITURE, set())
                self.assertTrue({"outline", "outline_dims", "view_titles"} <= moved_groups, moved_groups)
                self.assertTrue({"notes", "drill_table"} <= {groups.get(i.uuid) for i in stayed})
                for g in {"datums", "fcf", "hole_tags"} & {it.get("group") for it in data["sheet1"]}:
                    self.assertIn(g, moved_groups)
        self.assertGreaterEqual(done, 1, "no delta keeps the board inside the view-clearance check")

    def test_fixtures(self):
        for n in FIXTURES:
            with self.subTest(n):
                self.check(self.folder(FX / n, n))

    def test_trailblazer_boards(self):
        boards = trailblazer()
        if not boards:
            self.skipTest("set FABSPEC_TEST_BOARDS to a folder of boards")
        for p in boards:
            with self.subTest(p.name):
                self.check(self.folder(p, p.name))

    def test_a_hole_with_no_unique_footprint_is_an_offset_from_a_board_feature(self):
        """pads of footprints that share a reference: an offset from a unique footprint, else from C"""
        for rename, anchor in ((lambda t: t.replace('"Reference" "H2"', '"Reference" "H1"'), "fp('"),
                               (lambda t: re.sub(r'"Reference" "[A-Z]+\d+"', '"Reference" "X1"', t), "C + ")):
            with self.subTest(anchor=anchor):
                pcb = self.folder(FX / "rect", "rect")
                with open(pcb, "w", encoding="utf-8", newline="") as fh:
                    fh.write(rename(read(FX / "rect" / "rect.kicad_pcb")))
                text = uncomment_todo(draft.draft(pcb, PRESET, "2026-01-02"))
                tips = [it["tip"] for it in tomllib.loads(text)["sheet1"]       # the hole tags' leaders (#77)
                        if it.get("group") == "hole_tags" and it["type"] == "leader"]
                self.assertTrue(any(t.startswith("(" + anchor) for t in tips), tips)
                self.assertEqual([ln for ln in text.splitlines() if re.search(r'"P\(-?\d+\.\d+, -?\d+\.\d+\)', ln)], [])
                self.check(pcb)

    def test_a_mirrored_sheet_2_follows_the_board_by_the_same_stored_delta(self):
        """sheet2_view = "secondary": drawing.py stores a sheet-2 item at W - u, so an item at m(C) is
        stored at C and moves by (dx, dy); the minus sign of a mirrored sheet is only in the plot"""
        pcb = self.folder(FX / "rect", "rect")
        raw = read(pcb)
        text = uncomment_todo(draft.draft(pcb, PRESET, "2026-01-02"))
        self.assertIn('sheet2_view = "primary"', text)
        head, tail = text.split("[[sheet2]]", 1)
        text = head.replace('sheet2_view = "primary"', 'sheet2_view = "secondary"') + \
            "[[sheet2]]" + tail.replace('"C.x"', '"m(C).x"').replace('"VT"', '"m(C).x"')
        data = tomllib.loads(text)
        a, groups = draw(data, raw, pcb)
        self.assertRegex(a, r"\(justify[^)]*mirror")                       # sheet 2 really is the mirrored view
        for dx, dy in ((2.54, 5.08), (-2.54, -5.08)):
            with self.subTest(delta=(dx, dy)):
                b, _ = draw(data, boardmove.shift(raw, dx, dy), pcb)
                s2 = boardmove.sheet2_delta(a, dx, dy)
                self.assertEqual(s2, (dx, dy))
                items = boardmove.displacements(a, b)
                moved, stayed, other = boardmove.classify(items, (dx, dy), s2)
                self.assertEqual([boardmove._line(i) for i in other], [])
                eco = [i for i in items if i.layer == "Eco1.User"]
                self.assertTrue(eco)
                self.assertEqual({groups.get(i.uuid, "outline") for i in moved if i.layer == "Eco1.User"},
                                 {"outline", "view_titles"})
                self.assertEqual({groups.get(i.uuid, "outline") for i in stayed if i.layer == "Eco1.User"}, {"ddt"})
                # the reading-frame delta (-dx, dy) is the wrong one for the stored board
                wrong = boardmove.classify(items, (dx, dy), (-dx, dy))[2]
                self.assertEqual({i.layer for i in wrong}, {"Eco1.User"})

    def test_a_board_moved_into_the_notes_column_stops_the_run(self):
        pcb = FX / "rect" / "rect.kicad_pcb"
        raw = read(pcb)
        data = tomllib.loads(draft.draft(pcb, PRESET, "2026-01-02"))
        for dx, dy in ((-200.0, 0.0), (200.0, 0.0), (0.0, -150.0)):
            with self.subTest(dx=dx, dy=dy):
                with self.assertRaises(FabError) as cm:
                    drawing.edit_text(data, boardmove.shift(raw, dx, dy), pcb)
                self.assertIn("check failed", str(cm.exception))


if __name__ == "__main__":
    unittest.main()
