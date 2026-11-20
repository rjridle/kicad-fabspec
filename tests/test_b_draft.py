"""test_b_draft.py -- tests for fabspec.facts and fabspec.draft: facts, the placement gate, clean drafts

Tests for fabspec.facts and fabspec.draft: board facts, the placement gate, and drafts that

run clean through drawing.edit_text.

Uses the boards in tests/fixtures/b/ (made by tests/fixtures/b/make_fixtures.py from a template
board): rect (chamfers, a slot), round (circular outline, a cut-out), arcs (corner arcs, a
blind via) and offsheet (rect centred on the origin, off the B sheet).

Usage:
  python3 -m unittest tests.test_b_draft      (from the plugin tree root, PYTHONPATH=.)
  tests/run.sh                        (runs every test file by discovery)

Outputs:
  unittest's report; scratch files only in temporary directories, removed afterwards.

Library: imported by tests/run.sh (unittest discovery)
"""
import re
import shutil
import tempfile
import tomllib
import types
import unittest
from pathlib import Path

from fabspec import FabError
from fabspec import draft, drawing, facts
from tests import boardfill

TREE = Path(__file__).resolve().parent.parent
FX = Path(__file__).resolve().parent / "fixtures" / "b"
WKS_DIR = TREE / "templates"
PRESET = "nasa-gsfc-class3a-space"
TODAY = "2026-01-02"
GOOD = ("rect", "round", "arcs")


def board_text(name):
    with open(FX / name / f"{name}.kicad_pcb", encoding="utf-8", newline="") as fh:
        return fh.read()


def make(name):
    """-> (toml text, report lines) for fixture `name`."""
    lines = []
    text = draft.draft(FX / name / f"{name}.kicad_pcb", PRESET, TODAY, lines.append)
    return text, lines


class Facts(unittest.TestCase):
    def setUp(self):
        self.f = facts.read(drawing.parse(board_text("rect").replace("\r\n", "\n")))

    def test_holes(self):
        hs = self.f["holes"]()
        self.assertEqual(len(hs), 4 + 4 + 1 + 6)
        pads = [h for h in hs if not h.via]
        self.assertEqual([h.ref for h in pads[:4]], ["H1", "H2", "H3", "H4"])
        self.assertTrue(all(not h.plated for h in pads[:4]))
        slot = next(h for h in hs if h.ref == "J2")
        self.assertEqual((slot.drill, slot.slot, slot.plated), (1.0, 2.0, True))
        vias = [h for h in hs if h.via]
        self.assertEqual(len(vias), 6)
        self.assertTrue(all(v.kind == "through" for v in vias))

    def test_count_holes(self):
        c = self.f["count_holes"]
        self.assertEqual(c(3.2), 4)
        self.assertEqual(c(3.2, plated=True), 0)
        self.assertEqual(c(1.0), 5)
        self.assertEqual(c(1.0, slot=False), 4)
        self.assertEqual(c(1.0, slot=2.0), 1)
        self.assertEqual(c(0.3, via=True), 6)
        self.assertEqual(c(0.3, via=False), 0)

    def test_stackup(self):
        st = self.f["stackup"]
        self.assertEqual(sum(1 for ly in st if ly.type == "copper"), 4)
        self.assertEqual(self.f["copper_layers"], 4)
        self.assertAlmostEqual(self.f["thickness"], 1.6)
        self.assertEqual(self.f["copper_finish"], "ENIG")
        self.assertEqual(len(self.f["edge_lines"]), 8)

    def test_blind_via(self):
        f = facts.read(drawing.parse(board_text("arcs").replace("\r\n", "\n")))
        kinds = sorted(h.kind for h in f["holes"]() if h.via)
        self.assertEqual(kinds, ["blind"] + ["through"] * 4)

    def test_extra_in_edit_text(self):
        """the names reach the toml expressions through drawing.py's namespace hook"""
        data = {"checks": ["count_holes(3.2, plated=False) == 4", "len(stackup) > 0"]}
        drawing.edit_text(data, board_text("rect"))


