"""test_c_ui.py -- tests for ui.py: helpers, pre-flight checks, run_action's safety net, board_facts_ipc

Tests for ui.py (WP-C): the helpers, the pre-flight checks and run_action's safety net

No KiCad and no wx are needed: dialogs are replaced with recorders. What cannot be tested
here (the real wx dialogs, kipy and board.revert) is listed in README.md, "Notes for
developers".

Usage:
  python3 -m unittest tests.test_c_ui      (from the plugin tree root, PYTHONPATH=.)
  tests/run.sh                        (runs every test file by discovery)

Outputs:
  unittest's report; scratch files only in temporary directories, removed afterwards.

Library: imported by tests/run.sh (unittest discovery)
"""
import os
import shutil
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from fabspec import FabError

try:
    import pypdf  # noqa: F401  (preflight imports them)
    import reportlab  # noqa: F401
except ImportError as e:   # pragma: no cover
    raise unittest.SkipTest(f"needs pypdf and reportlab: {e}")

import ui

FIX = Path(__file__).resolve().parent / "fixtures" / "c"


class Scratch(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp(prefix="fabspec-c-ui-"))
        self.addCleanup(shutil.rmtree, self.dir, True)
        self.pcb = self.dir / "demo.kicad_pcb"
        self.pcb.write_text("(kicad_pcb)\n", encoding="utf-8")
        self.fab = self.dir / "fabrication"
        self.fab.mkdir()


class Helpers(Scratch):
    def test_board_path_joins_the_project_folder_and_the_board_name(self):
        board = SimpleNamespace(name="demo.kicad_pcb", get_project=lambda: SimpleNamespace(path=str(self.dir)))
        self.assertEqual(ui.board_path(board), self.pcb)

    def test_steps_for(self):
        # the window's choice, in package.STEPS order, with the drawing always first
        self.assertEqual(ui.steps_for(["zip", "gerbers", "fab_pdf"]), ["drawing", "fab_pdf", "gerbers", "zip"])
        self.assertEqual(ui.steps_for(["assembly"]), ["drawing", "assembly"])
        self.assertEqual(ui.steps_for([]), ["drawing"])
        self.assertEqual(ui.steps_for(), ["drawing"])

    def test_write_log_appends_with_a_timestamp(self):
        path = ui.write_log(self.pcb, ["one", "two\n"])
        ui.write_log(self.pcb, ["three"])
        self.assertEqual(path, self.fab / "fabspec.log")
        text = path.read_text(encoding="utf-8")
        self.assertEqual(text.count("==="), 4)   # two headers, each with a pair of ===
        self.assertIn("one\ntwo\n", text)
        self.assertTrue(text.rstrip().endswith("three"))

    def test_write_log_failure_is_none_not_an_exception(self):
        blocker = self.dir / "elsewhere"
        blocker.write_text("a file, not a folder", encoding="utf-8")
        self.assertIsNone(ui.write_log(blocker / "x.kicad_pcb", ["x"]))

    def test_changed_files_lists_recent_outputs_not_the_log(self):
        old = self.fab / "old.pdf"
        old.write_text("x", encoding="utf-8")
        os.utime(old, (1, 1))
        start = time.time()
        (self.fab / "gerbers").mkdir()
        (self.fab / "gerbers" / "a.gbr").write_text("x", encoding="utf-8")
        (self.fab / "demo_ASSEMBLY.pdf").write_text("x", encoding="utf-8")
        (self.fab / "fabspec.log").write_text("x", encoding="utf-8")
        self.assertEqual(ui.changed_files(self.pcb, start),
                         ["fabrication/demo_ASSEMBLY.pdf", "fabrication/gerbers/a.gbr"])

    def test_summary_text(self):
        self.assertEqual(ui.summary_text([], []), "Done.")
        text = ui.summary_text(["copper changed"], [f"f{i}" for i in range(ui.MAX_LISTED + 3)])
        self.assertIn("  - copper changed", text)
        self.assertIn("... and 3 more", text)


