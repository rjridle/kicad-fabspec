"""gui.py -- the wx windows: the FabSpec window (spec, outputs, Generate), progress

wx is imported here only (fabspec.spec holds all the logic and is headless).  `SpecDialog`
is a paged dialog like KiCad's Board Setup (a `wx.Treebook`: Standard and preset, Materials and
finish, Vias and holes, Other, Notes, Drawing elements) with OK, Cancel and Apply, on a drawing
toml's `[spec]` table; saving writes that table (`spec.write_spec`) and the draft's sample items
that ticking a drawing element switched on (`spec.DrawText`).  Every field is a drop-down of the valid
choices (or the suggested values; a check box or text box where there are none) with Custom last, a
unit label, a "Keep on preset change" box, and, when the preset requires the value, an Override box.  A
field that follows another (`follows` in options.toml: the finish specification follows the
finish) is disabled too, showing the value it follows to, until its Override box is ticked.  A
field the board states is disabled and shows the board's value and where it is set.  Choices that
would contradict another setting are not offered, and OK, Apply and Generate are disabled while the
spec still contradicts itself.  The Drawing elements page shows the sheet as the settings would draw it
(`fabspec.preview`, plotted by kicad-cli in a worker thread about 1.5 s after the last change,
the old picture kept meanwhile) beside the element tree; "Enlarge" or a double click opens it in
a resizable window with zoom and pan.  While the drawing warns that an older stack-up meets the drill
table, "Move stack-up" appears beside Refresh preview: one question, then `older_stackup.fix_file`
makes the edit FORMAT.md describes.  `make_app` creates the wx.App in KiCad's own light or dark theme.
`fabspec_window` is the one window for everything: the same pages and preview plus a last Outputs
page (which outputs to make; the zip forces the fab drawing PDF, the Gerbers and the schematic on,
grayed out), Generate on the bottom left and OK, Cancel and Apply on the right.  Generate saves the
[spec] if it changed, asks once per window, then calls `generate(outputs, report)` in a worker
thread while the window stays open (progress bar, the report lines in the message box, every
button off, closing asks first); the summary or the error follows, with "Open log" after a
failure.  "Open PDF" beside Generate lists the PDFs that exist for the board (fab drawing, assembly
drawing, schematic) and opens the chosen one in the system's viewer; nothing opens by itself.
Without a drawing file and with `create_draft` given the window opens in draft mode: a
banner, only the Standard and preset page works, "Create draft" calls `create_draft(preset)`
and the window then loads the file it wrote.
The title names the board (`FabSpec — <board file>`; `single.window_title` repeats it).  With
`board_open` the window closes by itself when its project is closed in KiCad (decision and its tests:
fabspec/closing.py).
`progress` runs work in a thread behind a pulsing wx.ProgressDialog.

Usage:
  from fabspec import gui
  app = gui.make_app()                                  # once, before any window
  gui.fabspec_window(parent, pcb, toml, facts=None, cli_exe=None, generate=fn, create_draft=fn, read_facts=fn, board_open=fn)  # returns when closed
  with gui.progress(parent, "Packaging") as p: p.run(work, report=p.report)

Outputs:
  fabspec_window: OK and Apply (and Generate, when the settings changed) rewrite only the [spec]
  table of toml and the sample items switched on in the window (creating the file if needed); Move
  stack-up edits only the stack-up's lines of toml; the preview writes only to temporary scratch
  files, never to the board; `generate(outputs, report) -> summary text` raises FabError on failure and
  may call report(line) from its thread; `create_draft(preset_id)` writes the file (never
  overwrites).  Nothing is printed.  Raises FabError for a library or file that cannot be read.

Library: imported by ui.py; needs wx (KiCad's own, or any wxPython 4.2+)
"""
import contextlib
import difflib
import json
import re
import threading
import time
from pathlib import Path

import wx

from . import FabError, closing, older_stackup, preview, runner, spec

OUTPUT_HELP = {
    "fab_pdf": "Writes the drawing sheets into the board, then plots them to a PDF in the fabrication folder.",
    "gerbers": "The Gerber and drill files, and the IPC-D-356 netlist for the bare-board electrical test, that the "
               "board manufacturer needs, in the fabrication folder.",
    "schematic": "The schematic as a PDF in the fabrication folder.",
    "zip": "One zip of the files to send to the manufacturer. It needs the fab drawing PDF, the Gerbers and "
           "the schematic, so it turns those three on.",
    "assembly": "The assembly drawing as a PDF in the fabrication folder.",
}
WATCH_MS = 2000                          # how often the window asks KiCad whether its board is still open
GENERATE_TIP = ("Save the settings, then make the ticked outputs: the board is saved in KiCad, the drawing "
                "is written into it and the board is reloaded.")
DRAFT_BANNER = "This board has no fabrication drawing yet. Choose a preset, then Create draft."
DRAFTED_BANNER = ("The draft is made. Look for the TODO items in the drawing (datums, feature control frames, "
                  "hole tags) and fill them in; FORMAT.md in the FabSpec plugin folder describes the drawing file.")
SOURCE_LABEL = {"values": "Set by you", "preset": "From the preset", "sets": "Follows another choice",
                "board": "From Board Setup", "unset": "Not set in Board Setup", "default": "Default"}
SOURCE_SHORT = {"values": "Set", "preset": "Preset", "sets": "Linked", "board": "Board Setup",
                "unset": "Not set", "default": "Default"}
NOT_SET = "Not set in Board Setup"
CHECK_FAILED = "check failed: "


def plain_error(err):
    """An error from drawing the sheet or running Generate, in words the window's user can act on.
    A failed `checks` entry of the drawing file (the draft writes one that freezes a value read from
    Board Setup, such as the thickness) says what failed and what to do about it."""
    if err.startswith(CHECK_FAILED):
        return (f"A check in the drawing file fails: {err[len(CHECK_FAILED):]}. The drawing was made for a board "
                "that said something else (Board Setup changed since). Put Board Setup back, or edit that check "
                "and the labels that repeat the old value in fabrication/fab_drawing.toml.")
    return err


UNSET_PREVIEW = "Board Setup leaves settings unset (the messages under the pages list them)."
SAVE_FIRST = ("Board Setup has changes that are not saved in the board file. Save the board in KiCad, then press "
              "Refresh preview.")
OUTPUT_LABEL = {
    "fab_pdf": "Fab drawing PDF (the plotted drawing sheets)",
    "gerbers": "Gerbers and drill files",
    "schematic": "Schematic PDF",
    "zip": "Fab package zip (forces the fab PDF, Gerbers and schematic on)",
    "assembly": "Assembly drawing PDF",
}
PAGES = (("Standard and preset", ("standards",)), ("Materials and finish", ("materials",)),
         ("Vias and holes", ("vias", "holes")), ("Other", ("other",)))
TAB_TITLES = {tab: title for title, tabs in PAGES for tab in tabs}
KEEP_LABEL = "Keep on preset change"
KEEP_TIP = "Keep this value when you change the preset"
OVERRIDE_PRESET_TIP = ("The preset requires this value. Tick Override to change it; the override is saved "
                       "in the drawing file and listed in the summary of every run.")
OVERRIDE_FOLLOWS_TIP = ("This follows {field}. Tick Override to choose another value or type one "
                        "(Custom…); untick it and the value follows {field} again.")
CUSTOM = "Custom…"
APP_THEMES = {0: "light", 1: "dark", 2: "auto"}      # KiCad's APP_THEME enum (appearance.app_theme)

# KiCad's text escapes (the set in KiCad 10's kicommon), shown as KiCad draws them
KICAD_ESCAPES = {"backslash": "\\", "bar": "|", "colon": ":", "comma": ",", "dblquote": '"',
                 "gt": ">", "lt": "<", "return": " ", "slash": "/", "tab": " "}


def kicad_text(text):
    """`text` with KiCad's `{dblquote}`-style escapes replaced by what KiCad draws (preview, choice labels)."""
    return re.sub(r"\{([a-z]+)\}", lambda m: KICAD_ESCAPES.get(m.group(1), m.group(0)), text)


def kicad_theme():
    """KiCad's own theme setting: "light", "dark" or "auto" (follow the system, also when the
    setting cannot be read)."""
    try:
        with open(runner.kicad_config_dir() / "kicad_common.json", encoding="utf-8") as fh:
            return APP_THEMES.get(json.load(fh).get("appearance", {}).get("app_theme", 2), "auto")
    except (FabError, OSError, ValueError, AttributeError):
        return "auto"


def make_app():
    """-> a wx.App in KiCad's theme (`appearance.app_theme` in kicad_common.json).  Call it before
    any window exists.  `wx.App.SetAppearance` (wx 3.3) does the work on Windows, macOS and GTK;
    where it is missing the system look is kept."""
    app = wx.App(False)
    kind = getattr(getattr(wx.App, "Appearance", None), "Dark", None)
    if kind is not None:
        app.SetAppearance({"light": wx.App.Appearance.Light, "dark": wx.App.Appearance.Dark}.get(
            kicad_theme(), wx.App.Appearance.System))
    return app


def is_dark():
    """True when the app is drawn in a dark theme."""
    try:
        return wx.SystemSettings.GetAppearance().IsDark()
    except AttributeError:
        return False


def _error_tint():
    return wx.Colour(120, 40, 40) if is_dark() else wx.Colour(255, 205, 205)


# ---------------------------------------------------------------- note dependencies (Notes page)
_CITE = re.compile(r"note\[([^\]]*)\]")
_CITE_ID = re.compile(r"""['"]([^'"]+)['"]""")


def note_kids(lib, nid):
    """-> ids of the notes under `nid` (its children, theirs, ...), whatever their group."""
    out, todo = [], [nid]
    while todo:
        cur = todo.pop()
        for k in lib.notes:
            if k["parent"] == cur and k["id"] not in out:
                out.append(k["id"])
                todo.append(k["id"])
    return out


def drawing_cites(s, data):
    """-> [(cited ids, element label, first cell of the table row or "")] for each `note[...]` citation in
    the items the drawing prints (an item of an element that is switched off prints nothing)."""
    from .drawing import _item_texts
    off, out = spec.elements_off(s), []
    for sh in ("sheet1", "sheet2"):
        for it in (data or {}).get(sh, []):
            g = it.get("group")
            if g in off:
                continue
            label = spec.element_label(s.lib, g) if g else "Items without an element"
            for t in _item_texts(it):
                for m in _CITE.finditer(t) if isinstance(t, str) else ():
                    row = next((r for r in it.get("rows", []) if t in r), None)
                    out.append((tuple(_CITE_ID.findall(m[1])), label, str(row[0]) if row else ""))
    return out


def cite_lock(s, nid, cites):
    """-> why shown note `nid` cannot be unticked because the drawing cites it, "" if it can: after it and its
    child notes go, no note of a citation that names it is left printing."""
    gone = {nid, *note_kids(s.lib, nid)}
    for ids, label, where in cites:
        if nid in ids and not any(i not in gone and s.note_on.get(i) for i in ids):
            return f"Locked: the {label} cites it" + (f" ({_where(where)})" if where else "")
    return ""


def _where(cell):
    """A table row, named by its first cell without the `{...}` expressions."""
    return "row \"" + re.sub(r"\{[^{}]*\}", "", cell).strip(" ,") + "\""


def note_hover(s, nid, tab_titles, switches_off):
    """-> the lines of a note's hover text on what it depends on and what depends on it: "Goes with" (its
    parent note, its drawing elements), "Shown while" (its `when`), "Refers to" (`{note:}` in its text),
    "Alternative to", and, for a shown note that can be unticked, "Unticking this also switches off"."""
    lib, n, out = s.lib, s.lib._note[nid], []
    with_ = ([f"note '{spec.note_title(lib, n['parent'])}'"] if n["parent"] else []) + \
        [spec.element_label(lib, e) for e in n.get("elements", [])]
    if with_:
        out.append("Goes with: " + ", ".join(with_) + ".")
    if nid in lib._when:
        out.append("Shown while: " + spec.describe_when(lib, nid, tab_titles) + ".")
    refs = [ref for ref, users in s.note_refs.items() if nid in users and ref != nid]
    if refs:
        out.append("Refers to: " + ", ".join(f"'{spec.note_title(lib, u)}'" for u in refs) + ".")
    alts = [o["id"] for o in lib.notes if o["id"] != nid and o["parent"] == n["parent"] and o["order"] == n["order"]]
    if alts:
        out.append("Alternative to: " + ", ".join(f"'{spec.note_title(lib, a)}'" for a in alts) + ".")
    if switches_off:
        out.append("Unticking this also switches off: " + ", ".join(spec.note_title(lib, k) for k in switches_off) + ".")
    return out


