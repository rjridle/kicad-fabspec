#!/usr/bin/env python3
"""boardmove.py -- move a KiCad board by (dx, dy) and check that a drawing followed it

Test helper for the rule "every position in fab_drawing.toml is an offset from a board
feature, so the drawing follows a moved board".  Three parts:

shift(text, dx, dy) moves the whole board by (dx, dy) mm.  It changes number tokens only and
keeps every other byte.  What it moves, read from the board bytes of the four Trailblazer
SPH/SQ/TOMB/LANGMUIR boards and the fixtures (KiCad 10 writes a footprint's pads, fp_* items
and properties relative to the footprint, and has no zones inside footprints):
- the footprint's own (at X Y ROT), X and Y only; its children are not touched;
- every top-level gr_* item (lines, arcs, circles, rects, polygons, text, text boxes),
  segment, arc, via, zone (polygon and filled polygons, arc points included), dimension,
  table, image, target, generated (tuning patterns) and point: every at, xy, start, end, mid,
  center and pos in it (an at's rotation is kept);
- (setup (aux_axis_origin X Y) (grid_origin X Y)), when the board has them.
Numbers are Decimal and are written the way KiCad writes them (no trailing zeros).  A board
with coordinates padded to N >= 3 places ("82.5500": the fixtures, made by a generator) keeps
N places on the numbers that had N.  So shifting by (dx, dy) and then by (-dx, -dy) gives the
original bytes back, when each delta has fewer than N places (a padded file) or any places
(a KiCad file).

displacements(text_a, text_b) pairs the drawing items on Dwgs.User, Cmts.User and Eco1.User
of two boards by uuid (drawing.py makes them uuid5 of the item's sequence number, so the same
toml gives the same uuids) and returns a list of Item(uuid, layer, kind, delta, text, only):
delta is (dx, dy) in mm, or None when the item's shape or text changed; text is a short
excerpt; only is "a" or "b" for an item that exists in one board only (delta None), else None.

classify(items, expect, sheet2) sorts the items into (moved, stayed, other): moved by the
expected delta (sheet 1 items: expect; Eco1.User items: sheet2), stayed (delta 0), and other
(a wrong delta, changed, or unpaired).  sheet2_delta(text, dx, dy) is the delta of sheet 2.
Items are compared as stored in the board, and there a sheet-2 item that follows the board
moves by (dx, dy), mirrored or not: drawing.py stores a sheet-2 item at W - u (u = its
reading-frame x, W the page width) when sheet 2 is mirrored (sheet2_view = "secondary"), and a
board position reaches u through m(), which is also W - x.  The minus sign of a mirrored sheet
exists only in the plotted, reading frame (plot.py plots the layer with --mirror).

Usage:
  boardmove.py shift IN OUT DX DY
  boardmove.py compare A B --expect DX DY [--sheet2 DX2 DY2]
  boardmove.py -h | --help
  from tests import boardmove     then boardmove.shift(text, dx, dy), boardmove.displacements(a, b)

Outputs:
  shift: writes OUT (the board IN moved by DX DY mm, line endings kept); prints nothing.  IN and
  OUT may be the same file: IN is read completely before OUT is opened.
  compare: prints each drawing item grouped as "moved by the expected delta", "stayed" and
  "other"; exit 1 if any item is "other", else 0.  --sheet2 defaults to (DX, DY) (stored frame).
  Bad arguments exit 2.

Helper of: tests/test_c_move.py
"""
import argparse
import re
import sys
from collections import namedtuple
from decimal import Decimal
from pathlib import Path

if __package__ in (None, ""):                     # run by hand: put the plugin tree on the path
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fabtools import drawing

TOKEN = re.compile(r'\(|\)|"(?:\\.|[^"\\])*"|[^\s()"]+')
NUMBER = re.compile(r"-?\d+(?:\.\d+)?$")
TOP_ALL = {"segment", "arc", "via", "zone", "dimension", "table", "image", "target", "generated", "point"}
COORD = {"at", "xy", "start", "end", "mid", "center", "pos"}
TOL = 5e-4                       # drawing.py writes 4 decimals
LAYERS = ("Dwgs.User", "Cmts.User", "Eco1.User")

