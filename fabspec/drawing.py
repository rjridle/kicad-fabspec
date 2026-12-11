"""drawing.py -- write a PWB fabrication drawing into a KiCad 10 board's drawing layers

The toml format (DATA) is documented in FORMAT.md, next to this package: the page,
title block, style, geometry expressions, notes, the drawing items and the board
facts and helpers an expression may use.  This module holds the drafting.

What edit_text changes in the board, and nothing else (every other byte is kept,
line endings too):
- every top-level gr_*/dimension item on the three drawing layers is removed and
  regenerated: Dwgs.User = sheet 1 graphics, Cmts.User = sheet 1 notes (so the
  User_Comments Gerber carries the notes), Eco1.User = sheet 2;
- (paper ...) and (title_block ...).
Re-running it is safe: the output depends only on DATA and the board, and the uuids
are uuid5 of a fixed namespace and the item's sequence number.

Usage:
  from fabspec import drawing
  text, message = drawing.edit_text(DATA, PCB_TEXT, PCB_PATH)   # DATA = parsed toml; new board text

Outputs:
  None by itself: edit_text returns the new board text and a message (warnings, such as a
  literal note number); the caller writes the file.  edit_file(TOML, PCB) writes the board, and
  corrects in TOML the typed stack-up labels that disagree with Board Setup (only those label
  strings change; FORMAT.md, "Typed stack-up labels").  User-facing errors are raised as FabError.

Library: imported by fabspec/package.py, draft.py, preview.py, older_stackup.py, facts.py, ui.py
and the command-line shim bin/fab-drawing-edit.py
"""
import copy
import math
import os
import re
import tomllib
import uuid
from pathlib import Path

from . import FabError, facts

NS = uuid.UUID("2b7c0f61-5a1e-4c3e-9a3b-4c4d50524231")
IN = 25.4
PAPER = {"B": (431.8, 279.4), "C": (558.8, 431.8), "D": (863.6, 558.8)}
DRAWING_LAYERS = ("Dwgs.User", "Cmts.User", "Eco1.User")

# Drafting defaults. Text sizes give rendered cap heights of about 1.16 x size
# with the stroke: TXT .073 in (KSC-GP-435 minimum .06), HEAD .125, VIEW .19
# (2.5G Table D.3.2-1). THIN:THICK = 1:2 (2.5G D.2).
STYLE = {
    "TXT": 1.6, "TXT_W": 0.25,
    "HEAD": 2.8, "HEAD_W": 0.35,
    "VIEW": 4.4, "VIEW_W": 0.5,
    "THIN": 0.25, "THICK": 0.5,
    "ARROW": 2.0, "FCF_H": 5.0,
}
CH = 0.92        # KiCad stroke font: character advance / size (measured)
LINE = 1.62      # KiCad multi-line text pitch / size (measured)
TABLE_ROW_H = 5.5   # Draw.table row height
TABLE_FOOTER = 3.0  # Draw.table: the footer text sits this far under the last row
FCF_DATUM = 6.0    # Draw.fcf: an attached datum symbol's box centre is this far from the frame's edge


# ---------------------------------------------------------------- geometry
class P(tuple):
    def __new__(cls, x, y):
        return tuple.__new__(cls, (float(x), float(y)))

    x = property(lambda s: s[0])
    y = property(lambda s: s[1])

    def __add__(self, o):
        return P(self[0] + o[0], self[1] + o[1])

    def __sub__(self, o):
        return P(self[0] - o[0], self[1] - o[1])

    def __mul__(self, k):
        return P(self[0] * k, self[1] * k)


class Obj:
    def __init__(self, **kw):
        self.__dict__.update(kw)

    def __repr__(self):
        return f"Obj({self.__dict__})"


def polar(c, r, deg):
    a = math.radians(deg)
    return P(c[0] + r * math.cos(a), c[1] + r * math.sin(a))


def inch(mm, nd=3):
    s = f"{mm / IN:.{nd}f}"
    return s[1:] if s.startswith("0.") else s


# ---------------------------------------------------------------- board reading
TOKEN = re.compile(r'\(|\)|"(?:\\.|[^"\\])*"|[^\s()]+')


def parse(text):
    stack, cur = [], []
    for m in TOKEN.finditer(text):
        t = m.group()
        if t == "(":
            stack.append(cur)
            cur = []
        elif t == ")":
            done, cur = cur, stack.pop()
            cur.append(done)
        else:
            cur.append(t[1:-1].replace('\\"', '"') if t.startswith('"') else t)
    return cur[0]


def kids(node, name):
    return [c for c in node if isinstance(c, list) and c and c[0] == name]


def kid(node, name):
    k = kids(node, name)
    return k[0] if k else None


def nums(node, n=None):
    v = [float(x) for x in node[1:] if not isinstance(x, list)]
    return v if n is None else v[:n]


def on_layer(node, layer):
    lay = kid(node, "layer") or kid(node, "layers")
    return lay is not None and layer in lay[1:]


def arc_centre(s, m, e):
    (ax, ay), (bx, by), (cx, cy) = s, m, e
    d = 2 * (ax * (by - cy) + bx * (cy - ay) + cx * (ay - by))
    ux = ((ax * ax + ay * ay) * (by - cy) + (bx * bx + by * by) * (cy - ay) + (cx * cx + cy * cy) * (ay - by)) / d
    uy = ((ax * ax + ay * ay) * (cx - bx) + (bx * bx + by * by) * (ax - cx) + (cx * cx + cy * cy) * (bx - ax)) / d
    return P(ux, uy), math.hypot(ax - ux, ay - uy)


def arc_geom(s, m, e):
    """-> (centre, radius, points along the arc every 5 degrees, ends included)."""
    if math.hypot(s.x - e.x, s.y - e.y) < 1e-9:          # full circle: start = end
        c = P((s.x + m.x) / 2, (s.y + m.y) / 2)
        r = math.hypot(s.x - m.x, s.y - m.y) / 2
        return c, r, [polar(c, r, a) for a in range(0, 360, 5)]
    c, r = arc_centre(s, m, e)

    def ang(p):
        return math.atan2(p.y - c.y, p.x - c.x) % (2 * math.pi)
    a0, am, a1 = ang(s), ang(m), ang(e)
    tau = 2 * math.pi
    ccw = (am - a0) % tau < (a1 - a0) % tau             # increasing angle from s through m to e
    span = (a1 - a0) % tau if ccw else (a0 - a1) % tau
    pts = [s, m, e] + [polar(c, r, d) for d in range(0, 360, 5)
                       if ((math.radians(d) - a0) % tau if ccw else (a0 - math.radians(d)) % tau) < span]
    return c, r, pts


class Board:
    def __init__(self, text):
        root = parse(text)
        self.root = root  # the parse tree, which facts.extra reads
        setup = kid(root, "setup")
        o = kid(setup, "aux_axis_origin") if setup else None
        self.origin = P(*nums(o, 2)) if o else P(0, 0)
        self.edges = [n for n in root if isinstance(n, list) and n[0] in ("gr_line", "gr_arc", "gr_circle", "gr_rect")
                      and on_layer(n, "Edge.Cuts")]
        self.footprints = {}
        for f in kids(root, "footprint"):
            ref = next((p[2] for p in kids(f, "property") if p[1] == "Reference"), None)
            at = nums(kid(f, "at"))
            pos, rot = P(at[0], at[1]), (at[2] if len(at) > 2 else 0.0)
            pads = []
            for pd in kids(f, "pad"):
                rel = nums(kid(pd, "at"))
                a = math.radians(rot)
                dx, dy = rel[0], rel[1]
                absp = P(pos.x + dx * math.cos(a) + dy * math.sin(a), pos.y - dx * math.sin(a) + dy * math.cos(a))
                dr = kid(pd, "drill")
                drill = next((float(x) for x in dr[1:] if not isinstance(x, list) and x != "oval"), None) if dr else None
                pads.append(Obj(num=pd[1], pos=absp, size=tuple(nums(kid(pd, "size"))), drill=drill))
            self.footprints[ref] = Obj(ref=ref, pos=pos, rot=rot, pads=pads)
        self.vias = sorted((Obj(pos=P(*nums(kid(v, "at"), 2)), size=nums(kid(v, "size"))[0], drill=nums(kid(v, "drill"))[0])
                            for v in kids(root, "via")), key=lambda v: (v.pos.y, v.pos.x))
        self.gr_circles = [n for n in kids(root, "gr_circle")]
        self.zone_nodes = kids(root, "zone")
        pts = []
        self.edge_arcs = []
        for e in self.edges:
            if e[0] == "gr_arc":
                s, m_, en = (P(*nums(kid(e, k), 2)) for k in ("start", "mid", "end"))
                c, r, ap = arc_geom(s, m_, en)
                self.edge_arcs.append(Obj(c=c, r=r, start=s, mid=m_, end=en))
                pts += ap
            elif e[0] == "gr_circle":
                c, en = P(*nums(kid(e, "center"), 2)), P(*nums(kid(e, "end"), 2))
                r = math.hypot(en.x - c.x, en.y - c.y)
                pts += [c + P(-r, -r), c + P(r, r)]
            else:
                pts += [P(*nums(kid(e, "start"), 2)), P(*nums(kid(e, "end"), 2))]
        if not pts:
            raise FabError("the board has no Edge.Cuts outline")
        self.edge_bbox = (min(p.x for p in pts), min(p.y for p in pts), max(p.x for p in pts), max(p.y for p in pts))
        b = self.edge_bbox
        self.centre = P((b[0] + b[2]) / 2, (b[1] + b[3]) / 2)

    def fp(self, ref):
        if ref not in self.footprints:
            raise FabError(f"no footprint {ref!r} on the board")
        return self.footprints[ref]

    def circles(self, layer):
        out = []
        for n in self.gr_circles:
            if on_layer(n, layer):
                c, en = P(*nums(kid(n, "center"), 2)), P(*nums(kid(n, "end"), 2))
                st = kid(n, "stroke")
                w = nums(kid(st, "width"))[0] if st and kid(st, "width") else 0.0
                out.append(Obj(c=c, r=math.hypot(en.x - c.x, en.y - c.y), w=w))
        return sorted(out, key=lambda o: o.r)

    def zones(self, net):
        out = []
        for z in self.zone_nodes:
            nn = kid(z, "net")
            if not nn or nn[1] != net:
                continue
            poly = kid(z, "polygon")
            pts = []
            for q in kid(poly, "pts")[1:]:
                if q[0] == "xy":
                    pts.append(P(*nums(q, 2)))
                elif q[0] == "arc":
                    pts += arc_geom(*(P(*nums(kid(q, k), 2)) for k in ("start", "mid", "end")))[2]
            bb = (min(p.x for p in pts), min(p.y for p in pts), max(p.x for p in pts), max(p.y for p in pts))
            nm = kid(z, "name")
            out.append(Obj(name=nm[1] if nm else "", layer=(kid(z, "layer") or ["", ""])[1], pts=pts, bbox=bb,
                           c=P((bb[0] + bb[2]) / 2, (bb[1] + bb[3]) / 2), r=(bb[2] - bb[0]) / 2))
        return out


