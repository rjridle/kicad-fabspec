"""ui.py -- the FabSpec plugin's user interface and flow (kipy + wx)

Library module imported by action_fabspec.py, the one entry point plugin.json names; KiCad
starts it with its API socket in the environment.

Flow (docs: README.md "The FabSpec window"):
  1. KiCad() -> get_board(); the board file is
     Path(board.get_project().path) / board.name.
     One FabSpec per board (fabspec/single.py): when another process already owns the board's lock,
     this one raises that window (Windows) or says so (elsewhere) and ends, with no log line.
  2. Pre-flight, before anything is touched: fabrication/fab_drawing.toml, if there is one,
     parses; pypdf and reportlab import; KiCad reports a kicad-cli binary.
  3. gui.fabspec_window(parent, pcb, toml, facts=..., cli_exe=..., generate=..., create_draft=...,
     read_facts=..., board_open=...) is the only dialog (read_facts re-reads the open board's facts when the window is
     activated again and before Refresh preview and Generate, so Board Setup changes made while it is
     open are seen). It edits the spec, chooses the outputs and, on its Generate button,
     calls generate(outputs, report) in a worker thread: generate saves the board in KiCad
     (kicad-cli reads the file on disk), runs fabspec.package.run, asks KiCad to reload the
     board when the drawing step changed the file (board.revert), and returns the summary text
     (warnings and files written). create_draft(preset) is given only when the board has no
     fab_drawing.toml; it writes one and never overwrites. kipy's save and revert need no
     marshalling to the main thread: see _run_package's note. generate also appends the
     run's lines to fabrication/fabspec.log before it returns or raises, because the
     window's "Open log" button opens it right then.
  4. Errors: FabError text goes in a message box as is; anything else shows its
     last traceback line. Everything reported goes to fabrication/fabspec.log
     (appended), which opens after a failure. Without wx the message goes to a
     Windows MessageBox, else to stderr.

Unverified kipy behaviour this relies on is listed in README.md ("Notes for
developers"); the run is written so that a "no" on any of it fails visibly rather
than silently.

Usage:
  import ui; ui.run_action("fabspec")    as action_fabspec.py does, after putting its own folder on sys.path
  run_action(kind)    kind: "fabspec" (the only one)
  board_facts_ipc(board, pcb=None, log=None)
                      the board facts (spec.board_facts keys) read from the open board through kipy

Outputs:
  fabrication/fabspec.log (append); whatever the chosen action writes (see the
  fabspec modules). Never prints to stdout (pythonw has none).

Library: imported by action_fabspec.py
"""
import datetime
import os
import subprocess
import sys
import time
import traceback
from pathlib import Path

from fabspec import FabError, single

ACTIONS = ("fabspec",)
TITLE = "FabSpec"
MAX_LISTED = 14


# --- small helpers (no wx, no KiCad: unit-tested) -----------------------------------

def board_path(board):
    """The board file: the project folder plus the board's file name."""
    return Path(board.get_project().path) / board.name


def log_path(pcb):
    return pcb.parent / "fabrication" / "fabspec.log"


def write_log(pcb, lines):
    """Append the run's lines to fabrication/fabspec.log. Returns the path (None on failure)."""
    path = log_path(pcb)
    try:
        path.parent.mkdir(exist_ok=True)
        with open(path, "a", encoding="utf-8", newline="") as f:
            f.write(f"=== {datetime.datetime.now().isoformat(timespec='seconds')} ===\n")
            f.write("".join(line.rstrip("\n") + "\n" for line in lines))
        return path
    except OSError:
        return None


def open_path(path):
    """Open a file with the system's default program."""
    path = str(path)
    if sys.platform.startswith("win"):
        os.startfile(path)  # noqa: S606  (Windows only)
    elif sys.platform == "darwin":
        subprocess.Popen(["open", path])
    else:
        subprocess.Popen(["xdg-open", path])


def steps_for(chosen=None):
    """package.run steps for the outputs chosen in the window: "drawing" always, first (the
    drawing is always written), then the chosen others in package.STEPS order."""
    from fabspec import package
    return ["drawing"] + [s for s in package.STEPS if s in (chosen or []) and s != "drawing"]


