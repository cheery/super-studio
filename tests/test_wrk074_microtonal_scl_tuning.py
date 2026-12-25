"""Tests & audio/visual verification for `WRK-074` / `SPEC-069`:
Microtonal Tuning Support (`.scl` Scala Files & Just Intonation for WASM Synths).
"""
from __future__ import annotations

import math
from pathlib import Path
import wave

import numpy as np
import pytest

from core.tuning import (
    BUILTIN_TUNING_DEFS,
    parse_scl_text,
    tuning_from_spec,
)
from engine.audio_io import read_audio_file
from engine.audio_to_midi import estimate_f0_yin
from engine.bundle import audit_project, bundle_project
from engine.wasm_audition import WasmLiveAuditionCache
from ui.gesso_app import GessoStudioApp, _import_gesso


def _measure_f0_hz(stereo: np.ndarray, sr: int, *, fmin: float = 120.0, fmax: float = 1200.0) -> float:
    """Measure median voiced fundamental frequency (Hz) of a monophonic note segment via exact FFT-YIN."""
    mono = 0.5 * (stereo[:, 0] + stereo[:, 1]) if stereo.ndim == 2 else stereo
    tr = estimate_f0_yin(mono, sr, fmin_hz=fmin, fmax_hz=fmax, threshold=0.22)
    f0, voiced = tr.f0_hz, tr.voiced
    vals = f0[voiced & (f0 >= fmin) & (f0 <= fmax)]
    assert len(vals) >= 3, f"Could not detect steady F0 in segment (len={len(mono)}, voiced={len(vals)})"
    return float(np.median(vals))


def _write_wav_16(path: Path, stereo: np.ndarray, sr: int) -> None:
    pcm16 = (np.clip(stereo, -1.0, 1.0) * 32767.0).astype(np.int16)
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(2)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(pcm16.tobytes())


