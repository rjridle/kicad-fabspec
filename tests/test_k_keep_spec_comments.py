"""test_k_keep_spec_comments.py -- saving [spec] keeps the comments and layout of what did not change (issue #62)

Runs without KiCad.  `spec.write_spec` edits a changed value where it stands, deletes a removed key's
line, adds a new key after its table's last key, and writes nothing when nothing changed; when the
file is laid out in a way it cannot edit safely it rewrites the [spec] tables as before.  Also run on
copies (in a temporary folder) of the fixture drawing files that have a [spec]; the fixtures are never
written.

Usage:
  python3 -m unittest tests.test_k_keep_spec_comments      (from the plugin tree root, PYTHONPATH=.)
  tests/run.sh                                             (runs every test file by discovery)

Outputs:
  unittest's report; writes only in temporary folders.

Library: imported by tests/run.sh (unittest discovery)
"""
import copy
import difflib
import tempfile
import tomllib
import unittest
from pathlib import Path
from unittest import mock

from fabspec import spec

FIXTURES = Path(__file__).resolve().parent / "fixtures"

# Made up: own-line and trailing comments inside [spec], blank lines, an inline table, a
# 4-space-indented array of inline tables.
MADE_UP = '''# made-up drawing file
[drawing]
title = "Demo"   # trailing comment outside [spec]

[spec]
# preset chosen 2026-01-05
preset = "demo"
locked = ["finish", "mask"]   # keep these


# 2026-02-01: layer count changed
[spec.values]
finish = "enig"      # was hasl
mask = "green"
copper_oz = 1.0
note = "a # b"

[spec.custom]
extra = [
    { id = "a", text = "one" },
    { id = "b", text = "two" },
]
inline = { k = 1, z = 2 }

[other]
x = 1
'''


def diff(a, b):
    """The changed lines of a text pair, as ('-'|'+', line)."""
    return [(d[0], d[2:]) for d in difflib.ndiff(a.splitlines(), b.splitlines()) if d[0] in "+-"]


class Base(unittest.TestCase):
    def setUp(self):
        td = tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        self.tmp = Path(td.name)

    def path(self, text, crlf=False):
        p = self.tmp / "fab_drawing.toml"
        p.write_bytes((text.replace("\n", "\r\n") if crlf else text).encode("utf-8"))
        return p

    def save(self, p, mutate):
        """Read the file's [spec], apply `mutate` to it, write_spec it; -> (text before, text after)."""
        before = p.read_bytes().decode("utf-8")
        table = copy.deepcopy(tomllib.loads(before)["spec"])
        mutate(table)
        spec.write_spec(p, table)
        after = p.read_bytes().decode("utf-8")
        self.assertEqual(tomllib.loads(after)["spec"], table)
        return before, after


