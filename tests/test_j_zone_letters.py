"""test_j_zone_letters.py -- the assembly sheet's zone letters and numbers count from the bottom-right (issue #68)

Runs without KiCad. Parses templates/500-PG-8700.2.5.kicad_wks, places every zone letter, zone number
and zone tick the way KiCad places a repeated drawing-sheet item (corner, position and increment,
inside the 10 mm margins), for every paper in `fabspec.assembly.PAPERS`, and checks:
  * no zone letter touches the DWG NO / REV strip in the bottom-right of the right margin;
  * letters run A at the bottom, upward, in both side margins; numbers run 1 at the right, leftward,
    along both the top and the bottom;
  * every tick sits halfway between two neighbouring letters or numbers;
  * no tick crosses the strip's box, and the right margin keeps a tick at every other 50 mm step
    that fits on the page (the one tick the strip sits on is left out).
The placement rule (a positive increment moves away from the corner, inward) was checked against
kicad-cli renders of the bare sheet; the pull request lists them.

Usage:
  python3 -m unittest tests.test_j_zone_letters      (from the plugin tree root, PYTHONPATH=.)
  tests/run.sh                                       (runs every test file by discovery)

Outputs:
  unittest's report; writes no file.

Library: imported by tests/run.sh (unittest discovery)
"""
import re
import unittest
from pathlib import Path

from fabspec.assembly import PAPERS

SHEET = Path(__file__).resolve().parent.parent / "templates" / "500-PG-8700.2.5.kicad_wks"
MARGIN = 10.0            # the sheet's four margins, mm
LETTER_HEIGHT = 1.3      # the zone letters' font size, mm


def parse(text):
    """The s-expression as nested lists; quoted strings lose their quotes."""
    stack = [[]]
    for tok in re.findall(r'\(|\)|"(?:[^"\\]|\\.)*"|[^\s()"]+', text):
        if tok == "(":
            stack.append([])
        elif tok == ")":
            done = stack.pop()
            stack[-1].append(done)
        else:
            stack[-1].append(tok[1:-1] if tok.startswith('"') else tok)
    return stack[0][0]


def items():
    """Every (line ...), (tbtext ...) and (rect ...) of the sheet as a dict: kind, text, name, and
    each sub-list by its keyword ('pos', 'start', 'incrx', ...), numbers as floats."""
    found = []
    for node in parse(SHEET.read_text(encoding="utf-8"))[1:]:
        if not (isinstance(node, list) and node and node[0] in ("line", "tbtext", "rect")):
            continue
        d = {"kind": node[0], "text": node[1] if node[0] == "tbtext" else None}
        for sub in node[1:]:
            if isinstance(sub, list) and sub:
                d[sub[0]] = sub[1:]
        found.append(d)
    return found


def point(spec, increment, i, paper):
    """Where KiCad puts a point written `x y [corner]` for repetition i: x, y mm on the page."""
    w, h = PAPERS[paper]
    x, y = float(spec[0]), float(spec[1])
    if increment:
        x += i * float(increment.get("x", 0))
        y += i * float(increment.get("y", 0))
    corner = spec[2] if len(spec) > 2 else "rbcorner"     # KiCad's default anchor
    left, right, top, bottom = MARGIN, w - MARGIN, MARGIN, h - MARGIN
    return {"ltcorner": (left + x, top + y), "rtcorner": (right - x, top + y),
            "lbcorner": (left + x, bottom - y), "rbcorner": (right - x, bottom - y)}[corner]


def is_tick(item):
    """A zone tick: a line 2 mm long, anchored at a corner, along one axis."""
    s, e = item.get("start"), item.get("end")
    if not s or not e or len(s) < 3 or e[:2] == s[:2]:
        return False
    dx, dy = abs(float(e[0]) - float(s[0])), abs(float(e[1]) - float(s[1]))
    return sorted((dx, dy)) == [0.0, 2.0]


def repetitions(item, key, paper):
    """[(i, (x, y)) ...] for the repetitions KiCad draws: those whose point is inside the margins."""
    w, h = PAPERS[paper]
    inc = {}
    if "incrx" in item:
        inc["x"] = item["incrx"][0]
    if "incry" in item:
        inc["y"] = item["incry"][0]
    n = int(item["repeat"][0]) if "repeat" in item else 1
    shown = []
    for i in range(n):
        x, y = point(item[key], inc, i, paper)
        if MARGIN - 1e-6 <= x <= w - MARGIN + 1e-6 and MARGIN - 1e-6 <= y <= h - MARGIN + 1e-6:
            shown.append((i, (x, y)))
    return shown


def all_repetitions(item, key, paper):
    """The same, with no clipping to the page (for the halfway check)."""
    inc = {}
    if "incrx" in item:
        inc["x"] = item["incrx"][0]
    if "incry" in item:
        inc["y"] = item["incry"][0]
    n = int(item["repeat"][0]) if "repeat" in item else 1
    return [point(item[key], inc, i, paper) for i in range(n)]


