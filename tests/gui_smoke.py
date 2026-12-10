#!/usr/bin/env python3
"""gui_smoke.py -- build the fabspec spec dialog, screenshot every page, drive it by events

By-hand smoke test of fabspec/gui.py with wx (KiCad's bundled Python on Windows).  Without
--real it opens the spec editor on tests/fixtures/e (a toml copy in OUT_DIR, the small test
library), saves a PNG of every page, then drives the widgets by their handlers and checks the
resulting `[spec]` table: a preset switch with one field locked, a Custom value, a note that
cannot be ticked while its condition is false, a drawing element that a shown note relies on, a
field the board states, Board Setup facts read again while the window is open, the conflict list
that disables OK, a modal Save and the progress dialog, and the hover text.  With --real it opens
the real library on PCB and TOML (scratch copies of a real board and its fab_drawing.toml, with
or without a `[spec]`), saves a PNG of every page, checks the sheet preview and its enlarged
window, then the FabSpec window: the Outputs page, Generate running, done and failed (a stub
generate, which writes stub PDFs into the board folder's fabrication/), and draft mode.
The theme is chosen on the command line; run once per theme.

Usage:
  <KiCad's bundled python> -I -B tests/gui_smoke.py OUT_DIR [--theme light|dark|kicad]
  <KiCad's bundled python> -I -B tests/gui_smoke.py OUT_DIR [--theme T] --real PCB TOML
  gui_smoke.py -h | --help

--theme kicad uses gui.make_app(), which follows KiCad's own setting (appearance.app_theme in
its kicad_common.json); light and dark force the appearance.  The default is light.

Outputs:
  PNGs in OUT_DIR (initial-N-<page>.png and one per scenario in the fixture run; real-N-<page>.png,
  real-preview-*.png and window-*.png with --real), a working copy of the toml there, and "ok"/"FAIL" lines on stdout.  Exit status 0
  when every check passes, 1 when a check failed, 2 on a bad command line.  Look at the PNGs to
  check that each widget is present and nothing is clipped; the layout judgement is the user's.

"""
import shutil
import sys
import time
from pathlib import Path

TREE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(TREE))          # -I drops the script's directory from sys.path

FX = TREE / "tests" / "fixtures" / "e"
FAILS = []


def check(name, cond):
    print(("ok   " if cond else "FAIL ") + name)
    if not cond:
        FAILS.append(name)


def parse(args):
    """-> (out dir, theme, (pcb, toml) or None) or None for a bad command line."""
    theme, real, rest = "light", None, []
    it = iter(args)
    for a in it:
        if a == "--theme":
            theme = next(it, "")
        elif a == "--real":
            real = (next(it, ""), next(it, ""))
        else:
            rest.append(a)
    if len(rest) != 1 or theme not in ("light", "dark", "kicad") or (real and not all(real)):
        return None
    return Path(rest[0]), theme, (Path(real[0]), Path(real[1])) if real else None


def main():
    args = sys.argv[1:]
    if args in (["-h"], ["--help"]):
        print(__doc__)
        return 0
    parsed = parse(args)
    if parsed is None:
        print(__doc__)
        return 2
    out, theme, real = parsed
    out.mkdir(parents=True, exist_ok=True)
    import wx
    from fabspec import gui

    if theme == "kicad":
        app = gui.make_app()
        print("KiCad's setting:", gui.kicad_theme(), "-> dark" if gui.is_dark() else "-> light")
    else:
        app = wx.App(False)
        app.SetAppearance(wx.App.Appearance.Dark if theme == "dark" else wx.App.Appearance.Light)
    check(f"the {theme} theme is in force", gui.is_dark() == (theme == "dark") or theme == "kicad")

    def shot(win, name):
        win.Refresh()
        win.Update()
        pump(wx, 1.2)                         # let the native controls and timers finish
        win.Raise()
        pump(wx, 0.2)
        x, y = win.GetScreenPosition()
        w, h = win.GetSize()
        bmp = wx.Bitmap(w, h)
        mdc = wx.MemoryDC(bmp)
        mdc.Blit(0, 0, w, h, wx.ScreenDC(), x, y)     # a screen grab: native controls paint into it
        mdc.SelectObject(wx.NullBitmap)
        bmp.SaveFile(str(out / name), wx.BITMAP_TYPE_PNG)

    def pages(dlg, prefix):
        for i in range(dlg.book.GetPageCount()):
            dlg.book.SetSelection(i)
            slug = dlg.book.GetPageText(i).lower().replace(" and ", "-").replace(" ", "-")
            shot(dlg, f"{prefix}-{i}-{slug}.png")

    if real:
        return run_real(wx, gui, out, real, pages, shot)
    return run_fixture(wx, gui, out, shot, pages)


