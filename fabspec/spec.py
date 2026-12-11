"""spec.py -- the fab spec: standards and parameters that generate the drawing notes

Headless (no wx).  The library (fabspec/library/options.toml, notes.toml, presets/*.toml,
plus project presets in fab_presets/ directories) describes options, a note catalogue and
presets.  A drawing toml's `[spec]` table records the user's choices; `resolve()` turns
library + choices + board facts into a `Spec`, `render_notes()` turns that into the
`LABEL|TEXT` lines that fabspec.drawing reads as `[notes].text`, and `write_spec()` saves
the choices back into the toml without touching any other byte of the file.

Value order (first hit wins): an option with `from_board` is owned by Board Setup: it takes the board
fact when the board states it and nothing else, and when Board Setup leaves it unset it holds its
default and is listed in `Spec.unset` (source "unset").  Neither `[spec.values]` / `[spec.custom]`, the
preset's values, nor a lock fills the gap (a value kept in the file is ignored, with a warning);
the strict `resolve` (the command line, Generate, Refresh preview) refuses a spec with an unset
option, naming each Board Setup field to fill in; `board_when` on an option says when the board
must state it (inner copper only with more than two layers).  For every other option: `[spec.values]`
/ `[spec.custom]` (a preset-required key only with an override), the preset's values, a `sets` of
another chosen option, the option's `default`.  A value from `[spec.values]` or the preset whose
`requires` names an option the board states otherwise gives way (Board Setup decides): it is derived
again as if it had not been set (the preset's value, a `sets`, the default), `Spec.followed` says so in
one line, and `Spec.stale` lists the drawing file's entries Generate and the command line then remove
(`follow_board`), with those of the board-owned options that the board overrides.  It does not give way
when the preset requires it, or when the value derived again is ruled out too: then it is a conflict.
`Spec.conflicts` lists the ways a spec contradicts itself; the strict `resolve` refuses such a spec too,
the GUI cannot save it.  With no board facts (`facts` empty: library-only resolution) no option is owned
by Board Setup.

A drawing element can be paired with notes (elements.toml `notes`): the two are on or off together.
`element_change` / `note_change` (the window's logic) switch both; `resolve` only warns, in
`Spec.warnings` and `Spec.out_of_step`, about a pair a file has out of step, and never rewrites it.
Switching on an element that has only the draft's commented-out sample items (datums, frames, hole
tags: `sample_blocks`) uncomments them in a `DrawText`, the window's copy of the drawing toml.

Headless: standard library only, no wx.

Usage:
  from fabspec import spec
  lib = spec.load_library(BOARD_DIR)                    # built-in library plus fab_presets/ of the board
  facts = spec.board_facts(PCB)                         # what the board file states
  data, table = spec.read_spec_table(TOML)              # the toml's dict, its [spec] table or None
  s = spec.resolve(lib, table, facts, strict=True)      # -> Spec; raises FabError on a contradiction
  lines = spec.render_notes(s)                          # -> the LABEL|TEXT lines for [notes].text
  spec.write_spec(TOML, table)                          # saves [spec]: only what changed is edited, every other byte kept
  spec.follow_board(TOML, lib, facts, data)             # removes Spec.stale from the file -> lines to show
  spec.output_rules(chosen)                             # -> (outputs to make, the ones forced on by the zip)
  spec.window_mode(toml_exists, can_draft, drafted)     # "draft" | "drafted" | "normal" (the FabSpec window)
  spec.generate_blocked(s, chosen, mode)                # why Generate cannot run now, or ""
  spec.output_pdfs(pcb)                                 # [(label, path)] of the PDFs that exist (Open PDF menu)

Outputs:
  None from the functions except write_spec, which edits only what changed in the [spec] tables of
  the toml it is given (comments and layout of the other lines stay), and follow_board, which
  removes only `Spec.stale` from it.  User-facing errors are raised as FabError; nothing is printed.

Library: imported by fabspec/gui.py, preview.py, draft.py and older_stackup.py; lazily by
fabspec/drawing.py (when the toml has a [spec] table or its stack-up labels are checked),
fabspec/package.py and ui.py (board facts)
"""
import ast
import dataclasses
import os
import re
import tomllib
from pathlib import Path

from . import FabError
from .facts import COPPER_OZ_MM            # 1 oz/ft^2 copper, in mm
from .runner import denied_message

LIBRARY_DIR = Path(__file__).resolve().parent / "library"
OUTPUTS = ("fab_pdf", "gerbers", "schematic", "zip", "assembly")
TABS = ("standards", "materials", "vias", "holes", "other")
OPTION_TYPES = ("choice", "bool", "number", "text")
NOTE_KINDS = ("note", "sub", "item")
BOARD_OWNED = ("board", "unset")            # `Spec.source` of an option only Board Setup sets
OUTPUT_FORCED = {"zip": ("fab_pdf", "gerbers", "schematic")}      # an output that needs others made too
UNSET = ("", "none", "not specified", "user defined")   # board values that mean "the board does not say"
                                            # ("User defined": KiCad's free-text finish: the finish is unset)
_STACKUP = "Board Setup > Board Stackup > Physical Stackup"
_FINISH = "Board Setup > Board Stackup > Board Finish"
_SAVED = "; save the board after changing it"
_THICKNESS = f"{_STACKUP} > Thickness column of the layer table (the total is Board thickness from stackup)"
# where in KiCad 10 each board fact is set (checked against the 10.0 source: dialog_board_setup.cpp,
# panel_board_stackup_base.cpp, panel_board_finish_base.cpp, dialog_pad_properties_base.cpp)
FACT_SOURCES = {
    "copper_layers": f"{_STACKUP} > Copper layers",
    "thickness": _THICKNESS,
    "thickness_in": _THICKNESS,
    "copper_thickness": f"{_STACKUP} > Thickness column of each copper row",
    "copper_oz": f"{_STACKUP} > Thickness column of the F.Cu and B.Cu rows",
    "copper_oz_inner": f"{_STACKUP} > Thickness column of the inner copper rows (In1.Cu, In2.Cu, ...)",
    "material": f"{_STACKUP} > Material column of the first dielectric row",
    "stackup": f"{_STACKUP} > the layer table",
    "impedance_controlled": f"{_STACKUP} > Impedance controlled",
    "mask_colour": f"{_STACKUP} > Color column of the F.Mask row",
    "mask_colour_bottom": f"{_STACKUP} > Color column of the B.Mask row",
    "legend_colour": f"{_STACKUP} > Color column of the F.Silkscreen row",
    "legend_colour_bottom": f"{_STACKUP} > Color column of the B.Silkscreen row",
    "copper_finish": f"{_FINISH} > Copper finish",
    "edge_plating": f"{_FINISH} > Plated board edge",
    "edge_connector": f"{_FINISH} > Edge card connectors",
    "castellated_pads": "from the saved board (set on the pads: Pad Properties > Fabrication property "
                        f"> Castellated pad){_SAVED}",
    "blind_buried_vias": "the via types on the board (Via Properties > Via type)",
    "micro_vias": "the via types on the board (Via Properties > Via type)",
    "ipc_type": f"worked out from {_STACKUP} > Copper layers and the via types on the board "
                "(Via Properties > Via type); Board Setup has no field for it",
}
# facts FabSpec works out from other board facts: the window says how instead of where to set them
DERIVED_FACTS = ("ipc_type",)


# ---------------------------------------------------------------- the safe `when` evaluator
_WHEN_NODES = (ast.Expression, ast.BoolOp, ast.And, ast.Or, ast.UnaryOp, ast.Not, ast.Compare,
               ast.Eq, ast.NotEq, ast.In, ast.NotIn, ast.Lt, ast.LtE, ast.Gt, ast.GtE,
               ast.Constant, ast.Name, ast.Load, ast.Tuple, ast.List)


def compile_when(expr, names, where="when"):
    """-> code object for the condition `expr`.  FabError unless it holds only literals, names
    from `names`, ==, !=, in, not in, and, or, not, <, <=, >, >=, tuples and lists."""
    try:
        tree = ast.parse(str(expr).strip(), mode="eval")
    except SyntaxError as e:
        raise FabError(f"{where}: condition {expr!r}: {e.msg}")
    for n in ast.walk(tree):
        if not isinstance(n, _WHEN_NODES):
            raise FabError(f"{where}: condition {expr!r}: {type(n).__name__} is not allowed "
                           "(only literals, names, comparisons, and/or/not, tuples and lists)")
        if isinstance(n, ast.Constant) and not isinstance(n.value, (str, int, float, bool, type(None))):
            raise FabError(f"{where}: condition {expr!r}: this literal is not allowed")
        if isinstance(n, ast.Name) and n.id not in names:
            raise FabError(f"{where}: condition {expr!r}: unknown name {n.id!r}")
    return compile(tree, "<when>", "eval")


def eval_when(code, values, expr, where="when"):
    try:
        return bool(eval(code, {"__builtins__": {}}, dict(values)))
    except Exception as e:
        raise FabError(f"{where}: condition {expr!r} failed: {e}")


# ---------------------------------------------------------------- the library
class Library:
    """Options, the note catalogue and the presets.  `options` and `notes` are lists of dicts
    in file order; `presets` maps id -> dict (with `_path`); `option(id)`, `note(id)`."""

    def __init__(self, options, notes, presets, where="", elements=()):
        self.options, self.notes, self.presets, self.where = options, notes, presets, where
        self.elements = list(elements)            # [{id, label, parent, help}] in file order
        self._opt = {o["id"]: o for o in options}
        self._note = {n["id"]: n for n in notes}
        self._el = {e["id"]: e for e in self.elements}
        self.pair_el = {}                          # note id -> the element it is paired with (elements.toml `notes`)
        for e in self.elements:
            for nid in e.get("notes", []):
                if nid not in self._note:
                    raise FabError(f"elements.toml: element {e['id']!r}: notes: {nid!r} is not a note")
                if nid in self.pair_el:
                    raise FabError(f"elements.toml: note {nid!r} is paired with both {self.pair_el[nid]!r} "
                                   f"and {e['id']!r}: a note belongs to one element")
                self.pair_el[nid] = e["id"]
        self.drivers = {k for o in options for ch in o.get("choice", []) for k in (ch.get("requires") or {})}
        self._when, self._inline, self._board_when = {}, {}, {}
        names = set(self._opt)
        for o in options:
            if o.get("board_when"):
                self._board_when[o["id"]] = compile_when(o["board_when"], names, f"option {o['id']!r} board_when")
        for n in notes:
            if n.get("when"):
                self._when[n["id"]] = compile_when(n["when"], names, f"note {n['id']!r}")
            if n.get("inline_when"):
                self._inline[n["id"]] = compile_when(n["inline_when"], names, f"note {n['id']!r} inline_when")

    def option(self, oid):
        return self._opt[oid]

    def note(self, nid):
        return self._note[nid]

    def element(self, eid):
        return self._el[eid]

    def preset_list(self):
        return list(self.presets.values())

    @staticmethod
    def choice(opt, value):
        for ch in opt.get("choice", []):
            if ch["value"] == value:
                return ch
        return None


def _read_toml(path):
    try:
        with open(path, "rb") as fh:
            return tomllib.load(fh)
    except OSError as e:
        raise FabError(f"{path}: {e.strerror or e}")
    except tomllib.TOMLDecodeError as e:
        raise FabError(f"{path}: {e}")


def _check_options(options, path):
    seen = set()
    for o in options:
        oid = o.get("id", "")
        if not re.fullmatch(r"[a-z0-9_]+", str(oid)):
            raise FabError(f"{path}: option id {oid!r} must match [a-z0-9_]+")
        if oid in seen:
            raise FabError(f"{path}: option id {oid!r} is used twice")
        seen.add(oid)
        o.setdefault("label", oid)
        o.setdefault("tab", "other")
        if o.get("type") not in OPTION_TYPES:
            raise FabError(f"{path}: option {oid!r}: type must be one of {', '.join(OPTION_TYPES)}")
        if o["tab"] not in TABS:
            raise FabError(f"{path}: option {oid!r}: tab must be one of {', '.join(TABS)}")
        if o["type"] == "choice" and not o.get("choice"):
            raise FabError(f"{path}: option {oid!r}: a choice option needs [[option.choice]] entries")
        for ch in o.get("choice", []):
            if "value" not in ch:
                raise FabError(f"{path}: option {oid!r}: a choice has no value")
    for o in options:
        if "follows" in o and (o["follows"] not in seen or o["follows"] == o["id"]):
            raise FabError(f"{path}: option {o['id']!r}: follows must name another option, not {o['follows']!r}")
    return options


def _check_notes(notes, path):
    ids = {n.get("id") for n in notes}
    seen = set()
    for n in notes:
        nid = n.get("id", "")
        if not nid or nid in seen:
            raise FabError(f"{path}: note id {nid!r} is empty or used twice")
        seen.add(nid)
        n.setdefault("parent", "")
        n.setdefault("kind", "note")
        n.setdefault("order", 0)
        n.setdefault("group", "other")
        n.setdefault("text", "")
        if n["kind"] not in NOTE_KINDS:
            raise FabError(f"{path}: note {nid!r}: kind must be one of {', '.join(NOTE_KINDS)}")
        if n["parent"] and n["parent"] not in ids:
            raise FabError(f"{path}: note {nid!r}: parent {n['parent']!r} is not a note")
        if bool(n["parent"]) != (n["kind"] != "note"):
            raise FabError(f"{path}: note {nid!r}: a top-level note has kind 'note' and no parent; "
                           "sub and item notes need a parent")
    return notes


def _check_elements(elements, path):
    seen = set()
    for e in elements:
        eid = e.get("id", "")
        if not eid or eid in seen:
            raise FabError(f"{path}: element id {eid!r} is empty or used twice")
        seen.add(eid)
        e.setdefault("label", eid)
        e.setdefault("parent", "")
        e.setdefault("help", "")
        e["notes"] = [str(x) for x in e.get("notes", [])]
    for e in elements:
        if e["parent"] and e["parent"] not in seen:
            raise FabError(f"{path}: element {e['id']!r}: parent {e['parent']!r} is not an element")
    return elements