class Drafts(unittest.TestCase):
    def setUp(self):
        self.enterContext(boardfill.patch())     # the fixtures leave Board Setup settings unset; read in place

    def test_the_via_row_draws_with_each_via_protection(self):
        """Issue 2: the drill table's via row cites whichever via note prints, so the drawing runs
        with the default spec straight after the draft and with each via protection setting."""
        import copy
        for name in GOOD:
            for preset in ("nasa-gsfc-class3a-space", "ipc-6012-class3", "general-pcb"):
                text = draft.draft(FX / name / f"{name}.kicad_pcb", preset, TODAY, lambda s: None)
                self.assertIn("{note['vias_open', 'vias_protected', 'vias_mask', 'drill']}", text)
                for setting in (None, "vi", "open", "mask_over"):
                    with self.subTest(name=name, preset=preset, via_protection=setting):
                        data = copy.deepcopy(tomllib.loads(text))
                        if setting:
                            data["spec"].setdefault("values", {})["via_protection"] = setting
                        out, _ = drawing.edit_text(data, board_text(name), FX / name / f"{name}.kicad_pcb")
                        self.assertIn("VIAS, NOTE ", out)

    def test_the_via_row_cites_the_drill_note_when_the_via_notes_are_off(self):
        """Issue 2: with the via note that would print switched off by hand, the via row falls back to
        the drill note instead of stopping the drawing."""
        import copy
        name = GOOD[0]
        text = draft.draft(FX / name / f"{name}.kicad_pcb", "nasa-gsfc-class3a-space", TODAY, lambda s: None)
        data = copy.deepcopy(tomllib.loads(text))
        data["spec"].setdefault("values", {})["via_protection"] = "open"
        notes = data["spec"].setdefault("notes", {})
        notes["off"] = list(notes.get("off", [])) + ["vias_open"]
        pcb = FX / name / f"{name}.kicad_pcb"
        _, _, numbers, _ = drawing.resolve_spec(data, pcb)
        self.assertNotIn("vias_open", numbers)
        out, _ = drawing.edit_text(data, board_text(name), pcb)
        self.assertIn(f"VIAS, NOTE {numbers['drill']}", out)

    def test_good_fixtures_edit_clean(self):
        for name in GOOD:
            with self.subTest(name):
                text, lines = make(name)
                data = tomllib.loads(text)
                out, msg = drawing.edit_text(data, board_text(name), FX / name / f"{name}.kicad_pcb")
                self.assertIn(", 0 on sheet 2", msg)
                self.assertTrue(out.endswith(")\r\n") or out.endswith(")\n"))
                self.assertTrue(any(ln.startswith("draft: ") for ln in lines))
                self.assertEqual(data["page"]["paper"], "B")
                self.assertEqual(data["page"]["sheet2_view"], "primary")
                self.assertIn("preset", str(data["spec"]))
                self.assertIn("sheet2", data)
                items = data.get("sheet1", []) + data.get("sheet2", [])
                self.assertTrue(items)
                self.assertEqual([i for i in items if "group" not in i], [])
                self.assertTrue(data["checks"][0].startswith("X0 - "))       # the position check
                self.assertEqual(data["title_block"]["comment3"], TODAY)

    def test_spec_resolves_strictly_with_the_unsupported_notes_off(self):
        from fabspec import spec
        for name in GOOD:
            with self.subTest(name):
                text, lines = make(name)
                data = tomllib.loads(text)
                lib = spec.load_library(FX / name)
                s = spec.resolve(lib, data["spec"], spec.board_facts(FX / name / f"{name}.kicad_pcb"),
                                 strict=True, groups=spec.item_groups(data))
                self.assertEqual(s.conflicts, [])
                off = data["spec"]["notes"]["off"]
                self.assertTrue(off)
                for nid in off:                                  # each needs an element the draft does not draw
                    self.assertTrue(set(lib._note[nid].get("elements", [])) - s.drawn, nid)
                    self.assertFalse(s.note_on[nid], nid)
                self.assertIn("# switched off until the datum symbols and frames are drawn; "
                              "switch them back on in FabSpec\n[spec.notes]", text)
                line = next(ln for ln in lines if ln.startswith("draft: notes switched off"))
                for nid in off:
                    self.assertIn(spec.note_title(lib, nid), line)

    def test_drill_table(self):
        data = tomllib.loads(make("rect")[0])
        dt = next(i for i in data["sheet1"] if i.get("title") == "DRILL TABLE")
        tags = [r[0] for r in dt["rows"]]
        self.assertEqual(tags, ["V", "D", "E", "F"])
        rows = {r[0]: r for r in dt["rows"]}
        self.assertEqual(rows["V"][2], "NOT CONTROLLED")
        self.assertEqual(rows["D"][2], "±.003 [0.08]")
        self.assertEqual(rows["F"][2], "±.003 [0.08]")
        self.assertEqual((rows["D"][4], rows["E"][4], rows["F"][4], rows["V"][4]), ("4", "1", "4", "6"))
        for tag in "VDEF":
            self.assertTrue(any("count_holes(" in c and f"== {rows[tag][4]}" in c for c in data["checks"]), tag)
        self.assertIn("11 PLATED HOLES, 4 NON-PLATED", dt["footer"])

    def test_drill_table_columns_fit_the_cells_as_printed(self):
        """Issue 35: a cell's {expression} prints as a note number, so it is measured as one, and the
        table stays inside the border."""
        text, lines = make("rect")
        data = tomllib.loads(text)
        dt = next(i for i in data["sheet1"] if i.get("title") == "DRILL TABLE")
        via = next(r for r in dt["rows"] if r[0] == "V")
        self.assertIn("{note[", via[6])                      # the cell that is far longer written than printed
        right = data["geometry"]["TX"] + sum(w for _, w in dt["cols"])
        self.assertLessEqual(right, draft.BORDER[2] - 1)
        self.assertEqual([ln for ln in lines if "crosses the border" in ln], [])
        self.assertEqual(draft.col_widths(["H"], [["VIAS, NOTE {note['a', 'b']}"]]),
                         draft.col_widths(["H"], [["VIAS, NOTE 00.0.0"]]))

    def test_tag_letters(self):
        """hole tags start at D, skip I, O, Q (and V, the vias'), and never use a datum letter"""
        self.assertEqual(draft.TAG_LETTERS[:3], ["D", "E", "F"])
        self.assertEqual(set(draft.TAG_LETTERS) & set("ABCIOQV"), set())
        self.assertEqual(len(draft.TAG_LETTERS), 26 - 7)
        rnd = tomllib.loads(make("round")[0])
        dt = next(i for i in rnd["sheet1"] if i.get("title") == "DRILL TABLE")
        self.assertEqual([r[0] for r in dt["rows"]], ["V", "D", "E"])

    def test_todos(self):
        rect, arcs = make("rect")[0], make("arcs")[0]
        self.assertRegex(rect, r"# TODO: tag E is a slot")
        self.assertRegex(arcs, r"# TODO: tag V1 holds blind vias")
        for name, t in (("rect", rect), ("arcs", arcs)):
            self.assertIn('# letter = "B"', t)
            self.assertIn('# letter = "C"', t)
            self.assertIn('# symbol = "position"', t)
            self.assertIn('# symbol = "profile"', t)
            # the ready-to-use items run once uncommented
            head, _, rest = t.partition("TODO (sheet 1)")
            todo, sep, tail = rest.partition("# ---")
            todo = re.sub(r"(?m)^# (\[\[sheet[12]\]\]|[a-z_0-9]+ = .*)$", r"\1", todo)
            data = tomllib.loads(head + "TODO (sheet 1)" + todo + sep + tail)
            n = len(tomllib.loads(t)["sheet1"])
            self.assertGreater(len(data["sheet1"]), n + 4)
            drawing.edit_text(data, board_text(name), FX / name / f"{name}.kicad_pcb")

    def test_outline_callouts(self):
        rect, rnd, arcs = (tomllib.loads(make(n)[0]) for n in GOOD)
        self.assertIn("CH1", rect["geometry"])
        self.assertIn("A1", arcs["geometry"])
        self.assertIn("R", rnd["geometry"])
        self.assertIn("K1", rnd["geometry"])
        texts = [i.get("text", "") for i in arcs["sheet1"]]
        self.assertTrue(any(t.startswith("4X R") for t in texts))

    def test_project_report(self):
        _, lines = make("rect")
        joined = "\n".join(lines)
        self.assertIn("project: define these text variables", joined)
        for v in draft.PROJECT_VARS:
            self.assertIn(v, joined)
        self.assertIn(draft.WKS_SETTING, joined)
        self.assertIn(f"fabrication/{draft.WKS} is missing", joined)

    def test_project_ok(self):
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp) / "rect"
            shutil.copytree(FX / "rect", d)
            pro = d / "rect.kicad_pro"
            s = pro.read_text(encoding="utf-8")
            s = re.sub(r'"page_layout_descr_file": "[^"]*"',
                       '"page_layout_descr_file": "' + draft.WKS_SETTING.replace("$", "$") + '"', s)
            tv = ", ".join(f'"{v}": ""' for v in draft.PROJECT_VARS)
            s = s.replace('"text_variables": {}', '"text_variables": {' + tv + '}')
            if '"text_variables"' not in s:
                s = s.rstrip().rstrip("}") + ', "text_variables": {' + tv + "}}\n"
            pro.write_text(s, encoding="utf-8")
            (d / "fabrication").mkdir()
            shutil.copyfile(WKS_DIR / draft.WKS, d / "fabrication" / draft.WKS)
            lines = []
            draft.draft(d / "rect.kicad_pcb", PRESET, TODAY, lines.append)
            self.assertEqual([ln for ln in lines if ln.startswith("project:")], [])

    def test_never_writes(self):
        before = {p: p.stat().st_mtime_ns for p in FX.rglob("*") if p.is_file()}
        for name in GOOD:
            make(name)
        self.assertEqual({p: p.stat().st_mtime_ns for p in FX.rglob("*") if p.is_file()}, before)

    def test_unknown_preset(self):
        with self.assertRaisesRegex(FabError, "no preset"):
            draft.draft(FX / "rect" / "rect.kicad_pcb", "no-such-preset", TODAY)


