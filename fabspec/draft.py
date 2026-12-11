"""draft.py -- a starter fab_drawing.toml for a board that has none

draft(pcb, preset, today, report) returns the text of a fabrication/fab_drawing.toml for the
board `pcb` (a Path), drafted from the board and the library preset `preset`.  It writes
nothing and never changes the board or the project.  The user finishes the result by hand:
datums B and C, the feature control frames, the hole tags (ready-to-use commented-out items
are in the file) and the TBD fields.

What it writes (format: FORMAT.md):
- [page] B, sheet 2 viewed from the primary side; [title_block] from the board, TBD for the
  rest;
- [geometry] names (X0 Y0 X1 Y1 C, ...) that every item position is written in, so the items
  follow the board.  The rule: every item that annotates the board (outline dimensions,
  callouts, view titles, datums, frames, hole tags and leaders, commented-out ones too) is a
  formula over board facts (X0..Y1, C, edge_arcs, circles(), fp(), vias) plus a numeric
  offset, so the drawing follows a moved board, and only the sheet furniture (the notes
  columns, the table column TX/TABLE_Y, the list-of-material text) sits at fixed page
  positions, guarded by the first check.  The stack-up hangs from DT_BOTTOM, the bottom of
  the drill table (table_bottom('drill_table')), plus MARGIN's top gap, so a longer drill
  table pushes it down; its layer text is moved left until it keeps MARGIN's left gap from
  the border (or the draft says it does not fit).  Every stack-up label that states a board
  fact (mask and legend colour, finish, copper weights, layer thicknesses and materials) is an
  expression over the Board Setup names (FORMAT.md), so a Board Setup change flows through;
  the view titles are centred on VT = C.x, plus a fixed offset to the right when they would
  otherwise reach into the notes column (the draft says so when no such place exists);
- `checks` that guard every number the drawing quotes: each drill-table QTY and size, the
  footer counts, the outline callout counts, the stack-up layer count, and the view's
  clearance from the tables.  The board thickness is not frozen: the stack-up writes it as
  an expression, {inch(thickness)} [{thickness:.2f}], so a Board Setup change follows;
- [spec] with the preset and the board facts that differ from it; the notes come from the
  spec, so [notes] holds only the column layout.  Every note that needs an element the draft
  does not draw (the datum and tolerance notes: their symbols and frames are only
  commented-out TODO items) is switched off in [spec.notes] off, found from the
  `elements` conflicts of spec.resolve, with a comment above it, and named in the report;
- sheet 1: notes, overall dimensions, radius / chamfer / diameter callouts, view titles, the
  drill table, the stack-up and the list-of-material entry; sheet 2: view titles, the Design
  Data Table and the notes continuation.  Every item has a `group`.

Placement gate: the outline's bounding box, with room for the dimensions, callouts and view
titles around it (MARGIN), must lie inside the B border and clear the notes column, the table
column, the title block and the revision block (the sheet geometry below, measured from
templates/500-PG-8700.2.5-B-dimensioned.kicad_wks).  Otherwise FabError gives the move
(snapped to the 2.54 mm grid) that puts the board centre nearest GOOD, and the aux-origin
step that keeps the Gerber coordinates.  A board that fits nowhere is refused as too big.

Before returning, the text is run through drawing.edit_text in memory: the checks must pass
and the notes must fit.  Missing project text variables and the .kicad_pro sheet setting are
reported, not fixed.

Usage:
  from fabspec import draft
  draft.draft(pcb, preset, today, report) -> str   the text of fabrication/fab_drawing.toml

Outputs:
  The drafted toml text, returned as a str. Writes nothing and never changes the board or
  the project. Progress and warnings go to report(str). FabError when the board does not
  fit the B sheet (the message gives the move) or the draft fails its own checks.

Library: imported by ui.py (the FabSpec window's Create draft) and the fab-package shim
"""
import json
import math
import re
import tomllib
from pathlib import Path

from . import FabError, __version__, drawing, facts, spec

# ---------------------------------------------------------------- the B sheet (page mm)
PAGE = drawing.PAPER["B"]
BORDER = (9.525, 9.525, 422.275, 269.875)
TITLE_BLOCK = (213.875, 192.875, 422.275, 269.875)      # sheet 1, bottom right
REV_BLOCK = (312.075, 9.525, 422.275, 23.325)           # sheet 1, top right
TITLE_BLOCK_2 = (361.075, 228.675, 422.275, 269.875)    # continuation sheet (sheet 2)
NOTES_X = (12.0, 112.0)          # the notes column's left and right edges (sheet 1)
TABLE_X, TABLE_X_MAX, TABLE_Y = 247.0, 282.0, 36.0      # the table column: drill table, stack-up, DDT
MARGIN = (10.0, 16.0, 35.0, 22.0)   # around the outline: left, top (dimension), right (callouts), bottom (view titles)
GOOD = (182.88, 96.52)           # the board centre a move aims for (72 x 38 grid steps)
GRID = 2.54
VDIM_CLEAR = 17.0                # a right-side callout's knee is at least this far right of X1 (vdim at X1 + 12)
CLEAR = 1.0                      # a sample (datum, frame or hole tag) keeps this from every item placed before it (#73, #77)
SAME_HOLE = 0.5                  # but a leader keeps only this from another leader's end on the same hole
TAG_R = 2.4                      # Draw.tag's circle
TAG_HOLES = 8                    # a hole tag tries the spots of its row's 8 holes nearest the outer outline
SHEET1_LAYERS = ("F.Cu", "F.SilkS", "Dwgs.User", "Cmts.User")   # plot.LAYERS1 but Edge.Cuts: footprint graphics shown
PROFILE_TEXT = "BOARD PROFILE, ALL AROUND"
SHEET1B_X = 116.0                # extra notes column under the view
PROJECT_VARS = ("SCALE", "NEXT_ASSY", "USED_ON", "ENGINEER_STRESS", "ENGINEER_THERM",
                "UNITS_INCH", "UNITS_HYBRID", "UNITS_METRIC", "RELEASED_STATE", "CM_URL")
WKS = "500-PG-8700.2.5-B-dimensioned.kicad_wks"
WKS_SETTING = "${KIPRJMOD}/fabrication/" + WKS

# hole tags start at D (A, B, C are the datums); no I, O, Q; V is the vias'
TAG_LETTERS = [c for c in "DEFGHJKLMNPRSTUWXYZ"]
# +/-.003 for every finished hole: the tightest tolerance common fabs offer (often a custom
# spec, with no plated/non-plated split); tighter callouts draw holds
PTH_TOL, NPTH_TOL, VIA_TOL = "±.003 [0.08]", "±.003 [0.08]", "NOT CONTROLLED"
CH_MM = drawing.CH * drawing.STYLE["TXT"]          # text advance per character
ROW_H = drawing.TABLE_ROW_H                        # drawing.Draw.table row height
PITCH = drawing.LINE * drawing.STYLE["TXT"]


# ---------------------------------------------------------------- toml writing
def q(s):
    return '"' + str(s).replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n") + '"'


def tv(v):
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, int):
        return str(v)
    if isinstance(v, float):
        return repr(round(v, 4))
    if isinstance(v, (list, tuple)):
        return "[" + ", ".join(tv(x) for x in v) + "]"
    if isinstance(v, dict):
        return "{ " + ", ".join(f"{k} = {tv(x)}" for k, x in v.items()) + " }"
    return q(v)


def item(sheet, fields, comment=None, off=False):
    """[[sheetN]] lines for one item; `off` writes them commented out."""
    out = [f"# {c}" for c in (comment or [])]
    body = [f"[[sheet{sheet}]]"]
    for k, v in fields.items():
        if k in ("rows", "layers") and v:
            body.append(f"{k} = [")
            body += [f"    {tv(r)}," for r in v]
            body.append("]")
        else:
            body.append(f"{k} = {tv(v)}")
    out += [("# " + b) if off else b for b in body]
    return "\n".join(out) + "\n"


def n4(x):
    return f"{x:.4f}".rstrip("0").rstrip(".")


def size_text(d, slot=None):
    if slot:
        return f"{drawing.inch(d)} X {drawing.inch(slot)} [{d:.2f} X {slot:.2f}]"
    return f"{drawing.inch(d)} [{d:.2f}]"


def printed(text):
    """`text` as it prints, for measuring: each {expression} counts as a note number."""
    return re.sub(r"\{[^{}]*\}", "00.0.0", str(text))


def col_widths(header, rows, minimum=9):
    return [max(minimum, math.ceil(max(len(printed(r[i])) for r in [header] + rows) * CH_MM + 4))
            for i in range(len(header))]


# ---------------------------------------------------------------- placement gate
def _overlap(a, b):
    return a[0] < b[2] and b[0] < a[2] and a[1] < b[3] and b[1] < a[3]


def view_box(bb):
    return (bb[0] - MARGIN[0], bb[1] - MARGIN[1], bb[2] + MARGIN[2], bb[3] + MARGIN[3])


def fits(bb):
    r = view_box(bb)
    return (r[0] >= NOTES_X[1] and r[1] >= BORDER[1] and r[2] <= TABLE_X_MAX and r[3] <= BORDER[3]
            and not _overlap(r, TITLE_BLOCK) and not _overlap(r, REV_BLOCK))


def best_move(bb):
    """-> (dx, dy) on the grid that makes the outline fit with its centre nearest GOOD, or None."""
    cx, cy = (bb[0] + bb[2]) / 2, (bb[1] + bb[3]) / 2
    best = None
    for i in range(math.ceil(-cx / GRID), math.floor((PAGE[0] - cx) / GRID) + 1):
        for j in range(math.ceil(-cy / GRID), math.floor((PAGE[1] - cy) / GRID) + 1):
            dx, dy = i * GRID, j * GRID
            if fits((bb[0] + dx, bb[1] + dy, bb[2] + dx, bb[3] + dy)):
                d = math.hypot(cx + dx - GOOD[0], cy + dy - GOOD[1])
                if best is None or d < best[0] - 1e-9:
                    best = (d, dx, dy)
    return best and (round(best[1], 4), round(best[2], 4))