def _load_presets(dirs):
    presets = {}
    for d in dirs:
        if not d.is_dir():
            continue
        for f in sorted(d.glob("*.toml")):
            p = _read_toml(f)
            pid = p.get("id") or f.stem
            p["id"] = pid
            p["_path"] = str(f)
            p.setdefault("name", pid)
            presets.setdefault(pid, p)          # the first found wins
    return presets


def preset_dirs(board_dir):
    """fab_presets/ of the board dir and each parent up to the git root (or the filesystem root)."""
    out, d = [], Path(board_dir).resolve()
    while True:
        out.append(d / "fab_presets")
        if (d / ".git").exists() or d.parent == d:
            return out
        d = d.parent


def load_library(board_dir, builtin=None):
    """The library for a board: project presets (board dir up to the git root, first found
    wins on an id clash), then the built-in ones.  `builtin` overrides the library directory
    (tests)."""
    root = Path(builtin) if builtin else LIBRARY_DIR
    opt_path, note_path = root / "options.toml", root / "notes.toml"
    for f in (opt_path, note_path):
        if not f.is_file():
            raise FabError(f"fab library file not found: {f}")
    options = _check_options(_read_toml(opt_path).get("option", []), opt_path)
    notes = _check_notes(_read_toml(note_path).get("note", []), note_path)
    presets = _load_presets(preset_dirs(board_dir) + [root / "presets"])
    el_path = root / "elements.toml"
    elements = _check_elements(_read_toml(el_path).get("element", []), el_path) if el_path.is_file() else []
    return Library(options, notes, presets, str(root), elements)


# ---------------------------------------------------------------- values
def _fmt_num(v):
    if isinstance(v, float) and v.is_integer():
        return str(int(v))
    return repr(v) if isinstance(v, float) else str(v)


def _coerce(opt, v, where):
    t, oid = opt["type"], opt["id"]
    if t == "choice":
        if v == "custom" and opt.get("custom", True) is not False:
            return v
        if Library.choice(opt, v) is None:
            why = "this option takes no custom value; " if v == "custom" else ""
            raise FabError(f"{where}: {oid} = {v!r}: {why}not one of "
                           f"{', '.join(repr(c['value']) for c in opt['choice'])}")
        return v
    if t == "bool":
        if not isinstance(v, bool):
            raise FabError(f"{where}: {oid} = {v!r}: must be true or false")
        return v
    if t == "number":
        if isinstance(v, bool) or not isinstance(v, (int, float)):
            raise FabError(f"{where}: {oid} = {v!r}: must be a number")
        return v
    return str(v)


def _default(opt):
    d = opt.get("default")
    if d is None:
        d = {"choice": opt["choice"][0]["value"] if opt["type"] == "choice" else None,
             "bool": False, "number": 0, "text": ""}[opt["type"]]
    return d


def _norm(s):
    return " ".join(str(s).lower().split())


def _fact_text(v):
    if isinstance(v, bool):
        return "yes" if v else "no"
    return _fmt_num(v) if isinstance(v, float) else str(v)


def _board_value(opt, facts, warnings):
    """-> (found, value, custom text) from the board fact named by the option's `from_board`.
    A fact that is None, "", "None", "Not specified" or "User defined" is not stated.  A choice option
    whose fact matches no choice's `board` list gets "custom" with the fact's text upper-cased."""
    key = opt.get("from_board")
    if not key:
        return False, None, None
    if key not in facts:
        if facts:
            warnings.append(f"option {opt['id']!r}: from_board {key!r} is not a board fact")
        return False, None, None
    v = facts[key]
    if v is None or (isinstance(v, str) and _norm(v) in UNSET):
        return False, None, None
    t = opt["type"]
    if t == "choice":
        want = _norm(_fact_text(v))
        for ch in opt["choice"]:
            if want == _norm(ch["value"]) or want in (_norm(b) for b in ch.get("board", [])):
                return True, ch["value"], None
        if opt.get("custom", True) is False:
            warnings.append(f"{opt['label']}: the board says {v!r}, which matches no choice and "
                            "this option takes no custom value; set it by hand")
            return False, None, None
        return True, "custom", _fact_text(v).upper()
    if t == "bool" and isinstance(v, (int, float)) and not isinstance(v, bool):
        v = v != 0
    try:
        return True, _coerce(opt, v if t != "number" else float(v), f"board {key}"), None
    except (FabError, ValueError, TypeError):
        return False, None, None


def _from_board(opt, facts, warnings):
    """-> (found, value) from the board; a value that matches no choice is not found."""
    found, v, ctext = _board_value(opt, facts, warnings)
    if found and ctext is not None:
        warnings.append(f"{opt['label']}: the board says {ctext!r}, which matches no choice; using the default")
        return False, None
    return found, v


def shown_value(opt, v, custom=None):
    """What `{v:id}` prints for value `v` of option `opt` (`custom` is the text of a Custom choice)."""
    if opt["type"] == "choice":
        if v == "custom" and Library.choice(opt, v) is None:
            return "" if custom is None else str(custom)
        ch = Library.choice(opt, v) or {}
        return str(ch.get("text", ch.get("label", v)))
    if opt["type"] == "bool":
        return "YES" if v else "NO"
    if opt["type"] == "number":
        return _fmt_num(v)
    return str(v)


_THICK_IDS = ("thickness", "thickness_tol_abs", "thickness_unit")     # what `{dim:thickness}` reads


def format_thickness(value, unit="in", tol=0):
    """The board thickness and its plus/minus in the drawing's units format: `.062 ±.007 [1.57 ±0.18]`
    (inch, no leading zero, then mm in brackets).  `value` and `tol` are in `unit` ("mm" or an inch
    unit); a `tol` of 0 prints no plus/minus."""
    mm = unit == "mm"
    t_mm, tol_mm = (value, tol) if mm else (value * 25.4, tol * 25.4)

    def inch(mm_):
        s = f"{mm_ / 25.4:.3f}"
        return s[1:] if s.startswith("0.") else s

    if not tol:
        return f"{inch(t_mm)} [{t_mm:.2f}]"
    return f"{inch(t_mm)} ±{inch(tol_mm)} [{t_mm:.2f} ±{tol_mm:.2f}]"


def _name(opt, v, custom=None):
    """How a value is named in a message: a choice's label, else what `{v:}` prints ("Custom" for a
    Custom choice with no text)."""
    ch = Library.choice(opt, v) if opt["type"] == "choice" else None
    if ch:
        return str(ch.get("label", ch["value"]))
    return shown_value(opt, v, custom) or ("Custom" if v == "custom" and opt["type"] == "choice" else "")


def note_title(lib, nid):
    """The note's `title`, else its first words (placeholders as an ellipsis), else its id."""
    n = lib._note.get(nid)
    if n is None:
        return nid
    if n.get("title"):
        return str(n["title"])
    text = n.get("text", "").replace("{dblquote}", '"').replace("{slash}", "/")
    words = re.sub(r"\{(?:v|dim|note):[^{}]*\}", "...", text).split()
    return " ".join(words[:6]) + (" ..." if len(words) > 6 else "") if words else nid


def element_label(lib, eid):
    return lib._el[eid]["label"] if eid in lib._el else eid


# ---------------------------------------------------------------- the resolved spec
@dataclasses.dataclass
class NoteLine:
    id: str
    label: str            # "12.1." / "a." / custom label
    number: str           # what {note:id} prints: "12.1"
    text: str             # placeholders substituted
    kind: str
    level: int
    group: str
    custom: bool = False


@dataclasses.dataclass
class Conflict:
    keys: tuple           # the option or note ids involved
    message: str          # what contradicts what, in words
    fix: str              # what resolves it
    kind: str = ""        # 1 requires | 2 required | 3 note_when | 4 alternatives | 5 elements | 6 note_ref


class Spec:
    """Resolved state.  `values` id -> value ("custom" for a Custom choice, its text in `custom`),
    `source` id -> where it came from ("board", "values", "preset", "sets", "default", or "unset":
    Board Setup leaves a board-owned option unset, so it holds its default and `unset` lists its id),
    `board_hint` id -> where in KiCad the board value is set, `required` ids the preset requires,
    `overridden` the required ids the user chose to override, `locked` the ids the user keeps
    across preset changes, `conflicts` the `Conflict`s, `note_auto` id -> on/off before
    `[spec.notes]`, `note_on` id -> shown, `notes` the numbered NoteLines, `numbers` id -> printed
    number, `note_refs` id -> ids of the shown notes whose text points at it, `inlined` child id ->
    parent id for the shown children run on into their parent's line (`inline_when`;
    `inlined_text` has each one's substituted text), `elements_off`, `drawn` (ids of the drawn
    elements, None when the drawing's items were not given), `auto_off` note id -> the elements it
    needs that are not drawn (a note on only by default, which then counts as off), `hand_on` the
    ids in `[spec.notes].on`, `printed` the option ids a shown note prints, `unused` option id ->
    why no shown note uses it, `outputs`, `warnings`, `table` (the input `[spec]` table) and
    `facts`.  `followed` has one line per kept value that gave way to Board Setup ("<Setting> was
    <old>; Board Setup's <setting> is now <value>, so it is <new>."); `stale` the drawing file's
    entries that Board Setup has made stale, as (table, id) with table "values", "custom" or "locked"
    (follow_board removes them)."""

    def __init__(self):
        self.lib = None
        self.table = {}
        self.facts = {}
        self.preset = None
        self.values, self.source, self.custom, self.board_hint = {}, {}, {}, {}
        self.unset = []
        self.required, self.overridden, self.locked = set(), set(), set()
        self.conflicts = []
        self.note_auto, self.note_on = {}, {}
        self.notes = []
        self.numbers, self.note_refs = {}, {}
        self.inlined, self.inlined_text = {}, {}
        self.elements_off = set()
        self.drawn = None
        self.has_items, self.samples = set(), set()   # groups with items or samples; groups with samples only
        self.out_of_step = []                      # [(element id, [paired note ids that apply])] not on/off together
        self.auto_off, self.hand_on, self.printed, self.unused = {}, set(), set(), {}
        self.outputs = list(OUTPUTS)
        self.warnings = []
        self.followed, self.stale = [], []

    @property
    def preset_id(self):
        return self.preset["id"] if self.preset else ""

    def shown(self, oid):
        return shown_value(self.lib.option(oid), self.values[oid], self.custom.get(oid))

    def override_lines(self):
        """One line per override in force: what the preset requires and what is used instead."""
        out = []
        for oid in sorted(self.overridden):
            opt = self.lib.option(oid)
            want = (self.preset.get("values") or {}).get(oid)
            out.append(f"spec override: {opt['label']} = {self.shown(oid)} "
                       f"(preset {self.preset_id} requires "
                       f"{shown_value(opt, want) if want is not None else 'its own value'})")
        return out


def _unmet(ch, values):
    """-> [(key, wanted values)] of the choice's `requires` that `values` do not meet."""
    out = []
    for k, v in ((ch or {}).get("requires") or {}).items():
        want = list(v) if isinstance(v, (list, tuple)) else [v]
        if k not in values or values[k] not in want:
            out.append((k, want))
    return out


def _ruled_out(lib, opt, values, src):
    """-> the options the board states (source "board") whose value the chosen choice of `opt` does
    not meet the `requires` of."""
    if opt["type"] != "choice":
        return []
    return [k for k, _ in _unmet(lib.choice(opt, values[opt["id"]]), values) if src.get(k) == "board"]


