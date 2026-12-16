"""assembly.py -- technician assembly drawing PDF for a KiCad board

Library module of the fabspec plugin (imported by fabspec/package.py). Port of an earlier
standalone script that needed LibreOffice and pdfunite; this one needs only kicad-cli,
reportlab and pypdf.

Reads <board>.kicad_pcb, fabrication/<name>_BOM.csv (exported from the
schematic with kicad-cli when it is missing) and, if present,
fabrication/PnP/*-all-pos.csv, and writes fabrication/<name>_ASSEMBLY.pdf:
  1. assembly notes + parts list (INSTALL / DO NOT INSTALL tables)
  2. top assembly view (F.Fab, DNP crossed out, GSFC title block)
  3. bottom assembly view (B.Fab, mirrored)
  4. 3D reference renders
Pages 2 and 3 are plotted by kicad-cli from a temporary copy of the board in
.fabspec-XXXX.tmp/ inside the board directory (removed afterwards), on the
tree's own templates/500-PG-8700.2.5.kicad_wks sheet. kicad-cli numbers every
single-view plot "1 of 1", so each page gets its own copy of the sheet with its
sheet number and the document's sheet count written in, and the title block's
third title line (COMMENT1) reads ASSEMBLY DRAWING. The board file is not changed.
Their DWG NO box (COMMENT2) is the board's own number unless cfg has dwg_no.

Optional fabrication/assembly_overrides.csv (Reference, Value, Description,
Manufacturer, MPN, Note) installs a part the BOM marks DNP, with the given
fields, and adds its Note to the drawing notes. Use it for build deviations
that aren't in the schematic yet.

cfg is the board toml's [assembly] table (or {}); every key is optional:
  paper        "A3"   KiCad paper name of the four pages (A0-A5, A-E)
  scale        3      plot scale of pages 2 and 3
  min_ref_mm   0.7    smallest Fab-layer reference text height
  high_z_parts []     value prefixes of high-impedance parts (case-insensitive)
  high_z_note  ""     note text when one is fitted; {refs} = their references.
                      No note without both keys.
  workmanship  ""     closing line of the notes; none when empty
  dwg_no       ""     the assembly drawing's own drawing number, printed in the DWG NO
                      box of the top and bottom views; empty keeps the board's number
  frames       auto   references of the DNP parts drawn as frames (outlined, no X, so the
                      parts inside stay readable); auto: every DNP part whose outline
                      encloses another part on its side
  polarized    regex  footprints that get the orientation note
  to_can       regex  footprints that get the metal-can note

Usage:
  from fabspec import assembly
  assembly.build(cli, pcb, cfg, report) -> Path
  assembly.settings(cfg), assembly.export_bom(cli, board_dir, name, out_rel)

Outputs:
  fabrication/<name>_ASSEMBLY.pdf next to the board. Raises FabError for
  anything the user can fix; never prints (progress goes to report(str)).

Library: imported by fabspec/package.py (step "assembly")
"""
import csv
import html
import math
import re
import shutil
import tempfile
from pathlib import Path

from . import FabError
from .runner import TEMPLATES, replace_file

SHEET_NAME = "500-PG-8700.2.5.kicad_wks"  # GSFC title block
SHEETS = 4  # pages of the assembly PDF: notes, top, bottom, 3D reference
PLOT_LAYERS = {"Edge.Cuts", "F.Fab", "B.Fab"}
FONTS = Path(__file__).resolve().parent / "fonts"

DEFAULTS = {
    "paper": "A3",
    "scale": 3,
    "min_ref_mm": 0.7,  # 2.1 mm printed at 3:1; 0603 refs are ~0.4 mm
    "high_z_parts": [],
    "high_z_note": "",
    "workmanship": "",
    "dwg_no": "",
    "frames": None,  # None: every DNP part whose outline encloses another part
    "polarized": r"SOIC|SOT|TO-|Diode|LED|CP_|Tantalum|MMCX",
    "to_can": r"TO-(18|46|5|39)\b",
}

