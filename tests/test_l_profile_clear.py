"""test_l_profile_clear.py -- the profile and position frame samples overlap nothing (issue #73)

With every sample on, the board-profile callout (its leader and its one text line) and the profile
frame must keep MARGIN from:
  * each other: the callout's text and leader against the frame;
  * the view title ("PRIMARY SIDE (LAYER 1)", "SCALE 1:1");
  * every other sheet-1 item but the notes, tables and dimensions: datum B and C samples, the
    position frame and its leader, hole tags, the outline's corner and cut-out callouts;
  * footprint graphics drawn on the sheet-1 layers (F.Cu pads, F.SilkS, Dwgs.User, Cmts.User) that
    lie outside the board's outline box, such as an edge connector whose silk overhangs the edge;
  * the sheet's border (inside it).
On a board with holes the position frame sample must also lie outside the board's outline box (by
MARGIN), have a leader that starts on datum B's hole's edge (the hole the datum B sample points at
when the frames are off; with them on, the frame carries datum B's symbol) and ends on the frame, and keep MARGIN, frame and leader, from everything in the list above (the
profile sample included), but for a leader shape and another item's shape that both reach datum B's
hole (a hole tag's leader on it): those two meet there and keep SAME_HOLE.
Shared hole: SharedHole checks a board copy that sits against the notes column, where the only clear
spot has the position leader meet hole tag F's leader on datum B's hole closer than MARGIN, and a
direct check of the draft's spot search: a leader within MARGIN of another hole's leader is refused.
Dimensions are left out: a leader may cross a dimension's lines.

Boards: the `rect` fixture; synthetic copies of it (test_l_profile_sample.synthetic) with an edge
connector added whose F.SilkS outline overhangs the bottom edge by 5 mm, with no footprints (no holes:
datum C's sample goes on the bottom edge), and narrower than 45 mm; the `rect` fixture moved 30 mm
left, against the notes column (`moved`). No real board.

Shapes: text boxes as test_l_profile_sample.box; lines as segments; frames, circles, arcs, arrowheads
and pads as boxes. Distance is the gap between two shapes (0 when they touch or cross).

Usage:
  python3 -m unittest tests.test_l_profile_clear      (from the plugin tree root, PYTHONPATH=.)
  tests/run.sh                                        (runs every test file by discovery)

Outputs:
  unittest's report; scratch boards only in temporary directories, removed afterwards.

Library: imported by tests/run.sh (unittest discovery)
"""
import math
import re
import shutil
import uuid
import unittest
from pathlib import Path
from types import SimpleNamespace

from fabspec import draft, drawing
from tests.test_l_profile_sample import FX, Base, box, drawn, synthetic

MARGIN = 1.0               # mm kept between the profile sample and anything else
SAME_HOLE = 0.5            # mm kept between two leaders' ends on the same hole (issue #73, Q10)
SHEET1 = ("F.Cu", "F.SilkS", "Dwgs.User", "Cmts.User")      # fab-drawing-plot's sheet-1 layers, less Edge.Cuts
NS = uuid.UUID("0b6f2f5e-73a1-4b8e-9d0c-5a1e2d3c4b73")


# ---------------------------------------------------------------- shapes: ("seg", a, b) or ("box", x0, y0, x1, y1)
def shapes(call):
    name, a, _ = call
    if name == "line":
        return [("seg", tuple(a[1]), tuple(a[2]))]
    if name == "poly":
        xs, ys = [p[0] for p in a[1]], [p[1] for p in a[1]]
        return [("box", min(xs), min(ys), max(xs), max(ys))]
    return [("box", *box(call))]


def _pt_seg(p, a, b):
    dx, dy = b[0] - a[0], b[1] - a[1]
    L = dx * dx + dy * dy
    t = 0.0 if L == 0 else max(0.0, min(1.0, ((p[0] - a[0]) * dx + (p[1] - a[1]) * dy) / L))
    return math.hypot(p[0] - a[0] - t * dx, p[1] - a[1] - t * dy)


def _cross(a, b, c, d):
    def o(p, q, r):
        v = (q[0] - p[0]) * (r[1] - p[1]) - (q[1] - p[1]) * (r[0] - p[0])
        return (v > 1e-12) - (v < -1e-12)
    return o(a, b, c) * o(a, b, d) < 0 and o(c, d, a) * o(c, d, b) < 0


