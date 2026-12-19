"""test_l_sample_leaders.py -- the samples' leaders stay off the board, datum B rides on the position frame (issue #73)

With every sample on, sheet 1 as drawn must have:
  * on a board with holes, datum B's feature symbol attached to the position frame (ASME Y14.5 (datum feature symbol attached to a feature control frame)):
    no separate datum B symbol, the frame's call list holding one triangle whose base lies on
    the frame's top or bottom edge, a box out from it and a leg from the apex to the box; and one leader
    for the unit, from the frame to datum B's hole's edge;
  * with the frames off and the datums on, datum B's own symbol drawn (on its hole: test_l_datum_samples);
  * every sample leader (the profile callout's, the position frame's, datum B's and C's legs; not the hole
    tags, not the outline's corner and cut-out callouts) inside the board's outline for no more than its
    last stretch from the outline edge nearest its hole: a run inside of at most sqrt(2) x the hole
    centre's distance to the outline, less the hole's radius (aimed at the centre, on a straight edge: a
    way in at most 45 degrees off the shortest), and none for a leader that does not end on a hole;
  * on a board without holes, datum C's sample at least MARGIN from every other sheet-1 item, the view
    title included;
  * the profile callout's tip on the board's outline, also where the corner is round.

Boards: the `rect` (chamfered corners), `round` (a circle with a cut-out) and `arcs` (round corners)
fixtures, and hole-free synthetic copies of `rect` (test_l_profile_clear.no_footprints). No real board.

Geometry here is the test's own: the outline from the raw Edge.Cuts nodes, arcs and circles as chords
of at most 1 degree, inside by ray casting (even-odd), runs inside by points STEP apart along a line.

Usage:
  python3 -m unittest tests.test_l_sample_leaders     (from the plugin tree root, PYTHONPATH=.)
  tests/run.sh                                        (runs every test file by discovery)

Outputs:
  unittest's report; scratch boards only in temporary directories, removed afterwards.

Library: imported by tests/run.sh (unittest discovery)
"""
import math
import unittest
from pathlib import Path

from fabspec import drawing
from tests.test_l_profile_clear import MARGIN, fmt, nearest, no_footprints, shapes
from tests.test_l_profile_sample import FX, GOOD, PRESET, TODAY, Base, box, drawn, make_fixtures, synthetic

TOL = 0.05                 # mm: "on", and the slack on a run inside
STEP = 0.02                # mm between the points that measure a run inside the outline


# ---------------------------------------------------------------- the outline, the test's own way
def _circle3(a, m, b):
    """-> (centre, r) of the circle through three points."""
    ax, ay, bx, by, cx, cy = *a, *m, *b
    d = 2 * (ax * (by - cy) + bx * (cy - ay) + cx * (ay - by))
    ux = ((ax * ax + ay * ay) * (by - cy) + (bx * bx + by * by) * (cy - ay) + (cx * cx + cy * cy) * (ay - by)) / d
    uy = ((ax * ax + ay * ay) * (cx - bx) + (bx * bx + by * by) * (ax - cx) + (cx * cx + cy * cy) * (bx - ax)) / d
    return (ux, uy), math.hypot(ax - ux, ay - uy)


def _chords(c, r, a0, sweep):
    n = max(1, int(math.ceil(abs(math.degrees(sweep)))))
    pts = [(c[0] + r * math.cos(a0 + sweep * i / n), c[1] + r * math.sin(a0 + sweep * i / n)) for i in range(n + 1)]
    return list(zip(pts, pts[1:]))


def outline(board):
    """-> the Edge.Cuts outline, cut-outs included, as segments."""
    pt = lambda n, k: tuple(drawing.nums(drawing.kid(n, k), 2))
    out = []
    for e in board.edges:
        if e[0] == "gr_line":
            out.append((pt(e, "start"), pt(e, "end")))
        elif e[0] == "gr_rect":
            (x0, y0), (x1, y1) = pt(e, "start"), pt(e, "end")
            q = [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]
            out += list(zip(q, q[1:] + q[:1]))
        elif e[0] == "gr_circle":
            c, p = pt(e, "center"), pt(e, "end")
            out += _chords(c, math.dist(c, p), 0.0, 2 * math.pi)
        else:                                                     # gr_arc: start, mid, end
            a, m, b = pt(e, "start"), pt(e, "mid"), pt(e, "end")
            c, r = _circle3(a, m, b)
            ang = lambda p: math.atan2(p[1] - c[1], p[0] - c[0])
            s1 = (ang(m) - ang(a)) % (2 * math.pi)
            s2 = (ang(b) - ang(a)) % (2 * math.pi)
            sweep = s2 if s1 <= s2 else s2 - 2 * math.pi              # through the mid point
            out += _chords(c, r, ang(a), sweep)
    return out


