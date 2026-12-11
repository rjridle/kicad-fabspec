"""bin/fab-drawing-plot prints "fab-drawing-plot: wrote OUT" on stdout after a successful plot (issue #96).

Library: imported by tests/run.sh (unittest discovery)
"""
import contextlib
import importlib.machinery
import importlib.util
import io
import sys
import unittest
from pathlib import Path
from unittest import mock

SHIM = Path(__file__).resolve().parent.parent / "bin" / "fab-drawing-plot"


def load_shim():
    loader = importlib.machinery.SourceFileLoader("fab_drawing_plot_shim", str(SHIM))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


class ShimWroteLine(unittest.TestCase):
    def run_main(self, plot_result):
        shim = load_shim()
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.object(sys, "argv", ["fab-drawing-plot", "b.kicad_pcb", "o.pdf"]), \
                mock.patch.object(shim, "reexec_under_uv"), \
                mock.patch("fabspec.plot.plot_fab_drawing", plot_result), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            rc = shim.main()
        return rc, out.getvalue(), err.getvalue()

    def test_success_prints_the_wrote_line(self):
        rc, out, err = self.run_main(lambda *a, **k: [])
        self.assertEqual((rc, out, err), (0, "fab-drawing-plot: wrote o.pdf\n", ""))

    def test_warnings_go_to_stderr_and_the_line_still_prints(self):
        rc, out, err = self.run_main(lambda *a, **k: ["stale sheet"])
        self.assertEqual(rc, 0)
        self.assertEqual(out, "fab-drawing-plot: wrote o.pdf\n")
        self.assertEqual(err, "fab-drawing-plot: warning: stale sheet\n")

    def test_error_prints_no_wrote_line(self):
        from fabspec import FabError

        def boom(*a, **k):
            raise FabError("no board")
        rc, out, err = self.run_main(boom)
        self.assertEqual((rc, out, err), (1, "", "fab-drawing-plot: no board\n"))


if __name__ == "__main__":
    unittest.main()
