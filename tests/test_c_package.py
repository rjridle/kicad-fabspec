"""test_c_package.py -- tests for the plugin's packaging: plugin.json, metadata.json and build-pcm.py

Tests for the plugin's packaging (WP-C): plugin.json, metadata.json and build-pcm.py

Schema validation (tests/manifest_schema.py) needs KiCad's schema files (api.v1 and pcm.v2);
either missing skips that test. Everything else needs only the standard library.

Usage:
  python3 -m unittest tests.test_c_package      (from the plugin tree root, PYTHONPATH=.)
  tests/run.sh                        (runs every test file by discovery)

Outputs:
  unittest's report; scratch files only in temporary directories, removed afterwards.

Library: imported by tests/run.sh (unittest discovery)
"""
import importlib.util
import json
import re
import tempfile
import unittest
import zipfile
from pathlib import Path

import fabspec
from tests.manifest_schema import validate

ROOT = Path(__file__).resolve().parent.parent

# Strings that must never appear in anything shipped: machine paths, repo and project names.
FORBIDDEN = [r"/home/", r"\\\\wsl", r"dotfiles", r"trailblazer", r"opa928", r"/mnt/[a-z]/"]


def schema_dirs():
    """KiCad's schema folders, newest version first: every drive's `Program Files/KiCad/<version>`
    (/mnt/<drive>/ under WSL, `C:/` under Windows Python), the way dotfiles' install.sh finds the
    newest KiCad.  A drive that can't be read (OSError) has no KiCad."""
    found = []
    try:
        mounts = list(Path("/mnt").glob("*/Program Files"))
    except OSError:
        mounts = []
    for pf in [*mounts, *(Path(f"{d}:/Program Files") for d in "CDEF")]:
        try:
            for v in (pf / "KiCad").iterdir():
                if re.fullmatch(r"\d+(\.\d+)*", v.name) and (v / "share/kicad/schemas").is_dir():
                    found.append((tuple(int(x) for x in v.name.split(".")), v / "share/kicad/schemas"))
        except OSError:
            continue
    return [d for _, d in sorted(found, key=lambda t: t[0], reverse=True)]


def load(name):
    return json.loads((ROOT / name).read_text(encoding="utf-8"))