def run_real(wx, gui, out, real, pages, shot):
    """The dialog on the real library and a scratch copy of a real board and its toml."""
    from fabspec import spec
    pcb, src = real
    toml = out / "fab_drawing.toml"
    shutil.copy(src, toml)
    t0 = time.time()
    d = gui.SpecDialog(None, toml, pcb)
    print(f"built in {time.time() - t0:.2f} s")
    d.Show()
    d.Raise()
    check("six pages (real library)", d.book.GetPageCount() == 6)
    t0 = time.time()
    d.refresh()
    print(f"one refresh: {time.time() - t0:.2f} s")
    print("conflicts:", [c.message for c in d.spec.conflicts] or "none")
    print("warnings:", d.spec.warnings or "none")
    print("preset:", d.spec.preset_id or "(none)", "| spec in the toml:", spec.read_spec_table(toml)[1] is not None)
    board = [k for k, r in d.rows.items() if d.spec.source[k] == "board"]
    print("fields the board states:", board or "none")
    check("every board-stated field is disabled and has no Keep box",
          all(not any(w.IsEnabled() for w in d.rows[k].ctls) and not d.rows[k].keep.IsShown() for k in board))
    unused = list(d.spec.unused)
    print("fields no shown note uses:", unused or "none")
    check("every unused field is disabled, has no Keep box and shows why",
          all(not any(w.IsEnabled() for w in d.rows[k].ctls) and not d.rows[k].keep.IsShown()
              and d.rows[k].reason.IsShown() and d.rows[k].reason.GetLabel() for k in unused))
    print("notes off because their element is not drawn:", sorted(d.spec.auto_off) or "none")
    check("those notes are greyed with a reason", all(
        not d.note_rows[n]["cb"].IsEnabled() and "Not drawn" in d.note_rows[n]["reason"].GetLabel()
        for n in d.spec.auto_off))
    bad = clipped(d)
    print("cut off at the default size:", bad or "nothing")
    check("nothing is cut off at the default size", not bad)
    braces = []
    for oid, r in d.rows.items():
        texts = [r.label.GetLabel(), r.reason.GetLabel(), r.src.GetLabel()]
        if r.choice:
            texts += [r.choice.GetString(k) for k in range(r.choice.GetCount())]
        braces += [f"{oid}: {t}" for t in texts if "{" in t or "}" in t]
    braces += [f"note: {x['cb'].GetLabel()} / {x['reason'].GetLabel()}" for x in d.note_rows.values()
               if "{" in x["cb"].GetLabel() + x["reason"].GetLabel()]
    print("labels with a brace:", braces or "none")
    check("no visible label contains a brace", not braces)
    pages(d, "real")
    preview_checks(wx, d, shot, "default")
    d.SetSize(d.GetMinSize())
    d.Layout()
    pump(wx, 1.0)
    bad = clipped(d)
    print("cut off at the minimum size:", bad or "nothing")
    check("nothing is cut off at the minimum size", not bad)
    pages(d, "real-min")
    preview_checks(wx, d, shot, "min", deep=False)
    modal_enlarge(wx, d)
    d.Destroy()
    run_window(wx, gui, out, pcb, src, shot)
    end = time.time() + 40                       # a preview render may still be running at exit
    while list(pcb.parent.glob(".fabspec-*")) and time.time() < end:
        pump(wx, 1)
    left = [x.name for x in pcb.parent.glob(".fabspec-*")]
    check("no scratch folder is left next to the board", not left)
    return 1 if FAILS else 0


def window_clipped(d):
    """What is cut off in the window outside the pages: the banner, the message box, the button row."""
    out, edge = [], d.GetScreenRect()
    for w in (d.btn_gen, d.btn_log, d.gauge, d.btn_ok, d.btn_cancel, d.btn_apply, d.btn_draft, d.banner_text, d.msg):
        r = w.GetScreenRect()
        if w.IsShownOnScreen() and (r.right > edge.right or r.bottom > edge.bottom):
            out.append(f"{w.GetLabel()[:24] or type(w).__name__}: {r.right}>{edge.right}")
    t = d.banner_text
    if t.IsShownOnScreen() and t.GetBestSize().height > t.GetSize().height + 1:
        out.append("the banner text is taller than its space")
    return out


def window_braces(d):
    texts = [d.banner_text.GetLabel(), d.msg.GetValue(), d.btn_gen.GetLabel(), d.btn_draft.GetLabel(), d.btn_log.GetLabel()]
    texts += [cb.GetLabel() for cb in d.out_boxes.values()] + [w.GetLabel() for w in d.out_why.values()]
    return [t for t in texts if "{" in t or "}" in t]


def disabled_buttons(d):
    return not any(b.IsEnabled() for b in (d.btn_gen, d.btn_ok, d.btn_cancel, d.btn_apply))


