"""test_g_gdt.py -- round 3 of the 2026-11-12 review: GD&T can be switched on in a drafted drawing

The finding: on a drafted board "Datums A, B and C" and "Basic dimensions" could never be ticked.  The
draft writes datums B and C, the frames and the hole tags only as commented-out sample items, so the
element showed on with nothing drawn, its notes were locked, and ticking a note switched the element
on and the note off again.  Now switching the element on (or ticking a note paired with it) uncomments
the draft's samples in the drawing text; an element with nothing drawn and no samples shows off, locked,
with one reason.  Headless: the window's logic is in spec.py (DrawText, element_change, note_change).

Usage:
  python3 -m unittest tests.test_g_gdt      (from the plugin tree root, PYTHONPATH=.)
  tests/run.sh                        (runs every test file by discovery)

Outputs:
  unittest's report; scratch files only in temporary directories, removed afterwards.

Library: imported by tests/run.sh (unittest discovery)
"""
import re
import shutil
import tempfile
import tomllib
import unittest
from pathlib import Path

from fabspec import FabError, draft, drawing, spec
from tests import boardfill
from tests.test_l_profile_clear import no_footprints
from tests.test_l_profile_sample import GOOD, drawn, make_fixtures, synthetic

FXB = Path(__file__).resolve().parent / "fixtures" / "b"
PRESET, TODAY = "nasa-gsfc-class3a-space", "2026-01-02"
NOTES = ("datum_frame", "datum_basic")


def board_path(name):
    return FXB / name / f"{name}.kicad_pcb"


class Base(unittest.TestCase):
    name = "rect"

    def setUp(self):
        self.enterContext(boardfill.patch())
        self.pcb = board_path(self.name)
        self.text = draft.draft(self.pcb, PRESET, TODAY, [].append)
        self.table = tomllib.loads(self.text)["spec"]
        tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, tmp, True)
        self.lib = spec.load_library(tmp)
        self.facts = spec.board_facts(self.pcb)

    def res(self, table, draw):
        return spec.resolve(self.lib, table, self.facts, strict=False, groups=draw.groups, samples=draw.samples)

    def tick_note(self, nid="datum_frame", text=None, table=None):
        draw = spec.DrawText(self.text if text is None else text)
        t, msgs = spec.note_change(self.lib, table or self.table, self.facts, nid, True, None, draw=draw)
        return draw, t, msgs

    def tick_element(self, eid="datums", text=None, table=None):
        draw = spec.DrawText(self.text if text is None else text)
        t, msgs = spec.element_change(self.lib, table or self.table, self.facts, eid, True, None, draw=draw)
        return draw, t, msgs

    def no_samples(self):
        """The draft's text with its TODO samples deleted, as an old or hand-made toml has it."""
        out, skip = [], False
        for ln in self.text.splitlines(keepends=True):
            if re.match(r"# -+ TODO \(sheet \d\)", ln):
                skip = True
            elif ln.startswith("# ---"):
                skip = False
            if not skip:
                out.append(ln)
        return "".join(out)


