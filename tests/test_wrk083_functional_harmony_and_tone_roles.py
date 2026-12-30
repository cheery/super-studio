"""Tests for `WRK-083` (`SPEC-081`): Functional Harmony Chord Generator & Piano Roll Tone-Role Distinction."""
from __future__ import annotations

from pathlib import Path
import pytest

from core.harmony import (
    FUNCTION_COLORS,
    analyze_progression,
    classify_pitch_tone_role,
    generate_section_progression,
    harmonize_melody_viterbi,
    inpaint_progression,
    modal_characteristic_pcs,
    mode_characteristic_summary,
    replace_progression_slot,
    suggest_substitutes,
)
from core.procedural import generate_chord_phrase
from ui.commands import CommandBus
from ui.gesso_app import GessoStudioApp
from ui.server import StudioApp


def _mean_voice_motion(payload: dict) -> float:
    by_beat: dict[float, list[int]] = {}
    for nt in payload["notes"]:
        b = round(float(nt["start_beat"]), 4)
        by_beat.setdefault(b, []).append(int(nt["pitch"]))
    chords = [sorted(by_beat[b]) for b in sorted(by_beat)]
    total = 0.0
    for a, b in zip(chords, chords[1:]):
        total += sum(min(abs(x - y) for y in a) for x in b)
    return total / max(1, len(chords) - 1)


def test_wrk083_viterbi_melody_harmonization_and_section_profiles() -> None:
    # POS-01: Melody -> Chords Viterbi
    mel = {
        "length_bars": 4,
        "time_sig": "4/4",
        "notes": [
            {"pitch": 76, "start_beat": 0.0, "dur_beats": 2.0},  # E5
            {"pitch": 72, "start_beat": 2.0, "dur_beats": 2.0},  # C5
            {"pitch": 69, "start_beat": 4.0, "dur_beats": 2.0},  # A4
            {"pitch": 72, "start_beat": 6.0, "dur_beats": 2.0},  # C5
            {"pitch": 65, "start_beat": 8.0, "dur_beats": 2.0},  # F4
            {"pitch": 69, "start_beat": 10.0, "dur_beats": 2.0},  # A4
            {"pitch": 74, "start_beat": 12.0, "dur_beats": 2.0},  # D5
            {"pitch": 71, "start_beat": 14.0, "dur_beats": 2.0},  # B4
        ],
    }
    res = harmonize_melody_viterbi(mel, key="C major", section="chorus", spice=0.35, seed=42)
    assert res.bars == 4
    assert len(res.slots) == 4
    assert res.melody_fit is not None and res.melody_fit >= 0.85
    assert res.slots[0].function == "tonic"
    assert res.slots[-1].function == "dominant"
    assert res.progression == "I | vi | IV | V"

    # POS-02: Modal color awareness (D dorian & C lydian floating / "Kielletty koti")
    dor = generate_section_progression(key="D dorian", section="verse", bars=4, spice=0.35, seed=42)
    assert any(s.function == "modal_color" for s in dor.slots)
    assert any(s.token in ("IV", "IV7", "ii") for s in dor.slots)

    lyd_float = generate_section_progression(key="C lydian", section="floating", bars=4, spice=0.35, seed=42)
    assert all(s.token not in ("I", "Imaj7", "Imaj7#11") for s in lyd_float.slots)
    assert any(s.function == "modal_color" for s in lyd_float.slots)

    # Pre-chorus ends strongly on Dominant tension
    pre = generate_section_progression(key="C major", section="pre_chorus", bars=4, spice=0.30, seed=42)
    assert pre.slots[-1].function == "dominant"

    # Odd bar lengths (3, 5) supported natively
    odd5 = generate_section_progression(key="E phrygian", section="drone", bars=5, spice=0.35, seed=7)
    assert odd5.bars == 5 and len(odd5.slots) == 5


def test_wrk083_inpaint_substitutes_and_fail_closed_negatives() -> None:
    # POS-03: Pin-locked inpainting keeps slot 0 & slot 3 locked
    inp = inpaint_progression("vi | ? | ? | V", key="C major", spice=0.35, seed=42)
    assert len(inp.slots) == 4
    assert inp.slots[0].token == "vi"
    assert inp.slots[3].token == "V"
    assert inp.slots[1].token != "?" and inp.slots[2].token != "?"
    assert inp.slots[1].token != inp.slots[2].token

    # Explicit pins on a full progression lock only pinned indices
    inp2 = inpaint_progression("I | V | vi | IV", key="C major", pinned_indices=(0, 3), spice=0.45, seed=99)
    assert inp2.slots[0].token == "I"
    assert inp2.slots[3].token == "IV"

    # Substitutes return multi-category ranked choices with explanations
    subs = suggest_substitutes("I | IV | V | I", 1, key="C major", spice=0.5, limit=8)
    cats = {s.category for s in subs}
    assert "functional" in cats
    assert "borrowed" in cats
    assert "extension" in cats
    assert all(s.explanation and s.sounding_name for s in subs)
    replaced = replace_progression_slot("I | IV | V | I", 1, subs[0].token)
    assert replaced.startswith("I | ") and replaced.endswith(" | V | I")

    # NEG-01: Fail-closed invalid inputs
    with pytest.raises(ValueError):
        generate_section_progression(section="bogus")
    with pytest.raises(ValueError):
        generate_section_progression(bars=0)
    with pytest.raises(ValueError):
        generate_section_progression(spice=2.5)
    with pytest.raises(ValueError):
        suggest_substitutes("I | V", slot_index=9)


def test_wrk083_smooth_voice_leading_and_odd_time_sig() -> None:
    # POS-04: Smooth voice leading strictly reduces inter-chord semitone motion while keeping exact PCs
    p_close = generate_chord_phrase("I | IV | V | I", key="C major", octave=3, voicing="close")
    p_smooth = generate_chord_phrase("I | IV | V | I", key="C major", octave=3, voicing="smooth")
    assert _mean_voice_motion(p_smooth) < _mean_voice_motion(p_close) * 0.5

    def _pcs_by_beat(pl: dict) -> dict[float, set[int]]:
        out: dict[float, set[int]] = {}
        for nt in pl["notes"]:
            out.setdefault(round(float(nt["start_beat"]), 4), set()).add(int(nt["pitch"]) % 12)
        return out

    assert _pcs_by_beat(p_smooth) == _pcs_by_beat(p_close)

    # NEG-02: Odd time signature (5/4) produces 5.0 beats/bar (onsets at 0, 5, 10)
    p_54 = generate_chord_phrase("i | IV | v", key="D dorian", bars="auto", voicing="smooth", time_sig="5/4")
    assert float(p_54["length_bars"]) == 3.0
    assert p_54["time_sig"] == "5/4"
    onsets = sorted({round(float(nt["start_beat"]), 4) for nt in p_54["notes"]})
    assert onsets == [0.0, 5.0, 10.0]


def test_wrk083_piano_roll_tone_role_classification() -> None:
    # POS-05: D dorian over Dm chord (`{2, 5, 9}`): D=root, F/A=chord_tone, B=modal_color, E/G/C=tension, Eb/F#=outside
    dm_pcs = frozenset({2, 5, 9})
    assert modal_characteristic_pcs("D dorian") == frozenset({11})  # B
    assert "B" in mode_characteristic_summary("D dorian")
    assert classify_pitch_tone_role(62, key="D dorian", chord_pcs=dm_pcs, chord_root_pc=2) == "root"       # D4
    assert classify_pitch_tone_role(65, key="D dorian", chord_pcs=dm_pcs, chord_root_pc=2) == "chord_tone" # F4
    assert classify_pitch_tone_role(69, key="D dorian", chord_pcs=dm_pcs, chord_root_pc=2) == "chord_tone" # A4
    assert classify_pitch_tone_role(71, key="D dorian", chord_pcs=dm_pcs, chord_root_pc=2) == "modal_color"  # B4!
    assert classify_pitch_tone_role(64, key="D dorian", chord_pcs=dm_pcs, chord_root_pc=2) == "tension"    # E4 (9th)
    assert classify_pitch_tone_role(67, key="D dorian", chord_pcs=dm_pcs, chord_root_pc=2) == "tension"    # G4 (11th)
    assert classify_pitch_tone_role(72, key="D dorian", chord_pcs=dm_pcs, chord_root_pc=2) == "tension"    # C5 (b7)
    assert classify_pitch_tone_role(63, key="D dorian", chord_pcs=dm_pcs, chord_root_pc=2) == "outside"    # Eb4
    assert classify_pitch_tone_role(66, key="D dorian", chord_pcs=dm_pcs, chord_root_pc=2) == "outside"    # F#4

    # Without Mask, mode still separates root / modal_color / scale / outside
    assert classify_pitch_tone_role(60, key="C lydian") == "root"         # C4
    assert classify_pitch_tone_role(66, key="C lydian") == "modal_color"  # F#4 (#4)
    assert classify_pitch_tone_role(64, key="C lydian") == "scale"        # E4
    assert classify_pitch_tone_role(65, key="C lydian") == "outside"      # F4


