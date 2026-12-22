"""Tests for `WRK-043` / `SPEC-037`: Phrase Mask ("Fraasimaski") in Phrase Editor & Scrollable `ƒ FX` Stack."""
from __future__ import annotations

from pathlib import Path
import sys

from core import (
    compute_phrase_mask_spans,
    generate_chord_phrase,
    phrase_mask_allowed_pcs,
    phrase_mask_is_allowed,
    phrase_mask_max_dur,
    phrase_mask_nearest_pitch,
)
from ui.server import StudioApp


def _import_gesso():
    for candidate in (Path("/home/henri/gesso/python"), Path.home() / "gesso" / "python"):
        if candidate.is_dir() and str(candidate) not in sys.path:
            sys.path.insert(0, str(candidate))
            break
    import gesso  # type: ignore

    return gesso


def test_spec037_pos01_phrase_mask_chords_octaves_gate_bridge_wrap_and_rests() -> None:
    # 2-bar chord progression `Am | F` with standard `gate=0.95` (dur=3.8 beats per bar)
    chords = generate_chord_phrase("Am | F", bars=2, octave=3, voicing="close", gate=0.95)
    spans, total_b = compute_phrase_mask_spans(chords)
    assert total_b == 8.0
    # Gate breath (3.8 -> 4.0) bridged cleanly into two contiguous 4-beat harmonic spans!
    assert len(spans) == 2
    assert (spans[0]["start_beat"], spans[0]["end_beat"]) == (0.0, 4.0)
    assert (spans[1]["start_beat"], spans[1]["end_beat"]) == (4.0, 8.0)

    # Bar 1 (`Am` = A, C, E = pcs {9, 0, 4}) across ALL octaves, including beat 3.9!
    assert phrase_mask_allowed_pcs(chords, 0.0) == frozenset({9, 0, 4})
    assert phrase_mask_allowed_pcs(chords, 3.9) == frozenset({9, 0, 4})
    assert phrase_mask_is_allowed(chords, 0.0, 81)  # A5 (+2 octaves)
    assert phrase_mask_is_allowed(chords, 0.0, 48)  # C3 (-1 octave)
    assert phrase_mask_is_allowed(chords, 0.0, 76)  # E5 (+1 octave)
    assert not phrase_mask_is_allowed(chords, 0.0, 65)  # F4 blocked in Am
    assert not phrase_mask_is_allowed(chords, 0.0, 67)  # G4 blocked in Am
    assert not phrase_mask_is_allowed(chords, 0.0, 71)  # B4 blocked in Am

    # Bar 2 (`F` = F, A, C = pcs {5, 9, 0})
    assert phrase_mask_is_allowed(chords, 4.0, 65)  # F4 allowed in F
    assert phrase_mask_is_allowed(chords, 4.0, 84)  # C6 allowed in F
    assert not phrase_mask_is_allowed(chords, 4.0, 64)  # E4 blocked in F!

    # Wraps modulo 8 beats for longer melodies (beat 8.0 -> Am again!)
    assert phrase_mask_is_allowed(chords, 8.0, 76)  # E5 allowed again at beat 8!
    assert not phrase_mask_is_allowed(chords, 8.0, 65)

    # Duration clamping across chord boundary: E4 stops at 4.0, C4 glides across into F!
    assert phrase_mask_max_dur(chords, 3.0, 64, 2.0) == 1.0
    assert phrase_mask_max_dur(chords, 3.0, 60, 2.0) == 2.0

    # Nearest allowed pitch hops strictly onto chord tones
    assert phrase_mask_nearest_pitch(chords, 0.0, 62) in (60, 64)  # D4 -> C4 or E4
    assert phrase_mask_nearest_pitch(chords, 4.0, 64) == 65  # E4 in F -> F4

    # NEG-01: Genuine rest in mask (`[2, 4)` silent) strictly blocks drawing
    rest_mask = {
        "name": "Half Rest",
        "length_bars": "1",
        "notes": [{"pitch": 60, "start_beat": "0", "dur_beats": "2", "velocity": 90}],
    }
    assert phrase_mask_is_allowed(rest_mask, 0.5, 72)
    assert not phrase_mask_is_allowed(rest_mask, 2.5, 60)
    assert phrase_mask_nearest_pitch(rest_mask, 2.5, 60) is None