class Preflight(Scratch):
    def exe(self):
        path = self.dir / "kicad-cli"
        path.write_text("", encoding="utf-8")
        return str(path)

    def good_toml(self):
        shutil.copy(FIX / "assembly_hz.toml", self.fab / "fab_drawing.toml")

    def test_ok_returns_the_kicad_cli_path(self):
        self.good_toml()
        exe = self.exe()
        self.assertEqual(ui.preflight(self.pcb, lambda name: exe), exe)

    def test_no_toml_is_fine_the_window_drafts_one(self):
        self.assertTrue(ui.preflight(self.pcb, lambda name: self.exe()))

    def test_unparsable_toml_is_a_fab_error(self):
        (self.fab / "fab_drawing.toml").write_text("[broken\n", encoding="utf-8")
        with self.assertRaises(FabError):
            ui.preflight(self.pcb, lambda name: self.exe())

    def test_kicad_cli_problems_are_fab_errors(self):
        self.good_toml()
        def boom(name):
            raise RuntimeError("no socket")
        with self.assertRaisesRegex(FabError, "no socket"):
            ui.preflight(self.pcb, boom)
        with self.assertRaisesRegex(FabError, "kicad-cli not found"):
            ui.preflight(self.pcb, lambda name: str(self.dir / "nope"))

    def test_missing_dependency_names_the_package(self):
        self.good_toml()
        real = __import__
        def fake(name, *a, **k):
            if name == "reportlab":
                raise ImportError("no")
            return real(name, *a, **k)
        with mock.patch("builtins.__import__", fake):
            with self.assertRaisesRegex(FabError, "reportlab"):
                ui.preflight(self.pcb, lambda n: self.exe())


try:
    from kipy.board import BoardStackup
    from kipy.proto.board import board_pb2, board_types_pb2
except ImportError:   # kicad-python is in requirements.txt, but the system python may lack it
    BoardStackup = None


def stackup_proto(finish="ENIG", controlled=True, plating=True, connector=None, mask_on=True, colours=None):
    """A 2-copper-layer stackup like kipy returns it: F.Cu, core, B.Cu, F.Mask, B.Mask (off).
    `colours` {BoardLayer name: (r, g, b) as 0..1 floats} sets a layer's colour; a silkscreen layer
    named there is added (enabled)."""
    lt, bl = board_pb2.BoardStackupLayerType, board_types_pb2.BoardLayer
    s = board_pb2.BoardStackup()
    s.finish.type_name = finish
    s.impedance.is_controlled = controlled
    s.edge.plating.has_edge_plating = plating
    s.edge.connector.type = connector or board_pb2.BoardEdgeConnectorType.BECT_NONE
    def add(layer, kind, nm, on=True, material=""):
        x = s.layers.add()
        x.layer, x.type, x.enabled, x.material_name = layer, kind, on, material
        x.thickness.value_nm = nm
        return x
    add(bl.BL_F_Cu, lt.BSLT_COPPER, 35000)
    core = add(bl.BL_UNDEFINED, lt.BSLT_DIELECTRIC, 1510000)
    core.dielectric.type = board_pb2.BoardStackupDielectricType.BSDT_CORE
    sub = core.dielectric.layer.add()
    sub.material_name, sub.epsilon_r, sub.loss_tangent = "FR4", 4.5, 0.02
    add(bl.BL_B_Cu, lt.BSLT_COPPER, 35000)
    add(bl.BL_F_Mask, lt.BSLT_SOLDERMASK, 20000, on=mask_on)
    add(bl.BL_B_Mask, lt.BSLT_SOLDERMASK, 20000, on=False)
    for name, rgb in (colours or {}).items():
        layer = getattr(bl, name)
        x = next((l for l in s.layers if l.layer == layer), None) or add(layer, lt.BSLT_SILKSCREEN, 10000)
        x.color.r, x.color.g, x.color.b, x.color.a = (*rgb, 1.0)
    return s