def run_window(wx, gui, out, pcb, src, shot):
    """The one FabSpec window: the Outputs page, Generate running / done / failed, draft mode."""
    from fabspec import FabError, spec
    wdir = out / "window"
    wdir.mkdir(exist_ok=True)
    toml = wdir / "fab_drawing.toml"
    shutil.copy(src, toml)
    fail = {"now": False}
    calls = []
    folder = pcb.parent / "fabrication"
    folder.mkdir(exist_ok=True)                   # fake_generate writes its stub PDFs there
    stubs = [folder / f"{pcb.stem}{x}.pdf" for x in ("_FAB_DRAWING", "_ASSEMBLY", "")]
    for f in stubs:                               # left by an earlier run of this smoke
        if f.is_file() and f.stat().st_size < 1000:
            f.unlink()

    def fake_generate(outputs, report):
        calls.append(list(outputs))
        for line in ("Saving the board in KiCad.", "Writing the drawing into the board.", "Plotting the drawing sheets."):
            report(line)
            time.sleep(0.4)
        time.sleep(1.5)
        if fail["now"]:
            raise FabError("The board could not be plotted: kicad-cli stopped with exit code 3.")
        for f in stubs:
            f.write_bytes(b"%PDF-1.4 stub\n")
        return "Done: 3 files in the fabrication folder.\n  FAB_DRAWING.pdf\n  fabrication.zip"

    def fake_draft(preset):
        with open(toml_d, "x", encoding="utf-8", newline="") as f:
            f.write(Path(src).read_text(encoding="utf-8"))
        return ""

    toml_d = wdir / "draft" / "fab_drawing.toml"
    toml_d.parent.mkdir(exist_ok=True)

    d = gui.SpecDialog(None, toml, pcb, generate=fake_generate, create_draft=fake_draft)
    opened = []
    d.opener = lambda path: opened.append(path) or True
    asked, replaced = [], []
    d.confirm = lambda title, text, yes=None, no=None: asked.append(text) or True
    d.ask_replace = lambda old, new: replaced.append(1) or True
    d.Show()
    d.Raise()
    n = d.book.GetPageCount()
    check("the window has seven pages and Outputs is the last", n == 7 and d.book.GetPageText(n - 1) == "Outputs")
    check("the window is called FabSpec and names the board", d.GetTitle() == f"FabSpec — {pcb.name}")
    check("normal mode: no banner, Generate, OK and Apply follow the state",
          d.mode == "normal" and not d.banner.IsShown() and d.btn_gen.IsEnabled() and d.btn_ok.IsEnabled())
    check("Generate is left of OK (the Plot dialog's row)", d.btn_gen.GetScreenPosition().x < d.btn_ok.GetScreenPosition().x)
    check("Open PDF is next to Generate, off with a hover that says why, on a board with no PDFs",
          d.btn_pdf.GetScreenPosition().x > d.btn_gen.GetScreenPosition().x and not d.btn_pdf.IsEnabled()
          and "No PDF has been generated" in gui.tip_text(d.btn_pdf))
    d.book.SetSelection(n - 1)
    pump(wx, 0.5)
    check("five output boxes, each with hover text and a description",
          list(d.out_boxes) == list(spec.OUTPUTS) and all(gui.tip_text(cb) and d.out_why[o].GetLabel()
                                                           for o, cb in d.out_boxes.items()))
    check("by default every output is ticked and the zip's three inputs are greyed",
          all(cb.GetValue() for cb in d.out_boxes.values())
          and not any(d.out_boxes[o].IsEnabled() for o in ("fab_pdf", "gerbers", "schematic")))
    d.out_boxes["zip"].SetValue(False)
    d.on_output()
    check("the zip off frees its three inputs", all(d.out_boxes[o].IsEnabled() for o in ("fab_pdf", "gerbers", "schematic")))
    d.out_boxes["gerbers"].SetValue(False)
    d.on_output()
    d.out_boxes["zip"].SetValue(True)
    d.on_output()
    check("the zip on turns its inputs back on and greys them", d.out_boxes["gerbers"].GetValue()
          and not d.out_boxes["gerbers"].IsEnabled() and "needs this one" in gui.tip_text(d.out_boxes["gerbers"]))
    shot(d, "window-outputs.png")
    bad = clipped(d) + window_clipped(d)
    check(f"nothing is cut off in the window at the default size ({bad or 'nothing'})", not bad)
    check("no label of the new controls has a brace", not window_braces(d))

    # Generate: running
    d.on_generate()
    pump(wx, 1.0)
    check("a running Generate asks once", len(asked) == 1 and "reloads it" in asked[0])
    check("while it runs: every button is off, the progress shows, the pages are off",
          d.running and disabled_buttons(d) and d.gauge.IsShown() and not d.book.IsEnabled())
    check("while it runs: Open PDF is off too", not d.btn_pdf.IsEnabled())
    check("while it runs: the report lines reach the message box", "Saving the board in KiCad." in d.msg.GetValue())
    shot(d, "window-running.png")
    bad = window_clipped(d)
    check(f"running: nothing is cut off ({bad or 'nothing'})", not bad)
    done = wait_for(wx, lambda: not d.running, 30)
    check("Generate finishes", done is not None)
    pump(wx, 0.5)
    check("done: the summary is shown, the buttons are back, no log button",
          "fabrication.zip" in d.msg.GetValue() and d.btn_gen.IsEnabled() and d.btn_ok.IsEnabled()
          and d.btn_cancel.IsEnabled() and d.book.IsEnabled() and not d.btn_log.IsShown() and not d.gauge.IsShown())
    check("Generate got the five outputs", calls and calls[0] == list(spec.OUTPUTS))
    shot(d, "window-done.png")
    check("done: nothing opened by itself and Open PDF is on", d.btn_pdf.IsEnabled() and not opened)
    seen = {}

    def fake_popup(menu):          # never a real popup: it would block the loop and need a click
        items = menu.GetMenuItems()
        seen["labels"] = [i.GetItemLabelText() for i in items]
        seen["help"] = [i.GetHelp() for i in items]
        if seen.get("pick") is not None:
            d.ProcessEvent(wx.CommandEvent(wx.wxEVT_MENU, items[seen["pick"]].GetId()))   # wx's own event, not the desktop's

    d._popup = fake_popup
    d.on_pdf()
    check("the Open PDF menu lists the three PDFs in order, each with its path",
          seen.get("labels") == ["Fab drawing", "Assembly drawing", "Schematic"]
          and [Path(h).name for h in seen["help"]] == [f.name for f in stubs])
    seen["pick"] = 2
    d.on_pdf()
    check("choosing an entry opens that file with the system's viewer", opened == [str(stubs[2])])
    d.on_generate()
    pump(wx, 0.5)
    check("while a second Generate runs: Open PDF is off although the PDFs exist", d.running and not d.btn_pdf.IsEnabled())
    wait_for(wx, lambda: not d.running, 30)
    check("the confirmation is asked once per window", len(asked) == 1 and len(calls) == 2)

    # Generate: failed
    fail["now"] = True
    d.on_generate()
    wait_for(wx, lambda: not d.running, 30)
    pump(wx, 0.5)
    check("failed: the error is shown in the error tint with Open log",
          "stopped with exit code 3" in d.msg.GetValue() and d.run_err and d.btn_log.IsShown()
          and d.msg.GetBackgroundColour() == gui._error_tint())
    shot(d, "window-failed.png")
    bad = window_clipped(d)
    check(f"failed: nothing is cut off ({bad or 'nothing'})", not bad)
    d.out_boxes["assembly"].SetValue(False)
    d.on_output()
    pump(wx, 0.3)
    check("a change of the settings clears the old run text and the log button", not d.run_err and not d.btn_log.IsShown())

    # the minimum size
    d.SetSize(d.GetMinSize())
    d.Layout()
    pump(wx, 1.0)
    d.book.SetSelection(n - 1)
    bad = clipped(d) + window_clipped(d)
    check(f"nothing is cut off in the window at the minimum size ({bad or 'nothing'})", not bad)
    shot(d, "window-outputs-min.png")
    d.Destroy()
    pump(wx, 1.0)                        # the window is deleted when the loop is idle
    check("closing the window ran its cleanup (the preview feed is closed)", d.closed and d.feed.closed)

    # draft mode
    dd = gui.SpecDialog(None, toml_d, pcb, generate=fake_generate, create_draft=fake_draft)
    dd.confirm = d.confirm
    dd.Show()
    dd.Raise()
    pump(wx, 0.8)
    check("draft mode: the banner asks for a preset, Create draft is off until one is chosen",
          dd.mode == "draft" and dd.banner.IsShown() and "Choose a preset" in dd.banner_text.GetLabel()
          and dd.btn_draft.IsShown() and not dd.btn_draft.IsEnabled())
    check("draft mode: only the first page works; Generate, OK and Apply are off",
          dd.book.GetPage(0).IsEnabled() and not any(dd.book.GetPage(i).IsEnabled() for i in range(1, 7))
          and not dd.btn_gen.IsEnabled() and not dd.btn_ok.IsEnabled()
          and dd.btn_cancel.IsEnabled())
    shot(dd, "window-draft-before.png")
    dd.preset_ctl.SetSelection(1)
    dd.on_preset()
    pump(wx, 0.5)
    check("draft mode: a preset turns Create draft on", dd.btn_draft.IsEnabled() and not toml_d.exists())
    shot(dd, "window-draft-preset.png")
    bad = clipped(dd) + window_clipped(dd)
    check(f"draft mode: nothing is cut off ({bad or 'nothing'})", not bad)
    dd.on_draft()
    wait_for(wx, lambda: not dd.running, 30)
    pump(wx, 0.5)
    check("after Create draft: the file exists and everything works",
          toml_d.exists() and dd.mode == "drafted" and all(dd.book.GetPage(i).IsEnabled() for i in range(7))
          and dd.btn_gen.IsEnabled() and "TODO" in dd.banner_text.GetLabel() and "FORMAT.md" in dd.banner_text.GetLabel()
          and not dd.btn_draft.IsShown())
    check("after Create draft: the drawing elements are listed", len(dd.element_rows) > 0)
    dd.book.SetSelection(0)
    shot(dd, "window-draft-after.png")
    show_elements(wx, dd)
    check("after Create draft: the preview works", wait_for(wx, lambda: dd.pane.view.bundle is not None, 90) is not None)
    shot(dd, "window-draft-after-elements.png")
    bad = clipped(dd) + window_clipped(dd)
    check(f"after Create draft: nothing is cut off ({bad or 'nothing'})", not bad)
    dd.Destroy()

    # a real draft: GD&T is switched on from the window by ticking its note (round 3)
    from fabspec import draft as draftmod, spec as specmod
    from tests import boardfill
    gdir = wdir / "gdt"
    gdir.mkdir(exist_ok=True)
    gpcb, gtoml = gdir / "rect.kicad_pcb", gdir / "fab_drawing.toml"
    shutil.copy(TREE / "tests" / "fixtures" / "b" / "rect" / "rect.kicad_pcb", gpcb)
    with boardfill.patch():
        gtext = draftmod.draft(gpcb, "nasa-gsfc-class3a-space", "2026-01-02", [].append)
    with open(gtoml, "w", encoding="utf-8", newline="") as fh:
        fh.write(gtext)
    g = gui.SpecDialog(None, gtoml, gpcb, facts=boardfill.filled(specmod.board_facts(gpcb)))
    g.Show()
    g.Raise()
    pump(wx, 0.5)
    note, el = g.note_rows["datum_frame"], g.element_rows["datums"]
    check("a fresh draft: the datums element shows off and can be ticked, its note too",
          not el["cb"].GetValue() and el["cb"].IsEnabled() and not note["cb"].GetValue() and note["cb"].IsEnabled()
          and not el["reason"].GetLabel() and not note["reason"].GetLabel())
    note["cb"].SetValue(True)
    g.on_note_check("datum_frame")
    pump(wx, 0.5)
    check("ticking the note switches the element on and adds the samples, one message",
          note["cb"].GetValue() and el["cb"].GetValue() and g.draw.changed and "samples" in g.msg.GetValue()
          and "Datum A" in g.msg.GetValue())
    check("the toml on disk is not touched until Apply", specmod.sample_groups(gtoml.read_text(encoding="utf-8")) >= {"datums"})
    g.on_apply()
    saved = gtoml.read_text(encoding="utf-8")
    check("Apply writes the sample items live and keeps the rest", "\n[[sheet1]]\ntype = \"datum\"" in saved
          and "datums" not in specmod.sample_groups(saved) and not g.draw.changed)
    shot(g, "window-gdt-on.png")
    g.Destroy()

    # draft mode: the draft fails
    def bad_draft(preset):
        raise FabError("fab_drawing.toml already exists; the draft will not overwrite it.")
    toml_f = wdir / "nodraft" / "fab_drawing.toml"
    df = gui.SpecDialog(None, toml_f, pcb, generate=fake_generate, create_draft=bad_draft)
    df.Show()
    df.preset_ctl.SetSelection(1)
    df.on_preset()
    df.on_draft()
    wait_for(wx, lambda: not df.running, 30)
    pump(wx, 0.3)
    check("a failed draft stays in draft mode and shows the error",
          df.mode == "draft" and df.run_err and "will not overwrite" in df.msg.GetValue())
    df.Destroy()
    pump(wx, 0.5)
    for f in stubs:
        f.unlink(missing_ok=True)