def preflight(pcb, kicad_binary):
    """Everything that can fail before the board is touched. Returns the kicad-cli path."""
    toml = pcb.parent / "fabrication" / "fab_drawing.toml"
    if toml.exists():
        from fabspec import drawing
        drawing.load_data(toml)  # FabError on a parse error
    for mod, why in (("pypdf", "merging PDFs"), ("reportlab", "the assembly drawing")):
        try:
            __import__(mod)
        except ImportError:
            raise FabError(f"Python package {mod} ({why}) is not installed in the plugin's "
                           "environment. Restart KiCad with internet access so it can install "
                           "the plugin's requirements, or see Troubleshooting in README.md.")
    try:
        exe = kicad_binary("kicad-cli")
    except Exception as e:
        raise FabError(f"KiCad would not say where kicad-cli is ({e}).")
    if not exe or not Path(exe).exists():
        raise FabError(f"kicad-cli not found at {exe!r}. Reinstall KiCad 10, or see Troubleshooting "
                       "in README.md.")
    return exe


def changed_files(pcb, since):
    """Files under fabrication/ written since `since` (epoch seconds), as posix relative paths."""
    root = pcb.parent / "fabrication"
    found = []
    for p in sorted(root.rglob("*")):
        if p.is_file() and p.name != "fabspec.log" and p.stat().st_mtime >= since - 1:
            found.append(p.relative_to(pcb.parent).as_posix())
    return found


def summary_text(warnings, files):
    parts = []
    if warnings:
        parts.append("Warnings:\n" + "\n".join(f"  - {w}" for w in warnings))
    if files:
        shown = [f"  {f}" for f in files[:MAX_LISTED]]
        if len(files) > MAX_LISTED:
            shown.append(f"  ... and {len(files) - MAX_LISTED} more")
        parts.append("Written:\n" + "\n".join(shown))
    return "\n\n".join(parts) or "Done."


# --- messages -----------------------------------------------------------------------

def _message(text, title=TITLE, error=False):
    try:
        import wx
        wx.MessageBox(text, title, wx.OK | (wx.ICON_ERROR if error else wx.ICON_INFORMATION))
        return
    except Exception:
        pass
    if sys.platform.startswith("win"):
        try:
            import ctypes
            ctypes.windll.user32.MessageBoxW(0, text, title, 0x10 if error else 0x40)
            return
        except Exception:
            pass
    sys.stderr.write(f"{title}: {text}\n")


API_TOGGLE = "Preferences -> Preferences... -> Plugins -> Enable KiCad API: untick, OK, tick, OK"


def _connect():
    """KiCad(), the open board and the board file. FabError when there is none."""
    try:
        from kipy import KiCad
    except ImportError as e:
        raise FabError(f"kicad-python (kipy) is not installed in the plugin's environment ({e}). "
                       "See Troubleshooting in README.md.")
    try:
        kicad = KiCad()
        board = kicad.get_board()
        return kicad, board, board_path(board)
    except Exception as e:
        if _token_mismatch(e):
            raise FabError("FabSpec reached a different KiCad instance than the one it was started from "
                           "(KiCad refused its token). Use FabSpec from the KiCad that was opened first; "
                           "or close that KiCad, then turn the KiCad API off and on in this one "
                           f"({API_TOGGLE}) ({e}).")
        raise FabError("Could not reach the open board in KiCad. Open the board in the PCB editor "
                       "and enable Preferences -> Plugins -> Enable KiCad API. If another KiCad was open "
                       "when this one started, turn the KiCad API off and on here "
                       f"({API_TOGGLE}) ({e}).")


def _token_mismatch(error):
    """True when KiCad answered that the token FabSpec sent is not that instance's (kipy's
    AS_TOKEN_MISMATCH status; the text is the fallback when the code is not there)."""
    try:
        from kipy.proto.common import ApiStatusCode
        if getattr(error, "code", None) == ApiStatusCode.AS_TOKEN_MISMATCH:
            return True
    except ImportError:
        pass
    return "kicad_token did not match" in str(error)


def board_still_open(kicad, pcb):
    """True when KiCad lists `pcb` among its open PCB documents. Any failure to ask (KiCad gone,
    no PCB editor, a refused call) is False: the window closes only after two such answers in a row."""
    try:
        from kipy.proto.common.types import DocumentType
        docs = kicad.get_open_documents(DocumentType.DOCTYPE_PCB)
        return any(Path(d.project.path) / d.board_filename == pcb for d in docs)
    except Exception:
        return False


def _layer_name(enum_name):
    """kipy's 'BL_In1_Cu' -> the file's 'In1.Cu'."""
    return enum_name[3:].replace("_", ".") if enum_name.startswith("BL_") else enum_name