class TheLoop(Base):
    def test_a_fresh_draft_shows_the_element_off_and_free_to_tick(self):
        draw = spec.DrawText(self.text)
        s = self.res(self.table, draw)
        self.assertIn("datums", draw.samples)
        self.assertFalse(spec.element_on(s, "datums"))
        self.assertEqual(spec.element_lock(s, "datums"), "")
        self.assertEqual(spec.element_lock(s, "fcf"), "")
        for nid in NOTES:
            self.assertFalse(s.note_on[nid])
            self.assertEqual(spec.note_lock(s, nid), "", nid)
        self.assertEqual(s.out_of_step, [])

    def test_ticking_the_note_switches_the_element_and_the_note_stays_on(self):
        draw, t, msgs = self.tick_note()
        s = self.res(t, draw)
        self.assertTrue(spec.element_on(s, "datums"))
        self.assertTrue(spec.element_on(s, "fcf"))
        self.assertTrue(s.note_on["datum_frame"])               # it used to go off again: nothing was drawn
        self.assertTrue(s.note_on["datum_basic"])
        self.assertEqual((s.out_of_step, s.conflicts, s.auto_off), ([], [], {}))
        self.assertEqual(spec.note_lock(s, "datum_frame"), "")  # the window can untick it again
        self.assertEqual(spec.element_lock(s, "datums"), "")
        self.assertTrue(draw.changed)

    def test_ticking_the_element_does_the_same(self):
        d1, t1, _ = self.tick_note()
        d2, t2, msgs = self.tick_element()
        self.assertEqual(d2.text, d1.text)
        s = self.res(t2, d2)
        self.assertTrue(s.note_on["datum_frame"] and s.note_on["datum_basic"])
        self.assertEqual((s.out_of_step, s.conflicts), ([], []))

    def test_ticking_the_frames_alone_brings_the_datums_they_need(self):
        draw, t, _ = self.tick_element("fcf")
        s = self.res(t, draw)
        self.assertTrue(spec.element_on(s, "datums") and spec.element_on(s, "fcf"))
        self.assertTrue(s.note_on["datum_frame"])

    def test_untick_and_tick_again_adds_nothing_twice(self):
        draw, t, _ = self.tick_note()
        once = draw.text
        t, msgs = spec.element_change(self.lib, t, self.facts, "datums", False, None, draw=draw)
        s = self.res(t, draw)
        self.assertFalse(s.note_on["datum_frame"])
        self.assertFalse(spec.element_on(s, "datums"))
        self.assertEqual(draw.text, once)
        t, msgs = spec.element_change(self.lib, t, self.facts, "datums", True, None, draw=draw)
        self.assertEqual(draw.text, once)
        self.assertTrue(self.res(t, draw).note_on["datum_frame"])
        self.assertFalse(any("Added" in m for m in msgs), msgs)

    def test_the_hole_tags_are_added_by_their_own_element(self):
        draw, t, msgs = self.tick_element("hole_tags")
        s = self.res(t, draw)
        self.assertTrue(spec.element_on(s, "hole_tags"))
        self.assertFalse(spec.element_on(s, "datums"))           # not a child of the datums
        self.assertRegex(" ".join(msgs), r"hole tags?")
        self.assertEqual(sample_types(draw.text, "datums"), ["datum", "datum"])    # still commented out


def sample_types(text, group):
    return [b["item"]["type"] for b in spec.sample_blocks(text) if b["item"]["group"] == group]


class OnlyTheSampleLinesChange(Base):
    def test_every_other_byte_stays(self):
        draw, t, msgs = self.tick_note()
        old, new = self.text.splitlines(), draw.text.splitlines()
        self.assertEqual(len(old), len(new))
        changed = [(a, b) for a, b in zip(old, new) if a != b]
        self.assertTrue(changed)
        for a, b in changed:
            self.assertTrue(a.startswith("# "), a)
            self.assertTrue(b == a[2:] or (a.startswith("# tol = ") and b.startswith("tol = ")), (a, b))
        self.assertEqual(draw.text.count("\n"), self.text.count("\n"))
        tomllib.loads(draw.text)

    def test_line_endings_are_kept(self):
        crlf = self.text.replace("\n", "\r\n")
        draw, t, _ = self.tick_note(text=crlf)
        self.assertEqual(draw.text.count("\n"), draw.text.count("\r\n"))
        self.assertIn("\r\n[[sheet1]]\r\ntype = \"datum\"", draw.text)

    def test_a_commented_item_outside_the_todo_part_is_left_alone(self):
        text = self.text.replace("\n[[sheet2]]", '\n# [[sheet2]]\n# type = "datum"\n# group = "datums"\n'
                                 '# letter = "Z"\n\n[[sheet2]]', 1)
        self.assertNotEqual(text, self.text)
        draw, _, _ = self.tick_note(text=text)
        self.assertIn('# letter = "Z"', draw.text)


