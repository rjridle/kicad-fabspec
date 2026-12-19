# CLAUDE.md -- kicad-fabspec

Rules for any Claude Code session in this repo. The user's global `CLAUDE.md` applies too.
FabSpec is a KiCad 10 plugin (fab drawing and fab package). What it does is in `README.md`; the
issue, branch and merge flow is in `CONTRIBUTING.md`; how to cut a release is in `RELEASING.md`.

## Rules

- **The live clone stays on `main`.** Never edit, commit or switch branches in it. Work in a worktree
  under `../kicad-fabspec-wt/<branch>` made from `origin/main`.
- **`tools/install.py` runs unattended on every machine at the start of every session** (the machine's
  install script calls it from the live clone's `main`). It must never hang, prompt, wait for input or
  fail loudly on a machine without KiCad. Any change to it needs `tests/install.sh` to pass.
- **Never `--no-verify`.** The git hooks are the global ones: set no `core.hooksPath` in a clone, since
  it replaces them. If a hook blocks a file, stop and tell the user; don't work around it.
- **No restricted documents, or anything derived from one**, in a file, commit, issue or pull
  request. The global hooks scan every commit and push for the markings.
- **No project or board names in files that ship in the plugin** (the zip, and the installed copy).
  The FORBIDDEN-strings test enforces this.
- **Flow:** an issue, then `fix/<n>-slug`, `feat/<n>-slug`, `docs/<n>-slug` or `chore/<n>-slug`, then
  a pull request titled `<type>(<area>): <what changed>` (the type is the branch prefix) with `Closes #n`,
  then a squash merge. The gate is `tests/check.sh` and
  `python3 build-pcm.py`. Workers open the pull request; the master session merges it, except when
  it carries `needs-hands-on`: those wait for the user. Details: `CONTRIBUTING.md`.
- **CI runs only on a pushed release tag** (`.github/workflows/release.yml`). Never add a trigger for
  branches, pull requests, `main` or a schedule, and never run the workflow by hand: the user's choice,
  to keep the number of runs down.
- **KiCad placement is the user's.** Render, check and report; don't iterate graphic positions by
  eye. Tests never synthesize key or mouse events on the user's desktop: stub popups.
- **Line endings:** text files are stored LF (`.gitattributes`). Check a commit with
  `git ls-files --eol`. Never touch the bytes of `tests/fixtures/`.
- No board details in any document; board reviews and screenshots stay out of this repo.
