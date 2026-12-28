"""Offline tests for `engine/svs_engine.py` (`FinnishSVSEngine` + Super Studio `StudioRunner` integration)."""
from __future__ import annotations

from pathlib import Path
from typing import Any

import numpy as np
import pytest

from core import ProvenanceGraph
from engine.guide_synth import GuideNote, render_notes_to_guide
from engine.protocol import RenderRequest
from engine.runner import StudioRunner
from engine.store import AudioBlobStore
from engine.svs_engine import DEFAULT_SVS_MODEL_REF, FinnishSVSEngine, resolve_svs_checkpoint


def test_resolve_svs_checkpoint_paths_and_missing_hint(tmp_path: Path) -> None:
    models_dir = tmp_path / "models"
    models_dir.mkdir()
    ckpt = models_dir / f"{DEFAULT_SVS_MODEL_REF}.pt"
    ckpt.write_bytes(b"fake-pt")

    # 1. Resolve by default name inside search_roots
    resolved, name = resolve_svs_checkpoint("", search_roots=[models_dir])
    assert resolved == ckpt.resolve()
    assert name == DEFAULT_SVS_MODEL_REF

    # 2. Resolve explicit file path
    resolved2, name2 = resolve_svs_checkpoint(str(ckpt))
    assert resolved2 == ckpt.resolve()
    assert name2 == DEFAULT_SVS_MODEL_REF

    # 3. Missing checkpoint gives actionable Modal download hint
    with pytest.raises(FileNotFoundError, match="modal volume get daw-instrument-vol"):
        resolve_svs_checkpoint("nonexistent_svs", search_roots=[models_dir])


def test_svs_engine_build_job_and_t04_overflow_warning(tmp_path: Path) -> None:
    models_dir = tmp_path / "models"
    models_dir.mkdir()
    ckpt = models_dir / "finnish_svs_v1.pt"
    ckpt.write_bytes(b"fake-pt")
    ref_wav = tmp_path / "ref_singer.wav"
    ref_wav.write_bytes(b"fake-ref")

    eng = FinnishSVSEngine(search_roots=[models_dir], persistent=False)
    req = RenderRequest(
        phrase_notes=(
            {"start_beat": 0.0, "dur_beats": 1.0, "pitch": 60, "velocity": 96},
            {"start_beat": 1.0, "dur_beats": 1.0, "pitch": 64, "velocity": 96},
        ),
        length_bars=1.0,
        bpm=120.0,
        key="C major",
        voice_name="SVS Alto",
        voice_role="vocal",
        caption="finnish svs alto",
        model_ref="finnish_svs_v1",
        lyrics_text="[Chorus]\nKatkarapukonsertto",  # 7 syllables on 2 notes -> T04 warning
        language="fi",
        seed=99,
        params={"steps": 16, "guidance_scale": 2.2, "vibrato_depth_cents": 15.0},
        reference_audio_path=ref_wav,
    )
    job, model_name, warnings = eng.build_worker_job(req, output_path=tmp_path / "out.wav", duration_sec=2.0)

    assert model_name == "finnish_svs_v1"
    assert job["checkpoint_path"] == str(ckpt.resolve())
    assert job["steps"] == 16
    assert job["guidance_scale"] == pytest.approx(2.2)
    assert job["vibrato_depth_cents"] == pytest.approx(15.0)
    assert job["reference_audio_path"] == str(ref_wav)
    assert len(job["notes"]) == 2
    assert any("overflow" in w.lower() for w in warnings)


