"""runner.py -- run kicad-cli, find KiCad's settings folder, replace files safely

Library code here never prints: output comes back as strings, problems as FabError.

Usage:
  from fabtools.runner import Cli, kicad_config_dir, replace_file
  Cli(exe=None, timeout=900).run(args, cwd) -> stdout + stderr text
  kicad_config_dir(version=None)  KiCad's settings folder for `version` ("10.0"), else the newest
  replace_file(tmp, dst)          move `tmp` over `dst` (atomic where the OS allows)

Outputs:
  None of its own: kicad-cli's output comes back as a string, never printed. FabError for a
  missing kicad-cli, a non-zero exit (command, exit code, last 20 lines), no KiCad settings
  folder, or a destination file open in another program.

Library: imported by plot.py, export.py, package.py and assembly.py
"""
import os
import re
import shutil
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
    """Windows %APPDATA% as a WSL path.  FABTOOLS_WINHOME (the Windows home as a WSL path)
    skips asking cmd.exe."""
    home = os.environ.get("FABTOOLS_WINHOME", "").strip()
    if home:
        return Path(home) / "AppData" / "Roaming"
    try:
        win = subprocess.run(["cmd.exe", "/c", "echo %APPDATA%"], cwd="/mnt/c", capture_output=True,
                             text=True, timeout=30).stdout.strip()
        path = subprocess.run(["wslpath", "-u", win], capture_output=True, text=True, timeout=30).stdout.strip()
    except (OSError, subprocess.TimeoutExpired):
        path = ""
    if not path:
        raise FabError("can't find the Windows %APPDATA% folder from WSL: set FABTOOLS_WINHOME to the Windows home")
    return Path(path)


def _settings_root():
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


def replace_file(tmp, dst):
    """Move `tmp` over `dst` (atomic where the OS allows)."""
    try:
        os.replace(tmp, dst)
    except PermissionError:
        raise FabError(f"{dst} is open in another program: close it")
    except OSError:                  # different file systems: copy, then drop the source
        try:
            shutil.copyfile(tmp, dst)
            os.unlink(tmp)
        except PermissionError:
            raise FabError(f"{dst} is open in another program: close it")