def gate(board, text):
    bb = board.edge_bbox
    if fits(bb):
        return
    w, h = bb[2] - bb[0], bb[3] - bb[1]
    rule = (f"the board outline, with {MARGIN[0]:g} mm left, {MARGIN[1]:g} mm above, {MARGIN[2]:g} mm right "
            f"and {MARGIN[3]:g} mm below it for the dimensions, callouts and view titles, must lie inside the "
            f"B border and clear the notes column (x {NOTES_X[0]:g}-{NOTES_X[1]:g} mm), the table column "
            f"(x > {TABLE_X_MAX:g} mm), the title block and the revision block")
    mv = best_move(bb)
    if mv is None:
        raise FabError(f"the board ({w:.1f} x {h:.1f} mm) is too big for a 1:1 view on a B sheet: {rule}. "
                       "Draw it by hand on a larger sheet or at another scale. Nothing was changed.")
    m = re.search(r"\(useauxorigin (yes|no)\)", text)
    aux = bool(m and m.group(1) == "yes")
    o = board.origin if aux else drawing.P(0, 0)
    dx, dy = mv
    raise FabError(
        f"the board is not placed for the drawing: {rule}. In the PCB editor, select everything and "
        f"move it by ({n4(dx)}, {n4(dy)}) mm (Edit > Move Exactly), which puts the board centre at "
        f"({n4(board.centre.x + dx)}, {n4(board.centre.y + dy)}) mm; then set the drill/place file origin "
        f"to ({n4(o.x + dx)}, {n4(o.y + dy)}) mm (the {'old aux origin' if aux else 'old plot origin (0, 0)'}"
        f" plus the move) and turn on \"Use drill/place file origin\" in the plot settings (useauxorigin), "
        "so the Gerbers and drill files keep their coordinates. Save, then draft again. Nothing was changed.")


# ---------------------------------------------------------------- board reading
def title_fields(root):
    tb = drawing.kid(root, "title_block") or []
    out = {}
    for e in tb[1:]:
        if isinstance(e, list) and len(e) > 1:
            k, v = (f"comment{e[1]}", e[2] if len(e) > 2 else "") if e[0] == "comment" else (e[0], e[1])
            if v and not v.startswith(("[", "$")):
                out[k] = v
    return out


def ref_counts(root):
    out = {}
    for f in drawing.kids(root, "footprint"):
        ref = next((p[2] for p in drawing.kids(f, "property") if p[1] == "Reference"), None)
        out[ref] = out.get(ref, 0) + 1
    return out


def hole_expr(h, board, refs):
    """An expression for the position of hole `h` that follows the board: a via by its index, a
    pad of a footprint whose reference is unique by fp(ref).pads[n].pos, any other hole as an
    offset from the nearest footprint with a unique reference, or from the board centre C."""
    if h.via:
        i = next((k for k, v in enumerate(board.vias) if abs(v.pos.x - h.pos.x) < 1e-6
                  and abs(v.pos.y - h.pos.y) < 1e-6), None)
        if i is not None:
            return f"vias[{i}].pos"
    elif h.ref and refs.get(h.ref) == 1:
        return f"fp({h.ref!r}).pads[{h.pad}].pos"
    near = [f for f in board.footprints.values() if f.ref and refs.get(f.ref) == 1]
    if near:
        a = min(near, key=lambda f: (f.pos.x - h.pos.x) ** 2 + (f.pos.y - h.pos.y) ** 2)
        base, at = f"fp({a.ref!r}).pos", a.pos
    else:
        base, at = "C", board.centre
    return f"({base} + P({n4(h.pos.x - at.x)}, {n4(h.pos.y - at.y)}))"          # parenthesised: callers add .y


def remark(hs):
    kinds = []
    for h in hs:
        pre = re.sub(r"[^A-Z]", "", (h.ref or "").upper())
        k = ("MOUNTING" if pre in ("H", "MH", "MTG") else "TEST POINT" if pre == "TP"
             else "CONNECTOR" if pre in ("J", "P", "CN", "X") else "COMPONENT")
        if k not in kinds:
            kinds.append(k)
    return ", ".join(kinds)


# ---------------------------------------------------------------- sample placement (#73, #77)
# What drawing.Draw draws, as shapes in sheet mm for the samples' spot search: ("seg", a, b) or
# ("box", x0, y0, x1, y1). Text: CH x size per character, 1.2 x size high (a stroke font's cap height).
def text_box(s, at, size=None, just=""):
    size = drawing.STYLE["TXT"] if size is None else size
    w = len(s) * drawing.CH * size
    x0 = at[0] - (0.0 if just == "left" else w if just == "right" else w / 2)
    return ("box", x0, at[1] - 0.6 * size, x0 + w, at[1] + 0.6 * size)


def leader_shapes(tip, knee, end=None):
    """Draw.leader: its lines, and its arrowhead as a box."""
    d = math.hypot(tip[0] - knee[0], tip[1] - knee[1]) or 1.0
    ux, uy = (tip[0] - knee[0]) / d, (tip[1] - knee[1]) / d
    L = drawing.STYLE["ARROW"]
    hw, bx, by = L * math.tan(math.radians(12)), tip[0] - ux * L, tip[1] - uy * L
    pts = [tip, (bx - uy * hw, by + ux * hw), (bx + uy * hw, by - ux * hw)]
    out = [("seg", tuple(tip), tuple(knee)),
           ("box", min(p[0] for p in pts), min(p[1] for p in pts), max(p[0] for p in pts), max(p[1] for p in pts))]
    return out + ([("seg", tuple(knee), tuple(end))] if end else [])


def callout_shapes(tip, knee, lines, side="right"):
    """Draw.callout: the leader's three shapes, then a box per text line."""
    d = 3.0 if side == "right" else -3.0
    end = (knee[0] + d, knee[1])
    return leader_shapes(tip, knee, end) + [text_box(s, (end[0] + d / 3, knee[1] + i * PITCH),
                                                     just="left" if side == "right" else "right")
                                            for i, s in enumerate(lines)]


def datum_shapes(box_c, tip, base="h"):
    """Draw.datum: the box, the triangle (as a box) and the leg (apex to the facing side's middle)."""
    (u, v), (tx, ty), s, h, b = box_c, tip, 5.0, 2.2, 1.4
    if base == "h":
        apex = (tx, ty - h if v < ty else ty + h)
        tri = ("box", tx - b, min(ty, apex[1]), tx + b, max(ty, apex[1]))
    else:
        apex = (tx - h if u < tx else tx + h, ty)
        tri = ("box", min(tx, apex[0]), ty - b, max(tx, apex[0]), ty + b)
    dx, dy = apex[0] - u, apex[1] - v
    leg = (u + math.copysign(s / 2, dx), v) if abs(dx) > abs(dy) else (u, v + math.copysign(s / 2, dy))
    return [("box", u - s / 2, v - s / 2, u + s / 2, v + s / 2), tri, ("seg", apex, leg)]


def frame_width(tol, ndatums, dia=True):
    """Draw.fcf_width, without a Draw."""
    return 7.0 + max(len(("Ø" if dia else "") + tol) * CH_MM + 3.0, 10.0) + 5.5 * ndatums


def attached_datum_shapes(at, W, side):
    """Draw.fcf's attached datum symbol (FCF_DATUM), for a frame of width W at `at`."""
    y = at[1] + drawing.STYLE["FCF_H"] if side == "below" else at[1]
    return datum_shapes((at[0] + 3.5, y + (drawing.FCF_DATUM if side == "below" else -drawing.FCF_DATUM)),
                        (at[0] + 3.5, y), "h")


def outline_segments(board):
    """The Edge.Cuts outline (cut-outs included) as straight segments, arcs and circles every 2 degrees."""
    out = []

    def sweep(c, r, a0, span):
        n = max(2, int(abs(math.degrees(span)) / 2) + 1)
        pts = [(c.x + r * math.cos(a0 + span * i / n), c.y + r * math.sin(a0 + span * i / n)) for i in range(n + 1)]
        out.extend(zip(pts, pts[1:]))
    for e in board.edges:
        g = lambda k: drawing.P(*drawing.nums(drawing.kid(e, k), 2))
        if e[0] == "gr_line":
            a, b = g("start"), g("end")
            out.append(((a.x, a.y), (b.x, b.y)))
        elif e[0] == "gr_rect":
            a, b = g("start"), g("end")
            cs = [(a.x, a.y), (b.x, a.y), (b.x, b.y), (a.x, b.y)]
            out.extend(zip(cs, cs[1:] + cs[:1]))
        elif e[0] == "gr_circle":
            c, en = g("center"), g("end")
            sweep(c, math.hypot(en.x - c.x, en.y - c.y), 0.0, 2 * math.pi)
        else:
            st, m, en = g("start"), g("mid"), g("end")
            c, r = drawing.arc_centre(st, m, en)
            a0, am, a1 = (math.atan2(q.y - c.y, q.x - c.x) for q in (st, m, en))
            tau = 2 * math.pi
            ccw = (am - a0) % tau < (a1 - a0) % tau
            sweep(c, r, a0, (a1 - a0) % tau if ccw else -((a0 - a1) % tau))
    return out


def outer_loop(segs):
    """-> the segments of the Edge.Cuts loop with the largest box: the board's outer outline."""
    key, up = lambda p: (round(p[0], 3), round(p[1], 3)), {}

    def root(k):
        while up.setdefault(k, k) != k:
            k = up[k]
        return k
    for a, b in segs:
        up[root(key(a))] = root(key(b))
    loops = {}
    for g in segs:
        loops.setdefault(root(key(g[0])), []).append(g)
    span = lambda gs, i: max(p[i] for g in gs for p in g) - min(p[i] for g in gs for p in g)
    return max(loops.values(), key=lambda gs: span(gs, 0) * span(gs, 1))


def slot_tip(h, u):
    """-> where the line from hole h's centre along unit vector u leaves the hole: its circle, or a slot's
    outline (its long axis h.axis)."""
    c, r = (h.pos.x, h.pos.y), h.drill / 2
    lo, hi, e = r, (h.slot or h.drill) / 2, ((h.slot or h.drill) - h.drill) / 2
    ends = [(c[0] + k * e * h.axis[0], c[1] + k * e * h.axis[1]) for k in (-1, 1)] if h.slot else [c, c]
    for _ in range(40 if h.slot else 0):                  # bisect: inside the slot, out of it
        m = (lo + hi) / 2
        lo, hi = (m, hi) if _pt_seg((c[0] + u[0] * m, c[1] + u[1] * m), *ends) < r else (lo, m)
    return (c[0] + u[0] * lo, c[1] + u[1] * lo)


def inside(p, segs):
    """-> whether point p is inside the outline (even-odd: a cut-out is outside)."""
    n = False
    for (ax, ay), (bx, by) in segs:
        if (ay > p[1]) != (by > p[1]) and p[0] < ax + (p[1] - ay) * (bx - ax) / (by - ay):
            n = not n
    return n


def inside_run(a, b, segs, step=0.05):
    """-> the length (mm) of segment a-b that lies inside the outline, sampled every `step`."""
    L = math.hypot(b[0] - a[0], b[1] - a[1])
    n = max(1, int(L / step))
    return sum(inside((a[0] + (b[0] - a[0]) * (i + 0.5) / n, a[1] + (b[1] - a[1]) * (i + 0.5) / n), segs)
               for i in range(n)) * L / n