@unittest.skipIf(BoardStackup is None, "kicad-python not installed")
class FactsFromTheOpenBoard(Scratch):
    """board_facts_ipc with a fake board object whose stackup is a real kipy BoardStackup."""

    def setUp(self):
        super().setUp()
        shutil.copy(FIX / "board" / "demo.kicad_pcb", self.pcb)
        self.log = []

    def board(self, stackup=None, layers=2, vias=(), stackup_error=None):
        vt = board_types_pb2.ViaType
        def get_stackup():
            if stackup_error:
                raise stackup_error
            return stackup if stackup is not None else BoardStackup(stackup_proto())
        return SimpleNamespace(get_stackup=get_stackup, get_copper_layer_count=lambda: layers,
                               get_vias=lambda: [SimpleNamespace(type=getattr(vt, v)) for v in vias])

    def facts(self, board, pcb=None):
        return ui.board_facts_ipc(board, pcb or self.pcb, self.log)

    def test_every_key_comes_from_the_open_board(self):
        from fabspec import spec
        f = self.facts(self.board(layers=4, vias=("VT_THROUGH", "VT_MICRO", "VT_BLIND", "VT_BURIED")))
        self.assertEqual([r["name"] for r in f["stackup"]], ["F.Cu", "dielectric 1", "B.Cu", "F.Mask"])
        self.assertEqual([r["type"] for r in f["stackup"]], ["copper", "core", "copper", "Top Solder Mask"])
        self.assertEqual(f["stackup"][1]["material"], "FR4")
        self.assertEqual((f["stackup"][1]["epsilon_r"], f["stackup"][1]["loss_tangent"]), (4.5, 0.02))
        self.assertAlmostEqual(f["thickness"], 1.6)           # the disabled B.Mask is not counted
        self.assertAlmostEqual(f["thickness_in"], 0.063)
        self.assertEqual(f["copper_thickness"], {"F.Cu": 0.035, "B.Cu": 0.035})
        self.assertEqual((f["copper_oz"], f["copper_oz_inner"]), (1.0, None))
        self.assertEqual(f["material"], "FR4")
        self.assertEqual(f["copper_finish"], "ENIG")
        self.assertIs(f["impedance_controlled"], True)
        self.assertIs(f["edge_plating"], True)
        self.assertIsNone(f["edge_connector"])
        self.assertEqual((f["copper_layers"], f["blind_buried_vias"], f["micro_vias"]), (4, 2, 1))
        self.assertEqual(f["ipc_type"], "4")
        self.assertTrue(set(spec.board_facts(self.pcb)) <= set(f), "no key the file route has is missing")

    def test_unsaved_changes_win_over_the_file(self):
        from fabspec import spec
        saved = spec.board_facts(self.pcb)
        proto = stackup_proto(finish="HASL", controlled=False, plating=False,
                              connector=board_pb2.BoardEdgeConnectorType.BECT_BEVELED)
        f = self.facts(self.board(BoardStackup(proto), layers=6))
        self.assertEqual((f["copper_finish"], f["copper_layers"]), ("HASL", 6))
        self.assertNotEqual(f["copper_layers"], saved["copper_layers"])
        self.assertEqual((f["impedance_controlled"], f["edge_plating"], f["edge_connector"]),
                         (False, False, "bevelled"))
        self.assertEqual(f["ipc_type"], "3")                   # more than 2 layers, no special vias

    def test_finish_none_is_unset(self):
        f = self.facts(self.board(BoardStackup(stackup_proto(finish="None"))))
        self.assertIsNone(f["copper_finish"])

    def test_ipc_type_for_one_and_two_layers(self):
        self.assertEqual(self.facts(self.board(layers=1))["ipc_type"], "1")
        self.assertEqual(self.facts(self.board(layers=2))["ipc_type"], "2")

    def test_castellated_pads_and_unset_colours_come_from_the_file(self):
        from fabspec import spec
        saved = spec.board_facts(self.pcb)
        f = self.facts(self.board())                 # the layer colours are 0,0,0: no KiCad name
        for key in ("mask_colour", "legend_colour", "mask_colour_bottom", "legend_colour_bottom",
                    "castellated_pads"):
            self.assertEqual(f.get(key), saved.get(key), key)
        line = next(m for m in self.log if m.startswith("facts: from the saved file"))
        self.assertIn("castellated_pads", line)
        self.assertIn("mask_colour", line)

    def colours(self, **by_layer):
        proto = stackup_proto(colours={k: tuple(c / 255 for c in v) for k, v in by_layer.items()})
        return self.facts(self.board(BoardStackup(proto)))

    def test_named_colours_come_from_the_open_board(self):
        from fabspec import spec
        saved = spec.board_facts(self.pcb)
        self.assertEqual((saved["mask_colour"], saved["legend_colour"]), ("Black", None))
        f = self.colours(BL_F_Mask=(128, 0, 0), BL_F_SilkS=(200, 200, 200), BL_B_SilkS=(20, 20, 20))
        self.assertEqual((f["mask_colour"], f["legend_colour"], f["legend_colour_bottom"]),
                         ("Red", "White", "Black"))
        self.assertEqual(f["mask_colour_bottom"], saved["mask_colour_bottom"],
                         "B.Mask is switched off in the stackup: the file's value stays")
        line = next(m for m in self.log if m.startswith("facts: from the saved file"))
        self.assertNotIn("legend_colour", line)
        self.assertIn("mask_colour_bottom", line)

    def test_every_kicad_colour_name_maps_and_not_specified_is_unset(self):
        table = {"Green": (60, 150, 80), "Red": (128, 0, 0), "Blue": (0, 0, 128), "Purple": (80, 0, 80),
                 "Black": (20, 20, 20), "White": (200, 200, 200), "Yellow": (128, 128, 0),
                 "Not specified": (80, 80, 80)}
        for name, rgb in table.items():
            with self.subTest(name):
                got = self.colours(BL_F_Mask=rgb)["mask_colour"]
                self.assertEqual(got, None if name == "Not specified" else name)

    def test_float_noise_is_rounded_away(self):
        proto = stackup_proto(colours={"BL_F_Mask": (60.4 / 255, 149.6 / 255, 80 / 255)})
        self.assertEqual(self.facts(self.board(BoardStackup(proto)))["mask_colour"], "Green")

    def test_a_colour_that_is_no_kicad_name_keeps_the_files_value(self):
        from fabspec import spec
        saved = spec.board_facts(self.pcb)
        for rgb in ((61, 150, 80), (255, 0, 0), (60, 150, 81)):      # one step off Green, pure red
            with self.subTest(rgb):
                f = self.colours(BL_F_Mask=rgb, BL_F_SilkS=rgb)
                self.assertEqual((f["mask_colour"], f["legend_colour"]),
                                 (saved["mask_colour"], saved["legend_colour"]))

    def test_one_failing_kipy_call_costs_only_its_own_keys(self):
        from fabspec import spec
        saved = spec.board_facts(self.pcb)
        real = BoardStackup(stackup_proto(finish="OSP"))
        class Flaky:
            stackup = real
            def __getattr__(self, name):
                return getattr(real, name)
            @property
            def finish(self):
                raise RuntimeError("needs KiCad 10.0.6")
        f = self.facts(self.board(Flaky()))
        self.assertEqual(f["copper_finish"], saved["copper_finish"])
        self.assertIs(f["impedance_controlled"], True)
        self.assertTrue(any("finish" in m and "RuntimeError" in m for m in self.log), self.log)

    def test_no_stackup_from_kipy_falls_back_to_the_file_for_all_of_it(self):
        from fabspec import spec
        saved = spec.board_facts(self.pcb)
        f = self.facts(self.board(stackup_error=RuntimeError("no reply"), layers=2))
        for key in ("stackup", "thickness", "copper_finish", "copper_oz", "material"):
            self.assertEqual(f[key], saved[key], key)
        self.assertEqual(f["copper_layers"], 2)
        self.assertTrue(any(m.startswith("facts: kipy failed for stackup") for m in self.log), self.log)

    def test_an_unreadable_board_file_still_gives_the_open_boards_facts(self):
        f = self.facts(self.board(layers=2), pcb=self.dir / "nope.kicad_pcb")
        self.assertEqual(f["copper_finish"], "ENIG")
        self.assertTrue(any("could not be read" in m for m in self.log), self.log)