def _stackup_rows(stackup):
    """The enabled stackup layers as board_facts' rows: {name, type, thickness (mm), material,
    epsilon_r, loss_tangent}, named and typed the way the .kicad_pcb file does."""
    from kipy.proto.board import board_pb2, board_types_pb2
    layer_name, ltype = board_types_pb2.BoardLayer.Name, board_pb2.BoardStackupLayerType
    dtype = board_pb2.BoardStackupDielectricType
    rows, ndiel = [], 0
    for lay in stackup.layers:
        if not lay.enabled:
            continue
        kind, name, sub = lay.type, _layer_name(layer_name(lay.layer)), None
        if kind == ltype.BSLT_DIELECTRIC:
            ndiel += 1
            name = f"dielectric {ndiel}"
            d = lay.dielectric
            sub = d.layers[0] if d is not None and d.layers else None
            rtype = {dtype.BSDT_CORE: "core", dtype.BSDT_PREPREG: "prepreg"}.get(
                d.type if d is not None else None, "dielectric")
        elif kind == ltype.BSLT_COPPER:
            rtype = "copper"
        else:
            if kind == ltype.BSLT_SOLDERMASK:
                sub = lay.soldermask
            side = "Top" if name.startswith("F.") else "Bottom"
            rtype = {ltype.BSLT_SOLDERMASK: f"{side} Solder Mask", ltype.BSLT_SILKSCREEN: f"{side} Silk Screen",
                     ltype.BSLT_SOLDERPASTE: f"{side} Solder Paste"}.get(kind)
        rows.append({"name": name, "type": rtype, "thickness": lay.thickness / 1e6,
                     "material": lay.material_name or (sub.material_name if sub is not None else "") or None,
                     "epsilon_r": (sub.epsilon_r or None) if sub is not None else None,
                     "loss_tangent": (sub.loss_tangent or None) if sub is not None else None})
    return rows


_COLOUR_KEYS = {"F.Mask": "mask_colour", "B.Mask": "mask_colour_bottom",
                "F.SilkS": "legend_colour", "B.SilkS": "legend_colour_bottom"}
# KiCad 10 gbrjobColors (pcbnew/board_stackup_manager/stackup_predefined_prms.cpp, 10.0 branch);
# "Not specified" means unset
_KICAD_COLOURS = {(60, 150, 80): "Green", (128, 0, 0): "Red", (0, 0, 128): "Blue", (80, 0, 80): "Purple",
                  (20, 20, 20): "Black", (200, 200, 200): "White", (128, 128, 0): "Yellow",
                  (80, 80, 80): None}


