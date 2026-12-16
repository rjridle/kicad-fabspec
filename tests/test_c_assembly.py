"""test_c_assembly.py -- tests for fabspec/assembly.py: settings, notes, tables, glyphs, BOM export, build

Tests for fabspec/assembly.py (WP-C): settings, notes, tables, glyphs, BOM export, build

Unit tests need only reportlab and pypdf; the build and BOM-export tests also need
kicad-cli. The regression against real boards is skipped unless FABSPEC_ASSEMBLY_BOARDS
(a folder of board copies) and FABSPEC_ASSEMBLY_REFS (the reference *_ASSEMBLY.pdf made
by the original script, same names) are set, and needs pdftoppm and pdftotext.

Usage:
  python3 -m unittest tests.test_c_assembly      (from the plugin tree root, PYTHONPATH=.)
  tests/run.sh                        (runs every test file by discovery)

Outputs:
  unittest's report; scratch files only in temporary directories, removed afterwards.

Library: imported by tests/run.sh (unittest discovery)
"""
import csv
import os
import shutil
import subprocess
import tempfile
import tomllib
import unittest
from pathlib import Path

from fabspec import FabError

try:
    import pypdf
    import reportlab
    from fabspec import assembly
except ImportError as e:   # pragma: no cover
    raise unittest.SkipTest(f"needs pypdf and reportlab: {e}")

FIX = Path(__file__).resolve().parent / "fixtures" / "c"
BOARD = FIX / "board"
CLI = shutil.which("kicad-cli")


def pdf_text(path):
    return "\n".join(p.extract_text() for p in pypdf.PdfReader(str(path)).pages)


class Settings(unittest.TestCase):
    def test_defaults_are_generic(self):
        s = assembly.settings({})
        self.assertEqual((s["paper"], s["scale"], s["min_ref_mm"]), ("A3", 3, 0.7))
        self.assertEqual((s["high_z_parts"], s["high_z_note"], s["workmanship"]), ([], "", ""))

    def test_no_project_wording_in_the_defaults(self):
        text = repr(assembly.DEFAULTS)
        for word in ("OPA", "AD8627", "J-STD", "Trailblazer"):
            self.assertNotIn(word, text)

    def test_toml_table_overrides(self):
        with open(FIX / "assembly_hz.toml", "rb") as f:
            cfg = tomllib.load(f)["assembly"]
        s = assembly.settings(cfg)
        self.assertEqual(s["high_z_parts"], ["TESTAMP"])
        self.assertEqual(s["paper"], "A3")

    def test_dwg_no_is_empty_by_default_and_must_be_a_string(self):
        self.assertEqual(assembly.settings({})["dwg_no"], "")
        self.assertEqual(assembly.settings({"dwg_no": "  X-1 "})["dwg_no"], "X-1")
        with self.assertRaises(FabError):
            assembly.settings({"dwg_no": 12})

    def test_frames_is_auto_by_default_and_must_be_a_list_of_references(self):
        self.assertIsNone(assembly.settings({})["frames"])
        self.assertEqual(assembly.settings({"frames": ["J4"]})["frames"], ["J4"])
        for bad in ("J4", [4]):
            with self.assertRaises(FabError, msg=bad):
                assembly.settings({"frames": bad})

    def test_bad_values_are_fab_errors(self):
        for cfg in ({"nope": 1}, {"paper": "A9"}, {"scale": "big"}, {"polarized": "("}):
            with self.assertRaises(FabError, msg=cfg):
                assembly.settings(cfg)


def footprint(ref, x, y, dnp, half=0.5):
    """A footprint as a .kicad_pcb holds it: origin, attributes and a square courtyard."""
    return (f'\t(footprint "Lib:{ref}"\n\t\t(layer "F.Cu")\n\t\t(at {x} {y})\n'
            f'\t\t(property "Reference" "{ref}"\n\t\t\t(at 0 0 0)\n\t\t)\n'
            f'\t\t(attr smd{" dnp" if dnp else ""})\n'
            f'\t\t(fp_rect\n\t\t\t(start -{half} -{half})\n\t\t\t(end {half} {half})\n'
            f'\t\t\t(layer "F.CrtYd")\n\t\t)\n\t)\n')