class TheSamplesUseWhatTheSpecHas(Base):
    def values(self, **kw):
        t = spec.copy_table(self.table)
        t["values"].update(kw)
        return t

    def set_values(self, text, **kw):
        for oid, v in kw.items():
            text, n = re.subn(rf'^{oid} = ".*"$', f'{oid} = "{v}"', text, flags=re.M)
            self.assertEqual(n, 1, oid)
        return text

    def printed(self, text, pcb=None):
        """-> {symbol: the tolerance text the frame draws} for the frames of the drawing `text`."""
        _, rec = drawn(pcb or self.pcb, text=text, tbd=True)
        out = {}
        for sh, it, calls in rec:
            if it["type"] == "fcf":
                out[it["symbol"]] = [c[1][1] for c in calls if c[0] == "text"][1 if it.get("datum") else 0]
        return out

    def test_the_frames_name_position_tol_and_profile_tol(self):
        draw, t, msgs = self.tick_note(table=self.values(position_tol=".010 [0.25]", profile_tol=".020 [0.51]"))
        frames = {i["symbol"]: i["tol"] for i in draw.data["sheet1"] if i["type"] == "fcf"}
        self.assertEqual(frames, {"position": "{position_tol}", "profile": "{profile_tol}"})
        self.assertNotIn("tolerance", msgs[-1].split("Still to fill in:")[-1])
        text = self.set_values(draw.text, position_tol=".010 [0.25]", profile_tol=".020 [0.51]")
        self.assertEqual(self.printed(text), {"position": "Ø.010", "profile": ".020"})

    def test_a_value_still_TBD_stays_a_name_and_is_listed(self):
        draw, t, msgs = self.tick_note()
        self.assertIn('tol = "{profile_tol}"', draw.text)
        self.assertEqual(self.printed(draw.text), {"position": "ØTBD", "profile": "TBD"})
        tail = msgs[-1].split("Still to fill in:")[-1]
        self.assertIn("Board profile tolerance", tail)
        self.assertIn("Position tolerance", tail)
        self.assertIn("Datums B and C", tail)

    def test_the_frames_follow_the_options_filled_in_later(self):
        draw, t, msgs = self.tick_element("fcf")
        text = draw.text
        self.assertEqual(self.printed(text), {"position": "ØTBD", "profile": "TBD"})
        text = self.set_values(text, profile_tol=".010 [0.25]", position_tol=".005 [0.13]")
        self.assertEqual(self.printed(text), {"position": "Ø.005", "profile": ".010"})
        text = self.set_values(text, position_tol=".020 [0.51]")
        self.assertEqual(self.printed(text), {"position": "Ø.020", "profile": ".010"})

    def v040_text(self):
        """The draft's text with its frame samples written the 0.4.0 way: a commented literal `tol = "TBD"`."""
        text = re.sub(r'^# tol = "\{(profile|position)_tol\}"$', '# tol = "TBD"', self.text, flags=re.M)
        self.assertEqual(text.count('# tol = "TBD"'), 2)
        return text

    def test_a_0_4_0_sample_switched_on_gets_the_name(self):
        text = self.set_values(self.v040_text(), profile_tol=".010 [0.25]", position_tol=".005 [0.13]")
        draw, t, msgs = self.tick_element("fcf", text=text, table=self.values(profile_tol=".010 [0.25]",
                                                                         position_tol=".005 [0.13]"))
        self.assertIn('\ntol = "{profile_tol}"', draw.text)
        self.assertIn('\ntol = "{position_tol}"', draw.text)
        self.assertNotIn('tol = "TBD"', draw.text)
        self.assertEqual(self.printed(draw.text), {"position": "Ø.005", "profile": ".010"})
        self.assertNotIn("tolerance", msgs[-1].split("Still to fill in:")[-1])

    def test_a_0_4_0_sample_switched_on_with_TBD_tolerances_is_listed(self):
        draw, t, msgs = self.tick_element("fcf", text=self.v040_text())
        tail = msgs[-1].split("Still to fill in:")[-1]
        self.assertIn("Board profile tolerance", tail)
        self.assertIn("Position tolerance", tail)

    def test_a_frame_already_on_with_a_literal_is_left_alone(self):
        text = self.v040_text().replace('# tol = "TBD"', 'tol = ".020"', 1)      # a literal, not commented
        text2, _, _ = spec.use_samples(text, spec.sample_groups(text), {})
        self.assertIn('\ntol = ".020"', text2)

    def test_a_tolerance_typed_in_mm_is_printed_as_typed(self):
        draw, t, msgs = self.tick_element("fcf")
        text = self.set_values(draw.text, profile_tol="0.25 MM", position_tol="±.005")
        self.assertEqual(self.printed(text), {"position": "Ø±.005", "profile": "0.25 MM"})

    def test_the_message_says_what_was_added_and_that_the_positions_are_samples(self):
        draw, t, msgs = self.tick_note()
        msg = [m for m in msgs if m.startswith("Added")][0]
        self.assertIn("datums B and C", msg)
        self.assertIn("feature control frame", msg)
        self.assertIn("samples: check them by eye", msg)

    def test_datum_a_is_said_to_be_on_the_stackup(self):
        _, _, msgs = self.tick_note()
        self.assertIn("Datum A is drawn with the Stack-up diagram.", " ".join(msgs))

    def test_datum_a_missing_is_said(self):
        text = self.text.replace('datum = { letter = "A"', 'xdatum = { letter = "A"')
        self.assertNotEqual(text, self.text)
        _, _, msgs = self.tick_note(text=text)
        self.assertIn("Datum A is not drawn", " ".join(msgs))

    def test_the_notes_the_draft_switched_off_for_want_of_the_items_come_back(self):
        off = self.table["notes"]["off"]
        self.assertIn("datum_profile", off)
        draw, t, msgs = self.tick_note()
        self.assertNotIn("datum_profile", t["notes"]["off"])
        self.assertTrue(self.res(t, draw).note_on["datum_profile"])
        self.assertIn("are on again", " ".join(msgs))