def board_facts_ipc(board, pcb=None, log=None):
    """The board facts of fabspec.spec.board_facts, built from the *open* board through kipy
    0.8.0, so Board Setup changes not yet saved are seen.

    Keys kipy cannot give come from spec.board_facts(pcb), the saved file: castellated_pads (no
    kipy property) and any colour (mask_colour, legend_colour, mask_colour_bottom,
    legend_colour_bottom) whose RGB is not exactly one of KiCad 10's named colours (kipy has a
    colour as RGBA only; "Not specified", 80,80,80, gives None). A kipy call that fails (the
    finish, impedance and edge settings need KiCad 10.0.6) leaves its keys from the file too.
    `log.append` is told which.

    Shapes of some keys: impedance_controlled and edge_plating are bool; edge_connector is
    None, "yes" or "bevelled" (the file's words); blind_buried_vias (blind, buried and
    blind/buried vias) and micro_vias are counts."""
    from fabspec import spec
    pcb = pcb if pcb is not None else board_path(board)
    try:
        facts = spec.board_facts(pcb)
    except FabError as e:
        facts = {}
        if log is not None:
            log.append(f"facts: the saved board file could not be read ({e}); using the open board only")
    got, bad = set(), []

    def merge(part):
        facts.update(part)
        got.update(part)

    def attempt(group, fn):
        try:
            return fn()
        except Exception as e:
            bad.append(f"{group} ({type(e).__name__}: {e})")
            return None

    def stackup_facts(st):
        rows = _stackup_rows(st)
        ct = {r["name"]: r["thickness"] for r in rows if r["type"] == "copper" and r["thickness"]}
        oz = lambda mm: round(mm / spec.COPPER_OZ_MM * 2) / 2
        outer = [v for k, v in ct.items() if k in ("F.Cu", "B.Cu")]
        inner = [v for k, v in ct.items() if k not in ("F.Cu", "B.Cu")]
        total = sum(r["thickness"] for r in rows)
        out = {"stackup": rows, "copper_thickness": ct,
               "copper_oz": oz(outer[0]) if outer else (oz(next(iter(ct.values()))) if ct else None),
               "copper_oz_inner": oz(inner[0]) if inner else None,
               "material": next((r["material"] for r in rows
                                 if r["type"] in ("core", "prepreg") and r["material"]), None)}
        if total > 0:
            out["thickness"], out["thickness_in"] = total, round(total / 25.4, 4)
        return out

    def finish(st):
        name = (st.finish.type_name or "").strip()
        return {"copper_finish": None if name.lower() in ("", "none", "not specified") else name}

    def impedance(st):
        return {"impedance_controlled": bool(st.impedance.is_controlled)}

    def edge(st):
        from kipy.proto.board import board_pb2
        kinds = board_pb2.BoardEdgeConnectorType
        conn = {kinds.BECT_PLAIN: "yes", kinds.BECT_BEVELED: "bevelled"}.get(st.edge.connector.type)
        return {"edge_plating": bool(st.edge.plating.has_edge_plating), "edge_connector": conn}

    def colours(st):
        from kipy.proto.board import board_types_pb2
        # the stackup layer's RGB, scaled to 0..255, against KiCad 10's named colours (gbrjobColors in
        # stackup_predefined_prms.cpp); a layer whose colour matches none keeps the file's value
        out = {}
        for lay in st.layers:
            key = _COLOUR_KEYS.get(_layer_name(board_types_pb2.BoardLayer.Name(lay.layer)))
            if key is None or not lay.enabled:
                continue
            rgb = tuple(int(round(c * 255)) for c in (lay.color.red, lay.color.green, lay.color.blue))
            if rgb in _KICAD_COLOURS:
                out[key] = _KICAD_COLOURS[rgb]
        return out

    def layers_and_vias():
        from kipy.proto.board import board_types_pb2
        kinds = board_types_pb2.ViaType
        vias = list(board.get_vias())
        return {"copper_layers": int(board.get_copper_layer_count()),
                "blind_buried_vias": sum(1 for v in vias if v.type in
                                         (kinds.VT_BLIND_BURIED, kinds.VT_BLIND, kinds.VT_BURIED)),
                "micro_vias": sum(1 for v in vias if v.type == kinds.VT_MICRO)}

    st = attempt("stackup", board.get_stackup)
    if st is not None:
        for group, fn in (("stackup", stackup_facts), ("finish", finish), ("impedance", impedance),
                          ("edge", edge), ("colours", colours)):
            part = attempt(group, lambda: fn(st))
            if part is not None:
                merge(part)
    part = attempt("layers and vias", layers_and_vias)
    if part is not None:
        merge(part)
    if {"copper_layers", "blind_buried_vias", "micro_vias"} <= got:
        # spec.board_facts' ipc_type rule: 1 and 2 layers are types 1 and 2; more is 3, or 4 with
        # blind, buried or micro vias
        n = facts["copper_layers"]
        facts["ipc_type"] = str(n) if n <= 2 else ("4" if facts["blind_buried_vias"] or facts["micro_vias"] else "3")
    if log is not None:
        log.append("facts: built from the open board through kipy")
        log += [f"facts: kipy failed for {g}; those keys come from the saved file" for g in bad]
        log.append("facts: from the saved file: " + ", ".join(
            k for k in (*_COLOUR_KEYS.values(), "castellated_pads") if k not in got))
    return facts


BUSY_WAIT = 30.0     # seconds; kipy's own refill_zones waits for a busy KiCad at most this long (board.py)
DONE, STILL_BUSY, CLOSED, TIMED_OUT = "done", "still busy", "closed", "timed out"
GENERATE_TIMEOUT_MS = 60000   # reply timeout of Generate's save and reload; the watch and the facts reads keep kipy's 2000


def _is_busy(err):
    """True for KiCad's AS_BUSY answer: "KiCad is busy performing an operation and can't accept API
    commands" (kipy proto ApiStatusCode; it is transient: a zone fill, a move, a dialog or menu)."""
    try:
        from kipy.proto.common import ApiStatusCode
        return getattr(err, "code", None) == ApiStatusCode.AS_BUSY
    except ImportError:
        return "busy" in str(err).lower()


def _is_timeout(err):
    """True for kipy's ConnectionError "Error receiving reply from KiCad: Timed out" (no reply in time)."""
    return "timed out" in str(err).lower()


