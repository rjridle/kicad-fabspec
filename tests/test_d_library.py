"""test_d_library.py -- content tests for the built-in standards library in fabspec/library/

Checks the schema shape and unique ids, that every {v:} and {note:} placeholder resolves,
that every `when` uses only known option ids and values, that every option, choice, note
and preset carries a `cite`, that every option has `help`, every number and text option
`suggest`, every note a `title`, and every `elements` id is a drawing element.  Every
`requires` names a real option and value; every preset and fixture resolves
with no conflicts; every single-option change and every suggestion, from each preset,
still renders (with `requires` cascaded the way the GUI does).  The General PCB preset
names no standard.  The acceptance fixtures in tests/fixtures/d/ must render their
[expected] text exactly.

Usage:
  python3 -m unittest tests.test_d_library      (from the plugin tree root, PYTHONPATH=.)
  tests/run.sh                                  (runs every test file by discovery)

Outputs:
  unittest's report; reads the library and fixtures only, writes nothing.

Library: imported by tests/run.sh (unittest discovery)
"""
import ast
import inspect
import re
import tomllib
import unittest
from pathlib import Path

from fabspec import spec

TREE = Path(__file__).resolve().parent.parent
LIB = TREE / "fabspec" / "library"
FX = Path(__file__).resolve().parent / "fixtures" / "d"
PRESETS = ("nasa-gsfc-class3a-space", "ipc-6012-class3", "ipc-6012-class2", "general-pcb")
ELEMENTS_86 = ("outline_dims", "view_titles", "datums", "fcf", "drill_table", "hole_tags", "stackup",
               "ddt", "notes", "list_of_material", "sheet2")      # the drawing elements
CONFLICTS = hasattr(spec, "Conflict") and hasattr(spec, "change_value")
# every element drawn: all on sheet 1, the design data table on sheet 2
GROUPS = {**{e: {1} for e in ELEMENTS_86 if e not in ("ddt", "sheet2")}, "ddt": {2}}
PLACEHOLDER = re.compile(r"\{(v|note):([^{}]*)\}")
INLINE = "inline_when" in inspect.getsource(spec)


def load(p):
    with open(p, "rb") as fh:
        return tomllib.load(fh)


OPTIONS = load(LIB / "options.toml")["option"]
NOTES = load(LIB / "notes.toml")["note"]
OPT = {o["id"]: o for o in OPTIONS}
NOTE = {n["id"]: n for n in NOTES}


def values_of(opt):
    return [c["value"] for c in opt.get("choice", [])]


def check_value(tc, oid, v, where, alternatives=False):
    """`v` is a valid value of option `oid`; with `alternatives`, a list means any one of them
    (the list form of `requires`), and "custom" is valid where the option allows it."""
    tc.assertIn(oid, OPT, f"{where}: {oid!r} is not an option")
    o = OPT[oid]
    if alternatives and isinstance(v, list):
        tc.assertTrue(v, f"{where}: {oid} = [] can never be met")
        for x in v:
            check_value(tc, oid, x, where, alternatives=True)
        return
    if o["type"] == "choice":
        if alternatives and v == "custom":
            tc.assertIsNot(o.get("custom"), False, f"{where}: {oid} refuses custom")
            return
        tc.assertIn(v, values_of(o), f"{where}: {oid} = {v!r}")
    elif o["type"] == "bool":
        tc.assertIsInstance(v, bool, f"{where}: {oid}")
    elif o["type"] == "number":
        tc.assertTrue(isinstance(v, (int, float)) and not isinstance(v, bool), f"{where}: {oid}")
    else:
        tc.assertIsInstance(v, str, f"{where}: {oid}")