# KiCad paper names -> (width, height) in mm, landscape
PAPERS = {
    "A5": (210, 148), "A4": (297, 210), "A3": (420, 297), "A2": (594, 420),
    "A1": (841, 594), "A0": (1189, 841),
    "A": (279.4, 215.9), "B": (431.8, 279.4), "C": (558.8, 431.8),
    "D": (863.6, 558.8), "E": (1117.6, 863.6),
}


def settings(cfg):
    """cfg merged over DEFAULTS, validated."""
    unknown = sorted(set(cfg) - set(DEFAULTS))
    if unknown:
        raise FabError(f"[assembly] has unknown key(s) {', '.join(unknown)}; "
                       f"known: {', '.join(DEFAULTS)}")
    s = {**DEFAULTS, **cfg}
    if s["paper"] not in PAPERS:
        raise FabError(f'[assembly] paper = "{s["paper"]}" is not one of {", ".join(PAPERS)}')
    try:
        s["scale"] = float(s["scale"])
        s["min_ref_mm"] = float(s["min_ref_mm"])
    except (TypeError, ValueError):
        raise FabError("[assembly] scale and min_ref_mm must be numbers")
    if not isinstance(s["dwg_no"], str):
        raise FabError("[assembly] dwg_no must be a string")
    s["dwg_no"] = s["dwg_no"].strip()
    if not isinstance(s["high_z_parts"], (list, tuple)):
        raise FabError("[assembly] high_z_parts must be a list of strings")
    if s["frames"] is not None and (not isinstance(s["frames"], (list, tuple))
                                    or not all(isinstance(r, str) for r in s["frames"])):
        raise FabError("[assembly] frames must be a list of references")
    for k in ("polarized", "to_can"):
        try:
            s[k + "_re"] = re.compile(s[k], re.I)
        except re.error as e:
            raise FabError(f"[assembly] {k} is not a valid regular expression: {e}")
    return s


def natural_key(ref):
    m = re.match(r"([A-Za-z]+)(\d+)", ref)
    return (m.group(1), int(m.group(2))) if m else (ref, 0)


def top_level_items(text):
    """Yield (start, end) spans of the depth-1 s-expressions in a .kicad_pcb."""
    depth, start, in_str, esc = 0, None, False, False
    for i, ch in enumerate(text):
        if in_str:
            if ch == '"' and not esc:
                in_str = False
            esc = ch == "\\" and not esc
            continue
        if ch == '"':
            in_str = True
        elif ch == "(":
            depth += 1
            if depth == 2:
                start = i
        elif ch == ")":
            if depth == 2:
                yield start, i + 1
            depth -= 1


def footprints(pcb_text):
    """Yield (start, end, ref, layer, origin, bbox) for each footprint; bbox spans its
    pads and courtyard, rotated into board coordinates."""
    for s, e in top_level_items(pcb_text):
        item = pcb_text[s:e]
        if not item.startswith("(footprint"):
            continue
        ref = re.search(r'\(property "Reference" "([^"]+)"', item).group(1)
        layer = re.search(r'\(layer "([FB])\.Cu"\)', item).group(1)
        x0, y0, *rot = map(float, re.search(r"\(at ([-\d.]+) ([-\d.]+)(?: ([-\d.]+))?\)", item)
                           .group(0)[4:-1].split())
        a = math.radians(rot[0] if rot else 0)
        pts = []
        for child in item.split("\n\t\t(")[1:]:
            if child.startswith("pad ") or (child.startswith("fp_") and "CrtYd" in child):
                for x, y in re.findall(r"\((?:at|start|end|center|xy) ([-\d.]+) ([-\d.]+)", child):
                    x, y = float(x), float(y)
                    pts.append((x0 + x * math.cos(a) + y * math.sin(a),
                                y0 - x * math.sin(a) + y * math.cos(a)))
        xs, ys = [p[0] for p in pts] or [x0], [p[1] for p in pts] or [y0]
        yield s, e, ref, layer, (x0, y0), (min(xs), min(ys), max(xs), max(ys))


