"""older_stackup.py -- warn when a drawing's stack-up meets the drill table, and move it below on request (#72)

A drawing drafted before the round-2 fixes keeps its stack-up at a fixed page position, so a
growing drill table can run into it.  A new draft hangs the stack-up from `DT_BOTTOM` (the drill
table's bottom) instead.  FORMAT.md, "Moving the stack-up of an older drawing", gives the hand
edit; this module checks for the problem when a drawing is drawn and applies that edit when the
user asks for it (nothing here runs on its own, and no toml is rewritten without a call to
`fix_file`).

The check measures what the edit sets: the stack-up's `at` y, less its `legend_primary` lines,
must be at least `GAP` (the draft's top margin, 16 mm) below the drill table's bottom.  A new
draft, and an older toml after the edit, sit exactly there; the stack-up's title then clears
the table by `GAP - TITLE_UP` (9 mm).  Only the y is compared: a stack-up placed beside the drill
table, not under it, is reported too.

Usage:
  from fabspec import older_stackup
  rows = older_stackup.find(pcb, toml_text)        # -> [(sheet key, index, title clearance mm)], [] when fine
  older_stackup.warning(rows)                      # -> the sentence the log and the window show
  older_stackup.question(toml_text, rows)          # -> what the window asks before the fix
  older_stackup.fix_file(toml_path, rows)          # -> True when the file changed; only the edited lines move
  older_stackup.fix_text(toml_text, rows)          # the same on a string
  (drawing.edit_text calls `check` itself and adds `warning(rows)` to the stack-up sentences it returns.)

Outputs:
  fix_file writes the toml (through a temporary file, line endings kept) only when the result differs.
  FabError when the toml is not laid out as the edit expects (it is then left as it is).

Library: imported by drawing.py (late) and by gui.py (the window's Move stack-up button)
"""
import copy
import re
import tomllib
from pathlib import Path

from . import FabError, drawing, spec

GAP = 16.0        # mm: the stack-up hangs this far under the drill table (draft.MARGIN[1], the top margin)
TITLE_UP = 7.0    # mm: Draw.stackup puts the title this far above the first layer's top (and above its legend lines)
EPS = 0.01        # mm: layout arithmetic noise

SECTION = "Moving the stack-up of an older drawing"
LEAD = "the stack-up meets the drill table"        # how the warning starts (the window looks for it)
NAME = "DT_BOTTOM"
NAME_VALUE = "table_bottom('drill_table')"


def _lines(st):
    """How many `legend_primary` lines the stack-up item `st` has above its first layer."""
    return len(st.get("legend_primary", {}).get("labels", []))


def check(d, off, two, data):
    """-> [(sheet key, index, clearance)] for each printed stack-up that is under a printed drill table
    on its own sheet and closer than `GAP` to it.  `clearance` is its title's top minus the table's bottom
    in mm (negative: the title is inside the table).  `d`, `off`, `two`: as drawing._stackups; `data`: the
    drawing's Data."""
    rows = []
    for (key, i), st in drawing._stackups(d, off, two):
        sheet = int(key[len("sheet"):])
        if not any(it.get("type") == "table" and it.get("group") == "drill_table" and it.get("group") not in off
                   for it in d.get(key, [])):
            continue
        bottom = data.table_bottom(d, "drill_table", sheet)
        top = data.pt(st["at"]).y - _lines(st) * data.ns["PITCH"]       # what the edit puts GAP under `bottom`
        if top < bottom + GAP - EPS:
            rows.append((key, i, top - TITLE_UP - bottom))
    return rows


def warning(rows):
    """-> one sentence, in the window's words, for the rows of `check`."""
    def one(r):
        sheet, c = r[0][len("sheet"):], r[2]
        if c < 0:
            return f"on sheet {sheet} its title is {-c:.1f} mm inside the drill table"
        return f"on sheet {sheet} its title is only {c:.1f} mm below the drill table (a new draft leaves {GAP - TITLE_UP:g} mm)"

    return (LEAD + ": " + "; ".join(one(r) for r in rows) + f". FORMAT.md, \"{SECTION}\", "
            "moves it below the table")


