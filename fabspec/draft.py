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
NOTES_X = (12.0, 112.0)          # the notes column (sheet1 at, width)
TABLE_X, TABLE_X_MAX, TABLE_Y = 247.0, 282.0, 36.0      # the table column: drill table, stack-up, DDT
MARGIN = (10.0, 16.0, 35.0, 22.0)   # around the outline: left, top (dimension), right (callouts), bottom (view titles)
GOOD = (182.88, 96.52)           # the board centre a move aims for (72 x 38 grid steps)
GRID = 2.54
VDIM_CLEAR = 17.0                # a right-side callout's knee is at least this far right of X1 (vdim at X1 + 12)
PROFILE_CLEAR = 2.0              # the profile sample's first text line is at Y1 + 2: a right-side callout whose text line
                                 # is lower than Y1 - this is in its way (todo_items)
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


# ---------------------------------------------------------------- the draft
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
        note's number, so the citation follows renumbering (plugin TODO 7)."""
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
        ends, lows = [], []

        def right(knee_x, text, knee_y):    # where a right-side callout's text ends (drawing.Draw.callout), and its line
            ends.append(knee_x + 4 + len(text) * CH_MM)
            lows.append(knee_y)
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
            right(C.x + (ring.r + 8) * 0.7071, f"Ø{drawing.inch(2 * ring.r)} [{2 * ring.r:.2f}]",
                  C.y - (ring.r + 8) * 0.7071)
        else:
            its.append(item(1, {"type": "hdim", "group": g, "x0": "X0", "x1": "X1", "y_feat": "Y0",
                                "y_line": "Y0 - 12", "label": "{inch(X1 - X0)}"}, ["overall size"]))
            its.append(item(1, {"type": "vdim", "group": g, "x_feat": "X1", "y0": "Y0", "y1": "Y1",
                                "x_line": "X1 + 12", "label": "{inch(Y1 - Y0)}"}))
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
            if d.x >= -1e-6:
                right(kx, cnt + f"R{drawing.inch(a.r)} [{a.r:.2f}]", ky)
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
            if sx > 0:
                right(max(m_.x + off, bb[2] + VDIM_CLEAR), cnt + f"{drawing.inch(L)} [{L:.2f}] X 45°", m_.y + sy * off)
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
            right(bb[2] + VDIM_CLEAR, cnt + f"Ø{drawing.inch(2 * r)} [{2 * r:.2f}] CUT-OUT", bb[1] + 6 + 6 * (n - 1))
        self.right_low = max(lows, default=-math.inf)      # the lowest right-side callout line (the profile sample)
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
            std.append((f"{nm}-{c.replace('.', '_')}.gbr", f"{where} COPPER (L{i})"))
        std += [(f"{nm}-F_Mask.gbr", "PRIMARY SOLDER MASK"), (f"{nm}-B_Mask.gbr", "SECONDARY SOLDER MASK"),
                (f"{nm}-F_Silkscreen.gbr", "PRIMARY LEGEND"), (f"{nm}-B_Silkscreen.gbr", "SECONDARY LEGEND"),
                (f"{nm}-F_Paste.gbr", "PRIMARY PASTE (REFERENCE ONLY)"),
                (f"{nm}-B_Paste.gbr", "SECONDARY PASTE (REFERENCE ONLY)"),
                (f"{nm}-Edge_Cuts.gbr", "BOARD OUTLINE"), (f"{nm}-User_Comments.gbr", "FABRICATION NOTES"),
                (f"{nm}-User_Drawings.gbr", "DRAWING (DIMS, DATUMS, TABLES)"),
                (f"{nm}-PTH.drl", "PLATED HOLES (DRILL)"), (f"{nm}-NPTH.drl", "NON-PLATED HOLES (DRILL)"),
                (f"{nm}-job.gbrjob", "GERBER JOB FILE"), (f"{nm}.d356", "IPC-D-356 NETLIST")]
        gdir = self.pcb.parent / "fabrication" / "gerbers"
        have = sorted(p.name for p in gdir.iterdir() if p.is_file()) if gdir.is_dir() else []
        if have:               # only the fabrication set: no courtyard, fab, adhesive or drill-map layers
            std = [r for r in std if r[0] in have]
        rows = [[f, d, self.rev] for f, d in std]
        if self.pcb.with_suffix(".kicad_sch").is_file():
            rows.append([f"{nm}.pdf", "SCHEMATIC", self.rev])
        rows.append(["MICD", "MECHANICAL INTERFACE CONTROL DRAWING", "TBD"])
        hdr = ["FILE / DOCUMENT", "DESCRIPTION", "REV"]
        ws = col_widths(hdr, rows)
        src = "the files in fabrication/gerbers/" if have else "the files a default export writes"
        return item(2, {"type": "table", "group": "ddt", "at": ["TX", TABLE_Y], "title": "DESIGN DATA TABLE",
                        "cols": [[h, w] for h, w in zip(hdr, ws)], "rows": rows},
                    [f"design data table: {src}; the zip takes its file cells when there is no README.txt"])

    def todo_items(self):
        """Commented-out items, ready to use: datums B and C, the frames, one hole tag per drill row."""
        b, refs = self.board, ref_counts(self.root)
        out = ["# ------------------------------------------------------------------ TODO (sheet 1)\n",
               "# Ready-to-use items: uncomment, check the positions, and fill the TBD [spec.values].\n"]
        np_ = [h for _, k, hs in self.groups if not k[0] and not k[1] for h in hs]
        cand = np_ or [h for _, k, hs in self.groups if not k[0] for h in hs]
        if cand:
            hb = min(cand, key=lambda h: h.pos.x + h.pos.y)
            hc = max(cand, key=lambda h: h.pos.y - h.pos.x)
            eb, ec = hole_expr(hb, b, refs), hole_expr(hc, b, refs)
            out.append(item(1, {"type": "datum", "group": "datums", "letter": "B", "box": f"P(X0 - 8, {eb}.y)",
                                "tip": f"{eb} + P(-{n4(hb.drill / 2 * 0.707)}, 0)", "base": "h"},
                                ["datum B (sample: the hole nearest the top left); set datum_bc to match"], off=True))
            out.append(item(1, {"type": "datum", "group": "datums", "letter": "C", "box": f"P(X0 - 8, {ec}.y)",
                                "tip": f"{ec} + P(-{n4(hc.drill / 2 * 0.707)}, 0)", "base": "h"},
                                ["datum C (sample: the hole nearest the bottom left)"], off=True))
            out.append(item(1, {"type": "fcf", "group": "fcf", "at": f"{eb} + P(8, 4)", "symbol": "position",
                                "tol": "TBD", "datums": ["A"]},
                                ["position frame under the datum holes' size callout; tol = position_tol; "
                                 "datum A only: a datum feature does not reference itself"], off=True))
        else:
            out.append(item(1, {"type": "datum", "group": "datums", "letter": "B", "box": "P(X0 - 8, C.y)",
                                "tip": "P(X0, C.y)", "base": "h"}, ["datum B on the left edge"], off=True))
            out.append(item(1, {"type": "datum", "group": "datums", "letter": "C", "box": "P(C.x, Y1 + 8)",
                                "tip": "P(C.x, Y1)", "base": "v"}, ["datum C on the bottom edge"], off=True))
        # The profile sample (callout text and frame) sits right of the bottom-right corner, under the board's
        # bottom edge. The outline's right-side callouts stack down the same side, and a chamfer label at the
        # bottom right reaches that band (issue 15). The rule: when a right-side callout's text line is lower than
        # Y1 - PROFILE_CLEAR, the sample hangs under the bottom edge instead, its right end 3 mm left of the
        # biggest corner feature (chamfer leg or arc radius). No right-side callout reaches there: their
        # leaders start at the right edge or a right corner, or at a hole inside the board, and run up and out.
        under = self.right_low > self.board.edge_bbox[3] - PROFILE_CLEAR
        xr = f"X1 - {n4(self.corner + 3)}"
        out.append(item(1, {"type": "callout", "group": "fcf",
                            "tip": f"P({xr} - 3, Y1)" if under else "P(X1, Y1 - 6)",
                            "knee": f"P({xr} - 7, Y1 + 2)" if under else "P(X1 + 6, Y1 + 2)",
                            "side": "left" if under else "right", "text": ["BOARD PROFILE,", "ALL AROUND"]},
                        ["profile frame: tol = profile_tol"]
                        + (["under the bottom edge: a callout of the outline's right-hand column is in the way"]
                           if under else []), off=True))
        out.append(item(1, {"type": "fcf", "group": "fcf",
                            "at": f"P({xr} - fcf_width('TBD', 3, False), Y1 + 5)" if under else "P(X1 + 9, Y1 + 5)",
                            "symbol": "profile", "tol": "TBD", "datums": ["A", "B", "C"], "dia": False}, off=True))
        for i, (tag, k, hs) in enumerate(self.groups):
            h = min(hs, key=lambda h: (h.pos.x - b.centre.x) ** 2 + (h.pos.y - b.centre.y) ** 2) if k[0] else hs[0]
            e, r = hole_expr(h, b, refs), h.drill / 2 * 0.707
            out.append(item(1, {"type": "tag", "group": "hole_tags", "text": tag, "at": f"{e} + P(6, -6)"},
                            [f"hole tag {tag} ({size_text(k[2], k[3])}), on one sample hole"], off=True))
            out.append(item(1, {"type": "leader", "group": "hole_tags", "tip": f"{e} + P({n4(r)}, -{n4(r)})",
                                "knee": f"{e} + P(4.3, -4.3)"}, off=True))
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
        out_items, todo = self.outline()
        dt, dt_bottom, todo2 = self.drill_table()
        stk, todo3 = self.stackup(dt_bottom if dt else TABLE_Y, bool(dt))
        ddt = self.ddt()
        geo = dict(self.geometry, TX=self.tx)
        if dt:
            geo["DT_BOTTOM"] = "table_bottom('drill_table')"
        n = len([x for x in self.fx["stackup"] if x.type == "copper"]) or 2
        geo["VT"] = self.view_title_x(n)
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