def generate_board(board, log):
    """The window's board on a second KiCad connection with a long reply timeout, for Generate's save and
    reload only.  kipy sets the timeout once per connection (KiCad(timeout_ms=2000) by default, no per-call
    value), and the first connection is also the one the watch and the facts reads use from the main thread,
    which must stay at 2 s so a quitting KiCad cannot freeze the window.  Saving and reloading a board takes
    KiCad seconds (a reload timed out at 2 s with the board open).  Same document, no request is sent here.
    If the second connection cannot be made the window's own board is used, and the log says so."""
    try:
        from kipy import KiCad
        from kipy.board import Board
        return Board(KiCad(timeout_ms=GENERATE_TIMEOUT_MS)._client, board.document)
    except Exception as e:
        log.append(f"generate: could not open a second KiCad connection with a long timeout ({e}); "
                   "using the window's own 2 s one")
        return board


def _until_not_busy(call, still_open, say):
    """Run `call()` (a kipy request); while KiCad answers AS_BUSY, wait (0.25 s, doubling to 2 s, about
    BUSY_WAIT seconds in all) and try again.  Returns DONE, STILL_BUSY when the wait ran out, or CLOSED when
    the board was seen closed on two looks in a row (one failed look can itself be a busy answer), or
    TIMED_OUT when KiCad gave no reply in time (what it did is unknown; no retry).  Any other error is raised."""
    waited, pause, misses = 0.0, 0.25, 0
    while True:
        try:
            call()
            return DONE
        except Exception as e:
            if _is_timeout(e):
                return TIMED_OUT
            if not _is_busy(e):
                raise
        if waited >= BUSY_WAIT:
            return STILL_BUSY
        if not waited:
            say("KiCad is busy; waiting for it...")
        time.sleep(pause)
        waited, pause = waited + pause, min(pause * 2, 2.0)
        misses = 0 if still_open() else misses + 1
        if misses >= 2:
            return CLOSED


def _run_package(kicad, board, exe, pcb, steps, log, report):
    """Save the board in KiCad, run the steps, reload the board if the drawing changed it.
    Returns the summary text (warnings and files written); FabError when a step fails.

    `board` is the document the window was opened on: it is saved and reloaded, never "whichever
    board KiCad has open now" (another project may be open by now). When `pcb` is no longer open,
    FabError and nothing is changed. When it closes during the run, the run goes on to the end and
    only the reload is skipped (the user's decision: a running Generate finishes first).

    Runs in the window's worker thread. kipy needs no marshalling for that: it talks over one
    pynng Req0 socket with no thread affinity and no locks, and only this thread uses the
    socket while the window is busy (every window button is disabled; the main thread only
    runs wx). board.revert already ran in a worker thread before the window existed."""
    from fabspec import package
    from fabspec.runner import Cli

    def say(line):
        log.append(line)
        report(line)

    if not board_still_open(kicad, pcb):
        raise FabError(f"{pcb.name} is no longer open in KiCad, so nothing was saved or changed. "
                       "Open the board in the PCB editor and start FabSpec again.")
    say("Saving the board in KiCad...")
    gone = lambda: board_still_open(kicad, pcb)             # the short-timeout connection
    board = generate_board(board, log)                      # save and reload on the long-timeout one
    state = _until_not_busy(board.save, gone, say)
    if state == CLOSED:
        raise FabError(f"{pcb.name} is no longer open in KiCad, so nothing was saved or changed. "
                       "Open the board in the PCB editor and start FabSpec again.")
    if state == TIMED_OUT:
        raise FabError(f"KiCad did not answer the save within {GENERATE_TIMEOUT_MS // 1000} s, so it may or may not have "
                       "saved the board. The drawing was not written, nothing of ours was changed. Wait until KiCad is "
                       "idle, check the board there, then press Generate again.")
    if state == STILL_BUSY:
        raise FabError("KiCad stayed busy and could not save the board, so nothing was saved or changed. Close any "
                       "menu or dialog open in KiCad, wait until it is idle, then press Generate again.")
    start = time.time()
    notes = []

    def reload():
        """Reload the board in KiCad after the drawing was written into the file.  The project may have
        been closed meanwhile (the user's decision: Generate then finishes anyway): the remaining steps
        read the file on disk, so skip the reload, say so, and carry on.  A board seen closed gets no
        reload request.  KiCad still busy after the wait: the run goes on too, and the user is told to
        File > Revert, because a save from KiCad would overwrite the new drawing."""
        if board_still_open(kicad, pcb):
            try:
                state = _until_not_busy(board.revert, gone, say)
                if state == DONE:
                    return
                if state in (STILL_BUSY, TIMED_OUT):
                    why = (f"KiCad stayed busy and did not reload {pcb.name}." if state == STILL_BUSY else
                           f"KiCad did not confirm the reload of {pcb.name} (no reply in {GENERATE_TIMEOUT_MS // 1000} s).")
                    say("KiCad did not reload the board (see the warning at the end).")
                    notes.append(f"{why} The file on disk has the new drawing. In the PCB editor use File > "
                                 "Revert before you edit the board: saving from KiCad would overwrite the new drawing.")
                    return
            except Exception:
                if board_still_open(kicad, pcb):            # still open, so the reload really failed
                    raise
        say(f"{pcb.name} was closed in KiCad during Generate, so it was not reloaded; "
            "the file on disk has the new drawing.")

    warnings = package.run(pcb, Cli(exe), steps, on_board_written=reload, report=say)
    warnings = list(warnings or []) + notes
    files = changed_files(pcb, start)
    log.append("Done.")
    log += [f"warning: {w}" for w in warnings or []]
    return summary_text(warnings, files)