class RunAction(Scratch):
    """run_action must never raise: whatever goes wrong becomes a message box and a log."""

    def run_it(self, kind, action):
        shown, opened = [], []
        with mock.patch.object(ui, "_action", action), \
                mock.patch.object(ui, "_message", lambda text, title=ui.TITLE, error=False: shown.append((text, error))), \
                mock.patch.object(ui, "open_path", opened.append):
            ui.run_action(kind)          # must not raise
        return shown, opened

    def test_unknown_action(self):
        shown, opened = self.run_it("nonsense", lambda *a: None)
        self.assertEqual(len(shown), 1)
        self.assertIn("unknown action", shown[0][0])
        self.assertTrue(shown[0][1])
        self.assertEqual(opened, [])      # no board known, so no log to open

    def test_fab_error_is_shown_as_is_and_logged_and_the_log_opens(self):
        def action(kind, log, ctx):
            ctx["pcb"] = self.pcb
            log.append("step one")
            raise FabError("the board is off the sheet: move it 5 mm left")
        shown, opened = self.run_it("fabspec", action)
        self.assertEqual(shown, [("the board is off the sheet: move it 5 mm left", True)])
        self.assertEqual(opened, [self.fab / "fabspec.log"])
        log = (self.fab / "fabspec.log").read_text(encoding="utf-8")
        self.assertIn("step one", log)
        self.assertIn("error: the board is off the sheet", log)

    def test_unexpected_error_is_caught_with_its_traceback_in_the_log(self):
        def action(kind, log, ctx):
            ctx["pcb"] = self.pcb
            raise KeyError("surprise")
        shown, opened = self.run_it("fabspec", action)
        self.assertIn("Unexpected error: KeyError", shown[0][0])
        self.assertIn("Traceback", (self.fab / "fabspec.log").read_text(encoding="utf-8"))

    def test_success_writes_the_log_once_and_shows_nothing(self):
        def action(kind, log, ctx):
            ctx["pcb"] = self.pcb
            log.append("all fine")
        shown, opened = self.run_it("fabspec", action)
        self.assertEqual((shown, opened), ([], []))
        self.assertEqual((self.fab / "fabspec.log").read_text(encoding="utf-8").count("all fine"), 1)

    def test_the_one_action_module_calls_run_action_and_the_old_five_are_gone(self):
        root = Path(__file__).resolve().parent.parent
        self.assertEqual(ui.ACTIONS, ("fabspec",))
        self.assertIn('ui.run_action("fabspec")', (root / "action_fabspec.py").read_text(encoding="utf-8"))
        self.assertEqual(sorted(p.name for p in root.glob("action_*.py")), ["action_fabspec.py"])


