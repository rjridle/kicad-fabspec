#!/usr/bin/env python3
"""install.py -- keep a Windows KiCad's FabSpec plugin in step with this repo

PLUGINS_DIR is KiCad's plugins folder as seen from WSL (<Documents>/KiCad/10.0/plugins),
CONFIG_DIR one KiCad version's config folder (.../AppData/Roaming/kicad/10.0),
INTERPRETER the Windows path of KiCad's pythonw.exe (wslpath -w), BACKUP_DIR where
the original kicad_common.json goes before a change, SOURCE_DIR the plugin tree
(default: the repo root, the folder above this script). dotfiles' install.sh runs it for the
newest installed KiCad (kicad_plugin), so every machine has the same plugin.

What it changes, and nothing else:
- PLUGINS_DIR/<identifier>/ (the identifier is the one in the tree's plugin.json)
  gets a copy of the tree, minus what SOURCE_DIR/package-exclude.txt lists (tests, tools,
  caches, git files, the repo's working documents and the packaging scripts; build-pcm.py reads the same
  file, so the zip and this copy hold the same files). When SOURCE_DIR is a git checkout only the
  files git tracks are copied (an untracked or git-ignored file, such as a local settings file or a
  virtual environment, is not); when it is not one, or git is missing or fails, every file in it
  counts, since an unpacked zip has no git to ask. Only files that differ
  are written: all of them to temporary files first, then each renamed into place, so a run
  killed while copying leaves the old install whole, not a mix. Files it installed
  earlier that are no longer in the tree are deleted (the list is kept in
  .installed-files in that folder); files it did not install are never touched.
- PLUGINS_DIR/<an earlier identifier>/ (RETIRED below: com.github.rjridle.kicad-fabtools, the
  plugin's name before FabSpec) is removed when it is provably ours: it has an
  .installed-files list naming plugin.json. The files on that list are deleted, then the list
  and the folders that became empty; a file the user put there stays (and so does its folder).
  A folder with no such list is never touched; a line on stderr asks the user to delete it.
- kicad_common.json gets api.interpreter_path = INTERPRETER and
  api.enable_server = true (KiCad's IPC API server, which plugins need). Other
  settings are left exactly as they are.

kicad_common.json is rewritten only when something changes, after a copy to
BACKUP_DIR. KiCad reads it at start and writes its own copy back on exit, so a
running KiCad sees the change after a restart (and the next run repeats it if
KiCad overwrote it).

Usage:
  install.py [--check] PLUGINS_DIR CONFIG_DIR INTERPRETER BACKUP_DIR [SOURCE_DIR]
  install.py -h | --help

Outputs:
  The plugin copy in PLUGINS_DIR/<identifier>/ and kicad_common.json, as above; the original
  kicad_common.json in BACKUP_DIR before a change. --check changes nothing and exits 1 if anything would change.
  Exit status 2: bad arguments, a missing tree or package-exclude.txt, or an unreadable kicad_common.json.
  A bad-arguments call prints the Usage: lines on stderr.

Helper of: dotfiles' install.sh (kicad_plugin()), and build-pcm.py (tree_files()); tested by tests/install.sh
"""
import fnmatch
import json
import os
import shutil
import subprocess
import sys

MANIFEST = ".installed-files"
RETIRED = ["com.github.rjridle.kicad-fabtools"]    # identifiers this plugin had before; newest last
EXCLUDE_FILE = "package-exclude.txt"
GIT_TIMEOUT = 30    # seconds git may take to list the tracked files before the whole folder is used instead


def read_excludes(src):
    """-> (name patterns, path patterns) from SRC/package-exclude.txt (its format is in that file).
    OSError if it can't be read."""
    names, paths = [], []
    with open(os.path.join(src, EXCLUDE_FILE), encoding="utf-8") as f:
        for line in f:
            pat = line.split("#", 1)[0].strip()
            if pat:
                (paths if "/" in pat else names).append(pat.rstrip("/"))
    return names, paths


def excluded(rel, names, paths):
    """Whether the file or folder at relative path `rel` (with /) is left out."""
    parts = rel.split("/")
    if any(fnmatch.fnmatchcase(p, n) for p in parts for n in names):
        return True
    return any(fnmatch.fnmatchcase("/".join(parts[:i]), pat) for i in range(1, len(parts) + 1) for pat in paths)