def outline_hits(segs, x=None, y=None):
    """-> the outline's crossings of the vertical line at x (their y) or the horizontal line at y (their x)."""
    out = []
    for (ax, ay), (bx, by) in segs:
        if y is not None and (ay > y) != (by > y):
            out.append(ax + (y - ay) * (bx - ax) / (by - ay))
        elif x is not None and (ax > x) != (bx > x):
            out.append(ay + (x - ax) * (by - ay) / (bx - ax))
    return out


def _pt_seg(p, a, b):
    dx, dy = b[0] - a[0], b[1] - a[1]
    L = dx * dx + dy * dy
    t = 0.0 if L == 0 else max(0.0, min(1.0, ((p[0] - a[0]) * dx + (p[1] - a[1]) * dy) / L))
    return math.hypot(p[0] - a[0] - t * dx, p[1] - a[1] - t * dy)


def _seg_seg(a, b, c, d):
    o = lambda p, q, r: (q[0] - p[0]) * (r[1] - p[1]) - (q[1] - p[1]) * (r[0] - p[0])
    if o(c, d, a) * o(c, d, b) < 0 and o(a, b, c) * o(a, b, d) < 0:
        return 0.0                                              # they cross
    return min(_pt_seg(a, c, d), _pt_seg(b, c, d), _pt_seg(c, a, b), _pt_seg(d, a, b))


def gap(s, t):
    """The distance between two shapes: 0 when they touch, cross or overlap."""
    if s[0] == "seg" and t[0] == "box":
        s, t = t, s
    if s[0] == "box" and t[0] == "box":
        return math.hypot(max(0.0, s[1] - t[3], t[1] - s[3]), max(0.0, s[2] - t[4], t[2] - s[4]))
    if s[0] == "box":
        x0, y0, x1, y1 = s[1:]
        if any(x0 <= p[0] <= x1 and y0 <= p[1] <= y1 for p in (t[1], t[2])):
            return 0.0
        cs = [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]
        return min(_seg_seg(t[1], t[2], p, q) for p, q in zip(cs, cs[1:] + cs[:1]))
    return _seg_seg(s[1], s[2], t[1], t[2])


# ---------------------------------------------------------------- the draft
# KiCad 10's plot selection for a board with no (pcbplotparams (layerselection)): pcb_plot_params.cpp, plus all copper
DEFAULT_PLOT = ("F.SilkS", "B.SilkS", "F.Mask", "B.Mask", "F.Paste", "B.Paste", "Edge.Cuts")


def plot_layers(root):
    """-> the set of layer names the board's Plot settings export as Gerbers, which `kicad-cli pcb export gerbers
    --board-plot-params` writes.  (setup (pcbplotparams (layerselection 0x...))) is a bit mask of the layer ids in
    the board's (layers) table: bit N is the layer with id N, and the groups are written most significant first,
    so the last one holds bits 0-31.  A board with no layerselection gets KiCad 10's default selection."""
    table = {e[1]: int(e[0]) for e in (drawing.kid(root, "layers") or [])[1:]
             if isinstance(e, list) and len(e) > 1 and e[0].isdigit()}
    sel = drawing.kid(drawing.kid(drawing.kid(root, "setup") or [], "pcbplotparams") or [], "layerselection")
    try:
        mask = int(sel[1].replace("_", ""), 16)
    except (TypeError, ValueError, IndexError):
        return {n for n in table if n.endswith(".Cu")} | set(DEFAULT_PLOT)
    return {n for n, i in table.items() if mask >> i & 1}


