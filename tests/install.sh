#!/bin/bash
# install.sh -- test tools/install.py on a throwaway tree
#
# Runs the installer against a throwaway Documents/AppData tree and a small fake plugin tree.
# Checks: the copy (and what it leaves out), only changed files rewritten,
# stale files it installed removed while a user's own file stays, the
# api.interpreter_path / api.enable_server settings with a backup, that a run killed
# while copying leaves the old install whole (no mix of old and new), --check exit
# codes, a bad kicad_common.json, that what package-exclude.txt lists stays out (and a
# missing list is an error), that this repo installs without its tests and tools and with
# the same files as the release zip, that a git checkout installs and zips only the files git
# tracks (any other folder, or git missing, failing or hanging: every file, quietly), and that
# the folder of the plugin's earlier identifier is removed only when provably ours. Never touches a real KiCad or Documents folder.
# Run it by hand or through tests/check.sh.
#
# Usage:
#   tests/install.sh
#   tests/install.sh -h | --help
#
# Outputs:
#   One "ok   <check>" or "FAIL <check>" line per check on stdout, with the failing command's
#   output indented under a FAIL. Exit status 0 when every check passes, 1 otherwise. Writes only
#   under a temporary directory, removed on exit.

case "${1:-}" in -h|--help) sed -n '2,/^$/s/^# \{0,1\}//p' "$0"; exit 0 ;; esac

set -uo pipefail

REPO="$(cd "$(dirname "$(readlink -f "${BASH_SOURCE[0]}")")/.." && pwd)"
T="$(mktemp -d)"
trap 'rm -rf "$T"' EXIT
fail=0
ok()  { echo "ok   $1"; }
bad() { echo "FAIL $1"; sed 's/^/     /' <<<"${out:-}"; fail=1; }
check() { if eval "$2"; then ok "$1"; else bad "$1 (exit ${rc:-?})"; fi; }   # check <name> <condition>

S="$T/src" P="$T/Documents/KiCad/10.0/plugins" C="$T/AppData/Roaming/kicad/10.0" B="$T/backup"
ID="com.example.fake"
D="$P/$ID"
INTERP='C:\Program Files\KiCad\10.0\bin\pythonw.exe'
mkdir -p "$S/icons" "$S/fabspec" "$S/tests" "$S/dist" "$S/bin" "$S/tools" "$S/.githooks" "$S/__pycache__" "$P" "$C"
echo "{\"identifier\": \"$ID\"}" > "$S/plugin.json"
echo "print('a')" > "$S/action_a.py"
echo "x = 1" > "$S/fabspec/core.py"
echo "x = 1" > "$S/fabspec/__pycache__.pyc"
cp "$REPO/package-exclude.txt" "$S/package-exclude.txt"; echo "skipme.txt" >> "$S/package-exclude.txt"
echo s > "$S/skipme.txt"; echo g > "$S/.git"; echo g > "$S/.gitignore"; echo b > "$S/bin/fab-x"; echo t > "$S/tools/install.py"
echo h > "$S/.githooks/pre-commit"; echo c > "$S/CLAUDE.md"
echo png > "$S/icons/a-24.png"; echo png > "$S/icons/icon-64.png"; echo dev > "$S/icons/make-icons.py"
echo dev > "$S/build-pcm.py"; echo meta > "$S/metadata.json"; echo t > "$S/tests/test_x.py"; echo z > "$S/dist/x.zip"; echo c > "$S/__pycache__/a.pyc"
run() { out="$(python3 "$REPO/tools/install.py" "$@" 2>&1)"; rc=$?; }
common() {  # common <interpreter or ""> <enable_server json> -- kicad_common.json with another setting kept
  python3 -c 'import json, sys
d = {"graphics": {"canvas_type": 1}, "api": {"enable_server": json.loads(sys.argv[3])}}
if sys.argv[2]: d["api"]["interpreter_path"] = sys.argv[2]
json.dump(d, open(sys.argv[1], "w"), indent=2)' "$C/kicad_common.json" "$1" "$2"
}
api() { python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["api"][sys.argv[2]])' "$C/kicad_common.json" "$1"; }