def resolve(lib, spec_table, facts, strict=True, groups=None, samples=None):
    """-> Spec from library + the `[spec]` table + board facts.

    `groups` is `item_groups(the drawing toml)`; without it a note's `elements` are not checked.
    `samples` is `DrawText.samples` (the groups the draft left as commented sample items): an
    element with nothing drawn but a sample can still be switched on.
    With `strict=False` (the GUI) a placeholder that does not resolve is left in the text and
    reported in `Spec.warnings`, and `Spec.conflicts` is only listed.  With `strict=True` a
    non-empty `Spec.conflicts` raises FabError, because a spec that contradicts itself must
    not reach a vendor."""
    t = dict(spec_table or {})
    facts = facts or {}
    s = Spec()
    s.lib, s.table, s.facts = lib, t, facts
    w = s.warnings
    pid = t.get("preset", "")
    if pid:
        if pid not in lib.presets:
            raise FabError(f"preset {pid!r} not found (known: {', '.join(sorted(lib.presets)) or 'none'})")
        s.preset = lib.presets[pid]
    p = s.preset or {}
    required = [k for k in p.get("required", [])]
    for k in required:
        if k not in lib._opt:
            w.append(f"preset {pid}: required key {k!r} is not an option")
    s.required = {k for k in required if k in lib._opt}
    overrides = [str(x) for x in t.get("overrides", [])]
    for k in overrides:
        if k not in s.required:
            w.append(f"overrides lists {k!r}, which the preset does not require")
    s.overridden = {k for k in overrides if k in s.required}
    locks = [str(x) for x in t.get("locked", [])]
    for k in locks:
        if k not in lib._opt:
            w.append(f"[spec] locked lists {k!r}, which is not an option")

    user, ucustom = dict(t.get("values", {})), dict(t.get("custom", {}))
    pvals, pcustom = dict(p.get("values", {})), dict(p.get("custom", {}))
    for k in user:
        if k not in lib._opt:
            w.append(f"[spec.values] {k!r} is not an option: ignored")
    for k in pvals:
        if k not in lib._opt:
            w.append(f"preset {pid}: value {k!r} is not an option: ignored")
    for opt in lib.options:
        if opt.get("from_board") in FACT_SOURCES:
            s.board_hint[opt["id"]] = FACT_SOURCES[opt["from_board"]]

    values, src, custom = {}, {}, {}

    def put(opt, v, how, ctext, where):
        k = opt["id"]
        values[k], src[k] = _coerce(opt, v, where), how
        if v == "custom" and opt["type"] == "choice":
            custom[k] = "" if ctext is None else str(ctext)

    owned = {o["id"] for o in lib.options if o.get("from_board")} if facts else set()
    missing, stale = [], []
    for opt in lib.options:                      # 1. the board, 2. [spec.values], 3. the preset
        k = opt["id"]
        found, v, ctext = _board_value(opt, facts, w)
        if found:
            values[k], src[k] = v, "board"
            if ctext is not None:
                custom[k] = ctext
            if k in user and (user[k] != v or (v == "custom" and str(ucustom.get(k, "")) != ctext)):
                w.append(f"{opt['label']}: the board states {shown_value(opt, v, ctext)}; "
                         f"your value {user[k]!r} is ignored")
                stale.append(("values", k))
            if k in ucustom and (("values", k) in stale or v != "custom" or str(ucustom[k]) != ctext):
                stale.append(("custom", k))
            if k in locks:
                w.append(f"{opt['label']}: follows the board, so it cannot be locked")
            continue
        if k in owned:                           # Board Setup is the only source: nothing else fills a gap
            missing.append(k)
            continue
        if k in user:
            if k in s.required and k not in s.overridden and k not in locks:
                w.append(f"{opt['label']}: the preset requires it; your value {user[k]!r} is ignored "
                         "(tick Override to change it)")
            else:
                put(opt, user[k], "values", ucustom.get(k), "[spec.values]")
                continue
        if k in pvals:
            put(opt, pvals[k], "preset", pcustom.get(k), f"preset {pid}")

    # Board Setup decides: a kept value whose `requires` the board's value does not meet gives way, unless
    # the preset requires the option (no override): a conflict, as for a board value the preset requires
    gave = {}                                    # id -> (kept value, its custom text, its source, the board option)
    for opt in lib.options:
        k = opt["id"]
        ruled = _ruled_out(lib, opt, values, src) if src.get(k) in ("values", "preset") else []
        if not ruled or (k in s.required and k not in s.overridden):
            continue
        gave[k] = (values.pop(k), custom.pop(k, None), src.pop(k), ruled[0])
        if gave[k][2] == "values" and k in pvals:            # then the preset's value, if the board allows it
            put(opt, pvals[k], "preset", pcustom.get(k), f"preset {pid}")
            if _ruled_out(lib, opt, values, src):
                del values[k], src[k]
                custom.pop(k, None)

    def derive():                                # 4. a `sets`, 5. the default
        pending = [o for o in lib.options if o["id"] not in values]
        while pending:
            sets = {}
            for opt in lib.options:
                if opt["id"] in values and opt["type"] == "choice":
                    for kk, vv in ((lib.choice(opt, values[opt["id"]]) or {}).get("sets") or {}).items():
                        sets.setdefault(kk, vv)
            pick = next((o for o in pending if o["id"] in sets), None)
            if pick is not None:
                put(pick, sets[pick["id"]], "sets", None, "sets")
            else:
                pick = pending[0]
                put(pick, _default(pick), "default", None, "default")
            pending.remove(pick)
    kept = dict(values), dict(src), dict(custom)
    derive()
    while back := [k for k in gave if _ruled_out(lib, lib.option(k), values, src)]:
        for k in back:                           # derived again it is ruled out too: the kept value stays (a conflict)
            v, c, how, _ = gave.pop(k)
            kept[0][k], kept[1][k] = v, how
            if c is not None:
                kept[2][k] = c
        for d, x in zip((values, src, custom), kept):
            d.clear()
            d.update(x)
        derive()
    for k, (v, c, how, b) in gave.items():
        opt, bopt = lib.option(k), lib.option(b)
        s.followed.append(f"{opt['label']} was {_name(opt, v, c)}; Board Setup's {bopt['label']} is now "
                          f"{_name(bopt, values[b], custom.get(b))}, so it is {_name(opt, values[k], custom.get(k))}.")
        if how == "values":
            stale += [("values", k)] + ([("locked", k)] if k in locks else [])
    order = {o["id"]: i for i, o in enumerate(lib.options)}
    s.stale = sorted(stale, key=lambda e: (("values", "custom", "locked").index(e[0]), order[e[1]]))
    for k in missing:                            # Board Setup leaves it unset (or it does not apply here)
        opt = lib.option(k)
        if k in lib._board_when and not eval_when(lib._board_when[k], values, opt["board_when"], f"option {k!r}"):
            continue                             # e.g. inner copper on a board with two layers: nothing to state
        src[k] = "unset"
        s.unset.append(k)
        if k in user:
            w.append(f"{opt['label']}: Board Setup does not set it and is its only source, so your value "
                     f"{user[k]!r} in the drawing file is ignored")
        if k in locks:
            w.append(f"{opt['label']}: follows Board Setup, so it cannot be locked")
    if values.get("thickness_unit") == "mm":       # a thickness from the board is in inches: use the mm fact
        for opt in lib.options:
            if opt.get("from_board") == "thickness_in" and src[opt["id"]] == "board" \
                    and facts.get("thickness") is not None:
                values[opt["id"]] = round(float(facts["thickness"]), 3)
    half = _half_tol(values.get("profile_tol"))    # the half value follows the total
    if half and src.get("profile_tol_half") in ("default", "sets"):
        values["profile_tol_half"], src["profile_tol_half"] = half, "sets"
    elif half and str(values.get("profile_tol_half", "")).strip().upper() not in ("", "TBD", half):
        w.append(f"{lib.option('profile_tol_half')['label']}: {values['profile_tol_half']!r} is not half "
                 f"of the total {values['profile_tol']!r} (half is {half})")
    s.values, s.source, s.custom = values, src, custom
    s.locked = {k for k in locks if k in lib._opt and src[k] not in ("board", "unset") and k not in owned
                and k not in gave}
    for k in ucustom:
        if values.get(k) != "custom":
            w.append(f"[spec.custom] {k!r} is not used: its value is not custom")
    for k, text in custom.items():
        if not text:
            w.append(f"{lib.option(k)['label']}: Custom is chosen but has no text")

    _option_conflicts(s)
    el = t.get("elements", {})
    s.elements_off = {str(x) for x in el.get("off", [])}
    s.drawn = elements_drawn(lib, s.elements_off, groups) if groups is not None else None
    s.has_items = set(groups or ()) | set(samples or ())
    if _items_on_sheet2(groups):                      # Sheet 2 is drawn by having items on it, not by a group of its own
        s.has_items.add("sheet2")
    s.samples = set(samples or ())
    _resolve_notes(s, t, strict)
    _pair_warnings(s)
    s.unused = _unused_options(s)
    s.outputs = [str(x) for x in t["outputs"]] if t.get("outputs") else list(OUTPUTS)
    s.warnings[:] = dict.fromkeys(s.warnings)          # each warning once, first-seen order
    if strict and s.unset:
        raise FabError(unset_message(s))
    if strict and s.conflicts:
        raise FabError("the spec contradicts itself:\n" +
                       "\n".join(f"  - {c.message}. {c.fix}." for c in s.conflicts))
    return s


def _half_tol(total):
    """'.010 [0.25]' -> '.005 [0.13]': half a total tolerance written inch [mm], or None if `total`
    is not written that way (TBD, blank).  The inch value keeps its decimals, gaining one when
    halving needs it; mm is the half inch value x 25.4, rounded half-up to the total's mm decimals
    (one more if the inch value gained one)."""
    from decimal import Decimal, ROUND_HALF_UP
    m = re.fullmatch(r"\s*(\d*\.\d+|\d+)\s*\[\s*(\d*\.\d+|\d+)\s*\]\s*", str(total or ""))
    if not m:
        return None
    inch, mm = Decimal(m.group(1)), m.group(2)
    di = len(m.group(1).partition(".")[2])
    dm = len(mm.partition(".")[2])
    h = inch / 2
    dh = max(di, -h.normalize().as_tuple().exponent)
    hm = (h * Decimal("25.4")).quantize(Decimal(1).scaleb(-(dm + (dh > di))), ROUND_HALF_UP)
    hi = f"{h:.{dh}f}"
    return f"{hi[1:] if hi.startswith('0.') else hi} [{hm}]"


def _names(opt, want):
    """The wanted values of `opt` in words joined by " or "; a run of three or more consecutive
    whole numbers is shortened ("3 to 32")."""
    def whole(x):
        return x if isinstance(x, int) and not isinstance(x, bool) else None
    out, i = [], 0
    while i < len(want):
        j = i
        while j + 1 < len(want) and whole(want[j]) is not None and whole(want[j + 1]) == want[j] + 1:
            j += 1
        if j - i >= 2:
            out.append(f"{want[i]} to {want[j]}")
            i = j + 1
        else:
            out.append(_name(opt, want[i]))
            i += 1
    return " or ".join(out)


def _option_conflicts(s):
    """Conflict kinds 1 (a chosen choice's `requires`) and 2 (a preset-required key that differs)."""
    lib, values = s.lib, s.values
    for opt in lib.options:
        if opt["type"] != "choice":
            continue
        ch = lib.choice(opt, values[opt["id"]])
        for k, want in _unmet(ch, values):
            if k not in lib._opt:
                s.warnings.append(f"{opt['label']}: requires names {k!r}, which is not an option")
                continue
            kopt = lib.option(k)
            names = _names(kopt, want)
            s.conflicts.append(Conflict(
                (opt["id"], k),
                f"{opt['label']} {_name(opt, ch['value'])} needs {kopt['label']} {names}, "
                f"but it is {_name(kopt, values[k], s.custom.get(k))}",
                f"Change {kopt['label']} to {names}{' in Board Setup' if s.source.get(k) == 'board' else ''}, "
                f"or choose another {opt['label']}", "requires"))
    pvals = (s.preset or {}).get("values") or {}
    for opt in lib.options:
        k = opt["id"]
        if k in s.required and k not in s.overridden and k in pvals and s.source[k] in ("board", "values"):
            if values[k] == pvals[k] and values[k] != "custom":
                continue
            board = s.source[k] == "board"
            s.conflicts.append(Conflict(
                (k,),
                f"{opt['label']} is {_name(opt, values[k], s.custom.get(k))} "
                f"({'from the board' if board else 'kept by its lock'}), but preset "
                f"{s.preset.get('name', s.preset_id)} requires {_name(opt, pvals[k])}",
                ("Change Board Setup" if board else "Override the preset's requirement, unlock it") +
                ", or choose another preset", "required"))


# ---------------------------------------------------------------- element <-> note pairs
def pair_notes(lib, eid, values):
    """-> the notes paired with element `eid` (elements.toml `notes`) that apply now: those whose
    `when` is true."""
    out = []
    for nid in lib._el.get(eid, {}).get("notes", []):
        if nid not in lib._when or eval_when(lib._when[nid], values, lib._note[nid]["when"], f"note {nid!r}"):
            out.append(nid)
    return out


def pair_closure(lib, nid):
    """-> the element ids that switching note `nid` on switches on: its paired element and that
    element's ancestors (empty when the note is not paired)."""
    out, eid = [], lib.pair_el.get(nid, "")
    while eid:
        out.append(eid)
        eid = lib._el[eid]["parent"]
    return out


def element_on(s, eid):
    """Whether element `eid` is drawn now (when the drawing's items are known), else whether it is on."""
    if s.drawn is not None:
        return eid in s.drawn
    return eid not in elements_off(s)


_element_on = element_on


def element_missing(s, eid):
    """-> the id of the topmost of `eid` and its parents that has no items in the drawing and no sample
    to add (so it cannot be switched on), None when it can be or the items are not known."""
    if s.drawn is None:
        return None
    return next((e for e in reversed([eid] + _ancestors(s.lib, eid)) if e not in s.has_items), None)


def _note_not_drawn(spec, elements):
    """Why a note whose `elements` are not drawn cannot be ticked: nothing draws one of them, else they are off."""
    lib = spec.lib
    none = next((m for m in map(lambda e: element_missing(spec, e), elements) if m), None)
    if none:
        return not_drawn_reason(lib, none)
    return "Not drawn: " + ", ".join(element_label(lib, e) for e in elements) + " (see the Drawing elements page)"


def not_drawn_reason(lib, eid):
    return (f"Not drawn: nothing in fab_drawing.toml draws '{element_label(lib, eid)}'. "
            "Add its items there (see FORMAT.md).")


def _pair_warnings(s):
    """Fill `s.out_of_step` and warn, naming both, for each element that is on while a note paired
    with it is off, or off while one is on."""
    lib = s.lib
    s.out_of_step = []
    for e in lib.elements:
        notes = pair_notes(lib, e["id"], s.values)
        if not notes:
            continue
        on = _element_on(s, e["id"])
        shown = [n for n in notes if s.note_on.get(n)]
        if (len(shown) == len(notes)) if on else not shown:      # on: every paired note shows; off: none does
            continue
        s.out_of_step.append((e["id"], notes))
        names = ", ".join(f"'{note_title(lib, n)}'" for n in notes)
        s.warnings.append(
            f"'{e['label']}' (Drawing elements page) is {'on' if on else 'off'}, but the note {names} "
            f"is {'off' if on else 'on'}. They go together: change either one in the window and the other follows.")


