"""boardfill.py -- fill the board facts that Board Setup leaves unset, for tests

FabSpec takes ten settings from Board Setup only and refuses a board that leaves one unset
(spec.resolve, strict).  Many tests use boards (fixtures, the Trailblazer boards) that leave
the finish or the mask or legend colour unset; they test something else, so they run with
`filled()` facts, through `patch()`.  A test of the refusal itself uses the unfilled facts.

Two ways, for two kinds of board:
- a COPY of a real board (the Trailblazer boards): `fill_file(pcb)` patches the copied .kicad_pcb's
  stackup so it states the finish and the mask and legend colours.  Never call it on an original.
- a fixture board that no test of Board Setup reads: filled(facts) -> a copy of `facts` with FILL's
  values where a fact is unset (None, "", "None", "Not specified"); patch() -> a mock patch of
  spec.board_facts that applies filled(), used as `self.enterContext(boardfill.patch())`.

raw is spec.board_facts as it was on import.  A test of the refusal itself reads the board unfilled.

Library: imported by the tests
"""
import re
import sys
from pathlib import Path
from unittest import mock

from fabtools import spec

raw = spec.board_facts          # the unfilled reader, for a test that wants the board as it is
FILL = {"copper_finish": "ENIG", "mask_colour": "Green", "legend_colour": "White"}
_UNSET = (None, "", "none", "not specified")


def filled(facts):
    out = dict(facts)
    for key, value in FILL.items():
        v = out.get(key)
        if v is None or (isinstance(v, str) and v.strip().lower() in _UNSET):
            out[key] = value
    return out


_COLOUR_BLOCKS = {"mask_colour": ("F.Mask",), "mask_colour_bottom": ("B.Mask",),
                  "legend_colour": ("F.SilkS",), "legend_colour_bottom": ("B.SilkS",)}


def _close(text, start):
    """Index just past the parenthesis that closes the one at `start` (strings hold no parentheses here)."""
    depth = 0
    for i in range(start, len(text)):
        if text[i] == "(":
            depth += 1
        elif text[i] == ")":
            depth -= 1
            if depth == 0:
                return i + 1
    raise ValueError("unbalanced parentheses")


def fill_file(pcb):
    """Patch the stackup of the COPIED board `pcb` so it states the finish, the mask colour and the
    legend colour (FILL's values) wherever it leaves them unset.  Returns `pcb`."""
    pcb = Path(pcb)
    text = pcb.read_bytes().decode("utf-8")
    facts = raw(pcb)
    a = text.index("(stackup")
    b = _close(text, a)
    stack = text[a:b]
    if "copper_finish" in FILL and facts.get("copper_finish") is None:
        want = f'(copper_finish "{FILL["copper_finish"]}")'
        if re.search(r'\(copper_finish\s+"[^"]*"\)', stack):
            stack = re.sub(r'\(copper_finish\s+"[^"]*"\)', want, stack)
        else:
            stack = stack[:-1] + want + ")"
    for key, (layer,) in _COLOUR_BLOCKS.items():
        if key not in ("mask_colour", "legend_colour") or facts.get(key) is not None:
            continue
        i = stack.find(f'(layer "{layer}"')
        if i < 0:                                       # no such row: add one (KiCad accepts the order)
            kind = "Top Solder Mask" if layer == "F.Mask" else "Top Silk Screen"
            stack = stack[:-1] + f'(layer "{layer}" (type "{kind}") (color "{FILL[key]}")))'
            continue
        j = _close(stack, i)
        block = re.sub(r'\s*\(color\s+"[^"]*"\)', "", stack[i:j])
        block = block[:-1] + f'(color "{FILL[key]}"))'
        stack = stack[:i] + block + stack[j:]
    pcb.write_bytes((text[:a] + stack + text[b:]).encode("utf-8"))
    return pcb


class _Patch:
    """spec.board_facts -> filled, on the `fabtools.spec` module that is current when it starts as
    well as the one this file imported (test_a_drawing swaps the module out and back, so code that
    imports it later gets another copy)."""

    def __enter__(self):
        mods = {id(m): m for m in (spec, sys.modules.get("fabtools.spec")) if m is not None}
        self._patches = [mock.patch.object(m, "board_facts", lambda pcb: filled(raw(pcb))) for m in mods.values()]
        for p in self._patches:
            p.start()
        return self

    def __exit__(self, *exc):
        for p in reversed(self._patches):
            p.stop()

    start, stop = __enter__, __exit__


def patch():
    return _Patch()
