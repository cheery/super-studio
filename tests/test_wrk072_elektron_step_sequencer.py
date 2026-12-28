"""Tests & visual/audio verification for `WRK-072` / `SPEC-068`:
Elektron-Style Step Sequencer (Per-Step WASM P-Locks, Hit Probability & Polymetric Lanes).
"""
from __future__ import annotations

from pathlib import Path
import wave

import numpy as np
import pytest

from core import PayloadValidationError
from core.graph import ProvenanceGraph
from core.step_seq import (
    evaluate_step_sequencer_phrase,
    expand_polymetric_notes,
    has_elektron_features,
)
from engine.audio_io import read_audio_file
from ui.gesso_app import GessoStudioApp


def _hf_energy_ratio(stereo: np.ndarray, sr: int, cutoff_hz: float = 1600.0) -> float:
    mono = 0.5 * (stereo[:, 0] + stereo[:, 1]) if stereo.ndim == 2 else stereo
    if len(mono) < 256:
        return 0.0
    spec = np.abs(np.fft.rfft(mono * np.hanning(len(mono)))) ** 2
    freqs = np.fft.rfftfreq(len(mono), d=1.0 / float(sr))
    return float(np.sum(spec[freqs >= cutoff_hz])) / (float(np.sum(spec)) + 1e-12)


def _write_wav_16(path: Path, stereo: np.ndarray, sr: int) -> None:
    clipped = np.clip(stereo, -1.0, 1.0)
    pcm16 = (clipped * 32767.0).astype(np.int16)
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(2)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(pcm16.tobytes())


def test_pos01_acid303_per_step_plocks_offline_and_live_preview(tmp_path: Path) -> None:
    """POS-01: Per-step Acid 303 `cutoff` P-Locks audibly brighten locked beats while unlocked beats stay dark."""
    app = GessoStudioApp(tmp_path / "proj_wrk072_pos01", enable_audio=True, start_audio_device=False)
    try:
        # 2-bar Acid 303 pattern at 120 BPM (0.5 s / beat)
        p_id = str(app.run_command('phrase.create name="AcidPLock" bars=2', toast=False).data["node"]["id"])
        pattern = [
            (0.0, 36, 0.75, 110),
            (1.0, 36, 0.75, 112),  # P-Locked high cutoff!
            (2.0, 36, 0.75, 110),
            (3.0, 48, 0.75, 118),  # P-Locked high cutoff!
            (4.0, 36, 0.75, 110),
            (5.0, 39, 0.75, 114),  # P-Locked high cutoff!
            (6.0, 36, 0.75, 110),
            (7.0, 43, 0.75, 118),  # P-Locked high cutoff!
        ]
        for beat, pitch, dur, vel in pattern:
            assert app.run_command(f"note.add {p_id} pitch={pitch} beat={beat} dur={dur} vel={vel}", toast=False).ok

        v_id = str(
            app.run_command(
                'voice.create name="Acid303" role=instrument engine=wasm_synth cartridge=gestate_acid_303_v1',
                toast=False,
            ).data["node"]["id"]
        )
        # Dark closed base cutoff
        assert app.run_command(
            f"voice.update {v_id} knob.cutoff=0.14 knob.resonance=0.84 knob.env_mod=0.35",
            toast=False,
        ).ok

        # Lock bright screaming cutoff + resonance on beats 1, 3, 5, 7 via CommandBus
        for beat, pitch in ((1.0, 36), (3.0, 48), (5.0, 39), (7.0, 43)):
            r1 = app.run_command(f"step.set_plock {p_id} pitch={pitch} beat={beat} knob=cutoff value=0.95", toast=False)
            r2 = app.run_command(f"step.set_plock {p_id} pitch={pitch} beat={beat} knob=env_mod value=0.88", toast=False)
            assert r1.ok and r2.ok

        # 1. Offline render verification
        ren = app.run_command(f"render.run {p_id} {v_id} seed=42", toast=False)
        assert ren.ok, ren.message
        r_node = app.controller.graph.get(str(ren.data["node"]["id"]))
        wav_path = app.controller.blob_store.path_for(str(r_node.payload["audio_sha256"]))
        pcm, sr = read_audio_file(wav_path)
        assert np.isfinite(pcm).all() and len(pcm) > sr * 3

        # Save WAV for mandatory ear-check (Rule #4)
        _write_wav_16(Path("/tmp/wrk072_acid303_plock_earcheck.wav"), pcm, sr)

        bpm = float(app._get_bpm())
        sec_per_beat = 60.0 / bpm
        def _beat_slice(arr: np.ndarray, sample_rate: int, b: float) -> np.ndarray:
            i0 = int(round((b + 0.04) * sec_per_beat * sample_rate))
            i1 = int(round((b + 0.65) * sec_per_beat * sample_rate))
            return arr[i0:i1]

        hf_dark = float(np.mean([_hf_energy_ratio(_beat_slice(pcm, sr, b), sr) for b in (0.0, 2.0, 4.0, 6.0)]))
        hf_bright = float(np.mean([_hf_energy_ratio(_beat_slice(pcm, sr, b), sr) for b in (1.0, 3.0, 5.0, 7.0)]))
        assert hf_bright > hf_dark * 2.5, f"Expected P-Locked beats much brighter: dark={hf_dark:.5f}, bright={hf_bright:.5f}"

        # 2. Live Step Sequencer Space preview verification (`_sync_audio_for_melody`)
        assert app.run_command(f"focus {p_id} open_editor=true", toast=False).ok
        app.selected_voice_id = v_id
        app._sync_audio_for_melody()
        assert app.audio is not None
        live_sr = app.audio.sample_rate
        n_live = int(round(4.0 * sec_per_beat * live_sr))
        app.audio.seek(0)
        app.audio.playing = True
        app.audio.advancing = True
        live_pcm = app.audio.fill(n_live)
        assert np.isfinite(live_pcm).all()
        live_dark = float(np.mean([_hf_energy_ratio(_beat_slice(live_pcm, live_sr, b), live_sr) for b in (0.0, 2.0)]))
        live_bright = float(np.mean([_hf_energy_ratio(_beat_slice(live_pcm, live_sr, b), live_sr) for b in (1.0, 3.0)]))
        assert live_bright > live_dark * 2.5, f"Expected live preview P-Locks bright: dark={live_dark:.5f}, bright={live_bright:.5f}"

        # Undo restores a fresh P-Lock cleanly in 1 step
        assert app.run_command(f"step.set_plock {p_id} pitch=43 beat=7 knob=drive_knob value=0.9", toast=False).ok
        assert app.run_command("undo", toast=False).ok
        phr_after = app.controller.graph.get(p_id)
        last_nt = [n for n in phr_after.payload["notes"] if float(n["start_beat"]) == 7.0][0]
        assert "drive_knob" not in (last_nt.get("p_locks") or {})
        assert "cutoff" in (last_nt.get("p_locks") or {})
    finally:
        app.close()


