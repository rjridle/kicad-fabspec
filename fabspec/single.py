"""single.py -- one FabSpec window per board: the guard, and raising the one that is open (issue #81)

KiCad's plugin launcher starts a new process on every click of the toolbar button, so FabSpec
guards itself.  The lock belongs to the kernel, so a crash, a kill or a closed window frees it and
nothing goes stale:
  - Windows: a named mutex in the session's namespace (`CreateMutexW`, ERROR_ALREADY_EXISTS);
  - elsewhere: `fcntl.flock` on a file in the temp folder (a leftover file is harmless).
If anything in the guard fails it says "free", so FabSpec opens as it did before: the guard never
blocks, waits or asks.  No wx import: the gate runs the two-process test without it.

Usage:
  from fabspec import single
  single.key_for(pcb)                    the lock name for a board file
  single.acquire(key)                    True: this process owns the board; False: another does
  single.window_title(pcb)               the title of that board's FabSpec window
  single.raise_open(title, say)          Windows: restore and raise the open window; elsewhere
                                         say("FabSpec is already open for this board.")

Outputs:
  A lock file `<key>.lock` in the temp folder on POSIX; a named mutex on Windows; nothing else.

Library: imported by ui.py
"""
import hashlib
import os
import tempfile
from pathlib import Path

_HELD = []          # keeps the mutex handle / lock file open until the process ends
ALREADY_OPEN = "FabSpec is already open for this board."


def key_for(pcb):
    """A lock name for a board file: its normalised real path, hashed (a mutex name may not hold a
    backslash, and a file name should be short).  Windows folds the case."""
    norm = os.path.normcase(os.path.realpath(str(pcb)))
    return "FabSpec-" + hashlib.sha1(norm.encode("utf-8")).hexdigest()[:16]


def window_title(pcb):
    """The title fabspec.gui gives the window for this board (checked by tests/test_m_single.py)."""
    return f"FabSpec — {Path(pcb).name}"


def acquire(key):
    """True when this process now owns `key`, False when another process does.  Never raises: an
    unexpected failure says True, so FabSpec opens rather than the guard blocking the user.
    The handle stays open for the life of the process (not inheritable: kicad-cli children
    cannot keep the lock alive)."""
    try:
        if os.name == "nt":
            import ctypes
            k32 = ctypes.WinDLL("kernel32", use_last_error=True)
            k32.CreateMutexW.restype = ctypes.c_void_p
            k32.CreateMutexW.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_wchar_p]
            k32.CloseHandle.argtypes = [ctypes.c_void_p]
            handle = k32.CreateMutexW(None, False, key)
            if not handle:
                return True
            if ctypes.get_last_error() == 183:          # ERROR_ALREADY_EXISTS
                k32.CloseHandle(handle)
                return False
            _HELD.append(handle)
            return True
        import fcntl
        f = open(os.path.join(tempfile.gettempdir(), key + ".lock"), "a")
        try:
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            f.close()
            return False
        _HELD.append(f)
        return True
    except Exception:
        return True


def raise_open(title, say):
    """Bring the window called `title` to the front.  Windows: find it among the top-level windows,
    restore it if minimised, aim at its last active popup (a modal child), SetForegroundWindow; if
    Windows refuses, its taskbar button flashes.  No window found (the first FabSpec is still
    starting): do nothing, silently.  Elsewhere: say(ALREADY_OPEN).  Never raises.

    Accepted edge (the user's decision, 2026-12-10): the window is found by its title, so two open
    boards with the same file name in different folders could raise the wrong one."""
    try:
        if os.name != "nt":
            say(ALREADY_OPEN)
            return
        import ctypes
        from ctypes import wintypes as w
        u32 = ctypes.WinDLL("user32", use_last_error=True)
        u32.GetWindowTextW.argtypes = [w.HWND, w.LPWSTR, ctypes.c_int]
        u32.GetLastActivePopup.restype = w.HWND
        u32.GetLastActivePopup.argtypes = [w.HWND]
        u32.IsWindowVisible.argtypes = u32.IsIconic.argtypes = u32.SetForegroundWindow.argtypes = [w.HWND]
        u32.ShowWindow.argtypes = [w.HWND, ctypes.c_int]
        found = []

        def visit(hwnd, _):
            buf = ctypes.create_unicode_buffer(300)
            u32.GetWindowTextW(hwnd, buf, 300)
            if buf.value == title and u32.IsWindowVisible(hwnd):
                found.append(hwnd)
            return True

        u32.EnumWindows(ctypes.WINFUNCTYPE(w.BOOL, w.HWND, w.LPARAM)(visit), 0)
        if not found:
            return
        if u32.IsIconic(found[0]):
            u32.ShowWindow(found[0], 9)                 # SW_RESTORE
        u32.SetForegroundWindow(u32.GetLastActivePopup(found[0]) or found[0])
    except Exception:
        pass