def check_expr(tc, expr, where):
    """Names are options; a literal compared with a choice option is one of its values."""
    tree = ast.parse(expr, mode="eval")
    spec.compile_when(expr, set(OPT), where)            # the engine's own node whitelist
    for n in ast.walk(tree):
        if isinstance(n, ast.Name) and n.id in OPT and OPT[n.id]["type"] == "bool":
            continue
        if not isinstance(n, ast.Compare):
            continue
        sides = [n.left] + list(n.comparators)
        names = [s.id for s in sides if isinstance(s, ast.Name)]
        lits = []
        for s in sides:
            if isinstance(s, ast.Constant):
                lits.append(s.value)
            elif isinstance(s, (ast.Tuple, ast.List)):
                lits += [e.value for e in s.elts]
        for name in names:
            o = OPT[name]
            for lit in lits:
                if o["type"] == "choice":
                    tc.assertIn(lit, values_of(o), f"{where}: {name} vs {lit!r}")
                elif o["type"] == "number":
                    tc.assertIsInstance(lit, (int, float), f"{where}: {name} vs {lit!r}")
                elif o["type"] == "text":
                    tc.assertIsInstance(lit, str, f"{where}: {name} vs {lit!r}")


def check_no_conflicts(tc, s, where):
    tc.assertEqual([f"{c.kind}: {c.message}" for c in getattr(s, "conflicts", [])], [], where)


def first_wanted(v):
    """The value a sweep sets to meet one `requires` entry: the first alternative not "custom"."""
    return next(x for x in v if x != "custom") if isinstance(v, list) else v


class TestOptions(unittest.TestCase):
    def test_shape_and_unique_ids(self):
        self.assertEqual(len(OPT), len(OPTIONS), "duplicate option id")
        for o in OPTIONS:
            w = f"option {o.get('id')!r}"
            self.assertRegex(o["id"], r"^[a-z0-9_]+$", w)
            for k in ("label", "tab", "type", "cite"):
                self.assertTrue(o.get(k), f"{w}: no {k}")
            self.assertIn(o["tab"], spec.TABS, w)
            self.assertIn(o["type"], spec.OPTION_TYPES, w)
            self.assertIn(o.get("custom", True), (True, False), w)
            if "default" in o:
                check_value(self, o["id"], o["default"], f"{w} default")
            if o["type"] == "choice":
                vals = values_of(o)
                self.assertTrue(vals, f"{w}: no choices")
                self.assertEqual(len(vals), len(set(vals)), f"{w}: duplicate choice value")
            else:
                self.assertNotIn("choice", o, w)

    def test_choices(self):
        for o in OPTIONS:
            for c in o.get("choice", []):
                w = f"option {o['id']!r} choice {c.get('value')!r}"
                self.assertIsInstance(c["value"], str, w)
                self.assertTrue(c.get("label"), f"{w}: no label")
                self.assertTrue(c.get("cite"), f"{w}: no cite")
                self.assertIsInstance(c.get("text"), str, f"{w}: text must be a string")
                self.assertIsNone(PLACEHOLDER.search(c["text"]), f"{w}: choice text is printed literally")
                for b in c.get("board", []):
                    self.assertIsInstance(b, (str, int, float), w)
                for k, v in (c.get("sets") or {}).items():
                    self.assertNotEqual(k, o["id"], w)
                    check_value(self, k, v, f"{w} sets")
                for k, v in (c.get("requires") or {}).items():
                    self.assertNotEqual(k, o["id"], w)
                    check_value(self, k, v, f"{w} requires", alternatives=True)
                for nid in c.get("notes_on", []) + c.get("notes_off", []):
                    self.assertIn(nid, NOTE, w)

    def test_help(self):
        for o in OPTIONS:
            self.assertIsInstance(o.get("help"), str, f"option {o['id']!r}: no help")
            self.assertGreater(len(o["help"].split()), 3, f"option {o['id']!r}: help too short")

    def test_suggest(self):
        """Every number and text option suggests values, each with a value of the option's type
        and a label; a choice or bool option has none."""
        for o in OPTIONS:
            w = f"option {o['id']!r}"
            if o["type"] not in ("number", "text"):
                self.assertNotIn("suggest", o, w)
                continue
            self.assertTrue(o.get("suggest"), f"{w}: no suggest")
            vals = []
            for e in o["suggest"]:
                self.assertIsInstance(e, dict, w)
                self.assertIn("value", e, f"{w}: suggest entry without a value")
                check_value(self, o["id"], e["value"], f"{w} suggest")
                self.assertTrue(isinstance(e.get("label"), str) and e["label"], f"{w}: {e} has no label")
                self.assertIsInstance(e.get("cite", ""), str, w)
                self.assertFalse(set(e) - {"value", "label", "cite"}, f"{w}: {e}")
                vals.append(e["value"])
            self.assertEqual(len(vals), len(set(vals)), f"{w}: duplicate suggestion")

    def test_board_values_map_to_one_choice(self):
        for o in OPTIONS:
            seen = {}
            for c in o.get("choice", []):
                for b in c.get("board", []):
                    key = " ".join(str(b).lower().split())
                    self.assertNotIn(key, seen, f"option {o['id']!r}: board value {b!r} twice")
                    seen[key] = c["value"]

    def test_hole_tolerances_default_to_003(self):
        # +/-.003 in is the tightest finished-hole tolerance common fabs offer (often as a
        # custom spec, with no plated/non-plated split); a tighter default draws a hold.
        for oid in ("pth_tol", "npth_tol"):
            self.assertEqual(OPT[oid].get("default"), ".003 [0.08]", oid)

    def test_the_dimension_units_choice_is_gone_and_the_data_note_always_says_mm_is_reference(self):
        self.assertNotIn("dim_units", OPT)
        self.assertNotIn("{v:dim_units}", NOTE["data"]["text"])
        self.assertTrue(NOTE["data"]["text"].endswith("METRIC DIMENSIONS [MM] ARE SHOWN FOR REFERENCE ONLY."))