def _seg_seg(a, b, c, d):
    return 0.0 if _cross(a, b, c, d) else min(_pt_seg(a, c, d), _pt_seg(b, c, d), _pt_seg(c, a, b), _pt_seg(d, a, b))


def _edges(bx):
    x0, y0, x1, y1 = bx
    return [((x0, y0), (x1, y0)), ((x1, y0), (x1, y1)), ((x1, y1), (x0, y1)), ((x0, y1), (x0, y0))]


def _inside(p, bx):
    return bx[0] <= p[0] <= bx[2] and bx[1] <= p[1] <= bx[3]


def gap(s, t):
    """-> the distance between two shapes, 0 when they touch, cross or one holds the other."""
    if s[0] == "box" and t[0] == "box":
        a, b = s[1:], t[1:]
        return math.hypot(max(0.0, a[0] - b[2], b[0] - a[2]), max(0.0, a[1] - b[3], b[1] - a[3]))
    if s[0] == "seg" and t[0] == "seg":
        return _seg_seg(s[1], s[2], t[1], t[2])
    sg, bx = (s, t[1:]) if s[0] == "seg" else (t, s[1:])
    if _inside(sg[1], bx) or _inside(sg[2], bx):
        return 0.0
    return min(_seg_seg(sg[1], sg[2], c, d) for c, d in _edges(bx))


def nearest(mine, theirs):
    """-> (gap, my shape, their shape) of the closest pair."""
    return min(((gap(s, t), s, t) for s in mine for t in theirs), key=lambda x: x[0], default=(math.inf, None, None))


def fmt(s):
    return None if s is None else (s[0],) + tuple(round(v, 2) if isinstance(v, float) else
                                                  tuple(round(w, 2) for w in v) for v in s[1:])


# ---------------------------------------------------------------- footprint graphics outside the outline
def overhang(pcb):
    """-> shapes of the board's footprint graphics on the sheet-1 layers that lie, at least in part,
    outside the Edge.Cuts bounding box (sheet mm = board mm: the drawing does not move the board)."""
    text = Path(pcb).read_bytes().decode("utf-8")
    b = drawing.Board(text)
    X0, Y0, X1, Y1 = b.edge_bbox
    out = []
    for fp in drawing.kids(drawing.parse(text), "footprint"):
        at = drawing.nums(drawing.kid(fp, "at"))
        px, py, a = at[0], at[1], math.radians(at[2] if len(at) > 2 else 0.0)

        def T(n, key):          # a local point -> board, as drawing.Board places pads
            dx, dy = drawing.nums(drawing.kid(n, key), 2)
            return (px + dx * math.cos(a) + dy * math.sin(a), py - dx * math.sin(a) + dy * math.cos(a))

        shp = []
        for n in fp:
            if not (isinstance(n, list) and n):
                continue
            lay = drawing.kid(n, "layer") or drawing.kid(n, "layers")
            lays = lay[1:] if lay else []
            on = any(x in SHEET1 for x in lays) or (n[0] == "pad" and "*.Cu" in lays)
            if not on:
                continue
            if n[0] == "fp_line":
                shp.append(("seg", T(n, "start"), T(n, "end")))
            elif n[0] == "fp_rect":
                (xa, ya), (xb, yb) = T(n, "start"), T(n, "end")
                shp.append(("box", min(xa, xb), min(ya, yb), max(xa, xb), max(ya, yb)))
            elif n[0] in ("fp_arc", "fp_poly", "fp_circle"):
                if n[0] == "fp_circle":
                    c, e = T(n, "center"), T(n, "end")
                    r = math.hypot(e[0] - c[0], e[1] - c[1])
                    pts = [(c[0] - r, c[1] - r), (c[0] + r, c[1] + r)]
                elif n[0] == "fp_arc":
                    pts = [T(n, k) for k in ("start", "mid", "end")]
                else:
                    pts = [T(["p", q], "xy") for q in drawing.kid(n, "pts")[1:]]
                shp.append(("box", min(p[0] for p in pts), min(p[1] for p in pts),
                            max(p[0] for p in pts), max(p[1] for p in pts)))
            elif n[0] == "pad":
                c, (w, h) = T(n, "at"), drawing.nums(drawing.kid(n, "size"), 2)
                r = math.hypot(w, h) / 2 if (len(drawing.nums(drawing.kid(n, "at"))) > 2) else None
                hw, hh = (r, r) if r else (w / 2, h / 2)
                shp.append(("box", c[0] - hw, c[1] - hh, c[0] + hw, c[1] + hh))
            elif n[0] in ("property", "fp_text") and not drawing.kid(n, "hide") and "hide" not in n:
                s = n[2]
                size = drawing.nums(drawing.kid(drawing.kid(drawing.kid(n, "effects"), "font"), "size"))[0]
                c, w, h = T(n, "at"), len(s) * drawing.CH * size, 1.2 * size
                r = max(w, h) / 2        # any rotation
                shp.append(("box", c[0] - r, c[1] - h / 2 if w <= h else c[1] - r, c[0] + r, c[1] + r))
        for s in shp:
            out += outside(s, (X0, Y0, X1, Y1))
    return out


