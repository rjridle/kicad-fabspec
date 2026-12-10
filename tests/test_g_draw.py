"""test_g_draw.py -- the fab-draw fixes of the 2026-11-12 user review (findings 1, 2, 7, 8, 9b; round 2: A, B)

Finding 1: the notes continued on sheet 2 wrap at sheet 1's width and are refused over the view.
Finding 2: the drafted stack-up hangs below the drill table's bottom (table_bottom) and keeps a
           right margin from the border.
Finding 7: one warning, for the items that print, in the window's words.
Finding 8: Generate reports the PDF where it was installed, not the scratch folder.
Finding 9b: the draft writes the board thickness as an expression, with no frozen check.
Round 2 A: every stack-up label that states a board fact is an expression that follows Board Setup;
           an old label whose typed words plainly disagree draws one warning.
Round 2 B: the view titles are placed clear of the notes columns, or the draft says it cannot.

Usage:
  python3 -m unittest tests.test_g_draw      (from the plugin tree root, PYTHONPATH=.)
  tests/run.sh                        (runs every test file by discovery)

Outputs:
  unittest's report; scratch files only in temporary directories, removed afterwards.

Library: imported by tests/run.sh (unittest discovery)
"""
import copy
import re
import shutil
import tempfile
import tomllib
import unittest
from pathlib import Path
from unittest import mock

from fabspec import FabError, draft, drawing, package, plot
from tests import boardfill

HERE = Path(__file__).resolve().parent
FXB = HERE / "fixtures" / "b"
PRESET, TODAY = "nasa-gsfc-class3a-space", "2026-01-02"


def board_text(name):
    with open(FXB / name / f"{name}.kicad_pcb", encoding="utf-8", newline="") as fh:
        return fh.read()


def drafted(name="rect", lines=None):
    pcb = FXB / name / f"{name}.kicad_pcb"
    return draft.draft(pcb, PRESET, TODAY, (lines if lines is not None else []).append)


def texts(board):
    """{text: (x, y)} of the gr_text items of a board text."""
    return {m.group(1): (float(m.group(2)), float(m.group(3))) for m in
            re.finditer(r'\(gr_text "((?:[^"\\]|\\.)*)"\s+\(at ([-\d.]+) ([-\d.]+)', board)}


class Base(unittest.TestCase):
    def setUp(self):
        self.enterContext(boardfill.patch())         # the fixtures leave Board Setup settings unset


class NotesOnSheet2(Base):
    """Finding 1."""

    def test_sheet2_wraps_at_sheet1s_width_whatever_its_own_says(self):
        text = "\n".join(f"{i}.|NOTE {i}. " + "WORD " * 60 for i in range(1, 8))
        for w2 in (100.0, 168.0):
            cfg = {"text": text, "sheet1": {"at": [12.0, 19.0], "width": 100.0, "bottom": 120.0},
                   "sheet2": {"heading": "H", "heading_at": [12.0, 14.0], "at": [12.0, 19.0], "width": w2}}
            notes = drawing.Notes(cfg, drawing.STYLE, True)
            col1, col2 = notes.lines(1), notes.lines(2)
            self.assertTrue(col2)
            wide = max(len(ln) for ln in col2) * drawing.CH * drawing.STYLE["TXT"]
            self.assertLessEqual(wide, 100.0, f"sheet2 width {w2}")
            self.assertLessEqual(max(len(ln) for ln in col1), max(len(ln) for ln in col2) + 4)

    def board_view(self, data, raw):
        """The board view on sheet 2 in the reading frame: (x0, y0, x1, y1)."""
        x0, y0, x1, y1 = drawing.Board(raw.replace("\r\n", "\n")).edge_bbox
        W = drawing.PAPER[data.get("page", {}).get("paper", "B")][0]
        if data.get("page", {}).get("sheet2_view", "secondary") == "secondary":
            x0, x1 = W - x1, W - x0
        return x0, y0, x1, y1

    def test_notes_over_the_view_on_sheet_2_are_refused(self):
        base = HERE / "fixtures" / "a"
        raw = (base / "board_lf.kicad_pcb").read_bytes().decode()
        with open(base / "drawing_b.toml", "rb") as fh:
            data = tomllib.load(fh)
        drawing.edit_text(data, raw)                                  # as it is: clear
        for view in ("secondary", "primary"):
            d = copy.deepcopy(data)
            d.setdefault("page", {})["sheet2_view"] = view
            x0, y0, x1, y1 = self.board_view(d, raw)
            d["notes"]["sheet2"]["at"] = [(x0 + x1) / 2, (y0 + y1) / 2]
            with self.assertRaises(FabError, msg=view) as cm:
                drawing.edit_text(d, raw)
            self.assertIn("over the board view", str(cm.exception))
            self.assertIn("sheet 2", str(cm.exception))

    def test_notes_clear_of_the_view_are_not_refused_even_when_close(self):
        base = HERE / "fixtures" / "a"
        raw = (base / "board_lf.kicad_pcb").read_bytes().decode()
        with open(base / "drawing_b.toml", "rb") as fh:
            data = tomllib.load(fh)
        data.setdefault("page", {})["sheet2_view"] = "primary"
        x0, y0, x1, y1 = self.board_view(data, raw)
        data["notes"]["sheet2"]["at"] = [x1 + 40.0, y0]               # right of the view, far enough
        drawing.edit_text(data, raw)