class TestNotes(unittest.TestCase):
    def test_shape_and_unique_ids(self):
        self.assertEqual(len(NOTE), len(NOTES), "duplicate note id")
        for n in NOTES:
            w = f"note {n.get('id')!r}"
            for k in ("id", "title", "kind", "group", "text", "cite"):
                self.assertTrue(n.get(k), f"{w}: no {k}")
            self.assertIn(n["kind"], spec.NOTE_KINDS, w)
            self.assertIsInstance(n.get("order"), int, w)
            parent = n.get("parent", "")
            self.assertEqual(bool(parent), n["kind"] != "note", w)
            if parent:
                self.assertIn(parent, NOTE, w)

    def test_elements_are_drawing_elements(self):
        lib_el = {e["id"] for e in load(LIB / "elements.toml")["element"]}
        self.assertEqual(lib_el, set(ELEMENTS_86))
        for n in NOTES:
            els = n.get("elements", [])
            self.assertIsInstance(els, list, n["id"])
            self.assertEqual(len(els), len(set(els)), n["id"])
            for e in els:
                self.assertIn(e, ELEMENTS_86, f"note {n['id']!r}: element {e!r} is not a drawing element")

    def test_placeholders_resolve(self):
        for n in NOTES:
            for kind, ref in PLACEHOLDER.findall(n["text"]):
                self.assertIn(ref, OPT if kind == "v" else NOTE, f"note {n['id']!r}: {{{kind}:{ref}}}")

    def test_when_uses_known_ids_and_values(self):
        for n in NOTES:
            for key in ("when", "inline_when"):
                if n.get(key):
                    check_expr(self, n[key], f"note {n['id']!r} {key}")

    def test_library_loads(self):
        lib = spec.load_library(TREE, builtin=LIB)
        self.assertEqual(len(lib.notes), len(NOTES))