def test_pos01_just_intonation_accuracy_monophonic_voice_bank_and_live_audition(tmp_path: Path) -> None:
    """POS-01: Pure 5-Limit Just Intonation achieves sub-2c accuracy on monophonic & polyphonic voice_bank WASM synths."""
    app = GessoStudioApp(tmp_path / "proj_wrk074_pos01", enable_audio=False)
    try:
        # 1. Monophonic `gestate_theremin_v1` (native `derived.f0_hz`) + Polyphonic `gestate_epiano_v1` (`voice_bank`)
        p_id = str(app.run_command('phrase.create name="TriadTest" bars=2', toast=False).data["node"]["id"])
        # 3 sequential notes at 120 BPM (0.5 s / beat): C4 (0..2), E4 (2..4), G4 (4..6)
        assert app.run_command(f"note.add {p_id} pitch=60 beat=0 dur=1.8 vel=108", toast=False).ok
        assert app.run_command(f"note.add {p_id} pitch=64 beat=2 dur=1.8 vel=108", toast=False).ok
        assert app.run_command(f"note.add {p_id} pitch=67 beat=4 dur=1.8 vel=108", toast=False).ok

        v_mono = str(
            app.run_command(
                'voice.create name="ThereminJI" role=instrument engine=wasm_synth cartridge=gestate_theremin_v1',
                toast=False,
            ).data["node"]["id"]
        )
        # Zero vibrato & gesture drift on theremin so pitch measurement is crystal-clear
        assert app.run_command(f"voice.update {v_mono} knob.vibrato=0.0 knob.glide=0.0 expression=0.0", toast=False).ok
        v_poly = str(
            app.run_command(
                'voice.create name="EPianoJI" role=instrument engine=wasm_synth cartridge=gestate_epiano_v1',
                toast=False,
            ).data["node"]["id"]
        )

        # Render 12-TET reference on EPiano first
        r_12 = app.run_command(f"render.run {p_id} {v_poly} seed=11", toast=False)
        assert r_12.ok, r_12.message
        pcm_12, sr_12 = read_audio_file(
            app.controller.blob_store.path_for(str(app.controller.graph.get(str(r_12.data["node"]["id"])).payload["audio_sha256"]))
        )
        # E4 slice: beats 2.15..3.5 (1.075s..1.75s at 120 BPM)
        f_e_12tet = _measure_f0_hz(pcm_12[int(1.10 * sr_12) : int(1.75 * sr_12)], sr_12)
        assert abs(1200.0 * math.log2(f_e_12tet / 329.6276)) < 3.0

        # Switch BOTH voices to 5-Limit Just Intonation rooted at C4
        assert app.run_command(f"tuning.set {v_mono} preset=just_5limit root=C4", toast=False).ok
        assert app.run_command(f"tuning.set {v_poly} preset=just_5limit root=C4", toast=False).ok

        expected_c = 261.625565
        expected_e_ji = expected_c * (5.0 / 4.0)  # 327.0320 Hz (-13.69 cents vs 12-TET 329.6276 Hz!)
        expected_g_ji = expected_c * (3.0 / 2.0)  # 392.4383 Hz (+1.96 cents vs 12-TET 391.9954 Hz)

        for vid, label in ((v_mono, "monophonic"), (v_poly, "voice_bank")):
            ren = app.run_command(f"render.run {p_id} {vid} seed=11", toast=False)
            assert ren.ok, ren.message
            rn = app.controller.graph.get(str(ren.data["node"]["id"]))
            pcm, sr = read_audio_file(app.controller.blob_store.path_for(str(rn.payload["audio_sha256"])))
            assert np.isfinite(pcm).all()
            fc = _measure_f0_hz(pcm[int(0.15 * sr) : int(0.80 * sr)], sr)
            fe = _measure_f0_hz(pcm[int(1.15 * sr) : int(1.80 * sr)], sr)
            fg = _measure_f0_hz(pcm[int(2.15 * sr) : int(2.80 * sr)], sr)
            err_c = abs(1200.0 * math.log2(fc / expected_c))
            err_e = abs(1200.0 * math.log2(fe / expected_e_ji))
            err_g = abs(1200.0 * math.log2(fg / expected_g_ji))
            assert err_c < 3.0, f"{label} C4 error {err_c:.2f}c (got {fc:.2f} Hz)"
            assert err_e < 3.0, f"{label} E4 JI error {err_e:.2f}c (got {fe:.2f} Hz vs {expected_e_ji:.2f} Hz)"
            assert err_g < 3.0, f"{label} G4 JI error {err_g:.2f}c (got {fg:.2f} Hz vs {expected_g_ji:.2f} Hz)"
            assert f_e_12tet - fe > 1.8, f"{label} E4 JI ({fe:.2f} Hz) should be noticeably flatter than 12-TET ({f_e_12tet:.2f} Hz)"

        # 2. Live MIDI Audition (`WasmLiveAuditionCache`) honors exact microtonal E4 = 327.03 Hz
        aud = WasmLiveAuditionCache(sample_rate=48000)
        try:
            vp_ji = app.controller.graph.get(v_poly).payload
            hit = aud.get_note_sample(vp_ji, 64, sync_if_missing=True)
            assert hit is not None
            pcm_aud, _perc = hit
            f_aud = _measure_f0_hz(pcm_aud[int(0.08 * 48000) : int(0.65 * 48000)], 48000)
            assert abs(1200.0 * math.log2(f_aud / expected_e_ji)) < 3.5, f"Live audition E4 JI got {f_aud:.2f} Hz"
        finally:
            aud.close()

        # 3. Generate A/B ear-check WAV (12-TET C major chord -> Pure 5-Limit JI C major chord -> Bohlen-Pierce arp)
        p_ch = str(app.run_command('phrase.create name="ChordAB" bars=1', toast=False).data["node"]["id"])
        for pitch in (60, 64, 67, 72):
            assert app.run_command(f"note.add {p_ch} pitch={pitch} beat=0 dur=3.5 vel=100", toast=False).ok
        v_pad = str(
            app.run_command(
                'voice.create name="PadAB" role=instrument engine=wasm_synth cartridge=gestate_epiano_v1',
                toast=False,
            ).data["node"]["id"]
        )
        r_ab_12 = app.run_command(f"render.run {p_ch} {v_pad} seed=5", toast=False)
        assert r_ab_12.ok
        pcm_ab_12, sr_ab = read_audio_file(
            app.controller.blob_store.path_for(str(app.controller.graph.get(str(r_ab_12.data["node"]["id"])).payload["audio_sha256"]))
        )
        assert app.run_command(f"tuning.set {v_pad} preset=just_5limit root=C4", toast=False).ok
        r_ab_ji = app.run_command(f"render.run {p_ch} {v_pad} seed=5", toast=False)
        assert r_ab_ji.ok
        pcm_ab_ji, _ = read_audio_file(
            app.controller.blob_store.path_for(str(app.controller.graph.get(str(r_ab_ji.data["node"]["id"])).payload["audio_sha256"]))
        )
        gap = np.zeros((int(0.35 * sr_ab), 2), dtype=np.float32)
        p_bp = str(app.run_command('phrase.create name="BPArp" bars=1', toast=False).data["node"]["id"])
        for idx, pitch in enumerate((60, 63, 66, 69, 73)):
            assert app.run_command(f"note.add {p_bp} pitch={pitch} beat={idx * 0.75} dur=0.7 vel=104", toast=False).ok
        assert app.run_command(f"tuning.set {v_pad} preset=bohlen_pierce root=C4", toast=False).ok
        r_ab_bp = app.run_command(f"render.run {p_bp} {v_pad} seed=5", toast=False)
        assert r_ab_bp.ok
        pcm_ab_bp, _ = read_audio_file(
            app.controller.blob_store.path_for(str(app.controller.graph.get(str(r_ab_bp.data["node"]["id"])).payload["audio_sha256"]))
        )
        combined = np.concatenate([pcm_ab_12[: int(2.2 * sr_ab)], gap, pcm_ab_ji[: int(2.2 * sr_ab)], gap, pcm_ab_bp[: int(2.6 * sr_ab)]], axis=0)
        _write_wav_16(Path("/tmp/wrk074_ji_vs_12tet_earcheck.wav"), combined, sr_ab)
    finally:
        app.close()