class StackUp(Base):
    """Finding 2."""

    def test_the_draft_places_the_stackup_from_the_drill_tables_bottom(self):
        data = tomllib.loads(drafted())
        self.assertEqual(data["geometry"]["DT_BOTTOM"], "table_bottom('drill_table')")
        st = next(i for i in data["sheet1"] if i["type"] == "stackup")
        self.assertRegex(st["at"][0], r"^TX \+ \d")
        self.assertRegex(st["at"][1], r"^DT_BOTTOM \+ \d")

    def test_a_longer_drill_table_pushes_the_stackup_down(self):
        raw, pcb = board_text("rect"), FXB / "rect" / "rect.kicad_pcb"
        data = tomllib.loads(drafted())
        before = texts(drawing.edit_text(data, raw, pcb)[0])["STACK-UP (NOT TO SCALE)"]
        longer = copy.deepcopy(data)
        dt = next(i for i in longer["sheet1"] if i["type"] == "table")
        dt["rows"] += [list(dt["rows"][0])] * 3
        after = texts(drawing.edit_text(longer, raw, pcb)[0])["STACK-UP (NOT TO SCALE)"]
        self.assertEqual(after[0], before[0])
        self.assertAlmostEqual(after[1] - before[1], 3 * drawing.TABLE_ROW_H, places=3)

    def test_table_bottom_names_a_missing_table(self):
        data = tomllib.loads(drafted())
        data["geometry"]["DT_BOTTOM"] = "table_bottom('no_such_group')"
        with self.assertRaises(FabError) as cm:
            drawing.edit_text(data, board_text("rect"), FXB / "rect" / "rect.kicad_pcb")
        self.assertIn("no_such_group", str(cm.exception))

    def test_the_new_placement_is_where_the_old_drafts_put_it(self):
        """MARGIN[1] below the table's bottom: the same y as the literal the old draft wrote."""
        data = tomllib.loads(drafted())
        st = next(i for i in data["sheet1"] if i["type"] == "stackup")
        dt = next(i for i in data["sheet1"] if i["type"] == "table")
        bottom = draft.TABLE_Y + draft.ROW_H * (len(dt["rows"]) + 1) + drawing.TABLE_FOOTER
        up = len((st.get("legend_primary") or {}).get("labels", []))
        want = bottom + draft.MARGIN[1] + up * draft.PITCH
        out = texts(drawing.edit_text(data, board_text("rect"), FXB / "rect" / "rect.kicad_pcb")[0])
        title_y = out["STACK-UP (NOT TO SCALE)"][1]
        self.assertAlmostEqual(title_y, want - 7.0 - up * draft.PITCH, places=2)

    def test_the_layer_text_keeps_a_right_margin_from_the_border(self):
        limit = draft.BORDER[2] - draft.MARGIN[0]
        for name in ("rect", "round", "arcs"):
            with self.subTest(name):
                data = tomllib.loads(drafted(name))
                out = drawing.edit_text(data, board_text(name), FXB / name / f"{name}.kicad_pcb")[0]
                st = next(i for i in data["sheet1"] if i["type"] == "stackup")
                x0 = data["geometry"]["TX"] + float(st["at"][0].split("+")[1])
                for s, (x, _) in texts(out).items():
                    if abs(x - (x0 + st["width"] + 10.0)) < 1e-6:        # a layer or legend label
                        end = x + len(re.sub(r"\\n", "", s)) * drawing.CH * drawing.STYLE["TXT"]
                        self.assertLessEqual(end, limit + 1e-6, s)

    def test_the_stackup_moves_left_when_its_text_would_reach_the_border(self):
        base = tomllib.loads(drafted())
        st0 = next(i for i in base["sheet1"] if i["type"] == "stackup")
        with mock.patch.object(draft, "CH_MM", 2.2):                      # wider letters: longer text
            lines = []
            data = tomllib.loads(drafted(lines=lines))
        st = next(i for i in data["sheet1"] if i["type"] == "stackup")
        self.assertLess(float(st["at"][0].split("+")[1]), float(st0["at"][0].split("+")[1]))
        with mock.patch.object(draft, "CH_MM", 9.0):                      # nothing fits: said so
            lines = []
            drafted(lines=lines)
        self.assertTrue(any(ln.startswith("stack-up: its layer text") for ln in lines), lines)


class LiteralNoteWarning(Base):
    """Finding 7."""

    ITEMS = [{"type": "text", "s": "SEE NOTE 8", "group": "drill_table", "at": [0, 0]},
             {"type": "text", "s": "BLACK SOLDER MASK, NOTE 8.2", "group": "stackup", "at": [0, 0]},
             {"type": "text", "s": "FABRICATION NOTES 1-10", "group": "stackup", "at": [0, 0]},
             {"type": "text", "s": "FREE NOTE 3", "at": [0, 0]}]

    def test_only_the_items_that_print_are_listed(self):
        d = {"sheet1": self.ITEMS, "sheet2": [{"type": "text", "s": "OTHER SHEET NOTE 4", "group": "ddt"}]}
        both = drawing.literal_note_items(d)
        self.assertEqual([t for _, t in both], ["SEE NOTE 8", "BLACK SOLDER MASK, NOTE 8.2",
                                                "FABRICATION NOTES 1-10", "FREE NOTE 3", "OTHER SHEET NOTE 4"])
        self.assertEqual([g for g, _ in drawing.literal_note_items(d, {"stackup"})],
                         ["drill_table", None, "ddt"])
        self.assertEqual([t for _, t in drawing.literal_note_items(d, set(), two=False)][-1], "FREE NOTE 3")
        self.assertEqual(drawing.literal_note_items(d, {"drill_table", "stackup", "ddt"}),
                         [(None, "FREE NOTE 3")])
        self.assertEqual(drawing.literal_note_refs(d), [t for _, t in both])        # unchanged: every item

    def test_the_warning_is_in_the_windows_words(self):
        refs = drawing.literal_note_items({"sheet1": self.ITEMS})
        w = drawing.literal_note_warning(refs, {"drill_table": "Drill table", "stackup": "Stack-up diagram"})
        self.assertIn("Drill table: 'SEE NOTE 8'", w)
        self.assertIn("Stack-up diagram: 'BLACK SOLDER MASK, NOTE 8.2', 'FABRICATION NOTES 1-10'", w)
        self.assertIn("Items without an element: 'FREE NOTE 3'", w)
        main, _, fix = w.partition("To fix it")
        self.assertIn("renumbered", main)
        self.assertIn("points at the wrong note", main)
        self.assertNotIn("note[", main)                         # no toml syntax in the main sentence
        self.assertIn("{note[", fix)                            # it comes last, as the fix

    def test_edit_text_warns_once_and_only_for_what_prints(self):
        pcb = FXB / "rect" / "rect.kicad_pcb"
        data = tomllib.loads(drafted())
        data["sheet1"] += [dict(i, at=[10, 10]) for i in self.ITEMS[:3]]
        msg = drawing.edit_text(data, board_text("rect"), pcb)[1]
        self.assertEqual(msg.count("warning:"), 1)
        self.assertIn("Drill table: 'SEE NOTE 8'", msg)
        self.assertIn("Stack-up diagram: 'BLACK SOLDER MASK, NOTE 8.2'", msg)
        off = copy.deepcopy(data)
        off["spec"].setdefault("elements", {})["off"] = ["stackup"]
        msg = drawing.edit_text(off, board_text("rect"), pcb)[1]
        self.assertIn("Drill table: 'SEE NOTE 8'", msg)
        self.assertNotIn("Stack-up diagram", msg)
        self.assertNotIn("BLACK SOLDER MASK", msg)
        off["spec"]["elements"]["off"] = ["stackup", "drill_table"]
        self.assertNotIn("warning", drawing.edit_text(off, board_text("rect"), pcb)[1])

    def test_a_child_element_off_with_its_parent_is_not_reported(self):
        pcb = FXB / "rect" / "rect.kicad_pcb"
        data = tomllib.loads(drafted())
        data["sheet1"].append({"type": "text", "s": "TAG NOTE 9", "group": "hole_tags", "at": [10, 10]})
        data["spec"].setdefault("elements", {})["off"] = ["drill_table"]      # hole_tags goes with it
        self.assertNotIn("TAG NOTE 9", drawing.edit_text(data, board_text("rect"), pcb)[1])