# ---------------------------------------------------------------- notes
def _resolve_notes(s, t, strict):
    lib, values, w = s.lib, s.values, s.warnings
    nt = t.get("notes", {})
    state = {}
    for n in lib.notes:
        nid = n["id"]
        on = n.get("default", True) is not False
        if on and nid in lib._when:
            on = eval_when(lib._when[nid], values, n["when"], f"note {nid!r}")
        state[nid] = on

    def apply(on_ids, off_ids, who):
        for ids, v in ((off_ids, False), (on_ids, True)):         # off first: "on" wins a clash
            for nid in ids:
                if nid in state:
                    state[nid] = v
                else:
                    w.append(f"{who}: {nid!r} is not a note")

    for opt in lib.options:
        if opt["type"] == "choice":
            ch = lib.choice(opt, values[opt["id"]]) or {}
            apply(ch.get("notes_on", []), ch.get("notes_off", []), f"option {opt['id']}")
    p = s.preset or {}
    apply(p.get("notes_on", []), p.get("notes_off", []), f"preset {s.preset_id}")
    s.note_auto = dict(state)
    apply(nt.get("on", []), nt.get("off", []), "[spec.notes]")
    for nid in nt.get("on", []):                  # conflict kind 3: ticked by hand, condition false
        if nid in lib._when and not eval_when(lib._when[nid], values, lib._note[nid]["when"], f"note {nid!r}"):
            s.conflicts.append(Conflict(
                (nid,), f"Note '{note_title(lib, nid)}' is ticked, but its condition is not met "
                        f"(shown when {describe_when(lib, nid)})",
                "Untick it, or change the setting that turns it on", "note_when"))

    s.hand_on = set(nt.get("on", []))
    s.auto_off = {}
    if s.drawn is not None:                       # on only by default, but its element is not drawn: off
        for n in lib.notes:
            miss = [e for e in n.get("elements", []) if e not in s.drawn]
            if miss and state[n["id"]] and n["id"] not in s.hand_on:
                state[n["id"]], s.auto_off[n["id"]] = False, miss

    # the tree: catalogue notes plus custom ones, then on/off by parent, then numbers
    nodes = {n["id"]: dict(n, custom=False, after=None) for n in lib.notes}
    kids = {}
    for n in sorted(lib.notes, key=lambda n: n["order"]):
        kids.setdefault(n["parent"], []).append(n["id"])
    for i, c in enumerate(nt.get("custom", []), 1):
        cid, after = f"custom{i}", c.get("after", "")
        if after not in nodes:
            w.append(f"custom note {i}: after {after!r} is not a note: placed last")
            parent, kind, pos = "", "note", len(kids.setdefault("", []))
        else:
            parent, kind = nodes[after]["parent"], nodes[after]["kind"]
            sib = kids[parent]
            pos = sib.index(after) + 1
            while pos < len(sib) and nodes[sib[pos]]["after"] == after:
                pos += 1
        nodes[cid] = {"id": cid, "parent": parent, "kind": kind, "group": nodes.get(after, {}).get("group", "other"),
                      "text": str(c.get("text", "")), "label": str(c.get("label", "")),
                      "custom": True, "after": after or None}
        kids.setdefault(parent, []).insert(pos, cid)
        state[cid] = True
    for nid in nodes:
        if nid not in state:
            state[nid] = True

    out, level = [], {}
    inlined, run_on = {}, {}          # child id -> parent id; parent id -> [child ids]

    def walk(parent, prefix, depth):
        n = sub = item = 0
        for nid in kids.get(parent, []):
            if not state[nid]:
                continue
            nd = nodes[nid]
            if nd["custom"] and nd["label"]:
                label, number = nd["label"], nd["label"].rstrip(".")
            elif nd["kind"] == "note":
                n += 1
                label, number = f"{n}.", str(n)
            elif nd["kind"] == "sub":
                sub += 1
                label, number = f"{prefix}.{sub}.", f"{prefix}.{sub}"
            else:
                item += 1
                if item > 26:
                    raise FabError(f"note {parent!r} has more than 26 list items")
                label = f"{chr(96 + item)}."
                number = f"{prefix}{chr(96 + item)}"
            out.append(NoteLine(nid, label, number, nd["text"], nd["kind"], depth, nd["group"], nd["custom"]))
            if nid in lib._inline and eval_when(lib._inline[nid], values, nd["inline_when"], f"note {nid!r} inline_when"):
                for kid in kids.get(nid, []):
                    if state[kid]:
                        if any(state[g] for g in kids.get(kid, [])):
                            raise FabError(f"note {kid!r} cannot be run on into note {nid!r}: it has sub-notes")
                        inlined[kid] = nid
                        run_on.setdefault(nid, []).append(kid)
                continue
            walk(nid, number, depth + 1)

    walk("", "", 0)
    s.note_on = {nid: False for nid in nodes}
    s.inlined = inlined
    numbers = s.numbers
    for ln in out:
        s.note_on[ln.id] = True
        numbers[ln.id] = ln.number
    for kid in inlined:
        s.note_on[kid] = True

    edits = nt.get("edits", {})
    for nid in edits:
        if nid not in lib._note:
            w.append(f"[spec.notes.edits] {nid!r} is not a note: ignored")

    def sub_text(text, nid):
        def one(m):
            kind, ref = m.group(1), m.group(2)
            if kind == "v" and ref in lib._opt:
                s.printed.add(ref)
                return shown_value(lib.option(ref), values[ref], s.custom.get(ref))
            if kind == "dim" and ref == "thickness":
                s.printed.update(_THICK_IDS)
                return format_thickness(values["thickness"], values["thickness_unit"], values["thickness_tol_abs"])
            if kind == "note" and ref in numbers:
                s.note_refs.setdefault(ref, []).append(nid)
                return numbers[ref]
            if kind == "note" and ref in nodes:              # conflict kind 6: not a numbered, shown note
                why = (f"is run on into the line of note '{note_title(lib, inlined[ref])}', so it has no number"
                       if ref in inlined else "is switched off")
                if not any(c.keys == (nid, ref) for c in s.conflicts):
                    s.conflicts.append(Conflict(
                        (nid, ref), f"Note '{note_title(lib, nid)}' refers to note '{note_title(lib, ref)}', "
                                    f"which {why}",
                        f"Switch note '{note_title(lib, ref)}' on, or switch note '{note_title(lib, nid)}' off",
                        "note_ref"))
                return m.group(0)
            msg = f"note {nid!r}: {{{kind}:{ref}}} {'is not a note' if kind == 'note' else 'is not an option'}"
            if strict:
                raise FabError(msg)
            w.append(msg)
            return m.group(0)
        text = edits.get(nid, text) if not nodes[nid]["custom"] else text
        text = re.sub(r"\{(v|dim|note):([^{}]*)\}", one, text)
        return " ".join(text.strip().replace("\r\n", "\n").split("\n"))

    s.inlined_text = {k: sub_text(nodes[k]["text"], k) for k in inlined}
    for ln in out:
        ln.text = " ".join([sub_text(ln.text, ln.id)] + [s.inlined_text[k] for k in run_on.get(ln.id, [])])
    s.notes = out

    alts = {}                                     # conflict kind 4: two alternatives shown
    for n in lib.notes:
        alts.setdefault((n["parent"], n["order"]), []).append(n["id"])
    for ids in alts.values():
        on = [i for i in ids if s.note_on.get(i)]
        if len(on) > 1:
            names = " and ".join(f"'{note_title(lib, i)}'" for i in on)
            s.conflicts.append(Conflict(tuple(on), f"Notes {names} are alternatives to each other "
                                                   "but both are shown",
                                        "Switch one of them off", "alternatives"))
    if s.drawn is not None:                       # conflict kind 5: a note ticked by hand needs an element not drawn
        off = elements_off(s)
        for n in lib.notes:
            pair = {e for e in pair_closure(lib, n["id"]) if e in off}       # the pair warning covers these
            miss = [e for e in n.get("elements", []) if e not in s.drawn and e not in pair]
            if miss and s.note_on.get(n["id"]):
                names = ", ".join(element_label(lib, e) for e in miss)
                s.conflicts.append(Conflict(
                    (n["id"],), f"Note '{note_title(lib, n['id'])}' refers to {names}, which is not drawn",
                    f"Switch {names} on (and its parent), or switch the note off", "elements"))


# Options the stack-up item prints (draft.py writes them into its labels), whatever the notes say.
DRAWN_OPTIONS = ("mask_colour", "finish", "legend_colour")


def _unused_options(s):
    """-> {option id: why} for the options no shown note uses.  An option is used when a shown note
    prints it (`{v:id}`), when a `when` or `inline_when` of a note that can still be shown reads it,
    or when the chosen value of an option that is used has a `requires` or `sets` that names it, or
    its choices switch notes, or the drawing's stack-up prints it (`DRAWN_OPTIONS`).  The ones the
    board states are left out (they are shown as the board's)."""
    lib = s.lib
    used = set(s.printed) | set(DRAWN_OPTIONS)
    for n in lib.notes:
        if n["id"] not in s.auto_off:
            for code in (lib._when.get(n["id"]), lib._inline.get(n["id"])):
                used |= set(code.co_names) if code else set()
    for o in lib.options:
        if any(c.get("notes_on") or c.get("notes_off") for c in o.get("choice", [])):
            used.add(o["id"])
    grew = True
    while grew:
        grew = False
        for o in lib.options:
            if o["id"] in used and o["type"] == "choice":
                ch = lib.choice(o, s.values[o["id"]]) or {}
                more = (set(ch.get("requires") or {}) | set(ch.get("sets") or {})) - used
                if more:
                    used |= more
                    grew = True
    out = {}
    for o in lib.options:
        oid = o["id"]
        if oid in used or s.source.get(oid) in BOARD_OWNED:
            continue
        why = []
        for n in lib.notes:
            if re.search(r"\{v:" + re.escape(oid) + r"\}", str(n.get("text", ""))) or \
                    (oid in _THICK_IDS and "{dim:thickness}" in str(n.get("text", ""))):
                if n["id"] in s.auto_off:
                    why.append(", ".join(element_label(lib, e) for e in s.auto_off[n["id"]]) + " is drawn")
                elif n["id"] in lib._when and not eval_when(lib._when[n["id"]], s.values, n["when"],
                                                            f"note {n['id']!r}"):
                    why.append(describe_when(lib, n["id"]))
                else:
                    why.append(f"note '{note_title(lib, n['id'])}' is shown")
        why = list(dict.fromkeys(why))
        out[oid] = ("Used only when " + " or ".join(why[:2]) + (" or in other cases" if len(why) > 2 else "")
                    if why else "No note uses it")
    return out


def note_numbers(spec):
    """-> {note id: printed number} of the shown, numbered notes ("12.1", "3", "4a"), for the
    `note` mapping in drawing items."""
    return dict(spec.numbers)


def describe_when(lib, nid, tab_titles=None):
    """The `when` of note `nid` in words ("Thickness tolerance is not 0"); with `tab_titles`
    (tab id -> page title) the pages of the options it names are added."""
    n = lib._note[nid]
    if not n.get("when"):
        return ""
    tree = ast.parse(str(n["when"]).strip(), mode="eval")
    ops = {ast.Eq: "is", ast.NotEq: "is not", ast.In: "is one of", ast.NotIn: "is not one of",
           ast.Lt: "is below", ast.LtE: "is at most", ast.Gt: "is above", ast.GtE: "is at least"}

    def word(node, other=None):
        if isinstance(node, ast.Name):
            return lib.option(node.id)["label"]
        v = node.value if isinstance(node, ast.Constant) else None
        opt = lib._opt.get(other.id) if isinstance(other, ast.Name) else None
        if isinstance(v, str) and opt and opt["type"] == "choice" and v:
            return '"' + _name(opt, v) + '"'                 # in quotes, so it cannot run into the sentence
        return "empty" if v == "" else str(v)

    def text(node):
        if isinstance(node, ast.Expression):
            return text(node.body)
        if isinstance(node, ast.BoolOp):
            return (" and " if isinstance(node.op, ast.And) else " or ").join(text(v) for v in node.values)
        if isinstance(node, ast.UnaryOp):
            return "not (" + text(node.operand) + ")"
        if isinstance(node, ast.Compare):
            left, right = node.left, node.comparators[0]
            r = (", ".join(word(e, left) for e in right.elts) if isinstance(right, (ast.Tuple, ast.List))
                 else word(right, left))
            return f"{word(left, right)} {ops[type(node.ops[0])]} {r}"
        return word(node)

    out = text(tree)
    if tab_titles:
        pages = {tab_titles.get(lib.option(x.id)["tab"], "") for x in ast.walk(tree) if isinstance(x, ast.Name)}
        pages = sorted(p for p in pages if p)
        if pages:
            out += " (" + ", ".join(f"{p} page" for p in pages) + ")"
    return out


@dataclasses.dataclass(frozen=True)
class Blocker:
    """One thing that keeps a note from printing, in the window's words.  `kind`: "hand" (unticked on the Notes
    page), "preset" or "choice" (switched off by one), "default" (off unless ticked), "when" (its condition is
    false), "element" (its drawing element is off, or nothing draws it) or "inline" (run on into its parent's
    line).  `key` is what changes it (a note or an element id); `problem` says what it is and `fix` what to do."""
    kind: str
    key: str
    problem: str
    fix: str


def note_blockers(s, nid):
    """-> [Blocker] that must all go before note `nid` of the resolved spec `s` prints, the parent notes' first;
    [] when it prints, or is not a catalogue note.  It follows _resolve_notes: the note's own state (its
    default and `when`, the choices' and the preset's notes_on/notes_off, then [spec.notes]), its drawing
    elements, then its parent."""
    lib, n = s.lib, s.lib._note.get(nid)
    if n is None or nid in s.numbers:
        return []
    out = note_blockers(s, n["parent"]) if n["parent"] else []
    title, nt = f'"{note_title(lib, nid)}"', s.table.get("notes", {})
    if nid not in s.hand_on:
        if nid in nt.get("off", []):
            out.append(Blocker("hand", nid, f"{title} is switched off on the Notes page", "switch it on"))
        last = None                                  # who set it last, as _resolve_notes applies them
        for opt in lib.options:
            if opt["type"] == "choice":
                ch = lib.choice(opt, s.values[opt["id"]]) or {}
                if nid in ch.get("notes_on", []) or nid in ch.get("notes_off", []):
                    last = ("choice", nid in ch.get("notes_on", []),
                            f"the choice {_name(opt, s.values[opt['id']])} of {opt['label']}")
        p = s.preset or {}
        if nid in p.get("notes_on", []) or nid in p.get("notes_off", []):
            last = ("preset", nid in p.get("notes_on", []), f"the {p.get('name', s.preset_id)} preset")
        tick = "tick it on the Notes page"
        if last and not last[1]:
            out.append(Blocker(last[0], nid, f"{title} is switched off by {last[2]}", tick))
        elif not last and n.get("default", True) is False:
            out.append(Blocker("default", nid, f"{title} is off by default", tick))
        elif not last and nid in lib._when and not eval_when(lib._when[nid], s.values, n["when"], f"note {nid!r}"):
            out.append(Blocker("when", nid, f"{title} is printed only when {describe_when(lib, nid)}",
                               "change that setting"))
        for e in ([e for e in n.get("elements", []) if e not in s.drawn] if s.drawn is not None else []):
            if element_missing(s, e):
                out.append(Blocker("element", e, f"{title} goes with '{element_label(lib, e)}', which nothing in "
                                                 "fab_drawing.toml draws", "add its items there (FORMAT.md)"))
            else:
                out.append(Blocker("element", e, f"{title} goes with '{element_label(lib, e)}', which is switched "
                                                 "off on the Drawing elements page", "switch it on there"))
    if s.note_on.get(nid) and nid in s.inlined:
        par = f'"{note_title(lib, s.inlined[nid])}"'
        out.append(Blocker("inline", nid, f"{title} is run on into the line of the note {par}, so it has no number",
                           f"cite {par} instead"))
    return list(dict.fromkeys(out))


