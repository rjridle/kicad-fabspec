#!/usr/bin/env python3
"""build-pcm.py -- build the KiCad Plugin and Content Manager zip of the FabSpec plugin

Packs this folder into dist/<identifier>-<version>.zip, which KiCad installs with
Plugin and Content Manager -> "Install from File...". The identifier and version
come from metadata.json; its version must also be the one in fabspec/__init__.py
and its identifier plugin.json's.

The zip holds:
  metadata.json        a copy of this folder's, with "install_size" added
  plugins/             this folder's files that git tracks (every file when this is not a
                       git checkout), minus what package-exclude.txt lists (tests, tools,
                       caches, git files, working documents, metadata.json (the root one
                       above), build-pcm.py and the icon tools)
  resources/icon.png   icons/icon-64.png

Entries have fixed timestamps and a sorted order, so the same tree gives the same
zip. Needs only the Python standard library.

Usage:
  build-pcm.py [-o OUTDIR]
  build-pcm.py -h | --help

Outputs:
  OUTDIR (default: dist/ next to this script) gets <identifier>-<version>.zip. The
  zip's path, size and SHA-256 are printed (the last two are what a repository
  entry in a PCM index needs as download_size and download_sha256). Exit status 1
  on a version or identifier mismatch or a missing file; 2 on bad arguments.
"""
import hashlib
import importlib.util
import json
import re
import sys
import zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
STAMP = (2026, 1, 1, 0, 0, 0)


def plugin_files(root=HERE):
    """Sorted relative paths (with /) of what goes under plugins/: the tracked files (all files outside
    a git checkout) that package-exclude.txt does not leave out. The matching is tools/install.py's tree_files(),
    which installs the same files."""
    spec = importlib.util.spec_from_file_location("fabspec_install", root / "tools" / "install.py")
    install = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(install)
    return install.tree_files(root)


def check_versions(root=HERE):
    """-> (metadata dict, version).  SystemExit with a message on a mismatch."""
    meta = json.loads((root / "metadata.json").read_text(encoding="utf-8"))
    ident = json.loads((root / "plugin.json").read_text(encoding="utf-8"))["identifier"]
    if meta["identifier"] != ident:
        raise SystemExit(f"build-pcm: metadata.json identifier {meta['identifier']!r} != plugin.json {ident!r}")
    version = meta["versions"][0]["version"]
    init = (root / "fabspec" / "__init__.py").read_text(encoding="utf-8")
    m = re.search(r'__version__\s*=\s*["\']([^"\']+)["\']', init)
    if not m or m.group(1) != version:
        raise SystemExit(f"build-pcm: metadata.json version {version} != fabspec/__init__.py "
                         f"{m.group(1) if m else '(no __version__)'}")
    if not (root / "icons" / "icon-64.png").is_file():
        raise SystemExit("build-pcm: icons/icon-64.png is missing (python3 icons/make-icons.py makes it)")
    return meta, version


def build(outdir=None, root=HERE):
    """-> the zip's Path."""
    meta, version = check_versions(root)
    files = plugin_files(root)
    meta["versions"][0]["install_size"] = sum((root / f).stat().st_size for f in files) \
        + (root / "icons" / "icon-64.png").stat().st_size
    out = Path(outdir) if outdir else root / "dist"
    out.mkdir(parents=True, exist_ok=True)
    zpath = out / f"{meta['identifier']}-{version}.zip"
    tmp = zpath.with_name(zpath.name + ".tmp")

    def add(z, name, data):
        info = zipfile.ZipInfo(name, STAMP)
        info.compress_type = zipfile.ZIP_DEFLATED
        info.external_attr = 0o644 << 16
        z.writestr(info, data)

    with zipfile.ZipFile(tmp, "w") as z:
        add(z, "metadata.json", json.dumps(meta, indent=2, ensure_ascii=False) + "\n")
        for f in files:
            add(z, f"plugins/{f}", (root / f).read_bytes())
        add(z, "resources/icon.png", (root / "icons" / "icon-64.png").read_bytes())
    tmp.replace(zpath)
    return zpath


def main(argv):
    if argv[:1] in (["-h"], ["--help"]):
        print(__doc__)
        return 0
    outdir = None
    if argv[:1] == ["-o"]:
        if len(argv) != 2:
            print("usage: build-pcm.py [-o OUTDIR]", file=sys.stderr)
            return 2
        outdir = argv[1]
    elif argv:
        print("usage: build-pcm.py [-o OUTDIR]", file=sys.stderr)
        return 2
    try:
        z = build(outdir)
    except (OSError, KeyError, ValueError) as e:
        print(f"build-pcm: {e}", file=sys.stderr)
        return 1
    data = z.read_bytes()
    print(f"{z}\n  size {len(data)} bytes\n  sha256 {hashlib.sha256(data).hexdigest()}")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main(sys.argv[1:]))
    except SystemExit as e:
        if isinstance(e.code, str):
            print(e.code, file=sys.stderr)
            sys.exit(1)
        raise