class WroteMessage(unittest.TestCase):
    """Finding 8."""

    def test_generate_reports_the_pdf_where_it_was_installed(self):
        from tests.test_a_package import FakeCli
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            pcb = tmp / "bd.kicad_pcb"
            pcb.write_text("(kicad_pcb\r\n\t(general)\r\n)\r\n", encoding="utf-8", newline="")
            (tmp / "fabrication").mkdir()

            def sheet(cli, fmt, folder, name, layers, mirror, board, cfg):
                p = Path(folder) / f"{name}.{fmt}"
                p.write_text("x")
                return p

            def merge(pages, out, title=None):
                Path(out).write_text("merged")

            lines = []
            with mock.patch.object(plot, "plot_sheet", sheet), mock.patch.object(plot.pdf, "merge", merge), \
                    mock.patch.object(plot, "use_theme", lambda c: Path(".")):
                package.run(pcb, FakeCli(), ["fab_pdf"], report=lines.append)
            wrote = [ln for ln in lines if ln.startswith("wrote ")]
            self.assertEqual(wrote, [f"wrote {tmp / 'fabrication' / 'bd_FAB_DRAWING.pdf'} (1 sheets)"])
            self.assertFalse([ln for ln in lines if ".fabspec-" in ln], lines)
            self.assertTrue((tmp / "fabrication" / "bd_FAB_DRAWING.pdf").is_file())

    def test_no_step_names_the_scratch_folder(self):
        """The other steps' messages: none carries .fabspec-XXXX.tmp."""
        src = "\n".join((Path(f).read_text() for f in (plot.__file__, package.__file__)))
        for ln in src.splitlines():
            if "report(" in ln and "wrote" in ln.lower():
                self.assertNotIn("staged", ln)
        for f in ("assembly.py", "export.py"):
            for ln in (Path(plot.__file__).parent / f).read_text().splitlines():
                if "report(" in ln and ("wrote" in ln.lower() or "tmp" in ln):
                    self.assertNotIn("tmp", ln, f)


class FrozenThickness(Base):
    """Finding 9b."""

    def test_the_draft_freezes_no_thickness_check_or_label(self):
        text = drafted()
        data = tomllib.loads(text)
        self.assertFalse([c for c in data["checks"] if "thickness" in c], data["checks"])
        st = next(i for i in data["sheet1"] if i["type"] == "stackup")
        self.assertEqual(st["thickness"]["label"], "{inch(thickness)} [{thickness:.2f}]")

    def test_a_thickness_change_in_board_setup_flows_into_the_label(self):
        raw, pcb = board_text("rect"), FXB / "rect" / "rect.kicad_pcb"
        data = tomllib.loads(drafted())
        m = re.search(r"\(thickness ([\d.]+)\)", raw)
        self.assertTrue(m)
        was = texts(drawing.edit_text(data, raw, pcb)[0])
        self.assertIn(".063 [1.60]", was)                       # as drafted
        changed = raw.replace(m.group(0), "(thickness 2.4)", 1)
        now = texts(drawing.edit_text(data, changed, pcb)[0])
        self.assertIn(".094 [2.40]", now)                       # no frozen check stops the run
        self.assertNotIn(".063 [1.60]", now)

    def test_the_other_drafted_checks_are_kept(self):
        data = tomllib.loads(drafted())
        self.assertTrue(any(c.startswith("copper_layers ==") for c in data["checks"]))
        self.assertTrue(any("count_holes" in c for c in data["checks"]))


if __name__ == "__main__":
    unittest.main()


def scratch_edit(case, toml, board):
    """-> (board text after edit_text, its summary): `toml` (text) on the board text `board`, written to a
    scratch project so that Board Setup is read from `board`."""
    tmp = Path(tempfile.mkdtemp())
    case.addCleanup(shutil.rmtree, tmp, True)
    pcb = tmp / "rect.kicad_pcb"
    pcb.write_bytes(board.encode("utf-8"))
    return drawing.edit_text(tomllib.loads(toml), board, pcb)


def stackup_labels(toml):
    st = next(i for i in tomllib.loads(toml)["sheet1"] if i["type"] == "stackup")
    return [lb for ly in st["layers"] for lb in ly["labels"]] + st["legend"]["labels"] + st.get(
        "legend_primary", {}).get("labels", [])