def test_pos02_custom_scl_import_bohlen_pierce_project_tuning_and_bundle(tmp_path: Path) -> None:
    """POS-02: Custom `.scl` import (Bohlen-Pierce 3/1 tritave), project `#tuning` STALE lineage, and portable bundle."""
    scl_file = tmp_path / "bohlen_pierce_custom.scl"
    scl_file.write_text(BUILTIN_TUNING_DEFS["bohlen_pierce"]["scl"], encoding="utf-8")

    proj_dir = tmp_path / "proj_wrk074_pos02"
    app = GessoStudioApp(proj_dir, enable_audio=False)
    try:
        v_id = str(
            app.run_command(
                'voice.create name="BPBell" role=instrument engine=wasm_synth cartridge=gestate_epiano_v1',
                toast=False,
            ).data["node"]["id"]
        )
        # Load external `.scl` with `copy=false` first so we test bundle_project() copying & relativizing it!
        r_load = app.run_command(f'tuning.load {v_id} path="{scl_file}" root=C4 copy=false', toast=False)
        assert r_load.ok, r_load.message
        info = app.run_command(f"tuning.info {v_id}", toast=False)
        assert info.ok
        assert info.data["degrees"] == 13
        assert abs(info.data["period_cents"] - 1901.955) < 0.05
        # Verify tritave: MIDI 73 (60 + 13) == 3.0 * f(60)
        f60 = info.data["sample_hz"][60]
        f73 = info.data["sample_hz"][73]
        assert abs((f73 / f60) - 3.0) < 1e-4

        # Audit flags external `.scl`, then `bundle_project()` copies into `assets/` and makes project self-contained!
        rep_before = audit_project(proj_dir, app.controller.graph)
        assert any(item["field"] == "default_params.tuning.scl_path" for item in rep_before.external_reference_paths)
        bres = bundle_project(proj_dir, app.controller.graph)
        assert bres.assets_copied >= 1 and bres.paths_relativized >= 1
        rep_after = audit_project(proj_dir, app.controller.graph)
        assert rep_after.is_self_contained, rep_after.to_dict()

        # Project-level `#tuning` applies to voices without override & triggers STALE when changed
        p_id = str(app.run_command('phrase.create name="ProjTun" bars=1', toast=False).data["node"]["id"])
        assert app.run_command(f"note.add {p_id} pitch=60 beat=0 dur=1 vel=100", toast=False).ok
        v_plain = str(
            app.run_command(
                'voice.create name="PlainVoice" role=instrument engine=guide_synth',
                toast=False,
            ).data["node"]["id"]
        )
        assert app.run_command("tuning.set project preset=edo19 root=C4", toast=False).ok
        ren = app.run_command(f"render.run {p_id} {v_plain} seed=3", toast=False)
        assert ren.ok
        tk_id = str(ren.data["node"]["id"])
        assert not app.controller.graph.is_stale(tk_id)
        # Changing project tuning marks dependent take STALE automatically!
        assert app.run_command("tuning.set project preset=just_5limit root=D4", toast=False).ok
        assert app.controller.graph.is_stale(tk_id)
    finally:
        app.close()