def tracked_files(src):
    """-> the set of files (relative, with /) git tracks in `src`, or None when git can't say: git is
    missing, fails or takes over GIT_TIMEOUT seconds, or `src` is not the top folder of a git checkout
    (a PCM-unpacked copy, or a copy that sits inside some other repository, where git would list
    nothing of it). Never prompts, never reads stdin, ignores GIT_* variables of the caller (a git
    hook exports GIT_DIR), and changes nothing."""
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env.update(GIT_TERMINAL_PROMPT="0", GIT_OPTIONAL_LOCKS="0")

    def git(*args):
        done = subprocess.run(["git", "-C", src, *args], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                              stderr=subprocess.DEVNULL, env=env, timeout=GIT_TIMEOUT)
        return done.stdout if done.returncode == 0 else None

    try:
        if git("rev-parse", "--show-prefix") != b"\n":      # an empty prefix: src is the top folder
            return None
        listing = git("ls-files", "-z")
    except (OSError, subprocess.SubprocessError):
        return None
    if listing is None:
        return None
    names = (n.decode("utf-8", "surrogateescape") for n in listing.split(b"\0") if n)
    return {n for n in names if os.path.isfile(os.path.join(src, n))}    # not a deleted file or a submodule


def tree_files(src):
    """Sorted relative paths (with /) of what the plugin consists of: every file that package-exclude.txt
    does not leave out and, when `src` is a git checkout, that git tracks (so a git-ignored or untracked
    file, such as .claude/settings.local.json or a virtual environment, never reaches KiCad or the zip).
    A file is tracked once `git add` has staged it. When git can't answer (see tracked_files) every file
    under `src` counts, as a PCM-unpacked copy has no git to ask."""
    names, paths = read_excludes(src)
    tracked = tracked_files(src)
    if tracked is not None:
        return sorted(f for f in tracked if not excluded(f, names, paths))
    found = []
    for root, dirs, files in os.walk(src):
        rel_root = os.path.relpath(root, src).replace(os.sep, "/")
        join = (lambda n: n) if rel_root == "." else (lambda n: rel_root + "/" + n)
        dirs[:] = sorted(d for d in dirs if not excluded(join(d), names, paths))
        found += [join(n) for n in files if not excluded(join(n), names, paths)]
    return sorted(found)


def same(a, b):
    if not os.path.isfile(b) or os.path.getsize(a) != os.path.getsize(b):
        return False
    with open(a, "rb") as fa, open(b, "rb") as fb:
        return fa.read() == fb.read()


def read_manifest(dest):
    try:
        with open(os.path.join(dest, MANIFEST), encoding="utf-8") as f:
            names = json.load(f)
    except (OSError, ValueError):
        return []
    return [n for n in names if isinstance(n, str) and not n.startswith(("/", "..")) and ".." not in n.split("/")]


def plan_copy(src, dest):
    """-> (files to write, files to delete, whether the manifest changes), all relative."""
    wanted = tree_files(src)
    write = [r for r in wanted if not same(os.path.join(src, r), os.path.join(dest, r))]
    gone = [r for r in read_manifest(dest) if r not in wanted and os.path.isfile(os.path.join(dest, r))]
    return wanted, write, gone


def apply_copy(src, dest, wanted, write, gone):
    """Copy every file first, to a temporary name beside it, then rename them all into place.
    The copying is slow on /mnt/c and a run can be killed partway (the SessionStart hook's
    timeout): killed while copying, the old install is still whole; only the renames, one quick
    loop, could leave a mix."""
    targets = [os.path.join(dest, rel) for rel in write]
    for rel, target in zip(write, targets):
        os.makedirs(os.path.dirname(target), exist_ok=True)
        shutil.copyfile(os.path.join(src, rel), target + ".dotfiles-tmp")
    for target in targets:
        os.replace(target + ".dotfiles-tmp", target)
    for rel in gone:
        os.remove(os.path.join(dest, rel))
        folder = os.path.dirname(os.path.join(dest, rel))
        while folder != dest and os.path.isdir(folder):
            under = os.path.relpath(folder, dest).replace(os.sep, "/") + "/"
            if any(w.startswith(under) for w in wanted):    # a file of ours is still in here
                break
            shutil.rmtree(os.path.join(folder, "__pycache__"), ignore_errors=True)   # never in the manifest
            try:
                os.rmdir(folder)                            # only if empty: a file the user put there stays
            except OSError:
                break
            folder = os.path.dirname(folder)
    tmp = os.path.join(dest, MANIFEST + ".dotfiles-tmp")
    with open(tmp, "w", encoding="utf-8", newline="\n") as f:
        json.dump(wanted, f, indent=1)
        f.write("\n")
    os.replace(tmp, os.path.join(dest, MANIFEST))


def plan_retired(plugins_dir):
    """-> ([(folder, files we installed that are still there)], [folders not provably ours]) for
    RETIRED. Ours = a real folder (not a link) whose manifest names plugin.json."""
    ours, foreign = [], []
    for ident in RETIRED:
        folder = os.path.join(plugins_dir, ident)
        if os.path.islink(folder) or not os.path.isdir(folder):
            if os.path.lexists(folder):
                foreign.append(folder)
            continue
        names = read_manifest(folder)
        if "plugin.json" in names:
            ours.append((folder, [n for n in names if os.path.isfile(os.path.join(folder, n))]))
        else:
            foreign.append(folder)
    return ours, foreign