class StackUpFollowsBoardSetup(Base):
    """Round 2 A."""

    def test_the_draft_writes_every_board_fact_as_an_expression(self):
        labels = stackup_labels(drafted())
        text = "\n".join(labels)
        for part in ("{mask_colour + ' ' if mask_colour else ''}SOLDER MASK", "{oz_text(coppers[0].thickness)} OZ CU",
                     "{oz_text(coppers[1].thickness)} OZ CU", "{(dielectrics[0].material or 'TBD').upper()}",
                     "{inch(dielectrics[1].thickness)} [{dielectrics[1].thickness:.2f}] NOM", "FINISH: {finish},"):
            self.assertIn(part, text)
        self.assertIsNone(re.search(r"\d OZ|\.\d{3} \[|BLACK|GREEN|ENIG", text), text)   # nothing frozen
        self.assertNotIn("TBD OZ", text)

    def test_a_board_setup_change_flows_into_the_printed_labels(self):
        toml, board = drafted(), board_text("rect")
        a, b = board.index("(stackup"), board.index("(copper_finish")
        stack = board[a:b].replace('(color "Black")', '(color "Red")').replace("(thickness 0.035)", "(thickness 0.0175)")
        stack = stack.replace("(thickness 1.26)", "(thickness 0.86)")
        changed = board[:a] + stack + board[b:].replace('(copper_finish "ENIG")', '(copper_finish "OSP")', 1)
        changed = changed.replace("(thickness 1.6)", "(thickness 1.2)", 1)
        out, msg = scratch_edit(self, toml, changed)
        printed = " | ".join(texts(out))
        self.assertIn("RED SOLDER MASK, NOTE", printed)
        self.assertIn("1/2 OZ CU", printed)
        self.assertIn(".034 [0.86] NOM", printed)
        self.assertIn(".047 [1.20]", printed)
        self.assertIn("FINISH: ORGANIC SOLDERABILITY PRESERVATIVE", printed.upper())
        self.assertNotIn("stack-up", msg.lower())                           # an expression is never corrected
        base, _ = scratch_edit(self, toml, board)                           # and the unchanged board prints as before
        self.assertIn("BLACK SOLDER MASK, NOTE", " | ".join(texts(base)))

    def test_the_names_are_the_librarys_words(self):
        out, _ = scratch_edit(self, drafted(), board_text("rect"))
        printed = " | ".join(texts(out))
        self.assertIn("FINISH: ELECTROLESS NICKEL IMMERSION GOLD (ENIG)", printed)     # not KiCad's "ENIG" alone
        self.assertNotIn("FINISH: ENIG", printed)

    OLD = {"{mask_colour + ' ' if mask_colour else ''}": "GREEN ", "FINISH: {finish}": "FINISH: FUSED TIN-LEAD",
           "{oz_text(coppers[0].thickness)}": "2", "{inch(dielectrics[1].thickness)} [{dielectrics[1].thickness:.2f}]":
           ".048 [1.21]", "{inch(thickness)} [{thickness:.2f}]": ".062 [1.57]"}

    def old_toml(self, **keep):
        t = drafted()
        for k, v in self.OLD.items():
            t = t.replace(k, keep.get(k, v))
        return t

    def test_old_typed_labels_are_drawn_as_board_setup_says(self):
        out, msg = scratch_edit(self, self.old_toml(), board_text("rect"))
        printed = " | ".join(texts(out))
        for now in ("BLACK SOLDER MASK, NOTE", "FINISH: ELECTROLESS NICKEL IMMERSION GOLD (ENIG),", "L1 PRIMARY: 1 OZ CU",
                    ".050 [1.26] NOM", ".063 [1.60]"):
            self.assertIn(now, printed)
        for old in ("GREEN", "FUSED", "2 OZ", ".048 [1.21]", ".062 [1.57]"):
            self.assertNotIn(old, printed)
        self.assertEqual(msg.count("will be corrected at Generate"), 1)     # edit_text writes no drawing file
        self.assertNotIn("warning:", msg)
        for part in ("Stack-up diagram: ", "'GREEN SOLDER MASK, NOTE …', the solder mask colour: GREEN -> BLACK",
                     "'FINISH: FUSED TIN-LEAD,', the finish: FUSED TIN-LEAD -> ELECTROLESS NICKEL IMMERSION GOLD (ENIG)",
                     "'L1 PRIMARY: 2 OZ CU', the copper weight of layer 1: 2 -> 1",
                     "'.048 [1.21] NOM', the layer's thickness: .048 [1.21] -> .050 [1.26]",
                     "'.062 [1.57]', the board thickness: .062 [1.57] -> .063 [1.60]"):
            self.assertIn(part, msg)
        self.assertEqual(msg.count("'GREEN SOLDER MASK, NOTE …'"), 1)        # top and bottom are one correction

    def test_labels_that_agree_or_say_nothing_comparable_do_not_warn(self):
        t = self.old_toml(**{"{mask_colour + ' ' if mask_colour else ''}": "BLACK ",
                             "FINISH: {finish}": "FINISH: ELECTROLESS NICKEL IMMERSION GOLD (ENIG)",
                             "{oz_text(coppers[0].thickness)}": "1", "{inch(dielectrics[1].thickness)} "
                             "[{dielectrics[1].thickness:.2f}]": ".050 [1.26]", "{inch(thickness)} [{thickness:.2f}]":
                             ".063 [1.60]"})
        _, msg = scratch_edit(self, t, board_text("rect"))
        self.assertNotIn("stack-up", msg.lower())
        t = t.replace("FINISH: ELECTROLESS NICKEL IMMERSION GOLD (ENIG)", "FINISH: PER NOTE")   # names no finish
        self.assertNotIn("stack-up", scratch_edit(self, t, board_text("rect"))[1].lower())

    def test_a_stack_up_that_does_not_print_is_not_judged(self):
        data = tomllib.loads(self.old_toml())
        data["spec"].setdefault("elements", {})["off"] = ["stackup"]
        out = drawing.edit_text(data, board_text("rect"), FXB / "rect" / "rect.kicad_pcb")[1]
        self.assertNotIn("stack-up", out.lower())

    def test_helpers(self):
        from fabspec import facts, spec
        self.assertEqual([facts.oz_text(x) for x in (0.0175, 0.035, 0.0525, 0.07, None)],
                         ["1/2", "1", "1 1/2", "2", "TBD"])
        fam = spec.finish_family
        self.assertEqual([fam(x) for x in ("FUSED TIN-LEAD", "HASL WITH TIN-LEAD (63/37) SOLDER", "ENIG",
                                           "ELECTROLESS NICKEL ELECTROLESS PALLADIUM IMMERSION GOLD", "SEE NOTE 9",
                                           "TIN/LEAD (63/37)", "HASL WITH TIN/LEAD SOLDER")],
                         ["snpb", "hasl", "enig", "enepig", None, "snpb", "hasl"])
        self.assertEqual(spec.finish_family_of("hasl_pbfree"), "hasl")