def overhang(root, bbox, layers):
    """-> the parts of footprint graphics, pads and visible footprint text on `layers` that lie outside
    `bbox` (the board's outline box), such as a connector's silk that overhangs the edge: shapes
    ("seg", a, b) and ("box", x0, y0, x1, y1) in board mm. Arcs, circles, pads and text count as their
    boxes (text: CH x size per character, 1.2 x size high)."""
    out = []
    for fp in kids(root, "footprint"):
        at = _num(kid(fp, "at"))
        a = math.radians(at[2] if len(at) > 2 else 0.0)

        def to(q):                                       # footprint-local -> board, as Board's pads
            return (at[0] + q[0] * math.cos(a) + q[1] * math.sin(a), at[1] - q[0] * math.sin(a) + q[1] * math.cos(a))

        def bx(pts):
            return ("box", min(p[0] for p in pts), min(p[1] for p in pts), max(p[0] for p in pts), max(p[1] for p in pts))
        shapes = []
        for n in fp[1:]:
            if not isinstance(n, list):
                continue
            k = n[0]
            if k == "pad":
                lys = kid(n, "layers") or []
                if not any(ly in layers or (ly == "*.Cu" and "F.Cu" in layers) for ly in lys[1:]):
                    continue
                pa = _num(kid(n, "at"))
                w, h = _num(kid(n, "size"))[:2]
                rot = (pa[2] if len(pa) > 2 else 0.0) % 180
                hw, hh = (h / 2, w / 2) if abs(rot - 90) < 1e-6 else (w / 2, h / 2) if rot < 1e-6 else (max(w, h) / 2,) * 2
                c = to(pa)
                shapes.append(("box", c[0] - hw, c[1] - hh, c[0] + hw, c[1] + hh))
                continue
            if not any(on_layer(n, ly) for ly in layers):
                continue
            if k == "fp_line":
                shapes.append(("seg", to(_num(kid(n, "start"), 2)), to(_num(kid(n, "end"), 2))))
            elif k in ("fp_rect", "fp_poly"):
                pts = ([to(q) for q in [_num(kid(n, "start"), 2), (_num(kid(n, "end"), 2)[0], _num(kid(n, "start"), 2)[1]),
                                         _num(kid(n, "end"), 2), (_num(kid(n, "start"), 2)[0], _num(kid(n, "end"), 2)[1])]]
                       if k == "fp_rect" else [to(_num(q, 2)) for q in kid(n, "pts")[1:] if q[0] == "xy"])
                shapes += [("seg", p, q) for p, q in zip(pts, pts[1:] + pts[:1])]
            elif k == "fp_arc":
                shapes.append(bx([to(q) for q in arc_geom(*(P(*_num(kid(n, j), 2)) for j in ("start", "mid", "end")))[2]]))
            elif k == "fp_circle":
                c, e = _num(kid(n, "center"), 2), _num(kid(n, "end"), 2)
                r, c = math.hypot(e[0] - c[0], e[1] - c[1]), to(c)
                shapes.append(("box", c[0] - r, c[1] - r, c[0] + r, c[1] + r))
            elif k in ("fp_text", "property"):
                s = n[2] if len(n) > 2 and isinstance(n[2], str) else ""
                hide = kid(n, "hide")
                if not s or "hide" in n or (hide and hide[1:2] != ["no"]):
                    continue
                ef = kid(n, "effects")
                if ef and ("hide" in ef or kid(ef, "hide") and kid(ef, "hide")[1:2] != ["no"]):
                    continue
                font = kid(ef, "font") if ef else None
                size = _num(kid(font, "size"))[0] if font and kid(font, "size") else 1.0
                ta = _num(kid(n, "at"))
                w, h = len(s) * CH * size / 2, 0.6 * size
                if abs((ta[2] if len(ta) > 2 else 0.0) % 180 - 90) < 1e-6:
                    w, h = h, w
                c = to(ta)
                shapes.append(("box", c[0] - w, c[1] - h, c[0] + w, c[1] + h))
        for s in shapes:
            out += _outside(s, bbox)
    return out


def _num(node, n=None):
    """nums, skipping word tokens (a footprint property's `(at x y unlocked)`)."""
    v = [float(x) for x in node[1:] if isinstance(x, str) and re.fullmatch(r"[-+]?[\d.]+(?:[eE][-+]?\d+)?", x)]
    return v if n is None else v[:n]


def _outside(s, bb):
    """-> the parts of shape `s` outside box `bb` (a segment clipped, a box cut into strips)."""
    x0, y0, x1, y1 = bb
    if s[0] == "box":
        a0, b0, a1, b1 = s[1:]
        if a0 >= x0 and b0 >= y0 and a1 <= x1 and b1 <= y1:
            return []
        if a1 <= x0 or a0 >= x1 or b1 <= y0 or b0 >= y1:
            return [s]
        strips = [("box", a0, b0, a1, y0), ("box", a0, y1, a1, b1), ("box", a0, b0, x0, b1), ("box", x1, b0, a1, b1)]
        return [t for t in strips if t[3] > t[1] and t[4] > t[2]]
    (ax, ay), (bx_, by) = s[1], s[2]
    dx, dy = bx_ - ax, by - ay
    t0, t1 = 0.0, 1.0
    for p, q in ((-dx, ax - x0), (dx, x1 - ax), (-dy, ay - y0), (dy, y1 - ay)):
        if abs(p) < 1e-12:
            if q < 0:
                return [s]                                 # parallel to and outside an edge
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


# ---------------------------------------------------------------- output primitives
class Out:
    def __init__(self, page_w, style, mirror2=True):
        self.items, self.n, self.W = [], 0, page_w
        self.S = style
        self.mirror2 = mirror2

    def key(self, k):
        self.n += 1
        return str(uuid.uuid5(NS, f"{k}:{self.n}"))

    def X(self, sheet, u):
        return self.W - u if sheet == 2 and self.mirror2 else u


def f(v):
    return f"{v:.4f}".rstrip("0").rstrip(".")


def layer_of(sheet, notes=False):
    return "Eco1.User" if sheet == 2 else ("Cmts.User" if notes else "Dwgs.User")


