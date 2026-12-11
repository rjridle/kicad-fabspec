"""test_l_hole_tags.py -- the hole-tag samples sit off the board, each with one leader to its hole (issue #77)

With every sample on, each hole tag (Draw.tag: a circle of r 2.4 with its letter) and its leader on
sheet 1 as drawn must:
  * keep MARGIN from every other sheet-1 item: the other tags and leaders, the datums, the frames, the
    profile and position samples, the outline's dimensions and callouts, the notes, the tables, the view
    title, footprint graphics outside the outline's box, and the Edge.Cuts outline itself (the tag's
    circle); and stay inside the sheet border. A leader may cross a dimension (as the samples' leaders
    of #73 may) and, ending on the same hole as another item, keeps only SAME_HOLE from it;
  * not cross another hole tag's leader;
  * not cross another sample's leader: the position frame's, the profile callout's, a datum's leg;
  * end on its sample hole's edge (a slot's outline), aimed at the hole's centre, and start outside the
    board, crossing the outer outline once, at most 45 degrees off the outline's normal there (on a
    straight edge, #73's sqrt(2) x near - r, by whichever edge it enters);
  * come first in the draft's order (Order): its spots, shortest run on the board first, start on the
    row's hole nearest the outer outline, entering square to its nearest edge;
  * have a circle that crosses no Edge.Cuts outline, outer or cut-out, and lies outside the outer
    outline (never on the board, never in a cut-out). The cases that started this (issue #77's comment):
    tag F on `rect`, tags V and E on `round`.
A tag the draft warns about ("hole tag X: ... move it by hand") is the user's to place: the checks skip
it, and only it (two tags' leaders crossing are skipped only when both are warned). Warnings pins the
warnings: none for a hole tag on rect, round and arcs; on narrow exactly the position frame sample and
hole tag E, so a new warning or a collision on an unwarned tag still fails.
SlotTip: Draft's slot_tip on a bare slot turned 0, 90 and 45 degrees, and facts' axis from a pad's angle.
NotesColumn (#79): on `rect` moved against the notes column, tag F's spot left of the board (clear of the
column's right edge at NOTES_X[1]) is taken; the zone used to end 12 mm further right, at 124 mm.

Boards: the `rect` (chamfered corners), `round` (a circle with a cut-out) and `arcs` (round corners)
fixtures, and a narrow synthetic copy of `rect` (test_l_profile_sample.synthetic, 20 mm high, with only
the footprints that fit). No real board.

Geometry is the test's own (test_l_sample_leaders.outline: chords of at most 1 degree; shapes and gaps
from test_l_profile_clear), but for the drill rows, which come from the draft (Draft.groups, the rows the
drill table prints). The outer outline is the loop of Edge.Cuts segments with the largest box.

Usage:
  python3 -m unittest tests.test_l_hole_tags          (from the plugin tree root, PYTHONPATH=.)
  tests/run.sh                                        (runs every test file by discovery)

Outputs:
  unittest's report; scratch boards only in temporary directories, removed afterwards.

Library: imported by tests/run.sh (unittest discovery)
"""
import math
import re
import shutil
import unittest
from pathlib import Path
from types import SimpleNamespace

from fabspec import draft, drawing
from tests.test_l_profile_clear import MARGIN, SAME_HOLE, _cross, drawing_union, fmt, gap, moved, overhang
from tests.test_l_profile_clear import shapes as flat_shapes
from tests.test_l_profile_sample import FX, PRESET, TODAY, Base, drawn, synthetic
from tests.test_l_sample_leaders import TOL, inside, outline, to_outline

ARC = 0.01      # draft.py cuts arcs into 2 degree chords, this test into finer ones: a tag MARGIN off a
                # chord can measure up to ~0.005 mm short of MARGIN here

TAG_R = 2.4                # Draw.tag's circle
ANGLE = 1.0                # degrees: draft.py's 2 degree arc chords against this test's 1 degree ones


def shapes(call):
    """test_l_profile_clear's shapes, with a rotated text's box turned about its anchor (a vdim's label)."""
    name, a, k = call
    rot = k.get("rot", a[6] if len(a) > 6 else 0) if name == "text" else 0
    if not rot:
        return flat_shapes(call)
    _, x0, y0, x1, y1 = flat_shapes(call)[0]
    (ax, ay), t = a[2], math.radians(rot)
    ps = [(ax + (x - ax) * math.cos(t) + (y - ay) * math.sin(t), ay - (x - ax) * math.sin(t) + (y - ay) * math.cos(t))
          for x in (x0, x1) for y in (y0, y1)]
    return [("box", min(p[0] for p in ps), min(p[1] for p in ps), max(p[0] for p in ps), max(p[1] for p in ps))]