def _create_draft(pcb, toml, preset, log):
    """Write a starter fab_drawing.toml for `pcb` from the preset id; never overwrites."""
    from fabspec import draft
    text = draft.draft(pcb, preset, datetime.date.today().isoformat(), log.append)
    toml.parent.mkdir(exist_ok=True)
    try:
        with open(toml, "x", encoding="utf-8", newline="") as f:
            f.write(text)
    except FileExistsError:
        raise FabError(f"{toml.parent.name}/{toml.name} already exists; the draft will not "
                       "overwrite it. Move or delete it to start again.")
    log.append(f"wrote {toml}")


_APP = None  # keeps the wx.App alive for the whole run


def _action(kind, log, ctx):
    global _APP
    import wx
    from fabspec import gui
    _APP = wx.App.Get() or gui.make_app()
    kicad, board, pcb = _connect()
    if not single.acquire(single.key_for(pcb)):         # FabSpec is already open for this board
        single.raise_open(single.window_title(pcb), _message)
        return                                          # ctx["pcb"] stays None: no log line for a no-op click
    ctx["pcb"] = pcb
    log.append(f"action {kind} on {pcb}")
    exe = preflight(pcb, kicad.get_kicad_binary_path)
    toml = pcb.parent / "fabrication" / "fab_drawing.toml"
    facts = board_facts_ipc(board, pcb, log)

    def generate(outputs, report):
        # the window's "Open log" button opens fabspec.log as soon as this returns or raises,
        # so this run's lines are written here, not at the end of the whole action
        try:
            return _run_package(kicad, board, exe, pcb, steps_for(outputs), log, report)
        except FabError as e:
            log.append(f"error: {e}")
            raise
        except Exception:
            log.append(traceback.format_exc())
            raise
        finally:
            write_log(pcb, log)
            del log[:]                  # written: run_action must not write them again

    create_draft = None if toml.exists() else (lambda preset: _create_draft(pcb, toml, preset, log))
    gui.fabspec_window(None, pcb, toml, facts=facts, cli_exe=exe, generate=generate, create_draft=create_draft,
                       read_facts=lambda: board_facts_ipc(board, pcb, log),
                       board_open=lambda: board_still_open(kicad, pcb))


def run_action(kind):
    """Entry point for action_fabspec.py. Never raises: problems become a message box."""
    log, ctx = [], {"pcb": None}
    try:
        if kind not in ACTIONS:
            raise FabError(f"unknown action {kind!r}")
        _action(kind, log, ctx)
        if ctx["pcb"] and log:          # nothing left if generate() already wrote it
            write_log(ctx["pcb"], log)
    except FabError as e:
        log.append(f"error: {e}")
        _fail(str(e), log, ctx["pcb"])
    except Exception as e:
        log.append(traceback.format_exc())
        _fail(f"Unexpected error: {type(e).__name__}: {e}\n\nDetails are in fabrication/fabspec.log.",
              log, ctx["pcb"])


def _fail(text, log, pcb):
    """Show the error, log everything and open the log."""
    path = write_log(pcb, log) if pcb else None
    _message(text, error=True)
    if path:
        try:
            open_path(path)
        except Exception:
            pass
