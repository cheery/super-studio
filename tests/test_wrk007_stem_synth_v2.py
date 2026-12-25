"""Offline unit & contract tests for `WRK-007-full` / `SPEC-072` (Stem Synth v2: Drums, MPE & Context)."""
from __future__ import annotations

from pathlib import Path
from typing import Any

import numpy as np
import pytest

from core import ProvenanceGraph
from engine.audio_io import read_audio_file, write_audio_file
from engine.protocol import RenderRequest
from engine.runner import StudioRunner
from engine.stem_engine import DEFAULT_STEM_MODEL_REF, STEM_V2_MODEL_REF, StemSynthEngine, resolve_stem_checkpoint
from engine.stem_planner import (
    STEM_INST_TO_ID,
    STEM_INSTRUMENTS,
    STEM_INSTRUMENTS_V1,
    STEM_MPE_DIM,
    map_gm_program_to_stem_class,
    rasterize_midi_roll,
    resolve_stem_instrument,
)
from engine.store import AudioBlobStore
from ui.commands import CommandBus
from ui.server import StudioApp


def test_pos01_drum_taxonomy_and_neg01_gm_compat() -> None:
    """13-class taxonomy appends `drums` at index 12 while preserving `SPEC-011 NEG-01` default."""
    assert len(STEM_INSTRUMENTS_V1) == 12
    assert len(STEM_INSTRUMENTS) == 13
    assert STEM_INSTRUMENTS[-1] == "drums"
    assert STEM_INST_TO_ID["drums"] == 12

    # NEG-01: default allow_drums=False returns None for GM drum channels
    assert map_gm_program_to_stem_class(0, is_drum=True) is None
    assert map_gm_program_to_stem_class(0, is_drum=True, allow_drums=True) == "drums"

    for alias in ("drums", "Acoustic Drum Kit", "snare", "kick", "cymbal", "hihat", "triangle", "percussion"):
        assert resolve_stem_instrument(alias) == "drums"


def test_pos02_mpe_note_shells_and_drum_rasterization() -> None:
    """`SPEC-026` slide/vibrato/fall shells populate `mpe_cond`; drum rasterization handles GM hits cleanly."""
    notes_mpe = [
        {
            "start_sec": 0.1,
            "end_sec": 1.6,
            "pitch": 69,
            "velocity": 0.85,
            "shells": [
                {"type": "slide", "in_st": -2.0, "in_beats": 0.5, "curve": "smooth"},
                {"type": "vibrato", "rate_hz": 5.5, "depth_cents": 35.0, "delay_sec": 0.2},
            ],
        }
    ]
    rf = rasterize_midi_roll(notes_mpe, 2.0, allow_empty=False, is_drum=False)
    assert rf.mpe_cond is not None
    assert rf.mpe_cond.shape == (rf.n_frames, STEM_MPE_DIM)
    assert float(rf.mpe_cond[:, -1].max()) == pytest.approx(1.0)
    # Key 69 -> idx 48 (69 - 21) should carry non-zero pitch_frac deviations!
    key_col = rf.mpe_cond[:, 69 - 21]
    assert float(np.max(np.abs(key_col))) > 0.15
    assert float(np.max(np.abs(rf.mpe_cond[:, 88]))) > 0.15

    # Drum phrase: kick (36), ghost snare (38), open hat (46), triangle (81)
    drum_notes = [
        {"start_sec": 0.0, "end_sec": 0.25, "pitch": 36, "velocity": 0.95},
        {"start_sec": 0.25, "end_sec": 0.50, "pitch": 38, "velocity": 0.25},
        {"start_sec": 0.50, "end_sec": 1.00, "pitch": 46, "velocity": 0.70},
        {"start_sec": 1.00, "end_sec": 1.80, "pitch": 81, "velocity": 0.65},
    ]
    rf_d = rasterize_midi_roll(drum_notes, 2.0, allow_empty=False, is_drum=True)
    # All 4 GM drum keys (36, 38, 46, 81) should carry onset impulses
    assert all(float(rf_d.roll_cond[:, 88 + (p - 21)].max()) > 0.1 for p in (36, 38, 46, 81))
    assert float(rf_d.active_mask.sum()) > 10.0
    # Kick (36 -> key 15) should decay faster than cymbal/triangle (81 -> key 60)
    kick_active_frames = int((rf_d.roll_cond[:, 36 - 21] > 0.05).sum())
    tri_active_frames = int((rf_d.roll_cond[:, 81 - 21] > 0.05).sum())
    assert kick_active_frames > 0
    assert tri_active_frames > kick_active_frames


