#!/usr/bin/env python3
"""export-control-scan.py -- block restricted documents from entering this repo

Block restricted-distribution documents from entering this repo (it's hosted
on GitHub, where such material must never go).

Scans the exact blobs being committed (pre-commit) or pushed (pre-push) for
document markings: export-control notices, classification codes, CUI banners,
distribution statements and legacy handling caveats (PATTERNS below is the
full list). Text files are read in full. PDFs
(via pdftotext; fails closed if it's missing) are read where markings live:
the first two pages in full plus the top and bottom lines of every page --
so a standard whose body *describes* marking rules isn't flagged. Office/ODF
files via their XML; zip archives member by member. Other binaries
(images, CAD) can't be checked and are listed.

The modes: --staged (pre-commit; the default with no argument), --push (pre-push
ref lines on stdin), --tree (every tracked file at HEAD) and --files (files on disk;
used by the ITAR guard hook, claude/hooks/). Never bypass with --no-verify; see
.githooks/README.md.

Usage:
  export-control-scan.py [--staged]
  export-control-scan.py --push < REF_LINES
  export-control-scan.py --tree
  export-control-scan.py --files PATH...
  export-control-scan.py -h | --help

Outputs:
  Writes nothing. Prints a note on stderr for each binary file it could not check, and on a hit
  a BLOCKED message listing each path and the marking kind. Exit 0 = clean, 1 = blocked.

Copied from dotfiles/.githooks/export-control-scan.py (2026-11-17), unchanged but for this
header and the notes below: --files was used by dotfiles' ITAR guard hook (claude/hooks/),
which does not exist here; here it checks a release zip. The "global CLAUDE.md" the BLOCKED
message mentions is the user's, loaded in every Claude Code session.

Helper of: .githooks/pre-commit, .githooks/pre-push
"""
import re
import shutil
import subprocess
import sys
import tempfile
import zipfile
import io

SKIP_PREFIXES = (".githooks/",)  # the guard itself names the markings

# Applied to lowercased, whitespace-collapsed text after removing
# "not export controlled" notices (which mark a document as *cleared*).
PATTERNS = [
    (r"cui//", "CUI banner marking"),
    (r"controlled unclassified information", "CUI marking"),
    (r"export[- ]controlled", "export-controlled marking"),
    (r"\bitar[- ](controlled|restricted)\b", "ITAR marking"),
    (r"subject to (the )?(itar|ear)\b", "ITAR/EAR notice"),
    (r"arms export control act", "ITAR export warning"),
    (r"export administration act", "EAR export warning"),
    (r"\beccn\b", "ECCN (EAR classification)"),
    (r"\bear99\b", "EAR99 classification"),
    (r"distribution statement [b-f]\b", "limited distribution statement"),
    (r"for official use only|\bfouo\b", "FOUO marking"),
    (r"sensitive but unclassified", "SBU marking"),
]
CLEARED = re.compile(r"not export[- ]controlled")
ZERO = "0" * 40


def git(*args, binary=False):
    out = subprocess.run(["git", *args], check=True, capture_output=True).stdout
    return out if binary else out.decode()