def in_stack(board, old, new, count=-1):
    """`board` with `old` replaced by `new` inside its Board Setup stack-up (all of them, or the first `count`)."""
    a, b = board.index("(stackup"), board.index("(copper_finish")
    return board[:a] + board[a:b].replace(old, new, count) + board[b:]


def typed_toml():
    """A drafted toml of the rect board whose stack-up labels state the board facts in typed words, as Board
    Setup gives them now (an older draft, or one edited by hand)."""
    t = drafted()
    t = re.sub(r"\{oz_text\(coppers\[\d\]\.thickness\)\}", "1", t)
    t = re.sub(r"\{inch\(dielectrics\[(\d)\]\.thickness\)\} \[\{dielectrics\[\1\]\.thickness:\.2f\}\]",
               lambda m: ".050 [1.26]" if m.group(1) == "1" else ".004 [0.10]", t)
    for expr, words in (("{inch(thickness)} [{thickness:.2f}]", ".063 [1.60]"),
                        ("{mask_colour + ' ' if mask_colour else ''}", "BLACK "),
                        ("FINISH: {finish}", "FINISH: ELECTROLESS NICKEL IMMERSION GOLD (ENIG)"),
                        ("LEGEND: {legend_colour}", "LEGEND: WHITE")):
        assert expr in t, expr
        t = t.replace(expr, words)
    return t


# (fact, the Board Setup change, the typed label before, after, the value before, after)
FACTS = (("board thickness", lambda b: b.replace("(thickness 1.6)", "(thickness 2.4)", 1),
          ".063 [1.60]", ".094 [2.40]", ".063 [1.60]", ".094 [2.40]"),
         ("dielectric thickness", lambda b: in_stack(b, "(thickness 1.26)", "(thickness 0.86)"),
          ".050 [1.26] NOM", ".034 [0.86] NOM", ".050 [1.26]", ".034 [0.86]"),
         ("copper weight", lambda b: in_stack(b, "(thickness 0.035)", "(thickness 0.0175)", 1),
          "L1 PRIMARY: 1 OZ CU", "L1 PRIMARY: 1/2 OZ CU", "1", "1/2"),
         ("mask colour", lambda b: in_stack(b, '(color "Black")', '(color "Red")'),
          "BLACK SOLDER MASK, NOTE {note['solder_mask']}", "RED SOLDER MASK, NOTE {note['solder_mask']}", "BLACK", "RED"),
         ("legend colour", lambda b: in_stack(b, '(type "Top Silk Screen")', '(type "Top Silk Screen")\n\t\t\t\t(color "Yellow")', 1),
          "LEGEND: WHITE,", "LEGEND: YELLOW,", "WHITE", "YELLOW"),
         ("finish", lambda b: b.replace('(copper_finish "ENIG")', '(copper_finish "OSP")', 1),
          "FINISH: ELECTROLESS NICKEL IMMERSION GOLD (ENIG),", "FINISH: ORGANIC SOLDERABILITY PRESERVATIVE (OSP),",
          "ELECTROLESS NICKEL IMMERSION GOLD (ENIG)", "ORGANIC SOLDERABILITY PRESERVATIVE (OSP)"))