def test_wrk083_commandbus_harmony_verbs_and_undo(tmp_path: Path) -> None:
    app = StudioApp(tmp_path / "proj_harmony_cmd")
    bus = CommandBus(app)

    # Set key to D dorian
    r_k = bus.execute('node.set #project.key "D dorian"')
    assert r_k.ok

    # Analyze progression
    r_an = bus.execute('harmony.analyze "i | IV | VII | i"')
    assert r_an.ok
    assert r_an.data["slots"][1]["function"] == "modal_color"
    assert r_an.data["slots"][1]["sounding_name"] == "G"

    # Generate + create chord phrase with smooth voicing (1-step Undo)
    n_before = len(list(app.graph.nodes(kind="phrase")))
    r_gen = bus.execute("harmony.generate section=verse bars=4 spice=0.40 voicing=smooth create=true")
    assert r_gen.ok and r_gen.data.get("node")
    chd_id = str(r_gen.data["node"]["id"])
    assert len(list(app.graph.nodes(kind="phrase"))) == n_before + 1
    assert app.graph.get(chd_id).origin.params["voicing"] == "smooth"

    # Create a melody and harmonize via `harmony.from_melody`
    r_mp = bus.execute('phrase.create "Lead" bars=4')
    assert r_mp.ok
    mp_id = str(r_mp.data["node"]["id"])
    r_sn1 = bus.execute(
        f"phrase.set_notes {mp_id} "
        "notes='[{\"pitch\":62,\"start_beat\":0,\"dur_beats\":2},{\"pitch\":71,\"start_beat\":4,\"dur_beats\":2},"
        "{\"pitch\":60,\"start_beat\":8,\"dur_beats\":2},{\"pitch\":62,\"start_beat\":12,\"dur_beats\":2}]'"
    )
    assert r_sn1.ok
    r_fm = bus.execute(f"harmony.from_melody {mp_id} spice=0.35 create=true")
    assert r_fm.ok and r_fm.data.get("node")
    assert r_fm.data["melody_fit"] >= 0.75

    # Inpaint & substitute
    r_inp = bus.execute('harmony.inpaint "i | ? | ? | v" pins=0,3')
    assert r_inp.ok and len(r_inp.data["slots"]) == 4
    assert r_inp.data["slots"][0]["token"] == "i"
    assert r_inp.data["slots"][3]["token"] == "v"

    r_sub = bus.execute('harmony.substitute "i | IV | VII | i" 1')
    assert r_sub.ok and len(r_sub.data["substitutes"]) >= 3


def test_wrk083_gesso_harmony_studio_and_piano_roll_mask_roles(tmp_path: Path) -> None:
    studio = GessoStudioApp(tmp_path / "proj_harmony_ui", enable_audio=False)
    gesso = studio.gesso
    try:
        assert studio.run_command('node.set #project.key "D dorian"').ok

        # Create a D dorian melody with root (D), chord tone (F/A), modal color (B), tension (E/G), and chromatic outside (Eb)
        r_m = studio.run_command('phrase.create "Dorian Lead" bars=4')
        assert r_m.ok
        mel_id = str(r_m.data["node"]["id"])
        r_sn = studio.run_command(
            f"phrase.set_notes {mel_id} "
            "notes='[{\"pitch\":62,\"start_beat\":0,\"dur_beats\":1},{\"pitch\":65,\"start_beat\":1,\"dur_beats\":1},"
            "{\"pitch\":71,\"start_beat\":2,\"dur_beats\":1},{\"pitch\":64,\"start_beat\":3,\"dur_beats\":1},"
            "{\"pitch\":63,\"start_beat\":4,\"dur_beats\":1},{\"pitch\":67,\"start_beat\":5,\"dur_beats\":1},"
            "{\"pitch\":69,\"start_beat\":6,\"dur_beats\":1},{\"pitch\":71,\"start_beat\":8,\"dur_beats\":2}]'"
        )
        assert r_sn.ok

        def _click_widget(ui_sess: object, wid: str) -> dict:
            msgs = studio.notebook.build_update_messages()
            ui_sess.apply(msgs)  # type: ignore[attr-defined]
            wmap = {w["id"]: w for w in msgs[-1]["doc"]["widgets"]}
            assert wid in wmap, f"Widget `{wid}` not found in {sorted(wmap)}"
            r = wmap[wid]["rect"]
            ui_sess.click(r[0] + r[2] * 0.5, r[1] + r[3] * 0.5)  # type: ignore[attr-defined]
            msgs2 = studio.notebook.build_update_messages()
            ui_sess.apply(msgs2)  # type: ignore[attr-defined]
            return {w["id"]: w for w in msgs2[-1]["doc"]["widgets"]}

        with gesso.HeadlessSession(studio.notebook, 1280, 720, software=True) as sess:
            # 1. Open `ƒ Lab` -> `♫ Chd` Functional Harmony Studio
            assert studio.run_command("view.lab").ok
            studio._lab_right_tab = "chords"
            studio._lab_chd_prog = "i | IV | VII | i"
            studio._lab_chd_mel_id = mel_id
            studio._lab_chd_voicing = "smooth"
            msgs = studio.notebook.build_update_messages()
            sess.apply(msgs)

            # Click slot 1 (`IV · G`) to inspect its Modal Color explanation, pin it, and test `✦ Fill`
            _click_widget(sess, "btn_lab_chd_slot_1")
            assert studio._lab_chd_sel_slot == 1
            assert len(studio._lab_chd_last_subs) >= 3

            _click_widget(sess, "btn_lab_chd_pin")
            assert 1 in studio._lab_chd_pins

            # Click `✦ Fill` (inpaint around pinned slot 1 `IV`)
            _click_widget(sess, "btn_lab_chd_fill")
            filled_slots = analyze_progression(studio._lab_chd_prog, key="D dorian")
            assert filled_slots[1].token == "IV"

            # Click `♪ From Mel` (Viterbi Melody -> Chords)
            _click_widget(sess, "btn_lab_chd_from_mel")
            assert studio._lab_chd_last_fit is not None and studio._lab_chd_last_fit >= 0.7

            # Click first substitute button to verify 1-click reharmonization
            before_prog = studio._lab_chd_prog
            _click_widget(sess, "btn_lab_chd_sub_0")
            assert studio._lab_chd_prog != before_prog

            # Create smooth chord phrase + drop on board
            _click_widget(sess, "btn_lab_chd_create")
            chd_nodes = [
                n for n in studio.controller.graph.nodes(kind="phrase")
                if n.is_derived and getattr(n.origin, "command", "") == "phrase.chords"
            ]
            assert len(chd_nodes) == 1
            chd_id = chd_nodes[0].id
            assert chd_nodes[0].origin.params["voicing"] == "smooth"

            # 2. Switch back to Phrase Editor (`Dorian Lead`) with the new Chords as Mask -> render & verify zero errors
            studio.view_mode = "editor"
            studio.focal_node_id = mel_id
            studio.selected_phrase_id = mel_id
            studio._set_mask(chd_id)
            msgs_pr = studio.notebook.build_update_messages()
            sess.apply(msgs_pr)
            assert studio.pr_mask_phrase_id == chd_id
            assert FUNCTION_COLORS["modal_color"] == 0x06B6D4
    finally:
        studio.close()


def test_wrk085_split_topbar_root_mode_and_instant_harmony_audition(tmp_path: Path) -> None:
    """WRK-085: Topbar `#key` splits into Root + all 7 Modes, chord cards/substitutes audition live, and `▶ Hear` plays progression."""
    with GessoStudioApp(tmp_path / "proj_wrk085", enable_audio=True, start_audio_device=False) as studio:
        gesso = studio.gesso
        with gesso.HeadlessSession(studio.notebook, 1280, 720, software=True) as ui:
            msgs = studio.notebook.build_update_messages()
            ui.apply(msgs)
            wmap = {w["id"]: w for w in msgs[-1]["doc"]["widgets"]}
            assert "top_key_sel" in wmap and "top_mode_sel" in wmap

            # Select Root `D` + Mode `dorian` -> `#project.key == "D dorian"`
            studio.notebook.handle_event({"type": "widget_event", "id": "top_key_sel", "kind": "dropdown", "value": "D"})
            studio.notebook.handle_event({"type": "widget_event", "id": "top_mode_sel", "kind": "dropdown", "value": "dorian"})
            assert studio._get_key() == "D dorian"

            # Switch Mode alone to `lydian` -> `#project.key == "D lydian"`
            studio.notebook.handle_event({"type": "widget_event", "id": "top_mode_sel", "kind": "dropdown", "value": "lydian"})
            assert studio._get_key() == "D lydian"

            # Backward-compatible full-string event on `top_key_sel` still works
            studio.notebook.handle_event({"type": "widget_event", "id": "top_key_sel", "kind": "dropdown", "value": "D dorian"})
            assert studio._get_key() == "D dorian"

            # Open `ƒ Lab` -> `♫ Chd`, click a chord card -> triggers live polyphonic audition!
            assert studio.run_command("view.lab").ok
            studio._lab_right_tab = "chords"
            studio._lab_chd_prog = "i | IV | VII | i"
            studio._lab_chd_voicing = "smooth"
            msgs = studio.notebook.build_update_messages()
            ui.apply(msgs)
            wmap = {w["id"]: w for w in msgs[-1]["doc"]["widgets"]}
            assert "btn_lab_chd_hear" in wmap
            Path("/tmp/wrk085_split_key_and_3step_harmony.png").write_bytes(ui.render_png())

            r_slot = wmap["btn_lab_chd_slot_1"]["rect"]
            ui.click(r_slot[0] + r_slot[2] * 0.5, r_slot[1] + r_slot[3] * 0.5)
            m_aud = studio.step_playback_headless(4096)
            aud_p = m_aud.get("audition_peak") or (0.0, 0.0)
            assert max(float(aud_p[0]), float(aud_p[1])) > 0.01

            # Click `▶ Hear` -> plays full progression through live audio BEFORE creating a board block!
            r_hr = wmap["btn_lab_chd_hear"]["rect"]
            ui.click(r_hr[0] + r_hr[2] * 0.5, r_hr[1] + r_hr[3] * 0.5)
            assert studio.is_playing and studio._lab_chd_hearing
            m_play = studio.step_playback_headless(12000)
            assert float(m_play.get("master_peak", 0.0)) > 0.01

            # Click `■ Stop` -> stops preview cleanly
            msgs2 = studio.notebook.build_update_messages()
            ui.apply(msgs2)
            wmap2 = {w["id"]: w for w in msgs2[-1]["doc"]["widgets"]}
            assert wmap2["btn_lab_chd_hear"]["label"] == "■ Stop"
            r_st = wmap2["btn_lab_chd_hear"]["rect"]
            ui.click(r_st[0] + r_st[2] * 0.5, r_st[1] + r_st[3] * 0.5)
            assert not studio.is_playing and not studio._lab_chd_hearing

            # BUG-096 regression: `▶ Hear` with an active `wasm_synth` cartridge (Decimal note timings!) must not crash!
            r_wv = studio.run_command("voice.create Rhodes engine=wasm_synth model_ref=gestate_rhodes_v1")
            assert r_wv.ok
            studio.selected_voice_id = str(r_wv.data["node"]["id"])
            studio._lab_chd_prog = "i:3 | IV:1 | VII:2 | i:2"
            msgs3 = studio.notebook.build_update_messages()
            ui.apply(msgs3)
            wmap3 = {w["id"]: w for w in msgs3[-1]["doc"]["widgets"]}
            r_hr3 = wmap3["btn_lab_chd_hear"]["rect"]
            ui.click(r_hr3[0] + r_hr3[2] * 0.5, r_hr3[1] + r_hr3[3] * 0.5)
            assert studio.is_playing and studio._lab_chd_hearing
            m_wasm = studio.step_playback_headless(12000)
            assert float(m_wasm.get("master_peak", 0.0)) > 0.01
            studio._toggle_hear_harmony_progression(studio.notebook.ctx)
            assert not studio.is_playing and not studio._lab_chd_hearing