def outside(s, bb):
    """-> the parts of shape s outside the box bb: a segment's one or two ends (Liang-Barsky), a box's
    strips beyond each side it crosses."""
    if s[0] == "box":
        x0, y0, x1, y1 = s[1:]
        return [("box", *b) for b, ok in (((x0, y0, min(x1, bb[0]), y1), x0 < bb[0]),
                                           ((max(x0, bb[2]), y0, x1, y1), x1 > bb[2]),
                                           ((x0, y0, x1, min(y1, bb[1])), y0 < bb[1]),
                                           ((x0, max(y0, bb[3]), x1, y1), y1 > bb[3])) if ok]
    (ax, ay), (bx, by) = s[1], s[2]
    dx, dy, t0, t1 = bx - ax, by - ay, 0.0, 1.0
    for p, q in ((-dx, ax - bb[0]), (dx, bb[2] - ax), (-dy, ay - bb[1]), (dy, bb[3] - ay)):
        if abs(p) < 1e-12:
            if q < 0:
                return [s]                          # parallel to a side and beyond it: all outside
            continue
        r = q / p
        if p < 0:
            t0 = max(t0, r)
        else:
            t1 = min(t1, r)
    if t0 > t1:
        return [s]
    at = lambda t: (ax + t * dx, ay + t * dy)
    return [("seg", at(u), at(v)) for u, v in ((0.0, t0), (t1, 1.0)) if v - u > 1e-9]


def edge_connector(pcb, x, w=17.0, over=5.0, inside=9.0):
    """Add to `pcb` (a scratch copy) a footprint whose F.SilkS outline is an open-topped box w mm wide
    centred on x, from `inside` mm inside the bottom edge to `over` mm outside it; -> pcb."""
    text = Path(pcb).read_bytes().decode("utf-8")
    Y1 = drawing.Board(text).edge_bbox[3]
    u = lambda *k: str(uuid.uuid5(NS, "/".join(map(str, (x, w, over) + k))))
    pts = [(-w / 2, -inside), (-w / 2, over), (w / 2, over), (w / 2, -inside)]
    lines = "".join(f"\t\t(fp_line\n\t\t\t(start {a[0]:.4f} {a[1]:.4f})\n\t\t\t(end {b[0]:.4f} {b[1]:.4f})\n"
                    f"\t\t\t(stroke\n\t\t\t\t(width 0.12)\n\t\t\t\t(type solid)\n\t\t\t)\n"
                    f"\t\t\t(layer \"F.SilkS\")\n\t\t\t(uuid \"{u('l', i)}\")\n\t\t)\n"
                    for i, (a, b) in enumerate(zip(pts, pts[1:])))
    fp = (f"\t(footprint \"fixture:EDGE\"\n\t\t(layer \"F.Cu\")\n\t\t(uuid \"{u('f')}\")\n"
          f"\t\t(at {x:.4f} {Y1:.4f})\n"
          f"\t\t(property \"Reference\" \"J9\"\n\t\t\t(at 0 -3 0)\n\t\t\t(layer \"F.SilkS\")\n\t\t\t(hide yes)\n"
          f"\t\t\t(uuid \"{u('r')}\")\n\t\t\t(effects\n\t\t\t\t(font\n\t\t\t\t\t(size 1 1)\n"
          f"\t\t\t\t\t(thickness 0.15)\n\t\t\t\t)\n\t\t\t)\n\t\t)\n{lines}\t)\n")
    i = text.index("\t(embedded_fonts")
    Path(pcb).write_text(text[:i] + fp + text[i:], encoding="utf-8", newline="")
    return Path(pcb)