class FabSpecFlow(Scratch):
    """run_action("fabspec") with a stubbed kipy and a stubbed gui: no KiCad, no wx."""

    def setUp(self):
        super().setUp()
        import sys
        import fabspec
        self.calls = []                         # what the stub window was given
        self.window_does = lambda kw: None      # the stub window's behaviour
        self.owns = True                        # what single.acquire answers (False: another FabSpec has the board)
        self.raised = []                        # the titles single.raise_open was asked to raise
        self.board = mock.Mock()
        self.kicad = SimpleNamespace(get_board=lambda: self.board,
                                     get_kicad_binary_path=lambda name: self.exe)
        self.exe = str(self.dir / "kicad-cli")
        (self.dir / "kicad-cli").write_text("", encoding="utf-8")
        gui = SimpleNamespace(fabspec_window=self.window)
        wx = SimpleNamespace(App=SimpleNamespace(Get=lambda: object()))
        for patcher in (mock.patch.dict(sys.modules, {"wx": wx, "fabspec.gui": gui}),
                        mock.patch.object(fabspec, "gui", gui, create=True),
                        mock.patch.object(ui, "_connect", lambda: (self.kicad, self.board, self.pcb)),
                        mock.patch.object(ui, "board_facts_ipc", lambda board, pcb, log: {"facts": 1}),
                        mock.patch.object(ui, "board_still_open", lambda k, p: True),
                        mock.patch.object(ui.single, "acquire", lambda key: self.owns),
                        mock.patch.object(ui.single, "raise_open",
                                          lambda title, say: self.raised.append(title)),
                        mock.patch.object(ui, "_message", lambda *a, **k: self.fail(f"message box: {a}")),
                        mock.patch.object(ui, "open_path", lambda p: self.fail("opened a path"))):
            patcher.start()
            self.addCleanup(patcher.stop)
        self.gui = gui

    def window(self, parent, pcb, toml, **kw):
        self.calls.append((pcb, toml, kw))
        self.window_does(kw)

    def toml(self):
        shutil.copy(FIX / "assembly_hz.toml", self.fab / "fab_drawing.toml")

    def test_the_window_gets_the_board_the_facts_and_the_cli(self):
        self.toml()
        ui.run_action("fabspec")
        (pcb, toml, kw), = self.calls
        self.assertEqual((pcb, toml), (self.pcb, self.fab / "fab_drawing.toml"))
        self.assertEqual((kw["facts"], kw["cli_exe"]), ({"facts": 1}, self.exe))
        self.assertTrue(callable(kw["generate"]))

    def test_a_second_click_raises_the_open_window_and_does_nothing_else(self):
        self.toml()
        self.owns = False
        ui.run_action("fabspec")                # _message and open_path fail the test if called
        self.assertEqual(self.calls, [])        # no window
        self.assertEqual(self.raised, ["FabSpec \u2014 demo.kicad_pcb"])
        self.assertFalse((self.fab / "fabspec.log").exists())       # no log line for a no-op click

    def test_the_lock_is_asked_for_by_the_board_file(self):
        asked = []
        with mock.patch.object(ui.single, "acquire", lambda key: asked.append(key) or True):
            ui.run_action("fabspec")
        self.assertEqual(asked, [ui.single.key_for(self.pcb)])
        self.assertEqual(len(self.calls), 1)
        self.assertEqual(self.raised, [])

    def test_no_toml_passes_create_draft_and_a_toml_does_not(self):
        ui.run_action("fabspec")
        self.assertTrue(callable(self.calls[-1][2]["create_draft"]))
        self.toml()
        ui.run_action("fabspec")
        self.assertIsNone(self.calls[-1][2]["create_draft"])

    def test_generate_runs_the_chosen_steps_between_save_and_revert(self):
        self.toml()
        reports, order = [], []
        self.board.save.side_effect = lambda: order.append("save")
        self.board.revert.side_effect = lambda: order.append("revert")

        def run(pcb, cli, steps, on_board_written=None, report=None):
            order.append(("run", list(steps)))
            report("plotting")
            on_board_written()
            (self.fab / "out.gbr").write_text("x", encoding="utf-8")
            return ["copper is thin"]

        def window(kw):
            self.text = kw["generate"](["zip", "gerbers"], reports.append)
        self.window_does = window
        with mock.patch("fabspec.package.run", run):
            ui.run_action("fabspec")
        self.assertEqual(order, ["save", ("run", ["drawing", "gerbers", "zip"]), "revert"])
        self.assertEqual(reports, ["Saving the board in KiCad...", "plotting"])
        self.assertIn("  - copper is thin", self.text)
        self.assertIn("fabrication/out.gbr", self.text)
        log = (self.fab / "fabspec.log").read_text(encoding="utf-8")
        self.assertIn("plotting", log)
        self.assertIn("warning: copper is thin", log)

    def test_generate_failure_is_a_fab_error_for_the_window(self):
        self.toml()
        seen = []

        def window(kw):
            try:
                kw["generate"](["gerbers"], lambda line: None)
            except FabError as e:
                seen.append(str(e))
        self.window_does = window
        with mock.patch("fabspec.package.run", mock.Mock(side_effect=FabError("kicad-cli failed"))):
            ui.run_action("fabspec")
        self.assertEqual(seen, ["kicad-cli failed"])

    def test_generate_writes_the_log_before_it_raises_and_before_it_returns(self):
        self.toml()
        seen = []

        def window(kw):
            for outputs in (["gerbers"], ["zip"]):
                try:
                    kw["generate"](outputs, lambda line: None)
                except FabError:
                    pass
                seen.append((self.fab / "fabspec.log").read_text(encoding="utf-8"))   # as "Open log" would
        self.window_does = window

        def run(pcb, cli, steps, on_board_written=None, report=None):
            report("step: " + steps[-1])
            if steps[-1] == "gerbers":
                raise FabError("kicad-cli failed on the gerbers")
            return []
        with mock.patch("fabspec.package.run", run):
            ui.run_action("fabspec")
        self.assertIn("step: gerbers", seen[0])
        self.assertIn("error: kicad-cli failed on the gerbers", seen[0])
        self.assertIn("action fabspec on", seen[0])
        self.assertIn("step: zip", seen[1])
        self.assertIn("Done.", seen[1])
        final = (self.fab / "fabspec.log").read_text(encoding="utf-8")
        self.assertEqual(final.count("step: gerbers"), 1, "not written a second time at the end")
        self.assertEqual(final.count("=== "), 2, "one block per generate, none added by run_action")

    def test_create_draft_writes_the_toml_and_never_overwrites(self):
        results = []

        def window(kw):
            kw["create_draft"]("ipc-6012-class3")
            results.append((self.fab / "fab_drawing.toml").read_text(encoding="utf-8"))
            try:
                kw["create_draft"]("ipc-6012-class3")
            except FabError as e:
                results.append(str(e))
        self.window_does = window
        with mock.patch("fabspec.draft.draft", mock.Mock(return_value="[meta]\n")) as draft:
            ui.run_action("fabspec")
        self.assertEqual(draft.call_args.args[:2], (self.pcb, "ipc-6012-class3"))
        self.assertEqual(results[0], "[meta]\n")
        self.assertIn("already exists", results[1])
        self.assertEqual((self.fab / "fab_drawing.toml").read_text(encoding="utf-8"), "[meta]\n")

    def test_a_failure_before_the_window_is_a_message_box_not_a_window(self):
        shown = []
        with mock.patch.object(ui, "_message", lambda text, title=ui.TITLE, error=False: shown.append(text)), \
                mock.patch.object(ui, "open_path", lambda p: None):
            (self.fab / "fab_drawing.toml").write_text("[broken\n", encoding="utf-8")
            ui.run_action("fabspec")
        self.assertEqual(self.calls, [])
        self.assertEqual(len(shown), 1)


if __name__ == "__main__":
    unittest.main()