def render_notes(spec):
    """The `LABEL|TEXT` lines (one per note, each ended by a newline) for `[notes].text`."""
    return "".join(f"{ln.label}|{ln.text}\n" for ln in spec.notes)


# ---------------------------------------------------------------- drawing elements (a tree)
def _descendants(lib, eid):
    out, todo = set(), [eid]
    while todo:
        cur = todo.pop()
        for e in lib.elements:
            if e["parent"] == cur and e["id"] not in out:
                out.add(e["id"])
                todo.append(e["id"])
    return out


def elements_off(spec):
    """The element groups not drawn: those switched off and every descendant of one."""
    off = set(spec.elements_off)
    for e in list(off):
        off |= _descendants(spec.lib, e)
    return off


def item_groups(data):
    """{group: set of sheets} of the items of a loaded drawing toml; the key None holds the
    sheets of the items that have no group."""
    out = {}
    for n in (1, 2):
        for it in data.get(f"sheet{n}", []):
            out.setdefault(it.get("group"), set()).add(n)
    return out


def _items_on_sheet2(groups):
    return any(2 in sh for sh in (groups or {}).values())


def elements_drawn(lib, off, groups):
    """-> ids of the elements that are drawn: on, parent on, and with at least one item on a sheet
    that is drawn.  `groups` is `item_groups(data)`."""
    off = set(off)
    for e in list(off):
        off |= _descendants(lib, e)
    has2 = _items_on_sheet2(groups)
    sheets = {1} | ({2} if has2 and "sheet2" not in off else set())
    out = set()
    for e in set(lib._el) | {g for g in groups if g}:
        if e not in off and (groups.get(e, set()) & sheets or (e == "sheet2" and has2)):
            out.add(e)
    return out


def element_tree(lib, used=()):
    """-> [{id, label, parent, help, depth, known}] in tree order: the library's elements, each
    followed by its children, then the groups in `used` that the library does not define."""
    out = []

    def add(parent, depth):
        for e in lib.elements:
            if e["parent"] == parent:
                out.append(dict(e, depth=depth, known=True))
                add(e["id"], depth + 1)

    add("", 0)
    for g in used:
        if g and g not in lib._el:
            out.append({"id": g, "label": g, "parent": "", "help": "defined in fab_drawing.toml",
                        "depth": 0, "known": False})
    return out


def element_lock(spec, eid):
    """-> why the element's switch cannot be changed now, "" if it can."""
    lib = spec.lib
    gone = element_missing(spec, eid)
    if gone:                                                 # no items and no sample: nothing to switch on
        return not_drawn_reason(lib, gone)
    off = elements_off(spec)
    if eid in off:                                           # switching on: the parent must be on
        parent = (lib._el.get(eid) or {}).get("parent", "")
        return f"Switch on '{element_label(lib, parent)}' first" if parent in off else ""
    take = {eid} | _descendants(lib, eid)
    users = [n["id"] for n in lib.notes if n["id"] in spec.hand_on and spec.note_on.get(n["id"])
             and lib.pair_el.get(n["id"]) not in take                 # a paired note goes off with its element
             and take & set(n.get("elements", []))]
    if users:
        return "Note '" + "', '".join(note_title(lib, u) for u in users[:2]) + "' refers to it"
    return ""


# ---------------------------------------------------------------- editing helpers (the GUI's logic)
class NotOffered(FabError):
    """A change the editor does not offer, because it would contradict another setting."""


def copy_table(table):
    """A deep-enough copy of a `[spec]` table that can be edited."""
    t = dict(table or {})
    t["overrides"] = list(t.get("overrides", []))
    t["outputs"] = list(t.get("outputs", []))
    t["locked"] = list(t.get("locked", []))
    t["values"] = dict(t.get("values", {}))
    t["custom"] = dict(t.get("custom", {}))
    n = dict(t.get("notes", {}))
    n["on"], n["off"] = list(n.get("on", [])), list(n.get("off", []))
    n["custom"] = [dict(c) for c in n.get("custom", [])]
    n["edits"] = dict(n.get("edits", {}))
    t["notes"] = n
    t["elements"] = {"off": list(t.get("elements", {}).get("off", []))}
    return t


def board_sourced(lib, facts):
    """-> ids of the options Board Setup owns: every option with `from_board` when a board is given
    (they take their value from it only, and cannot be set or locked, stated or not), else none."""
    return {o["id"] for o in lib.options if o.get("from_board")} if facts else set()


UNSET_START = "Board Setup is the only source for these settings, and it leaves "


def unset_message(s):
    """-> the refusal text for a `Spec` whose board-owned options Board Setup leaves unset: one line
    each, by KiCad's own page and field names."""
    lines = [f"  - {s.lib.option(k)['label']}: {s.board_hint.get(k) or 'Board Setup'}" for k in s.unset]
    return (UNSET_START + f"{'this one' if len(lines) == 1 else 'these'} unset. Set "
            f"{'it' if len(lines) == 1 else 'each'} in KiCad, save the board, and try again:\n" + "\n".join(lines))


def set_value(lib, table, facts, key, value, custom=None):
    """-> a copy of `table` with option `key` set to `value` (`custom` is the text when `value`
    is "custom"); the entry is dropped when the preset, sets and default give that anyway, unless
    the key is locked or is a field with `follows` that is already set by hand (its Override stays
    ticked).  A board-stated option is left alone."""
    t = copy_table(table)
    by_hand = bool(lib.option(key).get("follows")) and key in t["values"]
    t["values"].pop(key, None)
    t["custom"].pop(key, None)
    s = resolve(lib, t, facts, strict=False)
    if s.source[key] in BOARD_OWNED:
        return t
    same = s.values[key] == value and (value != "custom" or s.custom.get(key) == custom)
    if not same or key in t["locked"] or by_hand:
        t["values"][key] = value
        if value == "custom":
            t["custom"][key] = custom or ""
    return t


def set_lock(lib, table, facts, key, on):
    """-> a copy of `table` with `key` locked (its current value written to `[spec.values]`, so it
    survives a preset change) or unlocked.  A board-stated option cannot be locked."""
    t = copy_table(table)
    t["locked"] = [k for k in t["locked"] if k != key]
    if on:
        s = resolve(lib, t, facts, strict=False)
        if s.source[key] in BOARD_OWNED:
            return t
        t["locked"].append(key)
        t["values"][key] = s.values[key]
        if s.values[key] == "custom" and lib.option(key)["type"] == "choice":
            t["custom"][key] = s.custom.get(key, "")
    return t


def set_override(table, key, on):
    t = copy_table(table)
    if on and key not in t["overrides"]:
        t["overrides"].append(key)
    if not on:
        t["overrides"] = [k for k in t["overrides"] if k != key]
        t["values"].pop(key, None)
        t["custom"].pop(key, None)
        t["locked"] = [k for k in t["locked"] if k != key]
    return t


def set_preset(lib, table, facts, preset_id):
    """-> a copy of `table` with the preset changed.  Dropped: the
    `values` and `custom` of every key the user has not locked, `overrides`, and the hand note
    toggles `notes.on` / `notes.off`.  Kept: `locked`, `notes.edits`, `notes.custom`, `elements`
    and `outputs`.  A lock on an option the board states is dropped (it follows the board)."""
    t = copy_table(table)
    t["preset"] = preset_id
    board = board_sourced(lib, facts)
    t["locked"] = [k for k in t["locked"] if k in lib._opt and k not in board]
    t["values"] = {k: v for k, v in t["values"].items() if k in t["locked"]}
    t["custom"] = {k: v for k, v in t["custom"].items() if k in t["locked"]}
    t["overrides"] = []
    t["notes"]["on"], t["notes"]["off"] = [], []
    return t


def preset_switch(lib, table, facts, preset_id):
    """What switching to `preset_id` does to what the user set -> a dict for the confirmation:
    `reverts` [(label, now, then)], `kept` [(label, value)] (the locked fields), `overrides`
    [labels], `notes` [titles of the hand-ticked or unticked notes] and `clashes` (the new
    `Conflict`s, e.g. a locked value the new preset requires to be different)."""
    old = resolve(lib, table, facts, strict=False)
    t = set_preset(lib, table, facts, preset_id)
    new = resolve(lib, t, facts, strict=False)
    reverts, kept = [], []
    for opt in lib.options:
        k = opt["id"]
        if old.source[k] != "values":
            continue
        if k in t["locked"]:
            kept.append((opt["label"], old.shown(k)))
        elif old.values[k] != new.values[k] or old.custom.get(k) != new.custom.get(k):
            reverts.append((opt["label"], old.shown(k), new.shown(k)))
    tn = table.get("notes", {})
    notes = [note_title(lib, n) for n in list(tn.get("on", [])) + list(tn.get("off", []))]
    return {"reverts": reverts, "kept": kept,
            "overrides": [lib.option(k)["label"] for k in table.get("overrides", []) if k in lib._opt],
            "notes": notes, "clashes": new.conflicts}


def followed_field(s, key):
    """-> the id of the field that option `key` follows (its `follows` in options.toml: the finish
    specification follows the finish), else None.  The window locks such a field while its value is not
    set by hand (`Spec.source` is not "values") and offers Override.  None too when the preset requires
    `key`: the preset's Required and Override rule it then."""
    f = s.lib.option(key).get("follows")
    return f if f and key not in s.required else None


def set_by_hand(lib, table, facts, key, on):
    """-> a copy of `table` with option `key` set by hand to the value it has now (Override ticked on a
    field with `follows`), or with its hand-set value, custom text and lock removed (unticked: it follows
    again).  A board-stated option is left alone."""
    t = copy_table(table)
    if not on:
        t["values"].pop(key, None)
        t["custom"].pop(key, None)
        t["locked"] = [k for k in t["locked"] if k != key]
        return t
    s = resolve(lib, t, facts, strict=False)
    if s.source[key] in BOARD_OWNED:
        return t
    t["values"][key] = s.values[key]
    if s.values[key] == "custom" and lib.option(key)["type"] == "choice":
        t["custom"][key] = s.custom.get(key, "")
    return t


def change_value(lib, table, facts, key, value, custom=None):
    """-> (table, messages): `key` set to `value`, and each other option whose chosen choice no
    longer meets its `requires` moved to its first valid choice (a message says so).  NotOffered
    when an option would have to move but is locked, required by the preset or stated by the
    board."""
    before = {c.keys for c in resolve(lib, table, facts, strict=False).conflicts if c.kind == "requires"}
    t = set_value(lib, table, facts, key, value, custom)
    msgs = []
    for _ in range(len(lib.options) + 1):
        s = resolve(lib, t, facts, strict=False)
        bad = [c for c in s.conflicts if c.kind == "requires" and c.keys not in before]
        if not bad:
            return t, msgs
        oid, driver = bad[0].keys
        opt = lib.option(oid)
        if oid == key:
            raise NotOffered(bad[0].message)
        if oid in s.locked or oid in s.required or s.source[oid] in BOARD_OWNED:
            why = ("is locked" if oid in s.locked else "is required by the preset" if oid in s.required
                   else "comes from Board Setup")
            raise NotOffered(f"{bad[0].message}, and {opt['label']} {why}")
        new = next((c["value"] for c in opt["choice"] if not _unmet(c, s.values)), None)
        if new is None:
            raise NotOffered(f"{bad[0].message}, and no other {opt['label']} fits")
        t = set_value(lib, t, facts, oid, new)
        msgs.append(f"{opt['label']} changed to {_name(opt, new)} to match "
                    f"{_name(lib.option(driver), s.values[driver], s.custom.get(driver))}")
    raise NotOffered("the change keeps cascading")


def choice_options(lib, table, facts, key):
    """-> [{value, label, ok, reason}] for the choices of option `key`: `ok` is False for a choice
    whose `requires` the other values do not meet, or that would have to move a setting that
    cannot move; `reason` says why.  The current choice is always ok."""
    s = resolve(lib, table, facts, strict=False)
    opt, out = lib.option(key), []
    for ch in opt["choice"]:
        reason = ""
        unmet = [(k, w) for k, w in _unmet(ch, s.values) if k in lib._opt]
        if ch["value"] == s.values[key]:
            pass
        elif unmet:
            reason = "needs " + "; ".join(
                f"{lib.option(k)['label']} {_names(lib.option(k), w)}" for k, w in unmet)
        elif key in lib.drivers:
            try:
                change_value(lib, table, facts, key, ch["value"])
            except NotOffered as e:
                reason = str(e)
        out.append({"value": ch["value"], "label": str(ch.get("label", ch["value"])),
                    "ok": not reason, "reason": reason})
    return out


def toggle_note(table, spec, nid, want):
    """-> a copy of `table` where note `nid` ends up shown (`want`) or hidden, recording a
    manual toggle only when it differs from what the options and preset give (`spec.note_auto`)."""
    t = copy_table(table)
    n = t["notes"]
    n["on"] = [x for x in n["on"] if x != nid]
    n["off"] = [x for x in n["off"] if x != nid]
    if want != spec.note_auto.get(nid, True):
        n["on" if want else "off"].append(nid)
    return t