def plot_copy(pcb_text, installed, paper, min_ref_mm, named_frames=None):
    """Board text for plotting: `paper` paper, no aux origin, and board-level graphics
    on unplotted layers removed (kicad-cli centers the plot on the bounding box
    of *all* items, so off-board notes would push the board off the sheet), and
    Fab-layer reference text enlarged to min_ref_mm so small parts stay legible.
    The DNP flag is cleared on `installed` refs (overrides) and on DNP frames, so their
    X doesn't cross fitted parts: the DNP parts in `named_frames`, or when it is None,
    every DNP part that encloses another part (shield cans).
    Returns (text, frame refs)."""
    def grow_ref(m):
        s = m.group(0)
        size = re.search(r"\(size ([\d.]+) ([\d.]+)\)", s)
        if not size or float(size.group(1)) >= min_ref_mm:
            return s
        s = s.replace(size.group(0), f"(size {min_ref_mm} {min_ref_mm})")
        return re.sub(r"\(thickness [\d.]+\)", f"(thickness {min_ref_mm * 0.15:.3f})", s)

    fps = list(footprints(pcb_text))
    frames = set()
    for s, e, ref, side, _, (x1, y1, x2, y2) in fps:
        if not re.search(r"\(attr [^)]*\bdnp\b", pcb_text[s:e]):
            continue
        if named_frames is not None:
            if ref in named_frames:
                frames.add(ref)
        elif any(x1 < x < x2 and y1 < y < y2 for *_, r, sd, (x, y), _ in fps
                 if r != ref and sd == side):
            frames.add(ref)
    edits = []
    for s, e in top_level_items(pcb_text):
        item = pcb_text[s:e]
        if re.match(r"\((gr_\w+|dimension)\b", item):
            layer = re.search(r'\(layer "([^"]+)"', item)
            if layer and layer.group(1) not in PLOT_LAYERS:
                edits.append((s, e, ""))
    for s, e, ref, *_ in fps:
        if ref in installed or ref in frames:
            edits.append((s, e, re.sub(r"(\(attr [^)]*?) dnp\b", r"\1", pcb_text[s:e], count=1)))
    out, last = [], 0
    for s, e, new in sorted(edits):
        out += [pcb_text[last:s], new]
        last = e
    out.append(pcb_text[last:])
    t = "".join(out)
    t = re.sub(r'\(fp_text user "\$\{REFERENCE\}"(?:(?!\(fp_text|\(pad |\(footprint ).)*?'
               r'\(size [\d.]+ [\d.]+\)(?:\s*\(thickness [\d.]+\))?', grow_ref, t, flags=re.S)
    t = re.sub(r'\(paper "[^"]*"\)', f'(paper "{paper}")', t, count=1)
    return t.replace("(useauxorigin yes)", "(useauxorigin no)"), sorted(frames, key=natural_key)


def title_block(pcb_text):
    tb = re.search(r"\(title_block(.*?)\n\t\)", pcb_text, re.S)
    tb = tb.group(1) if tb else ""
    get = lambda k: (re.search(rf'\({k} "([^"]*)"', tb) or [None, ""])[1]
    # GSFC title block: the drawing title is three lines, TITLE, COMPANY and COMMENT1.
    return {"title": " ".join(x for x in (get("title"), get("company"), get("comment 1")) if x),
            "rev": get("rev"),
            "date": (re.search(r'\(comment 3 "([^"]*)"', tb) or [None, get("date")])[1]}


def sheet_copy(sheet_text, number, count):
    """Drawing sheet text with the sheet number (${#}) and sheet count (${##}) as literals:
    kicad-cli plots each view as its own document, so it would print "1 of 1"."""
    return sheet_text.replace("${##}", str(count)).replace("${#}", str(number))


def sides(board_dir, pcb_text):
    pos = sorted((board_dir / "fabrication" / "PnP").glob("*-all-pos.csv"))
    if pos:
        with open(pos[0], newline="", encoding="utf-8-sig") as f:
            return {r["Ref"]: r["Side"] for r in csv.DictReader(f)}
    side = {}
    for s, e in top_level_items(pcb_text):
        item = pcb_text[s:e]
        if item.startswith("(footprint"):
            ref = re.search(r'\(property "Reference" "([^"]+)"', item)
            lay = re.search(r'\(layer "([FB])\.Cu"\)', item)
            if ref and lay:
                side[ref.group(1)] = "top" if lay.group(1) == "F" else "bottom"
    return side