class InPlace(Base):
    def test_one_change_is_the_only_diff(self):
        """The issue's test: one change to a toml with own-line and trailing comments."""
        p = self.path(MADE_UP)
        before, after = self.save(p, lambda t: t["values"].__setitem__("finish", "hasl"))
        self.assertEqual(diff(before, after), [("-", 'finish = "enig"      # was hasl'),
                                               ("+", 'finish = "hasl"      # was hasl')])

    def test_each_kind_of_change_touches_only_its_lines(self):
        cases = {
            "string": (lambda t: t["values"].__setitem__("mask", "black"),
                       [("-", 'mask = "green"'), ("+", 'mask = "black"')]),
            "float to int is a change": (lambda t: t["values"].__setitem__("copper_oz", 1),
                                         [("-", "copper_oz = 1.0"), ("+", "copper_oz = 1")]),
            "list": (lambda t: t.__setitem__("locked", ["finish"]),
                     [("-", 'locked = ["finish", "mask"]   # keep these'), ("+", 'locked = ["finish"]   # keep these')]),
            "inline table": (lambda t: t["custom"]["inline"].__setitem__("k", 9),
                             [("-", "inline = { k = 1, z = 2 }"), ("+", "inline = { k = 9, z = 2 }")]),
            "text with a hash": (lambda t: t["values"].__setitem__("note", "c # d"),
                                 [("-", 'note = "a # b"'), ("+", 'note = "c # d"')]),
            "add a key": (lambda t: t["values"].__setitem__("new_key", 3), [("+", "new_key = 3")]),
            "remove a key (the comment above stays)": (lambda t: t["values"].pop("mask"),
                                                       [("-", 'mask = "green"')]),
            "remove the last key": (lambda t: t["values"].pop("note"), [("-", 'note = "a # b"')]),
            "remove and add in one table": (lambda t: (t["values"].pop("note"), t["values"].__setitem__("n", 1)),
                                            [("-", 'note = "a # b"'), ("+", "n = 1")]),
            "add a table": (lambda t: t.__setitem__("extra", {"a": 1}),
                            [("+", ""), ("+", "[spec.extra]"), ("+", "a = 1")]),
            "remove a table": (lambda t: t.pop("custom"),
                               [("-", "[spec.custom]"), ("-", "extra = ["),
                                ("-", '    { id = "a", text = "one" },'), ("-", '    { id = "b", text = "two" },'),
                                ("-", "]"), ("-", "inline = { k = 1, z = 2 }")]),
        }
        for crlf in (False, True):
            for name, (mutate, want) in cases.items():
                with self.subTest(name, crlf=crlf):
                    p = self.path(MADE_UP, crlf)
                    before, after = self.save(p, mutate)
                    got = diff(before, after)
                    self.assertEqual(sorted(got), sorted(want), got)
                    if crlf:
                        self.assertEqual(after.count("\n"), after.count("\r\n"), "a bare LF in a CRLF file")
                    self.assertEqual(tomllib.loads(after)["drawing"], tomllib.loads(MADE_UP)["drawing"])
                    self.assertEqual(tomllib.loads(after)["other"], {"x": 1})

    def test_array_of_inline_tables_is_rewritten_whole(self):
        p = self.path(MADE_UP)
        before, after = self.save(p, lambda t: t["custom"]["extra"][0].__setitem__("text", "ONE"))
        self.assertIn('  { id = "a", text = "ONE" },\n  { id = "b", text = "two" },\n]', after)
        self.assertEqual(before.splitlines()[:17], after.splitlines()[:17])        # everything above it
        self.assertEqual(before.splitlines()[-4:], after.splitlines()[-4:])        # and below it

    def test_trailing_comment_stays_on_a_changed_value(self):
        p = self.path(MADE_UP)
        _, after = self.save(p, lambda t: t["values"].__setitem__("finish", "hasl"))
        self.assertIn('finish = "hasl"      # was hasl', after)

    def test_no_change_writes_nothing(self):
        for name, text in (("made up", MADE_UP),
                           ("layout the writer would change", "[spec.values]\nb = 2\n\n\n\n[spec]\nx = 'a'\n")):
            for crlf in (False, True):
                with self.subTest(name, crlf=crlf):
                    p = self.path(text, crlf)
                    raw, m = p.read_bytes(), p.stat().st_mtime_ns
                    with mock.patch.object(spec, "_replace_text", side_effect=AssertionError("wrote")):
                        spec.write_spec(p, tomllib.loads(text)["spec"])
                    self.assertEqual(p.read_bytes(), raw)
                    self.assertEqual(p.stat().st_mtime_ns, m)
                    self.assertFalse(Path(str(p) + ".tmp").exists())

    def test_tuples_and_empty_parts_are_no_change(self):
        p = self.path(MADE_UP)
        table = tomllib.loads(MADE_UP)["spec"]
        table["locked"] = tuple(table["locked"])
        table["empty"], table["values"]["none"] = {}, []
        with mock.patch.object(spec, "_replace_text", side_effect=AssertionError("wrote")):
            spec.write_spec(p, table)

    def test_multi_line_string_value(self):
        text = '[spec]\nnote = """\nline [1]\n# not a comment\n"""   # tail\nb = 1\n'
        p = self.path(text)
        before, after = self.save(p, lambda t: t.__setitem__("b", 2))
        self.assertEqual(diff(before, after), [("-", "b = 1"), ("+", "b = 2")])
        p = self.path(text)
        before, after = self.save(p, lambda t: t.__setitem__("note", "x"))
        self.assertEqual(after, '[spec]\nnote = "x"   # tail\nb = 1\n')