def test_stem_engine_v2_checkpoint_resolution_native_mpe_and_drums(tmp_path: Path) -> None:
    """`resolve_stem_checkpoint` prefers `v2` on empty ref; `v2` renders MPE natively & drums skip pitch eval."""
    v1_ckpt = tmp_path / f"{DEFAULT_STEM_MODEL_REF}.pt"
    v2_ckpt = tmp_path / f"{STEM_V2_MODEL_REF}.pt"
    v1_ckpt.write_bytes(b"v1")
    v2_ckpt.write_bytes(b"v2")

    p_def, name_def = resolve_stem_checkpoint("", search_roots=[tmp_path])
    assert p_def == v2_ckpt and name_def == STEM_V2_MODEL_REF

    p_v1, name_v1 = resolve_stem_checkpoint("stem_synth_v1", search_roots=[tmp_path])
    assert p_v1 == v1_ckpt and name_v1 == DEFAULT_STEM_MODEL_REF

    seen_jobs: list[dict[str, Any]] = []

    def _mock_exec(job: dict[str, Any]) -> dict[str, Any]:
        seen_jobs.append(job)
        sr = int(job["sample_rate"])
        dur = float(job["core_duration_sec"]) + float(job["tail_sec"])
        n = max(1, int(round(dur * sr)))
        t = np.arange(n, dtype=np.float32) / float(sr)
        sig = 0.25 * np.sin(2.0 * np.pi * 440.0 * t)
        write_audio_file(Path(job["output_path"]), np.stack([sig, sig], axis=1), sr)
        return {
            "ok": True,
            "output_path": job["output_path"],
            "sample_rate": sr,
            "duration_sec": dur,
            "tail_sec": float(job["tail_sec"]),
            "instrument": job["instrument"],
            "model_v2": "v2" in Path(job["checkpoint_path"]).name,
            "used_context": bool(job.get("context_audio_path")),
        }

    eng = StemSynthEngine(search_roots=[tmp_path], executor=_mock_exec, persistent=False)

    # 1. Native MPE on v2: slide+vibrato note does NOT trigger DSP pitch warping (`shell_pitch_dsp=False`)
    slid_note = {
        "pitch": 69,
        "start_beat": 0.0,
        "dur_beats": 2.0,
        "velocity": 100,
        "shells": [{"type": "slide", "in_st": -2.0, "in_beats": 0.5}],
    }
    res_mpe = eng.render(
        RenderRequest(
            phrase_notes=(slid_note,),
            length_bars=1.0,
            bpm=120.0,
            key="A minor",
            voice_name="Violin",
            voice_role="instrument",
            caption="solo violin",
            model_ref="stem_synth_v2",
            params={"instrument": "violin", "tail_sec": 0.2},
        )
    )
    assert res_mpe.model_ref == "stem_synth_v2"
    assert res_mpe.metrics["native_mpe"] is True
    assert res_mpe.metrics["shell_pitch_dsp"] is False
    assert seen_jobs[-1]["notes"][0]["shells"][0]["type"] == "slide"

    # 2. Neural Drums on v2: skips pitched chroma/oct_fold metrics
    drum_note = {"pitch": 36, "start_beat": 0.0, "dur_beats": 0.5, "velocity": 110}
    res_drm = eng.render(
        RenderRequest(
            phrase_notes=(drum_note,),
            length_bars=1.0,
            bpm=120.0,
            key="C major",
            voice_name="Kit",
            voice_role="instrument",
            caption="acoustic drums",
            model_ref="stem_synth_v2",
            params={"instrument": "drums", "tail_sec": 0.2},
        )
    )
    assert res_drm.metrics["is_drum"] is True
    assert "oct_fold" not in res_drm.metrics
    assert seen_jobs[-1]["instrument"] == "drums"