def note_lock(spec, nid, tab_titles=None):
    """-> why the note's check box cannot be changed now, "" if it can: a shown note that another
    shown note points at (`{note:}`) cannot be unticked; a hidden note whose condition is false,
    whose parent is hidden, whose alternative is shown, or whose elements are not drawn cannot be
    ticked."""
    lib, n = spec.lib, spec.lib._note[nid]
    if spec.note_on.get(nid):
        users = [u for u in dict.fromkeys(spec.note_refs.get(nid, [])) if u != nid]
        return ("Note '" + "', '".join(note_title(lib, u) for u in users[:2]) + "' refers to it") if users else ""
    pair = {e for e in pair_closure(lib, nid)      # ticking a paired note switches these on (or draws the samples)
            if not element_on(spec, e) and not element_missing(spec, e)}
    gone = [e for e in spec.auto_off.get(nid, []) if e not in pair]
    if nid in spec.auto_off and gone:             # on by default, but its element is not drawn
        return _note_not_drawn(spec, gone)
    if n["parent"] and not spec.note_on.get(n["parent"]):
        return f"Shown only with note '{note_title(lib, n['parent'])}'"
    if nid in lib._when and not eval_when(lib._when[nid], spec.values, n["when"], f"note {nid!r}"):
        return "Shown when " + describe_when(lib, nid, tab_titles)
    for o in lib.notes:
        if o["id"] != nid and o["parent"] == n["parent"] and o["order"] == n["order"] and spec.note_on.get(o["id"]):
            return f"Alternative to note '{note_title(lib, o['id'])}', which is shown"
    if spec.drawn is not None:
        miss = [e for e in n.get("elements", []) if e not in spec.drawn and e not in pair]
        if miss:
            return _note_not_drawn(spec, miss)
    return ""


def _ancestors(lib, eid):
    out = []
    eid = lib._el.get(eid, {}).get("parent", "")
    while eid:
        out.append(eid)
        eid = lib._el[eid]["parent"]
    return out


def _note_chain(lib, nid):
    """`nid` and its parent notes, nearest first."""
    out = []
    while nid and nid in lib._note:
        out.append(nid)
        nid = lib._note[nid]["parent"]
    return out


def _follow(lib, table, facts, groups, eid, on, samples=None):
    """-> (a copy of `table` with element `eid` on or off and the notes paired with it following,
    the elements switched with `eid`, `eid` first):
    switching off also switches off the child elements and their paired notes; switching on also
    switches on the parent elements, the child elements that were off only with it (and the notes
    paired with all of those), and the parent notes of each paired note."""
    t = set_element(table, eid, on)
    has = set(groups or ()) | set(samples or ())
    els = [eid]
    if on:
        for a in _ancestors(lib, eid):
            t = set_element(t, a, True)
            els.append(a)
        still_off = set(t["elements"]["off"])
        for d in sorted(_descendants(lib, eid)):          # children that come back with it, and their notes
            if d not in still_off and not (set(_ancestors(lib, d)) & still_off) and (groups is None or d in has):
                els.append(d)
    else:
        els += sorted(_descendants(lib, eid))
    r = resolve(lib, t, facts, strict=False, groups=groups, samples=samples)
    for e in els:
        for nid in pair_notes(lib, e, r.values):
            for n in (_note_chain(lib, nid) if on else [nid]):
                t = toggle_note(t, r, n, on)
    return t, els


def _changed_notes(lib, before, after, on, label):
    names = lambda ids: ", ".join(f"'{note_title(lib, i)}'" for i in ids)
    paired = [n for n in lib.pair_el if before.note_on.get(n) != after.note_on.get(n)]
    gone = [n for n in after.auto_off if n not in before.auto_off and n not in paired]
    back = [n for n in before.auto_off if n not in after.auto_off and n not in paired]
    msgs = []
    if paired:
        msgs.append(f"Notes {names(paired)} are {'on' if on else 'off'} with {label}.")
    if gone:
        msgs.append(f"Notes {names(gone)} are off while {label} is off.")
    if back:
        msgs.append(f"Notes {names(back)} are on again.")
    return msgs


def element_change(lib, table, facts, eid, on, groups, draw=None):
    """-> (a copy of `table` with element `eid` on or off, messages): the notes paired with it
    (elements.toml `notes`) switch with it; the other notes that rely on it go off with it (they
    were on only by default) or come back with it.  With `draw` (a `DrawText`), switching on an
    element that has nothing drawn but the draft's sample items adds them to `draw.text`."""
    if draw is not None:
        groups = draw.groups
    samples = draw.samples if draw is not None else None
    before = resolve(lib, table, facts, strict=False, groups=groups, samples=samples)
    t, els = _follow(lib, table, facts, groups, eid, on, samples)
    t, added = _add_samples(lib, t, facts, before, els, on, draw)
    after = resolve(lib, t, facts, strict=False, groups=draw.groups if draw is not None else groups,
                    samples=draw.samples if draw is not None else None)
    return t, _changed_notes(lib, before, after, on, element_label(lib, eid)) + added


def note_change(lib, table, facts, nid, want, groups, draw=None):
    """-> (a copy of `table` with note `nid` shown or hidden, messages): a note paired with a
    drawing element (elements.toml `notes`) switches that element with it (adding the draft's
    sample items to `draw.text` when the element has nothing drawn, as `element_change` does)."""
    if draw is not None:
        groups = draw.groups
    samples = draw.samples if draw is not None else None
    r = resolve(lib, table, facts, strict=False, groups=groups, samples=samples)
    t = toggle_note(table, r, nid, want)
    eid = lib.pair_el.get(nid, "")
    if not eid:
        return t, []
    if want == element_on(r, eid):
        return t, []                                       # the element is already as the note
    t, els = _follow(lib, t, facts, groups, eid, want, samples)
    t, added = _add_samples(lib, t, facts, r, els, want, draw)
    r2 = resolve(lib, t, facts, strict=False, groups=draw.groups if draw is not None else groups,
                 samples=draw.samples if draw is not None else None)
    others = [n for n in lib.pair_el if n != nid and r.note_on.get(n) != r2.note_on.get(n)]
    msgs = [f"'{element_label(lib, eid)}' is {'on' if want else 'off'} with the note."]
    if others:
        msgs.append("Notes " + ", ".join(f"'{note_title(lib, i)}'" for i in others) +
                    f" are {'on' if want else 'off'} with it.")
    return t, msgs + added


# ---------------------------------------------------------------- the draft's sample items
# The draft (draft.py) writes the items a board needs a person to place (datums B and C, the frames, the hole
# tags) as commented-out items under a "TODO (sheet 1)" header.  Switching their element on in the
# window uncomments them, so nothing is typed by hand.
_TODO_HEADER = re.compile(r"^# -+ TODO \(sheet \d\)")
_SAMPLE_START = re.compile(r"^# \[\[sheet([12])\]\]\s*$")
_SAMPLE_FIELD = re.compile(r"^# ([A-Za-z_]\w*) = (.*)$")
_TOL_OPTION = {"position": "position_tol", "profile": "profile_tol"}


def sample_blocks(text):
    """-> [{first, last, sheet, item}] for the commented-out items under the draft's TODO header:
    the lines `first` .. `last` - 1 of `text` are the item, `item` its fields as a dict."""
    lines = text.splitlines()
    out, inside, i = [], False, 0
    while i < len(lines):
        if _TODO_HEADER.match(lines[i]):
            inside = True
        elif lines[i].startswith("# ---"):
            inside = False
        elif inside and (m := _SAMPLE_START.match(lines[i])):
            j, fields = i + 1, []
            while j < len(lines) and (f := _SAMPLE_FIELD.match(lines[j])):
                fields.append(f"{f[1]} = {f[2]}")
                j += 1
            try:
                item = tomllib.loads("\n".join(fields))
            except tomllib.TOMLDecodeError:
                item = {}
            if item.get("group") and item.get("type"):
                out.append({"first": i, "last": j, "sheet": int(m[1]), "item": item})
            i = j
            continue
        i += 1
    return out


def sample_groups(text):
    """-> the set of element groups that have commented-out sample items in `text`."""
    return {b["item"]["group"] for b in sample_blocks(text)}


def use_samples(text, groups, values):
    """-> (text, items, tbd): `text` with the commented-out sample items of the element `groups`
    switched on (only their comment marks change, except that a 0.4.0 frame sample's literal `tol = "TBD"`
    becomes the name `{profile_tol}` or `{position_tol}`, as a new draft writes it: the drawing reads
    the options when it is generated; a frame already switched on is never touched), the items' fields, and
    the option ids a sample leaves as TBD."""
    blocks = [b for b in sample_blocks(text) if b["item"]["group"] in groups]
    lines, tbd = text.splitlines(keepends=True), []
    for b in blocks:
        for k in range(b["first"], b["last"]):
            lines[k] = lines[k][2:]
        it = b["item"]
        oid = _TOL_OPTION.get(it.get("symbol")) if it["type"] == "fcf" else None
        if oid and it.get("tol") == "TBD":              # a 0.4.0 draft's sample: the name, as a new draft writes it
            k = next(k for k in range(b["first"], b["last"]) if lines[k].startswith("tol = "))
            lines[k] = lines[k].replace('"TBD"', '"{' + oid + '}"', 1)
            it = b["item"] = dict(it, tol="{" + oid + "}")
        if oid and it.get("tol") == "{" + oid + "}" and oid not in tbd and \
                (not str(values.get(oid, "")).strip() or "TBD" in str(values.get(oid, "")).upper()):
            tbd.append(oid)
    if any(b["item"]["type"] == "datum" or (b["item"]["type"] == "fcf" and b["item"].get("datum")) for b in blocks) and \
            "TBD" in str(values.get("datum_bc", "")):                # a frame may carry a datum symbol
        tbd.insert(0, "datum_bc")
    return "".join(lines), [b["item"] for b in blocks], tbd


class DrawText:
    """The drawing toml's text as the window holds it: the file as read, plus the sample items
    switched on since.  `groups` is `item_groups` of it (None when empty), `samples` the groups that
    still have commented-out samples, `changed` whether it differs from the file."""

    def __init__(self, text=""):
        self.text = self.saved = text
        self._parse()

    def _parse(self):
        try:
            self.data = tomllib.loads(self.text)
        except tomllib.TOMLDecodeError:
            self.data = {}
        self.groups = item_groups(self.data) or None
        self.samples = sample_groups(self.text)

    @property
    def changed(self):
        return self.text != self.saved

    def use(self, groups, values):
        """Switch on the samples of `groups`; -> (items, tbd) as `use_samples`."""
        self.text, items, tbd = use_samples(self.text, groups, values)
        self._parse()
        return items, tbd

    def datum_a(self):
        """-> the group of the item that draws datum A (the stack-up's `datum`), None if none does."""
        for sh in ("sheet1", "sheet2"):
            for it in self.data.get(sh, []):
                d = it.get("datum")
                if (it.get("type") == "datum" and it.get("letter") == "A") or \
                        (isinstance(d, dict) and d.get("letter") == "A"):
                    return it.get("group") or ""
        return None


def _list_words(words):
    return words[0] if len(words) == 1 else ", ".join(words[:-1]) + " and " + words[-1]


def _add_samples(lib, t, facts, before, els, on, draw):
    """Switch on the draft's samples for the elements `els` that had nothing drawn; -> (the table, with
    the notes the draft switched off for want of those elements back on; [the one message saying what
    was added, that the positions are samples, how datum A is shown, which notes came back and what
    is still TBD], [] when nothing was added)."""
    if not (on and draw is not None and before.drawn is not None):
        return t, []
    need = [e for e in els if e not in before.drawn and e in draw.samples]
    if not need:
        return t, []
    values = resolve(lib, t, facts, strict=False, groups=draw.groups, samples=draw.samples).values
    items, tbd = draw.use(set(need), values)
    r2 = resolve(lib, t, facts, strict=False, groups=draw.groups, samples=draw.samples)
    back = [n for n in t["notes"]["off"] if n in lib._note and r2.note_auto.get(n)       # off only for want of them
            and lib._note[n].get("elements") and all(e in r2.drawn for e in lib._note[n]["elements"])
            and not all(e in before.drawn for e in lib._note[n]["elements"])]
    for n in back:
        for c in _note_chain(lib, n):
            t = toggle_note(t, r2, c, True)
    letters = [i["letter"] for i in items if i["type"] == "datum"]
    frames = [i for i in items if i["type"] == "fcf"]
    tags = [i for i in items if i["type"] == "tag"]
    parts = []
    if letters:
        parts.append(("datum " if len(letters) == 1 else "datums ") + _list_words(letters))
    if frames:
        parts.append(f"{len(frames)} feature control frame{'s' * (len(frames) > 1)}")
    if any(i["type"] == "callout" for i in items):
        parts.append("the board profile callout")
    if tags:
        parts.append(f"{len(tags)} hole tag{'s' * (len(tags) > 1)}")
    msg = "Added to fab_drawing.toml: " + (_list_words(parts) if parts else "the sample items") + \
          ". Their positions are samples: check them by eye."
    if "datums" in need:
        g = draw.datum_a()
        if g is None:
            msg += " Datum A is not drawn: add a datum A to the stack-up item (see FORMAT.md)."
        else:
            msg += f" Datum A is drawn with the {element_label(lib, g)}" + \
                   (", which is off: switch it on." if g in t["elements"]["off"] else ".")
    if back:
        msg += " Notes " + ", ".join(f"'{note_title(lib, n)}'" for n in back) + " are on again."
    if tbd:
        msg += " Still to fill in: " + ", ".join(lib.option(k)["label"] for k in tbd) + "."
    return t, [msg]


def set_element(table, eid, on):
    """-> a copy of `table` with element group `eid` switched on or off."""
    t = copy_table(table)
    off = [x for x in t["elements"]["off"] if x != eid]
    t["elements"]["off"] = off if on else off + [eid]
    return t


def element_groups(data):
    """The `group` names used by the items of a loaded drawing toml, in first-use order."""
    out = []
    for sh in ("sheet1", "sheet2"):
        for it in data.get(sh, []):
            g = it.get("group")
            if g and g not in out:
                out.append(g)
    return out


def read_spec_table(toml_path):
    """-> (the toml's dict, its `[spec]` table or None)."""
    d = _read_toml(toml_path)
    return d, d.get("spec")


# ---------------------------------------------------------------- writing [spec]
def _q(s):
    out = ['"']
    for ch in s:
        o = ord(ch)
        if ch == '"':
            out.append('\\"')
        elif ch == "\\":
            out.append("\\\\")
        elif ch == "\n":
            out.append("\\n")
        elif ch == "\t":
            out.append("\\t")
        elif ch == "\r":
            out.append("\\r")
        elif o < 0x20 or o == 0x7F:
            out.append("\\u%04x" % o)
        else:
            out.append(ch)
    out.append('"')
    return "".join(out)