class Draw:
    """Drawing primitives. sheet 1 -> Dwgs.User (Cmts.User for notes), 2 -> Eco1.User (mirrored unless
    sheet2_view = "primary")."""

    def __init__(self, out):
        self.o, self.S = out, out.S

    def line(self, sh, a, b, w=None, dash=False, notes=False):
        o, w = self.o, self.S["THIN"] if w is None else w
        o.items.append(
            f'\t(gr_line\n\t\t(start {f(o.X(sh, a[0]))} {f(a[1])})\n\t\t(end {f(o.X(sh, b[0]))} {f(b[1])})\n'
            f'\t\t(stroke\n\t\t\t(width {w})\n\t\t\t(type {"dash" if dash else "solid"})\n\t\t)\n'
            f'\t\t(layer "{layer_of(sh, notes)}")\n\t\t(uuid "{o.key("l")}")\n\t)\n')

    def rect(self, sh, a, b, w=None, fill="no"):
        o, w = self.o, self.S["THIN"] if w is None else w
        o.items.append(
            f'\t(gr_rect\n\t\t(start {f(o.X(sh, a[0]))} {f(a[1])})\n\t\t(end {f(o.X(sh, b[0]))} {f(b[1])})\n'
            f'\t\t(stroke\n\t\t\t(width {w})\n\t\t\t(type solid)\n\t\t)\n\t\t(fill {fill})\n'
            f'\t\t(layer "{layer_of(sh)}")\n\t\t(uuid "{o.key("r")}")\n\t)\n')

    def circle(self, sh, c, r, w=None, dash=False, fill="no"):
        o, w = self.o, self.S["THIN"] if w is None else w
        o.items.append(
            f'\t(gr_circle\n\t\t(center {f(o.X(sh, c[0]))} {f(c[1])})\n\t\t(end {f(o.X(sh, c[0]) + r)} {f(c[1])})\n'
            f'\t\t(stroke\n\t\t\t(width {w})\n\t\t\t(type {"dash" if dash else "solid"})\n\t\t)\n\t\t(fill {fill})\n'
            f'\t\t(layer "{layer_of(sh)}")\n\t\t(uuid "{o.key("c")}")\n\t)\n')

    def arc(self, sh, s, m, e, w=None):
        o, w = self.o, self.S["THIN"] if w is None else w
        o.items.append(
            f'\t(gr_arc\n\t\t(start {f(o.X(sh, s[0]))} {f(s[1])})\n\t\t(mid {f(o.X(sh, m[0]))} {f(m[1])})\n'
            f'\t\t(end {f(o.X(sh, e[0]))} {f(e[1])})\n\t\t(stroke\n\t\t\t(width {w})\n\t\t\t(type solid)\n\t\t)\n'
            f'\t\t(layer "{layer_of(sh)}")\n\t\t(uuid "{o.key("a")}")\n\t)\n')

    def poly(self, sh, pts, w=0.1):
        o = self.o
        p = " ".join(f"(xy {f(o.X(sh, u))} {f(v)})" for u, v in pts)
        o.items.append(
            f'\t(gr_poly\n\t\t(pts\n\t\t\t{p}\n\t\t)\n\t\t(stroke\n\t\t\t(width {w})\n\t\t\t(type solid)\n\t\t)\n'
            f'\t\t(fill yes)\n\t\t(layer "{layer_of(sh)}")\n\t\t(uuid "{o.key("p")}")\n\t)\n')

    def text(self, sh, s, at, size=None, w=None, just="", rot=0, notes=False):
        o = self.o
        size = self.S["TXT"] if size is None else size
        w = self.S["TXT_W"] if w is None else w
        parts = just.split()
        if sh == 2 and o.mirror2:
            parts = parts + ["mirror"]      # KiCad mirrors the justification itself
            rot = -rot
        j = f"\n\t\t\t(justify {' '.join(parts)})" if parts else ""
        s = s.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n")
        o.items.append(
            f'\t(gr_text "{s}"\n\t\t(at {f(o.X(sh, at[0]))} {f(at[1])} {f(rot % 360) if rot else 0})\n'
            f'\t\t(layer "{layer_of(sh, notes)}")\n\t\t(uuid "{o.key("t")}")\n\t\t(effects\n\t\t\t(font\n'
            f'\t\t\t\t(size {size} {size})\n\t\t\t\t(thickness {w})\n\t\t\t){j}\n\t\t)\n\t)\n')

    def width(self, s, size=None):
        return len(s) * CH * (self.S["TXT"] if size is None else size)

    def arrowhead(self, sh, tip, frm, L=None):
        L = self.S["ARROW"] if L is None else L
        dx, dy = tip[0] - frm[0], tip[1] - frm[1]
        d = math.hypot(dx, dy)
        ux, uy = dx / d, dy / d
        bx, by = tip[0] - ux * L, tip[1] - uy * L
        hw = L * math.tan(math.radians(12))
        self.poly(sh, [tip, (bx - uy * hw, by + ux * hw), (bx + uy * hw, by - ux * hw)])

    def leader(self, sh, tip, knee, end=None, arrow=True):
        self.line(sh, tip, knee)
        if end:
            self.line(sh, knee, end)
        if arrow:
            self.arrowhead(sh, tip, knee)

    def callout(self, sh, tip, knee, lines, side="right"):
        d = 3.0 if side == "right" else -3.0
        end = (knee[0] + d, knee[1])
        self.leader(sh, tip, knee, end)
        for i, s in enumerate(lines):
            self.text(sh, s, (end[0] + d / 3, knee[1] + i * LINE * self.S["TXT"]),
                      just="left" if side == "right" else "right")

    def fcf_width(self, tol, ndatums, dia=True):
        return 7.0 + max(self.width(("Ø" if dia else "") + tol) + 3.0, 10.0) + 5.5 * ndatums

    def fcf(self, sh, at, symbol, tol, datums=(), dia=None, datum=None, datum_side="below"):
        """Feature control frame, top left at `at`. `datum`: the letter of a datum feature symbol attached
        to the frame (ASME Y14.5 (datum feature symbol attached to a feature control frame)):
        its triangle on the frame's bottom (or, with `datum_side` "above", top) edge under the first cell, its
        box FCF_DATUM mm from that edge. `dia` (default: true for a position frame, false for a profile frame)
        puts Ø before the tolerance."""
        u, v = at
        if dia is None:
            dia = symbol == "position"
        H = self.S["FCF_H"]
        if datum:
            y = v + H if datum_side == "below" else v
            self.datum(sh, datum, (u + 3.5, y + (FCF_DATUM if datum_side == "below" else -FCF_DATUM)), (u + 3.5, y), "h")
        cells = [7.0, max(self.width(("Ø" if dia else "") + tol) + 3.0, 10.0)] + [5.5] * len(datums)
        x = u
        for i, cw in enumerate(cells):
            self.rect(sh, (x, v), (x + cw, v + H))
            cx, cy = x + cw / 2, v + H / 2
            if i == 0:
                if symbol == "position":
                    self.circle(sh, (cx, cy), 1.3)
                    self.line(sh, (cx - 2.2, cy), (cx + 2.2, cy))
                    self.line(sh, (cx, cy - 2.2), (cx, cy + 2.2))
                elif symbol == "profile":      # profile of a surface: closed semicircle
                    r = 1.8
                    self.arc(sh, (cx - r, cy + 0.9), (cx, cy + 0.9 - r), (cx + r, cy + 0.9))
                    self.line(sh, (cx - r, cy + 0.9), (cx + r, cy + 0.9))
                else:
                    raise FabError(f"unknown fcf symbol {symbol!r}")
            elif i == 1:
                self.text(sh, ("Ø" if dia else "") + tol, (cx, cy))
            else:
                self.text(sh, datums[i - 2], (cx, cy))
            x += cw

    def datum(self, sh, letter, box_c, tip, base="h"):
        """Datum feature symbol: box centred at box_c, leg to a filled triangle whose
        base sits on the feature at tip (base along x for 'h', along y for 'v'). The leg runs from the
        triangle's apex to the middle of the box side facing it (issue 76)."""
        s = 5.0
        u, v = box_c
        self.rect(sh, (u - s / 2, v - s / 2), (u + s / 2, v + s / 2))
        self.text(sh, letter, (u, v))
        tx, ty = tip
        h, b = 2.2, 1.4
        if base == "h":
            apex = (tx, ty - h if v < ty else ty + h)
            self.poly(sh, [(tx - b, ty), (tx + b, ty), apex])
        else:
            apex = (tx - h if u < tx else tx + h, ty)
            self.poly(sh, [(tx, ty - b), (tx, ty + b), apex])
        dx, dy = apex[0] - u, apex[1] - v
        self.line(sh, apex, (u + math.copysign(s / 2, dx), v) if abs(dx) > abs(dy) else (u, v + math.copysign(s / 2, dy)))

    def tag(self, sh, letter, c):
        self.circle(sh, c, 2.4)
        self.text(sh, letter, c)

    def vdim(self, sh, x_feat, y0, y1, x_line, label, ext_from=None, label_dx=0.0, label_dy=0.0):
        sgn = 1 if x_line > x_feat else -1
        xs = ext_from if ext_from is not None else x_feat + sgn * 0.8
        for y in (y0, y1):
            self.line(sh, (xs, y), (x_line + sgn * 1.2, y))
        self.line(sh, (x_line, y0), (x_line, y1))
        self.arrowhead(sh, (x_line, y0), (x_line, y0 + (1 if y1 > y0 else -1)))
        self.arrowhead(sh, (x_line, y1), (x_line, y1 - (1 if y1 > y0 else -1)))
        if label:
            self.text(sh, label, (x_line - 1.6 + label_dx, (y0 + y1) / 2 + label_dy), rot=90)

    def hdim(self, sh, x0, x1, y_feat, y_line, label, label_dx=0.0, label_dy=0.0):
        sgn = 1 if y_line > y_feat else -1
        for x in (x0, x1):
            self.line(sh, (x, y_feat + sgn * 0.8), (x, y_line + sgn * 1.2))
        self.line(sh, (x0, y_line), (x1, y_line))
        self.arrowhead(sh, (x0, y_line), (x0 + 1, y_line))
        self.arrowhead(sh, (x1, y_line), (x1 - 1, y_line))
        if label:
            self.text(sh, label, ((x0 + x1) / 2 + label_dx, y_line - 1.8 + label_dy))

    def table(self, sh, at, title, cols, rows, footer=""):
        x0, y0 = at
        rh, n = TABLE_ROW_H, len(rows) + 1
        total = sum(w for _, w in cols)
        self.text(sh, title, (x0 + total / 2, y0 - 3.5), self.S["HEAD"], self.S["HEAD_W"])
        self.rect(sh, (x0, y0), (x0 + total, y0 + rh * n))
        for i in range(1, n):
            self.line(sh, (x0, y0 + rh * i), (x0 + total, y0 + rh * i))
        x = x0
        for ci, (h, cw) in enumerate(cols):
            if ci:
                self.line(sh, (x, y0), (x, y0 + rh * n))
            self.text(sh, h, (x + cw / 2, y0 + rh / 2))
            for ri, r in enumerate(rows):
                self.text(sh, r[ci], (x + cw / 2, y0 + rh * (ri + 1.5)))
            x += cw
        if footer:
            self.text(sh, footer, (x0, y0 + rh * n + TABLE_FOOTER), just="left")

    def stackup(self, sh, at, title, w, layers, legend=None, thickness=None, datum=None, legend_primary=None):
        """Stack-up section, NOT TO SCALE. at = top left of the layer boxes."""
        x0, y0 = at
        pitch = LINE * self.S["TXT"]
        n_up = len(legend_primary["labels"]) if legend_primary else 0
        self.text(sh, title, (x0 + 40.0, y0 - 7.0 - n_up * pitch), self.S["HEAD"], self.S["HEAD_W"])
        y, lab_y, tops = y0, y0 - 1.0, []
        if legend_primary:   # legend ink over the primary side: the labels sit above the first layer's
            self.rect(sh, (x0 + 6.0, y0 - 2.0), (x0 + 16.0, y0), fill="solid")
            ly_ = y0 - 1.0 - (n_up - 1) * pitch
            self.line(sh, (x0 + 11.0, y0 - 1.0), (x0 + w + 6.0, ly_))
            self.line(sh, (x0 + w + 6.0, ly_), (x0 + w + 9.0, ly_))
            for i, t in enumerate(legend_primary["labels"]):
                self.text(sh, t, (x0 + w + 10.0, ly_ + i * pitch), just="left")
            lab_y = ly_ + n_up * pitch + 1.5
        for ly in layers:
            h, fill, labs = ly["h"], ly["fill"], ly["labels"]
            tops.append(y)
            if fill == "hatch":       # 45° section lining, thin
                self.rect(sh, (x0, y), (x0 + w, y + h))
                for k in range(-int(h), int(w), 3):
                    xa, ya = x0 + max(k, 0), y + (max(k, 0) - k)
                    xb = min(x0 + k + h, x0 + w)
                    yb = y + (xb - x0 - k)
                    if xb > xa:
                        self.line(sh, (xa, ya), (xb, yb), 0.18)
            else:
                self.rect(sh, (x0, y), (x0 + w, y + h), fill=fill)
            cy = y + h / 2
            ly_ = max(cy, lab_y)
            self.circle(sh, (x0 + w - 3.0, cy), 0.6, fill="yes")
            self.line(sh, (x0 + w - 3.0, cy), (x0 + w + 6.0, ly_))
            self.line(sh, (x0 + w + 6.0, ly_), (x0 + w + 9.0, ly_))
            for i, t in enumerate(labs):
                self.text(sh, t, (x0 + w + 10.0, ly_ + i * pitch), just="left")
            lab_y = ly_ + len(labs) * pitch + 1.5
            y += h
        tops.append(y)
        if legend:           # legend ink under the secondary side
            self.rect(sh, (x0 + 6.0, y), (x0 + 16.0, y + 2.0), fill="solid")
            ly_ = max(y + 1.0, lab_y)
            self.line(sh, (x0 + 11.0, y + 1.0), (x0 + w + 6.0, ly_))
            self.line(sh, (x0 + w + 6.0, ly_), (x0 + w + 9.0, ly_))
            for i, t in enumerate(legend["labels"]):
                self.text(sh, t, (x0 + w + 10.0, ly_ + i * pitch), just="left")
        xd = x0 - 7.0
        if thickness:
            yt, yb = tops[thickness["from"]], tops[thickness["to"]]
            for yy in (yt, yb):
                self.line(sh, (x0 - 0.8, yy), (xd - 1.2, yy))
            self.line(sh, (xd, yt), (xd, yb))
            self.arrowhead(sh, (xd, yt), (xd, yt + 1))
            self.arrowhead(sh, (xd, yb), (xd, yb - 1))
            self.text(sh, thickness["label"], (xd - 1.8, (yt + yb) / 2), rot=90)
        if datum:             # datum on a layer surface, on an extension line to the left
            ya = tops[datum["at"]]
            self.line(sh, (x0 - 0.8, ya), (xd - 14.0, ya))
            self.datum(sh, datum["letter"], (xd - 11.0, ya - 7.5), (xd - 11.0, ya), "h")
            if datum.get("label"):
                self.text(sh, datum["label"], (xd - 11.0, ya - 12.5))

    def outline(self, sh, edges):
        """Board outline at THICK width, copied from Edge.Cuts."""
        T = self.S["THICK"]
        for e in edges:      # board coordinates -> the sheet's reading frame (mirrored on sheet 2)
            g = {k: P(*nums(kid(e, k), 2)) for k in ("start", "mid", "end", "center") if kid(e, k)}
            g = {k: P(self.o.X(sh, v.x), v.y) for k, v in g.items()}
            if e[0] == "gr_line":
                self.line(sh, g["start"], g["end"], T)
            elif e[0] == "gr_arc":
                self.arc(sh, g["start"], g["mid"], g["end"], T)
            elif e[0] == "gr_circle":
                self.circle(sh, g["center"], math.hypot(g["end"].x - g["center"].x, g["end"].y - g["center"].y), T)
            else:
                self.rect(sh, g["start"], g["end"], T)