def no_footprints(pcb):
    """Remove every footprint from `pcb` (a scratch copy): a board with no holes; -> pcb."""
    text = Path(pcb).read_bytes().decode("utf-8")
    keep, last = [], 0
    for s, e in drawing.top_blocks(text):
        if text[s:e].lstrip().startswith("(footprint"):
            keep.append(text[last:s])
            last = e
    keep.append(text[last:])
    Path(pcb).write_text("".join(keep), encoding="utf-8", newline="")
    return Path(pcb)


# ---------------------------------------------------------------- the check
class Clear(Base):
    def clear(self, pcb):
        """Assert the profile sample, and the position frame sample when the board has holes, keep
        MARGIN from everything listed in the module docstring."""
        text, rec = drawn(pcb)
        board = drawing.Board(Path(pcb).read_bytes().decode("utf-8"))
        sheet1 = [(it, calls) for sh, it, calls in rec if sh == 1]
        words = lambda it: " ".join(it["text"]) if isinstance(it.get("text"), list) else it.get("text") or ""
        is_call = lambda it: it["type"] == "callout" and "BOARD PROFILE" in words(it)
        is_frame = lambda it: it["type"] == "fcf" and it.get("symbol") == "profile"
        is_pos = lambda it: it["type"] == "fcf" and it.get("symbol") == "position"
        is_lead = lambda it: it["type"] == "leader" and it.get("group") == "fcf"
        pick = lambda f: [c for it, cs in sheet1 if f(it) for c in cs]
        call, frame = pick(is_call), pick(is_frame)
        self.assertTrue(call and frame, "the draft's profile callout and frame")
        ftxt = [s for c in call if c[0] == "text" for s in shapes(c)]
        flead = [s for c in call if c[0] != "text" for s in shapes(c)]
        fbox = [("box", *drawing_union(frame))]
        fails = []

        def need(what, a, b, floor=lambda s, t: MARGIN):
            bad = [(gap(s, t), s, t) for s in a for t in b if gap(s, t) < floor(s, t)]
            if bad:
                g, s, t = min(bad, key=lambda x: x[0])
                fails.append(f"{what}: gap {g:.2f} < {floor(s, t)} mm between {fmt(s)} and {fmt(t)}")

        titles = [s for it, cs in sheet1 if it.get("group") == "view_titles" for c in cs for s in shapes(c)]
        self.assertTrue(titles, "the view titles")
        lines = lambda calls: [s for c in calls if c[0] == "line" for s in shapes(c)]

        def sample(name, mine, own, calls, floor=lambda s, t: MARGIN):
            """`mine` (the sample's shapes) against the title, every sheet-1 item but `own` (shape pairs
            keep `floor`), the overhangs and the border."""
            need(f"{name} vs the view title", mine, titles)
            for it, cs in sheet1:
                if own(it) or it["type"] in ("notes", "table", "stackup", "hdim", "vdim") \
                        or it.get("group") == "view_titles":
                    continue
                need(f"{name} vs {it['type']} {it.get('letter') or it.get('text') or it.get('symbol') or ''}",
                     mine, [s for c in cs for s in shapes(c)], floor)
            need(f"{name} vs footprint graphics outside the outline", mine, overhang(pcb))
            u, bx = drawing_union(calls), draft.BORDER
            if not (bx[0] <= u[0] and bx[1] <= u[1] and u[2] <= bx[2] and u[3] <= bx[3]):
                fails.append(f"{name} {fmt(('box', *u))} leaves the sheet border {bx}")

        need("callout text vs its frame", ftxt, fbox)
        need("callout leader vs its frame", flead, fbox)
        sample("profile sample", ftxt + flead + fbox, lambda it: is_call(it) or is_frame(it), call + frame)
        pos = pick(is_pos)
        if pos:                                    # a board with holes: the position frame sample
            pbox = [("box", *drawing_union(pos))]
            plead = pick(is_lead)
            need("position frame vs the board outline", pbox, [("box", *board.edge_bbox)])
            segs = lines(plead)
            on = lambda p: gap(("box", p[0], p[1], p[0], p[1]), pbox[0]) < 1e-6
            _, off = drawn(pcb, {"datums"})          # frames off: datum B's sample stands on its hole
            tri = next((c[1][1] for sh, it, cs in off if sh == 1 and it["type"] == "datum"
                        and it.get("letter") == "B" for c in cs if c[0] == "poly"), None)
            self.assertTrue(tri, "datum B's sample, frames off")
            tip = ((tri[0][0] + tri[1][0]) / 2, tri[0][1])          # its triangle's base, on the datum hole
            holes = [(pd.pos, pd.drill / 2) for fp in board.footprints.values() for pd in fp.pads if pd.drill]
            c, r = min(holes, key=lambda h: math.hypot(h[0].x - tip[0], h[0].y - tip[1]))
            reach = [s for s in segs if abs(math.hypot(s[1][0] - c.x, s[1][1] - c.y) - r) < 0.05]
            if not reach:
                fails.append(f"position frame: no leader reaches datum B's hole at ({c.x:.2f}, {c.y:.2f}), "
                             f"r {r:.2f}; leaders {[fmt(s) for s in segs]}")
            elif not any(on(s[2]) for s in segs):
                fails.append(f"position frame: its leader does not start on the frame {fmt(pbox[0])}")
            ours = [s for c in plead for s in shapes(c)]
            at_b = lambda s: gap(s, ("box", c.x, c.y, c.x, c.y)) <= r + 0.05          # reaches datum B's hole
            sample("position frame", pbox + ours, lambda it: is_pos(it) or is_lead(it), pos + plead,
                   lambda s, t: SAME_HOLE if s in ours and at_b(s) and at_b(t) else MARGIN)
        if fails:
            self.fail("\n".join(fails))
        return text