Item = namedtuple("Item", "uuid layer kind delta text only")


# ---------------------------------------------------------------- shift
def _moved(tok, delta, pad=None):
    """The number token `tok` plus `delta`, written the way KiCad writes numbers (no trailing
    zeros), except a token that has the file's padding length `pad` keeps it."""
    new = Decimal(tok) + delta
    frac = len(tok.split(".")[1]) if "." in tok else 0
    new = new.normalize() if new != 0 else Decimal(0)
    places = max(0, -new.as_tuple().exponent)
    if pad is not None and frac == pad:
        places = max(places, pad)
    return f"{new:.{places}f}"


def _mode(parent, name, depth):
    if depth == 1:
        return "root"
    if parent == "root":
        if name in TOP_ALL or name.startswith("gr_"):
            return "all"
        return {"footprint": "fp", "setup": "setup"}.get(name, "none")
    if parent == "all":
        return "coord" if name in COORD else "all"
    if parent == "fp":
        return "coord" if name == "at" else "none"
    if parent == "setup":
        return "coord" if name in ("aux_axis_origin", "grid_origin") else "none"
    return "none"


def _coordinates(text):
    """-> [(match of a coordinate number token, 0 for x or 1 for y)] in file order."""
    found, stack = [], []                        # stack items: [name or None, mode, numeric args seen]
    for m in TOKEN.finditer(text):
        t = m.group()
        if t == "(":
            stack.append([None, "none", 0])
        elif t == ")":
            stack.pop()
        elif stack and stack[-1][0] is None:
            top = stack[-1]
            top[0] = t
            top[1] = _mode(stack[-2][1] if len(stack) > 1 else None, t, len(stack))
        elif stack and stack[-1][1] == "coord" and stack[-1][2] < 2 and NUMBER.match(t):
            found.append((m, stack[-1][2]))
            stack[-1][2] += 1
    return found


def _pad_places(tokens):
    """-> N when the board has coordinates padded with trailing zeros to N >= 3 decimal places
    (a generator that pads, as the fixtures are; KiCad's own files never do), else None."""
    fr = [len(t.split(".")[1]) for t in tokens if "." in t and t.endswith("0")]
    return max(fr) if fr and max(fr) >= 3 else None


def shift(text, dx, dy):
    """-> `text` (a board file) with the whole board moved by (dx, dy) mm."""
    delta = (Decimal(str(dx)), Decimal(str(dy)))
    coords = _coordinates(text)
    pad = _pad_places([m.group() for m, _ in coords])
    out, last = [], 0
    for m, axis in coords:
        out.append(text[last:m.start()])
        out.append(_moved(m.group(), delta[axis], pad))
        last = m.end()
    out.append(text[last:])
    return "".join(out)


# ---------------------------------------------------------------- compare
def _skeleton(node, coords):
    """The node without its coordinates (collected into `coords`), for comparing two items."""
    if not isinstance(node, list):
        return node
    if node and node[0] in COORD and len(node) >= 3 and NUMBER.match(node[1]) and NUMBER.match(node[2]):
        coords.append((Decimal(node[1]), Decimal(node[2])))
        return [node[0]] + node[3:]
    return [_skeleton(c, coords) for c in node]


def _items(text):
    root = drawing.parse(text.replace("\r\n", "\n"))
    out = {}
    for n in root:
        if not isinstance(n, list) or not n or not (n[0] in TOP_ALL or n[0].startswith("gr_")):
            continue
        lay = drawing.kid(n, "layer")
        uid = drawing.kid(n, "uuid")
        if lay is None or uid is None or lay[1] not in LAYERS:
            continue
        coords = []
        skel = _skeleton(n, coords)
        txt = ""
        if n[0] in ("gr_text", "gr_text_box") and len(n) > 1 and isinstance(n[1], str):
            txt = " ".join(n[1].split())[:40]
        out[uid[1]] = (lay[1], n[0], skel, coords, txt)
    return out