class Frames(unittest.TestCase):
    # Two DNP parts, a shield frame (J4) and a connector (J1), each enclosing a fitted resistor.
    BOARD = ("(kicad_pcb\n" + footprint("J4", 100, 100, True, 10) + footprint("R1", 101, 101, False)
             + footprint("J1", 130, 100, True, 10) + footprint("R2", 131, 100, False) + ")\n")

    def plotted(self, named):
        """(frame refs, refs still DNP in the plot copy) for frames = named."""
        text, frames = assembly.plot_copy(self.BOARD, {}, "A3", 0.7, named)
        still = sorted(ref for s, e, ref, *_ in assembly.footprints(text) if "dnp" in text[s:e])
        return frames, still

    def test_without_the_key_every_dnp_part_enclosing_a_part_is_a_frame(self):
        self.assertEqual(self.plotted(None), (["J1", "J4"], []))

    def test_the_key_names_the_frames_and_the_other_dnp_parts_keep_their_x(self):
        self.assertEqual(self.plotted(["J4"]), (["J4"], ["J1"]))


class Notes(unittest.TestCase):
    def lines(self, cfg):
        # notes() takes (fit, side, frames, overrides, s); no parts at all is enough here
        return assembly.notes([], {}, {}, {}, assembly.settings(cfg))

    def test_no_high_z_or_workmanship_note_unless_configured(self):
        text = "\n".join(self.lines({}))
        self.assertNotIn("HIGH", text.upper().replace("HIGH-", "HIGH_"))
        self.assertNotIn("Class 3", text)

    def test_workmanship_line_when_configured(self):
        with open(FIX / "assembly_hz.toml", "rb") as f:
            cfg = tomllib.load(f)["assembly"]
        self.assertIn("Workmanship target: Class 3.", self.lines(cfg))


def part(refs, value="10k", desc="RES 10K OHM 0603", pkg="R_0603_1608Metric", mpn="RES-10K", side="top"):
    """A row as bom_groups() makes them."""
    return {"dnp": False, "refs": refs, "qty": len(refs), "value": value, "desc": desc, "mfr": "Acme",
            "mpn": mpn, "pkg": pkg, "fp": f"Lib:{pkg}", "side": side}


def build_table(rows, dnp=False):
    from reportlab.lib.pagesizes import A3
    from reportlab.platypus import SimpleDocTemplate
    out = Path(tempfile.mkdtemp(prefix="fabspec-c-")) / "t.pdf"
    doc = SimpleDocTemplate(str(out), pagesize=A3)
    doc.build([assembly._table(rows, dnp, doc.width, assembly._styles())])
    return out


class Tables(unittest.TestCase):
    def test_long_table_splits_across_pages_with_a_repeated_header(self):
        out = build_table([part([f"R{i}"]) for i in range(200)])
        self.addCleanup(shutil.rmtree, out.parent, True)
        pages = pypdf.PdfReader(str(out)).pages
        self.assertGreater(len(pages), 1)
        for page in pages:
            self.assertIn("Manufacturer", page.extract_text())   # the header row repeats

    def test_long_package_names_are_not_cut_mid_word(self):
        name = "DSUB-9_Socket_Horizontal_P2.77x2.84mm_EdgePinOffset9.40mm"
        out = build_table([part(["J1"], value="DB9", pkg=name), part(["U1"], value="X", pkg="SOIC-8")])
        self.addCleanup(shutil.rmtree, out.parent, True)
        self.assertIn(name, pdf_text(out).replace("\n", ""))


class Glyphs(unittest.TestCase):
    def test_the_shipped_font_draws_the_special_characters(self):
        """Ø ± — µ Ω must be in the PDF's text (the built-in Helvetica has no Ω)."""
        with tempfile.TemporaryDirectory() as d:
            out = Path(d) / "p1.pdf"
            desc = "Ø 3.9 mm ± 1 % — 10 µF 50 Ω"
            tb = {"title": "T", "rev": "-", "date": "2026-11-11"}
            assembly.write_page1(out, "A3", "demo", tb, [desc], [part(["C1"], desc=desc)], [])
            text = pdf_text(out)
            for ch in "Ø±—µΩ":
                self.assertIn(ch, text, f"{ch!r} missing from the page text")
            fonts = {str(f.get("/BaseFont")) for page in pypdf.PdfReader(str(out)).pages
                     for f in (x.get_object() for x in page["/Resources"]["/Font"].values())}
            self.assertTrue(any("DejaVuSans" in f for f in fonts), fonts)