class Fallback(Base):
    def test_unsafe_layouts_are_rewritten_with_the_right_data(self):
        cases = {
            "dotted key in [spec]": '[spec]\npreset = "a"\nvalues.finish = "enig"   # c\n',
            "no [spec] header of its own": '[spec.values]\nfinish = "enig"\n',
            "array of tables": '[spec]\npreset = "a"\n[[spec.rows]]\nx = 1\n',
        }
        for name, text in cases.items():
            with self.subTest(name):
                p = self.path(text)
                table = {**copy.deepcopy(tomllib.loads(text)["spec"]), "preset": "b"}
                self.assertIsNone(spec._edit_spec(text, table), "edited in place")
                spec.write_spec(p, table)
                self.assertEqual(tomllib.loads(p.read_text(encoding="utf-8"))["spec"], table)

    def test_a_file_that_does_not_parse_is_still_written(self):
        p = self.path("[spec]\npreset = \n")
        spec.write_spec(p, {"preset": "b"})
        self.assertEqual(tomllib.loads(p.read_text(encoding="utf-8"))["spec"], {"preset": "b"})

    def test_a_failed_read_back_falls_back(self):
        """If the edit would not read back as the new table, the tables are rewritten whole."""
        p = self.path(MADE_UP)
        with mock.patch.object(spec, "_value_end", lambda text, i: i):           # a broken span finder
            table = tomllib.loads(MADE_UP)["spec"]
            table["values"]["finish"] = "hasl"
            self.assertIsNone(spec._edit_spec(MADE_UP, table))
            spec.write_spec(p, table)
        self.assertEqual(tomllib.loads(p.read_text(encoding="utf-8"))["spec"], table)

    def test_absent_and_new_files(self):
        p = self.path("a = 1\n")
        spec.write_spec(p, {"preset": "p"})
        self.assertEqual(p.read_text(), 'a = 1\n\n[spec]\npreset = "p"\n')
        q = self.tmp / "new.toml"
        spec.write_spec(q, {"preset": "p"})
        self.assertEqual(q.read_text(), '[spec]\npreset = "p"\n')


class FixtureCopies(Base):
    def fixtures(self):
        out = [p for p in sorted(FIXTURES.rglob("*.toml")) if "spec" in tomllib.loads(p.read_text(encoding="utf-8"))]
        self.assertTrue(out, "no fixture drawing file with a [spec]")
        return out

    def copy(self, src):
        dst = self.tmp / src.name
        dst.write_bytes(src.read_bytes())
        return dst

    def test_fixtures_are_never_written(self):
        raw = {p: p.read_bytes() for p in self.fixtures()}
        for p in raw:
            self.copy(p)
        self.assertEqual(raw, {p: p.read_bytes() for p in raw})

    def test_no_change_is_byte_identical(self):
        for src in self.fixtures():
            with self.subTest(src.name):
                p = self.copy(src)
                with mock.patch.object(spec, "_replace_text", side_effect=AssertionError("wrote")):
                    spec.write_spec(p, tomllib.loads(src.read_text(encoding="utf-8"))["spec"])
                self.assertEqual(p.read_bytes(), src.read_bytes())

    def test_one_change_one_added_key_one_removed_key(self):
        for src in self.fixtures():
            text = src.read_text(encoding="utf-8")
            table = tomllib.loads(text)["spec"]
            key = next(k for k, v in table["values"].items() if isinstance(v, str))
            line = next(ln for ln in text.splitlines() if ln.startswith(f"{key} ="))
            for name, mutate, want in (
                ("change", lambda t: t["values"].__setitem__(key, "CHANGED"), [("-", line), ("+", f'{key} = "CHANGED"')]),
                ("add", lambda t: t["values"].__setitem__("added_key", 1), [("+", "added_key = 1")]),
                ("remove", lambda t: t["values"].pop(key), [("-", line)]),
            ):
                with self.subTest(f"{src.name} {name}"):
                    p = self.copy(src)
                    self.assertIsNotNone(spec._edit_spec(text, self._mutated(table, mutate)), "fell back to the rewrite")
                    before, after = self.save(p, mutate)
                    self.assertEqual(diff(before, after), want)

    @staticmethod
    def _mutated(table, mutate):
        t = copy.deepcopy(table)
        mutate(t)
        return t


if __name__ == "__main__":
    unittest.main()