class TypedLabelsAreCorrected(Base):
    """Issue 7: a typed stack-up label that disagrees with Board Setup is corrected, in the drawing and in the
    drawing file, on every Generate; Refresh preview draws it corrected and writes nothing."""

    def project(self, board, toml):
        """-> (drawing file, board) of a scratch project holding the board text `board` and the toml text `toml`."""
        tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, tmp, True)
        pcb, path = tmp / "rect.kicad_pcb", tmp / "fabrication" / "fab_drawing.toml"
        path.parent.mkdir()
        pcb.write_bytes(board.encode("utf-8"))
        path.write_bytes(toml.encode("utf-8"))
        return path, pcb

    def test_typed_labels_that_agree_are_left_alone(self):
        toml, pcb = self.project(board_text("rect"), typed_toml())
        before = toml.read_bytes()
        _, msg = drawing.edit_file(toml, pcb)
        self.assertEqual(toml.read_bytes(), before)
        self.assertNotIn("stack-up", msg.lower())

    def test_each_fact_is_corrected_in_the_drawing_and_the_file_and_only_once(self):
        for fact, change, old, new, was, now in FACTS:
            with self.subTest(fact):
                toml, pcb = self.project(change(board_text("rect")), typed_toml())
                before = toml.read_bytes()
                _, msg = drawing.edit_file(toml, pcb)
                want = before.replace(f'"{old}"'.encode(), f'"{new}"'.encode())
                self.assertNotEqual(want, before)
                self.assertEqual(toml.read_bytes(), want)                   # those label strings, nothing else
                printed = " | ".join(texts(pcb.read_text(encoding="utf-8")))
                self.assertIn(new.split("{")[0], printed)
                self.assertNotIn(old.split("{")[0], printed)
                self.assertIn("corrected to Board Setup", msg)
                self.assertIn(f"{drawing._BRACES.sub('…', old)!r}", msg)
                self.assertIn(f": {was} -> {now}", msg)
                self.assertNotIn("warning:", msg)
                _, again = drawing.edit_file(toml, pcb)                       # no Board Setup change since
                self.assertEqual(toml.read_bytes(), want)
                self.assertNotIn("stack-up", again.lower())

    def test_the_wording_around_a_value_survives(self):
        t = typed_toml()
        for a, b in (('label = ".063 [1.60]"', 'label = ".063 [1.60] ±.008 [0.20]"'),
                     ('"BLACK SOLDER MASK, NOTE', '"LPI BLACK SOLDER MASK PER IPC-SM-840, NOTE'),
                     ('"FINISH: ELECTROLESS NICKEL IMMERSION GOLD (ENIG),"', '"FINISH: ENIG PER IPC-4552B,"')):
            self.assertIn(a, t)
            t = t.replace(a, b)
        board = board_text("rect").replace("(thickness 1.6)", "(thickness 2.4)", 1)
        board = in_stack(board, '(color "Black")', '(color "Red")').replace('(copper_finish "ENIG")', '(copper_finish "OSP")')
        toml, pcb = self.project(board, t)
        drawing.edit_file(toml, pcb)
        want = (t.replace('".063 [1.60] ±.008 [0.20]"', '".094 [2.40] ±.008 [0.20]"')
                .replace('"LPI BLACK SOLDER MASK PER', '"LPI RED SOLDER MASK PER')
                .replace('"FINISH: ENIG PER IPC-4552B,"', '"FINISH: ORGANIC SOLDERABILITY PRESERVATIVE (OSP) PER IPC-4552B,"'))
        self.assertEqual(toml.read_bytes(), want.encode("utf-8"))

    def test_a_value_that_cannot_be_isolated_is_left_with_a_warning(self):
        for case, labels, change, stays in (
                ("two colour words", [('"BLACK SOLDER MASK, NOTE', '"BLACK OR GREEN SOLDER MASK, NOTE')],
                 lambda b: in_stack(b, '(color "Black")', '(color "Red")'), "BLACK OR GREEN SOLDER MASK"),
                ("the same label at two layers that now differ", [],      # dielectrics 0 and 2 both say .004 [0.10]
                 lambda b: in_stack(b, "(thickness 0.1)", "(thickness 0.15)", 1), ".004 [0.10] NOM"),
                ("L numbers that do not reach the board's last copper layer",   # L2 of 2 is not the board's layer 2 of 4
                 [('"L2: 1 OZ CU"', '"L2 SECONDARY: 2 OZ CU"'), ('"L3: 1 OZ CU"', '"CU"'), ('"L4 SECONDARY: 1 OZ CU"', '"CU"')],
                 lambda b: b, "L2 SECONDARY: 2 OZ CU")):
            with self.subTest(case):
                t = typed_toml()
                for a, b in labels:
                    self.assertIn(a, t)
                    t = t.replace(a, b)
                toml, pcb = self.project(change(board_text("rect")), t)
                before = toml.read_bytes()
                _, msg = drawing.edit_file(toml, pcb)
                self.assertEqual(toml.read_bytes(), before)
                self.assertIn("warning:", msg)
                self.assertIn("could not be corrected", msg)
                self.assertIn("edit them by hand", msg)
                self.assertNotIn("corrected to Board Setup", msg)
                printed = " | ".join(texts(pcb.read_text(encoding="utf-8")))
                self.assertIn(stays, printed)

    def test_a_changed_number_of_copper_layers_stops_and_says_to_redraft(self):
        board = re.sub(r'\n\t\t\(\d+ "In[12]\.Cu" signal\)', "", board_text("rect"))
        toml, pcb = self.project(board, typed_toml())
        before, board_before = toml.read_bytes(), pcb.read_bytes()
        with self.assertRaises(FabError) as cm:
            drawing.edit_file(toml, pcb)
        msg = str(cm.exception)
        for part in ("stack-up", "4 copper layers", "Board Setup now has 2", "re-draft"):
            self.assertIn(part, msg)
        self.assertFalse(msg.startswith("check failed"))
        self.assertEqual((toml.read_bytes(), pcb.read_bytes()), (before, board_before))

    @staticmethod
    def plain_toml(finish="FINISH: ELECTROLESS NICKEL IMMERSION GOLD (ENIG),"):
        """A drawing file without [spec] for the rect board: one stack-up item, no group, typed labels that agree
        with the rect board, `finish` the label under the last layer."""
        layers = ["BLACK SOLDER MASK", "L1 PRIMARY: 1 OZ CU", "PREPREG|.004 [0.10] NOM", "L2: 1 OZ CU",
                  "CORE|.050 [1.26] NOM", "L3: 1 OZ CU", "PREPREG|.004 [0.10] NOM", "L4 SECONDARY: 1 OZ CU",
                  "BLACK SOLDER MASK"]
        rows = "".join("  { h = 3, fill = \"solid\", labels = [%s] },\n" % ", ".join(f'"{x}"' for x in ly.split("|"))
                       for ly in layers)
        return ('[page]\npaper = "B"\n\n[[sheet1]]\ntype = "stackup"\nat = [300, 40]\ntitle = "STACK-UP"\nwidth = 18\n'
                f'layers = [\n{rows}]\nlegend = {{ labels = ["{finish}"] }}\n'
                'thickness = { label = ".063 [1.60]", from = 1, to = 8 }\n')

    def test_a_file_without_spec_is_corrected_too(self):
        t = self.plain_toml()
        board = in_stack(board_text("rect").replace("(thickness 1.6)", "(thickness 2.4)", 1), '(color "Black")', '(color "Red")')
        toml, pcb = self.project(board, t)
        _, msg = drawing.edit_file(toml, pcb)
        want = t.replace('".063 [1.60]"', '".094 [2.40]"').replace('"BLACK SOLDER MASK"', '"RED SOLDER MASK"')
        self.assertEqual(toml.read_bytes(), want.encode("utf-8"))
        self.assertIn("BLACK -> RED", msg)
        self.assertIn(".063 [1.60] -> .094 [2.40]", msg)
        self.assertIn("Stack-up diagram: ", msg)                    # the item has no group: still the stack-up's name
        self.assertNotIn("Items without an element", msg)

    def test_a_free_text_finish_in_board_setup_never_corrects_a_finish_label(self):
        """Round 2, 1: Board Setup's finish is free text naming two finishes; a label naming one of them stays."""
        free = lambda b: b.replace('(copper_finish "ENIG")', '(copper_finish "Immersion silver (pads) + ENIG")', 1)
        listed = lambda b: b.replace('(copper_finish "ENIG")', '(copper_finish "OSP")', 1)
        for case, label, t in (("without [spec]", "FINISH: ENIG, NOTE 9.1.2", self.plain_toml("FINISH: ENIG, NOTE 9.1.2")),
                               ("with [spec]", "FINISH: ENIG,", typed_toml().replace(
                                   "FINISH: ELECTROLESS NICKEL IMMERSION GOLD (ENIG),", "FINISH: ENIG,"))):
            with self.subTest(case):
                toml, pcb = self.project(free(board_text("rect")), t)
                before = toml.read_bytes()
                _, msg = drawing.edit_file(toml, pcb)
                self.assertEqual(toml.read_bytes(), before)
                self.assertNotIn("stack-up", msg.lower())
                self.assertIn(label, texts(pcb.read_text(encoding="utf-8")))
                toml, pcb = self.project(listed(board_text("rect")), t)      # a listed finish still corrects it
                before = toml.read_bytes()
                _, msg = drawing.edit_file(toml, pcb)
                new = label.replace("ENIG", "ORGANIC SOLDERABILITY PRESERVATIVE (OSP)")
                self.assertEqual(toml.read_bytes(), before.replace(label.encode(), new.encode()))
                self.assertIn("ENIG -> ORGANIC SOLDERABILITY PRESERVATIVE (OSP)", msg)

    def test_a_thickness_with_tolerances_is_corrected_and_its_tolerances_kept(self):
        """Round 2, 2."""
        t = typed_toml()
        for a, b in (('label = ".063 [1.60]"', 'label = ".063 ±.007 [1.60 ±0.18]"'),
                     ('".050 [1.26] NOM"', '".050 ±.002 [1.26 ±0.05] NOM"')):
            self.assertIn(a, t)
            t = t.replace(a, b)
        board = in_stack(board_text("rect").replace("(thickness 1.6)", "(thickness 2.4)", 1),
                         "(thickness 1.26)", "(thickness 0.86)")
        toml, pcb = self.project(board, t)
        _, msg = drawing.edit_file(toml, pcb)
        want = t.replace(".063 ±.007 [1.60 ±0.18]", ".094 ±.007 [2.40 ±0.18]").replace(
            ".050 ±.002 [1.26 ±0.05] NOM", ".034 ±.002 [0.86 ±0.05] NOM")
        self.assertEqual(toml.read_bytes(), want.encode("utf-8"))
        self.assertIn(".063 ±.007 [1.60 ±0.18] -> .094 ±.007 [2.40 ±0.18]", msg)
        printed = texts(pcb.read_text(encoding="utf-8"))
        self.assertIn(".094 ±.007 [2.40 ±0.18]", printed)
        self.assertIn(".034 ±.002 [0.86 ±0.05] NOM", printed)
        self.assertNotIn("stack-up", drawing.edit_file(toml, pcb)[1].lower())         # and only once

    def test_a_thickness_in_a_form_it_cannot_correct_is_warned_about(self):
        """Round 2, 2: a label that starts with an inch value that disagrees is never left silent."""
        for case, label in (("inch only, then words", ".063 IN NOMINAL"), ("inch only", ".063")):
            with self.subTest(case):
                t = typed_toml().replace('label = ".063 [1.60]"', f'label = "{label}"')
                toml, pcb = self.project(board_text("rect").replace("(thickness 1.6)", "(thickness 2.4)", 1), t)
                before = toml.read_bytes()
                _, msg = drawing.edit_file(toml, pcb)
                self.assertEqual(toml.read_bytes(), before)
                self.assertIn("could not be corrected", msg)
                self.assertIn(f"'{label}', the board thickness: .063 in the label, .094 [2.40] in Board Setup", msg)
                unchanged = self.project(board_text("rect"), t)                # 1.6 mm: .063 agrees, nothing said
                self.assertNotIn("stack-up", drawing.edit_file(*unchanged)[1].lower())

    def test_a_finish_spelled_tin_slash_lead(self):
        """Round 2, 3: the bracketed ratio belongs to the finish, so none is left behind the new name."""
        t = typed_toml().replace("FINISH: ELECTROLESS NICKEL IMMERSION GOLD (ENIG),", "FINISH: TIN/LEAD (63/37),")
        toml, pcb = self.project(board_text("rect"), t)                     # Board Setup: ENIG, a listed finish
        _, msg = drawing.edit_file(toml, pcb)
        self.assertEqual(toml.read_bytes(), t.replace("FINISH: TIN/LEAD (63/37),", "FINISH: ELECTROLESS NICKEL "
                                                      "IMMERSION GOLD (ENIG),").encode("utf-8"))
        self.assertIn("TIN/LEAD (63/37) -> ELECTROLESS NICKEL IMMERSION GOLD (ENIG)", msg)
        t = typed_toml().replace("FINISH: ELECTROLESS NICKEL IMMERSION GOLD (ENIG),", "FINISH: TIN/LEAD (63/37) PER "
                                 "MIL-STD-275,")                            # more than the finish before the comma
        toml, pcb = self.project(board_text("rect"), t)
        before = toml.read_bytes()
        _, msg = drawing.edit_file(toml, pcb)
        self.assertEqual(toml.read_bytes(), before)
        self.assertIn("could not be corrected", msg)
        self.assertIn("'FINISH: TIN/LEAD (63/37) PER MIL-STD-275,', the finish", msg)

    def test_every_fixture_drawing_with_a_stack_up_is_left_alone_on_its_own_board(self):
        """Round 2, 1: nothing changed in Board Setup, so nothing is corrected or said (files are only read)."""
        fx = HERE / "fixtures"
        tomls = [p for p in sorted(fx.rglob("*.toml")) if 'type = "stackup"' in p.read_text(encoding="utf-8")]
        self.assertTrue(tomls)
        for path in tomls:
            text, ran = path.read_text(encoding="utf-8"), 0
            for pcb in sorted(path.parent.glob("*.kicad_pcb")):
                if ".golden." in pcb.name:
                    continue
                said = []
                try:
                    _, msg = drawing.edit_text(tomllib.loads(text), pcb.read_bytes().decode("utf-8"), pcb, text, said)
                except FabError:
                    continue                                    # the drawing is not for this board
                ran += 1
                with self.subTest(f"{path.relative_to(fx)} on {pcb.name}"):
                    self.assertEqual(said, [])
                    self.assertNotIn("stack-up", msg.lower())
            self.assertGreater(ran, 0, path)

    def test_refresh_preview_draws_the_correction_and_writes_nothing(self):
        from fabspec import preview
        toml, pcb = self.project(FACTS[0][1](board_text("rect")), typed_toml())
        before, board_before = toml.read_bytes(), pcb.read_bytes()
        said = []
        out = preview.edit(pcb, toml.read_text(encoding="utf-8"), None, said)
        self.assertIn(".094 [2.40]", texts(out))
        self.assertEqual((toml.read_bytes(), pcb.read_bytes()), (before, board_before))
        self.assertEqual(len(said), 1)
        self.assertIn("will be corrected at Generate", said[0])
        self.assertIn(".063 [1.60] -> .094 [2.40]", said[0])