class NothingDrawnAndNoSample(Base):
    def test_the_element_shows_off_and_locked_with_one_reason(self):
        text = self.no_samples()
        self.assertNotIn("TODO (sheet 1)", text)
        draw = spec.DrawText(text)
        s = self.res(self.table, draw)
        self.assertEqual(draw.samples, set())
        self.assertFalse(spec.element_on(s, "datums"))
        reason = spec.element_lock(s, "datums")
        self.assertIn("Not drawn", reason)
        self.assertIn("fab_drawing.toml", reason)
        self.assertIn("FORMAT.md", reason)
        self.assertIn("Datum feature symbols", reason)

    def test_its_paired_notes_are_locked_with_the_same_reason(self):
        draw = spec.DrawText(self.no_samples())
        s = self.res(self.table, draw)
        for nid in NOTES:
            self.assertFalse(s.note_on[nid])
            self.assertEqual(spec.note_lock(s, nid), spec.element_lock(s, "datums"), nid)

    def test_the_child_is_locked_for_the_parent_without_items(self):
        s = self.res(self.table, spec.DrawText(self.no_samples()))
        self.assertIn("Datum feature symbols", spec.element_lock(s, "fcf"))

    def test_never_on_with_nothing_drawn_and_no_loop(self):
        draw = spec.DrawText(self.no_samples())
        s = self.res(self.table, draw)
        self.assertEqual((s.out_of_step, s.conflicts), ([], []))
        t, msgs = spec.element_change(self.lib, self.table, self.facts, "datums", True, None, draw=draw)
        s = self.res(t, draw)
        self.assertFalse(draw.changed)                           # nothing to add
        self.assertFalse(spec.element_on(s, "datums"))


class ItemsAlreadyDrawn(Base):
    def setUp(self):
        super().setUp()
        draw, t, _ = self.tick_note()
        self.drawn_text, self.drawn_table = draw.text, t

    def test_switching_off_and_on_changes_only_the_table(self):
        draw = spec.DrawText(self.drawn_text)
        s = self.res(self.drawn_table, draw)
        self.assertTrue(spec.element_on(s, "datums"))
        t, _ = spec.element_change(self.lib, self.drawn_table, self.facts, "datums", False, None, draw=draw)
        s = self.res(t, draw)
        self.assertFalse(s.note_on["datum_frame"])
        self.assertEqual(spec.element_lock(s, "datums"), "")
        t, msgs = spec.element_change(self.lib, t, self.facts, "datums", True, None, draw=draw)
        self.assertFalse(draw.changed)
        s = self.res(t, draw)
        self.assertTrue(s.note_on["datum_frame"] and spec.element_on(s, "datums"))
        self.assertEqual((s.out_of_step, s.conflicts), ([], []))

    def test_without_a_draw_text_it_works_as_before(self):
        groups = spec.item_groups(tomllib.loads(self.drawn_text))
        t, msgs = spec.note_change(self.lib, self.drawn_table, self.facts, "datum_frame", False, groups)
        s = spec.resolve(self.lib, t, self.facts, strict=False, groups=groups)
        self.assertFalse(s.note_on["datum_frame"])
        self.assertIn("datums", s.elements_off)


class TheAddedItemsRun(unittest.TestCase):
    """Every fixture: after the samples are switched on the drawing still runs (placement is by eye)."""

    def test_each_board_draws_with_the_samples_on(self):
        for name in ("rect", "round", "arcs"):
            with self.subTest(name), boardfill.patch():
                pcb = board_path(name)
                text = draft.draft(pcb, PRESET, TODAY, [].append)
                lib = spec.load_library(pcb.parent)
                table = tomllib.loads(text)["spec"]
                draw = spec.DrawText(text)
                facts = spec.board_facts(pcb)
                t, msgs = spec.element_change(lib, table, facts, "fcf", True, None, draw=draw)
                s = spec.resolve(lib, t, facts, strict=False, groups=draw.groups, samples=draw.samples)
                self.assertTrue(s.note_on["datum_frame"], name)
                self.assertEqual((s.out_of_step, s.conflicts), ([], []), name)
                raw = pcb.read_text(encoding="utf-8")
                drawing.edit_text(tomllib.loads(draw.text), raw, pcb)    # raises when the toml does not run