def drawing_union(calls):
    bs = [s[1:] if s[0] == "box" else (min(s[1][0], s[2][0]), min(s[1][1], s[2][1]),
                                       max(s[1][0], s[2][0]), max(s[1][1], s[2][1]))
          for c in calls for s in shapes(c)]
    return (min(b[0] for b in bs), min(b[1] for b in bs), max(b[2] for b in bs), max(b[3] for b in bs))


class Fixtures(Clear):
    def test_rect_fixture(self):                      # four chamfers: the sample hangs under the bottom edge
        self.clear(FX / "rect" / "rect.kicad_pcb")

    def test_boards_without_a_chamfer(self):          # the sample stays right of the bottom-right corner
        for name in ("round", "arcs"):
            with self.subTest(name):
                self.clear(FX / name / f"{name}.kicad_pcb")


class Overhang(Clear):
    def test_edge_connector_under_the_sample(self):  # silk overhangs the bottom edge where the sample hangs
        pcb = synthetic(self.tmp, "conn", 50.8, 38.1, {k: 2.54 for k in ("tl", "tr", "br", "bl")})
        X1 = drawing.Board(pcb.read_text(encoding="utf-8")).edge_bbox[2]
        self.assertTrue(overhang(edge_connector(pcb, X1 - 17.0)), "the connector's silk overhangs the edge")
        self.clear(pcb)

    def test_edge_connector_mid_bottom(self):
        pcb = synthetic(self.tmp, "mid", 50.8, 38.1, {"br": 2.54})
        self.assertTrue(overhang(edge_connector(pcb, 182.88)), "the connector's silk overhangs the edge")
        self.clear(pcb)

    def test_edge_connector_on_a_plain_rectangle(self):      # the sample right of the corner
        pcb = synthetic(self.tmp, "plain", 50.8, 38.1, {})
        X1 = drawing.Board(pcb.read_text(encoding="utf-8")).edge_bbox[2]
        self.assertTrue(overhang(edge_connector(pcb, X1 - 9.0)), "the connector's silk overhangs the edge")
        self.clear(pcb)


def moved(pcb, dx, dy):
    """Move every item of `pcb` (a scratch copy) by (dx, dy) mm: the first `at` of each footprint and
    every point of the board items; -> pcb."""
    text = Path(pcb).read_bytes().decode("utf-8")
    num = r"(-?\d+(?:\.\d+)?)"
    to = lambda m: f"({m[1]} {float(m[2]) + dx:.4f} {float(m[3]) + dy:.4f}"
    out, last = [], 0
    for s, e in drawing.top_blocks(text):
        b, head = text[s:e], text[s:e].lstrip().split()[0]
        if head == "(footprint":
            b = re.sub(rf"\((at) {num} {num}", to, b, count=1)
        elif head in ("(gr_line", "(gr_rect", "(gr_arc", "(gr_circle", "(gr_text", "(via", "(segment", "(zone"):
            b = re.sub(rf"\((start|end|mid|center|at|xy) {num} {num}", to, b)
        out += [text[last:s], b]
        last = e
    out.append(text[last:])
    Path(pcb).write_text("".join(out), encoding="utf-8", newline="")
    return Path(pcb)


