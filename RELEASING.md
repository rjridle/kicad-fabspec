# Releasing

A release is a version bump, a tag and a GitHub Release with the PCM zip attached, built locally.
CI runs only when the release tag is pushed (step 6). Release only when the user asks.

## Steps

1. Open a release issue (`chore`, in the milestone), then work in a worktree
   (`chore/<n>-release-X.Y.Z`) from an up-to-date `origin/main`, with every other issue in the
   milestone closed or moved.
2. Bump the version in `metadata.json` (`versions[0].version`) and `fabspec/__init__.py`. They
   must match; `build-pcm.py` refuses a mismatch. Bump it in `README.md` too: the status line and
   the zip name under "Install".
3. Run the gate: `tests/check.sh`. Then build: `python3 build-pcm.py`. It prints the zip's path,
   size and SHA-256.
4. Check the zip (below).
5. Merge the bump through a pull request (`CONTRIBUTING.md`), then `git pull` the live clone.
6. Tag and publish from `main`:

       git tag vX.Y.Z && git push origin vX.Y.Z

   Pushing the tag starts the release gate (`.github/workflows/release.yml`: `tests/check.sh` and
   `python3 build-pcm.py` on the tagged commit). Wait for it to pass
   (`gh run watch <id> --exit-status` in the background, `<id>` from `gh run list --limit 1`), and
   only then:

       gh release create vX.Y.Z dist/<identifier>-X.Y.Z.zip --title "vX.Y.Z" --notes-file <notes>

   The notes list the closed issues (`gh issue list --milestone vX.Y.Z --state closed`). The
   release's SHA-256 for the zip must equal what `build-pcm.py` printed.
7. Installed copies update when each machine's install script next runs `tools/install.py`
   from the live clone's `main`; the zip is for installs that don't have the clone.

## Checks on the zip

- It holds none of `bin/`, `tools/`, `.githooks/`, `.github/`, `CLAUDE.md`, `CONTRIBUTING.md`,
  `RELEASING.md` or `tests/` (`unzip -l`). `package-exclude.txt` is the one list of what stays out,
  shared by `build-pcm.py` and `tools/install.py`.
- It contains no machine path (a home folder or a drive mount), no `wsl`, and no project or board name
  (the FORBIDDEN-strings test covers the tree; grep the unzipped copy too).
- `export-control-scan --files dist/<zip>` is clean (the command is on PATH on the owner's machines).
- A scratch install from `tools/install.py` lists the same files as the zip.

## After a change that affects drawings

Regenerate the affected packages with the released `fab-package` on a board you have, and compare
with the last committed output: Gerbers and drills should differ only in dates (except the
comment and drawing layers and the job file), the schematic PDFs should be pixel-identical, and
the zip's README file list should keep its order. Board repos do this in their own worktrees; none
of it lives here.

## Rules

- Commits and releases happen only when the user asks.
- **CI runs only on a pushed release tag** (`.github/workflows/release.yml`). Never add a trigger for
  branches, pull requests, `main` or a schedule, and never run the workflow by hand: the user's choice,
  to keep the number of runs down.
- The plugin is MIT licensed (`LICENSE`). The contact is the issue tracker
  (`https://github.com/rjridle/kicad-fabspec/issues`) in `metadata.json` and `README.md`; the name is in
  `LICENSE`. No e-mail address appears in any file. Name nobody else in a document or drawing.