def goes_off_with(s, nid):
    """-> ids of the shown notes that unticking `nid` also switches off: the notes under it, and, when it is
    paired with a drawing element, the notes paired with that element and the elements under it."""
    lib, gone = s.lib, [nid, *note_kids(s.lib, nid)]
    eid = lib.pair_el.get(nid)
    if eid:
        els = {eid} | spec._descendants(lib, eid)
        for o in lib.notes:
            if lib.pair_el.get(o["id"]) in els and o["id"] not in gone:
                gone += [o["id"], *note_kids(lib, o["id"])]
    return [g for g in dict.fromkeys(gone[1:]) if s.note_on.get(g)]


def _set_wrapped(label, text, width):
    """Set a label's text broken into lines of at most `width` pixels. StaticText.Wrap
    does nothing for a label set while its page was disabled, so the lines are broken here."""
    lines, line = [], ""
    for word in text.split():
        if line and label.GetTextExtent(f"{line} {word}").width > width:
            lines.append(line)
            line = word
        else:
            line = f"{line} {word}".strip()
    label.SetLabel("\n".join(lines + [line]))
    label.InvalidateBestSize()


def _grey(widget):
    widget.SetForegroundColour(wx.SystemSettings.GetColour(wx.SYS_COLOUR_GRAYTEXT))


def _bold(widget, on=True):
    f = widget.GetFont()
    f.SetWeight(wx.FONTWEIGHT_BOLD if on else wx.FONTWEIGHT_NORMAL)
    widget.SetFont(f)


TIP_DELAY = 0.45        # seconds the pointer rests on a control before its hover text shows
TIP_WIDTH = 520         # widest hover text, in pixels
TIP_POLL = 70           # milliseconds between looks at the pointer


class HoverTips(wx.Timer):
    """The hover text of every control, drawn here instead of by Windows.  A native tooltip is
    taken down by the system after at most 32.767 s (its auto-pop time is a 16-bit number), whatever
    wx asks for; this one stays while the pointer is on the control and goes when the pointer leaves
    it, with no timeout.  A look at the pointer every `TIP_POLL` ms decides: the control under it
    (`tip_text` of it, or of the native control it is part of), how long the pointer has rested there,
    and whether a button is down (a click hides the text until the pointer has left the control).
    The popup is a window of its own that never takes the focus, coloured like a KiCad (Windows)
    tooltip in the light and the dark theme."""

    def __init__(self):
        super().__init__()
        self.pop = self.label = self.inner = self.owner = None
        self.shown = ""                                  # the text on show
        self.cand = self.last = None                     # the control the pointer rests on, and where
        self.since = 0.0
        self.hold = None                                 # a click hid this one's text; back after the pointer leaves

    # -- what is under the pointer
    @staticmethod
    def find(pos):
        """-> the control with hover text that the pointer at `pos` is on, else None.  A native
        part of a control (a spin box's text field) counts as the control; a panel does not pass
        its text on to the controls on it."""
        w = wx.FindWindowAtPoint(pos)
        while w:
            if isinstance(w, wx.PopupWindow):
                return None
            if tip_text(w):
                return w
            if isinstance(w, (wx.Panel, wx.TopLevelWindow)):
                return None
            w = w.GetParent()
        return None

    # -- the look at the pointer
    def Notify(self):
        if not [t for t in wx.GetTopLevelWindows() if t is not self.pop]:
            self.hide()
            self.Stop()                                  # the next hover text started starts it again
            return
        self.look(wx.GetMousePosition(), time.monotonic(),
                  wx.GetActiveWindow() is not None, wx.GetMouseState())

    def look(self, pos, now, active, mouse):
        """One look: `pos` the pointer, `now` the time, `active` whether the app is the one in front,
        `mouse` the wx.MouseState."""
        under = self.find(pos) if active else None
        if self.hold is not None:
            if under is self.hold:
                under = None
            else:
                self.hold = None
        if under is not None and (mouse.LeftIsDown() or mouse.RightIsDown() or mouse.MiddleIsDown()):
            self.hold, under = under, None
        if under is not self.owner:
            self.hide()
        if under is None:
            self.cand = None
            return
        text = tip_text(under)
        if under is self.owner:
            if text != self.shown:
                self.show(under, text, pos)
            return
        if under is not self.cand or max(abs(pos.x - self.last.x), abs(pos.y - self.last.y)) > 3:
            self.cand, self.since, self.last = under, now, pos
        elif now - self.since >= TIP_DELAY:
            self.show(under, text, pos)

    # -- the popup
    def colours(self):
        if is_dark():
            return wx.Colour(43, 43, 43), wx.Colour(255, 255, 255), wx.Colour(96, 96, 96)
        return wx.Colour(255, 255, 255), wx.Colour(0, 0, 0), wx.Colour(118, 118, 118)

    def show(self, w, text, pos):
        try:
            top = wx.GetTopLevelParent(w)
            if self.pop is not None and (not self.pop or self.pop.GetParent() is not top):
                if self.pop:
                    self.pop.Destroy()
                self.pop = None
            bg, fg, edge = self.colours()
            if self.pop is None:
                self.pop = wx.PopupWindow(top, wx.BORDER_NONE)
                self.inner = wx.Panel(self.pop, pos=(1, 1))
                self.label = wx.StaticText(self.inner, label="", pos=(7, 5))
            self.pop.SetBackgroundColour(edge)
            self.inner.SetBackgroundColour(bg)
            self.label.SetBackgroundColour(bg)
            self.label.SetForegroundColour(fg)
            self.label.SetFont(w.GetFont())
            self.label.SetLabel(text)
            self.label.Wrap(TIP_WIDTH)
            size = self.label.GetBestSize()
            self.label.SetSize(size)
            inner = wx.Size(size.width + 14, size.height + 10)
            self.inner.SetSize(inner)
            full = wx.Size(inner.width + 2, inner.height + 2)
            self.pop.SetSize(full)
            area = wx.Display(max(wx.Display.GetFromPoint(pos), 0)).GetClientArea()
            x, y = pos.x + 14, pos.y + 22
            if x + full.width > area.right:
                x = max(area.left, area.right - full.width)
            if y + full.height > area.bottom:
                y = max(area.top, pos.y - 8 - full.height)
            self.pop.SetPosition((x, y))
            self.pop.Show()
            self.pop.Raise()
        except RuntimeError:                              # the window it hung on is gone
            self.pop = None
            self.owner = None
            return
        self.owner, self.shown = w, text

    def hide(self):
        if self.pop:
            self.pop.Hide()
        self.owner, self.shown = None, ""


_hover = None


def tip_text(widget):
    """The hover text set on `widget` by `_tip`, "" if none."""
    return getattr(widget, "_hover_tip", "") if widget else ""


def _tip(text, *widgets):
    """Set the hover text of each widget (none when `text` is empty).  It stays while the pointer is
    on the widget; see HoverTips."""
    global _hover
    for w in widgets:
        w._hover_tip = str(text or "")
    if _hover is None:
        _hover = HoverTips()
    if not _hover.IsRunning():
        _hover.Start(TIP_POLL)


def _l(s):
    """A label with `&` escaped for wx."""
    return str(s).replace("&", "&&")


def _pretty(group):
    return group.replace("_", " ").capitalize()


def _number(text):
    try:
        v = float(text)
    except ValueError:
        return None
    return int(v) if v.is_integer() and "." not in text and "e" not in text.lower() else v


def _same(a, b):
    return a == b or str(a) == str(b)


class TextDialog(wx.Dialog):
    """A multi-line text entry with a hint line."""

    def __init__(self, parent, title, text, hint=""):
        super().__init__(parent, title=title, style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER)
        box = wx.BoxSizer(wx.VERTICAL)
        if hint:
            h = wx.StaticText(self, label=hint)
            h.Wrap(560)
            box.Add(h, 0, wx.ALL, 8)
        self.ctl = wx.TextCtrl(self, value=text, style=wx.TE_MULTILINE, size=(580, 150))
        box.Add(self.ctl, 1, wx.EXPAND | wx.LEFT | wx.RIGHT, 8)
        box.Add(self.CreateStdDialogButtonSizer(wx.OK | wx.CANCEL), 0, wx.EXPAND | wx.ALL, 8)
        self.SetSizerAndFit(box)

    def value(self):
        return " ".join(self.ctl.GetValue().split("\n")).strip()


class DiffDialog(wx.Dialog):
    """Shows a unified diff and asks to confirm."""

    def __init__(self, parent, title, message, diff):
        super().__init__(parent, title=title, style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER)
        box = wx.BoxSizer(wx.VERTICAL)
        m = wx.StaticText(self, label=message)
        m.Wrap(760)
        box.Add(m, 0, wx.ALL, 8)
        t = wx.TextCtrl(self, value=diff, style=wx.TE_MULTILINE | wx.TE_READONLY | wx.HSCROLL, size=(780, 360))
        t.SetFont(wx.Font(wx.FontInfo(9).Family(wx.FONTFAMILY_TELETYPE)))
        box.Add(t, 1, wx.EXPAND | wx.LEFT | wx.RIGHT, 8)
        box.Add(self.CreateStdDialogButtonSizer(wx.OK | wx.CANCEL), 0, wx.EXPAND | wx.ALL, 8)
        self.FindWindowById(wx.ID_OK).SetLabel("Replace the notes")
        self.SetSizerAndFit(box)


class SaveBeforeClosing(wx.Dialog):
    """KiCad's "save changes before closing" question: buttons at the bottom right.  `.choice` is
    "save" or "discard"; without `can_save` only Discard changes is offered."""

    def __init__(self, parent, name, can_save):
        super().__init__(parent, title="FabSpec", style=wx.CAPTION | wx.STAY_ON_TOP)
        self.choice = "save" if can_save else "discard"     # no close box: only a button answers
        box = wx.BoxSizer(wx.VERTICAL)
        head = wx.StaticText(self, label=f"Save changes to '{name}' before closing?" if can_save
                             else f"The settings contradict themselves, so they cannot be saved to '{name}'.")
        _bold(head)
        body = wx.StaticText(self, label="The KiCad project was closed. If you don't save, your changes will be "
                             "permanently lost." if can_save else "The KiCad project was closed. The window "
                             "closes and your changes are permanently lost.")
        head.Wrap(460)
        body.Wrap(460)
        box.Add(head, 0, wx.ALL, 12)
        box.Add(body, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM, 12)
        row = wx.BoxSizer(wx.HORIZONTAL)
        row.AddStretchSpacer(1)
        discard = wx.Button(self, wx.ID_NO, "Discard changes")
        _tip("Close the window and throw away the changes made in it; the drawing file stays as it is", discard)
        row.Add(discard, 0, wx.RIGHT, 8)
        discard.Bind(wx.EVT_BUTTON, lambda e: self._done("discard"))
        if can_save:
            save = wx.Button(self, wx.ID_SAVE, "Save")
            _tip("Save the changes to the drawing file, then close the window", save)
            save.Bind(wx.EVT_BUTTON, lambda e: self._done("save"))
            save.SetDefault()
            row.Add(save, 0)
        else:
            discard.SetDefault()
        box.Add(row, 0, wx.EXPAND | wx.ALL, 12)
        self.SetSizerAndFit(box)
        self.SetEscapeId(wx.ID_NONE)

    def _done(self, choice):
        self.choice = choice
        self.EndModal(wx.ID_SAVE)