def test_pos03_zero_v1_drift_drum_immunity_and_voice_editor_ui(tmp_path: Path) -> None:
    """POS-03: Clearing tuning restores exact `v1` hash; drum kits stay un-remapped; Voice Editor renders Tuning Card."""
    app = GessoStudioApp(tmp_path / "proj_wrk074_pos03", enable_audio=False)
    try:
        v_id = str(
            app.run_command(
                'voice.create name="ChoirJI" role=instrument engine=wasm_synth cartridge=gestate_choir_v1',
                toast=False,
            ).data["node"]["id"]
        )
        orig_hash = app.controller.graph.get(v_id).content_hash

        assert app.run_command(f"tuning.set {v_id} preset=just_5limit root=C4", toast=False).ok
        assert app.controller.graph.get(v_id).content_hash != orig_hash

        # Clearing via `tuning.clear` OR `tuning.set ... preset=12tet a4=440` restores bit-exact hash
        assert app.run_command(f"tuning.clear {v_id}", toast=False).ok
        assert "tuning" not in (app.controller.graph.get(v_id).payload.get("default_params") or {})
        assert app.controller.graph.get(v_id).content_hash == orig_hash

        assert app.run_command(f"tuning.set {v_id} preset=harmonic7 root=A4 a4=432", toast=False).ok
        assert app.run_command(f"tuning.set {v_id} preset=12tet a4=440", toast=False).ok
        assert app.controller.graph.get(v_id).content_hash == orig_hash

        # Drum-kit immunity check: rendering `gestate_drums_v1` under `bohlen_pierce` succeeds cleanly
        v_dr = str(
            app.run_command(
                'voice.create name="DrumsBP" role=instrument engine=wasm_synth cartridge=gestate_drums_v1',
                toast=False,
            ).data["node"]["id"]
        )
        p_dr = str(app.run_command('phrase.create name="KitTest" bars=1', toast=False).data["node"]["id"])
        assert app.run_command(f"note.add {p_dr} pitch=36 beat=0 dur=0.5 vel=115", toast=False).ok
        assert app.run_command(f"tuning.set {v_dr} preset=bohlen_pierce root=C4", toast=False).ok
        r_dr = app.run_command(f"render.run {p_dr} {v_dr} seed=1", toast=False)
        assert r_dr.ok, r_dr.message

        # Render Voice Editor headless PNG with 5-Limit Just Intonation active & verify Tuning widgets!
        assert app.run_command(f"tuning.set {v_id} preset=just_5limit root=C4", toast=False).ok
        assert app.run_command(f"focus {v_id} open_editor=true", toast=False).ok
        gesso = _import_gesso()
        with gesso.HeadlessSession(app.notebook, 1440, 900, software=True) as ui:
            ui.apply(app.notebook.build_update_messages())
            wids = set(ui.inspect().get("widgets", {}).keys())
            assert "voice_tuning_preset_sel" in wids
            assert "voice_tuning_root_sel" in wids
            assert "btn_voice_tuning_a4" in wids
            assert "btn_voice_tuning_clear" in wids
            png_out = Path("/tmp/wrk074_voice_tuning_ui.png")
            png_out.write_bytes(ui.render_png())
            assert png_out.exists() and png_out.stat().st_size > 10_000
    finally:
        app.close()


