"""test_c_thickness.py -- the board thickness note prints in the units format of the other notes

Library: imported by tests/run.sh (unittest discovery)
"""
import tempfile
import unittest

from fabspec import spec


class TestThickness(unittest.TestCase):
    def thickness_line(self, values):
        with tempfile.TemporaryDirectory() as tmp:
            lib = spec.load_library(tmp)
            s = spec.resolve(lib, {"values": values}, {}, strict=False)
        return next(ln.text for ln in s.notes if ln.id.startswith("thickness") and "THICKNESS" in ln.text)

    def test_formatter(self):
        self.assertEqual(spec.format_thickness(0.062, "in", 0.007), ".062 ±.007 [1.57 ±0.18]")
        self.assertEqual(spec.format_thickness(0.062, "in"), ".062 [1.57]")
        self.assertEqual(spec.format_thickness(1.6, "mm", 0.2), ".063 ±.008 [1.60 ±0.20]")
        self.assertEqual(spec.format_thickness(1.6, "mm"), ".063 [1.60]")

    def test_inch_board(self):
        self.assertEqual(self.thickness_line({"thickness": 0.062, "thickness_unit": "in", "thickness_tol_abs": 0.007}),
                         "FINISHED BOARD THICKNESS SHALL BE .062 ±.007 [1.57 ±0.18].")
        self.assertEqual(self.thickness_line({"thickness": 0.062, "thickness_unit": "in_dblquote"}),
                         "FINISHED BOARD THICKNESS SHALL BE .062 [1.57].")
        self.assertEqual(self.thickness_line({"thickness": 0.062, "thickness_tol": 10}),
                         "FINISHED BOARD THICKNESS SHALL BE .062 [1.57] ±10%.")

    def test_metric_board(self):
        self.assertEqual(self.thickness_line({"thickness": 1.6, "thickness_unit": "mm", "thickness_tol_abs": 0.2}),
                         "FINISHED BOARD THICKNESS SHALL BE .063 ±.008 [1.60 ±0.20].")


if __name__ == "__main__":
    unittest.main()