class SharedHole(Clear):
    def test_board_against_the_notes_column(self):   # the position frame's clear spot meets a hole tag
        d = Path(self.tmp) / "left"
        d.mkdir()
        for ext in ("kicad_pcb", "kicad_pro"):
            shutil.copyfile(FX / "rect" / f"rect.{ext}", d / f"left.{ext}")
        pcb = moved(d / "left.kicad_pcb", -30.0, 0.0)
        text = self.clear(pcb)
        self.assertNotIn("no spot is clear", text)
        _, rec = drawn(pcb)
        mine = [s for sh, it, cs in rec if sh == 1 and it["type"] == "leader" and it.get("group") == "fcf"
                for c in cs for s in shapes(c)]
        tags = [s for sh, it, cs in rec if sh == 1 and it.get("group") == "hole_tags" for c in cs for s in shapes(c)]
        self.assertLess(nearest(mine, tags)[0], MARGIN, "the board meets the shared-hole case")

    def test_another_holes_leader_keeps_margin(self):
        X0, Y0, X1, Y1 = 150.0, 80.0, 200.0, 120.0
        sp = lambda hole, tip, x: {"family": f"spot at x {x}", "shapes": [("box", x - 2, 60.0, x + 20, 70.0)],
                                   "leaders": [("seg", tip, (tip[0], 70.0))], "inside": 100.0, "hole": hole}
        a = ((160.0, 90.0), 1.6)                     # the spot's hole, its leader straight up from its top
        near, far = sp(a, (160.0, 88.4), 158.0), sp(a, (160.0, 88.4), 158.0)
        far["shapes"] = [("box", 126.0, 86.0, 144.0, 94.0)]          # left of the board, its leader from
        far["leaders"] = [("seg", (158.4, 90.0), (144.0, 90.0))]       # the hole's left edge
        u = (math.sin(math.radians(25)), -math.cos(math.radians(25)))      # 25 degrees off the spot's leader
        same = ("seg", (160.0 + 1.6 * u[0], 90.0 + 1.6 * u[1]), (160.0 + 6 * u[0], 90.0 + 6 * u[1]))
        other = ("seg", (160.7, 84.0), (160.7, 78.0))                         # ends on a hole at (160.7, 84.5)
        for mark, want in ((same, near), (other, far)):
            with self.subTest(mark=fmt(mark)):
                g = min(gap(mark, s) for s in near["leaders"])
                self.assertTrue(SAME_HOLE <= g < MARGIN, f"the mark is {g:.2f} mm from the near spot's leader")
                d = draft.Draft.__new__(draft.Draft)
                d.board, d.report = SimpleNamespace(edge_bbox=(X0, Y0, X1, Y1)), [].append
                d.segs = [((X0, Y0), (X1, Y0)), ((X1, Y0), (X1, Y1)), ((X1, Y1), (X0, Y1)), ((X0, Y1), (X0, Y0))]
                d.tx, d.tables_end, d.marks = draft.BORDER[2], draft.BORDER[1], [(mark, "tag", False)]
                got, why = d.free_spot("position frame sample", [near, far])
                self.assertIsNone(why)
                self.assertIs(got, want)


class NoHoles(Clear):
    def test_hole_free_board_with_a_chamfer(self):   # datum C's sample on the bottom edge
        self.clear(no_footprints(synthetic(self.tmp, "nohole", 50.8, 38.1, {"br": 2.54})))

    def test_hole_free_narrow_board(self):           # narrower than 45 mm, left-side corner callouts too
        self.clear(no_footprints(synthetic(self.tmp, "narrow", 30.48, 25.4, {k: 2.54 for k in ("tl", "tr", "br", "bl")})))

    def test_hole_free_plain_rectangle(self):
        self.clear(no_footprints(synthetic(self.tmp, "noholeplain", 30.48, 25.4, {})))


if __name__ == "__main__":
    unittest.main()