def test_pos02_polymetric_5_16_expansion_and_seeded_probability(tmp_path: Path) -> None:
    """POS-02: Polymetric `5/16` hi-hat lane expands across 4/4; seeded `prob=0.5` is deterministic & seed-sensitive."""
    app = GessoStudioApp(tmp_path / "proj_wrk072_pos02", enable_audio=False)
    try:
        p_id = str(app.run_command('phrase.create name="PolyDrum" bars=1', toast=False).data["node"]["id"])
        # Kick on beats 0, 1, 2, 3 (4/4)
        for b in (0.0, 1.0, 2.0, 3.0):
            assert app.run_command(f"note.add {p_id} pitch=36 beat={b} dur=0.25 vel=115", toast=False).ok
        # Single hi-hat at beat 0.0 + polymetric length = 5 steps (5/16)
        assert app.run_command(f"note.add {p_id} pitch=42 beat=0 dur=0.25 vel=95", toast=False).ok
        r_len = app.run_command(f"step.set_lane_len {p_id} pitch=42 steps=5", toast=False)
        assert r_len.ok

        phr = app.controller.graph.get(p_id)
        assert has_elektron_features(phr.payload)
        expanded, _ = evaluate_step_sequencer_phrase(phr.payload, seed=42)
        hat_beats = [float(n["start_beat"]) for n in expanded if int(n["pitch"]) == 42]
        assert hat_beats == pytest.approx([0.0, 1.25, 2.5, 3.75], abs=1e-4)
        kick_beats = [float(n["start_beat"]) for n in expanded if int(n["pitch"]) == 36]
        assert kick_beats == pytest.approx([0.0, 1.0, 2.0, 3.0], abs=1e-4)

        # Deterministic seeded probability across 16 snare ghost steps at prob=0.5
        p_prob = str(app.run_command('phrase.create name="ProbSnare" bars=1', toast=False).data["node"]["id"])
        for s in range(16):
            b = s * 0.25
            assert app.run_command(f"note.add {p_prob} pitch=38 beat={b} dur=0.25 vel=72", toast=False).ok
            assert app.run_command(f"step.set_prob {p_prob} pitch=38 beat={b} prob=0.5", toast=False).ok
        pp = app.controller.graph.get(p_prob).payload

        run_a, _ = evaluate_step_sequencer_phrase(pp, seed=42)
        run_b, _ = evaluate_step_sequencer_phrase(pp, seed=42)
        run_c, _ = evaluate_step_sequencer_phrase(pp, seed=99)
        beats_a = [float(n["start_beat"]) for n in run_a]
        beats_b = [float(n["start_beat"]) for n in run_b]
        beats_c = [float(n["start_beat"]) for n in run_c]
        assert beats_a == beats_b
        assert 3 <= len(beats_a) <= 13
        assert beats_a != beats_c
    finally:
        app.close()