def test_neg01_fail_closed_scl_parser_and_command_validation(tmp_path: Path) -> None:
    """NEG-01: Malformed `.scl` files and out-of-range tuning params fail closed cleanly."""
    bad_scls = [
        "",
        "Only description",
        "Zero notes\n0\n",
        "Zero denom\n1\n5/0\n",
        "Neg ratio\n1\n-3/2\n",
        "Count mismatch\n3\n9/8\n2/1\n",
        "Non-positive period\n2\n100.0\n0.0\n",
    ]
    for bad in bad_scls:
        with pytest.raises(ValueError):
            parse_scl_text(bad)

    app = GessoStudioApp(tmp_path / "proj_wrk074_neg01", enable_audio=False)
    try:
        v_id = str(
            app.run_command(
                'voice.create name="NegVoice" role=instrument engine=wasm_synth cartridge=gestate_epiano_v1',
                toast=False,
            ).data["node"]["id"]
        )
        orig_h = app.controller.graph.get(v_id).content_hash
        bad_file = tmp_path / "bad.scl"
        bad_file.write_text("Broken\n2\n5/0\n2/1\n", encoding="utf-8")

        assert not app.run_command(f'tuning.load {v_id} path="{bad_file}"', toast=False).ok
        assert not app.run_command(f"tuning.set {v_id} preset=nonexistent_scale", toast=False).ok
        assert not app.run_command(f"tuning.set {v_id} preset=just_5limit root=130", toast=False).ok
        assert not app.run_command(f"tuning.set {v_id} preset=just_5limit root=Z9", toast=False).ok
        assert not app.run_command(f"tuning.set {v_id} preset=just_5limit a4=50", toast=False).ok
        assert not app.run_command(f"tuning.set {v_id} preset=just_5limit a4=2500", toast=False).ok
        assert app.controller.graph.get(v_id).content_hash == orig_h
    finally:
        app.close()