def _seg_dist(p, a, b):
    dx, dy = b[0] - a[0], b[1] - a[1]
    L = dx * dx + dy * dy
    t = 0.0 if L == 0 else max(0.0, min(1.0, ((p[0] - a[0]) * dx + (p[1] - a[1]) * dy) / L))
    return math.hypot(p[0] - a[0] - t * dx, p[1] - a[1] - t * dy)


def to_outline(p, segs):
    return min(_seg_dist(p, a, b) for a, b in segs)


def inside(p, segs):
    x, y, n = p[0], p[1], 0
    for (xa, ya), (xb, yb) in segs:
        if (ya > y) != (yb > y) and x < xa + (y - ya) * (xb - xa) / (yb - ya):
            n += 1
    return n % 2 == 1


def run_inside(a, b, segs):
    """-> the length of segment a-b inside the outline (cut-outs are outside)."""
    L = math.dist(a, b)
    n = max(1, int(L / STEP))
    return sum(L / n for i in range(n) if inside((a[0] + (b[0] - a[0]) * (i + 0.5) / n,
                                                  a[1] + (b[1] - a[1]) * (i + 0.5) / n), segs))


def holes(board):
    return [((pd.pos.x, pd.pos.y), pd.drill / 2) for fp in board.footprints.values() for pd in fp.pads if pd.drill]