def test_pos03_zero_v1_drift_clearing_and_headless_step_ui(tmp_path: Path) -> None:
    """POS-03: Clearing prob/p_locks/lane_lengths omits optional keys cleanly; Gesso Steps UI renders & interacts."""
    app = GessoStudioApp(tmp_path / "proj_wrk072_pos03", enable_audio=False)
    try:
        p_id = str(app.run_command('phrase.create name="ElektronUI" bars=1', toast=False).data["node"]["id"])
        v_id = str(
            app.run_command(
                'voice.create name="Acid303" role=instrument engine=wasm_synth cartridge=gestate_acid_303_v1',
                toast=False,
            ).data["node"]["id"]
        )
        app.selected_voice_id = v_id
        assert app.run_command(f"focus {p_id} open_editor=true", toast=False).ok

        # Populate a rich musical step pattern in scale mode & kit mode
        assert app.run_command(f"note.add {p_id} pitch=36 beat=0 dur=0.25 vel=118", toast=False).ok
        assert app.run_command(f"note.add {p_id} pitch=36 beat=1 dur=0.25 vel=104", toast=False).ok
        assert app.run_command(f"note.add {p_id} pitch=36 beat=2 dur=0.25 vel=118", toast=False).ok
        assert app.run_command(f"note.add {p_id} pitch=36 beat=3 dur=0.25 vel=104", toast=False).ok
        assert app.run_command(f"note.add {p_id} pitch=38 beat=1 dur=0.25 vel=112", toast=False).ok
        assert app.run_command(f"note.add {p_id} pitch=38 beat=3 dur=0.25 vel=64", toast=False).ok
        assert app.run_command(f"note.add {p_id} pitch=42 beat=0 dur=0.25 vel=96", toast=False).ok
        assert app.run_command(f"note.add {p_id} pitch=42 beat=0.5 dur=0.25 vel=82", toast=False).ok

        # Apply Elektron features (prob, p_locks, polymetric 5/16)
        assert app.run_command(f"step.set_prob {p_id} pitch=38 beat=3 prob=0.5", toast=False).ok
        assert app.run_command(f"step.set_plock {p_id} pitch=36 beat=1 knob=cutoff value=0.92", toast=False).ok
        assert app.run_command(f"step.set_plock {p_id} pitch=36 beat=1 knob=resonance value=0.88", toast=False).ok
        assert app.run_command(f"step.set_lane_len {p_id} pitch=42 steps=5", toast=False).ok

        # Switch to Steps tab in Kit mode and select the P-Locked kick step for the bottom Lock Bar
        app.phrase_view_mode = "steps"
        app.step_lane_mode = "kit"
        app._step_selected_cell = (36, 1.0)
        app._step_plock_knob_id = "cutoff"

        # Render headless PNG & verify zero exceptions + interactive hit regions
        from ui.gesso_app import _import_gesso

        gesso = _import_gesso()
        with gesso.HeadlessSession(app.notebook, 1440, 900, software=True) as ui:
            ui.apply(app.notebook.build_update_messages())
            st = ui.inspect()
            wids = set(st.get("widgets", {}).keys())
            assert "btn_step_prob" in wids
            assert "step_plock_knob_sel" in wids
            assert "step_plock_val_sl" in wids
            assert "btn_step_plock_clear" in wids
            png_out = Path("/tmp/wrk072_step_elektron_ui.png")
            png_out.write_bytes(ui.render_png())
            assert png_out.exists() and png_out.stat().st_size > 10_000

            # Test clicking the polymetric lane pill & Prob button through handlers
            assert app._handle_step_elektron_pointer("step_len:0", "left", app.notebook.ctx) is True
            phr_after_pill = app.controller.graph.get(p_id)
            assert "lane_lengths" in phr_after_pill.payload
            assert app._handle_step_elektron_pointer("step_len:0", "right", app.notebook.ctx) is True

        # Verify clearing strips optional fields cleanly -> identical canonical hash to plain phrase
        plain_id = str(app.run_command('phrase.create name="PlainHash" bars=1', toast=False).data["node"]["id"])
        assert app.run_command(f"note.add {plain_id} pitch=60 beat=0 dur=0.25 vel=100", toast=False).ok
        orig_hash = app.controller.graph.get(plain_id).content_hash

        assert app.run_command(f"step.set_prob {plain_id} pitch=60 beat=0 prob=0.5", toast=False).ok
        assert app.run_command(f"step.set_plock {plain_id} pitch=60 beat=0 knob=cutoff value=0.8", toast=False).ok
        assert app.run_command(f"step.set_lane_len {plain_id} pitch=60 steps=7", toast=False).ok
        assert app.controller.graph.get(plain_id).content_hash != orig_hash

        assert app.run_command(f"step.set_prob {plain_id} pitch=60 beat=0 prob=1.0", toast=False).ok
        assert app.run_command(f"step.set_plock {plain_id} pitch=60 beat=0 knob=cutoff value=clear", toast=False).ok
        assert app.run_command(f"step.set_lane_len {plain_id} pitch=60 steps=off", toast=False).ok
        restored = app.controller.graph.get(plain_id)
        assert "lane_lengths" not in restored.payload
        assert "prob" not in restored.payload["notes"][0]
        assert "p_locks" not in restored.payload["notes"][0]
        assert restored.content_hash == orig_hash
    finally:
        app.close()