class ViewTitles(Base):
    """Round 2 B."""

    @staticmethod
    def spans(board):
        """-> [(text, left x, right x)] of the view titles on `board` text (the texts that end the sheets' titles)."""
        out = []
        for m in re.finditer(r'\(gr_text "([^"\\]*(?:SIDE \(LAYER \d+\)|VIEWED FROM[^"\\]*))"\s+\(at ([-\d.]+) ', board):
            w = len(m.group(1)) * drawing.CH * (drawing.STYLE["VIEW"] if "LAYER" in m.group(1) else
                                                 drawing.STYLE["TXT"])
            out.append((m.group(1), float(m.group(2)) - w / 2, float(m.group(2)) + w / 2))
        return out

    def test_every_title_clears_the_notes_column_on_each_fixture(self):
        for name in ("rect", "round", "arcs"):
            toml = drafted(name)
            self.assertRegex(toml, r'(?m)^VT = "C\.x( \+ [\d.]+)?"')
            out, _ = scratch_edit(self, toml, board_text(name))
            spans = self.spans(out)
            self.assertEqual(len(spans), 3, (name, spans))              # sheet 1's title, sheet 2's title and its subtitle
            for text, left, right in spans:
                self.assertGreaterEqual(left, draft.NOTES_X[1] + draft.MARGIN[0] - 1e-6, (name, text))

    def test_a_title_wider_than_the_gap_is_shifted_by_a_number_so_it_still_follows_the_board(self):
        with mock.patch.dict(drawing.STYLE, {"VIEW": 6.0}):               # wide enough to reach the notes
            lines = []
            toml = drafted(lines=lines)
            out, _ = scratch_edit(self, toml, board_text("rect"))
        self.assertRegex(toml, r'(?m)^VT = "C\.x \+ [\d.]+"')
        self.assertFalse([ln for ln in lines if ln.startswith("view titles:")], lines)
        for text, left, _ in self.spans(out):
            self.assertGreaterEqual(left, draft.NOTES_X[1] + draft.MARGIN[0] - 1e-6, text)

    def test_a_board_that_leaves_no_room_for_the_titles_is_said(self):
        lines = []
        with mock.patch.dict(drawing.STYLE, {"VIEW": 12.0}):             # titles 240 mm wide
            drafted(lines=lines)
        said = [ln for ln in lines if ln.startswith("view titles:")]
        self.assertEqual(len(said), 1, lines)                              # once, though render() runs more than once
        self.assertIn("not room", said[0])
        lines = []
        drafted(lines=lines)
        self.assertFalse(any(ln.startswith("view titles:") for ln in lines), lines)


