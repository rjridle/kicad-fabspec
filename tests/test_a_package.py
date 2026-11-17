"""test_a_package.py -- tests for fabspec.export and fabspec.package, with a fake kicad-cli

Tests for fabspec.export and fabspec.package, with a fake kicad-cli (no KiCad needed).

Usage:
  python3 -m unittest tests.test_a_package      (from the plugin tree root, PYTHONPATH=.)
  tests/run.sh                        (runs every test file by discovery)

Outputs:
  unittest's report; scratch files only in temporary directories, removed afterwards.

Library: imported by tests/run.sh (unittest discovery)
"""
import re
import shutil
import tempfile
import unittest
import zipfile
from pathlib import Path

from fabspec import FabError, export, package

FX = Path(__file__).resolve().parent / "fixtures" / "a"

README = """\
Board README

FILES (Gerber RS-274X X2, mm; Excellon, mm; all data viewed from the
       primary (top) side, layer 1)
  bd-F_Cu.gbr           Layer 1 copper
  bd-PTH.drl            Plated holes
  bd-job.gbrjob         Job file
  bd.pdf                Schematic
  bd_FAB_DRAWING.pdf    The fabrication drawing,
                        2 sheets
  Reference only, not for fabrication: -F/B_Fab, -Margin.

OTHER
  bd-B_Cu.gbr           not in the FILES section
"""


class FakeCli:
    """Writes the files kicad-cli would, with a date line that changes every call."""

    def __init__(self, copper="copper A", start=0):
        self.calls, self.n, self.copper = [], start, copper

    def run(self, args, cwd):
        self.calls.append(list(args))
        self.n += 1
        out = args[args.index("-o") + 1]
        stamp = f"2026-11-11 10:00:{self.n:02d}"
        if args[:3] == ["pcb", "export", "gerbers"]:
            files = {"bd-F_Cu.gbr": self.copper, "bd-job.gbrjob": '  "CreationDate": "%s"' % stamp,
                     "bd-Edge_Cuts.gbr": "edge"}
            for n, body in files.items():
                (Path(cwd) / out / n).write_bytes(
                    f"G04 Created by KiCad (PCBNEW 10.0.8) date {stamp}*\r\n{body}\r\n".encode())
        elif args[:3] == ["pcb", "export", "drill"]:
            n = "bd-PTH.drl" if "excellon" in args else "bd-PTH-drl.gbr"
            (Path(cwd) / out / n).write_bytes(f"; DRILL file KiCad 10.0.8 date {stamp}\r\nholes\r\n".encode())
        elif args[:3] == ["pcb", "export", "ipcd356"]:
            (Path(cwd) / out).write_bytes(b"P  JOB   bd\r\n")
        elif args[:3] == ["pcb", "export", "pos"]:
            (Path(cwd) / out).write_bytes(b"Ref,Val,PosX\r\nC1,100nF,110\r\n")
        elif args[:3] == ["sch", "export", "pdf"]:
            (Path(cwd) / out).write_bytes(b"%PDF-" + stamp.encode())
        return ""


