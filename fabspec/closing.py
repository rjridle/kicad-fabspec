"""closing.py -- when the FabSpec window should close because its KiCad project is gone

No wx and no KiCad here: the window (fabspec.gui) hands in what it knows as plain callables, so
the decision is checked by tests/test_i_closing.py without either.

`ProjectWatch.tick()` runs on a timer.  Decision (the user's, 2026-12-08):
  - a Generate that is running finishes first: nothing is asked of KiCad meanwhile, and the
    window closes after it, once the project is seen to be gone again;
  - with unsaved edits it asks once, save them or discard them, then closes;
  - with nothing unsaved it closes silently and writes nothing.
A window that stays open after its project is gone (the save failed) has Generate and Refresh preview
off, `blocked(watch)` giving the hover text: with another project open in KiCad, a call from that
window could act on the other board (Generate saves and reloads whichever board KiCad has open).
While the project may be closing (one miss seen, or gone) the window reads nothing from the board
either: `may_ask()`.
The project counts as gone only after `misses` ticks in a row that did not find it open, so one
failed or slow answer from KiCad (for instance while it reloads the board) closes nothing.

Usage:
  watch = closing.ProjectWatch(is_open, running, dirty, can_save, ask, save, close)
  watch.tick()            # -> what happened, one of the RESULTS

Outputs:
  tick() returns a word; the callables do the work (`close()` closes the window).

Library: imported by gui.py
"""

OPEN, UNSURE, RUNNING, BUSY = "open", "unsure", "running", "busy"      # nothing closed
CLOSED, SAVED, DISCARDED, KEPT = "closed", "saved", "discarded", "kept"  # the project was gone
RESULTS = (OPEN, UNSURE, RUNNING, BUSY, CLOSED, SAVED, DISCARDED, KEPT)
GONE_TIP = "The board is no longer open in KiCad, so this needs a FabSpec window opened on an open board"


def blocked(watch):
    """The hover text for a control that must stay off because the board is gone, else ''."""
    return GONE_TIP if watch is not None and watch.gone else ""


class ProjectWatch:
    """`is_open() -> bool` whether the board is still open in KiCad (False on any failure to say);
    `running() -> bool` a Generate is running; `dirty() -> bool` unsaved edits; `can_save() ->
    bool` whether they could be saved; `ask(can_save) -> "save" | "discard"` the one question;
    `save() -> bool` writes the drawing's toml, False when it did not; `close()` closes the window."""

    def __init__(self, is_open, running, dirty, can_save, ask, save, close, misses=2):
        self.is_open, self.running, self.dirty, self.can_save = is_open, running, dirty, can_save
        self.ask, self.save, self.close, self.misses = ask, save, close, misses
        self.missed = 0
        self.busy = self.done = self.gone = False          # inside tick (the question's popup runs timers); finished; seen gone

    def may_ask(self):
        """True when it is safe to send KiCad a request about the board (reading its facts): the
        project has not been missed since the last look and is open right now.  Once it may be
        closing (a miss, or gone) nothing is sent: a request that reaches KiCad while it tears the
        editor down timed out, froze this window, and kicad.exe then never exited."""
        if self.done or self.gone or self.missed:
            return False
        return bool(self.is_open())

    def tick(self):
        if self.done or self.busy:
            return BUSY
        if self.running():
            self.missed = 0
            return RUNNING
        if self.is_open():
            self.missed = 0
            return OPEN
        self.missed += 1
        if self.missed < self.misses:
            return UNSURE
        self.gone = self.busy = True
        try:
            result = CLOSED
            if self.dirty():
                can = bool(self.can_save())
                choice = self.ask(can)
                if can and choice != "discard":
                    if not self.save():
                        self.done = True       # asked once: the window stays, its own message says why
                        return KEPT
                    result = SAVED
                else:
                    result = DISCARDED
            self.done = True
            self.close()
            return result
        finally:
            self.busy = False
