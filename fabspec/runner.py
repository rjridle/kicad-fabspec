"""runner.py -- run kicad-cli, find KiCad's settings folder, replace files safely

Library code here never prints: output comes back as strings, problems as FabError.

Usage:
  from fabspec.runner import Cli, kicad_config_dir, replace_file
  Cli(exe=None, timeout=900).run(args, cwd) -> stdout + stderr text
  kicad_config_dir(version=None)  KiCad's settings folder for `version` ("10.0"), else the newest
                                  (FABSPEC_KICAD_CONFIG, when set, is the folder that holds the version folders)
  replace_file(tmp, dst)          move `tmp` over `dst` (atomic where the OS allows)
  denied_message(dst)             the FabError text for a PermissionError writing over `dst`
  TEMPLATES                       the templates/ folder of the tree (the drawing sheets, the color theme)

Outputs:
  None of its own: kicad-cli's output comes back as a string, never printed. FabError for a
  missing kicad-cli, one that can't be run or runs past the timeout, a non-zero exit (command,
  exit code, last 20 lines), no KiCad settings folder, a read-only destination file, or one open
  in another program.

Library: imported by plot.py, export.py, package.py, assembly.py, preview.py, spec.py, gui.py,
ui.py and the shims bin/fab-package and bin/fab-drawing-plot
"""
import os
import re
import shutil
import stat
import subprocess
import sys
from pathlib import Path

from . import FabError

TEMPLATES = Path(__file__).resolve().parent.parent / "templates"


class Cli:
    """kicad-cli.  Always run it with cwd = the board directory and relative path arguments."""

    def __init__(self, exe=None, timeout=900):
        self.exe = exe or shutil.which("kicad-cli")
        if not self.exe:
            raise FabError("kicad-cli not found: install KiCad 10, or put its kicad-cli on PATH")
        self.timeout = timeout

    def run(self, args, cwd):
        """-> stdout + stderr.  FabError (command, exit code, last 20 lines) on a non-zero exit."""
        cmd = [str(self.exe), *map(str, args)]
        kw = {"creationflags": subprocess.CREATE_NO_WINDOW} if os.name == "nt" else {}
        try:
            r = subprocess.run(cmd, cwd=str(cwd), stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                               stderr=subprocess.STDOUT, timeout=self.timeout, **kw)
        except subprocess.TimeoutExpired:
            raise FabError(f"kicad-cli timed out after {self.timeout:g} s: {' '.join(cmd)}")
        except OSError as e:
            raise FabError(f"can't run kicad-cli ({self.exe}): {e.strerror or e}")
        out = r.stdout.decode("utf-8", errors="replace")
        if r.returncode:
            tail = "\n".join(out.strip().splitlines()[-20:])
            raise FabError(f"{' '.join(cmd)}\nexited with status {r.returncode}\n{tail}")
        return out


def _is_wsl():
    if sys.platform != "linux":
        return False
    if os.environ.get("WSL_DISTRO_NAME"):
        return True
    try:
        return "microsoft" in Path("/proc/sys/kernel/osrelease").read_text().lower()
    except OSError:
        return False


def _wsl_appdata():
    """Windows %APPDATA% as a WSL path.  FABSPEC_WINHOME (the Windows home as a WSL path)
    skips asking cmd.exe."""
    home = os.environ.get("FABSPEC_WINHOME", "").strip()
    if home:
        return Path(home) / "AppData" / "Roaming"
    try:
        win = subprocess.run(["cmd.exe", "/c", "echo %APPDATA%"], cwd="/mnt/c", capture_output=True,
                             text=True, timeout=30).stdout.strip()
        path = subprocess.run(["wslpath", "-u", win], capture_output=True, text=True, timeout=30).stdout.strip()
    except (OSError, subprocess.TimeoutExpired):
        path = ""
    if not path:
        raise FabError("can't find the Windows %APPDATA% folder from WSL: set FABSPEC_WINHOME to the Windows home")
    return Path(path)


def _settings_root():
    other = os.environ.get("FABSPEC_KICAD_CONFIG", "").strip()
    if other:                    # a settings folder other than the default: the one that holds 10.0/, 9.0/ ...
        return Path(other).expanduser()
    if os.name == "nt":
        return Path(os.environ.get("APPDATA") or Path.home() / "AppData" / "Roaming") / "kicad"
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Preferences" / "kicad"
    if _is_wsl():
        return _wsl_appdata() / "kicad"
    flatpak = Path.home() / ".var" / "app" / "org.kicad.KiCad" / "config" / "kicad"
    plain = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "kicad"
    return flatpak if flatpak.is_dir() and not plain.is_dir() else plain


def kicad_config_dir(version=None):
    """KiCad's settings folder for `version` ("10.0"), or for the newest one that exists."""
    root = _settings_root()
    if version:
        return root / version
    found = [p for p in root.glob("*.*") if p.is_dir() and re.fullmatch(r"\d+\.\d+", p.name)] if root.is_dir() else []
    if not found:
        raise FabError(f"no KiCad settings under {root}: start KiCad once")
    return max(found, key=lambda p: tuple(int(x) for x in p.name.split(".")))


def denied_message(dst):
    """The FabError text for a PermissionError writing over `dst`: read-only (the file's own attribute,
    so say how to clear it) or, failing that, open in another program."""
    try:
        read_only = not os.stat(dst).st_mode & stat.S_IWRITE
    except OSError:
        read_only = False
    if read_only:
        return f"{dst} is read-only: clear Properties > Read-only (on Linux and macOS: chmod u+w), then save again"
    return f"{dst} is open in another program: close it"


def replace_file(tmp, dst):
    """Move `tmp` over `dst` (atomic where the OS allows).  When that fails, `tmp` is removed."""
    try:
        try:
            os.replace(tmp, dst)
        except PermissionError:
            raise FabError(denied_message(dst))
        except OSError:              # different file systems: copy, then drop the source
            try:
                shutil.copyfile(tmp, dst)
                os.unlink(tmp)
            except PermissionError:
                raise FabError(denied_message(dst))
    except FabError:
        Path(tmp).unlink(missing_ok=True)
        raise
