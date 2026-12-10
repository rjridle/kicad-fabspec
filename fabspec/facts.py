"""facts.py -- board facts for the fab_drawing.toml expressions: holes, stack-up, finish, layers

`extra(board)` returns the names drawing.py adds to the expression namespace (with
setdefault, so a name the toml or drawing.py already defines wins; existing tomls render
the same).  `read(root)` returns the same names from a parsed board (drawing.parse), for
draft.py.  The names:

  holes()            every drilled hole: Obj(pos, drill, slot, plated, via, ref, num, pad,
                     kind, layers, axis).  Pads first (footprint order, then pad order), then
                     vias.  drill = the hole diameter (an oval's smaller size); slot = the
                     oval's longer size, or None for a round hole; ref/num/pad = the
                     footprint reference, pad number and index in fp(ref).pads (None for a
                     via); kind = "through", "blind", "micro" or "buried" for a via, None
                     for a pad; layers = the via's two copper layers; axis = a slot's
                     long axis on the board, a unit vector (None for a round hole).
  count_holes(d, plated=None, via=None, slot=None)
                     how many holes have drill d (to 1e-4 mm); plated/via True or False to
                     count only those; slot False = round holes only, or a length (1e-4).
  stackup            [Obj(name, type, thickness, material, colour)] from (setup (stackup)),
                     top to bottom; [] if the board has none.
  coppers            the copper layers of `stackup`, top to bottom (an inner layer is between the
                     first and the last).
  dielectrics        the other layers of `stackup` that are not mask, silkscreen or paste (type
                     "core" or "prepreg"), top to bottom: .thickness (mm), .material, .type.
  oz_text(mm)        a copper thickness as the ounce text a drawing prints: "1/2", "1", "1 1/2", "2".
  thickness          (general (thickness)) in mm, or None.
  copper_finish      the stack-up's copper_finish, or None.
  copper_layers      the number of copper layers in the layer table.
  edge_lines         Edge.Cuts gr_lines: [Obj(a, b)], file order.

Usage:
  from fabspec import facts
  facts.extra(board) -> dict      the names drawing.py adds to the expression namespace
  facts.read(root) -> dict        the same names from a parsed board (drawing.parse), for draft.py

Outputs:
  None (reads only): the functions return the names; nothing is written or printed.

Library: imported by drawing.py (the namespace hook), draft.py and spec.py (COPPER_OZ_MM)
"""
import math

COPPER_OZ_MM = 0.0348                       # 1 oz/ft^2 copper, in mm (spec.py imports it)


def oz_text(mm):
    """A copper thickness in mm as the ounce text a drawing prints; "TBD" when there is none."""
    if not mm:
        return "TBD"
    oz = round(mm / COPPER_OZ_MM * 2) / 2
    return {0.5: "1/2", 1.0: "1", 1.5: "1 1/2"}.get(oz, f"{oz:g}")


def _drawing():
    from . import drawing          # late: drawing imports this module
    return drawing


def extra(board):
    """-> the names of the module docstring for a drawing.Board (from its parse tree, board.root)."""
    return read(board.root)


def _via_kind(v, nums_layers):
    for x in v[1:]:
        if isinstance(x, str) and x in ("blind", "micro", "buried"):
            return x
        if isinstance(x, list) and x and x[0] == "type" and len(x) > 1 and x[1] in ("blind", "micro", "buried"):
            return x[1]
    if nums_layers and set(nums_layers) != {"F.Cu", "B.Cu"}:
        return "blind" if {"F.Cu", "B.Cu"} & set(nums_layers) else "buried"
    return "through"