# ---------------------------------------------------------------- notes
def wrap_notes(text, width_mm, size):
    """-> [(label, [lines])], hanging indent per level."""
    cpl = int(width_mm / (CH * size))
    out = []
    for raw in text.strip("\n").split("\n"):
        if not raw.strip():
            continue
        label, body = raw.split("|", 1)
        depth = 0 if re.fullmatch(r"\d+\.", label) else (5 if re.fullmatch(r"[a-z]\.", label) else label.count("."))
        ind = {0: 0, 2: 4, 3: 9, 4: 15, 5: 26}.get(depth, 4 * depth)
        head = label.rjust(3) + " " if depth == 0 else " " * ind + label + " "
        hang = len(head)
        lines, cur = [], head
        for wd in body.split():
            if len(cur) + len(wd) + (0 if cur.endswith(" ") else 1) > cpl and cur.strip() != label:
                lines.append(cur.rstrip())
                cur = " " * hang + wd
            else:
                cur += ("" if cur.endswith(" ") else " ") + wd
        lines.append(cur.rstrip())
        out.append((label, lines))
    return out


def flat_lines(wrapped):
    flat = []
    for lab, ls in wrapped:
        if re.fullmatch(r"\d+\.", lab) and flat:
            flat.append("")
        flat.extend(ls)
    return flat


class Notes:
    """Splits the notes between sheet 1 and sheet 2 once, on first use."""

    def __init__(self, cfg, style, two_sheets):
        self.cfg, self.S, self.two = cfg, style, two_sheets
        self.col1 = self.col1b = self.col2 = None

    def lines(self, sheet):
        if self.col1 is None:
            self._split()
        return self.col1 if sheet == 1 else self.col2

    def _split(self):
        size, pitch = self.S["TXT"], LINE * self.S["TXT"]
        c1 = self.cfg["sheet1"]
        flat = flat_lines(wrap_notes(self.cfg["text"], c1["width"], size))
        cap = int((c1["bottom"] - c1["at"][1]) / pitch)
        self.col1b = []
        if len(flat) <= cap:
            self.col1, self.col2 = flat, []
            return
        if "sheet1b" in self.cfg:
            more = self.cfg["sheet1b"]
            more = more if isinstance(more, list) else [more]
            cols = self.fill([c1] + more, size, pitch)
            self.col1, self.col1b, self.col2 = cols[0], list(zip(more, cols[1:])), []
            return
        if not self.two or "sheet2" not in self.cfg:
            raise FabError(f"notes need {len(flat)} lines, sheet 1 holds {cap}: add [notes.sheet2] or [notes.sheet1b]")
        brk = max(i for i in range(cap - 2) if flat[i] == "")     # break between general notes
        self.col1 = flat[:brk] + ["", "    (NOTES CONTINUED ON SHEET 2)"]
        self.col2 = self.rest(flat, brk, c1["width"])      # sheet 2's column is as wide as sheet 1's

    def fill(self, cols, size, pitch):
        """The notes into the sheet-1 columns, in order. A general note goes whole into the space
        left in a column; if it doesn't fit there it moves whole to the next column, unless it
        wouldn't fit there either: then it is split between its entries."""
        notes = []
        for raw in self.cfg["text"].strip("\n").split("\n"):
            if raw.strip():
                if re.fullmatch(r"\d+\.", raw.split("|", 1)[0]) or not notes:
                    notes.append([])
                notes[-1].append(raw)
        caps = [int((c["bottom"] - c["at"][1]) / pitch) for c in cols]
        wrap = lambda raws, k: [ln for _, ls in wrap_notes("\n".join(raws), cols[k]["width"], size) for ln in ls]
        out, k = [[] for _ in cols], 0
        for note in notes:
            while note:
                if k == len(cols):
                    raise FabError("notes don't fit the sheet-1 columns (sheet1, sheet1b)")
                sep = [""] if out[k] else []
                if len(out[k]) + len(sep) + len(wrap(note, k)) <= caps[k]:
                    out[k] += sep + wrap(note, k)
                    break
                if out[k] and k + 1 < len(cols) and len(wrap(note, k + 1)) <= caps[k + 1]:
                    k += 1
                    continue
                n = 0
                while n < len(note) and len(out[k]) + len(sep) + len(wrap(note[:n + 1], k)) <= caps[k]:
                    n += 1
                if n:
                    out[k] += sep + wrap(note[:n], k)
                    note = note[n:]
                k += 1
        return out

    def rest(self, flat, brk, width):
        """The notes after flat[:brk], rewrapped to `width`, from the next general note on."""
        last = max(int(m.group(1)) for ln in flat[:brk] if (m := re.match(r"\s{0,2}(\d+)\. ", ln)))
        flat2 = flat_lines(wrap_notes(self.cfg["text"], width, self.S["TXT"]))
        start = next(i for i, ln in enumerate(flat2) if re.match(r"\s{0,2}%d\. " % (last + 1), ln))
        return flat2[start:]


# ---------------------------------------------------------------- data evaluation
class NoteRefusal(FabError):
    """A cited note that is not printed.  `body` is the message from "cites" on, so the caller that knows the
    item can name it as the subject; `text` is the item text that cited the note, when known."""

    def __init__(self, body, subject=""):
        super().__init__(subject + body)
        self.body, self.text = body, None


# What to change first when several changes would each make a cited note print (lower is preferred): a note
# unticked by hand is the likeliest to be a slip and costs a click; a drawing element is one switch that
# also brings its paired notes; a condition means changing a setting that other notes follow.
_FIX_ORDER = {"hand": 0, "preset": 1, "choice": 1, "default": 1, "element": 2, "when": 3, "inline": 4}


class NoteNumbers(dict):
    """`note` in an expression: note id -> printed number.  `note['a', 'b']` gives the number of the
    first of those notes that is printed.  A note that is not printed (switched off, or off with the
    drawing element it belongs to) says so, instead of a bare KeyError.  `why(id)` gives the
    `spec.Blocker`s that must all go before a note prints, and `title(id)` the note's Notes-page title;
    the refusal then names the fewest changes that make one of the cited notes print."""

    def __init__(self, numbers=(), why=None, title=None):
        super().__init__(numbers)
        self.why = why or (lambda nid: [])
        self.title = title or (lambda nid: nid)

    def __missing__(self, nid):
        if isinstance(nid, tuple):
            for one in nid:
                if one in self:
                    return self[one]
            raise NoteRefusal(self.refusal(nid))
        raise NoteRefusal(self.refusal((nid,)))

    def refusal(self, ids):
        """-> the message, from "cites" on, for the cited `ids` none of which prints: for each its blockers,
        then the fewest changes that make one of them print (ties: `_FIX_ORDER`, then the cited order)."""
        one = len(ids) == 1
        head = (f"cites {'the note' if one else 'the notes'} " + " or ".join(f'"{self.title(i)}"' for i in ids)
                + f", {'which is not printed' if one else 'none of which is printed'}")
        plans = [p for p in map(self.why, ids) if p]
        if not plans:                           # without [spec], or nothing found: say what can be said
            return (head + " (it is switched off, perhaps with the drawing element it belongs to): switch it on, "
                    "or take the citation out of this item")
        best = min(plans, key=lambda p: (len(p), [_FIX_ORDER.get(b.kind, 9) for b in p]))
        if len(best) == 1:
            b = best[0]
            return f"{head}: {b.problem}. {b.fix[0].upper() + b.fix[1:]}, or take the citation out of this item"
        return (f"{head}: " + "; ".join(f"{b.problem} ({b.fix})" for b in best)
                + ". Make each of those changes, or take the citation out of this item")