class Gate(unittest.TestCase):
    def test_offsheet_refused_with_move(self):
        with self.assertRaises(FabError) as cm:
            make("offsheet")
        msg = str(cm.exception)
        self.assertIn("move it by (182.88, 96.52) mm", msg)
        self.assertIn("drill/place file origin to (182.88, 96.52) mm", msg)
        self.assertIn("useauxorigin", msg)
        self.assertIn("Nothing was changed", msg)

    def test_move_adds_old_aux_origin(self):
        t = board_text("offsheet").replace("(useauxorigin no)", "(useauxorigin yes)")
        t = t.replace("\t(setup\r\n", "\t(setup\r\n\t\t(aux_axis_origin 10 20)\r\n", 1)
        b = drawing.Board(t.replace("\r\n", "\n"))
        with self.assertRaisesRegex(FabError, r"file origin to \(192\.88, 116\.52\) mm \(the old aux origin"):
            draft.gate(b, t)

    def test_move_is_on_grid(self):
        mv = draft.best_move((-30.1, -20.3, 20.7, 17.9))
        self.assertIsNotNone(mv)
        for v in mv:
            self.assertAlmostEqual(v / draft.GRID, round(v / draft.GRID), places=6)

    def test_too_big_refused(self):
        b = types.SimpleNamespace(edge_bbox=(0.0, 0.0, 300.0, 200.0), origin=drawing.P(0, 0),
                                  centre=drawing.P(150, 100))
        with self.assertRaisesRegex(FabError, "too big"):
            draft.gate(b, "")

    def test_good_passes(self):
        for name in GOOD:
            draft.gate(drawing.Board(board_text(name).replace("\r\n", "\n")), board_text(name))