def test_svs_engine_render_and_studio_runner_idempotency(tmp_path: Path) -> None:
    """Verify `FinnishSVSEngine` plugs into `StudioRunner` with pre-GPU caching and pitch metrics."""
    pytest.importorskip("soundfile")
    from engine.audio_io import write_audio_file

    models_dir = tmp_path / "models"
    models_dir.mkdir()
    (models_dir / "finnish_svs_v1.pt").write_bytes(b"fake-pt")

    calls: list[dict[str, Any]] = []

    def fake_executor(job: dict[str, Any]) -> dict[str, Any]:
        calls.append(job)
        g_notes = [GuideNote(n["start_sec"], n["end_sec"], n["pitch"], n["velocity"]) for n in job["notes"]]
        wav = render_notes_to_guide(g_notes, job["duration_sec"], sample_rate=job["sample_rate"])
        write_audio_file(job["output_path"], wav, job["sample_rate"])
        return {
            "ok": True,
            "output_path": job["output_path"],
            "gen_sec": 0.42,
            "warm_hit": True,
            "device": "xpu",
            "used_reference_timbre": bool(job.get("reference_audio_path")),
            "warnings": [],
        }

    svs_engine = FinnishSVSEngine(search_roots=[models_dir], executor=fake_executor)
    store = AudioBlobStore(tmp_path / "audio")
    runner = StudioRunner(store, engines={"finnish_svs": svs_engine})

    g = ProvenanceGraph()
    bpm = g.create_node("decimal", {"value": 120, "unit": "bpm"}, node_id="bpm")
    key = g.create_node("text", {"value": "C major", "role": "key"}, node_id="key")
    g.bind_tag("project.bpm", bpm.id)
    g.bind_tag("project.key", key.id)

    phrase = g.create_node(
        "phrase",
        {
            "name": "Kissa",
            "length_bars": 1,
            "notes": [
                {"start_beat": 0, "dur_beats": 1, "pitch": 60, "velocity": 96},
                {"start_beat": 1, "dur_beats": 1, "pitch": 62, "velocity": 96},
                {"start_beat": 2, "dur_beats": 1, "pitch": 64, "velocity": 96},
                {"start_beat": 3, "dur_beats": 1, "pitch": 67, "velocity": 96},
            ],
            "lyrics_text": "[Chorus]\nKissa jäässä",
            "language": "fi",
        },
        node_id="p_kissa",
    )
    voice = g.create_node(
        "voice",
        {
            "name": "Finnish SVS 2.0",
            "role": "vocal",
            "caption": "finnish svs",
            "engine_id": "finnish_svs",
            "model_ref": "finnish_svs_v1",
            "default_params": {"steps": 16, "guidance_scale": 2.0},
        },
        node_id="v_svs",
    )

    ex1 = runner.render_realization(g, phrase.id, voice.id, engine_id="finnish_svs", seed=42)
    assert ex1.cache_hit is False
    assert len(calls) == 1
    assert ex1.node.payload["metrics"]["oct_fold"] > 0.90
    assert ex1.node.payload["metrics"]["gen_sec"] == pytest.approx(0.42)

    # Identical repeat -> idempotent cache hit (0 extra GPU calls!)
    ex2 = runner.render_realization(g, phrase.id, voice.id, engine_id="finnish_svs", seed=42)
    assert ex2.cache_hit is True
    assert ex2.node.id == ex1.node.id
    assert len(calls) == 1

    # Editing BPM marks the SVS realization STALE
    g.update_node(bpm.id, {"value": 130, "unit": "bpm"})
    assert g.is_stale(ex1.node.id) is True


def test_bug015_voice_reference_audio_path_persists_and_resolves(tmp_path: Path) -> None:
    """Regression for BUG-015: `reference_audio_path` must survive `_normalize_voice` and reach SVS worker."""
    pytest.importorskip("soundfile")
    from engine.audio_io import write_audio_file

    models_dir = tmp_path / "models"
    models_dir.mkdir()
    (models_dir / "finnish_svs_v2.pt").write_bytes(b"fake-pt")
    ref_clip = tmp_path / "singer_ref.flac"
    ref_clip.write_bytes(b"fake-flac")

    captured: list[dict[str, Any]] = []

    def fake_exec(job: dict[str, Any]) -> dict[str, Any]:
        captured.append(job)
        g_notes = [GuideNote(n["start_sec"], n["end_sec"], int(n["pitch"]), float(n["velocity"])) for n in job["notes"]]
        audio = render_notes_to_guide(g_notes, float(job["duration_sec"]), sample_rate=int(job["sample_rate"]))
        write_audio_file(job["output_path"], audio, int(job["sample_rate"]))
        return {"ok": True, "output_path": job["output_path"], "warm_hit": True, "gen_sec": 0.1, "device": "cpu"}

    g = ProvenanceGraph()
    bpm = g.create_node("decimal", {"value": 120, "unit": "bpm"}, node_id="bpm")
    g.bind_tag("project.bpm", bpm.id)
    ph = g.create_node(
        "phrase",
        {
            "name": "Test",
            "length_bars": 1,
            "notes": [{"start_beat": 0, "dur_beats": 2, "pitch": 62, "velocity": 96}],
            "lyrics_text": "[Chorus]\nYö",
            "language": "fi",
        },
        node_id="ph1",
    )
    vc = g.create_node(
        "voice",
        {
            "name": "Alto",
            "role": "vocal",
            "caption": "",
            "engine_id": "finnish_svs",
            "model_ref": "finnish_svs_v2",
            "reference_audio_path": str(ref_clip),
            "default_params": {"expression_mode": "flow"},
        },
        node_id="vc1",
    )
    assert vc.payload["reference_audio_path"] == str(ref_clip)
    saved = tmp_path / "studio.json"
    g.save_json(saved)
    g2 = ProvenanceGraph.load_json(saved)
    assert g2.get("vc1").payload["reference_audio_path"] == str(ref_clip)

    eng = FinnishSVSEngine(search_roots=[models_dir], executor=fake_exec)
    runner = StudioRunner(AudioBlobStore(tmp_path / "audio"), engines={"finnish_svs": eng})
    runner.render_realization(g2, ph.id, vc.id, seed=42)
    assert captured and captured[0]["reference_audio_path"] == str(ref_clip.resolve())