common 'C:\Program Files\KiCad\9.0\bin\pythonw.exe' false
cp "$C/kicad_common.json" "$T/common.orig"

run --check "$P" "$C" "$INTERP" "$B" "$S"
check "--check on a fresh machine: exit 1, says what, nothing created or changed" \
  '[ "$rc" -eq 1 ] && grep -q "would change" <<<"$out" && [ ! -e "$D" ] && [ ! -e "$B" ] && cmp -s "$C/kicad_common.json" "$T/common.orig"'

run "$P" "$C" "$INTERP" "$B" "$S"
check "install: exit 0 and says what it did" '[ "$rc" -eq 0 ] && grep -q "written" <<<"$out" && grep -q "kicad_common.json" <<<"$out"'
check "install: the plugin files are copied" '[ -f "$D/plugin.json" ] && [ -f "$D/action_a.py" ] && [ -f "$D/fabspec/core.py" ] && [ -f "$D/icons/a-24.png" ]'
check "install: what package-exclude.txt lists is left out (tests, dist, caches, .pyc, the dev tools, git files, bin, tools, the list itself, an extra entry)" \
  '[ ! -e "$D/tests" ] && [ ! -e "$D/dist" ] && [ ! -e "$D/__pycache__" ] && [ ! -e "$D/fabspec/__pycache__.pyc" ] && [ ! -e "$D/build-pcm.py" ] && [ ! -e "$D/metadata.json" ] && [ ! -e "$D/icons/make-icons.py" ] && [ ! -e "$D/icons/icon-64.png" ] && [ ! -e "$D/.git" ] && [ ! -e "$D/.gitignore" ] && [ ! -e "$D/.githooks" ] && [ ! -e "$D/bin" ] && [ ! -e "$D/tools" ] && [ ! -e "$D/CLAUDE.md" ] && [ ! -e "$D/package-exclude.txt" ] && [ ! -e "$D/skipme.txt" ]'
check "settings: interpreter_path set, server enabled, other settings kept" \
  '[ "$(api interpreter_path)" = "$INTERP" ] && [ "$(api enable_server)" = True ] && grep -q canvas_type "$C/kicad_common.json"'
check "settings: original kicad_common.json backed up" 'cmp -s "$B/kicad-10.0-kicad_common.json" "$T/common.orig"'

cp "$C/kicad_common.json" "$T/common.set"; rm -rf "$B"; touch -d '2001-01-01' "$D/action_a.py" "$D/plugin.json" "$C/kicad_common.json"
run "$P" "$C" "$INTERP" "$B" "$S"
check "second run: nothing to do, nothing rewritten or backed up" \
  '[ "$rc" -eq 0 ] && [ -z "$out" ] && [ ! -e "$B" ] && [ "$(date -r "$D/action_a.py" +%Y)" = 2001 ] && [ "$(date -r "$C/kicad_common.json" +%Y)" = 2001 ]'
run --check "$P" "$C" "$INTERP" "$B" "$S"
check "--check when in step: exit 0, silent" '[ "$rc" -eq 0 ] && [ -z "$out" ]'

# a run killed partway through copying (a SessionStart hook's timeout) must leave the old install
# whole, never a mix of old and new files; the next run finishes it and leaves no temporary file
killed_run() {  # killed_run <n> ARGS... -- install.py ARGS, dying with no cleanup as it copies the nth file
  out="$(python3 - "$REPO/tools/install.py" "$@" 2>&1 <<'PY'
import importlib.util, os, shutil, sys
spec = importlib.util.spec_from_file_location("fabspec_install", sys.argv[1])
mod = importlib.util.module_from_spec(spec); spec.loader.exec_module(mod)
n, real, seen = int(sys.argv[2]), shutil.copyfile, []
def copy(a, b):
    seen.append(a)
    if len(seen) == n:
        os._exit(9)
    return real(a, b)
mod.shutil.copyfile = copy
sys.exit(mod.main(sys.argv[3:]))
PY
)"; rc=$?; }
cp "$D/action_a.py" "$T/a.old"; cp "$D/fabspec/core.py" "$T/core.old"; cp "$D/.installed-files" "$T/list.old"
echo "print('k')" > "$S/action_a.py"; echo "x = 2" > "$S/fabspec/core.py"
killed_run 2 "$P" "$C" "$INTERP" "$B" "$S"
check "killed while copying the second of two changed files: both are still the old ones, the list too" \
  '[ "$rc" -eq 9 ] && cmp -s "$D/action_a.py" "$T/a.old" && cmp -s "$D/fabspec/core.py" "$T/core.old" && cmp -s "$D/.installed-files" "$T/list.old"'