def bom_groups(bom_csv, side, overrides):
    groups = {}
    with open(bom_csv, newline="", encoding="utf-8-sig") as f:
        for r in csv.DictReader(f):
            dnp = bool(r.get("DNP", "").strip())
            if r["Reference"] in overrides:
                o = overrides[r["Reference"]]
                r = {**r, **{k: v for k, v in o.items() if k in r and k != "Reference"}}
                dnp = False
            key = (dnp, r["Value"], r.get("MPN", ""), r["Footprint"])
            g = groups.setdefault(key, {"refs": [], "row": r})
            g["refs"].append(r["Reference"])
    rows = []
    for (dnp, *_), g in groups.items():
        refs = sorted(g["refs"], key=natural_key)
        r = g["row"]
        rows.append({
            "dnp": dnp, "refs": refs, "qty": len(refs), "value": r["Value"],
            "desc": r.get("Description", ""), "mfr": r.get("Manufacturer", ""),
            "mpn": r.get("MPN", ""), "pkg": r.get("Package", "") or r["Footprint"].split(":")[-1],
            "fp": r["Footprint"],
            "side": "/".join(sorted({side.get(x, "—") for x in refs}, reverse=True)),
        })
    rows.sort(key=lambda r: natural_key(r["refs"][0]))
    return [r for r in rows if not r["dnp"]], [r for r in rows if r["dnp"]]


def notes(fit, side, frames, overrides, s):
    def refs(pred):
        return ", ".join(sorted((x for r in fit if pred(r) for x in r["refs"]), key=natural_key))
    n = [
        "ESD-sensitive assembly: work at a grounded ESD station (wrist strap, dissipative mat).",
        "Install the parts in the INSTALL list at the locations shown on the top and bottom views. "
        "Parts crossed out (X) on the views, and listed under DO NOT INSTALL, are not fitted."
        + (f" {', '.join(frames)} (DNP frame) is outlined without an X so the parts inside it "
           "stay readable; those parts ARE installed unless crossed out." if frames else ""),
    ]
    pol = refs(lambda r: s["polarized_re"].search(r["fp"]))
    if pol:
        n.append(f"Orientation-critical parts: {pol}. Match pin 1 / the chamfered corner / the tab "
                 "to the assembly view.")
    cans = refs(lambda r: s["to_can_re"].search(r["fp"]))
    if cans:
        n.append(f"Metal-can parts {cans}: align the tab as drawn, seat flush, trim leads after soldering.")
    bottom = ", ".join(sorted((x for r in fit for x in r["refs"] if side.get(x) == "bottom"),
                              key=natural_key))
    if bottom:
        n.append(f"Bottom-side parts: {bottom}. The bottom view is mirrored (as seen looking at the bottom side).")
    prefixes = tuple(p.upper() for p in s["high_z_parts"])
    hz = [x for r in fit if prefixes and r["value"].upper().startswith(prefixes) for x in r["refs"]]
    if hz and s["high_z_note"]:
        n.append(s["high_z_note"].replace("{refs}", ", ".join(hz)))
    n += [f"{ref}: {o['Note']}" for ref, o in sorted(overrides.items()) if o.get("Note")]
    if s["workmanship"]:
        n.append(s["workmanship"])
    return n


# --- PDF pages (reportlab) -----------------------------------------------------