def test_wrk086_wide_harmony_studio_long_progressions_and_sub_legend(tmp_path: Path) -> None:
    """WRK-086: Readable Harmony explanation, `⇄ Wide` Studio mode, `+ Bar`/`− Bar` up to 16 bars, and Substitute color legend."""
    with GessoStudioApp(tmp_path / "proj_wrk086", enable_audio=True, start_audio_device=False) as studio:
        gesso = studio.gesso
        assert studio.run_command('node.set #project.key "D dorian"').ok
        assert studio.run_command("view.lab").ok
        studio._lab_right_tab = "chords"
        studio._lab_chd_prog = "i | IV | VII | i"
        studio._lab_chd_sel_slot = 1  # Select IV (Modal Color in D dorian!)

        with gesso.HeadlessSession(studio.notebook, 1280, 720, software=True) as ui:
            # 1. Compact sidebar: verify `⇄ Wide`, `+`/`−` bar buttons, readable Why? text, and Substitute color legend
            msgs = studio.notebook.build_update_messages()
            ui.apply(msgs)
            wmap = {w["id"]: w for w in msgs[-1]["doc"]["widgets"]}
            assert "btn_lab_chd_wide" in wmap
            assert "btn_lab_chd_add_bar" in wmap and "btn_lab_chd_del_bar" in wmap
            assert "btn_lab_chd_sub_0" in wmap
            Path("/tmp/wrk086_harmony_compact.png").write_bytes(ui.render_png())

            # 2. Click `⇄ Wide` -> expands `♫ Chd` over center board (`>= 900 px` wide!)
            r_wide = wmap["btn_lab_chd_wide"]["rect"]
            ui.click(r_wide[0] + r_wide[2] * 0.5, r_wide[1] + r_wide[3] * 0.5)
            assert studio._lab_chd_wide is True

            # 3. Grow progression from 4 bars -> 12 bars via `+ Bar` (keeps earlier chords & inpaints each new bar!)
            for expected_n in range(5, 13):
                msgs_w = studio.notebook.build_update_messages()
                ui.apply(msgs_w)
                wmap_w = {w["id"]: w for w in msgs_w[-1]["doc"]["widgets"]}
                r_add = wmap_w["btn_lab_chd_add_bar"]["rect"]
                ui.click(r_add[0] + r_add[2] * 0.5, r_add[1] + r_add[3] * 0.5)
                assert len(analyze_progression(studio._lab_chd_prog, key="D dorian")) == expected_n

            # Verify all 12 chord cards (`btn_lab_chd_slot_0..11`) are rendered in Wide mode & slot 11 is clickable + audible!
            msgs_12 = studio.notebook.build_update_messages()
            ui.apply(msgs_12)
            wmap_12 = {w["id"]: w for w in msgs_12[-1]["doc"]["widgets"]}
            for idx in range(12):
                assert f"btn_lab_chd_slot_{idx}" in wmap_12
            assert wmap_12["btn_lab_chd_sub_0"]["rect"][2] >= 400.0  # Rich 2-column Wide substitute cards!
            # Select slot 1 (`IV`) for the screenshot so Modal Color explanation + rich substitutes shine
            r_s1 = wmap_12["btn_lab_chd_slot_1"]["rect"]
            ui.click(r_s1[0] + r_s1[2] * 0.5, r_s1[1] + r_s1[3] * 0.5)
            msgs_shot = studio.notebook.build_update_messages()
            ui.apply(msgs_shot)
            Path("/tmp/wrk086_harmony_wide_12bars.png").write_bytes(ui.render_png())

            # Click slot 11 (12th bar!) -> selects slot 11 and auditions live polyphonic audio
            r_s11 = wmap_12["btn_lab_chd_slot_11"]["rect"]
            ui.click(r_s11[0] + r_s11[2] * 0.5, r_s11[1] + r_s11[3] * 0.5)
            assert studio._lab_chd_sel_slot == 11
            m_aud = studio.step_playback_headless(4096)
            aud_p = m_aud.get("audition_peak") or (0.0, 0.0)
            assert max(float(aud_p[0]), float(aud_p[1])) > 0.01

            # Click `− Bar` -> shrinks 12 -> 11 bars cleanly
            msgs_del = studio.notebook.build_update_messages()
            ui.apply(msgs_del)
            wmap_del = {w["id"]: w for w in msgs_del[-1]["doc"]["widgets"]}
            r_del = wmap_del["btn_lab_chd_del_bar"]["rect"]
            ui.click(r_del[0] + r_del[2] * 0.5, r_del[1] + r_del[3] * 0.5)
            assert len(analyze_progression(studio._lab_chd_prog, key="D dorian")) == 11

            # Click `✦ Drop on Board` -> creates 11-bar chord phrase, places on board, and automatically exits Wide mode!
            msgs_drop = studio.notebook.build_update_messages()
            ui.apply(msgs_drop)
            wmap_drop = {w["id"]: w for w in msgs_drop[-1]["doc"]["widgets"]}
            r_drop = wmap_drop["btn_lab_chd_create"]["rect"]
            ui.click(r_drop[0] + r_drop[2] * 0.5, r_drop[1] + r_drop[3] * 0.5)
            assert studio._lab_chd_wide is False
            assert studio._lab_right_tab == "fx"
            chd_nodes = [
                n for n in studio.controller.graph.nodes(kind="phrase")
                if n.is_derived and getattr(n.origin, "command", "") == "phrase.chords"
            ]
            assert len(chd_nodes) == 1
            assert float(chd_nodes[0].payload.get("length_bars", 0)) == 11.0