run "$P" "$C" "$INTERP" "$B" "$S"
check "the next run installs both and leaves no temporary file" \
  '[ "$rc" -eq 0 ] && cmp -s "$D/action_a.py" "$S/action_a.py" && cmp -s "$D/fabspec/core.py" "$S/fabspec/core.py" && [ -z "$(find "$D" -name "*.dotfiles-tmp")" ]'

echo "print('b')" > "$S/action_a.py"; echo "y" > "$S/icons/new.png"
run "$P" "$C" "$INTERP" "$B" "$S"
check "a changed and a new file are written, an unchanged one is not" \
  '[ "$rc" -eq 0 ] && grep -q "2 file(s) written" <<<"$out" && grep -q "print(.b.)" "$D/action_a.py" && [ -f "$D/icons/new.png" ] && [ "$(date -r "$D/plugin.json" +%Y)" = 2001 ]'

echo mine > "$D/my-notes.txt"
rm -r "$S/icons/new.png" "$S/fabspec"
run --check "$P" "$C" "$INTERP" "$B" "$S"
check "--check with files to delete: exit 1, nothing deleted" '[ "$rc" -eq 1 ] && [ -f "$D/fabspec/core.py" ]'
run "$P" "$C" "$INTERP" "$B" "$S"
check "files it installed that left the tree are deleted, with their empty folder" \
  '[ "$rc" -eq 0 ] && [ ! -e "$D/icons/new.png" ] && [ ! -e "$D/fabspec" ] && grep -q "deleted" <<<"$out"'
check "a file the user put there is never touched" '[ "$(cat "$D/my-notes.txt")" = mine ]'

# a package folder that disappears between two installs (fabtools/ -> fabspec/): Python's __pycache__ is
# never in the list, so it goes with the last file; the folder goes if then empty, else the user's file stays
mkdir -p "$S/oldpkg" "$S/oldmix"; echo "x = 1" > "$S/oldpkg/m.py"; echo "x = 1" > "$S/oldmix/m.py"
run "$P" "$C" "$INTERP" "$B" "$S"
for f in oldpkg oldmix icons; do mkdir -p "$D/$f/__pycache__"; echo c > "$D/$f/__pycache__/m.pyc"; done
echo mine > "$D/oldmix/my-notes.txt"
rm -r "$S/oldpkg" "$S/oldmix"
run "$P" "$C" "$INTERP" "$B" "$S"
check "a folder that left the tree: its __pycache__ and the empty folder are deleted" '[ "$rc" -eq 0 ] && [ ! -e "$D/oldpkg" ]'
check "a folder that left the tree with a user's file in it: __pycache__ deleted, the file and folder stay" \
  '[ ! -e "$D/oldmix/__pycache__" ] && [ ! -e "$D/oldmix/m.py" ] && [ "$(cat "$D/oldmix/my-notes.txt")" = mine ]'
check "a folder still in the tree keeps its __pycache__" '[ -f "$D/icons/__pycache__/m.pyc" ]'
rm -r "$D/icons/__pycache__" "$D/oldmix"