def pump(wx, secs):
    """Run the event loop for `secs` (wx.Yield does not fire wx.CallLater timers; a loop does)."""
    loop = wx.GUIEventLoop()
    active = wx.EventLoopActivator(loop)
    t0 = time.time()
    while time.time() - t0 < secs:
        while loop.Pending():
            loop.Dispatch()
        wx.GetApp().ProcessPendingEvents()          # wx.CallAfter's events
        loop.ProcessIdle()
        time.sleep(0.02)
    del active


def wait_for(wx, cond, secs=120):
    """Run the event loop until `cond()`; -> seconds waited, or None on a timeout."""
    t0 = time.time()
    while time.time() - t0 < secs:
        pump(wx, 0.05)
        if cond():
            return time.time() - t0
    return None


def show_elements(wx, d):
    d.book.SetSelection(next(i for i in range(d.book.GetPageCount()) if d.book.GetPage(i) is d.elements_page))
    pump(wx, 0.3)


def preview_checks(wx, d, shot, tag, deep=True):
    """The sheet preview on the Drawing elements page, and (deep) its enlarged window."""
    show_elements(wx, d)
    t = wait_for(wx, lambda: d.feed.current(1) or d.feed.error or d.feed.refuse)
    if d.feed.refuse:                    # Board Setup leaves settings unset: nothing is drawn
        check(f"[{tag}] sheet 1 is drawn on the page (refused: {d.feed.refuse})", False)
        shot(d, f"real-preview-{tag}.png")
        return
    check(f"[{tag}] sheet 1 is drawn on the page", t is not None and d.feed.current(1) and not d.feed.error
          and d.pane.view.bundle is not None)
    print(f"[{tag}] preview error: {d.feed.error or 'none'}")
    if deep and t is not None:
        print(f"[{tag}] sheet 1 first drawn {t:.1f} s after the page was shown")
    shot(d, f"real-preview-{tag}.png")
    if not deep:
        return
    sheets = d.feed.sheets
    print(f"[{tag}] the drawing has {sheets} sheet(s)")
    check(f"[{tag}] the sheet choice shows only with two sheets", d.pane.choice.IsShown() == (sheets == 2))
    t0 = time.time()
    d.feed.refresh_now()
    check(f"[{tag}] 'Updating preview' shows while the old image stays",
          d.pane.status_text == "Updating preview…" and d.pane.view.bundle is not None)
    wait_for(wx, lambda: d.feed.running is None and not d.feed.queued)
    print(f"[{tag}] refresh of sheet 1: {time.time() - t0:.1f} s")
    check(f"[{tag}] the status line is empty again", d.pane.status_text == "")
    first = d.pane.shown
    if sheets == 2:
        d.pane.choice.SetSelection(1)
        t0 = time.time()
        d.pane._chose(None)
        wait_for(wx, lambda: d.feed.current(2) or d.feed.error)
        print(f"[{tag}] first draw of sheet 2: {time.time() - t0:.1f} s")
        check(f"[{tag}] sheet 2 is a different image", d.feed.current(2) and d.pane.shown is not first)
        shot(d, f"real-preview-{tag}-sheet2.png")
        d.pane.choice.SetSelection(0)
        d.pane._chose(None)
    # a setting change: the old image stays, the status says so, then the new one replaces it
    gone = next((k for k in ("drill_table", "stackup") if k in d.element_rows), None)
    if gone:
        before, gen = d.pane.shown, d.feed.gen
        d.element_rows[gone]["cb"].SetValue(False)
        d.on_element(gone)
        check(f"[{tag}] a change marks the images out of date and says so",
              d.feed.gen == gen + 1 and d.pane.status_text == "Updating preview…" and d.pane.shown is before)
        t0 = time.time()
        check(f"[{tag}] nothing is drawn during the pause", d.feed.running is None)
        wait_for(wx, lambda: d.feed.current(1) or d.feed.error)
        print(f"[{tag}] change to new image: {time.time() - t0:.1f} s (includes the {1.5} s pause)")
        check(f"[{tag}] switching '{gone}' off changes the sheet", d.pane.shown is not before and d.pane.shown != before)
        shot(d, f"real-preview-{tag}-{gone}-off.png")
        d.element_rows[gone]["cb"].SetValue(True)
        d.on_element(gone)
        wait_for(wx, lambda: d.feed.current(1) or d.feed.error)
    # the enlarged window
    d.pane.view.on_open()
    big = d.big
    check(f"[{tag}] a double click opens the enlarged window", big is not None and big.IsShown())
    check(f"[{tag}] it is resizable and has a maximise box",
          bool(big.GetWindowStyleFlag() & wx.RESIZE_BORDER) and bool(big.GetWindowStyleFlag() & wx.MAXIMIZE_BOX))
    wait_for(wx, lambda: big.pane.view.bundle is not None)
    shot(big, f"real-preview-{tag}-enlarged-fit.png")
    big.pane.view.set_zoom(4.0, (big.pane.view.GetSize()[0] // 2, big.pane.view.GetSize()[1] // 2))
    big.pane.view.pan[0] -= 120          # as a drag does
    big.pane.view._changed()
    pump(wx, 0.8)
    check(f"[{tag}] zoomed in: the label says so", big.pane.zoom_label.GetLabel() == "Zoom 400%")
    shot(big, f"real-preview-{tag}-enlarged-zoom.png")
    check(f"[{tag}] zoomed in: no band under the sheet (the empty status line is hidden and the view "
          f"reaches the window's bottom edge)", not big.pane.status.IsShown()
          and big.pane.view.GetScreenRect().bottom >= big.pane.GetScreenRect().bottom - 1)
    big.pane.view.fit()
    check(f"[{tag}] 'Fit to window' returns to 100%", big.pane.zoom_label.GetLabel() == "Zoom 100%")
    big.Maximize(True)
    pump(wx, 0.5)
    check(f"[{tag}] the window maximises", big.IsMaximized())
    big.Maximize(False)
    big.SetSize(big.GetMinSize())
    pump(wx, 0.6)
    bad = [w.GetLabel() for w in (big.pane.choice, *big.pane.buttons, big.pane.zoom_label)
           if w.IsShown() and w.GetScreenRect().right > big.pane.GetScreenRect().right + 1]
    check(f"[{tag}] its buttons fit at its minimum size ({bad or 'nothing cut off'})", not bad)
    shot(big, f"real-preview-{tag}-enlarged-min.png")
    ev = wx.KeyEvent(wx.wxEVT_CHAR_HOOK)
    ev.SetKeyCode(wx.WXK_ESCAPE)
    big._key(ev)
    pump(wx, 0.5)
    check(f"[{tag}] Escape closes the enlarged window", not big or not big.IsShown())    # a destroyed window is a false wx object


def modal_enlarge(wx, d):
    """The enlarged window works while the dialog is modal (as it is in KiCad)."""
    seen = {}

    def go():
        d.enlarge()
        for _ in range(3):
            wx.Yield()
        seen["enabled"] = d.big.IsEnabled() and d.big.pane.view.IsEnabled()
        seen["view"] = d.big.pane.view
        d.big.Close()
        wx.Yield()
        d.EndModal(wx.ID_CANCEL)

    d.Hide()
    wx.CallLater(300, go)
    d.ShowModal()
    check("the enlarged window can be used while the dialog is modal", seen.get("enabled") is True)
    check("closing the enlarged window stops its redraw timer and clears d.big",
          "view" in seen and not seen["view"].later.IsRunning() and d.big is None)


def clipped(d):
    """Labels of the option-row widgets whose right edge is outside their page: cut off on screen."""
    import wx
    out = []
    for i in range(d.book.GetPageCount()):
        d.book.SetSelection(i)
        page = d.book.GetPage(i)
        d.Layout()
        pump(wx, 0.4)                                        # let the size events (re-wrapping) run
        limit = page.GetScreenRect().right
        if page is d.elements_page:
            pane = d.pane
            for w in (pane.title, pane.status, pane.choice, pane.view, *pane.buttons,
                      *[x for r in d.element_rows.values() for x in (r["cb"], r["reason"])]):
                rect = w.GetScreenRect()
                if w.IsShownOnScreen() and (rect.right > limit + 1 or rect.bottom > page.GetScreenRect().bottom + 1):
                    out.append(f"drawing elements: {getattr(w, 'GetLabel', lambda: '')()[:24]} {rect.right}>{limit}")
            if pane.status.GetBestSize().height > pane.status.GetSize().height + 1:
                out.append("drawing elements: the status line is taller than its space")
        if getattr(d, "out_page", None) is page:
            for w in (*d.out_boxes.values(), *d.out_why.values()):
                if w.IsShownOnScreen() and w.GetScreenRect().right > limit + 1:
                    out.append(f"outputs: {w.GetLabel()[:24]} {w.GetScreenRect().right}>{limit}")
        for oid, r in d.rows.items():
            for w in (r.label, r.keep, r.req, r.ovr, r.src, r.reason, *r.ctls):
                if w.IsShownOnScreen() and w.GetScreenRect().right > limit + 1:
                    out.append(f"{oid}: {getattr(w, 'GetLabel', lambda: '')()[:24]} {w.GetScreenRect().right}>{limit}")
    return out


def choose(row, value):
    """Pick `value` in the row's drop-down the way a click does."""
    row.choice.SetSelection(next(i for i, (v, _) in enumerate(row.items) if v == value))
    row.on_choice()


def hover_checks(wx, gui, d, out):
    """Hover text (finding 4): it comes after a short rest, stays for as long as the pointer is on the
    control (no 32-second cap as with a native tooltip) and goes when the pointer leaves.  The pointer
    is simulated by HoverTips.look; the real timer is stopped meanwhile.  Saves the popup as hover-<theme>.png."""
    d.book.SetSelection(0)
    pump(wx, 0.4)
    ctl = next((c for r in d.rows.values() for c in r.ctls if gui.tip_text(c) and c.IsShownOnScreen()), None)
    check("a control with hover text is on the first page", ctl is not None)
    if ctl is None:
        return
    hv = gui._hover
    hv.Stop()
    hv.hide()
    pos = ctl.ClientToScreen(wx.Point(ctl.GetSize().width // 2, ctl.GetSize().height // 2))
    ms = wx.MouseState()
    if hv.find(pos) is not ctl:       # another program's window is over the control: the desktop decides
        print("note  hover: something else is on top of the window at the control, so the pointer position is simulated")
        hv.find = lambda at: ctl if at == pos else None
    hv.look(pos, 100.0, True, ms)
    check("no hover text at the first look", not (hv.pop and hv.pop.IsShown()))
    hv.look(pos, 100.2, True, ms)
    check("none before the rest time is over", not (hv.pop and hv.pop.IsShown()))
    hv.look(pos, 100.0 + gui.TIP_DELAY + 0.1, True, ms)
    check("hover text shows after the pointer has rested", bool(hv.pop and hv.pop.IsShown()))
    check("it holds the control's text", hv.shown == gui.tip_text(ctl) and hv.label.GetLabel() == hv.shown)
    pump(wx, 0.3)
    x, y = hv.pop.GetScreenPosition()
    w, h = hv.pop.GetSize()
    bmp = wx.Bitmap(w, h)
    mdc = wx.MemoryDC(bmp)
    mdc.Blit(0, 0, w, h, wx.ScreenDC(), x, y)
    mdc.SelectObject(wx.NullBitmap)
    bmp.SaveFile(str(out / ("hover-dark.png" if gui.is_dark() else "hover-light.png")), wx.BITMAP_TYPE_PNG)
    hv.look(pos, 100.0 + 3600.0, True, ms)
    check("it is still there an hour later (no timeout)", bool(hv.pop.IsShown()) and hv.owner is ctl)
    hv.look(pos, 100.0 + 7200.0, False, ms)
    check("it goes when the app is not the one in front", not hv.pop.IsShown())
    hv.look(pos, 200.0, True, ms)
    hv.look(pos, 200.0 + gui.TIP_DELAY + 0.1, True, ms)
    check("and comes back after a rest", bool(hv.pop.IsShown()))
    hv.look(wx.Point(-5000, -5000), 300.0, True, ms)
    check("it goes when the pointer leaves the control", not hv.pop.IsShown() and hv.owner is None)
    hv.__dict__.pop("find", None)
    hv.Start(gui.TIP_POLL)


def run_fixture(wx, gui, out, shot, pages):
    import tomllib as _t
    from fabspec import spec
    toml = out / "drawing.toml"
    shutil.copy(FX / "drawing.toml", toml)
    with open(toml, "a", encoding="utf-8") as fh:      # a datums item: the datums element exists
        fh.write('\n[[sheet1]]\ntype = "circle"\nc = "C"\nr = "R3"\ngroup = "datums"\n')
    before = toml.read_bytes()
    pcb, lib = FX / "board.kicad_pcb", FX / "lib"
    asked = []

    def dialog(path=toml, facts=None):
        d = gui.SpecDialog(None, path, pcb, library=lib, facts={} if facts is None else facts)
        d.confirm = lambda title, text: asked.append(text) or True
        d.Show()
        d.Raise()
        return d

    d = dialog()
    check("six pages", d.book.GetPageCount() == 6)
    check("nothing is cut off at the default size", not clipped(d))
    cert = d.rows["cert_no"]
    check("a field no shown note prints is disabled, has no Keep box and says why", not cert.text.IsEnabled()
          and not cert.keep.IsShown() and "No note uses it" in cert.reason.GetLabel())
    check("OK, Cancel and Apply", all(b.IsShown() for b in (d.btn_ok, d.btn_cancel, d.btn_apply)))
    pages(d, "initial")
    hover_checks(wx, gui, d, out)

    # 1. a preset switch with one field locked
    choose(d.rows["finish"], "hasl_snpb")
    choose(d.rows["qual_class"], "3")
    d.rows["finish"].keep.SetValue(True)
    d.rows["finish"].on_keep()
    check("Keep records the lock and the value", d.table["locked"] == ["finish"]
          and d.table["values"]["finish"] == "hasl_snpb")
    d.preset_ctl.SetSelection([p["id"] for p in d.presets].index("space") + 1)
    d.on_preset()
    check("the switch asked first and listed what reverts", len(asked) == 1 and "Class" in asked[0])
    check("the locked value stays, the other goes", d.table["preset"] == "space"
          and d.table["values"] == {"finish": "hasl_snpb"} and d.table["locked"] == ["finish"])
    q = d.rows["qual_class"]
    check("a required field is disabled with the marker and Override", not q.choice.IsEnabled()
          and q.req.IsShown() and q.ovr.IsShown())
    shot(d, "after-preset-switch.png")
    d.book.SetSelection(0)

    # 2. Custom
    choose(d.rows["colour"], "custom")
    d.rows["colour"].text.ChangeValue("MATTE BLUE")
    d.rows["colour"].on_text()
    check("Custom stores its text", d.table["values"]["colour"] == "custom"
          and d.table["custom"] == {"colour": "MATTE BLUE"} and d.rows["colour"].text.IsShown())
    d.book.SetSelection(1)
    shot(d, "custom-value.png")

    # 3. a note that cannot be ticked while its condition is false
    r = d.rows["thick_tol"]
    r.check.SetValue(True)
    r.on_check()
    check("a shown note that cites the hidden one is reported and blocks OK",
          [c.kind for c in d.spec.conflicts] == ["note_ref"] and not d.btn_ok.IsEnabled())
    d.table = spec.copy_table({})                    # no preset: nothing cites the thickness note
    d.refresh()
    r.check.SetValue(True)
    r.on_check()
    cb = d.note_rows["thickness"]["cb"]
    check("thickness is off, greyed and says what turns it on", not d.spec.note_on["thickness"] and not cb.IsEnabled()
          and "Shown when" in d.note_rows["thickness"]["reason"].GetLabel())
    check("the toleranced one is shown instead, so both are never ticked",
          d.spec.note_on["thickness_toleranced"] and not d.spec.conflicts
          and "thickness" not in d.table["notes"]["on"])
    d.book.SetSelection(4)
    shot(d, "note-cannot-be-ticked.png")
    r.check.SetValue(False)
    r.on_check()

    # 4. an element a shown note relies on
    nr = d.note_rows["datum_note"]
    nr["cb"].SetValue(True)
    d.on_note_check("datum_note")
    el = d.element_rows["datums"]
    check("the datum note is on", d.table["notes"]["on"] == ["datum_note"] and d.spec.note_on["datum_note"])
    check("datums cannot be switched off and the row names the note", not el["cb"].IsEnabled()
          and "refers to it" in el["reason"].GetLabel() and d.table["elements"]["off"] == [])
    d.book.SetSelection(5)
    shot(d, "element-pinned.png")
    nr["cb"].SetValue(False)
    d.on_note_check("datum_note")
    el["cb"].SetValue(False)
    d.on_element("datums")
    check("with the note off, datums can go off", d.table["elements"]["off"] == ["datums"])
    child = d.element_rows["fcf"]
    check("its child is disabled while it is off", not child["cb"].IsEnabled() and child["reason"].GetLabel())
    check("a note that needs the element cannot be ticked", not d.note_rows["datum_note"]["cb"].IsEnabled()
          and "Drawing elements" in d.note_rows["datum_note"]["reason"].GetLabel())
    d.book.SetSelection(5)
    shot(d, "element-off.png")

    # 5. other
    d.table["notes"]["custom"].append({"after": "thickness", "label": "", "text": "BAG EACH BOARD."})
    d.refresh()
    check("an added note is listed and numbered", "BAG EACH BOARD." in d.preview.GetValue()
          and "custom1" in d.note_rows)
    check("the preview shows KiCad escapes as drawn", "{dblquote}" not in d.preview.GetValue())
    check("nothing is written before Save", toml.read_bytes() == before)
    d.Destroy()

    # 6. a field the board states
    d = dialog(facts={"copper_finish": "ENIG", "mask_colour": "Black"})
    f = d.rows["finish"]
    check("a board field is disabled and shows the board's value", not f.choice.IsEnabled()
          and f.items[f.choice.GetSelection()][0] == "enig")
    check("its source is on an enabled label that says where to change it", f.src.IsEnabled()
          and "Only Board Setup sets this" in gui.tip_text(f.src) and "Board Setup >" in gui.tip_text(f.src) and not f.keep.IsShown())
    pages_one(d, shot, "board-sourced")
    d.Destroy()

    # 6b. Board Setup changes while the window is open: the facts are read again (finding 9a)
    d = dialog(facts={"copper_finish": None, "mask_colour": "Black"})
    check("an unset Board Setup field says so and stays locked", d.spec.source["finish"] == "unset"
          and not d.rows["finish"].choice.IsEnabled() and d.feed.refuse)
    d.read_facts = lambda: {"copper_finish": "ENIG", "mask_colour": "Black"}
    check("re-reading the board changes the fields", d.reload_facts() and d.spec.source["finish"] == "board"
          and not d.rows["finish"].choice.IsEnabled() and "finish" not in d.spec.unset)
    check("the same facts again change nothing", not d.reload_facts())

    def broken():
        raise OSError("no KiCad")
    d.read_facts = broken
    check("a reader that fails leaves the settings and says so", not d.reload_facts()
          and d.spec.source["finish"] == "board" and "could not be read again" in d.note)
    d.Destroy()

    # 7. a contradicting spec cannot be saved
    d = dialog()
    d.table["values"]["thick_tol"] = True
    d.table["notes"]["on"] = ["thickness"]
    d.refresh()
    check("OK and Apply are disabled and the list says why", not d.btn_ok.IsEnabled() and not d.btn_apply.IsEnabled()
          and "cannot be saved" in d.msg.GetValue())
    d.book.SetSelection(0)
    shot(d, "conflict.png")
    d.Destroy()

    # 8. Cancel changes nothing; a modal OK writes
    d2 = dialog()
    d2.Destroy()
    check("cancel leaves the file alone", toml.read_bytes() == before)
    saved = out / "saved.toml"
    shutil.copy(FX / "drawing.toml", saved)
    d3 = gui.SpecDialog(None, saved, pcb, library=lib, facts={})
    d3.preset_ctl.SetSelection([p["id"] for p in d3.presets].index("space") + 1)
    d3.on_preset()
    wx.CallLater(400, d3.on_ok)
    rc = d3.ShowModal()
    d3.Destroy()
    got = _t.loads(saved.read_text(encoding="utf-8"))
    check("OK writes [spec] and returns", rc == wx.ID_OK and got.get("spec", {}).get("preset") == "space")
    check("OK keeps the rest of the toml", saved.read_text(encoding="utf-8").startswith(
        (FX / "drawing.toml").read_text(encoding="utf-8").rstrip("\n")))
    # 10. progress: work in a thread, messages through wx.CallAfter, result and errors come back
    def work(report):
        report("step 1")
        time.sleep(0.3)
        return 42
    with gui.progress(None, "Smoke") as p:
        check("progress returns the result", p.run(work, p.report) == 42)
        try:
            p.run(lambda: (_ for _ in ()).throw(ValueError("boom")))
            check("progress re-raises", False)
        except ValueError:
            check("progress re-raises", True)
    return 1 if FAILS else 0


def pages_one(d, shot, name):
    d.book.SetSelection(1)
    shot(d, name + ".png")


if __name__ == "__main__":
    sys.exit(main())