class Data:
    def __init__(self, board, d, page, draw, note=None, words=None):
        self.ns = {
            "P": P, "polar": polar, "inch": inch, "IN": IN, "math": math,
            "m": lambda p: P(page[0] - p[0], p[1]) if draw.o.mirror2 else P(p[0], p[1]),
            "PAGE_W": page[0], "PAGE_H": page[1], "PITCH": LINE * draw.S["TXT"],
            "TXT": draw.S["TXT"], "HEAD": draw.S["HEAD"], "VIEW": draw.S["VIEW"],
            "width": draw.width, "fcf_width": draw.fcf_width,
            "origin": board.origin, "centre": board.centre, "edge_bbox": board.edge_bbox,
            "edge_arcs": board.edge_arcs, "fp": board.fp, "vias": board.vias,
            "circles": board.circles, "zones": board.zones,
        }
        if note is not None:                         # with [spec]: note id -> printed number
            self.ns["note"] = note if isinstance(note, NoteNumbers) else NoteNumbers(note)
        self.ns["table_bottom"] = lambda group, sheet=1: self.table_bottom(d, group, sheet)
        for k, v in {**facts.extra(board), **(words or {})}.items():   # names the board facts add (never replace one)
            self.ns.setdefault(k, v)
        if "checks" in d.get("geometry", {}):     # TOML puts a key after [geometry] inside it
            raise FabError("`checks` is under [geometry], where it never runs: "
                           "move it to the top level, before the first table")
        for k, v in d.get("geometry", {}).items():
            self.ns[k] = self.ev(v, k)

    def table_bottom(self, d, group, sheet=1):
        """y (mm) of the bottom of the first table of `group` on `sheet`: its last row, plus the footer's
        line when it has a footer.  The table's `at` may use geometry names defined before the caller's."""
        for it in d.get(f"sheet{sheet}", []):
            if it.get("type") == "table" and it.get("group") == group:
                y = self.pt(it["at"]).y + TABLE_ROW_H * (len(it["rows"]) + 1)
                return y + TABLE_FOOTER if it.get("footer") else y
        raise FabError(f"table_bottom: sheet {sheet} has no table with group {group!r}")

    def ev(self, v, what="value"):
        if isinstance(v, str):
            try:
                return eval(v, self.ns)   # as globals, so comprehensions see the names too
            except NoteRefusal as e:
                raise NoteRefusal(e.body, f"{what}: {v!r}: ")
            except Exception as e:
                raise FabError(f"{what}: {v!r}: {e}")
        return v

    def num(self, v):
        return float(self.ev(v))

    def pt(self, v):
        if isinstance(v, list):
            return P(self.num(v[0]), self.num(v[1]))
        r = self.ev(v)
        return P(r[0], r[1])

    def fmt(self, s):
        try:
            return self.ev("f" + repr(s), "text")
        except NoteRefusal as e:
            e.text = s                 # the caller that knows the item finds the cell by it
            raise


def size_of(draw, v):
    if isinstance(v, str):
        return draw.S[v.upper()], draw.S[v.upper() + "_W"]
    return float(v), max(0.15, round(float(v) * 0.15, 2))


class ItemRefusal(FabError):
    """A drawing item with a field that cannot be drawn.  `body` says which field and why, so the caller that
    knows the item can name it as the subject (as for NoteRefusal)."""

    def __init__(self, body):
        super().__init__(body)
        self.body = body


def check_fcf(it):
    """Refuse an `fcf` item whose fields cannot be drawn: ItemRefusal naming the field."""
    for k in ("at", "symbol", "tol"):
        if k not in it:
            raise ItemRefusal(f'has no `{k}` (FORMAT.md, "fcf")')
    ds, d = it.get("datums", []), it.get("datum")
    if not isinstance(ds, list) or len(ds) > 3 or not all(isinstance(x, str) for x in ds):
        raise ItemRefusal(f"has `datums` = {ds!r}: a list of at most 3 letters, such as [\"A\", \"B\"]")
    if d is not None and not isinstance(d, str):
        raise ItemRefusal(f"has `datum` = {d!r}: a letter, such as \"B\"")
    if it.get("datum_side", "below") not in ("below", "above"):
        raise ItemRefusal(f"has `datum_side` = {it['datum_side']!r}: \"below\" or \"above\"")
    if "dia" in it and not isinstance(it["dia"], bool):
        raise ItemRefusal(f"has `dia` = {it['dia']!r}: true or false (no quotes)")
    if d is not None and d in ds:
        raise ItemRefusal(f"has `datum` = {d!r}, which is also one of its `datums`: a datum feature does not "
                          "reference itself")


def render_item(draw, data, notes, sh, it):
    t = it["type"]
    E, N, Pt, F = data.ev, data.num, data.pt, data.fmt
    if t == "text":
        size, w = size_of(draw, it.get("size", "txt"))
        draw.text(sh, F(it["s"]), Pt(it["at"]), size, w, it.get("just", ""), N(it.get("rot", 0)))
    elif t == "line":
        draw.line(sh, Pt(it["a"]), Pt(it["b"]), it.get("width"), it.get("dash", False))
    elif t == "circle":
        draw.circle(sh, Pt(it["c"]), N(it["r"]), it.get("width"), it.get("dash", False))
    elif t == "leader":
        draw.leader(sh, Pt(it["tip"]), Pt(it["knee"]), Pt(it["end"]) if "end" in it else None, it.get("arrow", True))
    elif t == "callout":
        lines = it["text"] if isinstance(it["text"], list) else [it["text"]]
        draw.callout(sh, Pt(it["tip"]), Pt(it["knee"]), [F(s) for s in lines], it.get("side", "right"))
    elif t == "tag":
        draw.tag(sh, F(it["text"]), Pt(it["at"]))
    elif t == "fcf":
        check_fcf(it)
        draw.fcf(sh, Pt(it["at"]), it["symbol"], F(it["tol"]), [F(d) for d in it.get("datums", [])], it.get("dia"),
                 it.get("datum"), it.get("datum_side", "below"))
    elif t == "datum":
        draw.datum(sh, it["letter"], Pt(it["box"]), Pt(it["tip"]), it.get("base", "h"))
    elif t == "vdim":
        draw.vdim(sh, N(it["x_feat"]), N(it["y0"]), N(it["y1"]), N(it["x_line"]), F(it["label"]),
                  N(it["ext_from"]) if "ext_from" in it else None,
                  N(it.get("label_dx", 0)), N(it.get("label_dy", 0)))
    elif t == "hdim":
        draw.hdim(sh, N(it["x0"]), N(it["x1"]), N(it["y_feat"]), N(it["y_line"]), F(it["label"]),
                  N(it.get("label_dx", 0)), N(it.get("label_dy", 0)))
    elif t == "table":
        draw.table(sh, Pt(it["at"]), F(it["title"]), [(F(h), float(w)) for h, w in it["cols"]],
                   [[F(c) for c in r] for r in it["rows"]], F(it.get("footer", "")))
    elif t == "stackup":
        legend, thick, datum = it.get("legend"), it.get("thickness"), it.get("datum")
        legend_up = it.get("legend_primary")
        draw.stackup(sh, Pt(it["at"]), F(it["title"]), float(it.get("width", 24.0)),
                     [dict(ly, labels=[F(x) for x in ly["labels"]]) for ly in it["layers"]],   # every label through F
                     dict(legend, labels=[F(x) for x in legend["labels"]]) if legend else None,
                     dict(thick, label=F(thick["label"])) if thick else None,
                     dict(datum, label=F(datum["label"])) if datum and datum.get("label") else datum,
                     dict(legend_up, labels=[F(x) for x in legend_up["labels"]]) if legend_up else None)
    elif t == "notes":
        if sh == 2 and not notes.lines(2):
            return                          # every note is on sheet 1
        c = notes.cfg[f"sheet{sh}"]
        draw.text(sh, c["heading"], Pt(c["heading_at"]), draw.S["HEAD"], draw.S["HEAD_W"], "left", notes=(sh == 1))
        draw.text(sh, "\n".join(notes.lines(sh)), Pt(c["at"]), just="left top", notes=(sh == 1))
        if sh == 2:
            check_notes_clear(draw, data, c, notes.lines(2))
        for col, ls in (notes.col1b if sh == 1 else []):
            if ls:
                draw.text(1, "\n".join(ls), Pt(col["at"]), just="left top", notes=True)
    else:
        raise FabError(f"unknown item type {t!r}")


def item_name(it, lib, cell=None):
    """-> how a refusal names drawing item `it`, in the window's words: the Drawing elements page's name for its
    group and its type, and for a table the row holding the text `cell` (by its first cell when that is plain
    text, else its number)."""
    from . import spec
    g, row = it.get("group"), ""
    for i, r in enumerate(it.get("rows", []), 1):
        if cell is not None and cell in r:
            row = f', row "{r[0]}"' if isinstance(r[0], str) and "{" not in r[0] else f", row {i}"
            break
    return (f'The "{spec.element_label(lib, g)}" item ({it["type"]}{row})' if g
            else f'A {it["type"]} item with no drawing element{row}')