# the five per-action entry points that action_fabspec.py replaced: an install made from the old tree
# lists them, so the next install deletes them and installs the new one
OLDACT="spec package draft drawing assembly"
for k in $OLDACT; do echo "print('$k')" > "$S/action_$k.py"; done
run "$P" "$C" "$INTERP" "$B" "$S"
echo mine > "$D/action_mine.py"
for k in $OLDACT; do rm "$S/action_$k.py"; done; echo "print('fabspec')" > "$S/action_fabspec.py"
run "$P" "$C" "$INTERP" "$B" "$S"
check "the old action_<kind>.py files are deleted on the next install, action_fabspec.py is installed" \
  '[ "$rc" -eq 0 ] && [ -f "$D/action_fabspec.py" ] && [ -f "$D/action_a.py" ] && [ -z "$(for k in $OLDACT; do ls "$D/action_$k.py" 2>/dev/null; done)" ] && grep -q "1 file(s) written, 5 deleted" <<<"$out"'
check "an action_*.py the user put there is never touched" '[ "$(cat "$D/action_mine.py")" = mine ]'
rm "$D/action_mine.py"

common 'C:\Program Files\KiCad\9.0\bin\pythonw.exe' true
run --check "$P" "$C" "$INTERP" "$B" "$S"
check "--check: only interpreter_path out of step -> exit 1 naming it" '[ "$rc" -eq 1 ] && grep -q interpreter_path <<<"$out" && ! grep -q enable_server <<<"$out"'
run "$P" "$C" "$INTERP" "$B" "$S"
check "interpreter_path corrected" '[ "$rc" -eq 0 ] && [ "$(api interpreter_path)" = "$INTERP" ]'

echo '{ not json' > "$C/kicad_common.json"
run "$P" "$C" "$INTERP" "$B" "$S"
check "unreadable kicad_common.json: exit 2, says so" '[ "$rc" -eq 2 ] && grep -q kicad_common.json <<<"$out"'
check "too few arguments: exit 2 and the usage line" \
  'out="$(python3 "$REPO/tools/install.py" "$P" "$C" "$INTERP" 2>&1)"; rc=$?; [ "$rc" -eq 2 ] && grep -q PLUGINS_DIR <<<"$out"'
common "$INTERP" true

# this repo itself (the default SOURCE_DIR): installs without its tests and tools, under its identifier
P2="$T/real/plugins"; mkdir -p "$P2"
RD="$P2/com.github.rjridle.kicad-fabspec"
run "$P2" "$C" "$INTERP" "$B"
check "this repo installs under its identifier" \
  '[ "$rc" -eq 0 ] && [ -f "$RD/plugin.json" ] && [ -f "$RD/ui.py" ] && [ -f "$RD/fabspec/assembly.py" ] && [ ! -e "$RD/fabtools" ]'
check "this repo: action_fabspec.py is the only action entry point, and the icons plugin.json names are there" \
  '[ "$(ls "$RD"/action_*.py | wc -l)" -eq 1 ] && [ -f "$RD/action_fabspec.py" ] && [ -f "$RD/icons/spec-light-24.png" ] && [ -f "$RD/icons/spec-dark-48.png" ] && [ ! -e "$RD/icons/package-light-24.png" ]'
check "this repo: git ignores none of its files but dist/ and caches (a .gitignore once hid requirements.txt and the icons)" \
  '[ -z "$(git -C "$REPO" ls-files --others --ignored --exclude-standard | grep -vE "(^|/)__pycache__/|\.pyc$|^dist/")" ]'
check "this repo: no tests, tools, bin, dist, git files, repo documents, package-exclude.txt, build-pcm.py or caches installed" \
  '[ -z "$(find "$RD" \( -name tests -o -name tools -o -name bin -o -name dist -o -name ".git*" -o -name CLAUDE.md -o -name CONTRIBUTING.md -o -name RELEASING.md -o -name package-exclude.txt -o -name build-pcm.py -o -name metadata.json -o -name __pycache__ -o -name "*.pyc" \) | head -1)" ]'