def test_runner_sibling_context_wav_and_commandbus_fail_closed(tmp_path: Path) -> None:
    """`stem_context=true` mixes sibling Track clips into a time-aligned context WAV; invalid bool fails closed."""
    proj = tmp_path / "proj"
    ctrl = StudioApp(proj)
    bus = CommandBus(ctrl)

    # Create piano voice + drum voice with `stem_context=true`
    r_vp = bus.execute("voice.create name=Piano engine=stem_synth instrument=piano")
    assert r_vp.ok
    vp_id = r_vp.data["node"]["id"]

    # NEG-01: invalid stem_context fails closed without mutating the voice
    before_hash = ctrl.graph.get(vp_id).content_hash
    r_bad = bus.execute(f"voice.update {vp_id} stem_context=maybe")
    assert not r_bad.ok
    assert ctrl.graph.get(vp_id).content_hash == before_hash

    # Enabling & disabling stem_context omits key when False -> exact hash restoration (zero v1 drift!)
    assert bus.execute(f"voice.update {vp_id} stem_context=true").ok
    assert ctrl.graph.get(vp_id).payload["default_params"].get("stem_context") is True
    assert bus.execute(f"voice.update {vp_id} stem_context=false").ok
    assert "stem_context" not in ctrl.graph.get(vp_id).payload["default_params"]
    assert ctrl.graph.get(vp_id).content_hash == before_hash

    # Drum voice defaults to `stem_synth_v2` automatically
    r_vd = bus.execute("voice.create name=Drums engine=stem_synth instrument=drums stem_context=true")
    assert r_vd.ok
    vd_id = r_vd.data["node"]["id"]
    vd = ctrl.graph.get(vd_id)
    assert vd.payload["model_ref"] == "stem_synth_v2"
    assert vd.payload["default_params"]["instrument"] == "drums"
    assert vd.payload["default_params"]["stem_context"] is True

    # Build a sibling Piano realization on a Track and verify Drum render receives `context_audio_path`!
    v2_ckpt = tmp_path / "stem_synth_v2.pt"
    v2_ckpt.write_bytes(b"v2")
    captured_ctx: list[dict[str, Any]] = []

    def _capture_exec(job: dict[str, Any]) -> dict[str, Any]:
        ctx_p = job.get("context_audio_path")
        ctx_peak = 0.0
        if ctx_p and Path(ctx_p).is_file():
            aud_c, _ = read_audio_file(Path(ctx_p))
            ctx_peak = float(np.max(np.abs(aud_c)))
        captured_ctx.append({"instrument": job["instrument"], "ctx_path": ctx_p, "ctx_peak": ctx_peak})
        sr = int(job["sample_rate"])
        dur = float(job["core_duration_sec"]) + float(job["tail_sec"])
        n = max(1, int(round(dur * sr)))
        t = np.arange(n, dtype=np.float32) / float(sr)
        sig = 0.3 * np.sin(2.0 * np.pi * 220.0 * t)
        write_audio_file(Path(job["output_path"]), np.stack([sig, sig], axis=1), sr)
        return {
            "ok": True,
            "output_path": job["output_path"],
            "sample_rate": sr,
            "duration_sec": dur,
            "tail_sec": float(job["tail_sec"]),
            "instrument": job["instrument"],
            "model_v2": True,
            "used_context": bool(ctx_p),
        }

    runner = StudioRunner(AudioBlobStore(proj / "blobs"), engines={"stem_synth": StemSynthEngine(search_roots=[tmp_path], executor=_capture_exec, persistent=False)})
    g = ctrl.graph
    phr_p = g.create_node("phrase", {"name": "Piano Phrase", "notes": [{"pitch": 60, "start_beat": 0.0, "dur_beats": 4.0, "velocity": 90}], "length_bars": 1, "time_sig": "4/4"}, name="Piano Phrase")
    phr_d = g.create_node("phrase", {"name": "Drum Phrase", "notes": [{"pitch": 36, "start_beat": 0.0, "dur_beats": 0.5, "velocity": 100}], "length_bars": 1, "time_sig": "4/4"}, name="Drum Phrase")

    # Render sibling Piano first (using guide_synth for fast offline blob)
    piano_exec = runner.render_realization(g, phr_p.id, vp_id, engine_id="guide_synth", seed=1)
    trk = g.create_node(
        "track",
        {
            "name": "Main Band",
            "clips": [
                {"clip_id": "c_piano", "realization_id": piano_exec.node.id, "start_beat": "0", "lane": 0, "gain_db": "0"}
            ],
        },
        name="Main Band",
    )
    g.bind_tag("project.active_track", trk.id)

    # Render Drum voice with `stem_context=true` -> must mix sibling Piano into context WAV!
    drum_exec = runner.render_realization(g, phr_d.id, vd_id, seed=7)
    assert drum_exec.node.payload["metrics"]["used_context"] is True
    assert len(captured_ctx) == 1
    assert captured_ctx[0]["instrument"] == "drums"
    assert captured_ctx[0]["ctx_path"] is not None
    assert captured_ctx[0]["ctx_peak"] > 0.5