class Draft:
    def __init__(self, pcb, preset, today, report):
        self.pcb, self.preset, self.today, self.report = Path(pcb), preset, today, report
        self.name = self.pcb.stem
        try:
            with open(self.pcb, encoding="utf-8", newline="") as fh:
                self.raw = fh.read()
        except OSError as e:
            raise FabError(f"{self.pcb}: {e.strerror or e}")
        t = self.raw.replace("\r\n", "\n")
        self.root = drawing.parse(t)
        self.board = drawing.Board(t)
        gate(self.board, t)
        self.fx = facts.read(self.root)
        self.lib = spec.load_library(self.pcb.parent)
        if preset not in self.lib.presets:
            raise FabError(f"no preset {preset!r}; the presets are: {', '.join(sorted(self.lib.presets))}")
        self.bfacts = spec.board_facts(self.pcb)
        self.checks, self.geometry = [], {}
        self.rev = title_fields(self.root).get("rev", "TBD")
        self.groups = self.drill_groups()
        self.spec_table = self.make_spec()
        self.sp = spec.resolve(self.lib, self.spec_table, self.bfacts)
        for w in dict.fromkeys(self.sp.warnings):
            report(f"spec: {w}")
        self.note_no = {n.id: n.number for n in self.sp.notes}
        bb = self.board.edge_bbox
        self.tx = max(TABLE_X, float(math.ceil(bb[2] + MARGIN[2])))

    def note(self, *ids):
        """'NOTE {note['id']}' for the first of `ids` that is shown, else '': the drawing prints the
        note's number, so the citation follows renumbering."""
        i = next((i for i in ids if i in self.note_no), None)
        return f"NOTE {{note['{i}']}}" if i else ""

    def silk(self, layer):
        """True if the board has any item on silkscreen `layer` ("F.SilkS")."""
        return re.search(r'\(layer\s+"' + re.escape(layer) + r'"\s*(?:knockout\s*)?\)', self.raw) is not None

    def shown(self, oid):
        try:
            return self.sp.shown(oid)
        except (KeyError, AttributeError, TypeError):
            return None

    # ------------------------------------------------------------ holes
    def drill_groups(self):
        groups = {}
        for h in self.fx["holes"]():
            k = (h.via, h.plated, round(h.drill, 4), round(h.slot, 4) if h.slot else None)
            groups.setdefault(k, []).append(h)
        keys = sorted(groups, key=lambda k: (k[2], k[3] or 0, not k[0], not k[1]))
        pads = [k for k in keys if not k[0]]
        vias = [k for k in keys if k[0]]
        if len(pads) > len(TAG_LETTERS):
            raise FabError(f"{len(pads)} hole sizes: more than the {len(TAG_LETTERS)} tag letters")
        tags = dict(zip(pads, TAG_LETTERS))
        tags.update({k: "V" if len(vias) == 1 else f"V{i + 1}" for i, k in enumerate(vias)})
        return [(tags[k], k, groups[k]) for k in keys]

    def make_spec(self):
        values = {}
        pv = self.lib.presets[self.preset].get("values") or {}
        req = set(self.lib.presets[self.preset].get("required") or [])
        for opt in self.lib.options:
            found, v = spec._from_board(opt, self.bfacts, [])
            if not found or opt["id"] not in pv or pv[opt["id"]] == v:
                continue
            if opt["id"] in req:
                self.report(f"spec: the board says {opt['label']} = {spec.shown_value(opt, v)}, but preset "
                            f"{self.preset} requires {spec.shown_value(opt, pv[opt['id']])}; kept the preset's "
                            "(override it in the Spec dialog if the board is right)")
            else:
                values[opt["id"]] = v
        ids = {o["id"] for o in self.lib.options}
        base = spec.resolve(self.lib, {"preset": self.preset}, self.bfacts).values
        for oid, kind in (("mask_colour", "mask"), ("legend_colour", "silk")):    # no from_board: the stack-up's colour
            col = next((s.colour for s in self.fx["stackup"] if kind in (s.type or "").lower() and s.colour), None)
            opt = self.lib.option(oid) if oid in ids else None
            if not col or opt is None or opt["type"] != "choice":
                continue
            v = next((c["value"] for c in opt["choice"] if spec._norm(col) in (spec._norm(c["value"]),
                      spec._norm(c.get("label", "")))), None)
            if v is None:
                self.report(f"spec: the board's {kind} colour {col!r} matches no {opt['label']} choice")
            elif v != base.get(oid):
                if oid in req:
                    self.report(f"spec: the board's {kind} colour is {col}, but preset {self.preset} requires "
                                f"{spec.shown_value(opt, base.get(oid))}; kept the preset's")
                else:
                    values[oid] = v
        vias = [t for t, k, _ in self.groups if k[0]]
        if len(vias) > 1 and "via_tags" in ids:
            values["via_tags"] = "TAGS " + ", ".join(vias)
        for k, v in (("datum_bc", "DATUMS B AND C: TBD."), ("profile_tol", "TBD"),
                     ("position_tol", "TBD")):          # profile_tol_half follows profile_tol (spec.py)
            if k in ids and k not in pv:        # the preset's own value wins
                values.setdefault(k, v)
        return {"preset": self.preset, "values": values}

    # ------------------------------------------------------------ sections
    def head(self):
        return (f"# fabrication/fab_drawing.toml for {self.name}: drafted by fabspec {__version__} on "
                f"{self.today}\n# from preset {self.preset}. Format: FORMAT.md in the fabspec plugin.\n"
                "# Finish it by hand: the TODO items (datums B and C, the position and profile frames,\n"
                "# the hole tags), the TBD title-block fields and the TBD [spec.values] (datums,\n"
                "# tolerances). Every number the drawing quotes is guarded by a check below, so a board\n"
                "# change the drawing doesn't follow stops the run.\n")

    def title(self):
        tf = title_fields(self.root)
        co = tf.get("company", "")
        c1 = tf.get("comment1") or (tf["title"] if tf.get("title", "PRINTED WIRING").upper() != "PRINTED WIRING"
                                    else self.name.replace("_", " "))
        tb = {
            "title": ("PRINTED WIRING", ""),
            "company": (co if co.upper().startswith("BOARD") else "BOARD", "second title line"),
            "comment1": (c1.upper(), "third title line"),
            "date": (tf.get("date", self.today), ""),
            "rev": (self.rev, ""),
            "comment2": (tf.get("comment2", "TBD"), "DWG NO"),
            "comment3": (self.today, "last modified"),
            "comment4": (tf.get("comment4", "TBD"), "hardware class (GSFC 500-PG-8700.2.5G entry 15)"),
            "comment5": (f"{self.name}_FAB_DRAWING.pdf", "drawing file"),
            "comment6": (tf.get("comment6", "TBD"), "designer"),
            "comment7": (tf.get("comment7", "TBD"), "checker"),
            "comment8": (tf.get("comment8", "TBD"), "mechanical engineer"),
            "comment9": (tf.get("comment9", "TBD"), "PDL"),
        }
        out = ["[title_block]"]
        for k, (v, c) in tb.items():
            out.append(f"{k} = {q(v)}" + (f"   # {c}" if c else ""))
        return "\n".join(out) + "\n"

    def outline(self):
        """-> sheet-1 items for the outline: overall size, radii, chamfers, diameters."""
        b, G, its, todo = self.board, self.geometry, [], []
        bb, C = b.edge_bbox, b.centre
        ends = []

        def callout(tip, knee, text, side):     # record its shapes; where a right-side callout's text ends (Draw.callout)
            self.mark(text, callout_shapes(tip, knee, [text], side))
            if side == "right":
                ends.append(knee[0] + 4 + len(text) * CH_MM)
        cuts = b.circles("Edge.Cuts")
        w, h = bb[2] - bb[0], bb[3] - bb[1]
        ring = next((c for c in reversed(cuts) if abs(2 * c.r - w) < 1e-3 and abs(2 * c.r - h) < 1e-3
                     and abs(c.c.x - C.x) < 1e-3 and abs(c.c.y - C.y) < 1e-3), None)
        lines = self.fx["edge_lines"]
        slanted = [ln for ln in lines if abs(ln.b.x - ln.a.x) > 1e-3 and abs(ln.b.y - ln.a.y) > 1e-3]
        chamfers = [ln for ln in slanted if abs(abs(ln.b.x - ln.a.x) - abs(ln.b.y - ln.a.y)) < 1e-3]
        g = "outline_dims"
        if ring is not None:
            G["R"] = "(X1 - X0) / 2"
            its.append(item(1, {"type": "callout", "group": g, "tip": "polar(C, R, -45)",
                                "knee": "polar(C, R + 8, -45)", "side": "right",
                                "text": "Ø{inch(2 * R)} [{2 * R:.2f}]"}, ["board outline diameter"]))
            callout(drawing.polar(C, ring.r, -45), drawing.polar(C, ring.r + 8, -45),
                    f"Ø{drawing.inch(2 * ring.r)} [{2 * ring.r:.2f}]", "right")
        else:
            its.append(item(1, {"type": "hdim", "group": g, "x0": "X0", "x1": "X1", "y_feat": "Y0",
                                "y_line": "Y0 - 12", "label": "{inch(X1 - X0)}"}, ["overall size"]))
            its.append(item(1, {"type": "vdim", "group": g, "x_feat": "X1", "y0": "Y0", "y1": "Y1",
                                "x_line": "X1 + 12", "label": "{inch(Y1 - Y0)}"}))
            X0, Y0, X1, Y1 = bb                  # Draw.hdim and Draw.vdim: a leader may cross them
            hl, vl = drawing.inch(w), drawing.inch(h)
            self.mark("overall size", [("seg", (x, Y0 - 0.8), (x, Y0 - 13.2)) for x in (X0, X1)]
                      + [("seg", (X1 + 0.8, y), (X1 + 13.2, y)) for y in (Y0, Y1)]
                      + [("seg", (X0, Y0 - 12), (X1, Y0 - 12)), ("seg", (X1 + 12, Y0), (X1 + 12, Y1)),
                         text_box(hl, ((X0 + X1) / 2, Y0 - 13.8)),
                         ("box", X1 + 10.4 - 0.96, (Y0 + Y1 - len(vl) * CH_MM) / 2, X1 + 10.4 + 0.96,
                          (Y0 + Y1 + len(vl) * CH_MM) / 2)], dim=True)
        if len(slanted) > len(chamfers):
            todo.append("TODO: the outline has edges that are neither square nor 45-degree chamfers: dimension "
                        "the profile, or tolerance it with the profile frame below and refer to the Edge_Cuts Gerber.")
        k = 0
        arcs = b.edge_arcs
        radii = []
        for a in arcs:
            if not any(abs(a.r - r) < 1e-3 for r in radii):
                radii.append(a.r)
        for n, r in enumerate(radii, 1):
            same = [i for i, a in enumerate(arcs) if abs(a.r - r) < 1e-3]
            i = max(same, key=lambda i: (arcs[i].mid.x - C.x) - 0.5 * (arcs[i].mid.y - C.y))
            a, nm = arcs[i], f"A{n}"
            G[nm] = f"edge_arcs[{i}]"
            v = a.mid - C                  # outward from the board centre (a fillet's centre is outside)
            L = math.hypot(v.x, v.y)
            d = v * (1 / L) if L > 1e-9 else drawing.P(0.7071, -0.7071)
            off = d * (7 + 5 * k)
            k += 1
            knee = f"{nm}.mid + P({n4(off.x)}, {n4(off.y)})"
            kx, ky = a.mid.x + off.x, a.mid.y + off.y
            if d.x > 0 and abs(d.x) >= abs(d.y):       # right side: the text goes beyond the vdim
                knee = (f"P(max({nm}.mid.x + {n4(off.x)}, X1 + {VDIM_CLEAR:g}), "     # and clear of its label
                        f"{nm}.mid.y + {n4(min(off.y, -8.0))})")
                kx, ky = max(kx, bb[2] + VDIM_CLEAR), a.mid.y + min(off.y, -8.0)
            cnt = f"{len(same)}X " if len(same) > 1 else ""
            self.checks.append((f"sum(1 for a in edge_arcs if abs(a.r - {nm}.r) < 1e-3) == {len(same)}",
                                f"the {cnt}R callout"))
            its.append(item(1, {"type": "callout", "group": g, "tip": f"{nm}.mid",
                                "knee": knee,
                                "side": "right" if d.x >= -1e-6 else "left",
                                "text": cnt + f"R{{inch({nm}.r)}} [{{{nm}.r:.2f}}]"}))
            callout(a.mid, (kx, ky), cnt + f"R{drawing.inch(a.r)} [{a.r:.2f}]", "right" if d.x >= -1e-6 else "left")
        legs = []
        for ln in chamfers:
            if not any(abs(abs(ln.b.x - ln.a.x) - L) < 1e-3 for L in legs):
                legs.append(abs(ln.b.x - ln.a.x))
        for n, L in enumerate(legs, 1):
            same = [i for i, ln in enumerate(lines) if ln in chamfers and abs(abs(ln.b.x - ln.a.x) - L) < 1e-3]
            mid = lambda i: (lines[i].a + lines[i].b) * 0.5
            i = max(same, key=lambda i: (mid(i).x - C.x) + (mid(i).y - C.y))
            nm, m_ = f"CH{n}", mid(i)
            G[nm] = f"edge_lines[{i}]"
            G[f"L_{nm}"] = f"abs({nm}.b.x - {nm}.a.x)"
            sx, sy = (1 if m_.x >= C.x else -1), (1 if m_.y >= C.y else -1)
            off = 5 + 5 * k
            k += 1
            cnt = f"{len(same)}X " if len(same) > 1 else ""
            self.checks.append((f"sum(1 for e in edge_lines if abs(abs(e.b.x - e.a.x) - L_{nm}) < 1e-3 and "
                                f"abs(abs(e.b.y - e.a.y) - L_{nm}) < 1e-3) == {len(same)}", f"the {cnt}chamfer callout"))
            its.append(item(1, {"type": "callout", "group": g, "tip": f"({nm}.a + {nm}.b) * 0.5",
                                "knee": f"({nm}.a + {nm}.b) * 0.5 + P({sx * off}, {sy * off})" if sx < 0 else
                                f"P(max(({nm}.a.x + {nm}.b.x) / 2 + {off}, X1 + {VDIM_CLEAR:g}), ({nm}.a.y + {nm}.b.y) / 2 + {sy * off})",
                                "side": "right" if sx > 0 else "left",
                                "text": cnt + f"{{inch(L_{nm})}} [{{L_{nm}:.2f}}] X 45°"}))
            callout(m_, (m_.x + sx * off, m_.y + sy * off) if sx < 0 else (max(m_.x + off, bb[2] + VDIM_CLEAR), m_.y + sy * off),
                    cnt + f"{drawing.inch(L)} [{L:.2f}] X 45°", "right" if sx > 0 else "left")
        holes = [c for c in cuts if c is not ring]
        dias = []
        for c in holes:
            if not any(abs(c.r - r) < 1e-3 for r in dias):
                dias.append(c.r)
        for n, r in enumerate(dias, 1):
            same = [i for i, c in enumerate(cuts) if c is not ring and abs(c.r - r) < 1e-3]
            nm = f"K{n}"
            G[nm] = f"circles('Edge.Cuts')[{same[0]}]"
            cnt = f"{len(same)}X " if len(same) > 1 else ""
            self.checks.append((f"sum(1 for c in circles('Edge.Cuts') if abs(c.r - {nm}.r) < 1e-3) == "
                                f"{len(same) + (1 if ring is not None and abs(ring.r - r) < 1e-3 else 0)}",
                                f"the {cnt}cut-out callout"))
            its.append(item(1, {"type": "callout", "group": g, "tip": f"polar({nm}.c, {nm}.r, -45)",
                                "knee": f"P(X1 + {VDIM_CLEAR:g}, Y0 + {6 + 6 * (n - 1)})", "side": "right",
                                "text": cnt + f"Ø{{inch(2 * {nm}.r)}} [{{2 * {nm}.r:.2f}}] CUT-OUT"},
                                ["cut-out in the outline"] if n == 1 else None))
            k0 = cuts[same[0]]
            callout(drawing.polar(k0.c, k0.r, -45), (bb[2] + VDIM_CLEAR, bb[1] + 6 + 6 * (n - 1)),
                    cnt + f"Ø{drawing.inch(2 * r)} [{2 * r:.2f}] CUT-OUT", "right")
        self.corner = max(radii + legs, default=0.0)       # the biggest corner feature: chamfer leg or arc radius
        if ends:                         # the table column starts clear of the widest callout text
            self.tx = max(self.tx, float(math.ceil(max(ends) + 2)))
        return its, todo

    def drill_table(self):
        rows, n_pl, n_np, todo = [], 0, 0, []
        # the via note that prints follows the via protection setting, so cite whichever of the three prints,
        # or their parent (the drill note) when each of them is switched off by hand
        vias = ("vias_open", "vias_protected", "vias_mask", "drill")
        vnote = (f"NOTE {{note[{', '.join(repr(i) for i in vias)}]}}" if any(i in self.note_no for i in vias)
                 else self.note("drill"))
        for tag, (via, plated, d, slot), hs in self.groups:
            n = len(hs)
            n_pl, n_np = n_pl + (n if plated else 0), n_np + (0 if plated else n)
            kinds = sorted({h.kind for h in hs if h.via and h.kind != "through"})
            if via:
                rem = ("VIAS" if not kinds else " / ".join(k.upper() for k in kinds) + " VIAS") + (
                    f", {vnote}" if vnote else "")
                tol = VIA_TOL
            else:
                rem, tol = remark(hs), PTH_TOL if plated else NPTH_TOL
            if kinds:
                todo.append(f"TODO: tag {tag} holds {', '.join(kinds)} vias: give their layer span (from-to) "
                            "in REMARKS and in a note, and check the drill files carry them.")
            if slot:
                todo.append(f"TODO: tag {tag} is a slot ({size_text(d, slot)}): check the fab reads it from the "
                            "drill file, and dimension it if it locates anything.")
            same_d_slot = any(k[2] == d and k[0] == via and k[1] == plated and k[3] != slot
                              for _, k, _ in self.groups)
            sl = "" if not (slot or same_d_slot) else (f", slot={n4(slot)}" if slot else ", slot=False")
            self.checks.append((f"count_holes({n4(d)}, plated={plated}, via={via}{sl}) == {n}",
                                f"drill table, tag {tag}"))
            rows.append([tag, size_text(d, slot), tol, "YES" if plated else "NO", str(n), "DRILL FILE", rem])
        if not rows:
            return [], 0.0, ["TODO: the board has no drilled holes, so there is no drill table."]
        self.checks.append((f"sum(1 for h in holes() if h.plated) == {n_pl} and "
                            f"sum(1 for h in holes() if not h.plated) == {n_np}", "drill table footer"))
        hdr = ["TAG", "HOLE Ø", "TOLERANCE", "PLATED", "QTY", "LOCATION", "REMARKS"]
        ws = col_widths(hdr, rows)
        if self.tx + sum(ws) > BORDER[2] - 1:
            self.report(f"drill table: {sum(ws)} mm wide at x {self.tx:g}: it crosses the border; move or narrow it")
        it = item(1, {"type": "table", "group": "drill_table", "at": ["TX", TABLE_Y], "title": "DRILL TABLE",
                      "cols": [[h, w] for h, w in zip(hdr, ws)], "rows": rows,
                      "footer": f"{n_pl} PLATED HOLES, {n_np} NON-PLATED. SIZES ARE DRILL-FILE (FINISHED) SIZES."},
                  ["drill table: one row per size; each QTY is guarded by a check"])
        bottom = TABLE_Y + ROW_H * (len(rows) + 1) + drawing.TABLE_FOOTER      # table_bottom() in the toml
        return [it], bottom, todo

    def stackup(self, top, below_drill_table):
        st = self.fx["stackup"]
        if not st:
            return [], ["TODO: the board has no stack-up table (Board Setup > Physical Stackup): draw the stack-up."]
        cu = [s for s in st if s.type == "copper"]
        self.checks.append((f"copper_layers == {len(cu)}", "stack-up layers"))
        n_mask, n_mat = self.note("solder_mask"), self.note("material")
        layers, ncu, nd, first, last, warn = [], 0, 0, None, None, []
        words = {}                       # the expression each board-fact label uses -> the words it prints

        def E(expr, value):              # a label part that follows Board Setup (the names: FORMAT.md)
            words[expr] = value
            return expr

        for s in st:
            t = (s.type or "").lower()
            if "silk" in t or "paste" in t:
                continue
            if "mask" in t:
                sm = self.shown("mask_colour")
                col = (sm or s.colour or "").upper()          # the spec's, as the notes say
                lab = E("{mask_colour + ' ' if mask_colour else ''}", (col + " ") if col else "") + "SOLDER MASK" + (
                    f", {n_mask}" if n_mask else "")
                layers.append({"h": 3.0, "fill": "cross_hatch", "labels": [lab]})
                if s.colour and sm and s.colour.lower() not in sm.lower() and s.colour not in warn:
                    warn.append(s.colour)
                    self.report(f"stack-up: the board's mask colour is {s.colour}, the spec's is {sm}: "
                                "set mask_colour in the Spec dialog if the board is right")
            elif t == "copper":
                ncu += 1
                side = " PRIMARY" if ncu == 1 else " SECONDARY" if ncu == len(cu) else ""
                if first is None:
                    first = len(layers)
                last = len(layers)
                th = (E("{oz_text(coppers[%d].thickness)}" % (ncu - 1), facts.oz_text(s.thickness)) + " OZ CU"
                      if s.thickness else "CU, TBD OZ")
                layers.append({"h": 3.0, "fill": "solid", "labels": [f"L{ncu}{side}: {th}"]})
            else:
                d = f"dielectrics[{nd}]"
                nd += 1
                mat = (E("{(%s.material or 'TBD').upper()}" % d, (s.material or "TBD").upper()) + " "
                       + E("{%s.type.upper()}" % d, t.upper()))
                labs = [mat + (f", {n_mat}" if n_mat else "")]
                if s.thickness:
                    labs.append(E("{inch(%s.thickness)} [{%s.thickness:.2f}]" % (d, d),
                                  f"{drawing.inch(s.thickness)} [{s.thickness:.2f}]") + " NOM")
                big = s.thickness and s.thickness >= 0.5 and len(cu) <= 4
                layers.append({"h": 14.0 if big else 6.0, "fill": "hatch", "labels": labs})
        legend, up = [], []
        fin = self.shown("finish")
        if fin:
            legend += ["FINISH: " + E("{finish}", fin) + ",", self.note("finish")]
        lg = self.shown("legend_colour")
        if lg and self.sp.values.get("legend_colour") != "none":    # a LEGEND line on each side with legend items
            ink = ["LEGEND: " + E("{legend_colour}", lg) + ",", self.note("legend")]
            if self.silk("F.SilkS"):
                up += ink
            if self.silk("B.SilkS"):
                legend += ink
        legend, up = [x for x in legend if x], [x for x in up if x]
        # The stack-up hangs MARGIN[1] (the top margin, 16 mm) below the drill table's bottom (DT_BOTTOM,
        # from the table's own rows: table_bottom), and the legend_primary labels push its title up.
        gap = MARGIN[1] + len(up) * PITCH
        y0 = top + gap
        # The layer text keeps MARGIN[0] (10 mm) from the border: the stack-up moves left of TX + 22 as far as
        # the longest label needs.
        width = 18.0
        def label(t):                    # the label as printed, but for its note numbers
            for expr, value in words.items():
                t = t.replace(expr, value)
            return printed(t)
        longest = max(len(label(t)) for t in [lb for ly in layers for lb in ly["labels"]] + legend + up)
        dx = min(22.0, BORDER[2] - MARGIN[0] - self.tx - width - 10.0 - longest * CH_MM)
        if dx < 0:
            self.report(f"stack-up: its layer text ({longest} characters) does not fit between x {self.tx:g} and the "
                        f"border; shorten the labels or move the table column")
            dx = 0.0
        fields = {"type": "stackup", "group": "stackup",
                  "at": [f"TX + {n4(dx)}", f"DT_BOTTOM + {n4(gap)}" if below_drill_table else y0],
                  "title": "STACK-UP (NOT TO SCALE)", "width": width, "layers": layers}
        if legend:
            fields["legend"] = {"labels": legend}
        if up:
            fields["legend_primary"] = {"labels": up}
        if first is not None and self.fx["thickness"]:    # an expression: a Board Setup change flows through
            fields["thickness"] = {"label": "{inch(thickness)} [{thickness:.2f}]", "from": first, "to": last + 1}
        if first is not None:
            fields["datum"] = {"letter": "A", "at": first, "label": "PRIMARY SIDE"}
        y, lab = y0, y0 - 1.0          # where drawing.Draw.stackup ends (labels run below short layers)
        for ly in layers:
            lab = max(y + ly["h"] / 2, lab) + len(ly["labels"]) * PITCH + 1.5
            y += ly["h"]
        end = max(y, lab) + (max(y + 1.0, lab) - y + len(legend) * PITCH if legend else 0)
        if end > TITLE_BLOCK[1] - 2:
            self.report(f"stack-up: it ends at y {end:.0f} mm, into the title block (y {TITLE_BLOCK[1]:g}): "
                        "move it or shorten its layers")
        self.stack_end = end
        return [item(1, fields, ["stack-up from the board's Physical Stackup, top to bottom"])], []

    def view_title_x(self, n):
        """-> the toml expression for VT, the x the view titles are centred on: the view's centre C.x, plus
        a fixed offset to the right when a title wider than the board would reach into the notes column
        (its left edge then keeps MARGIN[0] from the column, as the placement gate keeps the view itself).
        The offset is a number, so the titles still follow a moved board.  Reports when the shifted
        titles would run into the table column instead."""
        half = max(len(t) * drawing.CH * size for t, size in (
            ("PRIMARY SIDE (LAYER 1)", drawing.STYLE["VIEW"]), ("SCALE 1:1", drawing.STYLE["TXT"]),
            (f"SECONDARY SIDE (LAYER {n})", drawing.STYLE["VIEW"]),
            ("VIEWED FROM THE PRIMARY SIDE, SCALE 1:1", drawing.STYLE["TXT"]))) / 2
        left = NOTES_X[1] + MARGIN[0] + half
        shift = max(0.0, left - self.board.centre.x)
        self.vt = self.board.centre.x + shift            # the samples' spot search clears the titles
        if self.board.centre.x + shift + half > self.tx and not getattr(self, "_vt_said", False):
            self._vt_said = True                         # render() runs more than once per draft
            self.report(f"view titles: the widest is {2 * half:.0f} mm; between the notes column (x "
                        f"{NOTES_X[1]:g}) and the tables (x {self.tx:g}) there is not room: "
                        "shorten the titles or move the board")
        return f"C.x + {n4(shift)}" if shift else "C.x"

    def ddt(self):
        nm = self.name
        cu = sorted([s.name for s in self.fx["stackup"] if s.type == "copper"],
                    key=lambda s: (s != "F.Cu", s == "B.Cu", int(re.sub(r"\D", "", s) or 0)))
        if not cu:
            cu = ["F.Cu", "B.Cu"]
        std = []
        for i, c in enumerate(cu, 1):
            where = "PRIMARY" if c == "F.Cu" else "SECONDARY" if c == "B.Cu" else "INNER"
            std.append((f"{nm}-{c.replace('.', '_')}.gbr", f"{where} COPPER (L{i})", c))
        std += [(f"{nm}-F_Mask.gbr", "PRIMARY SOLDER MASK", "F.Mask"),
                (f"{nm}-B_Mask.gbr", "SECONDARY SOLDER MASK", "B.Mask"),
                (f"{nm}-F_Silkscreen.gbr", "PRIMARY LEGEND", "F.SilkS"),
                (f"{nm}-B_Silkscreen.gbr", "SECONDARY LEGEND", "B.SilkS"),
                (f"{nm}-F_Paste.gbr", "PRIMARY PASTE (REFERENCE ONLY)", "F.Paste"),
                (f"{nm}-B_Paste.gbr", "SECONDARY PASTE (REFERENCE ONLY)", "B.Paste"),
                (f"{nm}-Edge_Cuts.gbr", "BOARD OUTLINE", "Edge.Cuts"),
                (f"{nm}-User_Comments.gbr", "FABRICATION NOTES", "Cmts.User"),
                (f"{nm}-User_Drawings.gbr", "DRAWING (DIMS, DATUMS, TABLES)", "Dwgs.User"),
                (f"{nm}-PTH.drl", "PLATED HOLES (DRILL)", None), (f"{nm}-NPTH.drl", "NON-PLATED HOLES (DRILL)", None),
                (f"{nm}-job.gbrjob", "GERBER JOB FILE", None), (f"{nm}.d356", "IPC-D-356 NETLIST", None)]
        gdir = self.pcb.parent / "fabrication" / "gerbers"
        have = sorted(p.name for p in gdir.iterdir() if p.is_file()) if gdir.is_dir() else []
        if have:               # only the fabrication set: no courtyard, fab, adhesive or drill-map layers
            std = [r for r in std if r[0] in have]
        else:                  # Generate exports what the Plot settings select: so does the table
            plotted = plot_layers(self.root)
            std = [r for r in std if r[2] is None or r[2] in plotted]
        rows = [[f, d, self.rev] for f, d, _ in std]
        if self.pcb.with_suffix(".kicad_sch").is_file():
            rows.append([f"{nm}.pdf", "SCHEMATIC", self.rev])
        rows.append(["MICD", "MECHANICAL INTERFACE CONTROL DRAWING", "TBD"])
        hdr = ["FILE / DOCUMENT", "DESCRIPTION", "REV"]
        ws = col_widths(hdr, rows)
        src = ("the files in fabrication/gerbers/" if have else
               "the Gerber layers the board's Plot settings export, and the drill, job and netlist files a "
               "default export writes")
        return item(2, {"type": "table", "group": "ddt", "at": ["TX", TABLE_Y], "title": "DESIGN DATA TABLE",
                        "cols": [[h, w] for h, w in zip(hdr, ws)], "rows": rows},
                    [f"design data table: {src}; the zip takes its file cells when there is no README.txt"])

    def todo_items(self):
        """Commented-out items, ready to use: datums B and C, the frames, one hole tag per drill row (off
        the board, its leader to a hole). Datum C's sample when there is no hole, the profile and position
        frame samples, then the hole tags, go to the first spot clear of everything placed before them
        (free_spot)."""
        b, refs = self.board, ref_counts(self.root)
        X0, Y0, X1, Y1 = b.edge_bbox
        out = ["# ------------------------------------------------------------------ TODO (sheet 1)\n",
               "# Ready-to-use items: uncomment, check the positions, and fill the TBD [spec.values].\n"]
        np_ = [h for _, k, hs in self.groups if not k[0] and not k[1] for h in hs if h.slot is None]
        cand = np_ or [h for _, k, hs in self.groups if not k[0] for h in hs if h.slot is None]      # round holes only
        self.segs = outline_segments(b)
        hb = None
        if cand:
            hb = min(cand, key=lambda h: h.pos.x + h.pos.y)
            hc = max(cand, key=lambda h: h.pos.y - h.pos.x)
            eb, ec = hole_expr(hb, b, refs), hole_expr(hc, b, refs)
            out.append(item(1, {"type": "datum", "group": "datums", "letter": "B", "box": f"P(X0 - 8, {eb}.y)",
                                "tip": f"{eb} + P(-{n4(hb.drill / 2)}, 0)", "base": "v"},
                                ["datum B (sample: the hole nearest the top left); set datum_bc to match. The position "
                                 "frame carries datum B's symbol: this one is drawn only while that frame is off"],
                            off=True))
            out.append(item(1, {"type": "datum", "group": "datums", "letter": "C", "box": f"P(X0 - 8, {ec}.y)",
                                "tip": f"{ec} + P(-{n4(hc.drill / 2)}, 0)", "base": "v"},
                                ["datum C (sample: the hole nearest the bottom left)"], off=True))
            # the triangle's base on the hole's outline, outside it (#76); only C is marked here: B's stand-in is
            # drawn only while the position frame, placed after this, is off, so it is marked after that frame
            self.mark("datum C", datum_shapes((X0 - 8, hc.pos.y), (hc.pos.x - hc.drill / 2, hc.pos.y), "v"))
        else:
            spots = self.datum_c_spots()
            out.append(item(1, {"type": "datum", "group": "datums", "letter": "B", "box": "P(X0 - 8, C.y)",
                                "tip": "P(X0, C.y)", "base": "v"},
                            ["datum B on the left edge"] + ([] if spots else
                             ["no feature for datum C: a round board needs a clocking feature (a hole or a slot): "
                              "add one and name it in datum_bc"]), off=True))
            self.mark("datum B", datum_shapes((X0 - 8, b.centre.y), (X0, b.centre.y), "v"))
            if spots:
                sp, why = self.free_spot("datum C sample", spots)
                cx = lambda x: "C.x" if abs(x - b.centre.x) < 5e-5 else f"C.x {'+' if x > b.centre.x else '-'} {n4(abs(x - b.centre.x))}"
                out.append(item(1, {"type": "datum", "group": "datums", "letter": "C", "box": f"P({cx(sp['x'])}, Y1 + {sp['dy']:g})",
                                    "tip": f"P({cx(sp['x'])}, Y1)", "base": "h"},
                                ["datum C on the bottom edge"] + ([why] if why else []), off=True))
                self.mark("datum C", sp["shapes"])
        self.mark("footprint graphics outside the outline", drawing.overhang(self.root, b.edge_bbox, SHEET1_LAYERS))
        prof = []
        if hb is not None:          # datums B and C are holes: the frames refer to datum features, not to the profile they sit on
            # The profile sample: a one-line callout with its frame 1 mm under it (issue 73).
            sp, why = self.free_spot("profile sample", self.profile_spots())
            self.mark("the profile sample", sp["shapes"] + sp["leaders"])
            prof = [item(1, {"type": "callout", "group": "fcf", "tip": self.rel(sp["tip"]), "knee": self.rel(sp["knee"]),
                             "side": sp["side"], "text": PROFILE_TEXT},
                         [f"profile frame: tol follows profile_tol; {sp['family']}"] + ([why] if why else []), off=True),
                    item(1, {"type": "fcf", "group": "fcf", "at": self.rel(sp["at"]), "symbol": "profile",
                             "tol": "{profile_tol}", "datums": ["A", "B", "C"], "dia": False}, off=True)]
            # the position unit: the frame with datum B attached, one leader to B's hole
            sp, why = self.free_spot("position frame sample", self.position_spots(hb))
            self.mark("the position frame sample", sp["shapes"] + sp["leaders"])
            self.mark("datum B", datum_shapes((X0 - 8, hb.pos.y), (hb.pos.x - hb.drill / 2, hb.pos.y), "v"))   # #90: B's stand-in, drawn while the frame is off
            r = hb.drill / 2
            u = (sp["tip"][0] - hb.pos.x, sp["tip"][1] - hb.pos.y)
            out.append(item(1, {"type": "fcf", "group": "fcf", "at": self.rel(sp["at"]), "symbol": "position",
                                "tol": "{position_tol}", "datums": ["A"], "datum": "B", "datum_side": sp["side"]},
                                ["position frame on datum B's hole (Ø" + f"{2 * r:.2f}" + "); tol follows position_tol; "
                                 "datum A only: a datum feature does not reference itself. It carries datum B's symbol "
                                 "(ASME Y14.5 (datum feature symbol attached to a feature control frame)). For datum "
                                 "holes B and C: if datum_bc names another feature as B, delete this frame and its "
                                 f"leader, and put datum B's own symbol on that feature; {sp['family']}"]
                                + ([why] if why else []), off=True))
            lead = {"type": "leader", "group": "fcf", "tip": f"{eb} + P({n4(u[0])}, {n4(u[1])})", "knee": self.rel(sp["knee"])}
            if sp["end"]:
                lead["end"] = self.rel(sp["end"])
            out.append(item(1, lead, off=True))
        tags = []
        for tag, k, hs in self.groups:          # the hole tags, last: off the board, one leader in (#77)
            sp, why = self.free_spot(f"hole tag {tag}", self.tag_spots(hs))
            self.mark(f"hole tag {tag}", sp["shapes"] + sp["leaders"])
            (cx, cy), t = sp["hole"][0], sp["tip"]
            tags.append(item(1, {"type": "tag", "group": "hole_tags", "text": tag, "at": self.rel(sp["at"])},
                             [f"hole tag {tag} ({size_text(k[2], k[3])}), on one sample hole; {sp['family']}"]
                             + ([why] if why else []), off=True))
            tags.append(item(1, {"type": "leader", "group": "hole_tags", "knee": self.rel(sp["knee"]),
                                 "tip": f"{hole_expr(sp['h'], b, refs)} + P({n4(t[0] - cx)}, {n4(t[1] - cy)})"}, off=True))
        return out + prof + tags

    def mark(self, what, shapes, dim=False):
        """Record shapes the draft puts on sheet 1, for the samples' spot search (a leader may cross a
        dimension: `dim`)."""
        self.marks += [(s, what, dim) for s in shapes]

    def free_spot(self, what, spots):
        """-> (the first of `spots` whose shapes keep CLEAR from every mark, the notes column, the table
        column down to its tables' end, the title block, the sheet 1b notes area under the view and the sheet
        border, and whose leaders run inside the outline no more than the spot's `inside` mm (0 when
        absent), None); when no spot does, (the first spot, a comment saying so), and the report says
        so too. A leader shape and a mark that both
        end on the spot's `hole` (centre, r), such as a hole tag's leader, keep only SAME_HOLE: two
        leaders on one hole meet there."""
        B, Y1 = BORDER, self.board.edge_bbox[3]
        zones = [("box", B[0], B[1], NOTES_X[1], B[3]), ("box", self.tx, B[1], B[2], self.tables_end),
                 ("box", *TITLE_BLOCK), ("box", SHEET1B_X, math.ceil(Y1 + MARGIN[3] + 4), TITLE_BLOCK[0] - 3, B[3])]
        inside = lambda s: all(B[0] + CLEAR <= x <= B[2] - CLEAR and B[1] + CLEAR <= y <= B[3] - CLEAR
                               for x, y in ([s[1], s[2]] if s[0] == "seg" else [s[1:3], s[3:5]]))
        for sp in spots:
            body, lead, hole = sp["shapes"], sp["leaders"], sp.get("hole")

            def need(s, m):
                ends = lambda t: hole and (min(math.dist(hole[0], t[1]), math.dist(hole[0], t[2])) if t[0] == "seg"
                                           else math.hypot(max(t[1] - hole[0][0], 0, hole[0][0] - t[3]),
                                                           max(t[2] - hole[0][1], 0, hole[0][1] - t[4]))) <= hole[1] + 0.05
                return SAME_HOLE if ends(s) and ends(m) else CLEAR
            if all(inside(s) for s in body + lead) and \
                    all(gap(s, z) >= CLEAR for s in body + lead for z in zones) and \
                    all(gap(s, m) >= CLEAR for s in body for m, _, _ in self.marks) and \
                    all(gap(s, m) >= need(s, m) for s in lead for m, _, dim in self.marks if not dim) and \
                    sum(inside_run(s[1], s[2], self.segs) for s in lead if s[0] == "seg") <= sp.get("inside", 0.0) + 0.05:
                return sp, None
        why = (f"{what}: no spot is clear of the other items by {CLEAR:g} mm; it is at the first spot tried "
               f"({spots[0]['family']}): move it by hand")
        said = self.__dict__.setdefault("_said", set())          # render() runs more than once per draft
        if why not in said:
            said.add(why)
            self.report(why)
        return spots[0], why

    def rel(self, p):
        """-> a toml point for sheet point `p`, from the nearer of X0 and X1 and of Y0 and Y1."""
        X0, Y0, X1, Y1 = self.board.edge_bbox

        def one(v, lo, hi, a, b):
            nm, d = (a, v - lo) if abs(v - lo) <= abs(v - hi) else (b, v - hi)
            return nm if abs(d) < 5e-5 else f"{nm} + {n4(d)}" if d > 0 else f"{nm} - {n4(-d)}"
        return f"P({one(p[0], X0, X1, 'X0', 'X1')}, {one(p[1], Y0, Y1, 'Y0', 'Y1')})"

    def profile_spots(self):
        """The profile sample's spots, in the order tried: right of the bottom-right corner; under the
        bottom edge, sliding left a grid step at a time with the tip between the corner features; down the
        right-side callout column (knee at X1 + VDIM_CLEAR), stepping up. One text line, the frame 1 mm
        under it. The tip is where the outline crosses the tip's row (column), so it lands on a round or
        round-cornered outline too."""
        X0, Y0, X1, Y1 = self.board.edge_bbox
        c, W, H = self.corner, frame_width(".010", 3, False), drawing.STYLE["FCF_H"]
        out = []

        def add(family, tip, knee, side, at):
            sh = callout_shapes(tip, knee, [PROFILE_TEXT], side)
            out.append({"family": family, "tip": tip, "knee": knee, "side": side, "at": at, "leaders": sh[:3],
                        "shapes": sh[3:] + [("box", at[0], at[1], at[0] + W, at[1] + H)]})
        right = lambda y: max(outline_hits(self.segs, y=y), default=None)      # the tip on the outline,
        low = lambda x: max(outline_hits(self.segs, x=x), default=None)        # not in air on a round board
        y = min(Y1 - 6, Y1 - c - 1)
        if right(y) is not None:
            add("right of the bottom-right corner", (right(y), y), (X1 + 6, Y1 + 2), "right", (X1 + 9, Y1 + 4))
        R = X1 - c - 1 - 7                       # the text's and the frame's right end; the tip is at R + 7
        while R + 7 >= X0 + c + 1:
            if low(R + 7) is not None:
                add("under the bottom edge", (R + 7, low(R + 7)), (R + 4, Y1 + 2), "left", (R - W, Y1 + 4))
            R -= GRID
        ky = Y1 - c - 5
        while ky + 4 >= Y0 + c + 1:
            if right(ky + 4) is not None:
                add("in the right-side callout column", (right(ky + 4), ky + 4), (X1 + VDIM_CLEAR, ky), "right",
                    (X1 + VDIM_CLEAR + 3, ky + 2))
            ky -= GRID
        return out

    def position_spots(self, h):
        """The position unit's spots for datum B's hole `h`: the frame with datum B's symbol attached, all
        outside the outline's box by CLEAR, nearest first (by leader length). In bands 3 mm above and under
        the board and above the hdim's label: a grid step apart, the leader leaving the frame's end through a 3 mm shoulder
        (datum B under the frame, then over it); and placed on the hole, the leader dropping straight from
        the frame's edge facing it, 2 mm in from the frame's left end and then a half grid step at a time
        (datum B on the other edge). Left of the board and right of the vdim: from the frame's end. The tip
        is on the hole's edge, aimed at its centre. A leader may cross the board only on its last stretch,
        from the outline edge nearest the hole: aimed at the centre, its line from the outline to the centre
        may be sqrt(2) x the centre's distance to the outline (on a straight edge, a way in at most 45
        degrees off the shortest), so `inside` allows that less r."""
        X0, Y0, X1, Y1 = self.board.edge_bbox
        W, H, r, (hx, hy) = frame_width(".010", 1), drawing.STYLE["FCF_H"], h.drill / 2, h.pos
        near = min(_pt_seg((hx, hy), a, b) for a, b in self.segs)              # the centre's distance to the outline
        out = []

        def add(family, at, knee, end, side):
            unit = [("box", at[0], at[1], at[0] + W, at[1] + H)] + attached_datum_shapes(at, W, side)
            if any(s[1] < X1 + CLEAR and s[3] > X0 - CLEAR and s[2] < Y1 + CLEAR and s[4] > Y0 - CLEAR
                   for s in unit if s[0] == "box"):
                return                             # the unit stays outside the outline's box
            d = math.hypot(knee[0] - hx, knee[1] - hy)
            tip = (hx + (knee[0] - hx) * r / d, hy + (knee[1] - hy) * r / d)
            out.append({"family": family, "at": at, "tip": tip, "knee": knee, "end": end, "side": side, "hole": ((hx, hy), r),
                        "length": d, "inside": math.sqrt(2) * near - r, "leaders": leader_shapes(tip, knee, end),
                        "shapes": unit})

        def from_end(family, at, right_end):
            end = (at[0] + W if right_end else at[0], at[1] + H / 2)
            for side in ("below", "above"):
                add(family, at, (end[0] + (3 if right_end else -3), end[1]), end, side)
        n = int((X1 - X0 + 2 * W + 12) / GRID) + 1
        for y, family in ((Y0 - 3 - H, "above the board"), (Y0 - 17 - H, "above the overall size dimension"),
                          (Y1 + 3, "under the board")):
            for i in range(n):
                x = X0 - W - 6 + i * GRID
                if hx >= x + W + 3:
                    from_end(family, (x, y), True)
                if hx <= x - 3:
                    from_end(family, (x, y), False)
            under, k = y > hy, 0
            while 2 + k * GRID / 2 <= W - 2:           # the drop 2 mm in from the frame's left end, then a half step on
                add(f"{family}, its leader from the frame's {'top' if under else 'bottom'} edge",
                    (hx - 2 - k * GRID / 2, y), (hx, y if under else y + H), None, "below" if under else "above")
                k += 1
        for i in range(int((Y1 - Y0 + H + 6) / GRID) + 1):
            y = Y0 - 3 - H + i * GRID
            from_end("left of the board", (X0 - 6 - W, y), True)
            from_end("right of the board", (X1 + VDIM_CLEAR + 3, y), False)
        return sorted(out, key=lambda s: s["length"])

    def tag_spots(self, hs):
        """A hole tag's spots for drill row `hs`, in the order tried (#77). For each of the row's TAG_HOLES
        holes nearest the outer outline, an entry point on that outline every grid step either way from
        the foot of the hole's perpendicular on each stretch (a short stretch: its middle): the tag's
        circle on the line from the hole's centre through the entry point, CLEAR outside the outline
        there, its leader from the circle's edge to the hole's edge (slot_tip), aimed at the centre.
        Kept: the line crosses the outer outline once and no cut-out, at most 45 degrees off the outline's
        normal where it crosses (on a straight edge, #73's sqrt(2) x near - r), and the circle keeps
        CLEAR from every outline and is not on the board. Shortest run on the board first, so the
        nearest hole from its nearest edge leads; when none is kept, the shortest, which free_spot
        refuses."""
        outer, out = outer_loop(self.segs), []
        rim = set(outer)
        for h in sorted(hs, key=lambda h: min(_pt_seg((h.pos.x, h.pos.y), a, b) for a, b in outer))[:TAG_HOLES]:
            c = (h.pos.x, h.pos.y)
            for a, b in outer:
                L = math.dist(a, b)
                v = ((b[0] - a[0]) / L, (b[1] - a[1]) / L)
                s0 = (c[0] - a[0]) * v[0] + (c[1] - a[1]) * v[1]
                for s in [s0 + k * GRID for k in range(math.ceil(-s0 / GRID), math.floor((L - s0) / GRID) + 1)] or [L / 2]:
                    q = (a[0] + v[0] * s, a[1] + v[1] * s)
                    d = math.dist(c, q)
                    if d < 1e-6:
                        continue
                    u = ((q[0] - c[0]) / d, (q[1] - c[1]) / d)
                    cos = abs(u[0] * v[1] - u[1] * v[0])                    # the leader against the normal
                    at = (q[0] + u[0] * (TAG_R + CLEAR) / max(cos, 0.5), q[1] + u[1] * (TAG_R + CLEAR) / max(cos, 0.5))
                    hits = [g for g in self.segs if _seg_seg(c, at, *g) < 1e-9]
                    tip, knee = slot_tip(h, u), (at[0] - u[0] * TAG_R, at[1] - u[1] * TAG_R)
                    run = d - math.dist(c, tip)
                    out.append({"family": f"off the outline, {run:.1f} mm of its leader on the board", "at": at,
                                "tip": tip, "knee": knee, "h": h, "hole": (c, (h.slot or h.drill) / 2),
                                "inside": run, "leaders": leader_shapes(tip, knee),
                                "shapes": [("box", at[0] - TAG_R, at[1] - TAG_R, at[0] + TAG_R, at[1] + TAG_R)],
                                "ok": cos >= math.sqrt(0.5) - 1e-9 and len(hits) <= 2 and set(hits) <= rim
                                and not inside(at, outer) and min(_pt_seg(at, *g) for g in self.segs) >= TAG_R + CLEAR - 1e-6})
        out.sort(key=lambda sp: sp["inside"])
        return [sp for sp in out if sp["ok"]] or [dict(out[0], inside=-1.0)]

    def datum_c_spots(self):
        """Datum C's spots on a board without holes: on the bottom edge, its box 8 then 7 mm under it, at the
        centre and then half a grid step at a time either side, where the bottom edge is straight under the
        triangle's base. None where there is no straight stretch (a round board): C would sit on B's feature."""
        X0, Y0, X1, Y1 = self.board.edge_bbox
        C, out = self.board.centre, []
        flat = lambda x: all(abs(max(outline_hits(self.segs, x=x + d), default=-1e9) - Y1) < 0.01 for d in (-1.4, 0, 1.4))
        for k in range(int((X1 - X0) / GRID) + 1):
            for x in ((C.x,) if k == 0 else (C.x - k * GRID / 2, C.x + k * GRID / 2)):
                for dy in (8, 7):
                    if flat(x):
                        out.append({"family": "on the bottom edge", "x": x, "dy": dy, "leaders": [],
                                    "shapes": datum_shapes((x, Y1 + dy), (x, Y1), "h")})
        return out

    # ------------------------------------------------------------ assembly
    def render(self, layout):
        bb = self.board.edge_bbox
        self.geometry = {"C": "centre", "X0": "edge_bbox[0]", "Y0": "edge_bbox[1]", "X1": "edge_bbox[2]",
                         "Y1": "edge_bbox[3]"}
        self.checks = [(f"X0 - {MARGIN[0]:g} >= {NOTES_X[1]:g} and Y0 - {MARGIN[1]:g} >= {BORDER[1]:g} and "
                        f"X1 + {MARGIN[2]:g} <= TX and Y1 + {MARGIN[3]:g} <= {BORDER[3]:g} and "
                        f"(X1 + {MARGIN[2]:g} <= {TITLE_BLOCK[0]:g} or Y1 + {MARGIN[3]:g} <= {TITLE_BLOCK[1]:g})",
                        "the view clears the notes column, the tables and the title block: if the board moves "
                        "or grows, move the tables (TX) or the board")]
        self.marks = []                  # (shape, what, dim): sheet 1 as drafted, for the samples' spot search
        out_items, todo = self.outline()
        self.stack_end = TABLE_Y
        dt, dt_bottom, todo2 = self.drill_table()
        stk, todo3 = self.stackup(dt_bottom if dt else TABLE_Y, bool(dt))
        self.tables_end = max(self.stack_end, dt_bottom if dt else TABLE_Y)      # the table column's bottom
        ddt = self.ddt()
        geo = dict(self.geometry, TX=self.tx)
        if dt:
            geo["DT_BOTTOM"] = "table_bottom('drill_table')"
        n = len([x for x in self.fx["stackup"] if x.type == "copper"]) or 2
        geo["VT"] = self.view_title_x(n)
        self.mark("the view title", [text_box("PRIMARY SIDE (LAYER 1)", (self.vt, bb[3] + 14), drawing.STYLE["VIEW"]),
                                     text_box("SCALE 1:1", (self.vt, bb[3] + 20))])
        s = [self.head(), "checks = ["]
        s += [f"    {q(c)},   # {why}" for c, why in self.checks]
        s += ["]", "", "[page]", 'paper = "B"',
              'sheet2_view = "primary"      # sheet 2 shows the secondary side as seen from the primary side', "",
              self.title(), "[geometry]"]
        cm = {"TX": "the table column: drill table and stack-up (sheet 1), DDT (sheet 2)", "C": "board centre",
              "DT_BOTTOM": "the drill table's bottom (with its footer): the stack-up hangs below it",
              "VT": "where the view titles are centred: under the view, shifted right to clear the notes "
              "(for a sheet 2 viewed from the secondary side write m(C).x there)"}
        s += [f"{k} = {tv(v)}" + (f"   # {cm[k]}" if k in cm else "") for k, v in geo.items()]
        s += ["", "# the notes come from [spec]; [notes] is only where they go", "[notes]"]
        s += [f"{k} = {tv(v)}" for k, v in layout.items()]
        s += ["", "# the spec: preset, and the board facts that differ from it. Edit with the Spec action.",
              "# TODO: datum_bc, profile_tol and position_tol are TBD.",
              self.spec_text(), "",
              "# ------------------------------------------------------------------ sheet 1"]
        for t in todo + todo2 + todo3:
            s.append(f"# {t}")
        bdy = []
        bdy.append(item(1, {"type": "notes", "group": "notes"}))
        bdy += out_items
        bdy.append(item(1, {"type": "text", "group": "view_titles", "s": "PRIMARY SIDE (LAYER 1)",
                            "at": ["VT", "Y1 + 14"], "size": "view"}))
        bdy.append(item(1, {"type": "text", "group": "view_titles", "s": "SCALE 1:1", "at": ["VT", "Y1 + 20"]}))
        bdy += dt + stk
        mat = self.note("material")
        if mat:
            bdy.append(item(1, {"type": "text", "group": "list_of_material", "s": f"SEE {mat}",
                                "at": ["PAGE_W - 9.525 - 46.46", "PAGE_H - 9.525 - 74.1"]},
                            ["list of material (2.5G entry 22): the material is in the notes"]))
        two = [item(2, {"type": "text", "group": "view_titles",
                        "s": f"SECONDARY SIDE (LAYER {n})", "at": ["VT", "Y1 + 14"], "size": "view"}),
               item(2, {"type": "text", "group": "view_titles", "s": "VIEWED FROM THE PRIMARY SIDE, SCALE 1:1",
                        "at": ["VT", "Y1 + 20"]}),
               ddt,
               item(2, {"type": "notes", "group": "notes"}, ["notes that don't fit sheet 1 continue here"])]
        s.append("\n".join(bdy))
        s += self.todo_items()
        s.append("# ------------------------------------------------------------------ sheet 2\n" + "\n".join(two))
        return "\n".join(s)

    def layouts(self):
        s1 = {"heading": "NOTES:", "heading_at": [12.0, 14.0], "at": [12.0, 19.0], "width": 100.0, "bottom": 266.0}
        s2 = {"heading": "NOTES (CONTINUED FROM SHEET 1):", "heading_at": [12.0, 14.0], "at": [12.0, 19.0]}
        yield {"sheet1": s1, "sheet2": s2}
        y = float(math.ceil(self.board.edge_bbox[3] + MARGIN[3] + 4))
        if BORDER[3] - 4 - y >= 25:
            yield {"sheet1": s1, "sheet1b": {"at": [SHEET1B_X, y], "width": round(TITLE_BLOCK[0] - 3 - SHEET1B_X, 1),
                                             "bottom": 266.0}, "sheet2": s2}

    def spec_text(self):
        """The [spec] tables; the switched-off notes get a comment saying why."""
        text = spec.emit_spec(self.spec_table).rstrip("\n")
        if (self.spec_table.get("notes") or {}).get("off"):
            text = text.replace("[spec.notes]\n", "# switched off until the datum symbols and frames are drawn; "
                                "switch them back on in FabSpec\n[spec.notes]\n", 1)
        return text

    def switch_off_unsupported(self, data):
        """Switch off (in [spec.notes]) every shown note that needs a drawing element the drafted
        drawing `data` does not draw (conflict kind "elements").  -> True when the spec changed."""
        s = spec.resolve(self.lib, self.spec_table, self.bfacts, strict=False, groups=spec.item_groups(data))
        bad = list(s.auto_off) + [c.keys[0] for c in s.conflicts if c.kind == "elements"]
        off = self.spec_table.setdefault("notes", {}).setdefault("off", [])
        new = [n for n in dict.fromkeys(bad) if n not in off]
        if not new:
            return False
        off.extend(new)
        self.sp = spec.resolve(self.lib, self.spec_table, self.bfacts)
        self.note_no = {n.id: n.number for n in self.sp.notes}
        return True

    def run(self):
        best = None
        for layout in self.layouts():
            text = self.render(layout)
            try:
                data = tomllib.loads(text)
                if self.switch_off_unsupported(data):
                    text = self.render(layout)
                    data = tomllib.loads(text)
            except tomllib.TOMLDecodeError as e:
                raise FabError(f"draft: the drafted toml does not parse ({e}); this is a fabspec bug")
            try:
                _, msg = drawing.edit_text(data, self.raw, self.pcb)
            except FabError as e:
                if "sheet1b" in layout and "notes don't fit" in str(e):
                    continue
                raise FabError(f"draft: the drafted toml does not run ({e}); this is a fabspec bug")
            m = re.search(r", (\d+) on sheet 2", msg)
            over = int(m.group(1)) if m else 0
            if best is None or (over == 0 and best[2] > 0):
                best = (text, msg, over)
            if over == 0:
                break
        text, msg, over = best
        self.report(f"draft: {msg}")
        off = (self.spec_table.get("notes") or {}).get("off")
        if off:
            self.report("draft: notes switched off until the datum symbols and frames are drawn "
                        "(switch them back on in FabSpec): "
                        + "; ".join(spec.note_title(self.lib, n) for n in off))
        if over:
            self.report(f"draft: {over} lines of notes continue on sheet 2, so they are in no Gerber; "
                        "to keep them on sheet 1, give [notes] more sheet1b columns")
        self.project_checks()
        return text

    def project_checks(self):
        pro = self.pcb.with_suffix(".kicad_pro")
        try:
            with open(pro, encoding="utf-8") as fh:
                pj = json.load(fh)
        except (OSError, ValueError):
            pj = None
            self.report(f"project: can't read {pro.name}; check its text variables and drawing sheet by hand")
        if pj is not None:
            tvars = pj.get("text_variables") or {}
            miss = [v for v in PROJECT_VARS if v not in tvars]
            if miss:
                self.report("project: define these text variables in the project (File > Board Setup > "
                            "Text Variables), empty if unused, or the B sheet prints them literally: "
                            + ", ".join(miss))
            cur = (pj.get("pcbnew") or {}).get("page_layout_descr_file", "")
            if cur != WKS_SETTING:
                self.report(f"project: the PCB editor's drawing sheet is {cur or 'the default'!s}; to see the B sheet "
                            f"while you edit the board, copy {WKS} from the plugin's templates/ to fabrication/ "
                            f"and set File > Page Settings > Drawing sheet (pcbnew page_layout_descr_file) to "
                            f"{WKS_SETTING} (the plots use the plugin's own sheets either way). "
                            "The draft does not edit the project.")
        if pj is None or not (self.pcb.parent / "fabrication" / WKS).is_file():
            self.report(f"project: fabrication/{WKS} is missing: copy it from the plugin's templates/")


def draft(pcb, preset, today, report=lambda s: None):
    """-> the text of a starter fab_drawing.toml for `pcb` (see the module docstring)."""
    return Draft(pcb, preset, today, report).run()