def crossing(p, q, a, b):
    """-> the point where segments p-q and a-b cross, or None."""
    d = (q[0] - p[0]) * (b[1] - a[1]) - (q[1] - p[1]) * (b[0] - a[0])
    if abs(d) < 1e-12:
        return None
    t = ((a[0] - p[0]) * (b[1] - a[1]) - (a[1] - p[1]) * (b[0] - a[0])) / d
    u = ((a[0] - p[0]) * (q[1] - p[1]) - (a[1] - p[1]) * (q[0] - p[0])) / d
    return (p[0] + t * (q[0] - p[0]), p[1] + t * (q[1] - p[1])) if 0 <= t <= 1 and 0 <= u <= 1 else None


# ---------------------------------------------------------------- the outline's loops
def loops(segs):
    """-> the outline's segments grouped into closed loops (joined end to end), largest box first."""
    key = lambda p: (round(p[0], 3), round(p[1], 3))
    parent = {}

    def root(k):
        while parent.setdefault(k, k) != k:
            k = parent[k]
        return k
    for a, b in segs:
        parent[root(key(a))] = root(key(b))
    out = {}
    for s in segs:
        out.setdefault(root(key(s[0])), []).append(s)
    area = lambda ss: (max(p[0] for s in ss for p in s) - min(p[0] for s in ss for p in s)) * \
        (max(p[1] for s in ss for p in s) - min(p[1] for s in ss for p in s))
    return sorted(out.values(), key=area, reverse=True)


def only_footprints(pcb, refs):
    """Keep only the footprints of `pcb` (a scratch copy) whose reference is in `refs`; -> pcb."""
    text = Path(pcb).read_bytes().decode("utf-8")
    keep, last = [], 0
    for s, e in drawing.top_blocks(text):
        b = text[s:e]
        if b.lstrip().startswith("(footprint") and not any(f'"Reference" "{r}"' in b for r in refs):
            keep.append(text[last:s])
            last = e
    keep.append(text[last:])
    Path(pcb).write_text("".join(keep), encoding="utf-8", newline="")
    return Path(pcb)