def question(toml_text, rows, name="fab_drawing.toml"):
    """-> what the window asks before `fix_file` runs on `toml_text` for `rows`: which lines of the file `name` change."""
    add = NAME not in tomllib.loads(toml_text).get("geometry", {})
    n = len(rows) + add
    what = ([f"{NAME} is added to [geometry]"] if add else []) + [
        "the stack-up's y is rewritten" if len(rows) == 1 else f"the y of {len(rows)} stack-ups is rewritten"]
    return (f"Move the stack-up below the drill table? {'One' if n == 1 else 'Two' if n == 2 else n} "
            f"line{'s' if n != 1 else ''} of {name} change{'s' if n == 1 else ''}: " + ", and ".join(what)
            + ". Nothing else is touched.")


def find(pcb, toml_text):
    """-> `check`'s rows for the drawing `toml_text` of the board file `pcb`, drawn as the board is now.
    FabError when the toml or the board can't be read or drawn."""
    try:
        data = tomllib.loads(toml_text)
    except tomllib.TOMLDecodeError as e:
        raise FabError(f"the drawing file can't be read: {e}")
    pcb = Path(pcb)
    try:
        raw = pcb.read_bytes().decode("utf-8")
    except OSError as e:
        raise FabError(f"{pcb}: {e.strerror or e}")
    d, off, numbers, ctx = drawing.resolve_spec(data, pcb)
    paper = d.get("page", {}).get("paper", "B")
    if paper not in drawing.PAPER:
        raise FabError(f"paper {paper!r}: use one of {', '.join(drawing.PAPER)}")
    view2 = d.get("page", {}).get("sheet2_view", "secondary")
    draw = drawing.Draw(drawing.Out(drawing.PAPER[paper][0], dict(drawing.STYLE, **d.get("style", {})),
                                    mirror2=view2 == "secondary"))
    board = drawing.Board(raw.replace("\r\n", "\n"))
    dd = drawing.Data(board, d, drawing.PAPER[paper], draw, numbers, ctx.words if ctx else None)
    return check(d, off, bool(d.get("sheet2")) and "sheet2" not in off, dd)


# ---------------------------------------------------------------- the edit
_ITEM = re.compile(r"[ \t]*\[\[[ \t]*(sheet\d+)[ \t]*\]\][ \t]*(?:#.*)?")
_GEOMETRY = re.compile(r"[ \t]*\[[ \t]*geometry[ \t]*\][ \t]*(?:#.*)?")


def _layout(text):
    """-> (geometry, items): `geometry` is None, or {"keys": names, "end": index of the end of its last line};
    `items` maps (sheet key, index) of each `[[sheetN]]` table to {key: (value start, value end)}."""
    geometry, items, seen, cur, geo = None, {}, {}, None, False
    pos = 0
    while pos < len(text):
        end = spec._line_end(text, pos)
        line = text[pos:end]
        nxt = spec._after_eol(text, end)
        if line.lstrip().startswith("["):
            m = _ITEM.fullmatch(line)
            geo = bool(_GEOMETRY.fullmatch(line))
            if geo:
                geometry = {"keys": set(), "end": end}
            if m:
                k = m.group(1)
                seen[k] = seen.get(k, -1) + 1
                cur = items[(k, seen[k])] = {}
            else:
                cur = None
            pos = nxt
            continue
        m = spec._ANY_KEY.match(line)
        if m:
            vs = pos + m.end()
            ve = spec._value_end(text, vs)
            vend = spec._line_end(text, ve)
            kp = spec._key_path(m.group(1))
            if kp and len(kp) == 1:
                if geo:
                    geometry["keys"].add(kp[0])
                    geometry["end"] = vend
                elif cur is not None:
                    cur[kp[0]] = (vs, ve)
            nxt = spec._after_eol(text, vend)
        pos = nxt
    return geometry, items