def test_bug016_prepare_reference_mono_peak_normalizes_quiet_and_loud_refs() -> None:
    """Regression for BUG-016: quiet mic refs (e.g. peak=0.20) AND loud refs must peak-normalize to 0.89."""
    import numpy as np

    from engine.audio_io import prepare_reference_mono

    sr = 44100
    t = np.linspace(0.0, 2.0, sr * 2, dtype=np.float32)
    quiet_stereo = np.stack([0.20 * np.sin(2 * np.pi * 220.0 * t), 0.20 * np.sin(2 * np.pi * 220.0 * t)], axis=-1)
    out_q = prepare_reference_mono(quiet_stereo, sr, 44100, max_sec=6.0, target_peak=0.89)
    assert out_q.ndim == 1
    assert float(np.max(np.abs(out_q))) == pytest.approx(0.89, abs=1e-3)

    loud_mono = 1.4 * np.sin(2 * np.pi * 220.0 * t).astype(np.float32)
    out_l = prepare_reference_mono(loud_mono, sr, 44100, max_sec=1.0, target_peak=0.89)
    assert len(out_l) == 44100
    assert float(np.max(np.abs(out_l))) == pytest.approx(0.89, abs=1e-3)

    # Pure silence must stay silent (no NaN / inf explosion)
    silence = np.zeros(4410, dtype=np.float32)
    out_s = prepare_reference_mono(silence, sr, 44100, max_sec=6.0, target_peak=0.89)
    assert float(np.max(np.abs(out_s))) == 0.0


def test_bug114_svs_engine_honors_beats_per_bar_for_3_4_and_6_8(tmp_path: Path) -> None:
    """BUG-114: 4-bar 6/8 or 3/4 phrase at 120 BPM must render 6.0 s (`4 * 3 * 0.5 s`), NOT 8.0 s (`4 * 4`)."""
    import wave
    from engine.protocol import RenderRequest
    from engine.svs_engine import FinnishSVSEngine

    fake_ckpt = tmp_path / "finnish_svs_v3.pt"
    fake_ckpt.write_bytes(b"stub")
    captured: dict[str, object] = {}

    def fake_exec(job: dict) -> dict:
        captured.update(job)
        sr = int(job["sample_rate"])
        n = int(round(float(job["duration_sec"]) * sr))
        t = np.arange(n, dtype=np.float32) / float(sr)
        wav = (0.25 * np.sin(2.0 * np.pi * 220.0 * t) * 32767.0).astype(np.int16)
        with wave.open(job["output_path"], "wb") as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)
            wf.setframerate(sr)
            wf.writeframes(wav.tobytes())
        return {"ok": True, "output_path": job["output_path"], "device": "cpu", "gen_sec": 0.01}

    eng = FinnishSVSEngine(search_roots=(tmp_path,), executor=fake_exec)
    req = RenderRequest(
        model_ref="finnish_svs_v3",
        voice_name="Singer",
        voice_role="vocal",
        caption="",
        phrase_notes=[
            {"start_beat": 0.0, "dur_beats": 1.5, "pitch": 57, "velocity": 96},
            {"start_beat": 1.5, "dur_beats": 1.5, "pitch": 60, "velocity": 92},
        ],
        lyrics_text="Lau-lan",
        bpm=120.0,
        key="A minor",
        length_bars=4.0,
        beats_per_bar=3.0,
        sample_rate=48000,
    )
    res = eng.render(req)
    assert float(captured["duration_sec"]) == pytest.approx(6.0, abs=1e-3)
    assert float(res.duration_sec) == pytest.approx(6.0, abs=1e-3)
    assert len(res.audio) == int(round(6.0 * 48000))