class TestPresets(unittest.TestCase):
    def setUp(self):
        self.lib = spec.load_library(TREE, builtin=LIB)

    def test_builtin_presets(self):
        files = sorted(p.stem for p in (LIB / "presets").glob("*.toml"))
        self.assertEqual(files, sorted(PRESETS))
        for pid in PRESETS:
            p = load(LIB / "presets" / f"{pid}.toml")
            w = f"preset {pid}"
            self.assertEqual(p["id"], pid, w)
            for k in ("name", "description", "cite"):
                self.assertTrue(p.get(k), f"{w}: no {k}")
            for k in p.get("required", []):
                self.assertIn(k, p["values"], f"{w}: required {k!r} has no value")
            for k, v in p["values"].items():
                check_value(self, k, v, w)
            for nid in p.get("notes_on", []) + p.get("notes_off", []):
                self.assertIn(nid, NOTE, w)

    @unittest.skipUnless(CONFLICTS, "spec.py has no conflicts yet (fab-e round 3 stage 1)")
    def test_presets_resolve_without_conflicts(self):
        for pid in PRESETS:
            s = spec.resolve(self.lib, {"preset": pid}, {}, strict=False, groups=GROUPS)
            check_no_conflicts(self, s, pid)
            self.assertEqual(s.warnings, [], pid)

    def test_general_preset_names_no_standard(self):
        s = spec.resolve(self.lib, {"preset": "general-pcb"}, {})
        text = spec.render_notes(s)
        self.assertNotRegex(text, r"[{}]")
        for word in ("IPC", "CLASS", "NASA", "GSFC", "ASME", "MIL-", "ASTM", "J-STD", "IAW"):
            self.assertNotIn(word, text)
        self.assertFalse(self.lib.presets["general-pcb"].get("required"))

    @unittest.skipUnless(CONFLICTS, "spec.py has no change_value yet (fab-e round 3 stage 1)")
    def test_every_single_change_renders(self):
        """Each preset, with each choice of each option, each bool flipped and each suggested
        value, resolves strictly (no conflicts) with no warnings and renders with every
        placeholder resolved.  The choice's own `requires` are set first, then the value; other
        options follow by `change_value`, as in the GUI.  A change the GUI does not offer is
        skipped, but at most a few per preset."""
        for pid in PRESETS:
            base = {"preset": pid, "overrides": list(self.lib.presets[pid].get("required", []))}
            cases = []
            for o in OPTIONS:
                if o["type"] == "choice":
                    cases += [(o["id"], v) for v in values_of(o)]
                elif o["type"] == "bool":
                    cases += [(o["id"], True), (o["id"], False)]
                else:
                    cases += [(o["id"], e["value"]) for e in o["suggest"]]
            skipped = []
            for key, v in cases:
                w = f"{pid} {key} = {v!r}"
                t = base
                try:
                    if OPT[key]["type"] == "choice":
                        for k, want in (spec.Library.choice(OPT[key], v).get("requires") or {}).items():
                            t, _ = spec.change_value(self.lib, t, {}, k, first_wanted(want))
                    t, _ = spec.change_value(self.lib, t, {}, key, v)
                except spec.NotOffered as e:
                    skipped.append(f"{w}: {e}")
                    continue
                s = spec.resolve(self.lib, t, {})
                self.assertEqual(s.warnings, [], w)
                self.assertEqual(s.values[key], v, w)
                text = spec.render_notes(s)
                self.assertNotRegex(text, r"\{(v|note):", w)
                self.assertNotIn("  ", text, w)
                self.assertNotIn("..", text.replace("...", ""), w)
            self.assertLessEqual(len(skipped), 3, "\n".join(skipped))


class TestFixtures(unittest.TestCase):
    def setUp(self):
        self.lib = spec.load_library(TREE, builtin=LIB)

    def render(self, name):
        d = load(FX / f"{name}_spec.toml")
        t = d["spec"]
        for k, v in t.get("values", {}).items():
            check_value(self, k, v, name)
        for nid, text in t.get("notes", {}).get("edits", {}).items():
            self.assertIn(nid, NOTE, name)
            for kind, ref in PLACEHOLDER.findall(text):
                self.assertIn(ref, OPT if kind == "v" else NOTE, name)
        self.assertFalse(t.get("notes", {}).get("custom"), f"{name}: no custom notes")
        s = spec.resolve(self.lib, t, {})
        self.assertEqual(s.warnings, [], name)
        if CONFLICTS:
            check_no_conflicts(self, spec.resolve(self.lib, t, {}, strict=False, groups=GROUPS), name)
        return spec.render_notes(s), d["expected"]["text"]

    def test_sph(self):
        got, want = self.render("sph")
        self.assertEqual(got.splitlines(), want.splitlines())
        self.assertEqual(got, want)

    @unittest.skipUnless(INLINE, "spec.py lacks `inline_when` (report-D proposal a)")
    def test_sq(self):
        got, want = self.render("sq")
        self.assertEqual(got.splitlines(), want.splitlines())
        self.assertEqual(got, want)


class TestCleanTree(unittest.TestCase):
    def test_no_private_paths_or_names(self):
        bad = re.compile(r"/home/|\bwsl\b|dotfiles|trailblazer|opa928", re.I)
        for p in sorted(LIB.rglob("*.toml")) + sorted(FX.glob("*.toml")):
            self.assertIsNone(bad.search(p.read_text(encoding="utf-8")), str(p))


if __name__ == "__main__":
    unittest.main()