def test_neg01_fail_closed_validation(tmp_path: Path) -> None:
    """NEG-01: Invalid prob, out-of-range lane_lengths, missing step target, and immutable phrase fail closed."""
    # Direct schema validation in core/kinds.py
    g = ProvenanceGraph()
    with pytest.raises(PayloadValidationError):
        g.create_node("phrase", {"notes": [{"start_beat": 0, "dur_beats": 0.25, "pitch": 60, "prob": 0.0}]})
    with pytest.raises(PayloadValidationError):
        g.create_node("phrase", {"notes": [{"start_beat": 0, "dur_beats": 0.25, "pitch": 60, "prob": 1.5}]})
    with pytest.raises(PayloadValidationError):
        g.create_node("phrase", {"notes": [], "lane_lengths": {"42": 0}})
    with pytest.raises(PayloadValidationError):
        g.create_node("phrase", {"notes": [], "lane_lengths": {"42": 99}})

    # CommandBus fail-closed checks
    app = GessoStudioApp(tmp_path / "proj_wrk072_neg01", enable_audio=False)
    try:
        p_id = str(app.run_command('phrase.create name="NegCheck" bars=1', toast=False).data["node"]["id"])
        assert app.run_command(f"note.add {p_id} pitch=60 beat=0 dur=0.25 vel=100", toast=False).ok

        assert not app.run_command(f"step.set_prob {p_id} pitch=60 beat=0 prob=0", toast=False).ok
        assert not app.run_command(f"step.set_prob {p_id} pitch=60 beat=0 prob=1.2", toast=False).ok
        assert not app.run_command(f"step.set_lane_len {p_id} pitch=42 steps=0", toast=False).ok
        assert not app.run_command(f"step.set_lane_len {p_id} pitch=42 steps=99", toast=False).ok
        # Empty step (no note at beat 2.0)
        assert not app.run_command(f"step.set_plock {p_id} pitch=60 beat=2 knob=cutoff value=0.8", toast=False).ok
        assert not app.run_command(f"step.set_prob {p_id} pitch=60 beat=2 prob=0.5", toast=False).ok
    finally:
        app.close()