def text_of(path, data):
    """Return (text, None) or (None, reason-it-can't-be-checked)."""
    low = path.lower()
    if low.endswith(".pdf"):
        if not shutil.which("pdftotext"):
            return None, "pdftotext not installed -- can't check PDF (install poppler-utils)"
        with tempfile.NamedTemporaryFile(suffix=".pdf") as f:
            f.write(data)
            f.flush()
            r = subprocess.run(["pdftotext", "-q", f.name, "-"], capture_output=True)
        if r.returncode != 0:
            return None, "pdftotext failed -- can't check PDF"
        pages = r.stdout.decode(errors="replace").split("\f")
        parts = pages[:2]
        for page in pages[2:]:
            lines = [ln for ln in page.splitlines() if ln.strip()]
            parts += lines[:4] + lines[-4:]
        return "\n".join(parts), None
    if low.endswith((".docx", ".pptx", ".xlsx", ".odt", ".ods", ".odp")):
        try:
            with zipfile.ZipFile(io.BytesIO(data)) as z:
                return " ".join(z.read(n).decode(errors="replace")
                                for n in z.namelist() if n.endswith(".xml")), None
        except zipfile.BadZipFile:
            return None, "unreadable Office file"
    if low.endswith(".zip"):
        try:
            texts = []
            with zipfile.ZipFile(io.BytesIO(data)) as z:
                for n in z.namelist():
                    t, why = text_of(n, z.read(n))
                    if t is None and why != "binary":
                        return None, f"{n}: {why}"
                    texts.append(t or "")
            return "\n".join(texts), None
        except zipfile.BadZipFile:
            return None, "unreadable zip"
    if b"\0" in data[:8192]:
        return None, "binary"
    return data.decode(errors="replace"), None


def staged():
    names = git("diff", "--cached", "--name-only", "--diff-filter=ACMR", "-z").split("\0")
    return [(n, git("rev-parse", ":" + n).strip()) for n in names if n]


def pushed():
    blobs = {}
    for line in sys.stdin:
        parts = line.split()
        if len(parts) != 4 or parts[1] == ZERO:
            continue  # malformed, or a branch deletion
        local, remote = parts[1], parts[3]
        rng = [local, "--not", "--remotes"] if remote == ZERO else [f"{remote}..{local}"]
        for commit in git("rev-list", *rng).split():
            raw = git("diff-tree", "-r", "--root", "--no-commit-id",
                      "--diff-filter=ACMR", "-z", commit).split("\0")
            # raw: ":<modes> <old> <new> <status>", "<path>", ...
            for meta, path in zip(raw[0::2], raw[1::2]):
                if meta:
                    blobs[(path, meta.split()[3])] = True
    return list(blobs)


def tree():
    out = git("ls-tree", "-r", "-z", "HEAD").split("\0")
    return [(e.split("\t", 1)[1], e.split()[2]) for e in out if e]


def check(path, data):
    """Return (reason it's blocked or None, True if it couldn't be checked)."""
    text, why = text_of(path, data)
    if text is None:
        if why != "binary":
            return why, False  # fail closed
        return None, not path.lower().endswith((".png", ".jpg", ".jpeg", ".gif", ".svg", ".ico"))
    norm = CLEARED.sub(" ", re.sub(r"\s+", " ", text.lower()))
    found = sorted({label for pat, label in PATTERNS if re.search(pat, norm)})
    return (", ".join(found) if found else None), False


def files():
    return [(p, None) for p in sys.argv[2:]]


def main():
    if sys.argv[1:2] in (["-h"], ["--help"]):
        print(__doc__)
        return 0
    mode = sys.argv[1] if len(sys.argv) > 1 else "--staged"
    items = {"--staged": staged, "--push": pushed, "--tree": tree, "--files": files}[mode]()
    hits, unchecked = [], []
    for path, blob in items:
        if mode != "--files" and path.startswith(SKIP_PREFIXES):
            continue
        if blob is None:
            with open(path, "rb") as f:
                data = f.read()
        else:
            data = git("cat-file", "blob", blob, binary=True)
        why, skipped = check(path, data)
        if why:
            hits.append((path, why))
        elif skipped:
            unchecked.append(path)
    for path in unchecked:
        print(f"export-control-scan: note: binary file not checked: {path}", file=sys.stderr)
    if hits:
        print("export-control-scan: BLOCKED -- restricted-document markings found:", file=sys.stderr)
        for path, why in hits:
            print(f"  {path}: {why}", file=sys.stderr)
        print("Restricted documents must never reach GitHub. Unstage them, and capture\n"
              "public-domain research on the topic instead (global CLAUDE.md,\n"
              "'## Knowledge base'). False positive? See .githooks/README.md.",
              file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
