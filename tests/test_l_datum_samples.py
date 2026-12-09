"""test_l_datum_samples.py -- the datum B and C feature-symbol samples sit on their features (issue #76)

With every sample on, each datum B and C sample, as drawn, must have:
  * its triangle wholly outside the feature: outside the hole (a hole datum) or outside the
    board's outline box (an edge datum);
  * its triangle's base (the longest side) along the feature, touching it: tangent to the hole's
    outline at the base's midpoint, or lying on the outline box's edge;
  * its leader running from the triangle's apex to the midpoint of the box side that faces the apex.

On a board with holes the position frame sample carries datum B's symbol (test_l_sample_leaders), so
datum B's own sample is drawn, and checked, only with the frames off.

Boards: the `rect` fixture (mounting holes: hole datums) and hole-free synthetic copies of it
(test_l_profile_clear.no_footprints: datum B on the left edge, datum C on the bottom edge). No real
board.

Runs without KiCad. Shapes come from the recorded Draw calls (test_l_profile_sample.drawn): the box
is the `rect` call, the triangle the `poly` call, the leader the `line` call.

Usage:
  python3 -m unittest tests.test_l_datum_samples      (from the plugin tree root, PYTHONPATH=.)
  tests/run.sh                                        (runs every test file by discovery)

Outputs:
  unittest's report; scratch boards only in temporary directories, removed afterwards.

Library: imported by tests/run.sh (unittest discovery)
"""
import math
import unittest
from pathlib import Path

from fabspec import drawing
from tests.test_l_profile_clear import no_footprints
from tests.test_l_profile_sample import FX, Base, drawn, synthetic

TOL = 0.05                 # mm: "touching", "at the midpoint"


def _seg_dist(p, a, b):
    dx, dy = b[0] - a[0], b[1] - a[1]
    L = dx * dx + dy * dy
    t = 0.0 if L == 0 else max(0.0, min(1.0, ((p[0] - a[0]) * dx + (p[1] - a[1]) * dy) / L))
    return math.hypot(p[0] - a[0] - t * dx, p[1] - a[1] - t * dy)


def _inside_tri(p, tri):
    s = [(b[0] - a[0]) * (p[1] - a[1]) - (b[1] - a[1]) * (p[0] - a[0]) for a, b in zip(tri, tri[1:] + tri[:1])]
    return all(v > 0 for v in s) or all(v < 0 for v in s)