class StackUpDatumFollowsDatums(Base):
    """Issue #93: the stack-up's datum A is drawn only while the Datum feature symbols element is on."""

    def printed(self, off=None):
        data = tomllib.loads(drafted())
        if off is None:
            data.pop("spec", None)                                  # no [spec]: nothing is switched off
            data["notes"]["text"] = "1.|A NOTE\n"                   # and the notes are typed
            data["sheet1"] = [i for i in data["sheet1"] if i["type"] == "stackup"]    # the rest cites note[...]
            data["sheet2"] = []
            st = data["sheet1"][0]
            st.update(at=[10, 10], layers=[{"h": 2, "fill": "solid", "labels": ["L1 PRIMARY"]}], legend=None)
            for k in ("legend", "legend_primary", "thickness"):
                st.pop(k, None)
            data["geometry"].pop("DT_BOTTOM", None)
            data["geometry"].pop("checks", None)
        else:
            data["spec"].setdefault("elements", {})["off"] = off
        return set(texts(drawing.edit_text(data, board_text("rect"), FXB / "rect" / "rect.kicad_pcb")[0]))

    def test_datums_off_draws_no_datum_a(self):
        shown = self.printed(["datums"])
        self.assertNotIn("PRIMARY SIDE", shown)
        self.assertIn("L1 PRIMARY: 1 OZ CU", shown)                 # the layer labels still say which side

    def test_datums_on_and_fcf_off_draws_datum_a(self):
        self.assertIn("PRIMARY SIDE", self.printed(["fcf"]))

    def test_no_spec_draws_datum_a(self):
        self.assertIn("PRIMARY SIDE", self.printed())