def remove_retired(folder, files):
    """Delete `files` and the manifest from `folder`, the bytecode Python made from them
    (`__pycache__`), then the folders that became empty."""
    for rel in files + [MANIFEST]:
        path = os.path.join(folder, rel)
        if os.path.isfile(path):
            os.remove(path)
    for root, _dirs, _files in os.walk(folder, topdown=False):
        if os.path.basename(root) == "__pycache__":
            shutil.rmtree(root)
        elif not os.listdir(root):
            os.rmdir(root)


def manifest_current(dest, wanted):
    return read_manifest(dest) == wanted and os.path.isfile(os.path.join(dest, MANIFEST))


def sync_api(path, interpreter):
    """-> (new text or None, notes) for kicad_common.json."""
    with open(path, encoding="utf-8") as f:
        text = f.read()
    cfg = json.loads(text)
    api = cfg.get("api")
    if not isinstance(api, dict):
        api = cfg["api"] = {}
    notes = []
    if api.get("interpreter_path") != interpreter:
        notes.append(f"api.interpreter_path {api.get('interpreter_path')!r} -> {interpreter!r}")
        api["interpreter_path"] = interpreter
    if api.get("enable_server") is not True:
        notes.append(f"api.enable_server {api.get('enable_server')!r} -> true")
        api["enable_server"] = True
    if not notes:
        return None, []
    return json.dumps(cfg, indent=2, ensure_ascii=False) + "\n", notes


def main(argv):
    check = argv[:1] == ["--check"]
    if check:
        argv = argv[1:]
    if argv[:1] in (["-h"], ["--help"]):
        print(__doc__)
        return 0
    if len(argv) not in (4, 5):
        print("Usage:" + __doc__.split("Usage:")[1].split("\n\n")[0], file=sys.stderr)
        return 2
    plugins_dir, config_dir, interpreter, backup_dir = argv[:4]
    here = os.path.dirname(os.path.realpath(__file__))
    src = os.path.realpath(argv[4]) if len(argv) == 5 else os.path.dirname(here)
    version = os.path.basename(config_dir.rstrip("/"))
    try:
        with open(os.path.join(src, "plugin.json"), encoding="utf-8") as f:
            identifier = json.load(f)["identifier"]
    except (OSError, ValueError, KeyError) as e:
        print(f"[dotfiles] KiCad plugin: can't read {src}/plugin.json: {e}", file=sys.stderr)
        return 2
    try:
        read_excludes(src)
    except OSError as e:
        print(f"[dotfiles] KiCad plugin: can't read {src}/{EXCLUDE_FILE}: {e}", file=sys.stderr)
        return 2
    dest = os.path.join(plugins_dir, identifier)
    common = os.path.join(config_dir, "kicad_common.json")
    try:
        new_common, notes = sync_api(common, interpreter) if os.path.exists(common) else (None, [])
    except ValueError as e:
        print(f"[dotfiles] KiCad {version}: {common}: {e}", file=sys.stderr)
        return 2
    wanted, write, gone = plan_copy(src, dest)
    copy_needed = bool(write or gone) or not manifest_current(dest, wanted)
    old_ours, old_foreign = plan_retired(plugins_dir)
    for folder in old_foreign:
        print(f"[dotfiles] KiCad {version}: {folder} is an older install of this plugin that this "
              "script did not make; delete it by hand (KiCad would show the plugin twice)", file=sys.stderr)
    if check:
        for folder, files in old_ours:
            print(f"[dotfiles] KiCad {version} old plugin {os.path.basename(folder)} would be removed: "
                  f"{len(files)} file(s)")
        if copy_needed:
            print(f"[dotfiles] KiCad {version} plugin {identifier} would change: "
                  f"{len(write)} file(s) to write, {len(gone)} to delete")
        if new_common is not None:
            print(f"[dotfiles] KiCad {version} kicad_common.json would change: {'; '.join(notes)}")
        return 1 if copy_needed or old_ours or new_common is not None else 0
    for folder, files in old_ours:
        remove_retired(folder, files)
        print(f"[dotfiles] KiCad {version} old plugin {os.path.basename(folder)}: {len(files)} file(s) "
              "deleted (restart KiCad to see it)")
    if copy_needed:
        os.makedirs(dest, exist_ok=True)
        apply_copy(src, dest, wanted, write, gone)
        print(f"[dotfiles] KiCad {version} plugin {identifier}: {len(write)} file(s) written, "
              f"{len(gone)} deleted (restart KiCad to see it)")
    if new_common is not None:
        os.makedirs(backup_dir, exist_ok=True)
        shutil.copy2(common, os.path.join(backup_dir, f"kicad-{version}-kicad_common.json"))
        tmp = common + ".dotfiles-tmp"
        with open(tmp, "w", encoding="utf-8", newline="") as f:
            f.write(new_common)
        os.replace(tmp, common)
        print(f"[dotfiles] KiCad {version} kicad_common.json: {'; '.join(notes)} (restart KiCad to see it)")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
