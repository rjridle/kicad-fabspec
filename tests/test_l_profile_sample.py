"""test_l_profile_sample.py -- the profile frame sample clears the chamfer callout (issue #15)

The draft writes the board-profile callout and frame as commented-out samples (GD&T off). On a board
with a chamfer at the bottom-right corner the chamfer's label sits where the sample did, and the
profile text ran into it. The rule (draft.todo_items, issue 73): a one-line callout, "BOARD PROFILE,
ALL AROUND", with its frame 1 mm under it, at the first spot clear of every other item: right of the
bottom-right corner, else under the bottom edge sliding left, else down the right-side callout
column. tests/test_l_profile_clear.py checks the clearance to everything; this file checks the
chamfer callouts, the sheet border and where the sample lands.

Runs without KiCad. Drafts boards (the fixtures in tests/fixtures/b/, and synthetic outlines made
from the `rect` fixture with the corner chamfers chosen here), switches every sample on, runs the
drawing with the drawing module's items recorded, and checks, for each board:
  * the profile callout's text and the profile frame come within MARGIN of no chamfer callout (its
    leader's lines, point by point, and its label's box) -- on a board with a chamfer label there is
    one to check;
  * both stay inside the sheet's border.
Text boxes: advance drawing.CH x size per character, 1.2 x size high (a stroke font's cap height with
its line); lines, frames and arcs by their end points.

Usage:
  python3 -m unittest tests.test_l_profile_sample      (from the plugin tree root, PYTHONPATH=.)
  tests/run.sh                                         (runs every test file by discovery)

Outputs:
  unittest's report; scratch boards only in temporary directories, removed afterwards.

Library: imported by tests/run.sh (unittest discovery)
"""
import importlib.util
import shutil
import tempfile
import tomllib
import unittest
from pathlib import Path

from fabspec import draft, drawing, spec
from tests import boardfill

FX = Path(__file__).resolve().parent / "fixtures" / "b"
PRESET, TODAY = "nasa-gsfc-class3a-space", "2026-01-02"
MARGIN = 1.0           # mm kept between the profile sample and a chamfer callout's box
GOOD = (182.88, 96.52)


def make_fixtures():
    spec_ = importlib.util.spec_from_file_location("make_fixtures", FX / "make_fixtures.py")
    mod = importlib.util.module_from_spec(spec_)
    spec_.loader.exec_module(mod)
    return mod


def outline(w, h, legs):
    """Edge.Cuts lines of a w x h rectangle centred on GOOD with a 45-degree chamfer of leg legs[corner]
    at each of the corners 'tl', 'tr', 'br', 'bl' (clockwise from the top left) that is in `legs`."""
    mf = make_fixtures()
    x0, y0, x1, y1 = GOOD[0] - w / 2, GOOD[1] - h / 2, GOOD[0] + w / 2, GOOD[1] + h / 2
    pts = []
    for corner, plain, cut in (
            ("tl", [(x0, y0)], lambda L: [(x0, y0 + L), (x0 + L, y0)]),
            ("tr", [(x1, y0)], lambda L: [(x1 - L, y0), (x1, y0 + L)]),
            ("br", [(x1, y1)], lambda L: [(x1, y1 - L), (x1 - L, y1)]),
            ("bl", [(x0, y1)], lambda L: [(x0 + L, y1), (x0, y1 - L)])):
        L = legs.get(corner, 0)
        pts += cut(L) if L else plain
    return "".join(mf.line(pts[i], pts[(i + 1) % len(pts)], ("t", i)) for i in range(len(pts)))


def synthetic(tmp, name, w, h, legs):
    """Write a copy of the `rect` fixture with the outline of `outline` into tmp; -> the board's path."""
    text = (FX / "rect" / "rect.kicad_pcb").read_bytes().decode("utf-8").replace("\r\n", "\n")
    cut, first = [], None
    for s, e in drawing.top_blocks(text):
        b = text[s:e]
        if b.lstrip().startswith("(gr_line") and '(layer "Edge.Cuts")' in b:
            cut.append((s, e))
    first = cut[0][0]
    out, last = [], 0
    for s, e in cut:
        out.append(text[last:s])
        last = e
    out.append(text[last:])
    text = "".join(out)
    text = text[:first] + outline(w, h, legs) + text[first:]
    d = Path(tmp) / name
    d.mkdir()
    (d / f"{name}.kicad_pcb").write_text(text, encoding="utf-8", newline="")
    shutil.copyfile(FX / "rect" / "rect.kicad_pro", d / f"{name}.kicad_pro")
    return d / f"{name}.kicad_pcb"