def test_spec037_gesso_phrase_mask_enforcement_and_scrollable_fx_stack_pngs(tmp_path: Path) -> None:
    gesso = _import_gesso()
    from ui.gesso_app import GessoStudioApp, KEY_RAIL_W, PR_HEADER_H, PR_RULER_H, VISIBLE_PITCH_ROWS

    studio = GessoStudioApp(tmp_path / "mask_and_scroll", enable_audio=True, start_audio_device=False)
    try:
        g = studio.controller.graph
        # 1) Create `Am | F | C | G` chord progression + blank 4-bar melody phrase
        r_ch = studio.run_command('phrase.chords "Am | F | C | G" bars=4 octave=3 voicing=close')
        assert r_ch.ok
        ch_id = str(r_ch.data["node"]["id"])

        r_mel = studio.run_command('phrase.create "Masked Melody" bars=4')
        assert r_mel.ok
        mel_id = str(r_mel.data["node"]["id"])
        assert studio.run_command(f"view.focus {mel_id} open_editor=true").ok
        assert studio.run_command(f"view.mask {ch_id}").ok
        assert studio.pr_mask_phrase_id == ch_id

        with gesso.HeadlessSession(studio.notebook, 1280, 780, software=True) as ui:
            msgs = studio.notebook.build_update_messages()
            ui.apply(msgs)
            wmap = {w["id"]: w for w in msgs[-1]["doc"]["widgets"]}
            assert "pr_mask_sel" in wmap
            assert wmap["pr_mask_sel"]["value"] == ch_id

            px, py, _pw, _ph = studio._pr_geometry(1280.0, 780.0)
            row_h = max(12.0, studio._pr_grid_h() / VISIBLE_PITCH_ROWS)
            grid_x = px + KEY_RAIL_W

            def _click_cell(beat: float, pitch: int) -> None:
                cx = grid_x + (beat - studio.pr_left_beat) * studio.pr_px_per_beat + 4.0
                cy = py + PR_HEADER_H + PR_RULER_H + (studio.pr_top_pitch - pitch) * row_h + row_h * 0.5
                ui.click(cx, cy)
                ui.apply(studio.notebook.build_update_messages())

            # Click FORBIDDEN pitch `F4 (65)` at beat 0 (during `Am`) -> strictly blocked!
            _click_cell(0.0, 65)
            assert len(g.get(mel_id).payload["notes"]) == 0

            # Click ALLOWED octave-shifted chord tones across `Am | F | C | G`!
            _click_cell(0.0, 69)  # A4 (+1 oct above A3 in Am)
            _click_cell(1.0, 72)  # C5 (+1 oct above C4 in Am)
            _click_cell(2.0, 76)  # E5 (+1 oct above E4 in Am)
            _click_cell(4.0, 65)  # F4 (allowed in F!)
            _click_cell(6.0, 69)  # A4 (allowed in F!)
            _click_cell(8.0, 67)  # G4 (allowed in C!)
            _click_cell(12.0, 71)  # B4 (allowed in G!)
            assert [int(n["pitch"]) for n in g.get(mel_id).payload["notes"]] == [69, 72, 76, 65, 69, 67, 71]

            # Click FORBIDDEN `E4 (64)` at beat 5 (during `F`) -> still blocked while `Lock` is active!
            _click_cell(5.0, 64)
            assert len(g.get(mel_id).payload["notes"]) == 7

            # Click `Lock` -> switches to `Free` (ignore-mask mode): allows placing non-chord passing tones
            # which render in distinct warm violet while keeping the visual chord mask!
            msgs = studio.notebook.build_update_messages()
            ui.apply(msgs)
            wmap = {w["id"]: w for w in msgs[-1]["doc"]["widgets"]}
            assert "btn_pr_mask_enforce" in wmap
            assert wmap["btn_pr_mask_enforce"]["label"] == "Lock"
            r_lk = wmap["btn_pr_mask_enforce"]["rect"]
            ui.click(r_lk[0] + r_lk[2] * 0.5, r_lk[1] + r_lk[3] * 0.5)
            msgs = studio.notebook.build_update_messages()
            ui.apply(msgs)
            wmap = {w["id"]: w for w in msgs[-1]["doc"]["widgets"]}
            assert studio.pr_mask_enforce is False
            assert wmap["btn_pr_mask_enforce"]["label"] == "Free"

            # Now place passing/tension tones outside the chord (`D5 (74)` at beat 1.5 in Am, `E4 (64)` at beat 5 in F)!
            _click_cell(1.5, 74)
            _click_cell(5.0, 64)
            assert len(g.get(mel_id).payload["notes"]) == 9
            assert [int(n["pitch"]) for n in g.get(mel_id).payload["notes"][-2:]] == [74, 64]

            # Mask settings are persisted straight onto the phrase node (`tällä on tehty tämä`),
            # independent per phrase, without altering content_hash, and survive project reload!
            assert g.get(mel_id).metadata.get("mask_phrase_id") == ch_id
            assert g.get(mel_id).metadata.get("mask_enforce") is False
            hash_before = g.get(mel_id).content_hash
            assert studio.run_command(f"phrase.set_mask {mel_id} enforce=true").ok
            assert g.get(mel_id).content_hash == hash_before
            assert g.get(mel_id).metadata.get("mask_enforce") is True
            assert studio.run_command("history.undo").ok
            assert g.get(mel_id).metadata.get("mask_enforce") is False

            # Switching to another phrase recalls its OWN (unmasked) setting; switching back recalls `ch_id`!
            assert studio.run_command("view.focus phrase_piano open_editor=true").ok
            assert studio._active_mask_phrase() is None
            assert studio.run_command(f"view.focus {mel_id} open_editor=true").ok
            assert studio._active_mask_phrase() is not None
            assert studio._active_mask_phrase().id == ch_id
            assert studio._active_mask_enforced() is False

            # Reloading from disk (`studio.json`) preserves the phrase's saved mask documentation!
            reloaded = StudioApp(tmp_path / "mask_and_scroll")
            assert reloaded.graph.get(mel_id).metadata.get("mask_phrase_id") == ch_id
            assert reloaded.graph.get(mel_id).metadata.get("mask_enforce") is False

            Path("/tmp/phrase_mask_piano_roll.png").write_bytes(ui.render_png())
            assert Path("/tmp/phrase_mask_piano_roll.png").stat().st_size > 15_000

            # 2) Test scrollable `ƒ FX` stack in `ƒ Lab` with 10 stacked modules (overflows 780px height)!
            r_bd = studio.run_command('phrase.arrange name="Big FX Stack" bars=4')
            assert r_bd.ok
            bd_id = str(r_bd.data["node"]["id"])
            r_b1 = studio.run_command(f"lab.add_block {bd_id} phrase={ch_id} beat=0")
            assert r_b1.ok
            b1 = str(r_b1.data["block_id"])
            for cmd in (
                f"lab.fx_add {bd_id} block_id={b1} kind=voicing shape=open octaves=0",
                f"lab.fx_add {bd_id} block_id={b1} kind=arp pattern=up rate=0.5 octaves=2",
                f"lab.fx_add {bd_id} block_id={b1} kind=harmonize degree=3 include_source=true",
                f"lab.fx_add {bd_id} block_id={b1} kind=voicing shape=drop2 octaves=-1,0",
                f"lab.fx_add {bd_id} block_id={b1} kind=arp pattern=updown rate=0.25 octaves=1",
                f"lab.fx_add {bd_id} block_id={b1} kind=invert diatonic=true",
                f"lab.fx_add {bd_id} block_id={b1} kind=retrograde",
                f"lab.fx_add {bd_id} block_id={b1} kind=humanize timing=0.02 vel=10",
                f"lab.fx_add {bd_id} block_id={b1} kind=repeat times=2",
                f"lab.fx_add {bd_id} block_id={b1} kind=transpose semitones=2 diatonic=0",
            ):
                assert studio.run_command(cmd).ok

            assert studio.run_command("view.lab").ok
            studio._lab_board_id = bd_id
            studio.selected_phrase_id = bd_id
            studio._lab_selected_block_id = b1
            studio._lab_right_tab = "fx"
            studio._lab_fx_scroll = 0
            msgs = studio.notebook.build_update_messages()
            ui.apply(msgs)
            wmap = {w["id"]: w for w in msgs[-1]["doc"]["widgets"]}
            assert "btn_lab_fx_scroll_up" in wmap
            assert "btn_lab_fx_scroll_dn" in wmap

            # Click `↓` scroll button twice to scroll down to the lower stacked FX modules!
            r_dn = wmap["btn_lab_fx_scroll_dn"]["rect"]
            ui.click(r_dn[0] + r_dn[2] * 0.5, r_dn[1] + r_dn[3] * 0.5)
            ui.apply(studio.notebook.build_update_messages())
            ui.click(r_dn[0] + r_dn[2] * 0.5, r_dn[1] + r_dn[3] * 0.5)
            ui.apply(studio.notebook.build_update_messages())
            assert studio._lab_fx_scroll >= 2

            Path("/tmp/phrase_lab_fx_scroll.png").write_bytes(ui.render_png())
            assert Path("/tmp/phrase_lab_fx_scroll.png").stat().st_size > 15_000
    finally:
        studio.close()