def _styles():
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont
    try:
        pdfmetrics.getFont("DejaVuSans")
    except KeyError:
        pdfmetrics.registerFont(TTFont("DejaVuSans", str(FONTS / "DejaVuSans.ttf")))
        pdfmetrics.registerFont(TTFont("DejaVuSans-Bold", str(FONTS / "DejaVuSans-Bold.ttf")))
        pdfmetrics.registerFontFamily("DejaVuSans", normal="DejaVuSans", bold="DejaVuSans-Bold",
                                      italic="DejaVuSans", boldItalic="DejaVuSans-Bold")
    base = dict(fontName="DejaVuSans", fontSize=9, leading=11.5)
    return {
        "body": ParagraphStyle("body", **base),
        "h1": ParagraphStyle("h1", fontName="DejaVuSans-Bold", fontSize=15, leading=18, spaceAfter=4),
        "h2": ParagraphStyle("h2", fontName="DejaVuSans-Bold", fontSize=11, leading=14,
                             spaceBefore=10, spaceAfter=3),
        "item": ParagraphStyle("item", leftIndent=14, bulletIndent=0, spaceAfter=2, **base),
        "cell": ParagraphStyle("cell", fontName="DejaVuSans", fontSize=8.5, leading=10.5),
        "dnp": ParagraphStyle("dnp", fontName="DejaVuSans", fontSize=8.5, leading=10.5,
                              textColor="#555555"),
        "th": ParagraphStyle("th", fontName="DejaVuSans-Bold", fontSize=8.5, leading=10.5),
    }


def _column_widths(heads, rows, width, style):
    """Column widths in points: the usual proportions, but never narrower than the longest
    unbreakable word of a column (footprint names are long), shrinking the others to fit."""
    from reportlab.pdfbase.pdfmetrics import stringWidth
    share = [12, 12, 70, 30, 100, 55, 50, 40, 27]
    keys = ("", "", "refs", "value", "desc", "mfr", "mpn", "pkg", "side")
    pad = 10  # cell padding plus a little slack
    floor = []
    for h, k, s in zip(heads, keys, share):
        words = [h]
        for r in rows:
            words += str(r[k]).replace(",", " ").split() if k else []
        floor.append(max(stringWidth(w, style.fontName, style.fontSize) for w in words) + pad)
    fixed = set()
    while True:
        rest = [i for i in range(len(share)) if i not in fixed]
        spare = width - sum(floor[i] for i in fixed)
        widths = [floor[i] if i in fixed else spare * share[i] / sum(share[k] for k in rest)
                  for i in range(len(share))]
        short = [i for i in rest if widths[i] < floor[i]]
        if not short or len(short) == len(rest):
            break
        fixed.update(short)
    if sum(widths) > width:  # even the floors don't fit: shrink everything, words may break
        widths = [w * width / sum(widths) for w in widths]
    return widths


def _table(rows, dnp, width, st):
    from reportlab.lib import colors
    from reportlab.lib.units import mm
    from reportlab.platypus import Paragraph, Table, TableStyle
    heads = ("Item", "Qty", "Reference", "Value", "Description", "Manufacturer", "MPN", "Package", "Side")
    cs = st["dnp" if dnp else "cell"]
    widths = _column_widths(heads, rows, width, cs)
    P = lambda t, style=cs: Paragraph(html.escape(str(t)), style)
    data = [[Paragraph(h, st["th"]) for h in heads]]
    for i, r in enumerate(rows, 1):
        data.append([P(i), P(r["qty"]), P(", ".join(r["refs"])), P(r["value"]), P(r["desc"]),
                     P(r["mfr"]), P(r["mpn"]), P(r["pkg"]), P(r["side"])])
    t = Table(data, colWidths=widths, repeatRows=1, splitByRow=1)
    t.setStyle(TableStyle([
        ("GRID", (0, 0), (-1, -1), 0.5, colors.HexColor("#444444")),
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#dddddd")),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("LEFTPADDING", (0, 0), (-1, -1), 4), ("RIGHTPADDING", (0, 0), (-1, -1), 4),
        ("TOPPADDING", (0, 0), (-1, -1), 2), ("BOTTOMPADDING", (0, 0), (-1, -1), 2),
    ]))
    return t