# ---------------------------------------------------------------- the checks
class Leaders(Base):
    def sheet(self, pcb, groups=None):
        _, rec = drawn(pcb, groups)
        return drawing.Board(Path(pcb).read_bytes().decode("utf-8")), [(it, cs) for sh, it, cs in rec if sh == 1]

    def unit(self, pcb):
        """Datum B rides on the position frame; one leader from the frame to datum B's hole."""
        board, sheet1 = self.sheet(pcb)
        self.assertFalse([it for it, _ in sheet1 if it["type"] == "datum" and it.get("letter") == "B"],
                         "a separate datum B symbol with the position frame on")
        pos = [(it, cs) for it, cs in sheet1 if it["type"] == "fcf" and it.get("symbol") == "position"]
        self.assertEqual(len(pos), 1, "the position frame sample")
        it, cs = pos[0]
        self.assertEqual(it.get("datum"), "B", "the position frame's attached datum")
        poly = [c[1][1] for c in cs if c[0] == "poly"]
        self.assertEqual(len(poly), 1, "one triangle in the position frame's calls")
        tri = [tuple(p) for p in poly[0]]
        k = max(range(3), key=lambda i: math.dist(tri[i], tri[(i + 1) % 3]))
        b0, b1, apex = tri[k], tri[(k + 1) % 3], tri[(k + 2) % 3]
        rects = [box(c) for c in cs if c[0] == "rect"]
        leg = [(tuple(c[1][1]), tuple(c[1][2])) for c in cs if c[0] == "line"
               and apex in (tuple(c[1][1]), tuple(c[1][2]))]
        self.assertEqual(len(leg), 1, "one leg from the triangle's apex")
        far = leg[0][1] if math.dist(leg[0][0], apex) < TOL else leg[0][0]
        dbox = [r for r in rects if r[0] - TOL <= far[0] <= r[2] + TOL and r[1] - TOL <= far[1] <= r[3] + TOL]
        self.assertEqual(len(dbox), 1, f"datum B's box at the leg's end {far}")
        cells = [r for r in rects if r != dbox[0]]
        f = (min(r[0] for r in cells), min(r[1] for r in cells), max(r[2] for r in cells), max(r[3] for r in cells))
        on = [y for y in (f[1], f[3]) if abs(b0[1] - y) <= TOL and abs(b1[1] - y) <= TOL]
        self.assertTrue(on and f[0] - TOL <= min(b0[0], b1[0]) and max(b0[0], b1[0]) <= f[2] + TOL,
                        f"the triangle's base {b0}-{b1} lies on the frame's top or bottom edge {fmt(('box', *f))}")
        self.assertTrue((apex[1] - on[0]) * (dbox[0][1] - on[0]) > 0 and not (dbox[0][3] > f[1] and dbox[0][1] < f[3]),
                        f"datum B's box {dbox[0]} out from the frame {f}, past the apex {apex}")
        leads = [cs2 for it2, cs2 in sheet1 if it2["type"] == "leader" and it2.get("group") == "fcf"]
        self.assertEqual(len(leads), 1, "one leader for the position unit")
        segs = [(tuple(c[1][1]), tuple(c[1][2])) for c in leads[0] if c[0] == "line"]
        ends = [p for s in segs for p in s]
        hit = [(c, r) for c, r in holes(board) if any(abs(math.dist(p, c) - r) <= TOL for p in ends)]
        self.assertEqual(len(hit), 1, f"the unit's leader {segs} ends on one hole's edge")
        onf = lambda p: f[0] - TOL <= p[0] <= f[2] + TOL and f[1] - TOL <= p[1] <= f[3] + TOL and \
            min(p[0] - f[0], f[2] - p[0], p[1] - f[1], f[3] - p[1]) <= TOL
        self.assertTrue(any(onf(p) for p in ends), f"the unit's leader {segs} starts on the frame {f}")
        _, off = self.sheet(pcb, {"datums"})
        self.assertTrue([it2 for it2, _ in off if it2["type"] == "datum" and it2.get("letter") == "B"],
                        "datum B's own symbol with the frames off")

    def runs(self, pcb):
        """No sample leader runs across the board."""
        board, sheet1 = self.sheet(pcb)
        segs, hs, fails = outline(board), holes(board), []
        words = lambda it: " ".join(it["text"]) if isinstance(it.get("text"), list) else it.get("text") or ""
        for it, cs in sheet1:
            if not (it["type"] == "datum" or (it["type"] == "leader" and it.get("group") == "fcf")
                    or (it["type"] == "callout" and "BOARD PROFILE" in words(it))):
                continue
            pts = [tuple(p) for c in cs if c[0] == "line" for p in c[1][1:3]] + \
                [((p[0] + q[0]) / 2, (p[1] + q[1]) / 2) for c in cs if c[0] == "poly"     # a triangle's base
                 for p, q in zip(c[1][1], c[1][1][1:] + c[1][1][:1])]
            on = [(c, r) for c, r in hs if any(abs(math.dist(p, c) - r) <= TOL for p in pts)]
            allow = math.sqrt(2) * to_outline(on[0][0], segs) - on[0][1] if on else 0.0
            run = sum(run_inside(tuple(c[1][1]), tuple(c[1][2]), segs) for c in cs if c[0] == "line")
            if run > allow + TOL:
                fails.append(f"{it['type']} {it.get('letter') or words(it) or ''}: runs {run:.2f} mm inside the "
                             f"outline, allowed {allow:.2f}" + (f" (hole at {fmt(('seg', on[0][0], on[0][0]))[1]})" if on else ""))
        if fails:
            self.fail("\n".join(fails))

    def tip(self, pcb):
        """The profile callout's tip lies on the outline."""
        board, sheet1 = self.sheet(pcb)
        words = lambda it: " ".join(it["text"]) if isinstance(it.get("text"), list) else it.get("text") or ""
        cs = next(cs for it, cs in sheet1 if it["type"] == "callout" and "BOARD PROFILE" in words(it))
        lines = [(tuple(c[1][1]), tuple(c[1][2])) for c in cs if c[0] == "line"]
        ends = [p for s in lines for p in s]
        free = [p for p in ends if sum(math.dist(p, q) < 1e-6 for q in ends) == 1]
        txt = [box(c) for c in cs if c[0] == "text"]
        gap = lambda p: min(math.hypot(max(0, b[0] - p[0], p[0] - b[2]), max(0, b[1] - p[1], p[1] - b[3])) for b in txt)
        tip = max(free, key=gap)
        d = to_outline(tip, outline(board))
        self.assertLessEqual(d, TOL, f"the profile callout's tip {tip} is {d:.2f} mm off the outline")

    def datum_c(self, pcb):
        """On a board without holes, datum C's sample keeps MARGIN from every other sheet-1 item."""
        board, sheet1 = self.sheet(pcb)
        self.assertFalse(holes(board), "a hole-free board")
        mine = [s for it, cs in sheet1 if it["type"] == "datum" and it.get("letter") == "C" for c in cs for s in shapes(c)]
        self.assertTrue(mine, "datum C's sample")
        fails = []
        for it, cs in sheet1:
            if it["type"] == "datum" and it.get("letter") == "C":
                continue
            g, s, t = nearest(mine, [x for c in cs for x in shapes(c)])
            if g < MARGIN:
                name = it.get("letter") or it.get("text") or it.get("symbol") or it.get("group") or ""
                fails.append(f"datum C vs {it['type']} {name}: gap {g:.2f} < {MARGIN} between {fmt(s)} and {fmt(t)}")
        if fails:
            self.fail("\n".join(fails))