class Zones(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.items = items()
        cls.letters = [it for it in cls.items if it["text"] == "A"]
        cls.numbers = [it for it in cls.items if it["text"] == "1"]
        cls.ticks = [it for it in cls.items if it["kind"] == "line" and is_tick(it)]
        cls.strip = [it for it in cls.items if it["kind"] == "rect" and it.get("start") in (["2", "109"], ["2.0002", "95.0002"])]

    def test_the_sheet_has_the_items_this_test_reads(self):
        self.assertEqual(len(self.letters), 2)        # right and left margin
        self.assertEqual(len(self.numbers), 2)        # top and bottom
        self.assertGreaterEqual(len(self.ticks), 4)
        self.assertEqual(len(self.strip), 2)          # the DWG NO box and the REV box of the strip

    def strip_box(self, paper):
        xs, ys = [], []
        for r in self.strip:
            for key in ("start", "end"):
                x, y = point(r[key], None, 0, paper)
                xs.append(x)
                ys.append(y)
        return min(xs), max(xs), min(ys), max(ys)

    def test_no_zone_letter_touches_the_dwg_no_strip_on_any_paper(self):
        half = LETTER_HEIGHT / 2
        for paper in PAPERS:
            x0, x1, y0, y1 = self.strip_box(paper)
            for item in self.letters:
                for i, (x, y) in repetitions(item, "pos", paper):
                    hit = x0 - half <= x <= x1 + half and y0 - half <= y <= y1 + half
                    self.assertFalse(hit, f"paper {paper}: letter {chr(65 + i)} at ({x:.1f}, {y:.1f}) is in the "
                                          f"strip box x {x0:.1f}..{x1:.1f}, y {y0:.1f}..{y1:.1f}")

    def test_letters_run_a_at_the_bottom_upward_in_both_side_margins(self):
        for paper in PAPERS:
            w, h = PAPERS[paper]
            sides = set()
            for item in self.letters:
                shown = repetitions(item, "pos", paper)
                self.assertGreaterEqual(len(shown), 2, paper)
                ys = [y for _, (x, y) in shown]
                self.assertEqual(shown[0][0], 0, f"{paper}: the first letter is drawn")
                self.assertEqual(ys, sorted(ys, reverse=True), f"{paper}: letters run upward")
                self.assertGreater(ys[0], h - MARGIN - 50, f"{paper}: A is in the bottom zone")
                sides.add("right" if shown[0][1][0] > w / 2 else "left")
            self.assertEqual(sides, {"left", "right"}, paper)

    def test_numbers_run_1_at_the_right_leftward_along_top_and_bottom(self):
        for paper in PAPERS:
            w, h = PAPERS[paper]
            edges = set()
            for item in self.numbers:
                shown = repetitions(item, "pos", paper)
                xs = [x for _, (x, y) in shown]
                self.assertEqual(shown[0][0], 0, f"{paper}: the first number is drawn")
                self.assertEqual(xs, sorted(xs, reverse=True), f"{paper}: numbers run leftward")
                self.assertGreater(xs[0], w - MARGIN - 50, f"{paper}: 1 is in the rightmost zone")
                edges.add("top" if shown[0][1][1] < h / 2 else "bottom")
            self.assertEqual(edges, {"top", "bottom"}, paper)

    def test_every_tick_is_halfway_between_two_neighbouring_letters_or_numbers(self):
        for paper in PAPERS:
            w, h = PAPERS[paper]
            for tick in self.ticks:
                vertical = tick["start"][1] != tick["end"][1]   # a tick across the top or bottom margin: numbers
                labels = self.numbers if vertical else self.letters
                axis = 0 if vertical else 1
                for i, (x, y) in repetitions(tick, "start", paper):
                    edge = (y < h / 2) if vertical else (x < w / 2)
                    pool = [it for it in labels
                            if (point(it["pos"], None, 0, paper)[1 - axis] < (h if vertical else w) / 2) == edge]
                    self.assertEqual(len(pool), 1, f"{paper}: one label row beside {tick.get('name')}")
                    positions = [p[axis] for p in all_repetitions(pool[0], "pos", paper)]
                    at = (x, y)[axis]
                    middles = [(a + b) / 2 for a, b in zip(positions, positions[1:])]
                    self.assertTrue(any(abs(at - m) < 1e-6 for m in middles),
                                    f"{paper}: tick {i} of {tick['name'][0]} at {at:.2f} is not halfway "
                                    f"between two labels (halfway points start {middles[:3]})")

    def test_no_tick_crosses_the_dwg_no_strip_on_any_paper(self):
        for paper in PAPERS:
            x0, x1, y0, y1 = self.strip_box(paper)
            for tick in self.ticks:
                ends = zip(repetitions(tick, "start", paper), repetitions(tick, "end", paper))
                for (i, (ax, ay)), (_, (bx, by)) in ends:
                    hit = max(min(ax, bx), x0) <= min(max(ax, bx), x1) and max(min(ay, by), y0) <= min(max(ay, by), y1)
                    self.assertFalse(hit, f"paper {paper}: tick {tick['name'][0]} #{i} from ({ax:.1f}, {ay:.1f}) to "
                                          f"({bx:.1f}, {by:.1f}) crosses the strip box x {x0:.1f}..{x1:.1f}, "
                                          f"y {y0:.1f}..{y1:.1f}")

    def test_the_right_margin_keeps_every_other_tick_the_strip_is_not_on(self):
        for paper in PAPERS:
            w, h = PAPERS[paper]
            x0, x1, y0, y1 = self.strip_box(paper)
            drawn = sorted(round(h - MARGIN - y, 3) for tick in self.ticks if tick["start"][1] == tick["end"][1]
                           for _, (x, y) in repetitions(tick, "start", paper) if x > w / 2)
            steps = [50.0 * k for k in range(1, int((h - 2 * MARGIN) // 50) + 1)]
            wanted = [s for s in steps if not y0 <= h - MARGIN - s <= y1]
            self.assertEqual(drawn, wanted, f"{paper}: right-margin ticks, mm up from the bottom corner")


if __name__ == "__main__":
    unittest.main()