# ---------------------------------------------------------------- the sheet as drawn
class Tags(Base):
    def narrow(self):                # 50.8 x 20.32, chamfered: only the connectors and the vias fit
        return only_footprints(synthetic(self.tmp, "narrow", 50.8, 20.32, {k: 2.54 for k in ("tl", "tr", "br", "bl")}),
                               {"J1", "J2"})

    def sheet(self, pcb):
        """-> a namespace of sheet 1 as drawn with every sample on: board, items [(item, calls)], tags
        [{letter, c, r, tag (item, calls), leader (item, calls) or None, segs, tip, knee}], the outline's
        segments, the outer loop's, and the holes [(centre, r)]; warned: what the draft's report says to move
        by hand; checked: the tags not warned."""
        said = []
        _, rec = drawn(pcb, text=draft.draft(Path(pcb), PRESET, TODAY, said.append))
        warned = {w.split(": no spot is clear")[0] for w in said if "move it by hand" in w}
        board = drawing.Board(Path(pcb).read_bytes().decode("utf-8"))
        sheet1 = [(it, cs) for sh, it, cs in rec if sh == 1]
        segs = outline(board)
        rows = draft.Draft(pcb, PRESET, TODAY, [].append).groups
        holes = []
        for _, _, hs in rows:
            for h in hs:
                c, e = (h.pos.x, h.pos.y), ((h.slot or h.drill) - h.drill) / 2
                ax = h.axis or (0.0, 0.0)
                holes.append((c, h.drill / 2, ((c[0] - e * ax[0], c[1] - e * ax[1]), (c[0] + e * ax[0], c[1] + e * ax[1]))))
        tags = []
        for it, cs in sheet1:
            if it.get("group") == "hole_tags" and it["type"] == "tag":
                c = next(cl for cl in cs if cl[0] == "circle")
                tags.append({"letter": it["text"], "c": tuple(c[1][1]), "r": c[1][2], "tag": (it, cs), "leader": None})
        self.assertTrue(tags, "the draft's hole tags")
        for it, cs in sheet1:
            if it.get("group") == "hole_tags" and it["type"] == "leader":
                ln = [cl for cl in cs if cl[0] == "line"]
                tip, knee = tuple(ln[0][1][1]), tuple(ln[0][1][2])
                t = min(tags, key=lambda t: math.dist(t["c"], ln[-1][1][2]))
                self.assertIsNone(t["leader"], f"one leader for tag {t['letter']}")
                t.update(leader=(it, cs), tip=tip, knee=knee,
                         segs=[(tuple(cl[1][1]), tuple(cl[1][2])) for cl in ln])
        for t in tags:
            self.assertIsNotNone(t["leader"], f"tag {t['letter']}'s leader")
        return type("Sheet", (), dict(board=board, items=sheet1, tags=tags, segs=segs, outer=loops(segs)[0],
                                      holes=holes, rows=rows, warned=warned,
                                      checked=[t for t in tags if f"hole tag {t['letter']}" not in warned]))

    def hole_of(self, s, t):
        """-> (centre, r) of the hole whose edge (a slot's outline: r from its axis) tag t's tip is on, or None."""
        edge = lambda h: abs(draft._pt_seg(t["tip"], *h[2]) - h[1])
        return next(((c, r) for c, r, ax in sorted(s.holes, key=edge) if edge((c, r, ax)) <= TOL), None)

    def report(self, fails):
        if fails:
            self.fail("\n".join(fails))

    # ------------------------------------------------------------ the checks
    def clear(self, pcb):
        """Each tag and its leader keep MARGIN from every other sheet-1 item and the outline."""
        s = self.sheet(pcb)
        fails, over = [], overhang(pcb)
        own = lambda t, it: it is t["tag"][0] or it is t["leader"][0]
        for t in s.checked:
            body = [x for cl in t["tag"][1] for x in shapes(cl)]
            lead = [x for cl in t["leader"][1] for x in shapes(cl)]
            h = self.hole_of(s, t)
            at_h = lambda x: h is not None and gap(x, ("box", h[0][0], h[0][1], h[0][0], h[0][1])) <= h[1] + TOL
            for it, cs in s.items:
                if own(t, it):
                    continue
                theirs = [x for cl in cs for x in shapes(cl)]
                dim = it["type"] in ("hdim", "vdim")
                for mine, floor in ((body, lambda a, b: MARGIN),
                                    ([] if dim else lead, lambda a, b: SAME_HOLE if at_h(a) and at_h(b) else MARGIN)):
                    bad = [(gap(a, b), a, b) for a in mine for b in theirs if gap(a, b) < floor(a, b)]
                    if bad:
                        g, a, b = min(bad, key=lambda x: x[0])
                        name = it.get("letter") or it.get("text") or it.get("symbol") or it.get("group") or ""
                        fails.append(f"tag {t['letter']} vs {it['type']} {name}: gap {g:.2f} < {floor(a, b)} "
                                     f"between {fmt(a)} and {fmt(b)}")
            for a in body + lead:
                for b in over:
                    if gap(a, b) < MARGIN:
                        fails.append(f"tag {t['letter']} vs footprint graphics outside the outline: gap "
                                     f"{gap(a, b):.2f} between {fmt(a)} and {fmt(b)}")
            d = min(to_outline(t["c"], [g_]) for g_ in s.segs) - t["r"]
            if d < MARGIN - ARC:
                fails.append(f"tag {t['letter']} at {fmt(('seg', t['c'], t['c']))[1]}: its circle is {d:.2f} mm "
                             f"from the Edge.Cuts outline (< {MARGIN})")
            u, bx = drawing_union(t["tag"][1] + t["leader"][1]), draft.BORDER
            if not (bx[0] <= u[0] and bx[1] <= u[1] and u[2] <= bx[2] and u[3] <= bx[3]):
                fails.append(f"tag {t['letter']} {fmt(('box', *u))} leaves the sheet border {bx}")
        self.report(fails)

    def tag_leaders_cross(self, pcb):
        """No two hole-tag leaders cross."""
        s = self.sheet(pcb)
        fails = [f"tag {a['letter']}'s leader crosses tag {b['letter']}'s"
                 for i, a in enumerate(s.tags) for b in s.tags[i + 1:] if a in s.checked or b in s.checked
                 if any(_cross(*p, *q) for p in a["segs"] for q in b["segs"])]
        self.report(fails)

    def other_leaders_cross(self, pcb):
        """No hole-tag leader crosses another sample's leader (position frame, profile callout, datum leg)."""
        s = self.sheet(pcb)
        words = lambda it: " ".join(it["text"]) if isinstance(it.get("text"), list) else it.get("text") or ""
        others = [(f"{it['type']} {it.get('letter') or words(it) or it.get('group')}",
                   [(tuple(cl[1][1]), tuple(cl[1][2])) for cl in cs if cl[0] == "line"])
                  for it, cs in s.items
                  if it["type"] == "datum" or (it["type"] == "leader" and it.get("group") == "fcf")
                  or (it["type"] == "callout" and "BOARD PROFILE" in words(it))]
        self.assertTrue(others, "the other samples' leaders")
        fails = [f"tag {t['letter']}'s leader crosses the {name}'s"
                 for t in s.checked for name, segs in others
                 if any(_cross(*p, *q) for p in t["segs"] for q in segs)]
        self.report(fails)

    def runs(self, pcb):
        """Each leader ends on its hole's edge aimed at the centre, starts off the board, and crosses the outer
        outline once, at most 45 degrees off its normal there."""
        s = self.sheet(pcb)
        fails = []
        for t in s.checked:
            h = self.hole_of(s, t)
            if h is None:
                fails.append(f"tag {t['letter']}: its leader's tip {fmt(('seg', t['tip'], t['tip']))[1]} is on no hole's edge")
                continue
            (c, r), (tx, ty), (kx, ky) = h, t["tip"], t["knee"]
            if abs((tx - c[0]) * (ky - c[1]) - (ty - c[1]) * (kx - c[0])) > TOL * math.dist(t["knee"], c):
                fails.append(f"tag {t['letter']}: its leader is not aimed at its hole's centre")
            start = t["segs"][-1][1]
            if inside(start, s.outer):
                fails.append(f"tag {t['letter']}: its leader starts on the board, at {fmt(('seg', start, start))[1]}")
            hits = {}
            for p, q in t["segs"]:
                for a, b in s.outer:
                    x = crossing(p, q, a, b)
                    if x:
                        hits[(round(x[0], 4), round(x[1], 4))] = (p, q, a, b)
            if len(hits) != 1:
                fails.append(f"tag {t['letter']}: its leader crosses the outer outline {len(hits)} times")
                continue
            p, q, a, b = next(iter(hits.values()))
            cos = abs((q[0] - p[0]) * (b[1] - a[1]) - (q[1] - p[1]) * (b[0] - a[0])) / (math.dist(p, q) * math.dist(a, b))
            if cos < math.cos(math.radians(45 + ANGLE)):
                fails.append(f"tag {t['letter']}: its leader enters {math.degrees(math.acos(min(cos, 1))):.1f} degrees "
                             "off the outline's normal (> 45)")
        self.report(fails)

    def order(self, pcb):
        """The draft's spots for each row (Draft.tag_spots), as tried: shortest run on the board first, and the
        first on the row's hole nearest the outer outline, its leader square to the outline there."""
        s, d = self.sheet(pcb), draft.Draft(pcb, PRESET, TODAY, [].append)
        d.segs = draft.outline_segments(d.board)
        fails = []
        for tag, _, hs in s.rows:
            sps = d.tag_spots(hs)
            runs = [sp["inside"] for sp in sps]
            if runs != sorted(runs):
                fails.append(f"tag {tag}: its spots are not shortest run first")
            c = sps[0]["hole"][0]
            near = min(to_outline((h.pos.x, h.pos.y), s.outer) for h in hs)
            if hs[0].slot is None and abs(math.dist(c, sps[0]["knee"]) - (near + draft.CLEAR)) > 0.05:
                fails.append(f"tag {tag}: its first spot is {math.dist(c, sps[0]['knee']):.2f} mm from its hole; the "
                             f"row's nearest hole is {near:.2f} mm from the outline, + CLEAR")
        self.report(fails)

    def off_outline(self, pcb):
        """No tag circle crosses an Edge.Cuts outline, outer or cut-out, and none is inside the outer one."""
        s = self.sheet(pcb)
        fails = []
        for t in s.checked:
            where = fmt(("seg", t["c"], t["c"]))[1]
            d = to_outline(t["c"], s.segs)
            if d < t["r"]:
                lp = next(lp for lp in loops(s.segs) if to_outline(t["c"], lp) == d)
                fails.append(f"tag {t['letter']} at {where}: its circle crosses the "
                             f"{'outer outline' if lp is s.outer or lp == s.outer else 'cut-out'} "
                             f"({d:.2f} mm from its centre, r {t['r']:g})")
            elif inside(t["c"], s.outer):
                fails.append(f"tag {t['letter']} at {where}: its circle is inside the outer outline")
        self.report(fails)