def test_wrk087_per_chord_beat_durations(tmp_path: Path) -> None:
    """WRK-087: Per-chord beat durations (`token:beats`, `1b/2b/3b/4b/6b/8b` UI buttons) across core, harmony & Gesso."""
    from core.harmony import inpaint_progression, replace_progression_slot, set_progression_slot_duration
    from core.procedural import (
        count_progression_bars,
        count_progression_beats,
        format_chord_duration,
        format_progression_preview,
        generate_chord_phrase,
        parse_progression,
        resolve_progression_slot_timings,
        split_chord_duration,
    )

    # 1. Pure parser & formatting invariants
    assert split_chord_duration("IV:2") == ("IV", 2.0)
    assert split_chord_duration("i:1.5b") == ("i", 1.5)
    assert split_chord_duration("G/B:3") == ("G/B", 3.0)
    assert split_chord_duration("Am7") == ("Am7", None)
    assert format_chord_duration("IV", 2.0, default_beats=4.0) == "IV:2"
    assert format_chord_duration("IV", 4.0, default_beats=4.0) == "IV"
    assert format_chord_duration("IV", 1.5) == "IV:1.5"
    with pytest.raises(ValueError):
        split_chord_duration("IV:0")
    with pytest.raises(ValueError):
        split_chord_duration("IV:-1")
    with pytest.raises(ValueError):
        split_chord_duration("IV:xyz")

    # 2. Asymmetric durations (`3+1+2+2 = 8 beats = 2 bars`, `2+4+4+4 = 14 beats = 3.5 bars`, mixed `Am:3 F`)
    t1 = resolve_progression_slot_timings("i:3 | IV:1 | VII:2 | V7:2")
    assert [(st, d, sym) for st, d, sym, _ in t1] == [
        (0.0, 3.0, "i"),
        (3.0, 1.0, "IV"),
        (4.0, 2.0, "VII"),
        (6.0, 2.0, "V7"),
    ]
    assert count_progression_beats("i:3 | IV:1 | VII:2 | V7:2") == 8.0
    assert count_progression_bars("i:3 | IV:1 | VII:2 | V7:2") == 2

    t2 = resolve_progression_slot_timings("i:2 | IV | VII | i")
    assert [(st, d, sym) for st, d, sym, _ in t2] == [
        (0.0, 2.0, "i"),
        (2.0, 4.0, "IV"),
        (6.0, 4.0, "VII"),
        (10.0, 4.0, "i"),
    ]
    assert count_progression_beats("i:2 | IV | VII | i") == 14.0
    assert count_progression_bars("i:2 | IV | VII | i") == 3.5

    t3 = resolve_progression_slot_timings("Am:3 F | C:2 G:2")
    assert [(st, d, sym) for st, d, sym, _ in t3] == [
        (0.0, 3.0, "Am"),
        (3.0, 1.0, "F"),
        (4.0, 2.0, "C"),
        (6.0, 2.0, "G"),
    ]
    assert format_progression_preview("i:3 | IV:1", key="D dorian") == "Dm:3 | G:1"

    # Classic equal-split progressions stay bit-exact identical
    assert parse_progression("Am F | C G", 2) == [(0.0, 2.0, "Am"), (2.0, 2.0, "F"), (4.0, 2.0, "C"), (6.0, 2.0, "G")]

    # Generate phrase with exact starts & durations
    pl = generate_chord_phrase("i:3 | IV:1 | VII:2 | V7:2", key="D dorian", bars="auto", voicing="smooth", gate=1.0)
    assert float(pl["length_bars"]) == 2.0
    by_start: dict[float, float] = {}
    for nt in pl["notes"]:
        by_start[float(nt["start_beat"])] = float(nt["dur_beats"])
    assert by_start == {0.0: 3.0, 3.0: 1.0, 4.0: 2.0, 6.0: 2.0}

    # 3. Harmony helpers preserve `:beats` across analyze, replace, inpaint & set_duration
    ans = analyze_progression("i:3 | IV:1 | VII:2 | V7:2", key="D dorian")
    assert [a.dur_beats for a in ans] == [3.0, 1.0, 2.0, 2.0]
    assert replace_progression_slot("i:3 | IV:1 | VII:2 | V7:2", 1, "ii") == "i:3 | ii:1 | VII:2 | V7:2"
    inp = inpaint_progression("i:3 | ?:1 | VII:2 | ?:2", key="D dorian", seed=19)
    assert [a.dur_beats for a in inp.slots] == [3.0, 1.0, 2.0, 2.0]
    assert set_progression_slot_duration("i | IV | VII | i", 1, 2.0) == "i | IV:2 | VII | i"
    assert set_progression_slot_duration("i | IV:2 | VII | i", 1, 4.0) == "i | IV | VII | i"

    # 4. Headless Gesso Compact + Wide UI beat-length clicks + PNG renders + Drop on Board
    with GessoStudioApp(tmp_path / "proj_wrk087", enable_audio=True, start_audio_device=False) as studio:
        gesso = studio.gesso
        assert studio.run_command('node.set #project.key "D dorian"').ok
        assert studio.run_command("view.lab").ok
        studio._lab_right_tab = "chords"
        studio._lab_chd_prog = "i | IV | VII | i"

        def _click(ui_sess, wid: str) -> dict:
            msgs = studio.notebook.build_update_messages()
            ui_sess.apply(msgs)
            wm = {w["id"]: w for w in msgs[-1]["doc"]["widgets"]}
            assert wid in wm, f"Widget {wid} not found"
            r = wm[wid]["rect"]
            ui_sess.click(r[0] + r[2] * 0.5, r[1] + r[3] * 0.5)
            return wm

        with gesso.HeadlessSession(studio.notebook, 1280, 720, software=True) as ui:
            # Set slot 0 -> 3b, slot 1 -> 1b, slot 2 -> 2b, slot 3 -> 2b in Compact mode
            _click(ui, "btn_lab_chd_slot_0")
            _click(ui, "btn_lab_chd_dur_3")
            _click(ui, "btn_lab_chd_slot_1")
            _click(ui, "btn_lab_chd_dur_1")
            _click(ui, "btn_lab_chd_slot_2")
            _click(ui, "btn_lab_chd_dur_2")
            _click(ui, "btn_lab_chd_slot_3")
            _click(ui, "btn_lab_chd_dur_2")
            assert studio._lab_chd_prog == "i:3 | IV:1 | VII:2 | i:2"

            # Select slot 0 (`3b`) & capture Compact PNG
            _click(ui, "btn_lab_chd_slot_0")
            ui.apply(studio.notebook.build_update_messages())
            Path("/tmp/wrk087_dur_compact.png").write_bytes(ui.render_png())

            # Switch to Wide mode & capture Wide PNG showing `#1 · 3b`, `#2 · 1b`, `#3 · 2b`, `#4 · 2b` + `Len:` buttons
            _click(ui, "btn_lab_chd_wide")
            ui.apply(studio.notebook.build_update_messages())
            Path("/tmp/wrk087_dur_wide.png").write_bytes(ui.render_png())

            # Click `✦ Drop on Board` -> creates exact 2-bar (8-beat) phrase with 0, 3, 4, 6 starts!
            _click(ui, "btn_lab_chd_create")
            chd_nodes = [
                n for n in studio.controller.graph.nodes(kind="phrase")
                if n.is_derived and getattr(n.origin, "command", "") == "phrase.chords"
            ]
            assert len(chd_nodes) == 1
            assert float(chd_nodes[0].payload["length_bars"]) == 2.0
            starts = sorted({float(nt["start_beat"]) for nt in chd_nodes[0].payload["notes"]})
            assert starts == [0.0, 3.0, 4.0, 6.0]


def test_wrk088_bidirectional_chords_keyboard_and_reorder(tmp_path: Path) -> None:
    """WRK-088: Bidirectional Piano Roll <-> `♫ Chd` (`↓ Read Chords`, PR `+Chd`, Wide `♬ Keys` mini-keyboard, `◀`/`▶` reorder)."""
    import json
    from core.harmony import (
        append_progression_chord,
        extract_progression_from_phrase,
        identify_chord_pitches,
        move_progression_slot,
    )

    # 1. Pure chord recognizer (root, extensions, inversions/slash bass, half-diminished)
    id_dm9 = identify_chord_pitches([50, 53, 57, 60, 64], key="D dorian")
    assert id_dm9 is not None and id_dm9.symbol == "Dm9" and id_dm9.roman == "i9"
    id_g = identify_chord_pitches([55, 59, 62], key="D dorian")
    assert id_g is not None and id_g.symbol == "G" and id_g.roman == "IV"
    id_slash = identify_chord_pitches([52, 55, 60], key="C major")
    assert id_slash is not None and id_slash.symbol == "C/E"
    id_hd = identify_chord_pitches([52, 55, 58, 62], key="D minor")
    assert id_hd is not None and id_hd.symbol == "Em7b5"

    # 2. Extract progression + asymmetric beat durations from a hand-rearranged / rolled MIDI chord phrase
    custom_phrase = {
        "length_bars": "2",
        "time_sig": "4/4",
        "notes": [
            # Bar 1 beat 0..3 (3 beats, slight human MIDI roll 0.0 / 0.04 / 0.08): Dm
            {"pitch": 50, "start_beat": "0", "dur_beats": "2.8", "velocity": 84},
            {"pitch": 53, "start_beat": "0.04", "dur_beats": "2.8", "velocity": 82},
            {"pitch": 57, "start_beat": "0.08", "dur_beats": "2.8", "velocity": 80},
            # Beat 3..4 (1 beat): G7
            {"pitch": 55, "start_beat": "3", "dur_beats": "0.95", "velocity": 84},
            {"pitch": 59, "start_beat": "3", "dur_beats": "0.95", "velocity": 84},
            {"pitch": 62, "start_beat": "3", "dur_beats": "0.95", "velocity": 84},
            {"pitch": 65, "start_beat": "3", "dur_beats": "0.95", "velocity": 84},
            # Beat 4..6 (2 beats): Bb
            {"pitch": 46, "start_beat": "4", "dur_beats": "1.9", "velocity": 84},
            {"pitch": 50, "start_beat": "4", "dur_beats": "1.9", "velocity": 84},
            {"pitch": 53, "start_beat": "4", "dur_beats": "1.9", "velocity": 84},
            # Beat 6..8 (2 beats): A7
            {"pitch": 45, "start_beat": "6", "dur_beats": "1.9", "velocity": 84},
            {"pitch": 49, "start_beat": "6", "dur_beats": "1.9", "velocity": 84},
            {"pitch": 52, "start_beat": "6", "dur_beats": "1.9", "velocity": 84},
            {"pitch": 55, "start_beat": "6", "dur_beats": "1.9", "velocity": 84},
        ],
    }
    ext = extract_progression_from_phrase(custom_phrase, key="D dorian")
    assert [s.dur_beats for s in ext.slots] == [3.0, 1.0, 2.0, 2.0]
    assert [s.sounding_name for s in ext.slots] == ["Dm", "G7", "Bb", "A7"]

    # 3. Reorder & append preserve durations
    moved, new_i = move_progression_slot("i:3 | IV7:1 | bVI:2 | V7:2", 1, -1)
    assert new_i == 0 and moved == "IV7:1 | i:3 | bVI:2 | V7:2"
    app = append_progression_chord("i | IV", "Em7", dur_beats=2.0)
    assert app == "i | IV | Em7:2"

    # 4. Headless Gesso UI: Piano Roll `+Chd` pill + Wide `♬ Keys` mini-keyboard + `◀`/`▶` reorder + `↓ Read Chords`
    with GessoStudioApp(tmp_path / "proj_wrk088", enable_audio=True, start_audio_device=False) as studio:
        gesso = studio.gesso
        assert studio.run_command('node.set #project.key "D dorian"').ok
        r_p = studio.run_command('phrase.create "Hand Chords" bars=2')
        assert r_p.ok
        hand_id = str(r_p.data["node"]["id"])
        assert studio.run_command(f"phrase.set_notes {hand_id} notes='{json.dumps(custom_phrase['notes'])}'").ok

        # Verify `harmony.read_phrase` CommandBus verb
        r_read = studio.run_command(f"harmony.read_phrase {hand_id}")
        assert r_read.ok and len(r_read.data["slots"]) == 4

        def _click(ui_sess, wid: str) -> dict:
            msgs = studio.notebook.build_update_messages()
            ui_sess.apply(msgs)
            wm = {w["id"]: w for w in msgs[-1]["doc"]["widgets"]}
            assert wid in wm, f"Widget {wid} not found"
            r = wm[wid]["rect"]
            ui_sess.click(r[0] + r[2] * 0.5, r[1] + r[3] * 0.5)
            return wm

        with gesso.HeadlessSession(studio.notebook, 1280, 720, software=True) as ui:
            # A. Piano Roll: select the 4 notes of G7 (indices 3..6) -> live chord pill `♬ G7 (IV7)` + `+Chd`
            studio.view_mode = "editor"
            studio.focal_node_id = hand_id
            studio.selected_phrase_id = hand_id
            studio.selected_note_indices = {3, 4, 5, 6}
            studio._lab_chd_prog = "i | VII"
            msgs_pr = studio.notebook.build_update_messages()
            ui.apply(msgs_pr)
            wmap_pr = {w["id"]: w for w in msgs_pr[-1]["doc"]["widgets"]}
            assert "btn_pr_add_to_chd" in wmap_pr and "btn_pr_replace_chd_slot" in wmap_pr
            Path("/tmp/wrk088_piano_roll_chord_pill.png").write_bytes(ui.render_png())

            # Click `+Chd` -> appends `IV7:1` directly to `♫ Chd` progression!
            _click(ui, "btn_pr_add_to_chd")
            assert studio._lab_chd_prog == "i | VII | IV7:1"

            # B. Open `ƒ Lab` -> `♫ Chd` -> `⇄ Wide` -> `♬ Keys` mini-keyboard (2 octaves C3..B4)
            assert studio.run_command("view.lab").ok
            studio._lab_right_tab = "chords"
            studio._lab_chd_wide = True
            _click(ui, "btn_lab_chd_keys")
            assert studio._lab_chd_keys_open is True
            # Opening `♬ Keys` immediately draws the currently selected chord card (`IV7 · G7`) on the keyboard!
            assert {p % 12 for p in studio._lab_chd_keys_pitches} == {7, 11, 2, 5}

            # Clicking chord card #0 (`i · Dm`) immediately mirrors Dm onto the mini-keyboard!
            _click(ui, "btn_lab_chd_slot_0")
            assert {p % 12 for p in studio._lab_chd_keys_pitches} == {2, 5, 9}
            # Clicking chord card #2 (`IV7 · G7`) mirrors G7 onto the mini-keyboard!
            _click(ui, "btn_lab_chd_slot_2")
            assert {p % 12 for p in studio._lab_chd_keys_pitches} == {7, 11, 2, 5}

            # Clear and click 4 keys on the mini-keyboard (`E3=52`, `G3=55`, `B3=59`, `D4=62` -> `Em7 / ii7`)
            _click(ui, "btn_lab_chd_keys_clear")
            assert studio._lab_chd_keys_pitches == set()
            for kp in (52, 55, 59, 62):
                msgs_k = studio.notebook.build_update_messages()
                ui.apply(msgs_k)
                regions = msgs_k[-1]["doc"].get("hit_regions") or []
                reg = next(rg for rg in regions if rg.get("id") == f"chd_key:{kp}")
                rr = reg["rect"]
                ui.click(rr[0] + rr[2] * 0.5, rr[1] + rr[3] * 0.5)
            assert studio._lab_chd_keys_pitches == {52, 55, 59, 62}
            ui.apply(studio.notebook.build_update_messages())
            Path("/tmp/wrk088_wide_mini_keyboard.png").write_bytes(ui.render_png())

            # Click `+ Add Chord` -> adds `ii7` to progression!
            _click(ui, "btn_lab_chd_keys_add")
            assert studio._lab_chd_prog.endswith("| ii7")
            assert studio._lab_chd_sel_slot == 3

            # C. Click `◀` -> moves `ii7` left (slot 3 -> slot 2)!
            _click(ui, "btn_lab_chd_move_left")
            assert studio._lab_chd_sel_slot == 2
            assert studio._lab_chd_prog == "i | VII | ii7 | IV7:1"

            # D. Select `Hand Chords` phrase and click `↓ Read Chords` -> extracts all 4 chords & exact durations!
            studio._lab_chd_mel_id = hand_id
            _click(ui, "btn_lab_chd_read")
            read_slots = analyze_progression(studio._lab_chd_prog, key="D dorian")
            assert [s.dur_beats for s in read_slots] == [3.0, 1.0, 2.0, 2.0]
            assert [s.sounding_name for s in read_slots] == ["Dm", "G7", "Bb", "A7"]