def test_bug079_stem_rumble_hpf_removes_sub_register_hum_preserves_fundamentals() -> None:
    """`apply_stem_rumble_hpf` crushes URMP 20-50 Hz room rumble while preserving instrument fundamentals."""
    from engine.mixer_dsp import apply_stem_rumble_hpf

    sr = 44100
    t = np.arange(sr * 2, dtype=np.float64) / sr
    # Violin: 30 Hz HVAC rumble + lowest physical note G3 (196 Hz)
    rumble = 0.5 * np.sin(2.0 * np.pi * 30.0 * t)
    g3 = 0.5 * np.sin(2.0 * np.pi * 196.0 * t)
    out_rumble = apply_stem_rumble_hpf(rumble, sr, "violin")[sr // 2 :]
    out_g3 = apply_stem_rumble_hpf(g3, sr, "violin")[sr // 2 :]
    att_rumble_db = 20.0 * np.log10(float(np.sqrt(np.mean(out_rumble ** 2)) + 1e-12) / float(np.sqrt(np.mean(rumble[sr // 2 :] ** 2))))
    att_g3_db = 20.0 * np.log10(float(np.sqrt(np.mean(out_g3 ** 2)) + 1e-12) / float(np.sqrt(np.mean(g3[sr // 2 :] ** 2))))
    assert att_rumble_db < -40.0, f"Expected >40 dB rejection at 30 Hz for violin, got {att_rumble_db:.1f} dB"
    assert abs(att_g3_db) < 0.5, f"Expected flat passband at G3 (196 Hz), got {att_g3_db:+.2f} dB"

    # Drums / Bass: 45 Hz sub-kick preserved flat, 5 Hz subsonic drift crushed
    sub_kick = 0.5 * np.sin(2.0 * np.pi * 45.0 * t)
    dc_drift = 0.5 * np.sin(2.0 * np.pi * 5.0 * t)
    out_kick = apply_stem_rumble_hpf(sub_kick, sr, "drums")[sr // 2 :]
    out_dc = apply_stem_rumble_hpf(dc_drift, sr, "bass")[sr // 2 :]
    att_kick_db = 20.0 * np.log10(float(np.sqrt(np.mean(out_kick ** 2)) + 1e-12) / float(np.sqrt(np.mean(sub_kick[sr // 2 :] ** 2))))
    att_dc_db = 20.0 * np.log10(float(np.sqrt(np.mean(out_dc ** 2)) + 1e-12) / float(np.sqrt(np.mean(dc_drift[sr // 2 :] ** 2))))
    assert abs(att_kick_db) < 0.5, f"Expected flat sub-kick at 45 Hz, got {att_kick_db:+.2f} dB"
    assert att_dc_db < -40.0, f"Expected >40 dB subsonic rejection at 5 Hz, got {att_dc_db:.1f} dB"


def test_bug080_band_context_per_take_draft_and_subtrack_resolution(tmp_path: Path) -> None:
    """Separate takes of the SAME phrase at Bar 1 vs Bar 5, draft clips, and nested sub-tracks resolve exact context beats."""
    from ui.commands import CommandBus
    from ui.server import StudioApp

    app = StudioApp(tmp_path / "proj_bug080")
    bus = CommandBus(app)
    g = app.graph
    runner = app.runner

    # Two distinct pitched sibling takes: low A3 (220 Hz) for Verse (beat 0), high A5 (880 Hz) for Chorus (beat 16, inside a sub-track!)
    vp = str(bus.execute('voice.create name="Pad" role=instrument engine=guide_synth').data["node"]["id"])
    vb = str(bus.execute('voice.create name="BassCtx" role=instrument engine=stem_synth model=stem_synth_v2 instrument=bass stem_context=true').data["node"]["id"])

    phr_lo = g.create_node("phrase", {"name": "VersePad", "notes": [{"pitch": 57, "start_beat": 0.0, "dur_beats": 4.0, "velocity": 100}], "length_bars": 1, "time_sig": "4/4"}, name="VersePad")
    phr_hi = g.create_node("phrase", {"name": "ChorusPad", "notes": [{"pitch": 81, "start_beat": 0.0, "dur_beats": 4.0, "velocity": 100}], "length_bars": 1, "time_sig": "4/4"}, name="ChorusPad")
    phr_bass = g.create_node("phrase", {"name": "SharedBass", "notes": [{"pitch": 45, "start_beat": 0.0, "dur_beats": 4.0, "velocity": 100}], "length_bars": 1, "time_sig": "4/4"}, name="SharedBass")

    rn_lo = runner.render_realization(g, phr_lo.id, vp, engine_id="guide_synth", seed=1).node
    rn_hi = runner.render_realization(g, phr_hi.id, vp, engine_id="guide_synth", seed=2).node
    # Render two distinct takes of the SAME bass phrase (fast guide_synth realizations tagged with seeds 42 and 43)
    bass_t1 = runner.render_realization(g, phr_bass.id, vb, engine_id="guide_synth", seed=42).node
    bass_t2 = runner.render_realization(g, phr_bass.id, vb, engine_id="guide_synth", seed=43).node

    # Put ChorusPad inside a nested sub-track shifted to beat 16!
    sub_tr = g.create_node(
        "track",
        {
            "name": "Chorus SubTrack",
            "clips": [{"clip_id": "c_hi", "realization_id": rn_hi.id, "start_beat": "0", "gain_db": "0"}],
        },
        name="Chorus SubTrack",
    )
    main_tr = g.create_node(
        "track",
        {
            "name": "Main",
            "clips": [
                {"clip_id": "c_lo", "realization_id": rn_lo.id, "start_beat": "0", "gain_db": "0"},
                {"clip_id": "c_sub", "realization_id": sub_tr.id, "start_beat": "16", "gain_db": "0"},
                {"clip_id": "c_b1", "realization_id": bass_t1.id, "start_beat": "0", "gain_db": "0"},
                {"clip_id": "c_b2", "realization_id": bass_t2.id, "start_beat": "16", "gain_db": "0"},
            ],
        },
        name="Main",
    )
    g.bind_tag("project.active_track", main_tr.id)

    vb_node = g.get(vb)
    # 1. Take 1 (`bass_t1`) resolves beat 0.0; Take 2 (`bass_t2`) resolves beat 16.0 (NOT beat 0.0!)
    tb1, sibs1 = runner._collect_sibling_context_clips(g, phr_bass, vb_node, target_realization_id=bass_t1.id, seed=42)
    tb2, sibs2 = runner._collect_sibling_context_clips(g, phr_bass, vb_node, target_realization_id=bass_t2.id, seed=43)
    assert tb1 == pytest.approx(0.0)
    assert tb2 == pytest.approx(16.0)
    # Nested sub-track sibling (`rn_hi`) MUST appear at absolute beat 16.0!
    sib_beats = {rn.id: float(cl["start_beat"]) for cl, rn in sibs2}
    assert sib_beats[rn_lo.id] == pytest.approx(0.0)
    assert sib_beats[rn_hi.id] == pytest.approx(16.0)

    # Verify built context WAV for Take 2 actually contains the 880 Hz ChorusPad (and NOT 220 Hz VersePad)!
    from engine.audio_io import read_audio_file

    w2 = runner._build_sibling_context_wav(
        g, phr_bass, vb_node, bpm=120.0, total_dur_sec=2.0, lead_in_sec=0.0,
        sample_rate=44100, out_path=tmp_path / "ctx_t2.wav",
        target_realization_id=bass_t2.id, seed=43,
    )
    assert w2 is not None
    arr2, sr2 = read_audio_file(w2)
    spec = np.abs(np.fft.rfft(arr2[:, 0] * np.hanning(len(arr2))))
    dom_hz = float(np.fft.rfftfreq(len(arr2), 1.0 / sr2)[np.argmax(spec)])
    assert 850.0 <= dom_hz <= 910.0, f"Expected 880 Hz Chorus sub-track context for Take 2, got {dom_hz:.1f} Hz"

    # 2. Draft `(phrase_id, voice_id)` clip placed at beat 16 before any realization exists -> resolves beat 16.0!
    phr_draft = g.create_node("phrase", {"name": "DraftBass", "notes": [{"pitch": 45, "start_beat": 0.0, "dur_beats": 4.0, "velocity": 100}], "length_bars": 1, "time_sig": "4/4"}, name="DraftBass")
    mp = g.get(main_tr.id).payload_copy()
    mp["clips"] = list(mp["clips"]) + [
        {"clip_id": "c_draft", "source_node_id": phr_draft.id, "voice_id": vb, "start_beat": "16", "gain_db": "0"}
    ]
    g.update_node(main_tr.id, payload=mp)
    tb_draft, _ = runner._collect_sibling_context_clips(g, phr_draft, vb_node, seed=99)
    assert tb_draft == pytest.approx(16.0)