def test_bug110_transpose_shifts_polymetric_lane_lengths(tmp_path: Path) -> None:
    """BUG-110: `+1 Oct`/`−1 Oct` quick variations, `note.transpose`, `note.move_many`, and `phrase.transpose` shift `lane_lengths` with pitches."""
    from core.step_seq import expand_polymetric_notes

    app = GessoStudioApp(tmp_path / "proj_bug110", enable_audio=False)
    try:
        g = app.controller.graph
        p_id = str(app.run_command('phrase.create name="Poly Mel" bars=4', toast=False).data["node"]["id"])
        assert app.run_command(f"note.add {p_id} pitch=50 beat=0 dur=0.25 vel=100", toast=False).ok
        assert app.run_command(f"note.add {p_id} pitch=55 beat=0.5 dur=0.25 vel=100", toast=False).ok
        assert app.run_command(f"step.set_lane_len {p_id} pitch=50 steps=12", toast=False).ok
        assert app.run_command(f"step.set_lane_len {p_id} pitch=55 steps=16", toast=False).ok

        orig_exp_count = len(
            expand_polymetric_notes(g.get(p_id).payload["notes"], core_beats=16.0, lane_lengths=g.get(p_id).payload.get("lane_lengths"))
        )
        assert orig_exp_count >= 9  # 50 loops every 3b (6 hits) + 55 loops every 4b (4 hits) = 10 hits!

        # 1. `phrase.transpose` (+12st) shifts both notes AND `lane_lengths`!
        r_pt = app.run_command(f"phrase.transpose {p_id} semitones=12", toast=False)
        assert r_pt.ok
        pt_node = g.get(str(r_pt.data["node"]["id"]))
        assert pt_node.payload.get("lane_lengths") == {"62": 12, "67": 16}
        assert len(expand_polymetric_notes(pt_node.payload["notes"], core_beats=16.0, lane_lengths=pt_node.payload.get("lane_lengths"))) == orig_exp_count

        # 2. `track.quick_var_clip` (`oct_up` twice & `oct_down`) preserves polymetric loops across all 4 bars!
        r_ren = app.run_command(f"render.run {p_id} voice_piano seed=7 engine=guide_synth", toast=False)
        assert r_ren.ok
        take_id = str(r_ren.data["node"]["id"])
        r_add = app.run_command(f"track.add_clip track_song {take_id} lane=lane_piano beat=0", toast=False)
        assert r_add.ok
        cid = str(r_add.data["clip_id"])
        r_v1 = app.run_command(f"track.quick_var_clip track_song {cid} mode=oct_up async=false", toast=False)
        assert r_v1.ok
        p_v1 = g.get(str(r_v1.data["phrase_id"]))
        assert p_v1.payload.get("lane_lengths") == {"62": 12, "67": 16}
        assert len(expand_polymetric_notes(p_v1.payload["notes"], core_beats=16.0, lane_lengths=p_v1.payload.get("lane_lengths"))) == orig_exp_count

        # Second `+1 Oct` -> 74 & 79 still expand to all 10 hits across bars 1..4 (zero dropped bars!)
        r_v2 = app.run_command(f"track.quick_var_clip track_song {cid} mode=oct_up async=false", toast=False)
        assert r_v2.ok
        p_v2 = g.get(str(r_v2.data["phrase_id"]))
        assert p_v2.payload.get("lane_lengths") == {"74": 12, "79": 16}
        assert len(expand_polymetric_notes(p_v2.payload["notes"], core_beats=16.0, lane_lengths=p_v2.payload.get("lane_lengths"))) == orig_exp_count

        # 3. `note.transpose` (full phrase +12, then partial index 0 +2) + `note.move_many` (dpitch=-2)
        assert app.run_command(f"note.transpose {p_id} semitones=12", toast=False).ok
        assert g.get(p_id).payload.get("lane_lengths") == {"62": 12, "67": 16}
        assert app.run_command(f"note.transpose {p_id} semitones=2 indices=0", toast=False).ok
        assert g.get(p_id).payload.get("lane_lengths") == {"64": 12, "67": 16}
        assert app.run_command(f"note.move_many {p_id} indices=0,1 dbeat=0 dpitch=-2", toast=False).ok
        assert g.get(p_id).payload.get("lane_lengths") == {"62": 12, "65": 16}
    finally:
        app.close()