def read(root):
    """-> the names of the module docstring, from the parse tree of a board."""
    d = _drawing()
    P, Obj, kid, kids, nums = d.P, d.Obj, d.kid, d.kids, d.nums
    holes = []
    for fpn in kids(root, "footprint"):
        ref = next((p[2] for p in kids(fpn, "property") if p[1] == "Reference"), None)
        at = nums(kid(fpn, "at"))
        rot = at[2] if len(at) > 2 else 0.0
        a = math.radians(rot)
        for i, pd in enumerate(kids(fpn, "pad")):
            dr = kid(pd, "drill")
            if not dr or len(pd) < 3 or pd[2] not in ("thru_hole", "np_thru_hole"):
                continue
            sizes = [float(x) for x in dr[1:] if isinstance(x, str) and x != "oval"]
            if not sizes or sizes[0] <= 0:
                continue
            rel = nums(kid(pd, "at"))
            dx, dy = rel[0], rel[1]
            pos = P(at[0] + dx * math.cos(a) + dy * math.sin(a), at[1] - dx * math.sin(a) + dy * math.cos(a))
            oval = "oval" in dr[1:] and len(sizes) > 1 and abs(sizes[0] - sizes[1]) > 1e-6
            pa = math.radians(rel[2]) if len(rel) > 2 else 0.0          # the pad's angle on the board
            lx, ly = (1.0, 0.0) if oval and sizes[0] > sizes[1] else (0.0, 1.0)
            holes.append(Obj(pos=pos, drill=min(sizes[:2]) if oval else sizes[0],
                             slot=max(sizes[:2]) if oval else None, plated=pd[2] == "thru_hole",
                             via=False, ref=ref, num=pd[1], pad=i, kind=None, layers=None,
                             axis=(lx * math.cos(pa) + ly * math.sin(pa), -lx * math.sin(pa) + ly * math.cos(pa)) if oval else None))
    vias = []
    for v in kids(root, "via"):
        lay = kid(v, "layers")
        layers = tuple(lay[1:3]) if lay else ()
        vias.append(Obj(pos=P(*nums(kid(v, "at"), 2)), drill=nums(kid(v, "drill"))[0], slot=None, plated=True,
                        via=True, ref=None, num=None, pad=None, kind=_via_kind(v, layers), layers=layers, axis=None))
    holes += sorted(vias, key=lambda h: (h.pos.y, h.pos.x))

    def count_holes(dia, plated=None, via=None, slot=None):
        n = 0
        for h in holes:
            if round(h.drill, 4) != round(float(dia), 4):
                continue
            if plated is not None and h.plated != bool(plated):
                continue
            if via is not None and h.via != bool(via):
                continue
            if slot is False and h.slot is not None:
                continue
            if slot not in (None, False) and (h.slot is None or round(h.slot, 4) != round(float(slot), 4)):
                continue
            n += 1
        return n

    stackup, finish = [], None
    setup = kid(root, "setup")
    st = kid(setup, "stackup") if setup else None
    if st:
        fin = kid(st, "copper_finish")
        finish = fin[1] if fin and len(fin) > 1 else None
        for ly in kids(st, "layer"):
            prop = {c[0]: c[1] for c in ly[2:] if isinstance(c, list) and len(c) > 1}
            th = prop.get("thickness")
            stackup.append(Obj(name=ly[1], type=prop.get("type"), thickness=float(th) if th else None,
                               material=prop.get("material"), colour=prop.get("color")))
    gen = kid(root, "general")
    th = kid(gen, "thickness") if gen else None
    lt = kid(root, "layers")
    ncu = sum(1 for e in lt[1:] if isinstance(e, list) and len(e) > 1 and e[1].endswith(".Cu")) if lt else 0
    lines = [Obj(a=P(*nums(kid(n, "start"), 2)), b=P(*nums(kid(n, "end"), 2)))
             for n in kids(root, "gr_line") if d.on_layer(n, "Edge.Cuts")]
    other = [s for s in stackup if s.type != "copper"
             and not any(w in (s.type or "").lower() for w in ("mask", "silk", "paste"))]
    return {"holes": lambda: list(holes), "count_holes": count_holes, "stackup": stackup,
            "coppers": [s for s in stackup if s.type == "copper"], "dielectrics": other, "oz_text": oz_text,
            "thickness": float(th[1]) if th else None, "copper_finish": finish, "copper_layers": ncu,
            "edge_lines": lines}
