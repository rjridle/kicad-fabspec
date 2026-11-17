# .githooks/

Git hooks for this repo, enabled per clone with `git config core.hooksPath .githooks`.

The repo is hosted on GitHub, where export-controlled and restricted documents
must never go, even in a private repo. These hooks enforce that:

- `pre-commit` -- scans the staged version of every added or modified file.
- `pre-push` -- refuses a **direct push to `main`** (it changes only by a pull
  request, squash-merged on GitHub) and a branch name without a known prefix
  (`fix/` `feat/` `docs/` `chore/`; see `CONTRIBUTING.md`), then re-scans every
  file changed in the commits being pushed, so a commit made with `--no-verify`
  still can't reach GitHub. Tags and branch deletions pass. To test it, feed it
  a ref line instead of pushing:
  `echo "refs/heads/main $(git rev-parse HEAD) refs/heads/main $(git rev-parse HEAD)" | .githooks/pre-push origin url`
  exits 1; the same with `chore/x` exits 0.
- `export-control-scan.py` -- the scanner both call. `--tree` scans every file
  at `HEAD` (useful after changing the patterns); `--files PATH...` scans
  files on disk (use it on a release zip).

All three come from dotfiles' `.githooks/` (copied 2026-11-17). What the scanner
looks for is `PATTERNS` in the script; where it looks (text in full, PDF pages
where markings sit, Office XML, zip members) is its header. It **fails closed**
on a PDF it can't read. Images and CAD binaries can't be checked.

**When it blocks:** don't bypass it (`--no-verify`). Unstage the file. If the
document holds useful knowledge, capture only public findings from public
sources instead.

**False positive** (e.g. your own notes quoting a marking phrase): reword the
text so it describes the marking without reproducing it. Other documents in
this repo point to `PATTERNS` instead of listing the phrases. This directory is
the only one exempt from scanning, since it has to name them.