def test_wrk089_modulations_pivots_local_key_and_key_changes(tmp_path: Path) -> None:
    """WRK-089: Inline `@Key` modulations, Pivot/Dom V7/Parallel/Direct bridges, Local Key lock, and auto `key_changes`."""
    from core.harmony import replace_progression_slot, set_progression_slot_duration, suggest_substitutes
    from core.modulation import build_modulation_progression, find_pivot_chords, set_slot_modulation_key
    from core.procedural import generate_chord_phrase

    # 1. Shared pivot chords between C dorian and Eb major (e.g. Gm, Bb, Cm, Fm/F)
    pivs = find_pivot_chords("C dorian", "Eb major")
    assert len(pivs) >= 2
    assert any(p.sounding_name in ("Gm", "Bb", "Cm") for p in pivs)

    # 2. All 4 modulation styles build valid progressions with exact `key_changes`
    p_piv = build_modulation_progression(from_key="C dorian", to_key="Eb major", style="pivot", bars_a=4, bars_b=4)
    assert "@Eb_major" in p_piv.progression
    assert list(p_piv.key_changes) == [{"bar": 5, "key": "Eb major"}]
    assert p_piv.slots[4].slot_key == "Eb major" and p_piv.slots[4].is_modulation is True

    p_dom = build_modulation_progression(from_key="C dorian", to_key="Eb major", style="dominant", bars_a=4, bars_b=4)
    assert "Bb7" in p_dom.progression and "@Eb_major" in p_dom.progression

    p_par = build_modulation_progression(from_key="C dorian", to_key="C lydian", style="parallel", bars_a=4, bars_b=4)
    assert "@C_lydian" in p_par.progression
    assert any(s.sounding_name == "D" for s in p_par.slots[4:])  # Lydian II modal color!

    p_dir = build_modulation_progression(from_key="C dorian", to_key="D dorian", style="direct", bars_a=4, bars_b=4)
    assert "@D_dorian" in p_dir.progression and p_dir.slots[4].sounding_name == "Dm"

    # 3. `generate_chord_phrase` preserves Smooth VL across modulation boundary & emits `key_changes`
    pl = generate_chord_phrase("i | IV | VII | v | @Eb_major I | IV | V7 | I", key="C dorian", voicing="smooth")
    assert pl.get("key_changes") == [{"bar": 5, "key": "Eb major"}]
    b4_pts = [int(n["pitch"]) for n in pl["notes"] if float(n["start_beat"]) == 12.0]
    b5_pts = [int(n["pitch"]) for n in pl["notes"] if float(n["start_beat"]) == 16.0]
    assert abs((sum(b4_pts) / len(b4_pts)) - (sum(b5_pts) / len(b5_pts))) <= 5.5

    # Substitutes on modulated slot #4 operate in `Eb major`, and edits preserve `@Eb_major`
    subs_b5 = suggest_substitutes("i | IV | VII | v | @Eb_major I | IV | V7 | I", 4, key="C dorian")
    assert any(s.sounding_name in ("Cm", "Gm", "Ebmaj7", "Ebadd9", "Ebsus2") for s in subs_b5)
    rep_m = replace_progression_slot("i | @Eb_major I | V", 1, "vi")
    assert rep_m == "i | @Eb_major vi | V"
    dur_m = set_progression_slot_duration("i | @Eb_major I | V", 1, 2.0)
    assert dur_m == "i | @Eb_major I:2 | V"
    assert set_slot_modulation_key("i | IV | V", 1, "Eb lydian") == "i | @Eb_lydian IV | V"
    assert set_slot_modulation_key("i | @Eb_lydian IV | V", 1, None) == "i | IV | V"

    # 4. Headless Gesso UI + Local Key isolation + Wide Modulate Bar + Piano Roll auto `key_changes` PNGs
    with GessoStudioApp(tmp_path / "proj_wrk089", enable_audio=True, start_audio_device=False) as studio:
        gesso = studio.gesso
        assert studio.run_command('node.set #project.key "C dorian"').ok

        # Local Key (`key_override`) phrase stays untouched when `#project.key` changes!
        r_lk = studio.run_command('phrase.chords "i | bII | i" key="F# phrygian" voicing=smooth')
        assert r_lk.ok
        lk_id = str(r_lk.data["node"]["id"])
        assert studio.controller.graph.get(lk_id).payload.get("key_changes") == [{"bar": 1, "key": "F# phrygian"}]
        lk_pitches_before = [int(n["pitch"]) for n in studio.controller.graph.get(lk_id).payload["notes"]]
        assert studio.run_command('node.set #project.key "A major"').ok
        assert not studio.controller.graph.is_stale(lk_id)
        assert [int(n["pitch"]) for n in studio.controller.graph.get(lk_id).payload["notes"]] == lk_pitches_before
        assert studio.run_command('node.set #project.key "C dorian"').ok

        def _click(ui_sess, wid: str) -> dict:
            msgs = studio.notebook.build_update_messages()
            ui_sess.apply(msgs)
            wm = {w["id"]: w for w in msgs[-1]["doc"]["widgets"]}
            assert wid in wm, f"Widget {wid} not found"
            r = wm[wid]["rect"]
            ui_sess.click(r[0] + r[2] * 0.5, r[1] + r[3] * 0.5)
            return wm

        with gesso.HeadlessSession(studio.notebook, 1280, 720, software=True) as ui:
            assert studio.run_command("view.lab").ok
            studio._lab_right_tab = "chords"
            studio._lab_chd_prog = "i | IV | VII | i"

            # Click `→ Mod` in Compact sidebar -> opens Wide mode + Modulation Bar!
            _click(ui, "btn_lab_chd_mod_open")
            assert studio._lab_chd_wide is True and studio._lab_chd_mod_open is True

            # Set target `Eb lydian` (`pivot`) & click `✦ Gen Mod` -> generates 8-bar modulating progression!
            studio._lab_chd_mod_root = "Eb"
            studio._lab_chd_mod_mode = "lydian"
            studio._lab_chd_mod_style = "pivot"
            _click(ui, "btn_lab_chd_gen_mod")
            assert "@Eb_lydian" in studio._lab_chd_prog
            assert studio._lab_chd_sel_slot == 4
            ui.apply(studio.notebook.build_update_messages())
            Path("/tmp/wrk089_harmony_modulation_wide.png").write_bytes(ui.render_png())

            # Click `✦ Drop on Board` -> creates chord phrase with automatic `key_changes: [{"bar": 5, "key": "Eb lydian"}]`
            _click(ui, "btn_lab_chd_create")
            mod_nodes = [
                n for n in studio.controller.graph.nodes(kind="phrase")
                if n.is_derived and getattr(n.origin, "command", "") == "phrase.chords" and n.id != lk_id
            ]
            assert len(mod_nodes) == 1
            mod_id = mod_nodes[0].id
            assert mod_nodes[0].payload.get("key_changes") == [{"bar": 5, "key": "Eb lydian"}]

            # Open the newly created modulated phrase in Piano Roll -> verify violet `B5 · Eb lydian` marker renders cleanly!
            studio.view_mode = "editor"
            studio.focal_node_id = mod_id
            studio.selected_phrase_id = mod_id
            ui.apply(studio.notebook.build_update_messages())
            Path("/tmp/wrk089_piano_roll_auto_key_changes.png").write_bytes(ui.render_png())