def check_notes_clear(draw, data, c, lines):
    """FabError when the notes continued on sheet 2 (column `c`, the lines `lines`) would be drawn over the
    board view there.  The view's outline is in the sheet's reading frame (mirrored with sheet2_view
    "secondary"); the gap kept clear is one line pitch."""
    x0, y0, x1, y1 = data.ns["edge_bbox"]
    if draw.o.mirror2:
        x0, x1 = draw.o.W - x1, draw.o.W - x0
    gap = LINE * draw.S["TXT"]
    nx0, ny0 = c["at"]
    nx1 = nx0 + max((draw.width(ln) for ln in lines), default=0.0)
    ny1 = ny0 + len(lines) * gap
    if nx1 + gap > x0 and nx0 < x1 + gap and ny1 + gap > y0 and ny0 < y1 + gap:
        raise FabError(f"the notes continued on sheet 2 (x {nx0:g} to {nx1:g} mm, y {ny0:g} to {ny1:g} mm) "
                       f"would be drawn over the board view there (x {x0:g} to {x1:g} mm, y {y0:g} to {y1:g} mm): "
                       "narrow sheet 1's notes column, give [notes] more sheet1b columns so the notes stay on "
                       "sheet 1, or move the board")


# ---------------------------------------------------------------- file edit
def find_block(t, idx):
    s = t.rfind("\n\t(", 0, idx) + 1
    depth, i, in_str = 0, s, False
    while True:
        c = t[i]
        if in_str:
            if c == "\\":
                i += 1
            elif c == '"':
                in_str = False
        elif c == '"':
            in_str = True
        elif c == "(":
            depth += 1
        elif c == ")":
            depth -= 1
            if depth == 0:
                e = i + 1
                while e < len(t) and t[e] == "\n":
                    e += 1
                return s, e
        i += 1


def top_blocks(t):
    i = 0
    while True:
        j = t.find("\n\t(", i)
        if j < 0:
            return
        s, e = find_block(t, j + 3)
        yield s, e
        i = e - 1


def title_block(tb):
    def q(v):
        return '"' + str(v).replace("\\", "\\\\").replace('"', '\\"') + '"'
    out = ["(title_block"]
    for k in ("title", "date", "rev", "company"):
        if k in tb:
            out.append(f"\t\t({k} {q(tb[k])})")
    for n in range(1, 10):
        if f"comment{n}" in tb:
            out.append(f"\t\t(comment {n} {q(tb[f'comment{n}'])})")
    return "\n".join(out) + "\n\t)"


# ---------------------------------------------------------------- spec hooks
_LITERAL_NOTE = re.compile(r"\bNOTES?\s+\d")


def _item_texts(it):
    """Every string an item prints that can cite a note: `s`, `text`, a table's column heads, rows and
    footer, a stack-up's labels."""
    out = []
    for key in ("s", "text", "footer"):
        v = it.get(key)
        out += v if isinstance(v, list) else [v]
    out += [c[0] for c in it.get("cols", []) if c]
    for r in it.get("rows", []):
        out += r
    for ly in it.get("layers", []):
        out += ly.get("labels", [])
    out += (it.get("legend") or {}).get("labels", [])
    out += (it.get("legend_primary") or {}).get("labels", [])
    d = it.get("datum")                  # the stack-up's {letter, at, label}; an fcf's is a letter
    out += [(it.get("thickness") or {}).get("label"), d.get("label") if isinstance(d, dict) else None]
    return out


def literal_note_items(d, off=(), two=True):
    """-> [(group, text)]: the item texts that cite a note by its literal number ("SEE NOTE 2") and will
    print: the item's group is not in `off`, and an item on sheet 2 only when sheet 2 is drawn (`two`)."""
    out = []
    for sh in ("sheet1", "sheet2"):
        if sh == "sheet2" and not two:
            continue
        for it in d.get(sh, []):
            if it.get("group") in off:
                continue
            for t in _item_texts(it):
                if isinstance(t, str) and _LITERAL_NOTE.search(t) and (it.get("group"), t) not in out:
                    out.append((it.get("group"), t))
    return out


def literal_note_refs(d):
    """-> the drawing item texts that cite a note by its literal number ("SEE NOTE 2"), whether or not
    they print."""
    return list(dict.fromkeys(t for _, t in literal_note_items(d)))


def literal_note_warning(refs, labels):
    """-> one warning, in the window's words, for `refs` (literal_note_items); `labels` maps a group to the
    name the Drawing elements page gives it."""
    by = {}
    for g, t in refs:
        by.setdefault(labels.get(g) or (g if g else "Items without an element"), []).append(t)
    what = "; ".join(f"{el}: " + ", ".join(repr(t) for t in ts) for el, ts in by.items())
    return ("these drawing elements print a note's number as typed, so if the notes are renumbered "
            f"(a note switched on or off, or one added) the label points at the wrong note. {what}. "
            "Change each label to follow its note. To fix it, in fab_drawing.toml replace the number with "
            "the note's id, for example NOTE {note['material']} for the material note")


_BRACES = re.compile(r"\{[^{}]*\}")
_OZ = re.compile(r"(?<![\d./])(\d/\d|\d(?: \d/\d)?)\s+OZ\b")
# A thickness label's value: inch [mm], each nominal with an optional tolerance (.063 ±.007 [1.60 ±0.18])
_MM = re.compile(r"^\s*(\d*\.?\d+)(\s*±\s*\d*\.?\d+%?)?\s*\[(\d*\.?\d+)(\s*±\s*\d*\.?\d+%?)?\]")
_LEAD = re.compile(r"^\s*(0?\.\d+)")                    # a label that starts with an inch value (.063, 0.063)
_OZ_ANY = re.compile(_OZ.pattern, re.I)
_FINISH_AT = re.compile(r"\bFINISH\b\s*:?\s*", re.I)
_COPPER_CHECK = re.compile(r"\s*copper_layers\s*==\s*(\d+)\s*")
# A toml comment or string (multi-line ones too), so that only real strings are read as labels
_TOML_STR = re.compile(r'#[^\n]*|"""(?:[^\\]|\\[\s\S])*?"{3,5}|\'\'\'[\s\S]*?\'{3,5}|"(?:[^"\\\n]|\\.)*"|\'[^\'\n]*\'')


def _stackups(d, off, two):
    """-> [((sheet key, index), item)] of the stack-up items that print."""
    return [((sh, n), it) for sh in ("sheet1", "sheet2") if sh == "sheet1" or two
            for n, it in enumerate(d.get(sh, [])) if it.get("type") == "stackup" and it.get("group") not in off]


def _typed(text):
    """-> [(start, end)] of the typed parts of a label: the text outside its {} parts."""
    out, i = [], 0
    for m in _BRACES.finditer(text):
        out.append((i, m.start()))
        i = m.end()
    return out + [(i, len(text))]


def _only(text, pattern):
    """-> the one match of `pattern` in the typed parts of `text`; None when there is none or more than one."""
    found = [m for a, b in _typed(text) for m in pattern.finditer(text, a, b)]
    return found[0] if len(found) == 1 else None


def _finish_span(text, opt):
    """-> (start, end) of the finish a label names right after "FINISH:", or None when it can't be isolated.  The
    finish is the longest of the library's words for one (a choice's text, or a KiCad name in its `board`), else
    a run of the finish words FINISH_WORDS lists that reaches a comma or the end of the typed words.  A bracket
    right after a finish word that holds only a composition ("(63/37)", "(SN63PB37)") or a finish word ("(ENIG)")
    belongs to the finish, so none is left behind the new name; other brackets ("(SEE NOTE 9)") are the label's
    own words.  No other typed word of the label may name a finish."""
    from . import spec
    m = _only(text, _FINISH_AT)
    if not m:
        return None
    rest = text[m.end():next(b for a, b in _typed(text) if a <= m.end() <= b)]
    words = "|".join(sorted((re.escape(w) for _, ws in spec.FINISH_WORDS for w in ws), key=len, reverse=True))
    qual = r"(?:\s*\((?:[A-Z]{0,2}\d+(?:\.\d+)?%%?[\s/:-]*)+\)|\s*\((?:%s)\))*" % words
    names = sorted({w for ch in opt.get("choice", []) for w in [ch.get("text")] + list(ch.get("board", [])) if w},
                   key=len, reverse=True)
    n = next((len(w) for w in names if rest[:len(w)].upper() == w.upper() and not rest[len(w):len(w) + 1].isalnum()), 0)
    if n:
        n += re.match(qual, rest[n:], re.I).end()
    else:
        run = re.match(r"(?:%s)%s(?:\s+(?:%s)%s)*(?=\s*(?:,|$))" % (words, qual, words, qual), rest, re.I)
        n = run.end() if run else 0
    s, e = m.end(), m.end() + n
    if not n or spec.finish_family(_BRACES.sub("", text[:s] + text[e:])):
        return None
    return s, e