class SheetGeometry(unittest.TestCase):
    """draft.py's sheet constants are the ones in the B drawing-sheet templates."""

    @staticmethod
    def corners(wks, corner):
        tree = drawing.parse((WKS_DIR / wks).read_text(encoding="utf-8"))
        pts = []

        def walk(n):
            if isinstance(n, list):
                if n and n[0] in ("start", "end", "pos") and corner in n:
                    pts.append((float(n[1]), float(n[2])))
                for c in n:
                    walk(c)
        walk(tree)
        setup = drawing.kid(tree, "setup")
        margin = float(drawing.kid(setup, "left_margin")[1])
        return [p for p in pts if p[0] > 8], margin

    def test_margins(self):
        _, m = self.corners(draft.WKS, "rbcorner")
        w, h = draft.PAGE
        for a, b in zip(draft.BORDER, (m, m, w - m, h - m)):
            self.assertAlmostEqual(a, b, places=6)

    def test_title_block(self):
        pts, m = self.corners(draft.WKS, "rbcorner")
        w, h = draft.PAGE
        self.assertAlmostEqual(draft.TITLE_BLOCK[0], w - m - max(p[0] for p in pts), places=3)
        self.assertAlmostEqual(draft.TITLE_BLOCK[1], h - m - max(p[1] for p in pts), places=3)

    def test_rev_block(self):
        pts, m = self.corners(draft.WKS, "rtcorner")
        w, _ = draft.PAGE
        self.assertAlmostEqual(draft.REV_BLOCK[0], w - m - max(p[0] for p in pts), places=3)
        self.assertAlmostEqual(draft.REV_BLOCK[3], m + max(p[1] for p in pts), places=3)

    def test_continuation_title_block(self):
        pts, m = self.corners("500-PG-8700.2.5-B-continuation.kicad_wks", "rbcorner")
        w, h = draft.PAGE
        self.assertAlmostEqual(draft.TITLE_BLOCK_2[0], w - m - max(p[0] for p in pts), places=3)
        self.assertAlmostEqual(draft.TITLE_BLOCK_2[1], h - m - max(p[1] for p in pts), places=3)

    def test_project_vars(self):
        s = (WKS_DIR / draft.WKS).read_text(encoding="utf-8")
        used = set(re.findall(r"\$\{(\w+)\}", s))
        builtin = {"COMPANY", "FILENAME", "KICAD_VERSION", "PAPER", "PROJECTNAME", "REVISION", "TITLE"}
        builtin |= {f"COMMENT{i}" for i in range(1, 10)}
        self.assertEqual(set(draft.PROJECT_VARS), used - builtin)


if __name__ == "__main__":
    unittest.main()