def test_bug098_jazz_bossa_chord_qualities_and_no_orphan_text_on_error(tmp_path: Path) -> None:
    """BUG-098: Bossa/Jazz chord qualities (`7#11`, `6/9`, `m6/9`, `m(maj7)`, `7b9`, `7#9`, `7alt`) parse cleanly, and invalid chords leak zero orphan `text` nodes."""
    from core.procedural import generate_chord_phrase, parse_chord_symbol
    from ui.commands import CommandBus
    from ui.server import StudioApp

    for sym in ("D7#11", "Db7#11", "C6/9", "Cm6/9", "Cm6/9/G", "Cm(maj7)", "G7b9", "G7(b9)", "G7#9", "G7alt", "Cmaj9#11"):
        pts = parse_chord_symbol(sym, key="C minor")
        assert len(pts) >= 4

    app = StudioApp(tmp_path / "proj_bug098", engines={})
    bus = CommandBus(app)

    # Exact Bossa progression Henri typed in `ƒ Gen -> ✦ Chords` succeeds end-to-end
    res_ok = bus.execute('phrase.chords "Cmaj9 | Cmaj9 | D7#11 | D7#11 | Dm9 | Db7#11 | Cmaj9 | Db7#11" bars=auto voicing=smooth')
    assert res_ok.ok
    phr = app.graph.get(str(res_ok.data["node"]["id"]))
    assert phr.kind == "phrase" and len(phr.payload["notes"]) == 40

    # Invalid chord fails closed WITHOUT leaking an orphan `text` node!
    before_texts = len(app.graph.nodes(kind="text"))
    res_bad = bus.execute('phrase.chords "Cmaj9 | NotAChord999 | G7" bars=auto')
    assert not res_bad.ok
    assert len(app.graph.nodes(kind="text")) == before_texts


def test_phrase_velocity_control_mutable_selection_and_derived_in_place(tmp_path: Path) -> None:
    """Phrase Velocity (`phrase.velocity` + `Vel` strip): adjusts whole/selected mutable phrases AND derived phrases in-place with 1-step Undo."""
    import json
    with GessoStudioApp(tmp_path / "proj_vel", enable_audio=False) as studio:
        gesso = studio.gesso
        g = studio.controller.graph

        # 1. Mutable phrase: whole-phrase proportional scaling + selected-notes-only adjustment + Undo
        r_p = studio.run_command('phrase.create "Rhodes Comp" bars=2')
        assert r_p.ok
        pid = str(r_p.data["node"]["id"])
        raw_notes = [
            {"pitch": 60, "start_beat": "0", "dur_beats": "1", "velocity": 80},
            {"pitch": 64, "start_beat": "0", "dur_beats": "1", "velocity": 100},
            {"pitch": 67, "start_beat": "1.5", "dur_beats": "1", "velocity": 60},
        ]
        assert studio.run_command(f"phrase.set_notes {pid} notes='{json.dumps(raw_notes)}'").ok
        # Scale whole phrase average from 80 -> 60 (preserves ratios: 60, 75, 45)
        r_v1 = studio.run_command(f"phrase.velocity {pid} target=60")
        assert r_v1.ok
        vs1 = [int(n["velocity"]) for n in g.get(pid).payload["notes"]]
        assert vs1 == [60, 75, 45]
        # Selected notes only (index 2): delta=+20 -> [60, 75, 65]
        r_v2 = studio.run_command(f"phrase.velocity {pid} delta=20 indices=2")
        assert r_v2.ok
        assert [int(n["velocity"]) for n in g.get(pid).payload["notes"]] == [60, 75, 65]
        assert studio.run_command("history.undo").ok
        assert [int(n["velocity"]) for n in g.get(pid).payload["notes"]] == [60, 75, 45]

        # 2. Derived `phrase.chords`: stays live & derived while velocity changes in-place!
        r_ch = studio.run_command('phrase.chords "Cmaj9 | D7#11 | Dm9 | Db7#11" voicing=smooth vel=84')
        assert r_ch.ok
        ch_id = str(r_ch.data["node"]["id"])
        assert g.get(ch_id).is_derived is True
        assert all(int(n["velocity"]) == 84 for n in g.get(ch_id).payload["notes"])
        r_chv = studio.run_command(f"phrase.velocity {ch_id} target=66")
        assert r_chv.ok
        assert g.get(ch_id).is_derived is True
        assert all(int(n["velocity"]) == 66 for n in g.get(ch_id).payload["notes"])
        assert studio.run_command("history.undo").ok
        assert all(int(n["velocity"]) == 84 for n in g.get(ch_id).payload["notes"])

        # 3. Derived non-chord phrase (`phrase.transpose`): stays live & derived via `vel_mult`!
        r_tr = studio.run_command(f"phrase.transpose {pid} semitones=12")
        assert r_tr.ok
        tr_id = str(r_tr.data["node"]["id"])
        assert g.get(tr_id).is_derived is True
        r_trv = studio.run_command(f"phrase.velocity {tr_id} delta=16")
        assert r_trv.ok
        assert g.get(tr_id).is_derived is True
        assert int(round(sum(int(n["velocity"]) for n in g.get(tr_id).payload["notes"]) / 3.0)) >= 72

        # 4. Headless UI verification: click `btn_phr_vel_dec` on derived chord phrase & capture PNG!
        def _click(ui_sess, wid: str):
            msgs = studio.notebook.build_update_messages()
            ui_sess.apply(msgs)
            wm = {w["id"]: w for w in msgs[-1]["doc"]["widgets"]}
            assert wid in wm, f"Widget `{wid}` not found"
            r = wm[wid]["rect"]
            ui_sess.click(r[0] + r[2] * 0.5, r[1] + r[3] * 0.5)
            return wm

        with gesso.HeadlessSession(studio.notebook, 1280, 720, software=True) as ui:
            studio.run_command(f"view.focus {ch_id} open_editor=true")
            _click(ui, "btn_phr_vel_dec")  # 84 -> 76
            _click(ui, "btn_phr_vel_dec")  # 76 -> 68
            assert all(int(n["velocity"]) == 68 for n in g.get(ch_id).payload["notes"])
            ui.apply(studio.notebook.build_update_messages())
            Path("/tmp/phrase_velocity_strip_derived.png").write_bytes(ui.render_png())


def test_bug103_clean_default_startup_and_bug104_hear_progression_audio_gates(tmp_path: Path) -> None:
    """BUG-103: `clean_starter=True` creates a 0-phrase/0-voice project; BUG-104: `▶ Hear Progression` opens C audio gates & playing=True."""
    with GessoStudioApp(tmp_path / "default", clean_starter=True, enable_audio=True, start_audio_device=False) as studio:
        g = studio.controller.graph
        # BUG-103: Clean startup template has zero demo phrases/voices/takes
        assert len(g.nodes(kind="phrase")) == 0
        assert len(g.nodes(kind="voice")) == 0
        assert len(g.nodes(kind="realization")) == 0
        assert [t.id for t in g.nodes(kind="track")] == ["track_song"]
        assert [ln["lane_id"] for ln in g.get("track_song").payload["lanes"]] == ["lane_auto"]
        assert g.get("mix_master").payload["channel_ids"] == ["ch_room"]

        # BUG-104: Simulate prior warm Track/Melody stop (which closes mix_enabled=0!), then click `▶ Hear Progression`!
        assert studio.audio is not None
        studio.audio.set_transport_gates(mix_enabled=False, notes_enabled=False)
        studio.audio.playing = False
        assert studio.audio.control.mix_enabled == 0
        assert studio.audio.playing is False

        assert studio.run_command('node.set #project.key "E phrygian"').ok
        assert studio.run_command("view.lab").ok
        studio._lab_right_tab = "chords"
        studio._lab_chd_wide = True
        studio._lab_chd_prog = "i | bII | i:6 | bII:2"

        gesso = studio.gesso
        with gesso.HeadlessSession(studio.notebook, 1280, 720, software=True) as ui:
            msgs = studio.notebook.build_update_messages()
            ui.apply(msgs)
            wmap = {w["id"]: w for w in msgs[-1]["doc"]["widgets"]}
            r = wmap["btn_lab_chd_hear"]["rect"]
            ui.click(r[0] + r[2] * 0.5, r[1] + r[3] * 0.5)
            assert studio.is_playing and studio._lab_chd_hearing
            assert studio.audio.playing is True, "BUG-104: C audio host must be playing=True!"
            assert studio.audio.control.mix_enabled == 1, "BUG-104: C mix_enabled gate must be open!"
            assert studio.audio.advancing is True
            m = studio.step_playback_headless(12000)
            assert float(m.get("master_peak", 0.0)) > 0.01

            # Background live sync must NOT clobber active harmony preview!
            studio._live_audio_sync_dirty = True
            assert studio.flush_live_audio_sync(force=True) is False