class SheetNumbers(unittest.TestCase):
    def test_sheet_copy_writes_number_and_count_as_literals(self):
        # ${#} is the sheet number, ${##} the sheet count
        out = assembly.sheet_copy('"${#}" of "${##}"', 3, 4)
        self.assertEqual(out, '"3" of "4"')

    def test_a_failed_plot_leaves_the_board_and_folder_untouched(self):
        class Boom:
            def run(self, args, cwd):
                raise FabError("plot failed")

        d = Path(tempfile.mkdtemp(prefix="fabspec-c-"))
        try:
            board = d / "board"
            shutil.copytree(BOARD, board)
            before = {p: p.read_bytes() for p in board.rglob("*") if p.is_file()}
            with self.assertRaises(FabError):
                assembly.build(Boom(), board / "demo.kicad_pcb", {}, lambda m: None)
            after = {p: p.read_bytes() for p in board.rglob("*") if p.is_file()}
            self.assertEqual(before, after)
            self.assertEqual(list(board.glob(".fabspec-*")), [])
        finally:
            shutil.rmtree(d, True)


@unittest.skipUnless(CLI, "kicad-cli not found")
class WithKicad(unittest.TestCase):
    """Each build takes about half a minute (several kicad-cli runs), so two are shared."""

    @staticmethod
    def make_board(bom=True):
        d = Path(tempfile.mkdtemp(prefix="fabspec-c-"))
        board = d / "board"
        shutil.copytree(BOARD, board)
        if not bom:
            (board / "fabrication" / "demo_BOM.csv").unlink()
        return board

    @staticmethod
    def build(board, cfg=None, messages=None):
        from fabspec import runner
        return assembly.build(runner.Cli(), board / "demo.kicad_pcb", cfg or {},
                              (messages if messages is not None else []).append)

    @classmethod
    def setUpClass(cls):
        cls.board = cls.make_board()
        cls.pcb_before = (cls.board / "demo.kicad_pcb").read_bytes()
        cls.out = cls.build(cls.board)
        cls.plain_pdf = cls.out.read_bytes()
        cls.plain = pdf_text(cls.out)
        with open(FIX / "assembly_hz.toml", "rb") as f:
            cfg = tomllib.load(f)["assembly"]
        cls.configured = pdf_text(cls.build(cls.board, cfg)).replace("\n", " ")
        cls.numbered = cls.build(cls.board, {"dwg_no": 'ASSY-0042 "B"'})

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.board.parent, True)

    def test_build_makes_four_pages_and_leaves_the_project_clean(self):
        self.assertEqual(self.out, self.board / "fabrication" / "demo_ASSEMBLY.pdf")
        self.assertEqual(len(pypdf.PdfReader(str(self.out)).pages), 4)
        self.assertEqual((self.board / "demo.kicad_pcb").read_bytes(), self.pcb_before,
                         "the board file must not change")
        self.assertEqual(list(self.board.glob(".fabspec-*")), [], "temporary folder left behind")

    @unittest.skipUnless(shutil.which("pdftotext"), "pdftotext not found")
    def test_views_carry_their_own_sheet_number_and_the_assembly_title(self):
        # kicad-cli plots every view as "1 of 1" on the board's own title block (issue 25)
        for n in (2, 3):
            text = subprocess.run(["pdftotext", "-f", str(n), "-l", str(n), "-layout",
                                   str(self.out), "-"], capture_output=True, text=True,
                                  check=True).stdout
            self.assertRegex(text, rf"SHEET:\s*{n}\s*of\s*4", f"page {n}")
            self.assertNotRegex(text, r"SHEET:\s*1\s*of\s*1", f"page {n}")
            self.assertIn("ASSEMBLY DRAWING", text, f"page {n}")
            self.assertIn("demo_ASSEMBLY.pdf", text, f"page {n}")

    @staticmethod
    def page_text(pdf, n):
        return subprocess.run(["pdftotext", "-f", str(n), "-l", str(n), "-layout", str(pdf), "-"],
                              capture_output=True, text=True, check=True).stdout

    @unittest.skipUnless(shutil.which("pdftotext"), "pdftotext not found")
    def test_dwg_no_is_the_boards_unless_the_toml_sets_one(self):
        plain = self.board.parent / "plain.pdf"
        plain.write_bytes(self.plain_pdf)
        for n in (2, 3):
            self.assertIn("[DWG NO]", self.page_text(plain, n), f"page {n} keeps the board's number")
            self.assertNotIn("ASSY-0042", self.page_text(plain, n))

    @unittest.skipUnless(shutil.which("pdftotext"), "pdftotext not found")
    def test_dwg_no_key_is_printed_on_the_views(self):
        for n in (2, 3):
            text = self.page_text(self.numbered, n)
            self.assertIn('ASSY-0042 "B"', text, f"page {n}")
            self.assertNotIn("[DWG NO]", text, f"page {n}")
        self.assertEqual((self.board / "demo.kicad_pcb").read_bytes(), self.pcb_before)

    @unittest.skipUnless(shutil.which("pdftotext"), "pdftotext not found")
    def test_margin_dwg_no_strip_prints_the_drawing_number_not_the_file_name(self):
        # the rotated DWG NO strip in the left margin (issue 59); -layout keeps it as a line of its own
        plain = self.board.parent / "plain-strip.pdf"
        plain.write_bytes(self.plain_pdf)
        for pdf, number in ((plain, "[DWG NO]"), (self.numbered, 'ASSY-0042 "B"')):
            for n in (2, 3):
                lines = [" ".join(ln.split()) for ln in self.page_text(pdf, n).splitlines()]
                where = f"page {n}, number {number}"
                self.assertIn(number, lines, f"strip: {where}")
                self.assertTrue(any(ln.endswith(f"36FC1 {number} -") for ln in lines),
                                f"title block box: {where}")
                self.assertNotIn("demo_ASSEMBLY.pdf", lines, f"the strip is not the file name: {where}")
                self.assertTrue(any(ln.startswith("DRAWING FILE:") and "demo_ASSEMBLY.pdf" in ln
                                    for ln in lines), f"DRAWING FILE box keeps the file name: {where}")

    def test_page_text(self):
        flat = self.plain.replace("\n", " ")
        for word in ("INSTALL (6 parts)", "DO NOT INSTALL (1 parts)", "C9", "R1, R2"):
            self.assertIn(word, flat)
        for ch in "Ø±µΩ":
            self.assertIn(ch, self.plain)

    def test_overrides_csv_installs_a_dnp_part_and_adds_its_note(self):
        self.assertIn("Install D1 (build deviation).", self.plain.replace("\n", " "))

    def test_pnp_file_decides_the_side(self):
        self.assertIn("Bottom-side parts: U1.", self.plain.replace("\n", " "))

    def test_high_z_and_workmanship_notes_only_when_configured(self):
        self.assertNotIn("High-impedance input", self.plain)
        self.assertNotIn("Workmanship target", self.plain)
        self.assertIn("High-impedance input (U1)", self.configured)
        self.assertIn("Workmanship target: Class 3.", self.configured)

    def test_export_bom_matches_the_layout_the_drawing_reads(self):
        d = Path(tempfile.mkdtemp(prefix="fabspec-c-"))
        self.addCleanup(shutil.rmtree, d, True)
        shutil.copy(BOARD / "demo.kicad_sch", d)
        shutil.copy(BOARD / "demo.kicad_pro", d)
        from fabspec import runner
        assembly.export_bom(runner.Cli(), d, "demo", "bom.csv")
        with open(d / "bom.csv", newline="", encoding="utf-8") as f:
            rows = list(csv.DictReader(f))
        self.assertEqual([r["Reference"] for r in rows], ["R1", "R2"])
        self.assertEqual(rows[0]["Qty"], "1")
        self.assertEqual(rows[0]["MPN"], "RES-10K")
        self.assertEqual((rows[0]["DNP"], rows[1]["DNP"]), ("", "DNP"))
        self.assertEqual(list(rows[0]), ["Reference", "Qty", "Value", "Footprint", "Datasheet",
                                         "Manufacturer", "Package", "Description", "URL", "MPN",
                                         "Digikey", "Part Type", "Tolerance", "Voltage Rating",
                                         "Mounting Type", "Power Rating", "DNP"])

    def test_missing_bom_is_exported_not_an_error(self):
        board = self.make_board(bom=False)
        self.addCleanup(shutil.rmtree, board.parent, True)
        msgs = []
        out = self.build(board, messages=msgs)
        self.assertTrue(out.exists())
        self.assertTrue(any("exporting a BOM" in m for m in msgs), msgs)
        self.assertFalse((board / "fabrication" / "demo_BOM.csv").exists(),
                         "the exported BOM is used for the run, not left among the project's files")
        self.assertIn("R1", pdf_text(out))

    def test_no_bom_and_no_schematic_says_so(self):
        board = self.make_board(bom=False)
        self.addCleanup(shutil.rmtree, board.parent, True)
        (board / "demo.kicad_sch").unlink()
        with self.assertRaisesRegex(FabError, "no fabrication/demo_BOM.csv"):
            self.build(board)

    def test_bad_config_is_a_fab_error_before_any_work(self):
        with self.assertRaises(FabError):
            self.build(self.board, {"paper": "A9"})
        self.assertEqual(list(self.board.glob(".fabspec-*")), [])