def box(call):
    """-> (x0, y0, x1, y1) of one recorded Draw call (text, line, rect, circle, arc)."""
    name, a, k = call
    if name == "text":
        s, at = a[1], a[2]
        size = (a[3] if len(a) > 3 and a[3] else None) or k.get("size") or drawing.STYLE["TXT"]
        just = k.get("just", a[5] if len(a) > 5 else "")
        lines = s.split("\n")
        w, h = max(len(ln) for ln in lines) * drawing.CH * size, 1.2 * size * len(lines)
        x0 = at[0] if "left" in just else at[0] - w if "right" in just else at[0] - w / 2
        y0 = at[1] if "top" in just else at[1] - 0.6 * size
        return (x0, y0, x0 + w, y0 + h)
    if name in ("line", "rect"):
        (xa, ya), (xb, yb) = a[1], a[2]
        return (min(xa, xb), min(ya, yb), max(xa, xb), max(ya, yb))
    if name == "circle":
        (cx, cy), r = a[1], a[2]
        return (cx - r, cy - r, cx + r, cy + r)
    if name == "arc":
        xs, ys = [p[0] for p in a[1:4]], [p[1] for p in a[1:4]]
        return (min(xs), min(ys), max(xs), max(ys))
    raise AssertionError(name)


def union(calls, kinds=("text", "line", "rect", "circle", "arc")):
    bs = [box(c) for c in calls if c[0] in kinds]
    return (min(b[0] for b in bs), min(b[1] for b in bs), max(b[2] for b in bs), max(b[3] for b in bs)) if bs else None


def overlap(a, b, margin):
    return not (a[2] + margin <= b[0] or b[2] + margin <= a[0] or a[3] + margin <= b[1] or b[3] + margin <= a[1])


def meets(box_, call, margin):
    """Whether one recorded Draw call comes within `margin` of box_: a line by points along it (a slanted
    leader's bounding box holds empty sheet), anything else by its box."""
    if call[0] != "line":
        return overlap(box_, box(call), margin)
    (xa, ya), (xb, yb) = call[1][1], call[1][2]
    pts = [(xa + (xb - xa) * i / 64, ya + (yb - ya) * i / 64) for i in range(65)]
    return any(overlap(box_, (x, y, x, y), margin) for x, y in pts)


def drawn(pcb, groups=None, text=None, tbd=False):
    """Draft `pcb` (or take its draft `text`), switch on the samples of `groups` (default: every sample),
    run the drawing, the tolerances still TBD set to ".010 [0.25]" first (unless `tbd`). -> (the toml text, [(sheet, item, [Draw
    calls])])."""
    text = draft.draft(Path(pcb), PRESET, TODAY, [].append) if text is None else text
    for oid in () if tbd else ("profile_tol", "position_tol"):   # the draft sizes both frames for 4 characters (#105)
        text = text.replace(f'\n{oid} = "TBD"', f'\n{oid} = ".010 [0.25]"', 1)
    text, _, _ = spec.use_samples(text, spec.sample_groups(text) if groups is None else groups, {})
    rec, real = [], drawing.render_item

    def recording(draw, data, notes, sh, it):
        calls, saved = [], {}
        for n in ("text", "line", "rect", "circle", "arc", "poly"):
            saved[n] = getattr(draw, n)
            setattr(draw, n, (lambda f, n: lambda *a, **k: (calls.append((n, a, k)), f(*a, **k))[1])(saved[n], n))
        try:
            real(draw, data, notes, sh, it)
        finally:
            for n, f in saved.items():
                setattr(draw, n, f)
        rec.append((sh, it, calls))

    drawing.render_item = recording
    try:
        drawing.edit_text(tomllib.loads(text), Path(pcb).read_bytes().decode("utf-8"), Path(pcb))
    finally:
        drawing.render_item = real
    return text, rec