def test_bug111_harmony_studio_3_4_meter_inheritance_picker_and_derived_set_meter(tmp_path: Path) -> None:
    """BUG-111: Harmony Studio inherits Track 3/4 meter, offers Meter dropdown, propagates 3/4 to new Lab Boards, and supports `phrase.set_meter` on derived chord phrases."""
    with GessoStudioApp(tmp_path / "proj_bug111", clean_starter=True, enable_audio=False) as studio:
        g = studio.controller.graph
        # 1. Set Main Arrangement Track to 3/4 on a clean 0-phrase project
        assert studio.run_command("track.set_meter track_song 3/4").ok
        assert g.get("track_song").payload.get("time_sig") == "3/4"

        assert studio.run_command("view.lab").ok
        studio._lab_right_tab = "chords"
        studio._lab_chd_prog = "Am | E7 | G | D | F | C"
        studio._lab_chd_voicing = "smooth"
        assert studio._harmony_active_time_sig() == "3/4"

        gesso = studio.gesso
        with gesso.HeadlessSession(studio.notebook, 1280, 800, software=True) as ui:
            # Compact view: verify `lab_meter_sel` (on f Lab top bar) & `lab_chd_meter` render cleanly with zero overlap
            msgs_c = studio.notebook.build_update_messages()
            ui.apply(msgs_c)
            wmap_c = {w["id"]: w for w in msgs_c[-1]["doc"]["widgets"]}
            assert "lab_meter_sel" in wmap_c
            assert "lab_chd_meter" in wmap_c
            rz = wmap_c["btn_lab_zoom_in"]["rect"]
            rlm = wmap_c["lab_meter_sel"]["rect"]
            rpl = wmap_c["btn_lab_play_board"]["rect"]
            assert rz[0] + rz[2] <= rlm[0] + 0.5
            assert rlm[0] + rlm[2] < rpl[0] - 100.0
            assert studio._lab_board_out is not None and abs(studio._lab_board_out.bpb - 3.0) < 1e-4
            Path("/tmp/bug111_harmony_34_compact.png").write_bytes(ui.render_png())

            # Wide view: verify `lab_chd_meter` exists beside `lab_chd_bars`, zero overlap
            studio._lab_chd_wide = True
            msgs_w = studio.notebook.build_update_messages()
            ui.apply(msgs_w)
            wmap_w = {w["id"]: w for w in msgs_w[-1]["doc"]["widgets"]}
            assert "lab_chd_meter" in wmap_w
            rm = wmap_w["lab_chd_meter"]["rect"]
            rb = wmap_w["lab_chd_bars"]["rect"]
            assert rm[0] + rm[2] <= rb[0] + 0.5
            Path("/tmp/bug111_harmony_34_wide.png").write_bytes(ui.render_png())

            # Click `✦ Drop on Board` -> MUST create 3/4 chord phrase (0, 3, 6, 9, 12, 15; dur=2.85) AND 3/4 Motif Board!
            r_drop = wmap_w["btn_lab_chd_create"]["rect"]
            ui.click(r_drop[0] + r_drop[2] * 0.5, r_drop[1] + r_drop[3] * 0.5)

        chd_nodes = [p for p in g.nodes(kind="phrase") if p.is_derived and getattr(p.origin, "command", "") == "phrase.chords"]
        brd_nodes = [p for p in g.nodes(kind="phrase") if p.is_derived and getattr(p.origin, "command", "") == "phrase.arrange"]
        assert len(chd_nodes) == 1
        assert len(brd_nodes) == 1
        chd = chd_nodes[0]
        brd = brd_nodes[0]
        assert chd.payload.get("time_sig") == "3/4"
        assert brd.payload.get("time_sig") == "3/4"
        starts = sorted({float(n["start_beat"]) for n in chd.payload["notes"]})
        assert starts == [0.0, 3.0, 6.0, 9.0, 12.0, 15.0], f"Expected 3/4 bar starts, got {starts}"
        durs = {round(float(n["dur_beats"]), 3) for n in chd.payload["notes"]}
        assert durs == {2.85}, f"Expected 3/4 gate=0.95 dur=2.85, got {durs}"

        # 2. Switch derived `phrase.chords` meter via `phrase.set_meter` to 4/4 and back to 6/8 (recomputes timings + Undo!)
        assert studio.run_command(f"phrase.set_meter {chd.id} 4/4").ok
        chd_44 = g.get(chd.id)
        assert chd_44.payload.get("time_sig") is None
        starts_44 = sorted({float(n["start_beat"]) for n in chd_44.payload["notes"]})
        assert starts_44 == [0.0, 4.0, 8.0, 12.0, 16.0, 20.0]

        assert studio.run_command(f"phrase.set_meter {chd.id} 3/4").ok
        chd_34 = g.get(chd.id)
        assert chd_34.payload.get("time_sig") == "3/4"
        starts_34 = sorted({float(n["start_beat"]) for n in chd_34.payload["notes"]})
        assert starts_34 == [0.0, 3.0, 6.0, 9.0, 12.0, 15.0]

        # 3. Undo restores 4/4 in 1 step!
        assert studio.controller.undo()["changed"] is True
        assert g.get(chd.id).payload.get("time_sig") is None

        # 4. Explicit `_lab_chd_meter` picker overrides Auto even when Track is 4/4!
        assert studio.run_command("track.set_meter track_song 4/4").ok
        studio._lab_chd_meter = "6/8"
        assert studio._harmony_active_time_sig() == "6/8"
        assert studio.run_command(f"phrase.edit_derivation {chd.id} time_sig=3/4").ok
        assert g.get(chd.id).payload.get("time_sig") == "3/4"

        # 5. Switching `lab_meter_sel` on the `ƒ Lab` toolbar updates active Motif Board meter + syncs Harmony Studio!
        studio._lab_board_id = brd.id
        studio.notebook.handle_event({"type": "widget_event", "kind": "dropdown", "id": "lab_meter_sel", "value": "6/8"})
        assert g.get(brd.id).payload.get("time_sig") == "6/8"
        assert studio._lab_chd_meter == "6/8"


def test_bug113_procedural_transforms_honor_3_4_and_6_8_time_sig() -> None:
    """BUG-113: `repeat`, `concat`, `arpeggiate`, `apply_rhythm`, `merge`, `harmonize`, `humanize` & `arrange_phrases` honor `3/4` & `6/8` beats/bar and preserve `time_sig`."""
    from core.arrange import arrange_phrases
    from core.procedural import (
        apply_rhythm_to_phrase,
        arpeggiate_phrase,
        concat_phrases,
        generate_chord_phrase,
        harmonize_phrase,
        humanize_phrase,
        merge_phrases,
        repeat_phrase,
    )

    oompah = {
        "name": "Ommpahpah",
        "length_bars": "1",
        "time_sig": "6/8",
        "notes": [
            {"pitch": 53, "start_beat": "0", "dur_beats": "1", "velocity": 96},
            {"pitch": 48, "start_beat": "1", "dur_beats": "0.5", "velocity": 84},
            {"pitch": 48, "start_beat": "2", "dur_beats": "0.5", "velocity": 84},
        ],
    }
    chords_68 = generate_chord_phrase("Am | E7 | G | D", key="A minor", bars="auto", time_sig="6/8")
    assert chords_68["time_sig"] == "6/8"

    # 1. `repeat_phrase` (x4 -> x2 = 8 bars in 6/8 = 24 beats, zero 4-beat drift!)
    r4 = repeat_phrase(oompah, times=4)
    assert r4.get("time_sig") == "6/8"
    assert [float(n["start_beat"]) for n in r4["notes"]] == [0.0, 1.0, 2.0, 3.0, 4.0, 5.0, 6.0, 7.0, 8.0, 9.0, 10.0, 11.0]
    r8 = repeat_phrase(r4, times=2)
    assert r8.get("time_sig") == "6/8"
    assert max(float(n["start_beat"]) for n in r8["notes"]) == 23.0

    # 2. `concat_phrases` in 3/4
    waltz_a = {**oompah, "time_sig": "3/4"}
    cat = concat_phrases([waltz_a, waltz_a])
    assert cat.get("time_sig") == "3/4"
    assert [float(n["start_beat"]) for n in cat["notes"]] == [0.0, 1.0, 2.0, 3.0, 4.0, 5.0]

    # 3. `arpeggiate_phrase` in 6/8 -> 4 bars * 3 beats = 12 beats (24 eighth-notes, NOT 32!)
    arp = arpeggiate_phrase(chords_68, pattern="up", rate_beats=0.5)
    assert arp.get("time_sig") == "6/8"
    assert len(arp["notes"]) == 24
    assert max(float(n["start_beat"]) for n in arp["notes"]) == 11.5

    # 4. `apply_rhythm_to_phrase` in 6/8 -> tiles 1-bar (3-beat) rhythm cleanly across 4-bar (12-beat) chords
    rg = apply_rhythm_to_phrase(chords_68, oompah, mode="bass")
    assert rg.get("time_sig") == "6/8"
    assert [float(n["start_beat"]) for n in rg["notes"]] == [0.0, 1.0, 2.0, 3.0, 4.0, 5.0, 6.0, 7.0, 8.0, 9.0, 10.0, 11.0]

    # 5. `merge_phrases`, `harmonize_phrase`, `humanize_phrase` all preserve `6/8` and respect 3 beats/bar
    mg = merge_phrases([oompah, chords_68])
    assert mg.get("time_sig") == "6/8"
    assert max(float(n["start_beat"]) for n in mg["notes"]) < 12.0
    hm = harmonize_phrase(oompah, degree=3, key="A minor")
    assert hm.get("time_sig") == "6/8"
    hu = humanize_phrase(oompah, timing_beats=0.02, vel_jitter=5)
    assert hu.get("time_sig") == "6/8"
    assert max(float(n["start_beat"]) + float(n["dur_beats"]) for n in hu["notes"]) <= 3.0

    # 6. `arrange_phrases` with stacked `repeat(4) -> repeat(2) -> follow_chords` in 6/8!
    arr = arrange_phrases(
        {"p_tuba": oompah, "p_chd": chords_68},
        [{
            "block_id": "b1",
            "phrase_id": "p_tuba",
            "start_beat": 0.0,
            "fx": [
                {"id": "fx1", "kind": "repeat", "enabled": True, "params": {"times": 4}},
                {"id": "fx2", "kind": "repeat", "enabled": True, "params": {"times": 2}},
                {"id": "fx3", "kind": "follow_chords", "enabled": True, "params": {"mode": "root", "phrase_id": "p_chd"}},
            ],
        }],
        key="A minor",
        length_bars=8.0,
        time_sig="6/8",
    )
    assert arr["time_sig"] == "6/8"
    assert len(arr["notes"]) == 24
    assert [float(n["start_beat"]) for n in arr["notes"][:9]] == [0.0, 1.0, 2.0, 3.0, 4.0, 5.0, 6.0, 7.0, 8.0]