def _key(k):
    return k if re.fullmatch(r"[A-Za-z0-9_-]+", k) else _q(k)


def _val(v):
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, int):
        return str(v)
    if isinstance(v, float):
        if v != v or v in (float("inf"), float("-inf")):
            raise FabError(f"cannot write {v!r} to a toml")
        return repr(v)
    if isinstance(v, str):
        return _q(v)
    if isinstance(v, dict):
        return "{ " + ", ".join(f"{_key(k)} = {_val(x)}" for k, x in v.items()) + " }" if v else "{}"
    if isinstance(v, (list, tuple)):
        if any(isinstance(x, dict) for x in v):
            return "[\n" + "".join(f"  {_val(x)},\n" for x in v) + "]"
        return "[" + ", ".join(_val(x) for x in v) + "]"
    raise FabError(f"cannot write {type(v).__name__} to a toml")


def _empty(v):
    return v is None or (isinstance(v, (list, tuple, dict)) and not v)


def _emit_tables(path, d, root=False):
    """-> the blocks (`[path]` and the sub-tables below it) for the table `d`, "\\n" line ends."""
    blocks = []
    simple = [(k, v) for k, v in d.items() if not isinstance(v, dict) and not _empty(v)]
    subs = [(k, v) for k, v in d.items() if isinstance(v, dict) and not _empty(v)]
    if simple or root:
        blocks.append(f"[{path}]\n" + "".join(f"{_key(k)} = {_val(v)}\n" for k, v in simple))
    for k, v in subs:
        blocks += _emit_tables(f"{path}.{_key(k)}", v)
    return blocks


def emit_spec(table):
    """The `[spec]` / `[spec.*]` tables for `table`, with "\\n" line ends, ending in one newline
    (no blank line).  Empty lists and tables are left out."""
    return "\n".join(_emit_tables("spec", table, root=True))


_SPEC_HEADER = re.compile(r"""^\s*\[\[?\s*(?:"spec"|'spec'|spec)\s*(?:[.\]]|$)""")


def _scan(text):
    """-> [(is_spec_header, is_header, start, end_with_eol, is_content)] per line of `text`."""
    out, pos = [], 0
    depth, ml = 0, None                       # bracket depth inside a value; open multi-line string
    for ln in text.split("\n"):
        end = pos + len(ln) + 1
        line = ln.rstrip("\r")
        header = depth == 0 and ml is None and line.lstrip().startswith("[")
        content = ml is not None or depth > 0
        i, instr = 0, None
        while i < len(line) and not header:
            ch = line[i]
            if ml:
                if line.startswith(ml, i):
                    ml, i = None, i + 3
                    continue
                if ml == '"""' and ch == "\\":
                    i += 1
            elif instr:
                if ch == instr:
                    instr = None
                elif instr == '"' and ch == "\\":
                    i += 1
            elif ch == "#":
                break
            elif line.startswith('"""', i) or line.startswith("'''", i):
                ml, i = line[i:i + 3], i + 3
                content = True
                continue
            elif ch in "\"'":
                instr = ch
                content = True
            elif ch in "[{":
                depth += 1
                content = True
            elif ch in "]}":
                depth = max(0, depth - 1)
                content = True
            elif not ch.isspace():
                content = True
            i += 1
        out.append((bool(header and _SPEC_HEADER.match(line)), header, pos, min(end, len(text)), content and not header))
        pos = end
    return out


def _prune(v):
    """`v` as emit_spec would write it and tomllib read it back: tuples as lists, empty lists, tables
    and None left out of tables."""
    if isinstance(v, dict):
        return {k: _prune(x) for k, x in v.items() if not _empty(x)}
    if isinstance(v, (list, tuple)):
        return [_prune(x) if isinstance(x, dict) else x for x in v]
    return v


def _same(a, b):
    """a == b with the types told apart (1 is not 1.0, True is not 1)."""
    if isinstance(a, (list, tuple)) and isinstance(b, (list, tuple)):
        return len(a) == len(b) and all(_same(x, y) for x, y in zip(a, b))
    if isinstance(a, dict) and isinstance(b, dict):
        return a.keys() == b.keys() and all(_same(a[k], b[k]) for k in a)
    return type(a) is type(b) and a == b


_ANY_KEY = re.compile(r"""[ \t]*((?:"[^"\n]*"|'[^'\n]*'|[\w-]+)(?:[ \t]*\.[ \t]*(?:"[^"\n]*"|'[^'\n]*'|[\w-]+))*)[ \t]*=[ \t]*""")
_KEY_PART = re.compile(r"""\s*(?:"([^"\n]*)"|'([^'\n]*)'|([\w-]+))\s*(\.|$)""")
_TABLE_PATH = re.compile(r"""[ \t]*\[([^\[\]\n]+)\][ \t]*(?:#.*)?""")


def _key_path(s):
    """"spec.values" -> ("spec", "values"); None when `s` is not a plain dotted key."""
    out, pos = [], 0
    while pos < len(s):
        m = _KEY_PART.match(s, pos)
        if not m:
            return None
        out.append(next(g for g in m.groups()[:3] if g is not None))
        pos = m.end()
        if not m.group(4):
            break
    return tuple(out) if pos >= len(s) else None


def _value_end(text, i):
    """Index just past the value that starts at `text[i]`: strings (multi-line ones too), brackets
    (arrays over several lines), up to a trailing comment or the line end."""
    depth, q = 0, None
    while i < len(text):
        c = text[i]
        if q:
            if c == "\\" and q[0] == '"':
                i += 1
            elif text.startswith(q, i):
                i += len(q) - 1
                q = None
        elif c in "\"'":
            q = c * 3 if text.startswith(c * 3, i) else c
            i += len(q) - 1
        elif c in "[{":
            depth += 1
        elif c in "]}":
            depth -= 1
        elif depth <= 0 and c in "#\r\n":
            break
        i += 1
    while i > 0 and text[i - 1] in " \t":
        i -= 1
    return i


def _line_end(text, i):
    """Index of the line end (before its \\r\\n or \\n) of the line holding `text[i]`."""
    n = text.find("\n", i)
    n = len(text) if n < 0 else n
    return n - 1 if n > 0 and text[n - 1] == "\r" and n - 1 >= i else n


def _after_eol(text, i):
    """Index of the next line, given the line end `i`."""
    return i + (2 if text.startswith("\r\n", i) else 1 if text.startswith("\n", i) else 0)


def _edit_spec(text, spec_table):
    """-> `text` with its `[spec]` tables brought to `spec_table` by editing only what changed, or None
    when that cannot be done safely (the caller then rewrites the tables).  A changed value is replaced
    where it stands (a trailing comment stays after it; an array of inline tables is re-serialised as a
    whole), a removed key's line goes (the comments above it stay), a new key is added after the table's
    last key, a new or removed table is added after / cut out of the spec tables.  Nothing else moves.
    The result is accepted only when tomllib reads it back as `spec_table` with the rest of the file
    unchanged."""
    try:
        doc = tomllib.loads(text)
    except tomllib.TOMLDecodeError:
        return None
    if not isinstance(doc.get("spec"), dict):
        return None
    old, new = _prune(doc["spec"]), _prune(spec_table)
    eol = "\r\n" if "\r\n" in text else "\n"
    hdr, keys, last = {}, {}, {}                 # table path -> header line start / {key: value span} / end of its last line
    cur, pos, order = None, 0, []
    while pos < len(text):
        end = _line_end(text, pos)
        line = text[pos:end]
        nxt = _after_eol(text, end)
        if line.lstrip().startswith("["):
            if re.match(r"""\s*\[\[\s*(?:"spec"|'spec'|spec)\b""", line):
                return None                      # an array of tables under [spec]
            m = _TABLE_PATH.fullmatch(line)
            path = _key_path(m.group(1)) if m else None
            cur = path[1:] if path and path[0] == "spec" else None
            if cur is not None:
                hdr[cur], keys[cur], last[cur] = pos, {}, end
                order.append(cur)
            pos = nxt
            continue
        m = _ANY_KEY.match(line)
        if m:
            vs = pos + m.end()
            ve = _value_end(text, vs)
            vend = _line_end(text, ve)
            if cur is not None:
                kp = _key_path(m.group(1))
                if kp is None or len(kp) != 1:
                    return None                  # a dotted key inside [spec]: not one we write
                keys[cur][kp[0]] = (pos, vs, ve)
                last[cur] = vend
            nxt = _after_eol(text, vend)
        pos = nxt

    edits, adds = [], {}                         # (start, end, text); position -> [text added there]

    def cut(s, e):                               # a whole line (or lines): its line end before it goes too
        s -= 2 if text.startswith("\r\n", s - 2) else 1 if s > 0 else 0
        edits.append((s, e, ""))

    def add(at, s):
        adds.setdefault(at, []).append(s)

    new_tables = []

    def walk(path, o, n):                        # -> False when the file is not laid out as expected
        for k, v in n.items():
            sub = path + (k,)
            if isinstance(v, dict) and sub in hdr:
                if not isinstance(o.get(k), dict) or not walk(sub, o[k], v):
                    return False
            elif sub in hdr or (k in o and k not in keys[path]):
                return False                      # a table where a value goes, or a key we cannot find
            elif k in keys[path]:
                if not _same(o.get(k), v):
                    edits.append((*keys[path][k][1:], _val(v).replace("\n", eol)))
            elif isinstance(v, dict):
                new_tables.append((sub, v))
            else:
                add(last[path], eol + f"{_key(k)} = {_val(v)}".replace("\n", eol))
        for k in o:
            sub = path + (k,)
            if k in n:
                continue
            if k in keys[path]:
                cut(keys[path][k][0], _line_end(text, keys[path][k][2]))
            elif sub in hdr:
                for t in order:
                    if t[:len(sub)] == sub:
                        cut(hdr[t], last[t])
            else:
                return False
        return True

    if () not in hdr or not walk((), old, new):
        return None
    if new_tables:
        at = max(last[t] for t in order)
        for sub, v in new_tables:
            path = ".".join(["spec"] + [_key(x) for x in sub])
            add(at, eol + eol + "\n".join(_emit_tables(path, v)).replace("\n", eol).rstrip("\r\n"))
    for at, parts in adds.items():
        edits.append((at, at, "".join(parts)))
    out = text
    for s, e, r in sorted(edits, key=lambda x: (x[0], x[1]), reverse=True):
        out = out[:s] + r + out[e:]
    try:
        back = tomllib.loads(out)
    except tomllib.TOMLDecodeError:
        return None
    rest = lambda d: {k: v for k, v in d.items() if k != "spec"}
    if not _same(_prune(back.get("spec", {})), new) or not _same(rest(back), rest(doc)):
        return None
    return out


def write_spec(toml_path, spec_table):
    """Bring the `[spec]` / `[spec.*]` tables of the toml at `toml_path` to `spec_table` (appended if there
    are none; the file is created if missing) and keep every other byte, comments and line endings
    included.  Inside the tables only what changed is edited, in place (`_edit_spec`): the comments
    and layout of every other line stay; when that is not safe the tables are rewritten whole.  The file
    is written only when the result differs."""
    try:
        with open(toml_path, encoding="utf-8", newline="") as fh:
            text = fh.read()
    except FileNotFoundError:
        text = ""
    except OSError as e:
        raise FabError(f"{toml_path}: {e.strerror or e}")
    eol = "\r\n" if "\r\n" in text else "\n"
    block = emit_spec(spec_table).replace("\n", eol)
    edited = _edit_spec(text, spec_table)
    if edited is not None:
        if edited != text:
            _replace_text(toml_path, edited)
        return

    # blocks: header line .. last content line; blank/comment lines after it belong to what follows
    lines = _scan(text)
    blocks, cur = [], None
    for is_spec, is_header, start, end, content in lines:
        if is_header:
            cur = [is_spec, start, end]
            blocks.append(cur)
        elif content and cur:
            cur[2] = end
    regions = []                              # runs of consecutive spec blocks
    for b in blocks:
        if b[0]:
            if regions and regions[-1][2] is b_prev:
                regions[-1][1] = b[2]
                regions[-1][2] = b
            else:
                regions.append([b[1], b[2], b])
        b_prev = b
    if not regions:
        new = text
        if new and not new.endswith("\n"):
            new += eol
        if new.strip() and not re.search(r"\n[ \t\r]*\n$", new):
            new += eol
        new += block
    else:
        new, last = "", 0
        for i, (s0, e0, _) in enumerate(regions):
            new += text[last:s0] + (block if i == 0 else "")
            last = e0
        new += text[last:]
    if new != text:
        _replace_text(toml_path, new)


def _replace_text(toml_path, text):
    """Write `text` (line endings as they are) to `toml_path` through a temporary file, which is
    removed again when the write fails."""
    tmp = Path(str(toml_path) + ".tmp")
    try:
        with open(tmp, "w", encoding="utf-8", newline="") as fh:
            fh.write(text)
        os.replace(tmp, toml_path)
    except PermissionError:
        tmp.unlink(missing_ok=True)
        raise FabError(denied_message(toml_path))
    except OSError as e:
        tmp.unlink(missing_ok=True)
        raise FabError(f"{toml_path}: {e.strerror or e}")


_SPEC_TABLE = re.compile(r"""\s*\[\s*(?:"spec"|'spec'|spec)\s*(?:\.\s*(?:"([\w-]+)"|'([\w-]+)'|([\w-]+))\s*)?\]\s*(?:#.*)?""")
_ENTRY_KEY = re.compile(r"""\s*(?:"([\w-]+)"|'([\w-]+)'|([\w-]+))\s*=""")
_LOCKED = re.compile(r"""\s*locked\s*=\s*\[([^\[\]#]*)\]""")