class Base(unittest.TestCase):
    def setUp(self):
        self.enterContext(boardfill.patch())
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def check(self, pcb, chamfer):
        """Assert the profile sample clears every chamfer callout and stays on the sheet; `chamfer` says
        whether the board's draft has a chamfer label (so the check is not vacuous)."""
        text, rec = drawn(pcb)
        sheet1 = [(it, calls) for sh, it, calls in rec if sh == 1]
        profile = [(it, calls) for it, calls in sheet1
                   if (it["type"] == "fcf" and it.get("symbol") == "profile")
                   or (it["type"] == "callout" and it["text"] == "BOARD PROFILE, ALL AROUND")]
        self.assertEqual(len(profile), 2, "the draft's profile callout and frame")
        labels = [(it, calls) for it, calls in sheet1 if it["type"] == "callout"
                  and any(c[0] == "text" and "X 45°" in c[1][1] for c in calls)]
        self.assertEqual(bool(labels), chamfer, "a chamfer label in the draft")
        bx = draft.BORDER
        for it, calls in profile:
            mine = union(calls, ("text", "rect", "circle", "arc")) if it["type"] == "fcf" else union(calls, ("text",))
            self.assertTrue(bx[0] <= mine[0] and bx[1] <= mine[1] and mine[2] <= bx[2] and mine[3] <= bx[3],
                            f"{it['type']} {mine} leaves the sheet border {bx}")
            for lab, lcalls in labels:
                for c in lcalls:
                    if c[0] in ("text", "line", "rect", "circle", "arc"):
                        self.assertFalse(meets(mine, c, MARGIN),
                                         f"the profile {it['type']} {tuple(round(v, 1) for v in mine)} meets the "
                                         f"chamfer callout's {c[0]} {tuple(round(v, 1) for v in box(c))}")
        return text


class Fixtures(Base):
    def test_rect_fixture_four_chamfers(self):
        text = self.check(FX / "rect" / "rect.kicad_pcb", True)
        self.assertIn("under the bottom edge", text)

    def test_boards_without_a_chamfer(self):
        text = self.check(FX / "round" / "round.kicad_pcb", False)      # room right of the corner: it stays
        self.assertIn("right of the bottom-right corner", text)
        self.assertIn('tip = "P(X1 - 9.0058, Y1 - 6)"', text)        # on the circle, not its box (issue 73)
        self.assertIn('at = "P(X1 + 9, Y1 + 4)"', text)
        text = self.check(FX / "arcs" / "arcs.kicad_pcb", False)
        self.assertIn("under the bottom edge", text)


class Synthetic(Base):
    def test_a_chamfer_at_the_corner_the_sample_uses(self):
        for leg in (1.0, 2.54, 5.0, 8.0, 12.0):
            with self.subTest(leg=leg):
                text = self.check(synthetic(self.tmp, f"br{leg:g}".replace(".", "_"), 50.8, 38.1, {"br": leg}), True)
                self.assertIn("under the bottom edge", text)

    def test_a_chamfer_big_enough_that_its_label_is_above_the_sample(self):
        self.check(synthetic(self.tmp, "br16", 50.8, 38.1, {"br": 16.0}), True)

    def test_every_corner_and_a_wide_board(self):
        text = self.check(synthetic(self.tmp, "all4", 70.0, 38.1, {"tl": 5, "tr": 5, "br": 5, "bl": 5}), True)
        self.assertIn("under the bottom edge", text)

    def test_chamfers_that_do_not_label_at_the_bottom_right(self):
        for name, legs in (("bl", {"bl": 5.0}), ("tr", {"tr": 5.0}), ("tl", {"tl": 5.0})):
            with self.subTest(name):
                self.check(synthetic(self.tmp, name, 50.8, 38.1, legs), True)

    def test_a_plain_rectangle(self):
        # right of the corner the one-line text would reach the drill table's column (x 247): under the edge
        text = self.check(synthetic(self.tmp, "plain", 50.8, 38.1, {}), False)
        self.assertIn("under the bottom edge", text)


if __name__ == "__main__":
    unittest.main()
