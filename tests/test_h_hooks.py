"""test_h_hooks.py -- tests of .githooks/pre-push's branch rules, fed ref lines on stdin

pre-push refuses a direct push to main and a branch without a known prefix; tags and
deletions pass. Nothing is pushed: the hook gets git's ref lines on its standard input
(local ref, local sha, remote ref, remote sha), with HEAD as the sha on both sides so that
there is nothing new for its restricted-document scan to read. Skipped outside a git checkout.

Usage:
  python3 -m unittest tests.test_h_hooks      (from the repo root, PYTHONPATH=.)
  tests/run.sh                        (runs every test file by discovery)

Outputs:
  unittest's report; nothing is written.

Library: imported by tests/run.sh (unittest discovery)
"""
import shutil
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
HOOK = ROOT / ".githooks" / "pre-push"
ZERO = "0" * 40


def head():
    r = subprocess.run(["git", "-C", str(ROOT), "rev-parse", "HEAD"], capture_output=True, text=True)
    return r.stdout.strip() if r.returncode == 0 else ""


SHA = head() if HOOK.is_file() and shutil.which("git") else ""


@unittest.skipUnless(SHA and shutil.which("sh") and shutil.which("python3"),
                     ".githooks/pre-push or a git checkout is not here (a release zip has no hooks)")
class TestPrePush(unittest.TestCase):
    def push(self, local, remote, local_sha=SHA, remote_sha=SHA):
        line = f"{local} {local_sha} {remote} {remote_sha}\n"
        return subprocess.run(["sh", str(HOOK), "origin", "url"], input=line, capture_output=True, text=True)

    def test_a_direct_push_to_main_is_refused(self):
        r = self.push("refs/heads/main", "refs/heads/main")
        self.assertEqual(r.returncode, 1)
        self.assertIn("main", r.stderr)

    def test_another_branch_pushed_to_main_is_refused(self):
        self.assertEqual(self.push("refs/heads/chore/x", "refs/heads/main").returncode, 1)

    def test_branches_with_the_four_prefixes_pass(self):
        for prefix in ("fix", "feat", "docs", "chore"):
            with self.subTest(prefix):
                self.assertEqual(self.push(f"refs/heads/{prefix}/5-x", f"refs/heads/{prefix}/5-x").returncode, 0)

    def test_a_branch_without_a_known_prefix_is_refused(self):
        r = self.push("refs/heads/wip", "refs/heads/wip")
        self.assertEqual(r.returncode, 1)
        self.assertIn("prefix", r.stderr)

    def test_tags_and_deletions_pass(self):
        self.assertEqual(self.push("refs/tags/v0.2.0", "refs/tags/v0.2.0").returncode, 0)
        self.assertEqual(self.push("(delete)", "refs/heads/main", local_sha=ZERO).returncode, 0)
        self.assertEqual(self.push("(delete)", "refs/heads/old", local_sha=ZERO).returncode, 0)


if __name__ == "__main__":
    unittest.main()