def stackup_disagreements(d, off, two, ctx):
    """-> [(path, label, what, said, is_, span)], one per stack-up label and fact whose typed words plainly
    disagree with Board Setup: a colour word (solder mask, legend), a finish, an ounce weight (an "L<n>" label), a
    thickness (the thickness label and a layer's NOM label).  A label is judged by its typed text only: the parts
    in {} follow the board.  A label with nothing to compare is not judged, nor is a finish label when Board
    Setup's finish is free text (it may name more than one finish).  `ctx` is what resolve_spec returns (or
    board_context).  `path` locates the label in `d` (sheet key, item index, then keys and indices), `label` is
    as typed, `what` names the fact ("solder mask colour"), `said` is the value the label states and `is_` Board
    Setup's, in the words a label prints; `span` is (start, end) of `said` in `label`, or None when the value
    cannot be isolated there (two colour words, a thickness in no form inch [mm], ...) or an "L<n>" label cannot
    be paired with the board's layer n (the stack-up's highest L number is not the board's copper layer count)."""
    from . import spec
    if not _stackups(d, off, two):
        return []                                       # nothing that prints a stack-up: nothing to judge
    s, lib, bf, words = ctx.s, ctx.lib, ctx.bfacts, ctx.words
    opt = lib._opt.get("mask_colour")
    colours = {c["text"] for c in (opt or {}).get("choice", []) if c.get("text")}
    colour = re.compile(r"\b(?:%s)\b" % "|".join(map(re.escape, sorted(colours, key=len, reverse=True))), re.I)
    board = [x for x in bf["stackup"] if not any(w in (x["type"] or "").lower() for w in ("silk", "paste"))]
    coppers = [x for x in board if x["type"] == "copper"]
    fin = None if "finish" in s.unset or "finish" not in lib._opt else s.values.get("finish")
    if fin == "custom":          # Board Setup's finish is free text, not a KiCad finish: it may name several
        fin = None
    out = []

    def judge(path, text, what, said, is_, span):
        out.append((path, text, what, text[span[0]:span[1]] if span else said, is_, span))

    def same_inch(x, mm):        # within .001 in: .062 is the usual name of a 1.6 mm board (.063)
        return abs(float(x) - mm / IN) <= 0.001

    def thickness(path, text, up, mm, what):
        m, lead = _MM.match(up.strip()), _LEAD.match(up.strip())
        if m:
            if same_inch(m.group(1), mm) and round(float(m.group(3)), 2) == round(mm, 2):
                return
            t = _MM.match(text)
            if t and t.groups() == m.groups():          # both nominals replaced, the tolerances kept as typed
                judge(path, text, what, None, inch(mm) + text[t.end(1):t.start(3)] + f"{mm:.2f}" +
                      text[t.end(3):t.end()], (t.start(1), t.end()))
                return
        elif not lead or same_inch(lead.group(1), mm):
            return                                      # no inch value first, or Board Setup's
        judge(path, text, what, (m or lead).group(0).strip(), f"{inch(mm)} [{mm:.2f}]", None)

    for (sh, n), it in _stackups(d, off, two):
        layers = it.get("layers", [])
        labels = [((sh, n, "layers", i, "labels", j), i, t)
                  for i, ly in enumerate(layers) for j, t in enumerate(ly.get("labels", []))]
        for key in ("legend", "legend_primary"):
            labels += [((sh, n, key, "labels", j), None, t) for j, t in enumerate((it.get(key) or {}).get("labels", []))]
        ls = [int(k.group(1)) for _, _, t in labels for k in [re.match(r"\s*L(\d+)\b", _BRACES.sub("", t).upper())] if k]
        paired = max(ls, default=0) == len(coppers)     # its L<n> reach the board's last copper layer: L<n> = coppers[n-1]
        for path, i, text in labels:
            up = _BRACES.sub("", text).upper()
            typed = [w for w in colours if re.search(r"\b%s\b" % re.escape(w), up)]
            for key, word, what in (("SOLDER MASK", "mask_colour", "solder mask colour"),
                                    ("LEGEND", "legend_colour", "legend colour")):
                if key in up and typed and words[word] and words[word] not in typed:
                    m = _only(text, colour)
                    judge(path, text, what, typed[0], words[word], m and m.span())
            if "FINISH" in up and fin is not None:
                fam = spec.finish_family(up)
                if fam and fam != spec.finish_family_of(fin):
                    said = re.sub(r"^.*?FINISH:?\s*", "", up).split(",")[0].strip()
                    judge(path, text, "finish", said, words["finish"], _finish_span(text, lib.option("finish")))
            m, k = _OZ.search(up), re.match(r"\s*L(\d+)\b", up)
            if m and k and 1 <= int(k.group(1)) <= len(coppers) and coppers[int(k.group(1)) - 1]["thickness"]:
                want = facts.oz_text(coppers[int(k.group(1)) - 1]["thickness"])
                if m.group(1) != want:
                    o = _only(text, _OZ_ANY)
                    judge(path, text, f"copper weight of layer {k.group(1)}", m.group(1), want,
                          o.span(1) if paired and o and o.group(1) == m.group(1) else None)
            if "NOM" in up and i is not None and len(layers) == len(board) and board[i]["thickness"]:
                thickness(path, text, up, board[i]["thickness"], "layer's thickness")
        lab = (it.get("thickness") or {}).get("label")
        if lab and bf["thickness"]:
            thickness((sh, n, "thickness", "label"), lab, _BRACES.sub("", lab).upper(), bf["thickness"],
                      "board thickness")
    return out


def stackup_fixes(found):
    """-> (fixes, stuck) for `found` (stackup_disagreements): fixes = [(path, label, new label, rows)], one per
    label whose disagreeing values can each be replaced by Board Setup's (`rows` the rows of `found` it
    corrects); stuck = the rows that cannot: no span, two values on one span, or a new value with a {} in it.
    A row whose label already says Board Setup's words is dropped."""
    by = {}
    for row in found:
        by.setdefault(row[0], []).append(row)
    fixes, stuck = [], []
    for path, rows in by.items():
        rows = [r for r in rows if r[3] != r[4]]
        spans = {}
        for r in rows:
            if r[5] is not None and not re.search(r"[{}]", r[4]):
                spans.setdefault(r[5], []).append(r)
        good = [rs for sp, rs in spans.items() if len({r[4] for r in rs}) == 1 and not any(
            o != sp and o[0] < sp[1] and sp[0] < o[1] for o in spans)]
        done = [r for rs in good for r in rs]
        stuck += [r for r in rows if r not in done]
        if good:
            text = rows[0][1]
            for (a, b), new in sorted(((rs[0][5], rs[0][4]) for rs in good), reverse=True):
                text = text[:a] + new + text[b:]
            fixes.append((path, rows[0][1], text, done))
    return fixes, stuck


def _put(d, path, value):
    for k in path[:-1]:
        d = d[k]
    d[path[-1]] = value


def correct_labels(toml_text, fixes):
    """-> (`toml_text` with the labels of `fixes` (stackup_fixes) corrected, the fixes made, the fixes not made).
    Only the characters of those label strings change.  A label is corrected only where every string in the file
    with its text is a label that `fixes` corrects the same way, each written on one line without escapes (as the
    draft writes them); and the result must read back as the file did with only those labels changed, else
    nothing is corrected."""
    try:
        before = tomllib.loads(toml_text)
    except tomllib.TOMLDecodeError:
        return toml_text, [], list(fixes)

    def strings(v, path=()):
        if isinstance(v, str):
            yield path, v
        for k, x in v.items() if isinstance(v, dict) else enumerate(v) if isinstance(v, list) else ():
            yield from strings(x, path + (k,))
    where, tokens = {}, {}
    for path, v in strings(before):
        where.setdefault(v, set()).add(path)
    for m in _TOML_STR.finditer(toml_text):
        if not m.group(0).startswith("#"):
            try:
                tokens.setdefault(tomllib.loads("x = " + m.group(0))["x"], []).append(m)
            except tomllib.TOMLDecodeError:
                continue
    by = {}
    for f in fixes:
        by.setdefault(f[1], []).append(f)
    done, stuck, edits = [], [], []
    for old, fs in by.items():
        new, ms = fs[0][2], tokens.get(old, [])
        if all(f[2] == new for f in fs) and {f[0] for f in fs} == where.get(old) and len(ms) == len(fs) and all(
                m.group(0)[1:-1] == old and not re.search(r"[\x00-\x1f\x7f\\%s]" % m.group(0)[0], new) for m in ms):
            edits += [(m.start() + 1, m.end() - 1, new) for m in ms]
            done += fs
        else:
            stuck += fs
    text = toml_text
    for a, b, new in sorted(edits, reverse=True):
        text = text[:a] + new + text[b:]
    for f in done:
        _put(before, f[0], f[2])
    try:
        if tomllib.loads(text) == before:
            return text, done, stuck
    except tomllib.TOMLDecodeError:
        pass
    return toml_text, [], list(fixes)


def _lines(rows, line):
    """-> "line; line" for `rows` (stackup_disagreements), each distinct line once."""
    return "; ".join(dict.fromkeys(line(r) for r in rows))


def stackup_message(fixes, name, written=None):
    """-> one sentence, in the window's words, naming every correction of `fixes` (stackup_fixes): the label, the
    fact, the old value and the new.  `name` is the stack-up's name on the Drawing elements page; `written` is the
    name of the drawing file corrected, None when it is not written (the preview)."""
    where = (f"in the drawing and in {written}" if written else
             "in the drawing; the drawing file will be corrected at Generate")
    return f"stack-up labels corrected to Board Setup {where}: {name}: " + _lines(
        [r for f in fixes for r in f[3]], lambda r: f"{_BRACES.sub('…', r[1])!r}, the {r[2]}: {r[3]} -> {r[4]}")


def stackup_warning(stuck, name):
    """-> one warning, in the window's words, for the rows of stackup_disagreements that could not be corrected
    (stackup_fixes, correct_labels); `name` is the stack-up's name on the Drawing elements page."""
    detail = _lines(stuck, lambda r: f"{_BRACES.sub('…', r[1])!r}, the {r[2]}: {r[3]} in the label, {r[4]} in Board Setup")
    return ("these stack-up labels disagree with Board Setup and could not be corrected (FORMAT.md, \"Typed stack-up "
            f"labels\", says when), so edit them by hand. {name}: {detail}. To fix it, in fab_drawing.toml write the "
            "label with the names FORMAT.md lists, for example {mask_colour} for the solder mask colour")


def stackup_layers_error(drawn, board):
    """-> the error for a stack-up drawn for `drawn` copper layers on a board that has `board`."""
    return (f"the stack-up is drawn for {drawn} copper layers but Board Setup now has {board}, so it cannot be "
            "corrected label by label: re-draft it (draft the board into another file, copy its stack-up item and "
            "copper_layers check into fab_drawing.toml; FORMAT.md, \"A changed number of copper layers\")")


def board_context(pcb):
    """-> what stackup_disagreements needs for a drawing without [spec]: Board Setup's facts and words, as the
    library words them (no preset; nothing comes from the drawing file)."""
    from . import spec
    from types import SimpleNamespace
    pcb = Path(pcb)
    lib = spec.load_library(pcb.parent)
    bfacts = spec.board_facts(pcb)
    s = spec.resolve(lib, {}, bfacts, strict=False)
    return SimpleNamespace(s=s, lib=lib, bfacts=bfacts, words=spec.board_words(s, bfacts))