class TheFramesAgreeWithTheNotes(Base):
    """Issue 105: no profile frame on a board with no datum holes, a slot is never datum B, datum B's sample is
    marked for the hole tags' spot search."""

    def test_a_board_with_no_hole_drafts_no_frame_and_fcf_is_off_and_locked(self):
        tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, tmp, True)
        pcb = no_footprints(synthetic(tmp, "plain", 30.48, 25.4, {}))
        text = draft.draft(pcb, PRESET, TODAY, [].append)
        self.assertNotIn("BOARD PROFILE, ALL AROUND", text)
        self.assertNotIn('symbol = "profile"', text)
        draw = spec.DrawText(text)
        s = spec.resolve(spec.load_library(tmp), tomllib.loads(text)["spec"], spec.board_facts(pcb), strict=False,
                         groups=draw.groups, samples=draw.samples)
        self.assertFalse(spec.element_on(s, "fcf"))
        self.assertTrue(spec.element_lock(s, "fcf"))

    def test_datum_b_and_the_position_frame_go_on_a_round_hole_not_a_slot(self):
        tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, tmp, True)
        text = self.pcb.read_bytes().decode("utf-8")
        slot = make_fixtures().footprint("S1", (GOOD[0] - 22.0, GOOD[1] - 15.0),
                                         [("", "np_thru_hole", (0, 0), (1.0, 2.0))], "slot")
        i = text.rindex("\t(embedded_fonts")
        pcb = tmp / "slot.kicad_pcb"
        pcb.write_text(text[:i] + slot + text[i:], encoding="utf-8", newline="")
        shutil.copyfile(self.pcb.with_suffix(".kicad_pro"), tmp / "slot.kicad_pro")
        d = draft.Draft(pcb, PRESET, TODAY, [].append)
        out = d.run()
        self.assertTrue(any(g.slot for _, _, hs in d.groups for g in hs if g.pos.x < GOOD[0] - 21.5), "the slot is on the board")
        frame = next(b for b in spec.sample_blocks(out) if b["item"].get("symbol") == "position")
        comment = out.splitlines()[frame["first"] - 1]
        self.assertIn("(Ø3.20)", comment)              # the round 3.2 mm hole, not the slot's width

    def test_datum_bs_sample_is_marked_for_the_hole_tags(self):
        d = draft.Draft(self.pcb, PRESET, TODAY, [].append)
        d.run()
        self.assertIn("datum B", [what for _, what, _ in d.marks])


class AFrameFieldThatCannotBeDrawnIsRefused(Base):
    """Issue 105 (5, 6): the renderer refuses a bad fcf field with a FabError naming the item and the field."""

    GOOD_ITEM = dict(type="fcf", group="fcf", at=[10, 10], symbol="position", tol=".0057", datums=["A"])

    def run_item(self, **kw):
        it = {k: v for k, v in {**self.GOOD_ITEM, **kw}.items() if v is not None}
        data = tomllib.loads(self.text)
        data["sheet1"] = data["sheet1"] + [it]
        return drawing.edit_text(data, self.pcb.read_bytes().decode("utf-8"), self.pcb)[0]

    def test_dia_defaults_to_true_for_position_and_false_for_profile(self):
        self.assertIn('"Ø.0057"', self.run_item())
        out = self.run_item(symbol="profile")
        self.assertIn('".0057"', out)
        self.assertNotIn("Ø.0057", out)
        self.assertIn('"Ø.0057"', self.run_item(symbol="profile", dia=True))
        self.assertNotIn("Ø.0057", self.run_item(dia=False))

    def test_each_bad_field_is_a_FabError_naming_the_item_and_the_field(self):
        for field, kw in (("at", dict(at=None)), ("symbol", dict(symbol=None)), ("tol", dict(tol=None)),
                          ("datums", dict(datums=[1])), ("datums", dict(datums="A")),
                          ("datums", dict(datums=["A", "B", "C", "D"])), ("datum", dict(datum=2)),
                          ("datum_side", dict(datum="B", datum_side="left")), ("dia", dict(dia="false")),
                          ("datum", dict(datum="B", datums=["A", "B"]))):
            with self.subTest(field=field, kw=kw):
                with self.assertRaises(FabError) as cm:
                    self.run_item(**kw)
                self.assertIn(f"`{field}`", str(cm.exception))
                self.assertIn("fcf", str(cm.exception))
                self.assertIn("Feature control frames", str(cm.exception))


if __name__ == "__main__":
    unittest.main()