# ---------------------------------------------------------------- one option's row
class OptionRow:
    """The widgets of one option on a page: label, drop-down (or check box or text box), unit,
    a Keep box, a "required by the preset" marker with Override, and where the value comes from."""

    def __init__(self, dlg, panel, grid, opt):
        self.dlg, self.opt, self.kind = dlg, opt, opt["type"]
        self.oid = opt["id"]
        self.items = None                      # [(value, label)] now in the drop-down
        self.want_custom = False
        self.custom_ok = opt.get("custom", True) is not False
        self.suggest = [self._suggestion(x) for x in opt.get("suggest", [])] if self.kind != "choice" else []
        self.label = wx.StaticText(panel, label=_l(opt["label"]))
        self.label.Wrap(200)                                    # a long name wraps instead of widening the page
        cell = wx.BoxSizer(wx.HORIZONTAL)
        self.choice = self.check = self.text = None
        if self.kind == "bool":
            self.check = wx.CheckBox(panel)
            self.check.Bind(wx.EVT_CHECKBOX, self.on_check)
            cell.Add(self.check, 0, wx.ALIGN_CENTER_VERTICAL)
        else:
            if self.kind == "choice" or self.suggest:
                self.choice = wx.Choice(panel)
                self.choice.Bind(wx.EVT_CHOICE, self.on_choice)
                self.choice.SetMinSize((190, -1))              # shrinks, so the right-hand column is not clipped
                cell.Add(self.choice, 1, wx.EXPAND)
            self.text = wx.TextCtrl(panel)
            self.text.Bind(wx.EVT_TEXT, self.on_text)
            if self.kind == "number":
                self.text.SetMinSize((80, -1))
            cell.Add(self.text, 1 if self.kind == "text" or self.choice else 0, wx.ALIGN_CENTER_VERTICAL | wx.LEFT,
                     6 if self.choice else 0)
        self.unit = wx.StaticText(panel, label=_l(opt.get("unit", "")))
        cell.Add(self.unit, 0, wx.ALIGN_CENTER_VERTICAL | wx.LEFT, 6 if opt.get("unit") else 0)
        self.keep = wx.CheckBox(panel, label=KEEP_LABEL)
        self.keep.Bind(wx.EVT_CHECKBOX, self.on_keep)
        self.req = wx.StaticText(panel, label="Required")
        self.ovr = wx.CheckBox(panel, label="Override")
        self.ovr.Bind(wx.EVT_CHECKBOX, self.on_override)
        self.src = wx.StaticText(panel, label="")
        _grey(self.src)
        status = wx.BoxSizer(wx.VERTICAL)
        status.Add(self.req, 0)
        status.Add(self.ovr, 0)
        status.Add(self.src, 0)
        self.status = status
        grid.Add(self.label, 0, wx.ALIGN_CENTER_VERTICAL)
        self.reason = wx.StaticText(panel, label="")          # why a field that nothing uses is disabled
        _grey(self.reason)
        col = wx.BoxSizer(wx.VERTICAL)
        col.Add(cell, 0, wx.EXPAND)
        col.Add(self.reason, 0, wx.TOP, 3)
        col.Show(self.reason, False)
        self.col = col
        grid.Add(col, 1, wx.EXPAND)
        grid.Add(self.keep, 0, wx.ALIGN_CENTER_VERTICAL)
        grid.Add(status, 0, wx.ALIGN_CENTER_VERTICAL)
        self.cell = cell
        self.ctls = [w for w in (self.choice, self.check, self.text) if w is not None]

    @staticmethod
    def _suggestion(x):
        if isinstance(x, dict):
            return x["value"], str(x.get("label", x["value"])), str(x.get("cite", ""))
        return x, str(x), ""

    # ------------------------------------------------------------ events
    def on_check(self, _evt=None):
        if not self.dlg.busy:
            self._change(self.check.GetValue())

    def on_choice(self, _evt=None):
        d = self.dlg
        if d.busy:
            return
        value = self.items[self.choice.GetSelection()][0]
        if self.kind == "choice":
            if value == "custom":
                self._change("custom", custom=self.text.GetValue() or d.spec.custom.get(self.oid, ""))
                wx.CallAfter(self.text.SetFocus)
            else:
                self._change(value)
        elif value == "custom":
            self.want_custom = True
            d.refresh()
            wx.CallAfter(self.text.SetFocus)
        else:
            self.want_custom = False
            self._change(value)

    def on_text(self, _evt=None):
        d = self.dlg
        if d.busy:
            return
        text = self.text.GetValue()
        if self.kind == "choice":
            self._change("custom", custom=text)
            return
        value = _number(text) if self.kind == "number" else text
        self.text.SetBackgroundColour(wx.NullColour if value is not None else _error_tint())
        self.text.Refresh()
        if value is not None:
            self._change(value)

    def on_keep(self, _evt=None):
        d = self.dlg
        if not d.busy:
            d.apply(lambda: (spec.set_lock(d.lib, d.table, d.facts, self.oid, self.keep.GetValue()), []))

    def on_override(self, _evt=None):
        d = self.dlg
        if d.busy:
            return
        on = self.ovr.GetValue()
        if spec.followed_field(d.spec, self.oid):          # a field that follows another: its value by hand
            d.apply(lambda: (spec.set_by_hand(d.lib, d.table, d.facts, self.oid, on), []))
        else:
            d.apply(lambda: (spec.set_override(d.table, self.oid, on), []))

    def _change(self, value, custom=None):
        d = self.dlg
        d.apply(lambda: spec.change_value(d.lib, d.table, d.facts, self.oid, value, custom))

    # ------------------------------------------------------------ state
    def _tip_text(self, hidden=()):
        o = self.opt
        parts = [o.get("help", "")]
        if hidden:
            parts.append("Not offered with the other settings:\n" + "\n".join(f"- {h['label']}: {h['reason']}"
                                                                           for h in hidden))
        for _, label, cite in self.suggest:
            if cite:
                parts.append(f"{label}: {cite}")
        if o.get("cite"):
            parts.append(f"Source: {o['cite']}")
        parts.append(f"Name in the toml file: {self.oid}")
        return "\n\n".join(p for p in parts if p)

    def sync(self):
        d, s, oid = self.dlg, self.dlg.spec, self.oid
        val = s.values[oid]
        board = s.source[oid] in spec.BOARD_OWNED          # Board Setup is its only source: always locked
        unset = s.source[oid] == "unset"
        required = oid in s.required
        follows = spec.followed_field(s, oid)                  # the field it follows until set by hand
        by_hand = s.source[oid] == "values"
        free = (not required or oid in s.overridden or oid in s.locked) and (not follows or by_hand)
        why = "" if board else s.unused.get(oid, "")           # no shown note uses it
        enabled = free and not board and not why
        hidden = []
        if unset:                                              # shown as such, never editable
            if self.choice is not None:
                self._set_items([("unset", NOT_SET)], "unset")
                self._show_text(False, "")
            else:
                self._show_text(True, NOT_SET)
                self.text.SetBackgroundColour(wx.NullColour)
        elif self.kind == "bool":
            self.check.SetValue(bool(val))
        elif self.kind == "choice":
            opts = ([dict(value=c["value"], label=str(c.get("label", c["value"])), ok=True, reason="")
                     for c in self.opt["choice"]] if board
                    else spec.choice_options(d.lib, d.table, d.facts, oid))
            hidden = [o for o in opts if not o["ok"]]
            items = [(o["value"], o["label"]) for o in opts if o["ok"]]
            if self.custom_ok:
                items.append(("custom", CUSTOM))
            self._set_items(items, val)
            self._show_text(val == "custom", s.custom.get(oid, ""))
        elif self.choice is not None:
            items = [(v, lab) for v, lab, _ in self.suggest]
            match = next((v for v, _ in items if _same(v, val)), None)
            shown = spec.shown_value(self.opt, val)
            if match is None and not self.custom_ok:
                items.append((val, shown))
                match = val
            if self.custom_ok:
                items.append(("custom", CUSTOM))
            custom_on = self.custom_ok and (self.want_custom or match is None)
            self._set_items(items, "custom" if custom_on else match)
            self._show_text(custom_on, shown)
        else:
            self._show_text(True, spec.shown_value(self.opt, val), compare=val)
        if self.opt.get("from_board") == "thickness_in" and board:     # the board's mm fact is used for MM
            self.unit.SetLabel("mm" if s.values.get("thickness_unit") == "mm" else _l(self.opt.get("unit", "")))
        for w in self.ctls:
            w.Enable(enabled)
        self.keep.Show(not board and not why)
        self.keep.SetValue(oid in s.locked)
        self.keep.Enable(free)
        self.req.Show(required and not board and not why)
        self.ovr.Show(bool(required or follows) and not board and not why)
        self.ovr.SetValue(by_hand if follows else oid in s.overridden)
        _tip(OVERRIDE_FOLLOWS_TIP.format(field=d.lib.option(follows)["label"]) if follows
             else OVERRIDE_PRESET_TIP, self.ovr)
        self.col.Show(self.reason, bool(why))                    # shown first: a hidden label does not wrap
        if self.reason.GetLabel().replace("\n", " ") != why:
            _set_wrapped(self.reason, why, 430)                  # long reasons wrap under the field
        hint = s.board_hint.get(oid, "")
        full = SOURCE_LABEL.get(s.source[oid], "")
        if hint and not board:
            full += "; the board does not say"
        self.src.SetLabel("Not used" if why else SOURCE_SHORT.get(s.source[oid], ""))
        tip = self._tip_text(hidden)
        if board:
            if self.opt.get("from_board") in spec.DERIVED_FACTS:
                full = (f"{NOT_SET}. " if unset else "") + \
                    f"FabSpec works this out and it cannot be changed here: {hint}.\n" + \
                    ("Generate and Refresh preview stop until the board has copper layers." if unset else
                     "Change the copper layer count or the via types and it follows.")
            else:
                full = (f"{NOT_SET}. " if unset else "") + \
                    f"Only Board Setup sets this: change it at {hint}, then save the board.\n" + \
                    ("Generate and Refresh preview stop until it is set." if unset else
                     "FabSpec shows what Board Setup says and cannot change it.")
            _tip(f"{full}\n\n{tip}", self.src)
        else:
            if why:
                full = f"{why}. Its value is kept in the file, so it comes back when it is used again."
            _tip(f"{full}\n{hint[:1].upper()}{hint[1:]}." if hint and not why else full, self.src)
        _tip(f"{why}.\n\n{tip}" if why else (f"{full}\n\n{tip}" if board else tip), self.label, *self.ctls)

    def _set_items(self, items, value):
        if items != self.items:
            self.choice.Set([kicad_text(lab) for _, lab in items])
            self.items = items
        idx = next((i for i, (v, _) in enumerate(items) if v == value), -1)
        if self.choice.GetSelection() != idx:
            self.choice.SetSelection(idx)

    def _show_text(self, show, text, compare=None):
        if self.text is None:
            return
        self.cell.Show(self.text, show)
        if show:
            same = (_number(self.text.GetValue()) == compare) if self.kind == "number" and compare is not None \
                else self.text.GetValue() == text
            if not same:
                self.text.ChangeValue(text)
                self.text.SetBackgroundColour(wx.NullColour)


# ---------------------------------------------------------------- the dialog
PREVIEW_LABEL = "Board as last saved, with the settings on these pages"
MOVE_TIP = ("Move the stack-up below the drill table, as FORMAT.md says. It asks first, then changes only the "
            "lines it names in the drawing file.")
MOVE_UNSAVED = ("Save or discard the changes in this window first (Apply): the move writes the drawing file and "
                "would not see them.")
PREVIEW_DELAY = 1500          # ms after the last change before the sheet is drawn again
MAX_BITMAP = 4096             # the widest bitmap drawn from the SVG; a bigger zoom scales it
MIN_ZOOM, MAX_ZOOM = 0.5, 24.0
ZOOM_STEP = 1.25


