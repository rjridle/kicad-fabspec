"""make_fixtures.py -- build the draft test boards (rect, round, arcs, offsheet) from a template board

Each fixture is the template board (its layers, stack-up, setup and title block, CRLF kept)
with an Edge.Cuts outline, footprints with plated, non-plated and slotted holes, and vias
added before (embedded_fonts).  The template's .kicad_pro is copied beside each board.  UUIDs
are uuid5 of the item, so a rebuild writes the same bytes.

  rect      50.8 x 38.1 mm, four 2.54 mm chamfers, 3.2 NPTH x4, 1.0 PTH x4, one 1.0 x 2.0
            slot, 0.3 vias x6.  Centre (182.88, 96.52).
  round     Ø50.8 mm with a Ø10 mm cut-out, 3.2 NPTH x3, 0.8 PTH x2, 0.3 vias x4.
  arcs      50.8 x 38.1 mm, R3.175 corners, 2.7 NPTH x4, 0.3 vias x4 + one blind 0.2 via.
  offsheet  rect moved by (-182.88, -96.52): centred on the origin, off the B sheet.

Usage:
  python3 tests/fixtures/b/make_fixtures.py TEMPLATE.kicad_pcb

Outputs:
  tests/fixtures/b/<name>/<name>.kicad_pcb and .kicad_pro next to this script.

Library: not imported; run with python3 to rebuild the fixtures that tests/test_b_draft.py reads
"""
import math
import shutil
import sys
import uuid
from pathlib import Path

HERE = Path(__file__).resolve().parent
GOOD = (182.88, 96.52)
NS = uuid.UUID("6f1c2a52-0d6e-4f53-9a43-7b0c1e8d2b10")


def uid(*k):
    return str(uuid.uuid5(NS, "/".join(map(str, k))))


def stroke(w=0.1):
    return f"\t\t(stroke\n\t\t\t(width {w})\n\t\t\t(type default)\n\t\t)\n"


def line(a, b, k):
    return (f"\t(gr_line\n\t\t(start {a[0]:.4f} {a[1]:.4f})\n\t\t(end {b[0]:.4f} {b[1]:.4f})\n{stroke()}"
            f"\t\t(layer \"Edge.Cuts\")\n\t\t(uuid \"{uid('l', k)}\")\n\t)\n")


def arc(s, m, e, k):
    return (f"\t(gr_arc\n\t\t(start {s[0]:.4f} {s[1]:.4f})\n\t\t(mid {m[0]:.4f} {m[1]:.4f})\n"
            f"\t\t(end {e[0]:.4f} {e[1]:.4f})\n{stroke()}\t\t(layer \"Edge.Cuts\")\n"
            f"\t\t(uuid \"{uid('a', k)}\")\n\t)\n")


def circle(c, r, k):
    return (f"\t(gr_circle\n\t\t(center {c[0]:.4f} {c[1]:.4f})\n\t\t(end {c[0] + r:.4f} {c[1]:.4f})\n{stroke()}"
            f"\t\t(fill no)\n\t\t(layer \"Edge.Cuts\")\n\t\t(uuid \"{uid('c', k)}\")\n\t)\n")


def footprint(ref, at, pads, k):
    """pads: [(num, kind, (dx, dy), drill)]; drill a number or (w, h) for an oval slot."""
    out = [f"\t(footprint \"fixture:{ref}\"\n\t\t(layer \"F.Cu\")\n\t\t(uuid \"{uid('f', k, ref)}\")\n"
           f"\t\t(at {at[0]:.4f} {at[1]:.4f})\n"
           f"\t\t(property \"Reference\" \"{ref}\"\n\t\t\t(at 0 -3 0)\n\t\t\t(layer \"F.SilkS\")\n"
           f"\t\t\t(uuid \"{uid('r', k, ref)}\")\n\t\t\t(effects\n\t\t\t\t(font\n\t\t\t\t\t(size 1 1)\n"
           f"\t\t\t\t\t(thickness 0.15)\n\t\t\t\t)\n\t\t\t)\n\t\t)\n"]
    for num, kind, (dx, dy), dr in pads:
        if isinstance(dr, tuple):
            size, drill, shape = f"{dr[0] + 0.6:g} {dr[1] + 0.6:g}", f"oval {dr[0]:g} {dr[1]:g}", "oval"
        else:
            size, drill, shape = f"{dr + (0.6 if kind == 'thru_hole' else 0):g} " * 2, f"{dr:g}", "circle"
        lay = '"*.Cu" "*.Mask"'
        out.append(f"\t\t(pad \"{num}\" {kind} {shape}\n\t\t\t(at {dx:g} {dy:g})\n\t\t\t(size {size.strip()})\n"
                   f"\t\t\t(drill {drill})\n\t\t\t(layers {lay})\n\t\t\t(uuid \"{uid('p', k, ref, num)}\")\n\t\t)\n")
    out.append("\t)\n")
    return "".join(out)