def build_module():
    spec = importlib.util.spec_from_file_location("build_pcm", ROOT / "build-pcm.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def schema(name):
    for d in schema_dirs():
        try:
            return json.loads((d / name).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
    return None


class SchemaFinder(unittest.TestCase):
    def test_an_unreadable_drive_is_not_found(self):
        real = Path.iterdir

        def boom(self):
            raise OSError("I/O error")
        Path.iterdir = boom
        try:
            self.assertEqual(schema_dirs(), [])
            self.assertIsNone(schema("api.v1.schema.json"))
        finally:
            Path.iterdir = real


class SchemaValidator(unittest.TestCase):
    SCHEMA = {"definitions": {"id": {"type": "string", "pattern": "^[a-z.]+$"}},
              "type": "object", "required": ["id", "kind"], "additionalProperties": False,
              "properties": {"id": {"$ref": "#/definitions/id"}, "kind": {"enum": ["a", "b"]}}}

    def test_a_valid_document_passes(self):
        validate({"id": "a.b", "kind": "a"}, self.SCHEMA)

    def test_a_missing_required_field_is_caught(self):
        with self.assertRaisesRegex(ValueError, "missing required 'kind'"):
            validate({"id": "a.b"}, self.SCHEMA)

    def test_a_pattern_mismatch_is_caught(self):
        with self.assertRaisesRegex(ValueError, "doesn't match"):
            validate({"id": "A B", "kind": "a"}, self.SCHEMA)

    def test_a_bad_enum_value_is_caught(self):
        with self.assertRaisesRegex(ValueError, "not one of"):
            validate({"id": "a.b", "kind": "c"}, self.SCHEMA)

    def test_an_unknown_schema_keyword_is_refused(self):
        with self.assertRaisesRegex(ValueError, "not supported"):
            validate({"id": "a.b"}, {"type": "object", "oneOf": []})


class Manifests(unittest.TestCase):
    def test_plugin_json_matches_the_api_schema(self):
        sch = schema("api.v1.schema.json")
        if sch is None:
            self.skipTest("KiCad's api.v1.schema.json not found")
        validate(load("plugin.json"), sch)

    def test_metadata_json_matches_the_pcm_schema(self):
        sch = schema("pcm.v2.schema.json")
        if sch is None:
            self.skipTest("KiCad's pcm.v2.schema.json not found")
        validate(load("metadata.json"), sch)

    def test_plugin_json_points_at_files_that_exist(self):
        plugin = load("plugin.json")
        self.assertEqual(plugin["runtime"]["type"], "python")
        self.assertTrue((ROOT / plugin["runtime"].get("requirements", "requirements.txt")).is_file())
        kinds = set()
        for action in plugin["actions"]:
            self.assertTrue((ROOT / action["entrypoint"]).is_file(), action["entrypoint"])
            for key in ("icons-light", "icons-dark"):
                for icon in action.get(key, []):
                    self.assertTrue((ROOT / icon).is_file(), icon)
            kinds.add(action["identifier"])
        self.assertEqual(len(kinds), len(plugin["actions"]), "duplicate action identifiers")

    def test_plugin_json_has_the_one_fabspec_action_with_a_button(self):
        actions = load("plugin.json")["actions"]
        self.assertEqual(len(actions), 1)
        a = actions[0]
        self.assertEqual((a["identifier"], a["entrypoint"], a["show-button"], a["scopes"]),
                         ("fabspec", "action_fabspec.py", True, ["pcb"]))
        self.assertTrue(a["name"].startswith("FabSpec"))
        used = set(a["icons-light"]) | set(a["icons-dark"])
        shipped = {f"icons/{p.name}" for p in (ROOT / "icons").glob("*.png")} - {"icons/icon-64.png"}
        self.assertEqual(used, shipped, "every icon is used by the action, and every used one ships")

    def test_identifier_and_version_agree(self):
        self.assertEqual(load("metadata.json")["identifier"], load("plugin.json")["identifier"])
        self.assertEqual(load("metadata.json")["versions"][0]["version"], fabspec.__version__)

    def test_requirements_are_pinned(self):
        lines = [x.strip() for x in (ROOT / "requirements.txt").read_text(encoding="utf-8").splitlines()
                 if x.strip() and not x.startswith("#")]
        self.assertTrue(lines)
        for line in lines:
            self.assertRegex(line, r"^[A-Za-z0-9_.-]+==[0-9][0-9A-Za-z.]*$")


class Zip(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory(prefix="fabspec-c-pcm-")
        cls.mod = build_module()
        cls.zpath = cls.mod.build(cls.tmp.name)
        with zipfile.ZipFile(cls.zpath) as z:
            cls.names = z.namelist()
            cls.data = {n: z.read(n) for n in cls.names}

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_name_and_layout(self):
        meta = load("metadata.json")
        self.assertEqual(self.zpath.name, f"{meta['identifier']}-{fabspec.__version__}.zip")
        self.assertIn("metadata.json", self.names)
        self.assertIn("resources/icon.png", self.names)
        for n in self.names:
            self.assertTrue(n in ("metadata.json", "resources/icon.png") or n.startswith("plugins/"), n)

    def test_the_plugin_files_are_there_and_the_development_files_are_not(self):
        for need in ("plugins/plugin.json", "plugins/ui.py", "plugins/requirements.txt",
                     "plugins/LICENSE", "plugins/README.md", "plugins/fabspec/__init__.py",
                     "plugins/fabspec/assembly.py", "plugins/fabspec/fonts/DejaVuSans.ttf",
                     "plugins/icons/spec-light-24.png", "plugins/action_fabspec.py"):
            self.assertIn(need, self.names)
        for n in self.names:
            self.assertNotRegex(n, r"(^|/)(tests|dist|__pycache__)(/|$)")
            self.assertFalse(n.endswith((".pyc", "build-pcm.py", "make-icons.py", "icon-64.png")), n)
        old = [n for n in self.names if re.search(r"plugins/action_(spec|package|draft|drawing|assembly)\.py$", n)]
        self.assertEqual(old, [], "the five per-action entry points are gone")
        self.assertEqual([n for n in self.names if re.search(r"plugins/action_[^/]*\.py$", n)],
                         ["plugins/action_fabspec.py"])
        self.assertEqual([n for n in self.names if n.endswith("metadata.json")], ["metadata.json"],
                         "only the root metadata.json belongs in the zip")

    def test_the_repos_own_files_are_not_in_the_zip(self):
        """What package-exclude.txt lists stays out, as folders and as files (a worktree has a .git *file*)."""
        for n in self.names:
            self.assertNotRegex(n, r"^plugins/(bin|tools|tests|dist|\.githooks|\.github)(/|$)", n)
            self.assertNotRegex(n, r"(^|/)(\.git|\.gitignore|\.gitattributes|CLAUDE\.md|CONTRIBUTING\.md|RELEASING\.md"
                                   r"|package-exclude\.txt|build-pcm\.py)$", n)

    def test_install_size_is_added_to_the_zips_copy_only(self):
        inside = json.loads(self.data["metadata.json"])
        self.assertGreater(inside["versions"][0]["install_size"], 100_000)
        self.assertNotIn("install_size", load("metadata.json")["versions"][0])
        for key in ("download_url", "download_sha256", "download_size"):
            self.assertNotIn(key, inside["versions"][0], "those belong to repository entries")

    def test_install_size_is_the_unpacked_size(self):
        inside = json.loads(self.data["metadata.json"])["versions"][0]["install_size"]
        unpacked = sum(len(d) for n, d in self.data.items() if n.startswith("plugins/")) \
            + len(self.data["resources/icon.png"])
        self.assertEqual(inside, unpacked)

    def test_the_build_is_deterministic(self):
        with tempfile.TemporaryDirectory(prefix="fabspec-c-pcm2-") as other:
            again = self.mod.build(other)
            self.assertEqual(again.read_bytes(), self.zpath.read_bytes())

    def test_nothing_machine_or_project_specific_ships(self):
        for name, data in self.data.items():
            if name.endswith((".png", ".ttf")):
                continue
            text = data.decode("utf-8", "replace")
            for pat in FORBIDDEN:
                m = re.search(pat, text, re.IGNORECASE)
                self.assertIsNone(m, f"{name}: {pat!r} at ...{text[max(0, m.start() - 30):m.end() + 30] if m else ''}...")

    def test_mismatched_version_refuses_to_build(self):
        with tempfile.TemporaryDirectory(prefix="fabspec-c-pcm3-") as d:
            root = Path(d)
            (root / "fabspec").mkdir()
            (root / "icons").mkdir()
            (root / "icons" / "icon-64.png").write_bytes(b"x")
            (root / "fabspec" / "__init__.py").write_text('__version__ = "9.9.9"\n', encoding="utf-8")
            (root / "plugin.json").write_text(json.dumps({"identifier": "com.example.x"}), encoding="utf-8")
            (root / "metadata.json").write_text(json.dumps(
                {"identifier": "com.example.x", "versions": [{"version": "1.0.0"}]}), encoding="utf-8")
            with self.assertRaisesRegex(SystemExit, "9.9.9"):
                self.mod.build(Path(d) / "out", root)


if __name__ == "__main__":
    unittest.main()