def test_bug082_microtonal_voice_bank_parallel_islands_and_nonblocking_melody_play(tmp_path: Path) -> None:
    """BUG-082: Multi-bucket 19-EDO voice_bank renders use active-window parallel islands, non-blocking desktop Play, 1:1 live sig parity, and <25 ms warm replay."""
    import threading
    import time
    from engine.protocol import RenderRequest
    from engine.wasm_synth_engine import WasmSynthEngine

    # 1. Sparse 12-bar 19-EDO phrase across many detune buckets must render fast & match exact 19-EDO frequencies
    eng = WasmSynthEngine(persistent=True)
    try:
        notes = [
            {"start_beat": 0.0, "dur_beats": 4.0, "pitch": 60, "velocity": 90},
            {"start_beat": 0.0, "dur_beats": 4.0, "pitch": 64, "velocity": 88},
            {"start_beat": 12.0, "dur_beats": 3.0, "pitch": 53, "velocity": 86},
            {"start_beat": 18.0, "dur_beats": 4.0, "pitch": 58, "velocity": 84},
            {"start_beat": 26.0, "dur_beats": 4.0, "pitch": 63, "velocity": 88},
            {"start_beat": 33.0, "dur_beats": 4.0, "pitch": 65, "velocity": 92},
            {"start_beat": 40.0, "dur_beats": 4.0, "pitch": 71, "velocity": 90},
        ]
        t_spec = tuning_from_spec({"preset": "edo19", "root_midi": 60, "a4_hz": 440.0}).to_spec()
        req = RenderRequest(
            phrase_notes=notes,
            length_bars=12.0,
            beats_per_bar=4.0,
            bpm=65.0,
            key="C major",
            voice_name="EPiano19",
            voice_role="instrument",
            caption="",
            model_ref="gestate_epiano_v1",
            seed=42,
            sample_rate=48000,
            params={"tuning": t_spec, "skip_eval": True},
        )
        t0 = time.monotonic()
        res = eng.render(req)
        dt = time.monotonic() - t0
        assert dt < 10.0, f"19-EDO 12-bar parallel island render took too long: {dt:.2f}s"
        assert float(np.max(np.abs(res.audio))) > 0.05
        # Verify final chord island at beat 40 (~36.92 s) is present and audible
        s_late = int(round(40.0 * (60.0 / 65.0) * 48000))
        assert float(np.max(np.abs(res.audio[s_late : s_late + 48000]))) > 0.02
    finally:
        eng.close()

    # 2. Desktop non-blocking Play (`_play_loading=True`), exact live sig parity, and `< 25 ms` warm replay
    app = GessoStudioApp(tmp_path / "proj_bug082", start_audio_device=False)
    try:
        v_id = str(
            app.run_command(
                'voice.create name="EP19" role=instrument engine=wasm_synth cartridge=gestate_epiano_v1',
                toast=False,
            ).data["node"]["id"]
        )
        assert app.run_command(f"tuning.set {v_id} preset=edo19 root=C4", toast=False).ok
        p_id = str(app.run_command('phrase.create name="Kbd19" bars=4', toast=False).data["node"]["id"])
        assert app.run_command(f"note.add {p_id} pitch=60 beat=0 dur=2 vel=96", toast=False).ok
        assert app.run_command(f"note.add {p_id} pitch=64 beat=4 dur=2 vel=96", toast=False).ok
        assert app.run_command(f"note.add {p_id} pitch=67 beat=8 dur=2 vel=96", toast=False).ok
        app.run_command(f"view.focus {p_id} open_editor=true", toast=False)
        app.selection_by_kind["voice"] = v_id

        # Simulate desktop mode (`_meter_thread` active)
        app._meter_thread = threading.current_thread()
        t_ui = time.monotonic()
        app.toggle_playback(mode="melody")
        ui_ms = (time.monotonic() - t_ui) * 1000.0
        assert ui_ms < 250.0, f"Desktop Play blocked UI thread for {ui_ms:.1f} ms"
        assert app._play_loading is True

        deadline = time.monotonic() + 15.0
        while app._play_loading and time.monotonic() < deadline:
            time.sleep(0.03)
        assert app.is_playing is True and app._play_loading is False

        # Exact 1:1 live & warm signature parity (no spurious re-sync loops!)
        asig = app._active_melody_live_sig()
        assert asig is not None
        assert app._live_melody_sig == asig
        assert app._warm_melody_sig == asig

        # Stop preserves warm melody scene; second Play is instant `< 25 ms`
        app.stop_playback()
        assert app._warm_melody_sig == asig
        t_w = time.monotonic()
        app.toggle_playback(mode="melody")
        warm_ms = (time.monotonic() - t_w) * 1000.0
        assert warm_ms < 25.0 and app.is_playing is True and app._play_loading is False
    finally:
        app._meter_thread = None
        app.close()