def write_page1(path, paper, name, tb, note_list, fit, dnp):
    from reportlab.lib.units import mm
    from reportlab.platypus import Paragraph, SimpleDocTemplate
    st = _styles()
    w, h = PAPERS[paper]
    doc = SimpleDocTemplate(str(path), pagesize=(w * mm, h * mm), leftMargin=12 * mm,
                            rightMargin=12 * mm, topMargin=12 * mm, bottomMargin=12 * mm,
                            title=f"{name} assembly drawing")
    E = html.escape
    flow = [Paragraph(f"{E(name)} assembly drawing", st["h1"]),
            Paragraph(f"{E(tb['title'])} — Rev {E(tb['rev'])} — {E(tb['date'])}. Sheets: 1 notes and "
                      "parts list, 2 top view, 3 bottom view, 4 3D reference.", st["body"]),
            Paragraph("Notes", st["h2"])]
    flow += [Paragraph(E(x), st["item"], bulletText=f"{i}.") for i, x in enumerate(note_list, 1)]
    width = (w - 24) * mm
    flow += [Paragraph(f"INSTALL ({sum(r['qty'] for r in fit)} parts)", st["h2"]),
             _table(fit, False, width, st),
             Paragraph(f"DO NOT INSTALL ({sum(r['qty'] for r in dnp)} parts)", st["h2"]),
             _table(dnp, True, width, st)]
    doc.build(flow)


def write_page4(path, paper, name, top_png, bottom_png):
    from reportlab.lib import colors
    from reportlab.lib.units import mm
    from reportlab.platypus import Image, Paragraph, SimpleDocTemplate, Table, TableStyle
    st = _styles()
    w, h = PAPERS[paper]
    doc = SimpleDocTemplate(str(path), pagesize=(w * mm, h * mm), leftMargin=12 * mm,
                            rightMargin=12 * mm, topMargin=12 * mm, bottomMargin=12 * mm,
                            title=f"{name} 3D reference")
    side = 137 * mm  # 520 px at 96 dpi
    t = Table([[Paragraph("Top", st["th"]), Paragraph("Bottom", st["th"])],
               [Image(str(top_png), side, side), Image(str(bottom_png), side, side)]],
              colWidths=[side + 8 * mm] * 2, hAlign="LEFT")
    t.setStyle(TableStyle([("GRID", (0, 0), (-1, -1), 0.5, colors.HexColor("#444444")),
                           ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#dddddd")),
                           ("VALIGN", (0, 0), (-1, -1), "TOP")]))
    doc.build([Paragraph(f"{html.escape(name)} — 3D reference (not to scale)", st["h1"]), t])


# --- build ---------------------------------------------------------------------

def export_bom(cli, board_dir, name, out_rel):
    """Export a BOM CSV from the schematic, in the column layout the assembly drawing reads:
    one row per reference, the fields assembly reads, plus the usual extras."""
    sch = f"{name}.kicad_sch"
    if not (board_dir / sch).exists():
        raise FabError(f"no fabrication/{name}_BOM.csv and no {sch} to export one from")
    fields = ("Reference,QUANTITY,Value,Footprint,Datasheet,Manufacturer,Package,Description,URL,MPN,"
              "Digikey,Part Type,Tolerance,Voltage Rating,Mounting Type,Power Rating,DNP")
    labels = fields.replace("QUANTITY", "Qty")
    cli.run(["sch", "export", "bom", "--fields", fields, "--labels", labels,
             "-o", out_rel, sch], board_dir)