def test_bug125_from_melody_meter_sync_target_meter_overflow_and_direct_default(tmp_path: Path) -> None:
    """BUG-125: `harmony.from_melody` (`♪ From Mel`) preserves `12/8` meter & 24-beat length, honors explicit target meter (`4/4` -> 6 chords for 24 beats) and note-span overflow, and Direct DAG Chord Editor defaults Melody to a real melody phrase (not itself)."""
    # 1. Core Viterbi: 4-bar 12/8 melody (24 beats total) -> Auto keeps 12/8 with 6.0b slots; explicit 4/4 produces 6 chords of 4.0b!
    mel_128 = {
        "name": "Full",
        "length_bars": "4",
        "time_sig": "12/8",
        "notes": [
            {"pitch": 62, "start_beat": "0", "dur_beats": "2", "velocity": 96},
            {"pitch": 67, "start_beat": "6", "dur_beats": "2", "velocity": 96},
            {"pitch": 69, "start_beat": "12", "dur_beats": "2", "velocity": 96},
            {"pitch": 64, "start_beat": "18", "dur_beats": "6", "velocity": 96},
        ],
    }
    r_auto = harmonize_melody_viterbi(mel_128, key="D minor", section="verse", spice=0.4, seed=42)
    assert r_auto.time_sig == "12/8"
    assert r_auto.bars == 4
    assert len(r_auto.slots) == 4
    assert [s.dur_beats for s in r_auto.slots] == [6.0, 6.0, 6.0, 6.0]

    r_44 = harmonize_melody_viterbi(mel_128, key="D minor", section="verse", spice=0.4, seed=42, time_sig="4/4")
    assert r_44.time_sig == "4/4"
    assert r_44.bars == 6
    assert len(r_44.slots) == 6
    assert [s.dur_beats for s in r_44.slots] == [4.0, 4.0, 4.0, 4.0, 4.0, 4.0]

    # 2. Core Viterbi: stale `length_bars=4` with notes reaching beat 24 in 4/4 -> must harmonize all 6 bars!
    mel_overflow = {
        "name": "Six Bar Overflow",
        "length_bars": "4",
        "time_sig": "4/4",
        "notes": [
            {"pitch": 60 + (b % 5) * 2, "start_beat": str(b * 4), "dur_beats": "2", "velocity": 90}
            for b in range(6)
        ],
    }
    r_ov = harmonize_melody_viterbi(mel_overflow, key="C major", section="verse", spice=0.35, seed=42)
    assert r_ov.time_sig == "4/4"
    assert r_ov.bars == 6
    assert len(r_ov.slots) == 6

    # 3. Direct DAG Chord Editor (`WRK-112`) on a 4/4 `phrase.chords` node harmonizing a 12/8 24-beat melody
    with GessoStudioApp(tmp_path / "proj_bug125", clean_starter=True, enable_audio=False) as studio:
        g = studio.controller.graph
        assert studio.run_command('node.set #project.key "D minor"').ok
        r_mel = studio.run_command('phrase.create "Full" bars=4 time_sig=12/8')
        assert r_mel.ok
        mel_id = str(r_mel.data["node"]["id"])
        for sb, p in ((0, 65), (6, 67), (12, 69), (18, 72)):
            assert studio.run_command(f"note.add {mel_id} start={sb} dur=2 pitch={p}").ok

        r_chd = studio.run_command('phrase.chords "I | V | vi | IV" voicing=smooth')
        assert r_chd.ok
        chd_id = str(r_chd.data["node"]["id"])
        assert g.get(chd_id).payload.get("time_sig") is None

        # Open `chd_id` in Direct DAG Chord Editor
        assert studio.run_command(f"view.focus {chd_id} open_editor=true").ok
        assert studio.phrase_view_mode == "chords"

        gesso = studio.gesso
        with gesso.HeadlessSession(studio.notebook, 1280, 720, software=True) as ui:
            msgs = studio.notebook.build_update_messages()
            ui.apply(msgs)
            # Melody dropdown MUST auto-default to `Full` (`mel_id`), NOT `chd_id` itself!
            assert studio._lab_chd_mel_id == mel_id

            # Click `♪ From Mel` while Meter is `Auto` -> syncs `chd_id` to `12/8` (4 bars = 24 beats, NOT 16 beats!)
            wmap = {w["id"]: w for w in msgs[-1]["doc"]["widgets"]}
            rfm = wmap["btn_lab_chd_from_mel"]["rect"]
            ui.click(rfm[0] + rfm[2] * 0.5, rfm[1] + rfm[3] * 0.5)
            chd_after_auto = g.get(chd_id)
            assert chd_after_auto.payload.get("time_sig") == "12/8"
            assert studio._lab_chd_meter == "12/8"
            starts_128 = sorted({float(n["start_beat"]) for n in chd_after_auto.payload["notes"]})
            assert starts_128 == [0.0, 6.0, 12.0, 18.0]

            # Switch Meter dropdown explicitly to `4/4` and click `♪ From Mel` -> produces 6 chords = 24 beats!
            studio.notebook.handle_event({"type": "widget_event", "kind": "dropdown", "id": "lab_chd_meter", "value": "4/4"})
            assert studio._lab_chd_meter == "4/4"
            msgs2 = studio.notebook.build_update_messages()
            ui.apply(msgs2)
            wmap2 = {w["id"]: w for w in msgs2[-1]["doc"]["widgets"]}
            rfm2 = wmap2["btn_lab_chd_from_mel"]["rect"]
            ui.click(rfm2[0] + rfm2[2] * 0.5, rfm2[1] + rfm2[3] * 0.5)
            chd_after_44 = g.get(chd_id)
            assert chd_after_44.payload.get("time_sig") is None
            starts_44 = sorted({float(n["start_beat"]) for n in chd_after_44.payload["notes"]})
            assert starts_44 == [0.0, 4.0, 8.0, 12.0, 16.0, 20.0]

        # 4. CommandBus `harmony.from_melody ... time_sig=4/4 create=true` also creates exact 6-bar 4/4 chords
        r_cb = studio.run_command(f"harmony.from_melody {mel_id} time_sig=4/4 create=true")
        assert r_cb.ok
        assert r_cb.data["bars"] == 6
        assert r_cb.data["time_sig"] == "4/4"
        assert len(r_cb.data["slots"]) == 6
        cb_node = g.get(str(r_cb.data["node"]["id"]))
        assert sorted({float(n["start_beat"]) for n in cb_node.payload["notes"]}) == [0.0, 4.0, 8.0, 12.0, 16.0, 20.0]


def test_bug127_borrowed_roman_major_triads_keep_perfect_fifth() -> None:
    """BUG-127: Uppercase Roman numerals on diminished scale degrees (`II`/`bII` in minor, `bVII` in major, `V` in phrygian, `bVI` in dorian) produce clean `(0, 4, 7)` major triads, never `(0, 4, 6)`."""
    from core.procedural import parse_chord_symbol, resolve_chord_symbol_name

    cases = [
        ("D minor", "II", (0, 4, 7), "E"),
        ("D minor", "bII", (0, 4, 7), "Eb"),
        ("D major", "bVII", (0, 4, 7), "C"),
        ("D phrygian", "V", (0, 4, 7), "A"),
        ("D dorian", "bVI", (0, 4, 7), "Bb"),
        ("D mixolydian", "bIII", (0, 4, 7), "F"),
        # Unmodified lowercase diatonic diminished degrees remain (0, 3, 6)
        ("D minor", "ii", (0, 3, 6), "Edim"),
        ("C major", "vii", (0, 3, 6), "Bdim"),
        # Chromatically altered lowercase borrowed minor triads use (0, 3, 7)
        ("D minor", "bii", (0, 3, 7), "Ebm"),
        ("D major", "bvii", (0, 3, 7), "Cm"),
    ]
    for key_s, tok, exp_ivs, exp_name in cases:
        pts = parse_chord_symbol(tok, key=key_s, octave=3)
        ivs = tuple((p - pts[0]) % 12 for p in pts)
        assert ivs == exp_ivs, f"{key_s} {tok}: expected {exp_ivs}, got {ivs} ({pts})"
        assert resolve_chord_symbol_name(tok, key=key_s) == exp_name