def drop_spec_entries(text, entries):
    """-> `text` (a drawing file) without the `[spec]` entries `entries`, every other byte kept, or None
    when one of them cannot be removed safely.  An entry is ("values" | "custom", id): its own `id = ...`
    line in `[spec.values]` / `[spec.custom]`, or ("locked", id): the string `id` in a one-line
    `locked = [...]` of `[spec]`.  Nothing is removed unless the result reads as the file less exactly
    those entries."""
    try:
        expect = tomllib.loads(text)
        for t, k in entries:
            if t == "locked":
                expect["spec"]["locked"].remove(k)
            else:
                del expect["spec"][t][k]
    except (tomllib.TOMLDecodeError, KeyError, TypeError, ValueError, AttributeError):
        return None
    todo, cuts, table = set(entries), [], None
    for _, is_header, start, end, _ in _scan(text):
        line = text[start:end].rstrip("\r\n")
        if is_header:
            m = _SPEC_TABLE.fullmatch(line)
            table = next((g for g in m.groups() if g), "") if m else None
            continue
        m = _ENTRY_KEY.match(line) if table in ("values", "custom") else None
        key = (table, next(g for g in m.groups() if g)) if m else None
        if key in todo:                          # the entry's whole line, its line end included
            todo.discard(key)
            cuts.append((start, end, ""))
        m = _LOCKED.match(line) if table == "" else None
        if m:
            inner = m.group(1)
            for _, k in sorted(e for e in todo if e[0] == "locked"):
                q = rf"""(?:"{re.escape(k)}"|'{re.escape(k)}')"""
                new = re.sub(rf"{q}\s*,\s*", "", inner, count=1)           # an item and the comma after it
                new = re.sub(rf",?\s*{q}", "", new, count=1) if new == inner else new   # the last item
                if new != inner:
                    todo.discard(("locked", k))
                    inner = new
            cuts.append((start + m.start(1), start + m.end(1), inner))
    if todo:
        return None
    out = text
    for s0, e0, rep in sorted(cuts, reverse=True):
        out = out[:s0] + rep + out[e0:]
    try:
        return out if tomllib.loads(out) == expect else None
    except tomllib.TOMLDecodeError:
        return None


def entry_names(entries):
    """`Spec.stale` in words: "[spec.values] finish_spec, [spec.custom] finish, finish_spec in [spec] locked"."""
    return ", ".join(f"{k} in [spec] locked" if t == "locked" else f"[spec.{t}] {k}" for t, k in entries)


def follow_board(toml_path, lib, facts, data):
    """At Generate and on the command line: bring the drawing file at `toml_path` (`data` is what it
    holds) into step with Board Setup by removing `Spec.stale` (drop_spec_entries: every other byte is
    kept).  -> the lines to show: `Spec.followed`, then what was removed, or why the file was left as
    it is.  [] when the run is refused anyway (a setting unset, or a spec that contradicts itself)."""
    s = resolve(lib, data.get("spec"), facts, strict=False, groups=item_groups(data))
    if s.unset or s.conflicts:
        return []
    if not s.stale:
        return list(s.followed)
    name, names = Path(toml_path).name, entry_names(s.stale)
    try:
        with open(toml_path, encoding="utf-8", newline="") as fh:
            new = drop_spec_entries(fh.read(), s.stale)
    except OSError as e:
        raise FabError(f"{toml_path}: {e.strerror or e}")
    if new is None:
        return s.followed + [f"{name} is left as it is: {names} could not be removed safely, "
                             "so remove them by hand."]
    _replace_text(toml_path, new)
    return s.followed + [f"Removed from {name}, so it follows Board Setup: {names}."]


# ---------------------------------------------------------------- board facts
_SX_TOKEN = re.compile(r'\(|\)|"((?:[^"\\]|\\.)*)"|[^\s()"]+')


def _sx_block(text, pattern):
    """The text of the first s-expression whose opening matches the regex `pattern` (which
    must start with the opening parenthesis), or None."""
    m = re.search(pattern, text)
    if not m:
        return None
    depth, i, n = 0, m.start(), len(text)
    while i < n:
        ch = text[i]
        if ch == '"':
            i += 1
            while i < n and text[i] != '"':
                i += 2 if text[i] == "\\" else 1
        elif ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
            if depth == 0:
                return text[m.start():i + 1]
        i += 1
    return None


def _sx_parse(src):
    """Nested lists of strings from one s-expression."""
    stack, cur = [], []
    for m in _SX_TOKEN.finditer(src):
        tok = m.group(0)
        if tok == "(":
            stack.append(cur)
            cur = []
        elif tok == ")":
            done, cur = cur, stack.pop()
            cur.append(done)
        elif m.group(1) is not None:
            cur.append(re.sub(r"\\(.)", r"\1", m.group(1)))
        else:
            cur.append(tok)
    return cur[0] if cur else []


def _sx_get(node, head):
    for c in node[1:]:
        if isinstance(c, list) and c and c[0] == head:
            return c
    return None


def _f(x):
    try:
        return float(x)
    except (TypeError, ValueError):
        return None


def _stated(v):
    """The value, or None when KiCad uses it for "not specified" (None, "", "None", "Not specified",
    "User defined") or, for a colour, when it is a hex code (KiCad's "User defined" colour has no name to print)."""
    return None if v is None or (isinstance(v, str) and (_norm(v) in UNSET or re.fullmatch(
        r"#[0-9a-fA-F]{6,8}", v.strip()))) else v


_COLOUR_LAYERS = {"F.Mask": "mask_colour", "B.Mask": "mask_colour_bottom",
                  "F.SilkS": "legend_colour", "B.SilkS": "legend_colour_bottom"}


def board_facts(pcb):
    """-> dict of facts read from the board file (nothing is imported from fabspec.drawing):
    `copper_layers` (int), `thickness` (mm), `thickness_in`, `copper_thickness` {layer: mm},
    `copper_oz` (outer layers), `copper_oz_inner`, `copper_finish` (str or None), `material`
    (first dielectric's, or None), `stackup` (list of {name, type, thickness, material,
    epsilon_r, loss_tangent}), `mask_colour`, `mask_colour_bottom`, `legend_colour`,
    `legend_colour_bottom` (the stackup colour names, None when not specified),
    `impedance_controlled`, `edge_plating`, `castellated_pads` (bool), `edge_connector` (None,
    "yes" or "bevelled"), `blind_buried_vias` and `micro_vias` (counts), and `ipc_type` ("1" to
    "4": one or two copper layers, else 3, or 4 with blind, buried or micro vias; None without
    copper layers).  `FACT_SOURCES` says where KiCad sets each."""
    try:
        with open(pcb, encoding="utf-8", newline="") as fh:
            text = fh.read()
    except OSError as e:
        raise FabError(f"{pcb}: {e.strerror or e}")
    facts = {"copper_layers": 0, "thickness": None, "thickness_in": None, "copper_thickness": {},
             "copper_oz": None, "copper_oz_inner": None, "copper_finish": None, "material": None,
             "stackup": [], "mask_colour": None, "mask_colour_bottom": None, "legend_colour": None,
             "legend_colour_bottom": None, "impedance_controlled": False, "edge_plating": False,
             "edge_connector": None}
    facts["castellated_pads"] = bool(re.search(r"\(property\s+pad_prop_castellated\)", text))
    facts["blind_buried_vias"] = len(re.findall(r"\(via\s+(?:blind|buried)\b", text))
    facts["micro_vias"] = len(re.findall(r"\(via\s+micro\b", text))
    gen = _sx_block(text, r"\(general\b")
    if gen:
        th = _sx_get(_sx_parse(gen), "thickness")
        facts["thickness"] = _f(th[1]) if th and len(th) > 1 else None
        if facts["thickness"] is not None:
            facts["thickness_in"] = round(facts["thickness"] / 25.4, 4)
    lay = _sx_block(text, r"\(layers\b")
    if lay:
        facts["copper_layers"] = sum(1 for e in _sx_parse(lay)[1:]
                                     if isinstance(e, list) and len(e) > 1 and e[1].endswith(".Cu"))
    setup = _sx_block(text, r"\(setup\b")
    stack = _sx_get(_sx_parse(setup), "stackup") if setup else None
    if stack:
        fin = _sx_get(stack, "copper_finish")
        facts["copper_finish"] = _stated(fin[1]) if fin and len(fin) > 1 else None
        for key, head in (("impedance_controlled", "dielectric_constraints"), ("edge_plating", "edge_plating")):
            node = _sx_get(stack, head)
            facts[key] = bool(node and len(node) > 1 and node[1] == "yes")
        ec = _sx_get(stack, "edge_connector")
        facts["edge_connector"] = ec[1] if ec and len(ec) > 1 and ec[1] in ("yes", "bevelled") else None
        for e in stack[1:]:
            if not (isinstance(e, list) and e and e[0] == "layer" and len(e) > 1):
                continue
            props = {c[0]: c[1] for c in e[2:] if isinstance(c, list) and len(c) > 1}
            row = {"name": e[1], "type": props.get("type"), "thickness": _f(props.get("thickness")),
                   "material": props.get("material"), "epsilon_r": _f(props.get("epsilon_r")),
                   "loss_tangent": _f(props.get("loss_tangent"))}
            facts["stackup"].append(row)
            if e[1] in _COLOUR_LAYERS:
                facts[_COLOUR_LAYERS[e[1]]] = _stated(props.get("color"))
            if row["type"] == "copper" and row["thickness"] is not None:
                facts["copper_thickness"][row["name"]] = row["thickness"]
            if facts["material"] is None and row["type"] in ("core", "prepreg") and row["material"]:
                facts["material"] = row["material"]

        def oz(mm):
            return round(mm / COPPER_OZ_MM * 2) / 2

        ct = facts["copper_thickness"]
        outer = [v for k, v in ct.items() if k in ("F.Cu", "B.Cu")]
        inner = [v for k, v in ct.items() if k not in ("F.Cu", "B.Cu")]
        facts["copper_oz"] = oz(outer[0]) if outer else (oz(next(iter(ct.values()))) if ct else None)
        facts["copper_oz_inner"] = oz(inner[0]) if inner else None
    n = facts["copper_layers"]
    facts["ipc_type"] = (None if n < 1 else str(n) if n <= 2
                         else "4" if facts["blind_buried_vias"] or facts["micro_vias"] else "3")
    return facts


def board_words(s, facts):
    """-> the names a drawing's labels use for the board facts the stack-up prints, from the resolved
    spec `s` and the board's `facts` (board_facts): `mask_colour`, `legend_colour` and `finish` in the
    library's words (the option's printed text, as the notes say them; "" while Board Setup leaves it
    unset), `profile_tol` and `position_tol` (the option's value as the notes print it, cut before its
    " [": the inch part; "TBD" while it is TBD), and `copper_oz`, `copper_oz_inner` (ounces, or None)."""
    def say(oid):
        try:
            return "" if oid in s.unset else s.shown(oid)
        except KeyError:
            return ""
    def tol(oid):
        return say(oid).split(" [")[0].strip() or "TBD"
    return {"mask_colour": say("mask_colour"), "legend_colour": say("legend_colour"), "finish": say("finish"),
            "profile_tol": tol("profile_tol"), "position_tol": tol("position_tol"),
            "copper_oz": facts.get("copper_oz"), "copper_oz_inner": facts.get("copper_oz_inner")}


# Finish words a drawing label may carry, by finish family: a label whose words name one family and a
# board that says another disagree.  First match wins, so the longer names come first.
FINISH_WORDS = (("enepig", ("ENEPIG", "PALLADIUM")), ("enig", ("ENIG", "IMMERSION GOLD")),
                ("hasl", ("HASL", "HOT-AIR", "HOT AIR")), ("hard_gold", ("HARD GOLD",)),
                ("iag", ("IMMERSION SILVER",)), ("isn", ("IMMERSION TIN",)), ("osp", ("OSP", "ORGANIC SOLDERABILITY")),
                ("snpb", ("TIN-LEAD", "TIN LEAD", "TIN/LEAD", "SNPB", "FUSED", "REFLOW")))


def finish_family(text):
    """-> the finish family `text` names (a key of FINISH_WORDS), or None when it names none."""
    up = (text or "").upper()
    return next((fam for fam, words in FINISH_WORDS if any(w in up for w in words)), None)


def finish_family_of(value):
    """-> the family of a `finish` option value ("hasl_snpb" and "hasl_pbfree" are both "hasl")."""
    return "hasl" if str(value).startswith("hasl") else value


# ---------------------------------------------------------------- the window's outputs and modes
def output_rules(chosen):
    """-> (the outputs to make, in OUTPUTS order, and the set the rules force on) for the ticked
    `chosen`: the zip needs the fab PDF, the Gerbers and the schematic, so it forces them on."""
    on = {str(o) for o in chosen if o in OUTPUTS}
    forced = set()
    for o, needs in OUTPUT_FORCED.items():
        if o in on:
            forced |= set(needs)
    return [o for o in OUTPUTS if o in on | forced], forced


def window_mode(toml_exists, can_draft, drafted=False):
    """The FabSpec window's state: "draft" (no drawing file yet and a draft can be made: only the
    Standard and preset page works), "drafted" (the draft was just made: everything works and the
    banner points at what is left to do) or "normal"."""
    if drafted:
        return "drafted"
    return "draft" if can_draft and not toml_exists else "normal"


def generate_blocked(s, chosen, mode):
    """Why Generate cannot run now ("" when it can): no draft yet, a Board Setup setting left unset,
    a contradiction in the spec, or no output ticked."""
    if mode == "draft":
        return "Create the draft first: there is no fabrication drawing yet."
    if s is not None and s.unset:
        return unset_message(s)
    if s is not None and s.conflicts:
        return "The specification contradicts itself; fix that first."
    if not output_rules(chosen)[0]:
        return "Tick at least one output."
    return ""


PDF_KINDS = (("Fab drawing", "{name}_FAB_DRAWING.pdf"), ("Assembly drawing", "{name}_ASSEMBLY.pdf"),
             ("Schematic", "{name}.pdf"))


def output_pdfs(pcb):
    """The PDFs Generate wrote for this board that exist now, as (label, path), in the order of the
    Open PDF menu: fab drawing, assembly drawing, schematic (names as `package.py` writes them)."""
    pcb = Path(pcb)
    folder = pcb.parent / "fabrication"
    found = [(label, folder / pattern.format(name=pcb.stem)) for label, pattern in PDF_KINDS]
    return [(label, path) for label, path in found if path.is_file()]