class NoDatumCOnARoundBoard(Leaders):
    """#111: a round board with no hole drafts datum B on its edge and no datum C (C would sit on B's feature,
    the outer circle, and set no rotation): the draft says why under datum B and does not ask for a move."""

    def round_board(self):
        pcb = no_footprints(synthetic(self.tmp, "disc", 50.8, 38.1, {}))
        text = pcb.read_bytes().decode("utf-8")
        out, last = [], 0
        for s, e in drawing.top_blocks(text):
            if text[s:e].lstrip().startswith("(gr_line") and '(layer "Edge.Cuts")' in text[s:e]:
                out.append(text[last:s])
                last = e
        out.append(text[last:])
        text = "".join(out)
        i = text.index("\t(embedded_fonts")
        pcb.write_text(text[:i] + make_fixtures().circle(GOOD, 19.05, "disc") + text[i:], encoding="utf-8", newline="")
        return pcb

    def test_datum_b_and_no_datum_c(self):
        from fabspec import draft
        said = []
        text = draft.draft(self.round_board(), PRESET, TODAY, said.append)
        self.assertEqual(text.count('type = "datum"'), 1, "datum B only")
        self.assertIn('letter = "B"', text)
        self.assertNotIn('letter = "C"', text)
        self.assertIn("no feature for datum C: a round board needs a clocking feature (a hole or a slot): "
                      "add one and name it in datum_bc", text)
        self.assertFalse([m for m in said if "datum C" in m], said)

    def test_a_rectangle_still_gets_datum_c(self):
        from fabspec import draft
        text = draft.draft(no_footprints(synthetic(self.tmp, "plain2", 30.48, 25.4, {})), PRESET, TODAY, [].append)
        self.assertIn('letter = "C"', text)
        self.assertNotIn("no feature for datum C", text)


class AttachedDatum(Leaders):
    def test_rect_fixture(self):
        self.unit(FX / "rect" / "rect.kicad_pcb")

    def test_round_fixture(self):
        self.unit(FX / "round" / "round.kicad_pcb")


class InsideRuns(Leaders):
    def test_fixtures(self):
        for name in ("rect", "round", "arcs"):
            with self.subTest(name):
                self.runs(FX / name / f"{name}.kicad_pcb")

    def test_hole_free_boards(self):
        self.runs(no_footprints(synthetic(self.tmp, "nohole", 50.8, 38.1, {"br": 2.54})))


class DatumC(Leaders):
    def test_hole_free_board_with_a_chamfer(self):
        self.datum_c(no_footprints(synthetic(self.tmp, "nohole", 50.8, 38.1, {"br": 2.54})))

    def test_hole_free_narrow_board(self):
        self.datum_c(no_footprints(synthetic(self.tmp, "narrow", 30.48, 25.4, {k: 2.54 for k in ("tl", "tr", "br", "bl")})))

    def test_hole_free_plain_rectangle(self):
        self.datum_c(no_footprints(synthetic(self.tmp, "plain", 30.48, 25.4, {})))


class ProfileTip(Leaders):
    def test_fixtures(self):
        for name in ("rect", "round", "arcs"):
            with self.subTest(name):
                self.tip(FX / name / f"{name}.kicad_pcb")


if __name__ == "__main__":
    unittest.main()