def _tool(name):
    return shutil.which(name)


@unittest.skipUnless(os.environ.get("FABSPEC_ASSEMBLY_BOARDS") and os.environ.get("FABSPEC_ASSEMBLY_REFS")
                     and CLI and _tool("pdftoppm") and _tool("pdftotext"),
                     "set FABSPEC_ASSEMBLY_BOARDS and FABSPEC_ASSEMBLY_REFS (see the module docstring)")
class Regression(unittest.TestCase):
    """New output against the original script's: pages 2-3 pixel-identical at 150 dpi,
    pages 1 and 4 the same words in the same order."""

    def test_boards(self):
        from fabspec import runner
        boards, refs = Path(os.environ["FABSPEC_ASSEMBLY_BOARDS"]), Path(os.environ["FABSPEC_ASSEMBLY_REFS"])
        for ref in sorted(refs.glob("*_ASSEMBLY.pdf")):
            name = ref.name[:-len("_ASSEMBLY.pdf")]
            with self.subTest(board=name):
                with tempfile.TemporaryDirectory() as d:
                    work = Path(d) / name
                    shutil.copytree(boards / name, work)
                    new = assembly.build(runner.Cli(), work / f"{name}.kicad_pcb", self.cfg(work), lambda s: None)
                    for page in (2, 3):
                        a = self.ppm(ref, page, Path(d) / "a")
                        b = self.ppm(new, page, Path(d) / "b")
                        self.assertEqual(a, b, f"page {page} differs")
                    for page in (1, 4):
                        self.assertEqual(self.words(ref, page), self.words(new, page), f"page {page} words")

    @staticmethod
    def cfg(work):
        toml = work / "fabrication" / "fab_drawing.toml"
        with open(toml, "rb") as f:
            return tomllib.load(f).get("assembly", {})

    @staticmethod
    def ppm(pdf, page, prefix):
        subprocess.run(["pdftoppm", "-r", "150", "-f", str(page), "-l", str(page), "-singlefile",
                        str(pdf), str(prefix)], check=True)
        return Path(f"{prefix}.ppm").read_bytes()

    @staticmethod
    def words(pdf, page):
        return subprocess.run(["pdftotext", "-raw", "-f", str(page), "-l", str(page), str(pdf), "-"],
                              check=True, capture_output=True, text=True).stdout.split()


if __name__ == "__main__":
    unittest.main()