class Datums(Base):
    def datums(self, pcb, groups, letters):
        """-> (board, [(letter, box (x0, y0, x1, y1), triangle [3 points], leader (a, b))]) as drawn with the
        samples of `groups` on (None: all); asserts the separate datum symbols drawn are `letters`."""
        _, rec = drawn(pcb, groups)
        out = []
        for sh, it, calls in rec:
            if sh == 1 and it["type"] == "datum" and it.get("letter") in ("B", "C"):
                rect = [c for c in calls if c[0] == "rect"]
                poly = [c for c in calls if c[0] == "poly"]
                line = [c for c in calls if c[0] == "line"]
                self.assertEqual((len(rect), len(poly), len(line)), (1, 1, 1), f"datum {it['letter']}'s calls")
                (xa, ya), (xb, yb) = rect[0][1][1], rect[0][1][2]
                out.append((it["letter"], (min(xa, xb), min(ya, yb), max(xa, xb), max(ya, yb)),
                            [tuple(p) for p in poly[0][1][1]], (tuple(line[0][1][1]), tuple(line[0][1][2]))))
        self.assertEqual(sorted(d[0] for d in out), letters, f"the draft's separate datum samples, groups {groups}")
        return drawing.Board(Path(pcb).read_bytes().decode("utf-8")), out

    def check(self, pcb, holes, groups=None, letters=("B", "C")):
        board, ds = self.datums(pcb, groups, list(letters))
        X0, Y0, X1, Y1 = board.edge_bbox
        drilled = [(pd.pos, pd.drill / 2) for fp in board.footprints.values() for pd in fp.pads if pd.drill]
        fails = []
        for letter, bx, tri, (la, lb) in ds:
            sides = sorted(((math.dist(tri[i], tri[(i + 1) % 3]), i) for i in range(3)), reverse=True)
            i = sides[0][1]
            b0, b1, apex = tri[i], tri[(i + 1) % 3], tri[(i + 2) % 3]
            mid = ((b0[0] + b1[0]) / 2, (b0[1] + b1[1]) / 2)
            name = f"datum {letter}"
            if holes:
                (c, r) = min(drilled, key=lambda h: math.hypot(h[0].x - mid[0], h[0].y - mid[1]))
                cc = (c.x, c.y)
                near = min(_seg_dist(cc, tri[k], tri[(k + 1) % 3]) for k in range(3))
                if _inside_tri(cc, tri) or near < r - TOL:
                    fails.append(f"{name}: its triangle {tri} reaches into the hole at {cc}, r {r:.2f} "
                                 f"(nearest {near:.2f})")
                if abs(math.dist(mid, cc) - r) > TOL:
                    fails.append(f"{name}: its base's midpoint {mid} is {math.dist(mid, cc):.2f} from the hole's "
                                 f"centre {cc}, not on its outline (r {r:.2f})")
                ux, uy = b1[0] - b0[0], b1[1] - b0[1]
                if abs(ux * (mid[0] - cc[0]) + uy * (mid[1] - cc[1])) > TOL * math.hypot(ux, uy):
                    fails.append(f"{name}: its base {b0}-{b1} is not along the hole's outline (not tangent)")
            else:
                ins = [p for p in tri if X0 + TOL < p[0] < X1 - TOL and Y0 + TOL < p[1] < Y1 - TOL]
                if ins:
                    fails.append(f"{name}: triangle points {ins} inside the board's outline box {board.edge_bbox}")
                on = [e for e, k, v in (("left", 0, X0), ("right", 0, X1), ("top", 1, Y0), ("bottom", 1, Y1))
                      if abs(b0[k] - v) <= TOL and abs(b1[k] - v) <= TOL]
                if not on:
                    fails.append(f"{name}: its base {b0}-{b1} does not lie along an edge of {board.edge_bbox}")
            x0, y0, x1, y1 = bx
            mids = {"left": ((x0, (y0 + y1) / 2), apex[0] <= x0 + TOL), "right": ((x1, (y0 + y1) / 2), apex[0] >= x1 - TOL),
                    "top": (((x0 + x1) / 2, y0), apex[1] <= y0 + TOL), "bottom": (((x0 + x1) / 2, y1), apex[1] >= y1 - TOL)}
            ends = [(la, lb), (lb, la)]
            ok = any(math.dist(a, apex) <= TOL and math.dist(b, m) <= TOL and faces
                     for a, b in ends for m, faces in mids.values())
            if not ok:
                fails.append(f"{name}: its leader {la}-{lb} does not run from the apex {apex} to the midpoint of "
                             f"the box side facing it (box {bx})")
        if fails:
            self.fail("\n".join(fails))


class Holes(Datums):
    def test_rect_fixture(self):           # every sample on: the position frame carries datum B's symbol
        self.check(FX / "rect" / "rect.kicad_pcb", True, letters=("C",))

    def test_rect_fixture_frames_off(self):    # datums on, frames off: datum B's own symbol on its hole
        self.check(FX / "rect" / "rect.kicad_pcb", True, {"datums"})


class Edges(Datums):
    def test_hole_free_narrow_board(self):
        self.check(no_footprints(synthetic(self.tmp, "narrow", 30.48, 25.4,
                                           {k: 2.54 for k in ("tl", "tr", "br", "bl")})), False)

    def test_hole_free_plain_rectangle(self):
        self.check(no_footprints(synthetic(self.tmp, "plain", 50.8, 38.1, {})), False)


if __name__ == "__main__":
    unittest.main()