class Scratch(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.dir = Path(self._tmp.name)
        self.pcb = self.dir / "bd.kicad_pcb"
        self.pcb.write_text("(kicad_pcb\r\n\t(general)\r\n)\r\n", encoding="utf-8", newline="")
        (self.dir / "bd.kicad_sch").write_text("(kicad_sch)\n", encoding="utf-8")
        self.fab = self.dir / "fabrication"
        self.fab.mkdir()

    def leftovers(self):
        return [p.name for p in self.dir.glob(".fabspec-*")]


class TestReadme(unittest.TestCase):
    def test_files_section(self):
        self.assertEqual(package.readme_files(README, "bd"),
                         ["bd-F_Cu.gbr", "bd-PTH.drl", "bd-job.gbrjob", "bd.pdf", "bd_FAB_DRAWING.pdf"])

    def test_table_cells(self):
        data = {"sheet1": [{"type": "text"}, {"title": "T", "rows": [["bd-F_Cu.gbr", "x"], ["MICD", "y"]]}],
                "sheet2": [{"rows": [["bd.pdf", "z"], ["bd-F_Cu.gbr", "dup"]]}]}
        self.assertEqual(package.table_files(data, "bd"), ["bd-F_Cu.gbr", "bd.pdf"])

    def test_zip_name(self):
        self.assertEqual(package.zip_name(Path("/x/bd.kicad_pcb"), {}, "2026-11-11"), "bd_fab_2026-11-11.zip")
        self.assertEqual(package.zip_name(Path("/x/bd.kicad_pcb"), {"zip": "{name}-{date}.zip"}, "d"), "bd-d.zip")
        with self.assertRaises(FabError):
            package.zip_name(Path("/x/bd.kicad_pcb"), {"zip": "{oops}.zip"}, "d")


class TestExport(Scratch):
    def run_export(self, cli, cfg=None, **kw):
        msgs = []
        w = export.export_data(cli, self.pcb, cfg or {}, msgs.append)
        return w, msgs

    def test_exports_the_whole_set_and_schematic(self):
        cli = FakeCli()
        warnings, _ = self.run_export(cli)
        g = self.fab / "gerbers"
        self.assertEqual(sorted(p.name for p in g.iterdir()),
                         ["bd-Edge_Cuts.gbr", "bd-F_Cu.gbr", "bd-PTH-drl.gbr", "bd-PTH.drl", "bd-job.gbrjob",
                          "bd.d356"])
        self.assertTrue((self.fab / "bd.pdf").is_file())
        self.assertEqual(warnings, [])
        self.assertEqual(self.leftovers(), [])
        for args in cli.calls:                      # relative paths, never absolute
            self.assertFalse(any(a.startswith("/") for a in args), args)
        gerber = cli.calls[0]
        self.assertEqual(gerber[:5], ["pcb", "export", "gerbers", "--board-plot-params", "-o"])

    def test_the_ipc_d356_netlist_goes_with_the_gerbers_unless_switched_off(self):
        cli = FakeCli()
        self.run_export(cli)
        net = [c for c in cli.calls if c[:3] == ["pcb", "export", "ipcd356"]]
        self.assertEqual(len(net), 1)
        self.assertEqual(net[0][3:5], ["-o", net[0][4]])
        self.assertTrue(net[0][4].endswith("/bd.d356"), net[0])
        self.assertEqual(net[0][-1], "bd.kicad_pcb")
        self.assertTrue((self.fab / "gerbers" / "bd.d356").is_file())
        cli = FakeCli()
        self.fab.joinpath("gerbers", "bd.d356").unlink()
        self.run_export(cli, {"netlist": False})
        self.assertFalse(any(c[:3] == ["pcb", "export", "ipcd356"] for c in cli.calls))
        self.assertFalse((self.fab / "gerbers" / "bd.d356").exists())

    def test_drill_origin_follows_the_board(self):
        cli = FakeCli()
        self.run_export(cli)
        self.assertFalse(any("--drill-origin" in c for c in cli.calls))
        self.pcb.write_text("(kicad_pcb (setup (pcbplotparams (useauxorigin yes))))\n", encoding="utf-8")
        cli = FakeCli()
        self.run_export(cli)
        drills = [c for c in cli.calls if c[:3] == ["pcb", "export", "drill"]]
        self.assertEqual(len(drills), 2)
        for c in drills:
            self.assertEqual(c[c.index("--drill-origin") + 1], "plot")

    def test_config_overrides(self):
        cli = FakeCli()
        cfg = {"gerbers": ["--no-protel-ext", "-l", "F.Cu"], "drills": [["--format", "excellon"]],
               "drill_origin": "absolute", "schematic": False, "netlist": False}
        self.run_export(cli, cfg)
        self.assertEqual(cli.calls[0][3:6], ["--no-protel-ext", "-l", "F.Cu"])
        self.assertEqual(len(cli.calls), 2)
        self.assertNotIn("--drill-origin", cli.calls[1])
        self.assertFalse((self.fab / "bd.pdf").exists())

    def test_date_only_changes_are_not_reported_but_files_are_replaced(self):
        self.run_export(FakeCli())
        first = (self.fab / "gerbers" / "bd-F_Cu.gbr").read_bytes()
        warnings, msgs = self.run_export(FakeCli(start=20))
        self.assertEqual(warnings, [])
        self.assertTrue(any("0 changed beyond dates" in m for m in msgs), msgs)
        self.assertNotEqual((self.fab / "gerbers" / "bd-F_Cu.gbr").read_bytes(), first)    # whole set rewritten

    def test_copper_change_warns(self):
        self.run_export(FakeCli())
        warnings, msgs = self.run_export(FakeCli(copper="copper B", start=20))
        self.assertEqual(len(warnings), 1)
        self.assertIn("bd-F_Cu.gbr", warnings[0])

    def test_date_filter(self):
        a = b"%TF.CreationDate,2026-11-11T16:39:07-05:00*%\r\nG04 Created by KiCad (PCBNEW 10.0.8) date 2026-11-11 16:39:07*\r\nX\r\n"
        b = a.replace(b"07", b"09")
        self.assertEqual(export.strip_dates(a), export.strip_dates(b))
        self.assertNotEqual(export.strip_dates(a), export.strip_dates(a.replace(b"X", b"Y")))
        for line in (b"; #@! TF.CreationDate,2026-11-11T16:39:08-05:00", b"; DRILL file KiCad 10.0.8 date 2026-11-11T16:39:08",
                     b'    "CreationDate": "2026-11-11T16:39:07-05:00"', b"/CreationDate (D:2026:11:11:16:55:27)"):
            self.assertEqual(export.strip_dates(line), [])


class TestZip(Scratch):
    def make_outputs(self):
        (self.fab / "gerbers").mkdir()
        for n in ("bd-F_Cu.gbr", "bd-PTH.drl", "bd-job.gbrjob", "bd-B_Cu.gbr"):
            (self.fab / "gerbers" / n).write_text(n, encoding="utf-8")
        for n in ("bd.pdf", "bd_FAB_DRAWING.pdf"):
            (self.fab / n).write_text(n, encoding="utf-8")

    def test_zip_has_readme_files_in_order_then_readme(self):
        self.make_outputs()
        (self.fab / "README.txt").write_text(README, encoding="utf-8")
        dst = self.dir / "z.zip"
        package.build_zip(self.pcb, {}, dst, lambda s: None)
        self.assertEqual(zipfile.ZipFile(dst).namelist(),
                         ["bd-F_Cu.gbr", "bd-PTH.drl", "bd-job.gbrjob", "bd.pdf", "bd_FAB_DRAWING.pdf", "README.txt"])

    def test_the_zip_admits_the_d356_netlist(self):
        self.make_outputs()
        (self.fab / "gerbers" / "bd.d356").write_text("net", encoding="utf-8")
        (self.fab / "README.txt").write_text(README.replace("  bd.pdf  ", "  bd.d356               IPC-D-356 netlist\n  bd.pdf  ", 1),
                                             encoding="utf-8")
        dst = self.dir / "z.zip"
        package.build_zip(self.pcb, {}, dst, lambda s: None)
        self.assertIn("bd.d356", zipfile.ZipFile(dst).namelist())
        data = {"sheet1": [{"rows": [["bd-F_Cu.gbr", "c"], ["bd.d356", "n"]]}]}
        self.assertEqual(package.table_files(data, "bd"), ["bd-F_Cu.gbr", "bd.d356"])

    def test_missing_file_is_an_error(self):
        self.make_outputs()
        (self.fab / "README.txt").write_text(README, encoding="utf-8")
        (self.fab / "gerbers" / "bd-PTH.drl").unlink()
        with self.assertRaises(FabError) as cm:
            package.build_zip(self.pcb, {}, self.dir / "z.zip", lambda s: None)
        self.assertIn("bd-PTH.drl", str(cm.exception))

    def test_without_readme_uses_the_table_and_says_so(self):
        self.make_outputs()
        data = {"sheet1": [{"rows": [["bd-F_Cu.gbr", "c"], ["bd.pdf", "s"], ["MICD", "m"]]}]}
        msgs = []
        package.build_zip(self.pcb, data, self.dir / "z.zip", msgs.append)
        self.assertEqual(zipfile.ZipFile(self.dir / "z.zip").namelist(), ["bd-F_Cu.gbr", "bd.pdf", "bd_FAB_DRAWING.pdf"])
        self.assertTrue(any("README" in m for m in msgs))

    def test_the_zip_takes_a_csv_line_in_a_subfolder_flat(self):
        self.make_outputs()
        (self.fab / "PnP").mkdir()
        (self.fab / "PnP" / "bd-all-pos.csv").write_text("pos", encoding="utf-8")
        readme = README.replace("  bd.pdf  ", "  PnP/bd-all-pos.csv     Pick and place\n  bd.pdf  ", 1)
        (self.fab / "README.txt").write_text(readme, encoding="utf-8")
        dst = self.dir / "z.zip"
        package.build_zip(self.pcb, {}, dst, lambda s: None)
        self.assertEqual(zipfile.ZipFile(dst).namelist(),
                         ["bd-F_Cu.gbr", "bd-PTH.drl", "bd-job.gbrjob", "bd-all-pos.csv", "bd.pdf",
                          "bd_FAB_DRAWING.pdf", "README.txt"])
        (self.fab / "README.txt").write_text(README, encoding="utf-8")      # no CSV line: as before
        package.build_zip(self.pcb, {}, dst, lambda s: None)
        self.assertNotIn("bd-all-pos.csv", zipfile.ZipFile(dst).namelist())

    def test_a_listed_file_of_a_type_the_zip_does_not_take_is_named(self):
        self.make_outputs()
        readme = README.replace("  bd.pdf  ", "  bd-pos.xyz            Odd\n  bd.pdf  ", 1)
        (self.fab / "README.txt").write_text(readme, encoding="utf-8")
        with self.assertRaises(FabError) as cm:
            package.build_zip(self.pcb, {}, self.dir / "z.zip", lambda s: None)
        self.assertIn("bd-pos.xyz", str(cm.exception))


class TestPickAndPlace(Scratch):
    POS = ["pcb", "export", "pos", "--format", "csv", "--units", "mm", "--side", "both",
           "--use-drill-file-origin"]

    def test_off_by_default(self):
        cli = FakeCli()
        export.export_data(cli, self.pcb, {}, lambda s: None)
        self.assertFalse(any(c[:3] == ["pcb", "export", "pos"] for c in cli.calls))
        self.assertFalse((self.fab / "PnP").exists())

    def test_option_writes_the_position_file_with_lf_and_a_second_run_is_identical(self):
        cli, msgs = FakeCli(), []
        export.export_data(cli, self.pcb, {"pnp": True}, msgs.append)
        pos = [c for c in cli.calls if c[:3] == ["pcb", "export", "pos"]]
        self.assertEqual(len(pos), 1)
        self.assertEqual(pos[0][:len(self.POS)], self.POS)
        self.assertIn("exporting the pick-and-place file", msgs)
        f = self.fab / "PnP" / "bd-all-pos.csv"
        first = f.read_bytes()
        self.assertEqual(first, b"Ref,Val,PosX\nC1,100nF,110\n")
        export.export_data(FakeCli(start=50), self.pcb, {"pnp": True}, lambda s: None)
        self.assertEqual(f.read_bytes(), first)
        self.assertEqual(self.leftovers(), [])


class TestRun(Scratch):
    def test_gerbers_and_schematic_steps(self):
        cli = FakeCli()
        warnings = package.run(self.pcb, cli, ["gerbers", "schematic"])
        self.assertEqual(warnings, [])
        self.assertTrue((self.fab / "gerbers" / "bd-F_Cu.gbr").is_file())
        self.assertTrue((self.fab / "bd.pdf").is_file())
        self.assertEqual(self.leftovers(), [])

    def test_failed_step_installs_nothing(self):
        class Failing(FakeCli):
            def run(self, args, cwd):
                if args[:3] == ["sch", "export", "pdf"]:
                    raise FabError("kicad-cli failed")
                return super().run(args, cwd)
        with self.assertRaises(FabError):
            package.run(self.pcb, Failing(), ["gerbers", "schematic"])
        self.assertFalse((self.fab / "gerbers").exists())
        self.assertEqual(self.leftovers(), [])

    def test_unknown_step(self):
        with self.assertRaises(FabError):
            package.run(self.pcb, FakeCli(), ["nope"])

    def test_drawing_step_needs_the_toml(self):
        with self.assertRaises(FabError) as cm:
            package.run(self.pcb, FakeCli(), ["drawing"])
        self.assertIn("fab_drawing.toml", str(cm.exception))

    def test_drawing_step_writes_the_board_and_calls_back(self):
        pcb = self.dir / "board_crlf.kicad_pcb"
        shutil.copyfile(FX / "board_crlf.kicad_pcb", pcb)
        (self.dir / "bd.kicad_sch").rename(self.dir / "board_crlf.kicad_sch")
        shutil.copyfile(FX / "drawing_a.toml", self.fab / "fab_drawing.toml")
        calls = []
        package.run(pcb, FakeCli(), ["drawing"], on_board_written=lambda: calls.append(1))
        self.assertEqual(pcb.read_bytes(), (FX / "a_crlf.golden.kicad_pcb").read_bytes())
        self.assertEqual(calls, [1])
        package.run(pcb, FakeCli(), ["drawing"], on_board_written=lambda: calls.append(1))      # second run: no change
        self.assertEqual(calls, [1])

    def test_spec_overrides_are_listed(self):
        import fabspec.spec as spec
        lib = Path(__file__).resolve().parent / "fixtures" / "e" / "lib"
        orig = spec.load_library
        spec.load_library = lambda board_dir, builtin=None: orig(board_dir, builtin=lib)
        self.addCleanup(setattr, spec, "load_library", orig)
        (self.fab / "fab_drawing.toml").write_text(
            '[spec]\npreset = "space"\noverrides = ["qual_class"]\n[spec.values]\nqual_class = "2"\n',
            encoding="utf-8")
        warnings = package.run(self.pcb, FakeCli(), ["gerbers"])
        self.assertEqual(len(warnings), 1)
        self.assertTrue(warnings[0].startswith("spec override: Class = "), warnings)
        self.assertIn("(preset space requires ", warnings[0])

    def test_zip_step_forces_the_other_outputs(self):
        pcb = self.pcb
        (self.fab / "README.txt").write_text(README, encoding="utf-8")
        (self.fab / "bd_FAB_DRAWING.pdf").write_text("old drawing", encoding="utf-8")
        import fabspec.plot as plot
        calls = []
        orig = plot.plot_fab_drawing
        def fake(cli, pcb_, out, report=lambda s: None, **kw):
            calls.append(out.name)
            out.write_text("new drawing", encoding="utf-8")
            return ["a warning"]
        plot.plot_fab_drawing = fake
        self.addCleanup(setattr, plot, "plot_fab_drawing", orig)
        warnings = package.run(pcb, FakeCli(), ["zip"])
        self.assertEqual(calls, ["bd_FAB_DRAWING.pdf"])
        self.assertEqual(warnings, ["a warning"])
        z = [p for p in self.fab.glob("bd_fab_*.zip")]
        self.assertEqual(len(z), 1)
        names = zipfile.ZipFile(z[0]).namelist()
        self.assertEqual(names[0], "bd-F_Cu.gbr")
        self.assertEqual(names[-1], "README.txt")
        self.assertEqual(zipfile.ZipFile(z[0]).read("bd_FAB_DRAWING.pdf"), b"new drawing")
        self.assertEqual(self.leftovers(), [])


if __name__ == "__main__":
    unittest.main()