class SheetView(wx.Panel):
    """One drawing sheet on white paper (as on the PDF), fitted to the panel.  With `interactive`
    the mouse wheel zooms on the pointer and dragging moves the sheet; otherwise a double click
    calls `on_open`.  The bitmap is drawn from the SVG at the size shown, up to MAX_BITMAP wide,
    and scaled past that.  `zoom` 1 is the whole sheet fitted to the panel."""

    def __init__(self, parent, interactive=False, on_open=None, on_zoom=None):
        super().__init__(parent, style=wx.FULL_REPAINT_ON_RESIZE)
        self.SetBackgroundStyle(wx.BG_STYLE_PAINT)
        self.SetMinSize((240, 150))
        self.interactive, self.on_open, self.on_zoom = interactive, on_open, on_zoom
        self.bundle, self.bmp, self.aspect = None, None, 1.5
        self.message = "Not drawn yet"
        self.zoom, self.pan, self.drag = 1.0, [0.0, 0.0], None
        self.later = wx.Timer(self)
        self.SetCursor(wx.Cursor(wx.CURSOR_HAND))
        self.Bind(wx.EVT_PAINT, self._paint)
        self.Bind(wx.EVT_SIZE, self._size)
        self.Bind(wx.EVT_TIMER, self._redraw, self.later)
        self.Bind(wx.EVT_WINDOW_DESTROY, self._destroyed)
        self.Bind(wx.EVT_LEFT_DCLICK, lambda e: self.on_open and not self.interactive and self.on_open())
        if interactive:
            self.Bind(wx.EVT_MOUSEWHEEL, self._wheel)
            self.Bind(wx.EVT_LEFT_DOWN, self._down)
            self.Bind(wx.EVT_LEFT_UP, self._up)
            self.Bind(wx.EVT_MOTION, self._move)
            self.Bind(wx.EVT_MOUSE_CAPTURE_LOST, self._up)

    def _destroyed(self, evt):
        evt.Skip()
        if evt.GetEventObject() is self:
            self.later.Stop()                      # a timer must not outlive its window

    def set_svg(self, data, message=""):
        """Show the SVG `data` (bytes); None shows `message` instead."""
        self.bundle = self.bmp = None
        self.message = message or self.message
        if data:
            m = re.search(rb'width="([\d.]+)mm"\s+height="([\d.]+)mm"', data[:3000])
            self.aspect = float(m.group(1)) / float(m.group(2)) if m else 1.5
            bundle = wx.BitmapBundle.FromSVG(data, wx.Size(1000, max(1, round(1000 / self.aspect))))
            if bundle.IsOk():
                self.bundle = bundle
                self._bitmap()
            else:
                self.message = "The sheet could not be drawn on screen"
        self.Refresh()

    def _shown(self):
        """The paper's x, y, width, height in the panel."""
        cw, ch = self.GetClientSize()
        w = max(10.0, min(cw - 16, (ch - 16) * self.aspect)) * self.zoom
        h = w / self.aspect
        return (cw - w) / 2 + self.pan[0], (ch - h) / 2 + self.pan[1], w, h

    def _bitmap(self):
        want = min(MAX_BITMAP, max(16, round(self._shown()[2])))
        if self.bmp is None or abs(self.bmp.GetWidth() - want) > 2:
            self.bmp = self.bundle.GetBitmap(wx.Size(want, max(1, round(want / self.aspect))))

    def _redraw(self, _evt=None):
        if self.bundle:
            self._bitmap()
        self.Refresh()

    def _size(self, evt):
        evt.Skip()
        self.later.StartOnce(250)

    def _paint(self, _evt):
        dc = wx.AutoBufferedPaintDC(self)
        dc.SetBackground(wx.Brush(self.GetParent().GetBackgroundColour()))
        dc.Clear()
        if not self.bundle:
            dc.SetTextForeground(wx.SystemSettings.GetColour(wx.SYS_COLOUR_GRAYTEXT))
            tw, th = dc.GetTextExtent(self.message)
            cw, ch = self.GetClientSize()
            dc.DrawText(self.message, max(0, (cw - tw) // 2), max(0, (ch - th) // 2))
            return
        x, y, w, h = self._shown()
        gc = wx.GraphicsContext.Create(dc)
        gc.SetInterpolationQuality(wx.INTERPOLATION_BEST)
        gc.SetBrush(wx.WHITE_BRUSH)
        gc.SetPen(wx.Pen(wx.Colour(130, 130, 130)))
        gc.DrawRectangle(x, y, w, h)
        gc.DrawBitmap(self.bmp, x, y, w, h)

    def _changed(self):
        cw, ch = self.GetClientSize()
        _, _, w, h = self._shown()
        mx, my = (w + cw) / 2 - 40, (h + ch) / 2 - 40           # keep some of the sheet in view
        self.pan = [max(-mx, min(mx, self.pan[0])), max(-my, min(my, self.pan[1]))]
        self.later.StartOnce(250)
        self.Refresh()
        if self.on_zoom:
            self.on_zoom(self.zoom)

    def set_zoom(self, zoom, at=None):
        """Zoom to `zoom` (1 = fitted), keeping the point `at` (panel coordinates; default the middle) fixed."""
        zoom = max(MIN_ZOOM, min(MAX_ZOOM, zoom))
        cw, ch = self.GetClientSize()
        ax, ay = (cw / 2, ch / 2) if at is None else (at[0], at[1])
        k = zoom / self.zoom
        self.pan = [ax - cw / 2 - (ax - cw / 2 - self.pan[0]) * k, ay - ch / 2 - (ay - ch / 2 - self.pan[1]) * k]
        self.zoom = zoom
        self._changed()

    def fit(self):
        self.zoom, self.pan = 1.0, [0.0, 0.0]
        self._changed()

    def _wheel(self, evt):
        step = ZOOM_STEP if evt.GetWheelRotation() > 0 else 1 / ZOOM_STEP
        self.set_zoom(self.zoom * step, evt.GetPosition())

    def _down(self, evt):
        self.drag = (evt.GetPosition(), list(self.pan))
        if not self.HasCapture():
            self.CaptureMouse()

    def _up(self, _evt):
        self.drag = None
        if self.HasCapture():
            self.ReleaseMouse()

    def _move(self, evt):
        if self.drag and evt.Dragging():
            (x0, y0), (px, py) = self.drag
            self.pan = [px + evt.GetX() - x0, py + evt.GetY() - y0]
            self._changed()


def _short(msg):
    """The last line of an error message (a kicad-cli failure has the command first), cut to fit."""
    lines = [ln.strip() for ln in str(msg).splitlines() if ln.strip()]
    text = lines[-1] if lines else "unknown error"
    return text if len(text) <= 300 else text[:299] + "…"


class PreviewFeed:
    """The drawing sheets for the dialog.  `snapshot() -> (pcb, toml text, [spec] table)` is what to
    draw now.  Draws one sheet at a time in a worker thread (`preview.render`), a newer request
    for a sheet replacing a queued one; keeps the last image of each sheet; tells the views
    (`.sheet`, `.update()`).  Nothing is drawn until `start()` (the page is first shown)."""

    def __init__(self, snapshot, exe=None, before=None):
        self.snapshot, self.exe = snapshot, exe
        self.before = before                 # called first by a press on "Refresh preview" (the dialog re-reads the board)
        self.gone = ""                       # why Refresh preview is off: the board is no longer open in KiCad, else ""
        self.refuse = ""                     # why nothing is drawn now (Board Setup leaves settings unset), else ""
        self.views = []
        self.gen, self.images, self.sheets = 0, {}, 1        # images: sheet -> (gen, svg bytes)
        self.error = ""
        self.said = ""                       # what the last drawing says about the drawing file (stack-up labels)
        self.meets = False                   # the last drawing warned that the stack-up meets the drill table
        self.move_off = lambda: ""           # why Move stack-up is off now ("" when it is on); the dialog sets these
        self.move = lambda: None             # what Move stack-up does
        self.active = self.closed = self.paused = False
        self.running, self.queued, self.timer, self.last = None, {}, None, None

    def settings(self, table):
        """The dialog's table as it is now: a change makes the images out of date."""
        key = spec.copy_table(table)
        changed = self.last is not None and key != self.last
        self.last = key
        if changed:
            self.stale()

    def stale(self):
        """The images are out of date (the settings or the board facts changed): draw again soon."""
        self.gen += 1
        if self.active:
            if self.timer is None:
                self.timer = wx.CallLater(PREVIEW_DELAY, self.refresh_now)
            else:
                self.timer.Restart(PREVIEW_DELAY)
            self.notify()

    def start(self):
        if not self.active:
            self.active = True
            self.refresh_now()

    def wanted(self):
        return sorted({v.sheet for v in self.views})

    def current(self, sheet):
        img = self.images.get(sheet)
        return bool(img) and img[0] == self.gen

    def status(self):
        if self.refuse:
            return "Not drawn: " + self.refuse
        if self.error:
            return "The preview could not be drawn: " + _short(self.error)
        if self.active and (self.running or self.queued or any(not self.current(s) for s in self.wanted())):
            return "Updating preview…"
        return self.said

    def refresh_now(self, pressed=False):
        """Draw every sheet that is shown again, now.  `pressed`: the user pressed the button, so the
        board is read again first."""
        if pressed and self.before:
            self.before()
        if self.timer:
            self.timer.Stop()
        for sheet in self.wanted():
            self.want(sheet, force=True)

    def want(self, sheet, force=False):
        if not self.active or self.closed or self.paused or (self.current(sheet) and not force):
            return
        if self.refuse:                      # nothing is drawn while Board Setup leaves settings unset
            self.error = ""
            self.notify()
            return
        self.queued[sheet] = (self.gen,) + tuple(self.snapshot())
        self.error = ""
        self._next()
        self.notify()

    def _next(self):
        if self.running or not self.queued:
            return
        sheet = next(iter(self.queued))
        job = self.queued.pop(sheet)
        self.running = sheet
        threading.Thread(target=self._work, args=(sheet, job), daemon=True).start()

    def _work(self, sheet, job):
        gen, pcb, toml_text, table = job
        data, n, err, said = None, 1, "", []
        try:
            edited = preview.edit(pcb, toml_text, table, said)
            n = preview.sheets(edited)
            if sheet <= n:
                svg = preview.render(pcb, toml_text, table, sheet, edited=edited, cli=preview.find_cli(self.exe))
                try:
                    data = svg.read_bytes()
                finally:
                    svg.unlink(missing_ok=True)
        except FabError as e:
            err = str(e)
        except Exception as e:                  # a worker thread must report, not die silently
            err = f"{type(e).__name__}: {e}"
        wx.CallAfter(self._done, sheet, gen, data, n, err, " ".join(s[:1].upper() + s[1:] + "." for s in said))

    def _done(self, sheet, gen, data, n, err, said=""):
        if self.closed:
            return
        self.running, self.sheets, self.said = None, n, "" if err else said
        self.meets = not err and older_stackup.LEAD in said
        if err:
            self.error = SAVE_FIRST if err.startswith(spec.UNSET_START) else plain_error(err)
            self.images.pop(sheet, None)    # never leave the last good drawing up as if it were the current one
        elif data is not None:
            self.images[sheet] = (gen, data)
            self.error = ""
        self.images = {k: v for k, v in self.images.items() if k <= n}
        moved = [v for v in self.views if v.sheet > n]
        for v in moved:
            v.sheet = 1
        self._next()
        self.notify()
        if moved:
            self.want(1)

    def notify(self):
        for v in list(self.views):
            if v:
                v.update()
            else:
                self.views.remove(v)                # its window is gone (a page that was replaced)

    def close(self):
        self.closed = True
        if self.timer:
            self.timer.Stop()


class SheetPane(wx.Panel):
    """The title, a sheet choice (when the drawing has two sheets), buttons, the sheet and a
    status line under it.  The dialog's page holds one (buttons Refresh preview, Enlarge and, only
    while the drawing warns, Move stack-up); the enlarged window holds another, with zoom buttons
    (`big`)."""

    def __init__(self, parent, feed, sheet=1, big=False, on_enlarge=None):
        super().__init__(parent)
        self.feed, self.sheet, self.shown, self.big, self.width = feed, sheet, None, big, 0
        self.title = wx.StaticText(self, label=PREVIEW_LABEL)
        self.title.SetMinSize((1, -1))
        self.status = wx.StaticText(self, label="")
        self.status.SetMinSize((1, 3 * self.status.GetCharHeight()))
        self.status.Show(not big)       # the enlarged window shows it only while it has something to say
        self.choice = wx.Choice(self, choices=["Sheet 1", "Sheet 2"])
        self.choice.SetSelection(sheet - 1)
        self.choice.Show(False)
        self.choice.Bind(wx.EVT_CHOICE, self._chose)
        self.view = SheetView(self, interactive=big, on_open=on_enlarge, on_zoom=self._zoomed)
        top = wx.BoxSizer(wx.HORIZONTAL)
        top.Add(self.choice, 0, wx.ALIGN_CENTER_VERTICAL | wx.RIGHT, 8)
        self.buttons = []
        self.btn_refresh = self.refresh_tip = self.btn_move = None
        if big:
            self.zoom_label = wx.StaticText(self, label="Zoom 100%", style=wx.ALIGN_RIGHT)
            self.zoom_label.SetMinSize((self.zoom_label.GetTextExtent("Zoom 2400%")[0] + 6, -1))
            for label, tip, fn in (("Zoom in", "Make the sheet larger (or turn the mouse wheel forward)",
                                    lambda e: self.view.set_zoom(self.view.zoom * ZOOM_STEP)),
                                   ("Zoom out", "Make the sheet smaller (or turn the mouse wheel back)",
                                    lambda e: self.view.set_zoom(self.view.zoom / ZOOM_STEP)),
                                   ("Fit to window", "Show the whole sheet in the window", lambda e: self.view.fit())):
                b = wx.Button(self, label=label)
                _tip(tip, b)
                b.Bind(wx.EVT_BUTTON, fn)
                top.Add(b, 0, wx.RIGHT, 6)
                self.buttons.append(b)
            top.Add(self.zoom_label, 0, wx.ALIGN_CENTER_VERTICAL | wx.LEFT, 6)
            _tip("100% is the whole sheet fitted to the window", self.zoom_label)
            _tip("Mouse wheel: zoom in or out at the pointer.  Drag with the left button: move the sheet.\n"
                 "Escape closes this window.", self.view)
        else:
            for label, tip, fn in (("Refresh preview", "Draw the sheet again now with the current settings. It also "
                                    "refreshes by itself about a second and a half after the last change.",
                                    lambda e: self.feed.refresh_now(pressed=True)),
                                   ("Enlarge", "Open the sheet in a larger window that can be zoomed and moved "
                                    "(a double click on the sheet does the same)", lambda e: on_enlarge())):
                b = wx.Button(self, label=label)
                _tip(tip, b)
                b.Bind(wx.EVT_BUTTON, fn)
                top.Add(b, 0, wx.RIGHT, 6)
                self.buttons.append(b)
                if label == "Refresh preview":
                    self.btn_refresh, self.refresh_tip = b, tip
            self.btn_move = wx.Button(self, label="Move stack-up")      # only while the drawing warns (#72)
            self.btn_move.Bind(wx.EVT_BUTTON, lambda e: self.feed.move())
            self.btn_move.Show(False)
            top.Add(self.btn_move, 0, wx.RIGHT, 6)
            self.buttons.append(self.btn_move)
            _tip("Double-click to enlarge", self.view)
        _tip("Which drawing sheet to show", self.choice)
        _tip("What the sheet shows: the board file as last saved, with the settings in this dialog "
             "(they need not be saved)", self.title)
        box = wx.BoxSizer(wx.VERTICAL)
        box.Add(self.title, 0, wx.EXPAND | wx.BOTTOM, 6)
        box.Add(top, 0, wx.EXPAND | wx.BOTTOM, 6)
        box.Add(self.view, 1, wx.EXPAND)
        box.Add(self.status, 0, wx.EXPAND | wx.TOP, 6)
        self.SetSizer(box)
        self.Bind(wx.EVT_SIZE, self._size)
        self.Bind(wx.EVT_WINDOW_DESTROY, self._destroyed)
        feed.views.append(self)

    def _destroyed(self, evt):
        evt.Skip()
        if evt.GetEventObject() is self:
            self.close()

    def _chose(self, _evt):
        self.sheet = self.choice.GetSelection() + 1
        self.update()
        self.feed.want(self.sheet)

    def _zoomed(self, zoom):
        if self.big:
            self.zoom_label.SetLabel(f"Zoom {round(zoom * 100)}%")

    def _size(self, evt):
        evt.Skip()
        self._wrap()

    def _wrap(self, force=False):
        w = self.GetClientSize().width - 4
        if w < 120 or (w == self.width and not force):
            return
        self.width = w
        for lab, text in ((self.title, PREVIEW_LABEL), (self.status, self.status_text)):
            lab.SetLabel(text)
            lab.Wrap(w)
            lab.InvalidateBestSize()
        self.Layout()

    status_text = ""

    def _sync_move(self):
        """Move stack-up: shown while the last drawing warns that the stack-up meets the drill table; off, with
        the reason as its hover text, while the dialog says it cannot run now (unsaved edits, Generate)."""
        b, f = self.btn_move, self.feed
        if not b:
            return
        if b.IsShown() != f.meets:
            b.Show(f.meets)
            self.Layout()
        if f.meets:
            why = f.move_off()
            b.Enable(not why)
            _tip(why or MOVE_TIP, b)

    def update(self):
        f = self.feed
        if self.btn_refresh:
            self.btn_refresh.Enable(not f.gone)
            _tip(f.gone or self.refresh_tip, self.btn_refresh)
        self._sync_move()
        two = f.sheets > 1
        if self.choice.IsShown() != two:
            self.choice.Show(two)
            self.Layout()
        self.sheet = min(self.sheet, f.sheets)
        self.choice.SetSelection(self.sheet - 1)
        img = f.images.get(self.sheet)
        data = img[1] if img else None
        if data is not self.shown:
            self.shown = data
            self.view.set_svg(data, "No preview" if f.error else "Drawing the sheet…")
        text = f.status()
        if text != self.status_text:
            self.status_text = text
            _tip(f.error, self.status)
            if self.big:
                self.status.Show(bool(text))        # an empty 3-line band shows as gray under a zoomed sheet
            self._wrap(force=True)

    def close(self):
        if self in self.feed.views:
            self.feed.views.remove(self)


class EnlargedSheet(wx.Frame):
    """The sheet in a window of its own: resizable, maximisable, zoom and move; Escape closes it."""

    def __init__(self, parent, feed, sheet):
        super().__init__(parent, title="Drawing sheet preview", size=(1180, 800),
                         style=wx.DEFAULT_FRAME_STYLE | wx.FRAME_FLOAT_ON_PARENT)
        self.pane = SheetPane(self, feed, sheet, big=True)
        root = wx.BoxSizer(wx.VERTICAL)
        root.Add(self.pane, 1, wx.EXPAND | wx.ALL, 8)
        self.SetSizer(root)
        self.SetMinSize((560, 380))
        self.Bind(wx.EVT_CLOSE, self._close)
        self.Bind(wx.EVT_CHAR_HOOK, self._key)
        self.pane.update()

    def _key(self, evt):
        if evt.GetKeyCode() == wx.WXK_ESCAPE:
            self.Close()
        else:
            evt.Skip()

    def _close(self, _evt):
        self.pane.close()
        self.Destroy()


class SpecDialog(wx.Dialog):
    """The spec editor.  `library` overrides the library directory (tests); `facts` are the board
    facts (from the open board), else they are read from the saved file.  `board_open() -> bool`
    says whether the board is still open in KiCad: when it is not (the project was closed), the
    window closes (see fabspec.closing); without it the window stays until closed."""

    def __init__(self, parent, toml_path, pcb, library=None, facts=None, cli_exe=None,
                 generate=None, create_draft=None, read_facts=None, board_open=None):
        super().__init__(parent, title=f"FabSpec — {Path(pcb).name}", size=(1240, 780),
                         style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER)
        self.toml_path, self.pcb = Path(toml_path), Path(pcb)
        self.data, orig = ({}, None) if not self.toml_path.exists() else spec.read_spec_table(self.toml_path)
        self.legacy = orig is None and bool(str(self.data.get("notes", {}).get("text", "")).strip())
        self.lib = spec.load_library(self.pcb.parent, builtin=library)
        self.facts = spec.board_facts(self.pcb) if facts is None else facts
        # Board Setup can change while this window is open: `read_facts()` reads the board's facts again
        # (the live board through kipy when the caller has it, else the saved file), on activation and
        # before Refresh preview and Generate.  Facts given without a reader stay as given (tests).
        self.read_facts = read_facts or (None if facts is not None else (lambda: spec.board_facts(self.pcb)))
        self.draw = spec.DrawText(self._toml_text())   # the drawing file; the draft's samples switched on wait here
        self.groups = self.draw.groups
        self.table = spec.copy_table(orig)
        self.saved_table = spec.copy_table(orig)
        self.saved = False
        self.spec = None
        self.note = ""
        self.busy = False
        self.rows = {}                         # option id -> OptionRow
        self.note_rows, self.element_rows = {}, {}
        self.sel_note = None
        self._custom_n = -1
        self.presets = self.lib.preset_list()
        self.feed = PreviewFeed(self._drawing_now, cli_exe, before=self.reload_facts)
        self.feed.move_off, self.feed.move = self.move_off, self.on_move_stackup
        self.big = None                        # the enlarged window, while it is open
        self.generate_fn, self.draft_fn = generate, create_draft
        self.mode = spec.window_mode(self.toml_path.exists(), create_draft is not None)
        self.running = self.closed = self.confirmed = False
        self.watch = self.watch_timer = None   # the project watch (with `board_open`) and its timer
        self.popups = 0                        # our own modal questions that are open (the watch waits for them)
        self.run_lines, self.run_err, self.run_table = [], False, None     # what the status box shows of a run
        self.out_none = False                  # every output unticked (the table cannot say that)

        root = wx.BoxSizer(wx.VERTICAL)
        self.book = wx.Treebook(self)
        for title, tabs in PAGES:
            self.book.AddPage(self._options_page(tabs, preset=tabs == ("standards",)), title)
        self.book.AddPage(self._notes_page(), "Notes")
        self.book.AddPage(self._elements_page(), "Drawing elements")
        if generate:
            self.book.AddPage(self._outputs_page(), "Outputs")
        self.book.GetTreeCtrl().SetMinSize((190, -1))      # the page names are not cut short
        self.book.Bind(wx.EVT_TREEBOOK_PAGE_CHANGED, self.on_page)
        self.book.Bind(wx.EVT_TREEBOOK_PAGE_CHANGING, self.on_changing)
        self._wid = self.GetId()               # on_destroy's match: a top-level window's own event is not `is self`
        self.Bind(wx.EVT_WINDOW_DESTROY, self.on_destroy)
        self.Bind(wx.EVT_CLOSE, self.on_close)
        self.Bind(wx.EVT_ACTIVATE, self.on_activate)
        if generate:
            self.banner = self._banner()
            root.Add(self.banner, 0, wx.EXPAND | wx.LEFT | wx.RIGHT | wx.TOP, 6)
        root.Add(self.book, 1, wx.EXPAND | wx.ALL, 6)
        self.msg = wx.TextCtrl(self, style=wx.TE_MULTILINE | wx.TE_READONLY, size=(-1, 84))
        _tip("Messages: what is wrong with the settings, and the progress and result of Generate", self.msg)
        root.Add(self.msg, 0, wx.EXPAND | wx.LEFT | wx.RIGHT, 6)
        buttons = wx.StdDialogButtonSizer()
        self.btn_ok = wx.Button(self, wx.ID_OK)
        self.btn_cancel = wx.Button(self, wx.ID_CANCEL)
        self.btn_apply = wx.Button(self, wx.ID_APPLY)
        for b in (self.btn_ok, self.btn_cancel, self.btn_apply):
            buttons.AddButton(b)
        buttons.Realize()
        self.btn_ok.SetDefault()
        row = wx.BoxSizer(wx.HORIZONTAL)
        if generate:                           # like the Plot dialog: the action on the left, the dialog's buttons right
            self.btn_gen = wx.Button(self, label="Generate")
            self.btn_gen.Bind(wx.EVT_BUTTON, self.on_generate)
            self.btn_log = wx.Button(self, label="Open log")
            self.btn_log.Bind(wx.EVT_BUTTON, self.on_log)
            _tip("Open the log file of the runs (fabrication/fabspec.log)", self.btn_log)
            self.gauge = wx.Gauge(self, range=100, size=(170, -1))
            _tip("Generate is working", self.gauge)
            self.pulse = wx.Timer(self)
            self.Bind(wx.EVT_TIMER, lambda e: self.gauge.Pulse(), self.pulse)
            self.btn_pdf = wx.Button(self, label="Open PDF")
            self.btn_pdf.Bind(wx.EVT_BUTTON, self.on_pdf)
            self.opener = wx.LaunchDefaultApplication        # the system's viewer; the smoke swaps it
            row.Add(self.btn_gen, 0, wx.RIGHT, 8)
            row.Add(self.btn_pdf, 0, wx.RIGHT, 8)
            row.Add(self.btn_log, 0, wx.RIGHT, 8)
            row.Add(self.gauge, 0, wx.ALIGN_CENTER_VERTICAL)
            self.btn_log.Show(False)
            self.gauge.Show(False)
        row.AddStretchSpacer(1)
        row.Add(buttons, 0, wx.ALIGN_CENTER_VERTICAL)
        root.Add(row, 0, wx.EXPAND | wx.ALL, 8)
        self.Bind(wx.EVT_BUTTON, self.on_ok, id=wx.ID_OK)
        self.Bind(wx.EVT_BUTTON, self.on_apply, id=wx.ID_APPLY)
        self.SetSizer(root)
        self.SetMinSize((1160, 600))
        self.refresh()
        if board_open:
            self.watch = closing.ProjectWatch(board_open, lambda: self.running or self._popup_open(), self._unsaved,
                                              lambda: not self.spec.conflicts, self.ask_save, self._save_for_closing,
                                              lambda: self.EndModal(wx.ID_CANCEL))
            self.watch_timer = wx.Timer(self)
            self.Bind(wx.EVT_TIMER, lambda e: self._watch_tick(), self.watch_timer)
            self.watch_timer.Start(WATCH_MS)

    # ------------------------------------------------------------ state
    def apply(self, change):
        """Run `change() -> (table, messages)`; a refusal (`NotOffered`) is shown, not applied."""
        try:
            self.table, msgs = change()
            self.note = "\n".join(msgs)
        except FabError as e:
            self.note = f"Not changed: {e}"
        self.refresh()

    def reload_facts(self):
        """Read the board facts again, since Board Setup may have changed since they were last read.
        -> True when they changed (the fields and the preview then follow).  A reader that fails
        leaves the facts as they were; the reason is shown."""
        if self.read_facts is None or self.closed or self.running:
            return False
        if self.watch and not self.watch.may_ask():   # the board may be closing: send KiCad nothing
            return False
        try:
            facts = self.read_facts()
        except Exception as e:                      # kipy / the file: the window must not die on it
            self.note = f"The board could not be read again ({e}); the settings shown may be out of date."
            self.refresh()
            return False
        if facts == self.facts:
            return False
        self.facts = facts
        self.refresh()
        self.feed.stale()
        return True

    def on_activate(self, evt):
        evt.Skip()
        if evt.GetActive() and self.spec is not None and not self.busy:
            self.reload_facts()

    def refresh(self):
        """Resolve the working table and bring every widget in line with it."""
        self.spec = s = spec.resolve(self.lib, self.table, self.facts, strict=False, groups=self.groups,
                                     samples=self.draw.samples)
        refuse = UNSET_PREVIEW if s.unset else ""
        if refuse != self.feed.refuse:
            self.feed.refuse = refuse
            self.feed.stale()
        self.busy = True
        try:
            for row in self.rows.values():
                row.sync()
            self._sync_preset()
            self._sync_notes()
            self._sync_elements()
            lines = [self.note] if self.note else []
            if s.unset:
                lines.append(spec.unset_message(s))
            if s.conflicts:
                lines.append("The specification contradicts itself, so it cannot be saved yet:")
                lines += [f"- {c.message}. {c.fix}." for c in s.conflicts]
            lines += s.followed + ([f"Generate removes from {self.toml_path.name}, so it follows Board Setup: "
                                    f"{spec.entry_names(s.stale)}."] if s.stale else [])
            lines += s.warnings
            if self.run_lines and not self.running and spec.copy_table(self.table) != self.run_table:
                self.run_lines, self.run_err = [], False         # the settings moved on: the run's text is old
                if self.generate_fn:
                    self.btn_log.Show(False)
            self.msg.ChangeValue("\n".join(self.run_lines or lines))
            if self.run_lines:
                self.msg.ShowPosition(self.msg.GetLastPosition())     # the end: the summary or the error
            self.msg.SetBackgroundColour(_error_tint() if self.run_err else wx.NullColour)
            self.msg.Refresh()
            dirty = spec.copy_table(self.table) != self.saved_table or self.draw.changed
            free = not self.running and self.mode != "draft"
            self.btn_ok.Enable(not s.conflicts and free)
            self.btn_apply.Enable(not s.conflicts and dirty and free)
            self.btn_cancel.Enable(not self.running)
            self.feed.notify()                  # Move stack-up follows the unsaved edits and Generate
            self._sync_window()
            for i in range(self.book.GetPageCount()):
                page = self.book.GetPage(i)
                if page is self.elements_page:
                    self.elem_scroll.Layout()
                    self.elem_scroll.FitInside()
                    page.Layout()
                    continue
                page.Layout()
                page.FitInside()
            self.feed.settings(self.table)
        finally:
            self.busy = False

    # ------------------------------------------------------------ option pages
    def _scroller(self, parent=None):
        sw = wx.ScrolledWindow(parent or self.book, style=wx.VSCROLL)
        sw.SetScrollRate(0, 12)
        return sw

    def _options_page(self, tabs, preset=False):
        sw = self._scroller()
        outer = wx.BoxSizer(wx.VERTICAL)
        if preset:
            row = wx.BoxSizer(wx.HORIZONTAL)
            row.Add(wx.StaticText(sw, label="Preset"), 0, wx.ALIGN_CENTER_VERTICAL | wx.RIGHT, 10)
            names = ["(no preset)"] + [p["name"] for p in self.presets]
            self.preset_ctl = wx.Choice(sw, choices=names)
            self.preset_ctl.Bind(wx.EVT_CHOICE, self.on_preset)
            row.Add(self.preset_ctl, 1, wx.EXPAND)
            outer.Add(row, 0, wx.EXPAND | wx.ALL, 10)
            self.preset_info = wx.StaticText(sw, label="")
            self.preset_text, self.preset_wrap = "", 0
            self.preset_info.SetMinSize((1, -1))             # the page is as wide as its rows, not as the text
            self.Bind(wx.EVT_SIZE, self._rewrap_preset)
            outer.Add(self.preset_info, 0, wx.EXPAND | wx.LEFT | wx.RIGHT | wx.BOTTOM, 10)
            outer.Add(wx.StaticLine(sw), 0, wx.EXPAND | wx.LEFT | wx.RIGHT | wx.BOTTOM, 10)
        opts = [o for o in self.lib.options if o["tab"] in tabs]
        if not opts:
            outer.Add(wx.StaticText(sw, label="No settings on this page."), 0, wx.ALL, 10)
        grid = wx.FlexGridSizer(cols=4, vgap=8, hgap=14)
        grid.AddGrowableCol(1, 1)
        for opt in opts:
            self.rows[opt["id"]] = OptionRow(self, sw, grid, opt)
        outer.Add(grid, 0, wx.EXPAND | wx.ALL, 10)
        sw.SetSizer(outer)
        return sw

    # ------------------------------------------------------------ preset
    def confirm(self, title, text, yes=None, no=None):
        """Ask a yes/no question (tests replace this); `yes` and `no` label the buttons."""
        dlg = wx.MessageDialog(self, text, title, wx.YES_NO | wx.NO_DEFAULT | wx.ICON_QUESTION)
        if yes:
            dlg.SetYesNoLabels(yes, no or "Cancel")
        self.popups += 1
        try:
            return dlg.ShowModal() == wx.ID_YES
        finally:
            self.popups -= 1
            dlg.Destroy()

    def _popup_open(self):
        """A question of this window, or another modal dialog of it, is open: the close waits."""
        return self.popups > 0 or any(isinstance(w, wx.Dialog) and w is not self and w.IsModal()
                                      for w in wx.GetTopLevelWindows())

    def _watch_tick(self):
        """One look at the board; when the window stays open after its project is gone (the save failed),
        Generate, Refresh preview and Move stack-up go off."""
        if self.watch.tick() == closing.KEPT and not self.closed:
            self.feed.gone = closing.blocked(self.watch)
            self.feed.notify()
            self._sync_window()

    def _unsaved(self):
        """The edits Apply would save (nothing in draft mode: it saves nothing there)."""
        return self.mode != "draft" and (spec.copy_table(self.table) != self.saved_table or self.draw.changed)

    def ask_save(self, can_save):
        """The one question when the project closes: "save" or "discard" (tests replace this)."""
        dlg = SaveBeforeClosing(self, self.toml_path.name, can_save)
        self.popups += 1
        try:
            dlg.ShowModal()
            return dlg.choice
        finally:
            self.popups -= 1
            dlg.Destroy()

    def _save_for_closing(self):
        return self.write()

    def on_preset(self, _evt=None):
        if self.busy:
            return
        i = self.preset_ctl.GetSelection()
        pid = self.presets[i - 1]["id"] if i > 0 else ""
        if pid == self.spec.preset_id:
            return
        sw = spec.preset_switch(self.lib, self.table, self.facts, pid)
        lines = []
        if sw["reverts"]:
            lines.append("These settings of yours go back to the new preset's values:")
            lines += [f"  {lab}: {now}  ->  {then}" for lab, now, then in sw["reverts"]]
        if sw["overrides"]:
            lines.append("These overrides are dropped: " + ", ".join(sw["overrides"]) + ".")
        if sw["notes"]:
            lines.append("These notes you ticked or unticked by hand go back to the preset's choice: "
                         + ", ".join(sw["notes"]) + ".")
        if sw["kept"]:
            lines.append("Kept, because you chose to keep them: " + ", ".join(f"{a} ({b})" for a, b in sw["kept"]) + ".")
        if (sw["reverts"] or sw["overrides"] or sw["notes"]) and not self.confirm(
                "Change the preset?", "\n".join(lines) + "\n\nChange the preset?"):
            self._sync_preset()
            return
        self.table = spec.set_preset(self.lib, self.table, self.facts, pid)
        self.note = ""
        self.refresh()

    def _rewrap_preset(self, evt=None):
        """Wrap the preset description to the page, again whenever the window is resized."""
        if evt is not None:
            evt.Skip()
        w = max(300, self.GetClientSize().width - 280)          # the page: the dialog less the page tree and margins
        if w != self.preset_wrap:
            self.preset_wrap = w
            self.preset_info.SetLabel(self.preset_text)
            self.preset_info.Wrap(w)
            self.preset_info.GetParent().Layout()

    def _sync_preset(self):
        ids = [p["id"] for p in self.presets]
        pid = self.spec.preset_id
        self.preset_ctl.SetSelection(ids.index(pid) + 1 if pid in ids else 0)
        p = self.spec.preset or {}
        self.preset_text = "\n".join(x for x in (p.get("description", ""),
                                                f"Source: {p['cite']}" if p.get("cite") else "") if x)
        self.preset_wrap = 0
        self._rewrap_preset()
        _tip("Name in the toml file: preset", self.preset_ctl)

    # ------------------------------------------------------------ notes page
    def _notes_page(self):
        page = wx.Panel(self.book)
        hbox = wx.BoxSizer(wx.HORIZONTAL)
        self.notes_sw = self._scroller(page)
        hbox.Add(self.notes_sw, 3, wx.EXPAND | wx.ALL, 6)
        right = wx.BoxSizer(wx.VERTICAL)
        right.Add(wx.StaticText(page, label="Preview (numbered notes as drawn)"), 0, wx.BOTTOM, 4)
        self.preview = wx.TextCtrl(page, style=wx.TE_MULTILINE | wx.TE_READONLY, size=(300, 200))
        self.preview.SetFont(wx.Font(wx.FontInfo(9).Family(wx.FONTFAMILY_TELETYPE)))
        right.Add(self.preview, 1, wx.EXPAND)
        row = wx.WrapSizer(wx.HORIZONTAL)
        self.btn_edit = wx.Button(page, label="Edit text…")
        self.btn_reset = wx.Button(page, label="Reset text")
        self.btn_add = wx.Button(page, label="Add note…")
        self.btn_del = wx.Button(page, label="Delete added note")
        for b, h in ((self.btn_edit, self.on_edit), (self.btn_reset, self.on_reset),
                     (self.btn_add, self.on_add), (self.btn_del, self.on_delete)):
            b.Bind(wx.EVT_BUTTON, h)
            row.Add(b, 0, wx.RIGHT | wx.TOP, 6)
        right.Add(row, 0, wx.EXPAND | wx.TOP, 6)
        right.Add(wx.StaticText(page, label="Select a note by clicking its row, then use these buttons."),
                  0, wx.TOP, 6)
        hbox.Add(right, 2, wx.EXPAND | wx.ALL, 6)
        page.SetSizer(hbox)
        return page

    def _note_order(self):
        """-> [(group heading or None, note id, level)] in drawing order.  A note with a parent shows under
        it, whatever its group; a group's heading shows only when it has a note of its own."""
        out, seen = [], set()
        groups = []
        for n in self.lib.notes:
            if n["group"] not in groups:
                groups.append(n["group"])

        def place(n, level):
            if n["id"] in seen:
                return
            seen.add(n["id"])
            out.append((None, n["id"], level))
            for k in self.lib.notes:
                if k["parent"] == n["id"]:
                    place(k, level + 1)

        for g in groups:
            mark = len(out)
            out.append((_pretty(g), None, 0))
            for n in self.lib.notes:
                if n["group"] == g and not n["parent"]:
                    place(n, 0)
            if len(out) == mark + 1:
                out.pop()
        for n in self.lib.notes:                 # a note whose parent is not a note of the library
            if n["id"] not in seen:
                place(n, 0)
        customs = self.table["notes"]["custom"]
        if customs:
            out.append(("Added notes", None, 0))
            out += [(None, f"custom{i}", 0) for i in range(1, len(customs) + 1)]
        return out

    def _build_notes(self):
        sw = self.notes_sw
        sw.DestroyChildren()
        box = wx.BoxSizer(wx.VERTICAL)
        self.note_rows = {}
        for heading, nid, level in self._note_order():
            if heading:
                h = wx.StaticText(sw, label=_l(heading))
                _bold(h)
                box.Add(h, 0, wx.TOP | wx.LEFT, 10)
                continue
            line = wx.BoxSizer(wx.VERTICAL)
            top = wx.BoxSizer(wx.HORIZONTAL)
            top.AddSpacer(22 * level)
            cb = wx.CheckBox(sw, label="")
            num = wx.StaticText(sw, label="", size=(60, -1), style=wx.ALIGN_RIGHT)
            _grey(num)
            reason = wx.StaticText(sw, label="")
            _grey(reason)
            top.Add(cb, 1, wx.ALIGN_CENTER_VERTICAL)
            top.Add(num, 0, wx.ALIGN_CENTER_VERTICAL | wx.LEFT, 6)
            line.Add(top, 0, wx.EXPAND)
            line.Add(reason, 0, wx.LEFT, 22 * level + 24)
            box.Add(line, 0, wx.EXPAND | wx.LEFT | wx.RIGHT | wx.TOP, 6)
            cb.Bind(wx.EVT_CHECKBOX, lambda e, k=nid: self.on_note_check(k))
            cb.Bind(wx.EVT_SET_FOCUS, lambda e, k=nid: (self._select(k), e.Skip()))
            for w in (num, reason):
                w.Bind(wx.EVT_LEFT_DOWN, lambda e, k=nid: self._select(k))
            self.note_rows[nid] = {"cb": cb, "num": num, "reason": reason, "line": line}
        sw.SetSizer(box)
        self._custom_n = len(self.table["notes"]["custom"])

    def _template(self, nid):
        """The note's text with its placeholders, as edited."""
        if nid not in self.lib._note:
            return self.table["notes"]["custom"][int(nid[6:]) - 1].get("text", "")
        return self.table["notes"]["edits"].get(nid, self.lib.note(nid)["text"])

    def _note_title(self, nid):
        if nid in self.lib._note:
            return spec.note_title(self.lib, nid)
        words = self._template(nid).split()
        return "Added: " + " ".join(words[:6]) + (" …" if len(words) > 6 else "")

    def _select(self, nid):
        self.sel_note = nid
        self._sync_buttons()
        for k, r in self.note_rows.items():
            _bold(r["cb"], k == nid)

    def _sync_notes(self):
        if self._custom_n != len(self.table["notes"]["custom"]):
            self._build_notes()
        s = self.spec
        lines = {ln.id: ln for ln in s.notes}
        cites = drawing_cites(s, self.draw.data)
        for nid, r in self.note_rows.items():
            ln = lines.get(nid)
            inlined = nid in s.inlined
            on = ln is not None or inlined
            custom = nid not in self.lib._note
            reason = ("Added notes are always shown; to remove it, select it and choose Delete added note"
                      if custom else spec.note_lock(s, nid, TAB_TITLES) or (cite_lock(s, nid, cites) if on else ""))
            r["cb"].SetLabel(_l(self._note_title(nid)))
            r["cb"].SetValue(on)
            r["cb"].Enable(not reason)
            r["num"].SetLabel(f"in {s.numbers[s.inlined[nid]]}" if inlined else (ln.number if ln else ""))
            _set_wrapped(r["reason"], reason, 330)
            r["line"].Show(r["reason"], bool(reason))
            text = s.inlined_text[nid] if inlined else ln.text if ln else self._template(nid)
            n = self.lib._note.get(nid, {})
            tip = kicad_text(text) + (f"\n\nSource: {n['cite']}" if n.get("cite") else "")
            tip += f"\n\nName in the toml file: {nid}" if not custom else ""
            if reason.startswith("Locked:"):
                tip += "\n\n" + reason
            if not custom:
                links = note_hover(s, nid, TAB_TITLES, goes_off_with(s, nid) if on and not reason else [])
                tip += ("\n\n" + "\n".join(links)) if links else ""
            _tip(tip, r["cb"], r["num"], r["reason"])
        self.preview.ChangeValue("\n".join(f"{'    ' * ln.level}{ln.label} {kicad_text(ln.text)}" for ln in s.notes))
        self._sync_buttons()

    def _sync_buttons(self):
        note = self.sel_note if self.sel_note in self.note_rows else None
        self.btn_edit.Enable(bool(note))
        self.btn_reset.Enable(bool(note) and note in self.table["notes"]["edits"])
        self.btn_del.Enable(bool(note) and note not in self.lib._note)

    def on_note_check(self, nid):
        if self.busy:
            return
        want = self.note_rows[nid]["cb"].GetValue()
        self.table, msgs = spec.note_change(self.lib, self.table, self.facts, nid, want, self.groups, draw=self.draw)
        self.note = " ".join(msgs)
        self._drawing_changed()
        self.refresh()

    def on_edit(self, _evt=None):
        nid = self.sel_note
        if not nid:
            return
        dlg = TextDialog(self, f"Edit the text of: {self._note_title(nid)}", self._template(nid),
                         "Keep the {v:…} and {note:…} placeholders so the text follows the choices and the numbering.")
        if dlg.ShowModal() == wx.ID_OK and dlg.value():
            text = dlg.value()
            if nid in self.lib._note:
                if text == self.lib.note(nid)["text"]:
                    self.table["notes"]["edits"].pop(nid, None)
                else:
                    self.table["notes"]["edits"][nid] = text
            else:
                self.table["notes"]["custom"][int(nid[6:]) - 1]["text"] = text
            self.refresh()
        dlg.Destroy()

    def on_reset(self, _evt=None):
        if self.sel_note:
            self.table["notes"]["edits"].pop(self.sel_note, None)
            self.refresh()

    def on_add(self, _evt=None):
        after = self.sel_note if self.sel_note in self.lib._note else ""
        if not after:
            tops = [ln.id for ln in self.spec.notes if ln.level == 0]
            after = tops[-1] if tops else ""
        dlg = TextDialog(self, "Add a note" + (f" after: {self._note_title(after)}" if after else ""), "",
                         "The new note is numbered automatically, at the level of the selected note.")
        if dlg.ShowModal() == wx.ID_OK and dlg.value():
            self.table["notes"]["custom"].append({"after": after, "label": "", "text": dlg.value()})
            self.refresh()
        dlg.Destroy()

    def on_delete(self, _evt=None):
        nid = self.sel_note
        if not nid or nid in self.lib._note:
            return
        i = int(nid[6:])
        customs = self.table["notes"]["custom"]
        gone = customs.pop(i - 1)
        for c in customs:                       # keep `after` references to added notes valid
            a = c.get("after", "")
            if a == f"custom{i}":
                c["after"] = gone.get("after", "")
            elif a.startswith("custom") and a not in self.lib._note and int(a[6:]) > i:
                c["after"] = f"custom{int(a[6:]) - 1}"
        self.sel_note = None
        self.refresh()

    # ------------------------------------------------------------ drawing elements page
    def _elements_page(self):
        page = self.elements_page = wx.Panel(self.book)
        left = self.elem_scroll = self._scroller(page)
        left.SetMinSize((380, -1))
        self._fill_tree()
        self.pane = SheetPane(page, self.feed, on_enlarge=self.enlarge)
        root = wx.BoxSizer(wx.HORIZONTAL)
        root.Add(left, 0, wx.EXPAND)
        root.Add(self.pane, 1, wx.EXPAND | wx.ALL, 10)
        page.SetSizer(root)
        return page

    def _fill_tree(self):
        """The element tree, from the drawing data as it is now (again after a draft is made)."""
        left = self.elem_scroll
        left.DestroyChildren()
        self.element_rows = {}
        box = wx.BoxSizer(wx.VERTICAL)
        box.Add(wx.StaticText(left, label="Tick the parts of the drawing to draw."), 0, wx.ALL, 10)
        if self.groups is None:
            box.Add(wx.StaticText(left, label="This drawing file has no items yet."), 0, wx.LEFT | wx.BOTTOM, 10)
        for e in spec.element_tree(self.lib, spec.element_groups(self.data)):
            line = wx.BoxSizer(wx.VERTICAL)
            top = wx.BoxSizer(wx.HORIZONTAL)
            top.AddSpacer(26 * e["depth"])
            cb = wx.CheckBox(left, label=_l(e["label"]))
            cb.Bind(wx.EVT_CHECKBOX, lambda ev, k=e["id"]: self.on_element(k))
            top.Add(cb, 0, wx.ALIGN_CENTER_VERTICAL)
            reason = wx.StaticText(left, label="")
            _grey(reason)
            line.Add(top, 0)
            line.Add(reason, 0, wx.LEFT, 26 * e["depth"] + 24)
            box.Add(line, 0, wx.EXPAND | wx.LEFT | wx.RIGHT | wx.TOP, 8)
            self.element_rows[e["id"]] = {"cb": cb, "reason": reason, "line": line, "e": e}
        left.SetSizer(box)

    def _toml_text(self):
        """The drawing file as it is on disk, line endings untouched ("" when there is none)."""
        try:
            with open(self.toml_path, encoding="utf-8", newline="") as fh:
                return fh.read()
        except OSError:
            return ""

    def _drawing_now(self):
        """What the preview draws: the board, the drawing file as it will be saved (with the draft's samples
        switched on in the window), the settings as they are now."""
        return self.pcb, self.draw.text, spec.copy_table(self.table)

    def move_off(self):
        """-> why Move stack-up cannot run now (Generate is running, the board is gone, edits are unsaved), or ""."""
        if self.running:
            return "Generate is running."
        if self.feed.gone:
            return self.feed.gone
        if self._unsaved():
            return MOVE_UNSAVED
        return ""

    def on_move_stackup(self):
        """Move stack-up: after one question, apply FORMAT.md's recipe to the drawing file on disk
        (older_stackup.fix_file: only those lines change), read the file again and draw the preview again.
        When the file no longer meets the drill table there is no question and no change, only the redraw."""
        if self.move_off():
            return
        try:
            text = self._toml_text()
            rows = older_stackup.find(self.pcb, text)
            if rows and not self.confirm("Move stack-up", older_stackup.question(text, rows, self.toml_path.name),
                                         yes="Move", no="Cancel"):
                return
            if rows:
                older_stackup.fix_file(self.toml_path, rows)
        except (FabError, OSError) as e:
            wx.MessageBox(str(e), "FabSpec", wx.OK | wx.ICON_ERROR, self)
            return
        self.draw = spec.DrawText(self._toml_text())        # what is on disk now
        self.feed.meets = False                              # the next drawing says whether it is still needed
        self.feed.refresh_now()
        self.refresh()

    def _drawing_changed(self):
        """The window added items to the drawing: use them for the lists and the preview."""
        if self.draw.groups != self.groups:
            self.data, self.groups = self.draw.data, self.draw.groups
            self.feed.stale()

    def on_page(self, evt):
        evt.Skip()
        if self.book.GetPage(evt.GetSelection()) is self.elements_page:
            self.feed.start()

    def enlarge(self):
        """Open the sheet in the enlarged window (or bring it forward)."""
        if self.big:
            self.big.Raise()
            return
        self.big = EnlargedSheet(self, self.feed, self.pane.sheet)
        self._big_id = self.big.GetId()                  # on_big_destroy's match, as `_wid` is on_destroy's
        self.big.Bind(wx.EVT_WINDOW_DESTROY, self.on_big_destroy)
        self.big.Show()
        self.feed.want(self.big.pane.sheet)

    def on_big_destroy(self, evt):
        evt.Skip()
        if evt.GetId() == self._big_id:
            self.big = None

    def on_destroy(self, evt):
        evt.Skip()
        if evt.GetId() == self._wid:               # the window's methods raise here: it is being deleted
            self.closed = True
            if self.watch_timer:
                self.watch_timer.Stop()
            if self.generate_fn:
                self.pulse.Stop()                  # a timer must not outlive its window
            self.feed.close()

    def _sync_elements(self):
        s = self.spec
        for eid, r in self.element_rows.items():
            reason = spec.element_lock(s, eid)
            r["cb"].SetValue(spec.element_on(s, eid))
            r["cb"].Enable(not reason)
            e = r["e"]
            _set_wrapped(r["reason"], reason, max(120, 340 - 26 * e["depth"] - 24))
            r["line"].Show(r["reason"], bool(reason))
            more = ("\n\nNot drawn yet. Ticking it adds the draft's sample items for it to fab_drawing.toml; "
                    "check their positions by eye.") if (s.drawn is not None and eid not in s.drawn
                                                        and eid in s.samples and not reason) else ""
            _tip(f"{e['help']}{more}\n\nName in the toml file: {eid}", r["cb"], r["reason"])

    def on_element(self, eid):
        if self.busy:
            return
        self.table, msgs = spec.element_change(self.lib, self.table, self.facts, eid,
                                               self.element_rows[eid]["cb"].GetValue(), self.groups, draw=self.draw)
        self.note = " ".join(msgs)
        self._drawing_changed()
        self.refresh()

    # ------------------------------------------------------------ outputs page
    def _outputs_page(self):
        sw = self.out_page = self._scroller()
        box = wx.BoxSizer(wx.VERTICAL)
        box.Add(wx.StaticText(sw, label="Generate makes these outputs in the board's fabrication folder."),
                0, wx.ALL, 10)
        self.out_boxes, self.out_why = {}, {}
        for o in spec.OUTPUTS:
            cb = wx.CheckBox(sw, label=_l(OUTPUT_LABEL[o]))
            cb.Bind(wx.EVT_CHECKBOX, lambda e: self.on_output())
            why = wx.StaticText(sw, label=OUTPUT_HELP[o])
            _grey(why)
            why.Wrap(640)
            _tip(OUTPUT_HELP[o], cb, why)
            box.Add(cb, 0, wx.LEFT | wx.TOP, 10)
            box.Add(why, 0, wx.LEFT | wx.BOTTOM, 34)
            self.out_boxes[o], self.out_why[o] = cb, why
        sw.SetSizer(box)
        return sw

    def on_output(self):
        if self.busy:
            return
        ticked = [o for o in spec.OUTPUTS if self.out_boxes[o].GetValue()]
        self.out_none = not ticked
        if ticked:
            out = spec.output_rules(ticked)[0]
            if out == list(spec.OUTPUTS) and not self.saved_table.get("outputs"):
                out = []                                     # all five is what an empty list means
            self.table["outputs"] = out
        self.refresh()

    def _ticks(self):
        return [] if self.out_none else self.spec.outputs

    def _sync_outputs(self):
        out, forced = spec.output_rules(self._ticks())
        for o, cb in self.out_boxes.items():
            cb.SetValue(o in out)
            cb.Enable(o not in forced and not self.running)
            _tip(f"{OUTPUT_HELP[o]}\nThe zip needs this one, so it is made too." if o in forced
                 else OUTPUT_HELP[o], cb)

    # ------------------------------------------------------------ banner, draft mode, Generate
    def _banner(self):
        panel = wx.Panel(self)
        bg = self.GetBackgroundColour()
        panel.SetBackgroundColour(bg.ChangeLightness(115 if is_dark() else 94))
        self.banner_text = wx.StaticText(panel, label="")
        self.banner_text.SetMinSize((1, 2 * self.banner_text.GetCharHeight() + 4))
        self.banner_width = 0
        self.btn_draft = wx.Button(panel, label="Create draft")
        self.btn_draft.Bind(wx.EVT_BUTTON, self.on_draft)
        row = wx.BoxSizer(wx.HORIZONTAL)
        row.Add(self.banner_text, 1, wx.ALIGN_CENTER_VERTICAL | wx.ALL, 8)
        row.Add(self.btn_draft, 0, wx.ALIGN_CENTER_VERTICAL | wx.RIGHT, 8)
        panel.SetSizer(row)
        panel.Show(self.mode != "normal")
        self.Bind(wx.EVT_SIZE, self._rewrap_banner)
        return panel

    def _rewrap_banner(self, evt=None):
        if evt is not None:
            evt.Skip()
        text = DRAFT_BANNER if self.mode == "draft" else DRAFTED_BANNER
        w = max(300, self.GetClientSize().width - 190)
        if (w, text) != (self.banner_width, getattr(self, "banner_shown", "")):
            self.banner_width, self.banner_shown = w, text
            self.banner_text.SetLabel(text)
            self.banner_text.Wrap(w)
            self.banner.Layout()

    def _sync_window(self):
        """Banner, page access, Generate and the outputs boxes follow the mode and the state."""
        if not self.generate_fn:
            return
        self._sync_outputs()
        draft = self.mode == "draft"
        if self.banner.IsShown() != (self.mode != "normal"):
            wx.CallAfter(self._relayout)                    # the pages gain or lose height: scrollbars come or go
        self.banner.Show(self.mode != "normal")
        self.btn_draft.Show(draft)
        self.btn_draft.Enable(bool(self.spec.preset_id) and not self.running)
        _tip("Write a starting drawing file for this board from the chosen preset" if self.spec.preset_id
             else "Choose a preset on this page first", self.btn_draft)
        self._rewrap_banner()
        if self.book.IsEnabled() == self.running:
            self.book.Enable(not self.running)
        for i in range(1, self.book.GetPageCount()):
            page = self.book.GetPage(i)
            if page.IsThisEnabled() == draft:
                page.Enable(not draft)
        why = closing.blocked(self.watch) or spec.generate_blocked(self.spec, self._ticks(), self.mode)
        self.btn_gen.Enable(not why and not self.running)
        _tip(why or GENERATE_TIP, self.btn_gen)
        pdfs = spec.output_pdfs(self.pcb)
        self.btn_pdf.Enable(bool(pdfs) and not self.running)
        _tip("Open a PDF that Generate made for this board in the system's viewer" if pdfs else
             "No PDF has been generated for this board yet: Generate makes them", self.btn_pdf)
        self.Layout()

    def _relayout(self):
        """Lay the pages out again (twice: a scrollbar that appears changes the width left)."""
        if self.closed or not self:
            return
        for _ in range(2):
            self.Layout()
            for i in range(self.book.GetPageCount()):
                page = self.book.GetPage(i)
                page.Layout()
                if isinstance(page, wx.ScrolledWindow):
                    page.FitInside()
            for sw in (self.notes_sw, self.elem_scroll):
                sw.Layout()
                sw.FitInside()

    def on_changing(self, evt):
        if self.mode == "draft" and evt.GetSelection() != 0:
            evt.Veto()                                       # only the first page works before the draft
            self.note = "Create the draft first; the other pages work after that."
            self.refresh()
        else:
            evt.Skip()

    def on_close(self, evt):
        if self.running and evt.CanVeto():
            if not self.confirm("Close FabSpec?", "Generate is still running. Closing the window does not stop "
                                "it, and its result will not be shown. Close the window anyway?",
                                yes="Close anyway", no="Keep waiting"):
                evt.Veto()
                return
        evt.Skip()

    def _start(self, text, work, done):
        """Run `work() -> text` in a thread behind the gauge, with the buttons off; `done(text, error)`
        then runs on the main thread."""
        self.running = True
        self.run_lines, self.run_err, self.run_table = [text], False, spec.copy_table(self.table)
        self.feed.paused = True
        self.btn_log.Show(False)
        self.gauge.Show(True)
        self.pulse.Start(80)
        self.refresh()

        def go():
            result, err = "", ""
            try:
                result = work() or ""
            except FabError as e:
                err = str(e)
            except Exception as e:                           # the worker must report, not die silently
                err = f"{type(e).__name__}: {e}"
            wx.CallAfter(self._finished, done, result, err)
        threading.Thread(target=go, daemon=True).start()

    def _report(self, line):
        if self.closed or not self.running:
            return
        self.run_lines.append(str(line))
        self.msg.ChangeValue("\n".join(self.run_lines))
        self.msg.ShowPosition(self.msg.GetLastPosition())

    def _finished(self, done, result, err):
        if self.closed:
            return
        self.running = False
        self.pulse.Stop()
        self.gauge.Show(False)
        self.feed.paused = False
        done(result, err)
        self.Layout()

    def on_generate(self, _evt=None):
        if self.running or not self.generate_fn:
            return
        self.reload_facts()                                  # Board Setup may have changed since the last read
        if spec.generate_blocked(self.spec, self._ticks(), self.mode):
            return
        if spec.copy_table(self.table) != self.saved_table or self.draw.changed or not self.toml_path.exists() or self.legacy:
            if not self.write():
                return
        if not self.confirmed:
            if not self.confirm("Generate", "Generate saves the board in KiCad, writes the drawing into it and "
                                "reloads it. Continue?", yes="Continue", no="Cancel"):
                return
            self.confirmed = True
        outputs = spec.output_rules(self._ticks())[0]
        names = ", ".join(OUTPUT_LABEL[o].split(" (")[0] for o in outputs)
        self._start(f"Generating: {names}…", lambda: self.generate_fn(outputs, lambda line: wx.CallAfter(
            self._report, line)), self._generated)

    def _generated(self, text, err):
        if spec.copy_table(self.table) == self.saved_table:   # Generate may have removed stale [spec] entries
            try:
                self.table = spec.copy_table(spec.read_spec_table(self.toml_path)[1])
                self.saved_table = spec.copy_table(self.table)
            except FabError:
                pass
        if err:
            self.run_lines += ["", "Generate failed: " + plain_error(err)]
            self.run_err = True
            self.btn_log.Show(True)
        else:
            self.run_lines += ["", text or "Done."]
        if not self.draw.changed:                            # Generate may have corrected stack-up labels in it
            self.draw = spec.DrawText(self._toml_text())
        self.run_table = spec.copy_table(self.table)
        self.feed.refresh_now()                              # the board on disk changed
        self.refresh()

    def on_pdf(self, _evt=None):
        """Show the PDFs that exist for this board and open the chosen one."""
        pdfs = spec.output_pdfs(self.pcb)
        if self.running or not pdfs:
            return
        menu = wx.Menu()
        for label, path in pdfs:
            item = menu.Append(wx.ID_ANY, label, str(path))   # the path is the item's help text
            self.Bind(wx.EVT_MENU, lambda e, f=path: self._open_pdf(f), item)
        self._popup(menu)
        menu.Destroy()

    def _popup(self, menu):
        """Show the menu under the button (it returns when the menu closes; tests replace this)."""
        self.btn_pdf.PopupMenu(menu, (0, self.btn_pdf.GetSize().height))

    def _open_pdf(self, path):
        if not self.opener(str(path)):
            self.run_lines.append(f"{path.name} could not be opened.")
            self.msg.ChangeValue("\n".join(self.run_lines))

    def on_log(self, _evt=None):
        path = self.pcb.parent / "fabrication" / "fabspec.log"
        if not path.is_file() or not wx.LaunchDefaultApplication(str(path)):
            self.run_lines.append(f"The log file {path.name} could not be opened.")
            self.msg.ChangeValue("\n".join(self.run_lines))

    def on_draft(self, _evt=None):
        pid = self.spec.preset_id
        if self.running or not pid or not self.draft_fn:
            return
        self._start("Creating the draft…", lambda: self.draft_fn(pid), self._drafted)

    def _drafted(self, _text, err):
        if err:
            self.run_lines += ["", "The draft was not made: " + err]
            self.run_err = True
            self.refresh()
            return
        self.data, orig = spec.read_spec_table(self.toml_path)
        self.legacy = False
        self.draw = spec.DrawText(self._toml_text())
        self.groups = self.draw.groups
        self.table = spec.copy_table(orig)
        self.saved_table = spec.copy_table(orig)
        self.mode = spec.window_mode(True, True, drafted=True)
        for i in range(1, self.book.GetPageCount()):
            self.book.GetPage(i).Enable(True)      # first: a disabled label does not wrap when it is set
        self._rebuild_elements()
        self.run_lines = ["The draft is written to " + self.toml_path.name + "."]
        self.run_table = spec.copy_table(self.table)
        self.refresh()
        wx.CallAfter(self._relayout)

    def _rebuild_elements(self):
        """The element tree and the preview again, from the drawing file that now exists."""
        self._fill_tree()
        self.elem_scroll.Layout()
        self.feed.refresh_now()

    # ------------------------------------------------------------ save
    def ask_replace(self, old, new):
        """Show the notes a legacy toml would lose; True to go on (tests replace this)."""
        diff = "\n".join(difflib.unified_diff(old, new, "current [notes].text", "generated from [spec]", lineterm=""))
        dlg = DiffDialog(self, "Replace the notes?",
                         "This drawing has literal notes and no [spec] yet. Saving makes the notes come "
                         "from the spec (the old text stays in the file but is no longer used). "
                         "Differences:", diff or "(no differences)")
        try:
            return dlg.ShowModal() == wx.ID_OK
        finally:
            dlg.Destroy()

    def write(self):
        """Write the [spec] table; False when nothing was written."""
        try:
            s = spec.resolve(self.lib, self.table, self.facts, groups=self.groups, samples=self.draw.samples)
        except FabError as e:
            wx.MessageBox(str(e), "FabSpec", wx.OK | wx.ICON_ERROR, self)
            return False
        if self.legacy:
            old = str(self.data["notes"]["text"]).strip("\n").split("\n")
            if not self.ask_replace(old, spec.render_notes(s).strip("\n").split("\n")):
                return False
        try:
            if self.draw.changed:                   # the sample items first: write_spec keeps every other byte
                with open(self.toml_path, "w", encoding="utf-8", newline="") as fh:
                    fh.write(self.draw.text)
            spec.write_spec(self.toml_path, self.table)
            self.draw = spec.DrawText(self._toml_text())       # what is on disk now
        except (FabError, OSError) as e:
            wx.MessageBox(str(e), "FabSpec", wx.OK | wx.ICON_ERROR, self)
            return False
        self.saved_table = spec.copy_table(self.table)
        self.saved, self.legacy = True, False
        self.note = "Saved."
        self.refresh()
        return True

    def on_apply(self, _evt=None):
        self.write()

    def on_ok(self, _evt=None):
        if self.spec.conflicts:
            return
        if spec.copy_table(self.table) != self.saved_table or self.draw.changed or not self.toml_path.exists() or self.legacy:
            if not self.write():
                return
        self.EndModal(wx.ID_OK)


def fabspec_window(parent, pcb, toml, *, facts=None, cli_exe=None, generate, create_draft=None, read_facts=None,
                   board_open=None):
    """The one FabSpec window: the spec pages with the sheet preview, the Outputs page, Generate and
    OK, Cancel and Apply.  `generate(outputs, report) -> summary text` runs in a worker thread (it
    raises FabError on failure; `report(line)` may be called from it).  `create_draft(preset_id)`
    is given when the board has no drawing file: the window then waits on the Standard and preset
    page for "Create draft", which calls it and loads the file it wrote.  `board_open() -> bool` says
    whether the board is still open in KiCad; when it no longer is, the window closes (a running
    Generate finishes first; unsaved edits are asked about once).  Returns when closed."""
    dlg = SpecDialog(parent, toml, pcb, facts=facts, cli_exe=cli_exe, generate=generate,
                     create_draft=create_draft, read_facts=read_facts, board_open=board_open)
    try:
        dlg.ShowModal()
    finally:
        dlg.Destroy()


class Progress:
    """`.report(msg)` from any thread; `.run(fn, *args, **kwargs)` runs `fn` in a thread
    while the dialog pulses, and returns its result (or raises what it raised)."""

    def __init__(self, parent, title):
        self.msg = "Working..."
        self.dlg = wx.ProgressDialog(title, self.msg, parent=parent, style=wx.PD_APP_MODAL | wx.PD_ELAPSED_TIME)

    def _set(self, msg):
        self.msg = msg

    def report(self, msg):
        wx.CallAfter(self._set, str(msg))

    def run(self, fn, *args, **kwargs):
        box = {}

        def work():
            try:
                box["result"] = fn(*args, **kwargs)
            except BaseException as e:          # re-raised in the calling thread
                box["error"] = e

        th = threading.Thread(target=work, daemon=True)
        th.start()
        while th.is_alive():
            self.dlg.Pulse(self.msg)
            time.sleep(0.05)
        th.join()
        if "error" in box:
            raise box["error"]
        return box.get("result")

    def close(self):
        self.dlg.Destroy()


@contextlib.contextmanager
def progress(parent, title):
    """with progress(parent, "Packaging") as p: result = p.run(work, report=p.report)"""
    p = Progress(parent, title)
    try:
        yield p
    finally:
        p.close()