def _y_span(text, vs, ve):
    """-> (start, end) of the second element of the array literal `text[vs:ve]`; FabError if it has not two."""
    cuts, depth, q, i = [], 0, None, vs
    if text[vs] != "[":
        raise FabError("the stack-up's `at` is not a [x, y] array")
    while i < ve:
        c = text[i]
        if q:
            if c == "\\" and q == '"':
                i += 1
            elif c == q:
                q = None
        elif c in "\"'":
            q = c
        elif c in "[({":
            depth += 1
        elif c in "])}":
            depth -= 1
        elif c == "," and depth == 1:
            cuts.append(i)
        i += 1
    if len(cuts) not in (1, 2):                   # one comma, or a trailing one
        raise FabError("the stack-up's `at` is not a [x, y] array")
    start = cuts[0] + 1
    stop = cuts[1] if len(cuts) == 2 else ve - 1          # before the trailing comma, or the closing bracket
    while text[start] in " \t\r\n":
        start += 1
    while text[stop - 1] in " \t\r\n":
        stop -= 1
    return start, stop


def fix_text(text, rows):
    """-> `text` with FORMAT.md's recipe applied to the stack-ups of `rows` (`find`'s rows): `DT_BOTTOM` added to
    the end of [geometry] if the toml has no such name, and each stack-up's `at` y written as
    "DT_BOTTOM + 16 + <n> * PITCH", <n> = its number of `legend_primary` lines; the x stays.  Nothing else
    changes: the result is accepted only if tomllib reads it back as the old toml but for those values.
    FabError when the toml is not laid out so that this can be done."""
    if not rows:
        return text
    try:
        doc = tomllib.loads(text)
    except tomllib.TOMLDecodeError as e:
        raise FabError(f"the drawing file can't be read: {e}")
    geometry, items = _layout(text)
    if "geometry" in doc and geometry is None:
        raise FabError("[geometry] is not a table of its own in the drawing file, so the stack-up can't be moved "
                       f"by the tool: edit it by hand (FORMAT.md, \"{SECTION}\")")
    eol = "\r\n" if "\r\n" in text else "\n"
    edits = []                                    # (start, end, new text)
    new_y = {}
    for key, i, _ in rows:
        span = items.get((key, i), {}).get("at")
        if span is None or i >= len(doc.get(key, [])) or doc[key][i].get("type") != "stackup" or \
                not isinstance(doc[key][i].get("at"), list) or len(doc[key][i]["at"]) != 2:
            raise FabError(f"the stack-up ({key} item {i + 1}) is not a [[{key}]] table with an `at` line in the "
                           f"drawing file, so edit it by hand (FORMAT.md, \"{SECTION}\")")
        ys, ye = _y_span(text, *span)
        new_y[(key, i)] = f"DT_BOTTOM + {GAP:g} + {_lines(doc[key][i])} * PITCH"
        edits.append((ys, ye, f'"{new_y[(key, i)]}"'))
    if NAME not in doc.get("geometry", {}):
        line = f'{NAME} = "{NAME_VALUE}"'
        if geometry is None:                      # no [geometry]: a table of its own at the end
            at = len(text.rstrip("\r\n"))
            edits.append((at, len(text), eol + eol + "[geometry]" + eol + line + eol))
        else:
            edits.append((geometry["end"], geometry["end"], eol + line))
    out = text
    for s, e, r in sorted(edits, key=lambda x: (x[0], x[1]), reverse=True):
        out = out[:s] + r + out[e:]
    try:
        back = tomllib.loads(out)
    except tomllib.TOMLDecodeError:
        back = None
    want = copy.deepcopy(back) if back else None
    if want is not None:                          # put back the values the edit meant to change, then compare
        for (key, i), expr in new_y.items():
            if want[key][i]["at"][1] != expr:
                want = None
                break
            want[key][i]["at"] = doc[key][i]["at"]
    if want is not None and NAME not in doc.get("geometry", {}):
        if want.get("geometry", {}).pop(NAME, None) != NAME_VALUE:
            want = None
        elif not want["geometry"] and "geometry" not in doc:
            del want["geometry"]
    if want != doc:
        raise FabError(f"the stack-up could not be moved safely, so the drawing file is unchanged: edit it by "
                       f"hand (FORMAT.md, \"{SECTION}\")")
    return out


def fix_file(toml_path, rows):
    """Apply `fix_text` to the drawing file `toml_path`.  -> True if the file was written (only when it changes)."""
    try:
        with open(toml_path, encoding="utf-8", newline="") as fh:
            text = fh.read()
    except OSError as e:
        raise FabError(f"{toml_path}: {e.strerror or e}")
    out = fix_text(text, rows)
    if out == text:
        return False
    spec._replace_text(toml_path, out)
    return True