def displacements(text_a, text_b):
    """-> list of Item for the drawing items of two boards (see the module docstring)."""
    a, b = _items(text_a), _items(text_b)
    res = []
    for uid, (lay, kind, skel, co, txt) in a.items():
        if uid not in b:
            res.append(Item(uid, lay, kind, None, txt, "a"))
            continue
        lay2, kind2, skel2, co2, _ = b[uid]
        delta = None
        if (lay, kind, skel) == (lay2, kind2, skel2) and len(co) == len(co2) and co:
            ds = [(float(q[0] - p[0]), float(q[1] - p[1])) for p, q in zip(co, co2)]
            if all(abs(d[0] - ds[0][0]) <= TOL and abs(d[1] - ds[0][1]) <= TOL for d in ds):
                delta = ds[0]
        res.append(Item(uid, lay, kind, delta, txt, None))
    res += [Item(uid, v[0], v[1], None, v[4], "b") for uid, v in b.items() if uid not in a]
    return res


def sheet2_delta(text, dx, dy):
    """-> the (dx, dy) a sheet-2 item that follows the board moves by in the stored board, for
    mirrored (sheet2_view = "secondary") and primary sheets alike (see the module docstring).
    `text` is kept so a caller can pass the board; the answer does not depend on it."""
    return (float(dx), float(dy))


def _near(d, e):
    return d is not None and abs(d[0] - e[0]) <= TOL and abs(d[1] - e[1]) <= TOL


def classify(items, expect, sheet2):
    """-> (moved, stayed, other): Items moved by the expected delta, unmoved, and anything else."""
    moved, stayed, other = [], [], []
    for it in items:
        want = sheet2 if it.layer == "Eco1.User" else expect
        if it.delta is None:
            other.append(it)
        elif _near(it.delta, (0.0, 0.0)):
            stayed.append(it)
        elif _near(it.delta, want):
            moved.append(it)
        else:
            other.append(it)
    return moved, stayed, other


# ---------------------------------------------------------------- command line
def _read(p):
    with open(p, encoding="utf-8", newline="") as fh:
        return fh.read()


def _line(it):
    d = "unpaired (only in " + it.only + ")" if it.only else "changed" if it.delta is None else \
        f"({it.delta[0]:+.4f}, {it.delta[1]:+.4f})"
    return f"  {it.layer:10} {it.kind:12} {it.uuid}  {d}" + (f"  {it.text!r}" if it.text else "")


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("shift", help="move a board")
    s.add_argument("inp")
    s.add_argument("out")
    s.add_argument("dx")
    s.add_argument("dy")
    c = sub.add_parser("compare", help="check where the drawing items went")
    c.add_argument("a")
    c.add_argument("b")
    c.add_argument("--expect", nargs=2, required=True, metavar=("DX", "DY"))
    c.add_argument("--sheet2", nargs=2, metavar=("DX2", "DY2"))
    args = ap.parse_args(argv)
    if args.cmd == "shift":
        moved = shift(_read(args.inp), args.dx, args.dy)       # all of IN is read before OUT is opened
        with open(args.out, "w", encoding="utf-8", newline="") as fh:
            fh.write(moved)
        return 0
    ta, tb = _read(args.a), _read(args.b)
    ex = (float(args.expect[0]), float(args.expect[1]))
    s2 = (float(args.sheet2[0]), float(args.sheet2[1])) if args.sheet2 else sheet2_delta(ta, *ex)
    moved, stayed, other = classify(displacements(ta, tb), ex, s2)
    for title, group in (("moved by the expected delta", moved), ("stayed", stayed), ("other", other)):
        print(f"{title}: {len(group)}")
        for it in group:
            print(_line(it))
    return 1 if other else 0


if __name__ == "__main__":
    sys.exit(main())