BOARDS = ("rect", "round", "arcs")


class Each(Tags):
    """Runs one check (CHECK, a Tags method name) on each fixture and on the narrow synthetic board."""
    CHECK = None

    def go(self, pcb):
        if self.CHECK:
            getattr(self, self.CHECK)(pcb)

    def test_rect(self):
        self.go(FX / "rect" / "rect.kicad_pcb")

    def test_round(self):
        self.go(FX / "round" / "round.kicad_pcb")

    def test_arcs(self):
        self.go(FX / "arcs" / "arcs.kicad_pcb")

    def test_narrow(self):
        self.go(self.narrow())


class Clear(Each):
    CHECK = "clear"


class TagLeadersCross(Each):
    CHECK = "tag_leaders_cross"


class OtherLeadersCross(Each):
    CHECK = "other_leaders_cross"


class Runs(Each):
    CHECK = "runs"


class Order(Each):
    CHECK = "order"


class OffOutline(Each):
    """The comment's cases: tag F on `rect`; tags V and E on `round`."""
    CHECK = "off_outline"


del Each


class Warnings(Tags):
    def test_no_hole_tag_warned(self):
        for b in BOARDS:
            with self.subTest(board=b):
                warned = self.sheet(FX / b / f"{b}.kicad_pcb").warned
                self.assertFalse({w for w in warned if w.startswith("hole tag ")}, "hole tags to move by hand")

    def test_narrow(self):
        # on a 20.32 mm board the profile sample, the position frame, datum C and the chamfer callout take
        # every side of the position frame sample's spot; the slot (tag E) is no longer datum B (#105), so the
        # frames sit on J1's round hole and tag E finds a spot
        self.assertEqual(self.sheet(self.narrow()).warned, {"position frame sample"})