def resolve_spec(d, pcb):
    """-> (data with the [spec] notes text filled in, set of element groups switched off, the `note`
    mapping of note id to printed number, the context stack-up checks and `words` come from).  Without
    [spec]: (d, set(), None, None)."""
    if "spec" not in d:
        return d, set(), None, None
    if pcb is None:
        raise FabError("the toml has a [spec] table, so edit_text needs the board path (pcb=)")
    from . import spec            # imported late: a toml without [spec] never needs it
    from types import SimpleNamespace
    pcb = Path(pcb)
    lib = spec.load_library(pcb.parent)
    bfacts = spec.board_facts(pcb)
    s = spec.resolve(lib, d["spec"], bfacts, groups=spec.item_groups(d))
    d = dict(d, notes=dict(d.get("notes", {}), text=spec.render_notes(s)))
    ctx = SimpleNamespace(s=s, lib=lib, bfacts=bfacts, words=spec.board_words(s, bfacts))
    why = lambda nid: spec.note_blockers(s, nid)           # what keeps a note from printing now
    title = lambda nid: spec.note_title(lib, nid)
    return d, set(spec.elements_off(s)), NoteNumbers(spec.note_numbers(s), why, title), ctx


def apply_spec(d, pcb):
    """-> (data with the [spec] notes text filled in, set of element groups switched off, the
    `note` mapping of note id to printed number).  Without [spec]: (d, set(), None)."""
    return resolve_spec(d, pcb)[:3]


# ---------------------------------------------------------------- file edit
def load_data(path):
    """The toml at `path` as a dict; FabError if it can't be read or parsed."""
    try:
        with open(path, "rb") as fh:
            return tomllib.load(fh)
    except OSError as e:
        raise FabError(f"{path}: {e.strerror or e}")
    except tomllib.TOMLDecodeError as e:
        raise FabError(f"{path}: {e}")


def edit_text(data, text, pcb=None, toml_text=None, said=None):
    """Write the drawing described by `data` into the board contents `text`.

    `text` is the board file exactly as read (newline=""), CRLF or LF.  Returns (new text with
    the same line endings, one-line summary).  Runs `checks` first: FabError naming the failed
    expression.  `pcb` (the board path) is only needed when `data` has a [spec] table; with it,
    a typed stack-up label that disagrees with Board Setup is drawn corrected (FORMAT.md), and
    the summary says the drawing file will be corrected at Generate: nothing is written here
    (edit_file writes it).  `toml_text` is the drawing file's text that `data` was read from: a
    label is then drawn corrected only if it can be corrected in that text.  `said`, a list,
    gets the summary's sentences about the stack-up too (the window shows them)."""
    new, msg, _, stack = _edit(data, text, pcb, toml_text)
    if said is not None:
        said += stack
    return new, msg


def _edit(data, text, pcb, toml_text=None, written=None):
    """edit_text's work.  -> (new board text, summary, `toml_text` with the stack-up labels corrected, the
    summary's sentences about the stack-up).  `written`: the name of the drawing file edit_file writes."""
    d, off, numbers, ctx = resolve_spec(data, pcb)
    crlf = "\r\n" in text
    t = text.replace("\r\n", "\n")
    board = Board(t)

    paper = d.get("page", {}).get("paper", "B")
    if paper not in PAPER:
        raise FabError(f"paper {paper!r}: use one of {', '.join(PAPER)}")
    page = PAPER[paper]
    view2 = d.get("page", {}).get("sheet2_view", "secondary")
    if view2 not in ("secondary", "primary"):
        raise FabError(f"sheet2_view {view2!r}: use secondary or primary")
    style = dict(STYLE, **d.get("style", {}))
    draw = Draw(Out(page[0], style, mirror2=view2 == "secondary"))
    data = Data(board, d, page, draw, numbers, ctx.words if ctx else None)
    two = bool(d.get("sheet2")) and "sheet2" not in off
    for c in d.get("checks", []):
        if not data.ev(c, "check"):
            m = _COPPER_CHECK.fullmatch(c)
            if m and _stackups(d, off, two):             # the draft's stack-up layer count
                raise FabError(stackup_layers_error(int(m.group(1)), data.ev("copper_layers")))
            raise FabError(f"check failed: {c}")

    # typed stack-up labels that disagree with Board Setup: drawn corrected (and written by edit_file)
    stack, fixed = [], toml_text
    if pcb is not None and _stackups(d, off, two):
        from . import spec
        ctx = ctx or board_context(pcb)
        fixes, stuck = stackup_fixes(stackup_disagreements(d, off, two, ctx))
        if fixes and toml_text is not None:
            fixed, fixes, more = correct_labels(toml_text, fixes)
            stuck += [r for f in more for r in f[3]]
        if fixes:
            d = dict(d, **{sh: copy.deepcopy(d[sh]) for sh in ("sheet1", "sheet2") if sh in d})
            for f in fixes:
                _put(d, f[0], f[2])
        name = spec.element_label(ctx.lib, "stackup")      # what the Drawing elements page calls it, group or not
        stack = ([stackup_message(fixes, name, written)] if fixes else []) + (
            ["warning: " + stackup_warning(stuck, name)] if stuck else [])

    # a stack-up that meets the drill table (an older drawing): the warning names the fix, FORMAT.md,
    # "Moving the stack-up of an older drawing"; the window's Move stack-up button applies it
    from . import older_stackup
    meets = older_stackup.check(d, off, two, data)
    if meets:
        stack = stack + ["warning: " + older_stackup.warning(meets)]

    # remove every top-level item on the drawing layers
    keep, last, removed = [], 0, 0
    for s, e in list(top_blocks(t)):
        b = t[s:e]
        lay = re.search(r'^\t\t\(layer "([^"]+)"\)', b, re.M)
        if b.lstrip().startswith(("(gr_", "(dimension")) and lay and lay.group(1) in DRAWING_LAYERS:
            keep.append(t[last:s])
            last = e
            removed += 1
    keep.append(t[last:])
    t = "".join(keep)

    t, n = re.subn(r'\(paper "[^"]+"[^)]*\)', f'(paper "{paper}")', t)
    if n != 1:
        raise FabError("no (paper ...) in the board")
    if "(title_block" in t:
        s0, e0 = find_block(t, t.index("(title_block") + 1)
        t = t[:s0] + "\t" + title_block(d.get("title_block", {})) + "\n" + t[e0:]
    else:
        i = t.index("\n", t.index("(paper")) + 1
        t = t[:i] + "\t" + title_block(d.get("title_block", {})) + "\n" + t[i:]

    notes = Notes(d.get("notes", {}), style, two)
    for sh in (1, 2) if two else (1,):
        draw.outline(sh, board.edges)
        items = [it for it in d.get(f"sheet{sh}", []) if it.get("group") not in off]
        on_frame = {it["datum"] for it in items if it.get("type") == "fcf" and it.get("datum")}
        for it in items:
            if it.get("type") == "datum" and it.get("letter") in on_frame:
                continue                 # a frame draws this datum's symbol (FORMAT.md: fcf `datum`)
            if it.get("type") == "stackup" and "datums" in off and "datum" in it:
                it = {k: v for k, v in it.items() if k != "datum"}    # the stack-up's datum A goes with its element
            try:
                render_item(draw, data, notes, sh, it)
            except NoteRefusal as e:        # name the item that cites the note, not the expression
                raise FabError(f"{item_name(it, ctx.lib, e.text)} {e.body}") from None
            except ItemRefusal as e:
                raise FabError(f"{item_name(it, ctx.lib) if ctx else 'A ' + it['type'] + ' item'} {e.body}") from None
    if notes.col2 and not any(it.get("type") == "notes" for it in d.get("sheet2", [])):
        raise FabError(f"notes continue on sheet 2 ({len(notes.col2)} lines) but there is no [[sheet2]] "
                       'item with type = "notes", so they would vanish: add one, or add [notes.sheet1b] columns')

    gen = "".join(draw.o.items)
    i = t.find("\n\t(embedded_files")
    i = i + 1 if i >= 0 else t.rstrip().rfind(")")
    t = t[:i] + gen + t[i:]
    msg = f"removed {removed} drawing items, wrote {len(draw.o.items)}"
    if notes.col1 is not None:
        msg += f"; notes: {len(notes.col1)} lines on sheet 1"
        msg += f" (+ {sum(len(ls) for _, ls in notes.col1b)} in its other columns)" if notes.col1b else ""
        msg += f", {len(notes.col2)} on sheet 2"
    if numbers is not None:
        from . import spec
        refs = literal_note_items(d, off, two)
        if refs:
            msg += "; warning: " + literal_note_warning(refs, {g: spec.element_label(ctx.lib, g) for g, _ in refs if g})
    msg += "".join("; " + s for s in stack)
    return (t.replace("\n", "\r\n") if crlf else t), msg, fixed, stack


def edit_file(toml, pcb):
    """Edit the board `pcb` from `toml`.  -> (changed?, summary).  Writes the board only if its bytes change,
    and `toml` only to correct its typed stack-up labels to Board Setup (those strings; every other byte stays)."""
    data = load_data(toml)
    try:
        with open(toml, encoding="utf-8", newline="") as fh:
            toml_text = fh.read()
    except OSError as e:
        raise FabError(f"{toml}: {e.strerror or e}")
    try:
        raw = Path(pcb).read_bytes().decode("utf-8")
    except OSError as e:
        raise FabError(f"{pcb}: {e.strerror or e}")
    new, msg, fixed, _ = _edit(data, raw, pcb, toml_text, Path(toml).name)
    if fixed != toml_text:
        tmp = Path(str(toml) + ".tmp")
        try:
            with open(tmp, "w", encoding="utf-8", newline="") as fh:
                fh.write(fixed)
            os.replace(tmp, toml)
        except OSError as e:
            raise FabError(f"{toml}: can't write ({e.strerror or e}); is it open in another program?")
    if new == raw:
        return False, msg
    try:
        with open(pcb, "w", encoding="utf-8", newline="") as fh:
            fh.write(new)
    except OSError as e:
        raise FabError(f"{pcb}: can't write ({e.strerror or e}); is it open in another program?")
    return True, msg