def via(at, drill, k, layers=("F.Cu", "B.Cu"), kind=""):
    return (f"\t(via{' ' + kind if kind else ''}\n\t\t(at {at[0]:.4f} {at[1]:.4f})\n\t\t(size {drill + 0.3:g})\n"
            f"\t\t(drill {drill:g})\n\t\t(layers \"{layers[0]}\" \"{layers[1]}\")\n\t\t(net 0)\n"
            f"\t\t(uuid \"{uid('v', k, at)}\")\n\t)\n")


def rect_outline(c, w, h, ch, k):
    x0, y0, x1, y1 = c[0] - w / 2, c[1] - h / 2, c[0] + w / 2, c[1] + h / 2
    pts = [(x0 + ch, y0), (x1 - ch, y0), (x1, y0 + ch), (x1, y1 - ch), (x1 - ch, y1), (x0 + ch, y1),
           (x0, y1 - ch), (x0, y0 + ch)]
    return "".join(line(pts[i], pts[(i + 1) % 8], (k, i)) for i in range(8))


def arcs_outline(c, w, h, r, k):
    x0, y0, x1, y1 = c[0] - w / 2, c[1] - h / 2, c[0] + w / 2, c[1] + h / 2
    s = r * (1 - math.sqrt(0.5))
    out = [line((x0 + r, y0), (x1 - r, y0), (k, 0)), line((x1, y0 + r), (x1, y1 - r), (k, 1)),
           line((x1 - r, y1), (x0 + r, y1), (k, 2)), line((x0, y1 - r), (x0, y0 + r), (k, 3))]
    out += [arc((x1 - r, y0), (x1 - s, y0 + s), (x1, y0 + r), (k, 4)),
            arc((x1, y1 - r), (x1 - s, y1 - s), (x1 - r, y1), (k, 5)),
            arc((x0 + r, y1), (x0 + s, y1 - s), (x0, y1 - r), (k, 6)),
            arc((x0, y0 + r), (x0 + s, y0 + s), (x0 + r, y0), (k, 7))]
    return "".join(out)


def corners(c, dx, dy):
    return [(c[0] - dx, c[1] - dy), (c[0] + dx, c[1] - dy), (c[0] + dx, c[1] + dy), (c[0] - dx, c[1] + dy)]


def rect(c, k="rect"):
    s = rect_outline(c, 50.8, 38.1, 2.54, k)
    for i, p in enumerate(corners(c, 20.32, 13.97)):
        s += footprint(f"H{i + 1}", p, [("", "np_thru_hole", (0, 0), 3.2)], k)
    s += footprint("J1", (c[0] - 3.81, c[1] - 7.62), [(str(n + 1), "thru_hole", (2.54 * n, 0), 1.0)
                                                      for n in range(4)], k)
    s += footprint("J2", (c[0], c[1] + 7.62), [("1", "thru_hole", (0, 0), (1.0, 2.0))], k)
    for i in range(6):
        s += via((c[0] - 12.7 + 5.08 * i, c[1] + 2.54), 0.3, k)
    return s


def round_(c, k="round"):
    s = circle(c, 25.4, (k, 0)) + circle(c, 5.0, (k, 1))
    for i in range(3):
        a = math.radians(90 + 120 * i)
        s += footprint(f"H{i + 1}", (c[0] + 19 * math.cos(a), c[1] - 19 * math.sin(a)),
                       [("", "np_thru_hole", (0, 0), 3.2)], k)
    s += footprint("U1", (c[0] + 10.16, c[1]), [("1", "thru_hole", (0, 0), 0.8), ("2", "thru_hole", (0, 2.54), 0.8)], k)
    for i in range(4):
        s += via((c[0] - 7.62 + 5.08 * i, c[1] + 10.16), 0.3, k)
    return s


def arcs(c, k="arcs"):
    s = arcs_outline(c, 50.8, 38.1, 3.175, k)
    for i, p in enumerate(corners(c, 20.32, 13.97)):
        s += footprint(f"H{i + 1}", p, [("", "np_thru_hole", (0, 0), 2.7)], k)
    for i in range(4):
        s += via((c[0] - 7.62 + 5.08 * i, c[1]), 0.3, k)
    s += via((c[0], c[1] + 5.08), 0.2, k, ("F.Cu", "In1.Cu"), "blind")
    return s


def main(template):
    with open(template, encoding="utf-8", newline="") as fh:
        base = fh.read().replace("\r\n", "\n")
    i = base.index("\t(embedded_fonts")
    for name, items in (("rect", rect(GOOD)), ("round", round_(GOOD)), ("arcs", arcs(GOOD)),
                        ("offsheet", rect((GOOD[0] - 182.88, GOOD[1] - 96.52), "offsheet"))):
        d = HERE / name
        d.mkdir(exist_ok=True)
        with open(d / f"{name}.kicad_pcb", "w", encoding="utf-8", newline="") as fh:
            fh.write((base[:i] + items + base[i:]).replace("\n", "\r\n"))
        shutil.copyfile(Path(template).with_suffix(".kicad_pro"), d / f"{name}.kicad_pro")
        print(f"wrote {d / name}.kicad_pcb")


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit(__doc__.split("Usage:")[1])
    main(sys.argv[1])