class SlotTip(Tags):
    def test_rotated_slots(self):        # a bare 2 x 1 mm slot at (10, 20), its axis at 0, 90 and 45 degrees
        for deg in (0, 90, 45):
            a = (math.cos(math.radians(deg)), math.sin(math.radians(deg)))
            h = SimpleNamespace(pos=SimpleNamespace(x=10.0, y=20.0), drill=1.0, slot=2.0, axis=a)
            ends = [(10 + k * 0.5 * a[0], 20 + k * 0.5 * a[1]) for k in (-1, 1)]
            for u, want in ((a, 1.0), ((-a[1], a[0]), 0.5)):        # along the axis: slot / 2; across: drill / 2
                with self.subTest(deg=deg, u=u):
                    self.assertAlmostEqual(math.dist(draft.slot_tip(h, u), (10, 20)), want, delta=1e-6)
            u = (math.cos(math.radians(deg + 30)), math.sin(math.radians(deg + 30)))
            with self.subTest(deg=deg, oblique=True):                # on the outline: r from the axis
                self.assertAlmostEqual(draft._pt_seg(draft.slot_tip(h, u), *ends), 0.5, delta=1e-6)

    def test_axis_from_the_pad_angle(self):      # facts: rect's J2 slot (long axis y) turned 90 degrees
        d = Path(self.tmp) / "turned"
        d.mkdir()
        text, n = re.subn(r"(thru_hole oval\s+\(at 0 0)\)", r"\1 90)", (FX / "rect" / "rect.kicad_pcb").read_bytes().decode("utf-8"))
        self.assertEqual(n, 1, "J2's slot pad")
        (d / "turned.kicad_pcb").write_text(text, encoding="utf-8", newline="")
        shutil.copyfile(FX / "rect" / "rect.kicad_pro", d / "turned.kicad_pro")
        h = next(h for _, _, hs in draft.Draft(d / "turned.kicad_pcb", PRESET, TODAY, [].append).groups for h in hs if h.slot)
        self.assertAlmostEqual(abs(h.axis[0]), 1.0, delta=1e-6, msg="the axis horizontal")


class NotesColumn(Tags):
    def test_tag_left_of_a_board_against_the_notes_column(self):      # #79
        d = Path(self.tmp) / "left"
        d.mkdir()
        for ext in ("kicad_pcb", "kicad_pro"):
            shutil.copyfile(FX / "rect" / f"rect.{ext}", d / f"left.{ext}")
        pcb = moved(d / "left.kicad_pcb", -30.0, 0.0)
        s = self.sheet(pcb)
        X0 = s.board.edge_bbox[0]
        # datum B's sample now holds the corridor tag F used (#105, #90): tag E takes the spot left of the board
        f = min(s.tags, key=lambda t: t["c"][0])
        self.assertLess(f["c"][0], X0, f"tag {f['letter']} left of the board")
        self.assertGreaterEqual(f["c"][0] - TAG_R, draft.NOTES_X[1] + MARGIN, "clear of the notes column")
        self.assertLess(f["c"][0] - TAG_R, draft.NOTES_X[0] + draft.NOTES_X[1] + MARGIN,
                        "the board meets the case: the old zone, to 124 mm, refused this spot")

if __name__ == "__main__":
    unittest.main()