def build(cli, pcb, cfg, report):
    s = settings(cfg or {})
    pcb = Path(pcb).resolve()
    board_dir, name = pcb.parent, pcb.stem
    fab = board_dir / "fabrication"
    out = fab / f"{name}_ASSEMBLY.pdf"
    bom = fab / f"{name}_BOM.csv"
    pcb_text = pcb.read_text(encoding="utf-8")
    tb = title_block(pcb_text)
    side = sides(board_dir, pcb_text)
    overrides = {}
    ovr_csv = fab / "assembly_overrides.csv"
    if ovr_csv.exists():
        with open(ovr_csv, newline="", encoding="utf-8-sig") as f:
            overrides = {r["Reference"]: r for r in csv.DictReader(f)}
    plot_text, frames = plot_copy(pcb_text, overrides, s["paper"], s["min_ref_mm"], s["frames"])
    # COMMENT5 is the title block's DRAWING FILE: this drawing, not the fabrication drawing.
    plot_text = re.sub(r'\(comment 5 "[^"]*"\)', f'(comment 5 "{out.name}")', plot_text, count=1)
    if s["dwg_no"]:  # COMMENT2 is the DWG NO box: the assembly drawing's own number
        text = s["dwg_no"].replace("\\", "\\\\").replace('"', '\\"')
        plot_text, n = re.subn(r'\(comment 2 "[^"]*"\)', lambda m: f'(comment 2 "{text}")',
                               plot_text, count=1)
        if not n:
            plot_text = plot_text.replace("(title_block", f'(title_block\n\t\t(comment 2 "{text}")', 1)
    # COMMENT1 is the third title line; page 1 calls this document the assembly drawing.
    plot_text = re.sub(r'\(comment 1 "[^"]*"\)', '(comment 1 "ASSEMBLY DRAWING")', plot_text, count=1)

    fab.mkdir(exist_ok=True)
    tmp = Path(tempfile.mkdtemp(prefix=".fabspec-", suffix=".tmp", dir=board_dir))
    rel = tmp.name
    try:
        if not bom.exists():
            report(f"No fabrication/{bom.name}: exporting a BOM from the schematic")
            export_bom(cli, board_dir, name, f"{rel}/bom.csv")
            bom_use = tmp / "bom.csv"
        else:
            bom_use = bom
        fit, dnp = bom_groups(bom_use, side, overrides)

        # Views are plotted from a temp copy (with its .kicad_pro, for text variables) on the
        # tree's own GSFC sheet; --drawing-sheet overrides whatever sheet the board names.
        (tmp / f"{name}.kicad_pcb").write_text(plot_text, encoding="utf-8", newline="\n")
        pro = board_dir / f"{name}.kicad_pro"
        if pro.exists():
            shutil.copyfile(pro, tmp / pro.name)
        sheet_text = (TEMPLATES / SHEET_NAME).read_text(encoding="utf-8")
        for number in (2, 3):  # each view is its own sheet of the document
            (tmp / f"sheet{number}.kicad_wks").write_text(
                sheet_copy(sheet_text, number, SHEETS), encoding="utf-8", newline="\n")
        common = ["--mode-single", "--ibt", "--cdnp", "--ev", "--black-and-white",
                  "--scale", f"{s['scale']:g}"]
        tpcb = f"{rel}/{name}.kicad_pcb"
        report("Plotting the top assembly view")
        cli.run(["pcb", "export", "pdf", *common, "-l", "F.Fab,Edge.Cuts",
                 "--drawing-sheet", f"{rel}/sheet2.kicad_wks",
                 "-o", f"{rel}/2_top.pdf", tpcb], board_dir)
        report("Plotting the bottom assembly view")
        cli.run(["pcb", "export", "pdf", *common, "--mirror", "-l", "B.Fab,Edge.Cuts",
                 "--drawing-sheet", f"{rel}/sheet3.kicad_wks",
                 "-o", f"{rel}/3_bottom.pdf", tpcb], board_dir)
        # 3D renders use the real board so 3D model paths resolve.
        for side_name in ("top", "bottom"):
            report(f"Rendering the {side_name} 3D view")
            cli.run(["pcb", "render", "--side", side_name, "--quality", "high",
                     "--background", "opaque", "--width", "1600", "--height", "1600",
                     "-o", f"{rel}/render_{side_name}.png", pcb.name], board_dir)

        report("Writing the notes and parts list")
        try:
            write_page1(tmp / "1_notes.pdf", s["paper"], name, tb,
                        notes(fit, side, frames, overrides, s), fit, dnp)
            write_page4(tmp / "4_3d.pdf", s["paper"], name, tmp / "render_top.png",
                        tmp / "render_bottom.png")
        except ImportError as e:
            raise FabError(f"the assembly drawing needs reportlab ({e}); see requirements.txt")
        from . import pdf
        merged = tmp / "assembly.pdf"
        pdf.merge([tmp / f for f in ("1_notes.pdf", "2_top.pdf", "3_bottom.pdf", "4_3d.pdf")], merged)
        replace_file(merged, out)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    report(f"Wrote {out.relative_to(board_dir).as_posix()}")
    return out