# the release zip and an install hold the same files (package-exclude.txt is read by both)
Z="$T/zip"
out="$(python3 "$REPO/build-pcm.py" -o "$Z" 2>&1)"; rc=$?
zipfiles() { python3 -I -c 'import sys, zipfile
z = zipfile.ZipFile(sys.argv[1])
print("\n".join(sorted(n[len("plugins/"):] for n in z.namelist() if n.startswith("plugins/"))))' "$Z"/*.zip; }
installed() { (cd "$RD" && find . -type f ! -name .installed-files | sed "s#^\./##" | LC_ALL=C sort); }
check "build-pcm.py builds the zip" '[ "$rc" -eq 0 ] && ls "$Z"/*.zip >/dev/null'
check "the zip and this repo's install list the same files" \
  '[ -n "$(zipfiles)" ] && [ "$(zipfiles)" = "$(installed)" ]'

# a git checkout installs and zips only the files git tracks; elsewhere (an unpacked zip, git missing or
# failing) every file counts, and nothing prompts, hangs or fails
G="$T/gsrc" PG="$T/gplugins"; GD="$PG/com.github.rjridle.kicad-fabspec"
mkdir -p "$G/tools" "$G/fabspec" "$G/icons" "$G/tests" "$PG"
cp "$REPO/build-pcm.py" "$G/"; cp "$REPO/tools/install.py" "$G/tools/"; cp "$REPO/metadata.json" "$REPO/plugin.json" "$REPO/package-exclude.txt" "$G/"
cp "$REPO/fabspec/__init__.py" "$G/fabspec/"; cp "$REPO/icons/icon-64.png" "$G/icons/"
echo "x = 1" > "$G/fabspec/core.py"; echo t > "$G/tests/t.py"; printf '.claude/\nvenv/\n' > "$G/.gitignore"
git -C "$G" init -q && git -C "$G" add -A
mkdir -p "$G/.claude" "$G/venv"; echo '{}' > "$G/.claude/settings.local.json"; echo v > "$G/venv/lib.py"; echo u > "$G/scratch.py"
gitless() {  # a copy of the checkout without .git, holding the same untracked and ignored files
  rm -rf "$1"; mkdir -p "$1"; (cd "$G" && tar -c --exclude=./.git .) | tar -x -C "$1"
}
list() { (cd "$1" && find . -type f ! -name .installed-files | sed "s#^\./##" | LC_ALL=C sort); }
out="$(GIT_DIR=/nonexistent python3 -c 'import sys; sys.path.insert(0, sys.argv[1]); import install; print("\n".join(install.tree_files(sys.argv[2])))' "$G/tools" "$G" 2>&1)"; rc=$?
check "tree_files in a checkout: tracked files only, with the caller's GIT_DIR ignored" \
  '[ "$rc" -eq 0 ] && grep -qx "fabspec/core.py" <<<"$out" && ! grep -qE "settings.local|venv|scratch|^tests/" <<<"$out"'

# the installed copy from an unpacked zip (no git) holds the stray files, as the live clone's did
gitless "$T/unpacked"
run "$PG" "$C" "$INTERP" "$B" "$T/unpacked"
check "not a git checkout: every file not left out is installed, quietly" \
  '[ "$rc" -eq 0 ] && [ -f "$GD/.claude/settings.local.json" ] && [ -f "$GD/scratch.py" ] && [ -f "$GD/venv/lib.py" ] && [ ! -e "$GD/tests" ] && ! grep -qiE "fatal|error|warn" <<<"$out"'
echo mine > "$GD/my-notes.txt"; mkdir -p "$GD/.claude"; echo mine > "$GD/.claude/mine.json"
run --check "$PG" "$C" "$INTERP" "$B" "$G"
check "the same files from the checkout: --check exit 1, 3 files to delete" '[ "$rc" -eq 1 ] && grep -q "3 to delete" <<<"$out" && [ -f "$GD/scratch.py" ]'
run "$PG" "$C" "$INTERP" "$B" "$G"
check "a file an earlier install made that is now untracked or ignored is deleted; a file of the user's stays" \
  '[ "$rc" -eq 0 ] && [ ! -e "$GD/scratch.py" ] && [ ! -e "$GD/.claude/settings.local.json" ] && [ ! -e "$GD/venv" ] && [ "$(cat "$GD/.claude/mine.json")" = mine ] && [ "$(cat "$GD/my-notes.txt")" = mine ]'
check "checkout install: only the tracked files, none untracked, ignored or left out" \
  '[ "$(list "$GD")" = "$(printf "my-notes.txt\n.claude/mine.json\nfabspec/__init__.py\nfabspec/core.py\nplugin.json\n" | LC_ALL=C sort)" ]'
run "$PG" "$C" "$INTERP" "$B" "$G"
check "checkout install, second run: nothing to do" '[ "$rc" -eq 0 ] && [ -z "$out" ]'
echo "x = 2" > "$G/fabspec/new_untracked.py"; rm "$G/fabspec/core.py"
run "$PG" "$C" "$INTERP" "$B" "$G"
check "an untracked new file is not installed; a tracked file deleted from disk is dropped" \
  '[ "$rc" -eq 0 ] && [ ! -e "$GD/fabspec/new_untracked.py" ] && [ ! -e "$GD/fabspec/core.py" ]'
git -C "$G" add fabspec/new_untracked.py
run "$PG" "$C" "$INTERP" "$B" "$G"
check "git add makes it part of the install" '[ "$rc" -eq 0 ] && [ -f "$GD/fabspec/new_untracked.py" ]'

# the zip: the same
ZG="$T/zipg"
out="$(python3 "$G/build-pcm.py" -o "$ZG" 2>&1)"; rc=$?
zipnames() { python3 -I -c 'import sys, zipfile; print("\n".join(zipfile.ZipFile(sys.argv[1]).namelist()))' "$ZG"/*.zip; }
check "zip from a checkout: no untracked or git-ignored file" \
  '[ "$rc" -eq 0 ] && grep -qx "plugins/fabspec/new_untracked.py" <<<"$(zipnames)" && ! grep -qE "settings.local|venv|scratch" <<<"$(zipnames)"'
rm -rf "$ZG"; out="$(python3 "$T/unpacked/build-pcm.py" -o "$ZG" 2>&1)"; rc=$?
check "zip from a copy that is not a checkout: builds, holds every file not left out" \
  '[ "$rc" -eq 0 ] && grep -qx "plugins/scratch.py" <<<"$(zipnames)"'

# git missing, git failing, a copy inside another repository: all fall back to every file
gitless "$G/inner"
PG2="$T/gplugins2"; GD2="$PG2/com.github.rjridle.kicad-fabspec"
PY="$(python3 -c "import sys; print(sys.executable)")"
out="$(PATH=/nonexistent "$PY" "$REPO/tools/install.py" "$PG2" "$C" "$INTERP" "$B" "$T/unpacked" 2>&1)"; rc=$?
check "git missing: exit 0, every file installed, no complaint" '[ "$rc" -eq 0 ] && [ -f "$GD2/scratch.py" ] && ! grep -qiE "fatal|error|warn" <<<"$out"'
rm -rf "$PG2"; mkdir -p "$T/fakebin"; printf '#!/bin/sh\nsleep 600\n' > "$T/fakebin/git"; chmod +x "$T/fakebin/git"
out="$(PATH="$T/fakebin:$PATH" timeout 60 "$PY" -c 'import sys; sys.path.insert(0, sys.argv[1]); import install; install.GIT_TIMEOUT = 1; sys.exit(install.main(sys.argv[2:]))' "$G/tools" "$PG2" "$C" "$INTERP" "$B" "$T/unpacked" 2>&1)"; rc=$?
check "git that hangs: gives up after the timeout, exit 0, every file installed" '[ "$rc" -eq 0 ] && [ -f "$GD2/scratch.py" ]'
rm -rf "$PG2"
run "$PG2" "$C" "$INTERP" "$B" "$G/inner"
check "a copy inside another git checkout: git would list none of it, so every file is installed" \
  '[ "$rc" -eq 0 ] && [ -f "$GD2/scratch.py" ] && [ -f "$GD2/fabspec/__init__.py" ]'
rm -rf "$G/inner"

# a source with no package-exclude.txt is refused (it would install everything), changing nothing
mkdir -p "$T/nolist/fabspec"; echo "{\"identifier\": \"$ID\"}" > "$T/nolist/plugin.json"; echo x > "$T/nolist/fabspec/a.py"
run "$T/p3" "$C" "$INTERP" "$B" "$T/nolist"
check "no package-exclude.txt in the source: exit 2, says so, nothing installed" \
  '[ "$rc" -eq 2 ] && grep -q package-exclude.txt <<<"$out" && [ ! -e "$T/p3" ]'

# the plugin's earlier identifier (kicad-fabtools): its folder goes when it is provably ours, never otherwise
OLD="com.github.rjridle.kicad-fabtools"
mkold() {  # mkold <with list: yes|no> -- an old install under $P2 (plugin.json, ui.py, fabtools/x.py)
  rm -rf "${P2:?}/${OLD:?}"; mkdir -p "$P2/$OLD/fabtools"
  echo '{}' > "$P2/$OLD/plugin.json"; echo a > "$P2/$OLD/ui.py"; echo b > "$P2/$OLD/fabtools/x.py"
  mkdir -p "$P2/$OLD/fabtools/__pycache__"; echo c > "$P2/$OLD/fabtools/__pycache__/x.cpython-311.pyc"
  [ "$1" = yes ] && echo '["plugin.json", "ui.py", "fabtools/x.py", "gone.py"]' > "$P2/$OLD/.installed-files"
  return 0
}
mkold yes
run --check "$P2" "$C" "$INTERP" "$B"
check "old identifier, ours: --check exit 1 and names it, nothing deleted" \
  '[ "$rc" -eq 1 ] && grep -q "old plugin $OLD would be removed" <<<"$out" && [ -f "$P2/$OLD/ui.py" ]'
run "$P2" "$C" "$INTERP" "$B"
check "old identifier, ours: its files, list and folders are deleted, the new one stays" \
  '[ "$rc" -eq 0 ] && [ ! -e "$P2/$OLD" ] && grep -q "old plugin $OLD" <<<"$out" && [ -f "$P2/com.github.rjridle.kicad-fabspec/plugin.json" ]'
run --check "$P2" "$C" "$INTERP" "$B"
check "old identifier gone: --check is silent, exit 0" '[ "$rc" -eq 0 ] && [ -z "$out" ]'
mkold yes; echo mine > "$P2/$OLD/fabtools/mine.txt"
run "$P2" "$C" "$INTERP" "$B"
check "old identifier, ours, with a file of the user's: only ours deleted, the user's file and its folder stay" \
  '[ "$rc" -eq 0 ] && [ "$(cat "$P2/$OLD/fabtools/mine.txt")" = mine ] && [ ! -e "$P2/$OLD/plugin.json" ] && [ ! -e "$P2/$OLD/ui.py" ] && [ ! -e "$P2/$OLD/fabtools/x.py" ] && [ ! -e "$P2/$OLD/.installed-files" ]'
mkold no
run "$P2" "$C" "$INTERP" "$B"
check "old identifier, not provably ours (no list): untouched, a line asks the user to delete it by hand" \
  '[ "$rc" -eq 0 ] && [ -f "$P2/$OLD/plugin.json" ] && [ -f "$P2/$OLD/ui.py" ] && [ -f "$P2/$OLD/fabtools/x.py" ] && grep -q "delete it by hand" <<<"$out"'
run --check "$P2" "$C" "$INTERP" "$B"
check "old identifier, not ours: --check exits 0 (nothing this script would change)" '[ "$rc" -eq 0 ]'
rm -rf "${P2:?}/${OLD:?}"; mkdir -p "$T/elsewhere"; ln -s "$T/elsewhere" "$P2/$OLD"; echo x > "$T/elsewhere/plugin.json"
echo '["plugin.json"]' > "$T/elsewhere/.installed-files"
run "$P2" "$C" "$INTERP" "$B"
check "old identifier, a link: never followed or removed" '[ -f "$T/elsewhere/plugin.json" ] && [ -L "$P2/$OLD" ]'
rm -f "$P2/$OLD"

exit "$fail"
