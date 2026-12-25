"""Offline & UI integration tests for `WRK-013` / `SPEC-070`:
Finnish SVS v3 Continuous Emotional Timbre Control (`Loudness + Effort/Brightness + Breathiness`).
"""
from __future__ import annotations

from pathlib import Path
from typing import Any

import numpy as np
import pytest

from engine.audio_io import write_audio_file
from engine.protocol import RenderRequest
from engine.svs_engine import FinnishSVSEngine
from ui.gesso_app import GessoStudioApp, _import_gesso


def test_pos03_voice_params_vocal_curves_zero_v1_drift_and_ui(tmp_path: Path) -> None:
    """POS-03: Voice macros, `phrase.automations` `vocal.*` curves, zero `v1` hash drift, and Gesso SVS v3 UI."""
    app = GessoStudioApp(tmp_path / "proj_wrk013", enable_audio=False)
    try:
        v_id = "voice_vocal"
        orig_hash = app.controller.graph.get(v_id).content_hash

        # 1. Set SVS v3 macro controls & gesture toggle -> canonical update
        r = app.run_command(
            f"voice.update {v_id} vocal_loudness=0.82 vocal_effort=0.88 vocal_breathiness=0.14 vocal_gesture=true",
            toast=False,
        )
        assert r.ok, r.error
        dp = app.controller.graph.get(v_id).payload["default_params"]
        assert dp["vocal_loudness"] == pytest.approx(0.82)
        assert dp["vocal_effort"] == pytest.approx(0.88)
        assert dp["vocal_breathiness"] == pytest.approx(0.14)
        assert dp["vocal_gesture"] is True

        # 2. Verify headless Gesso Voice Editor renders SVS v3 Emotional Timbre card cleanly with zero overlap!
        assert app.run_command(f"focus {v_id} open_editor=true", toast=False).ok
        gesso = _import_gesso()
        with gesso.HeadlessSession(app.notebook, 1440, 900, software=True) as ui:
            ui.apply(app.notebook.build_update_messages())
            wids = set(ui.inspect().get("widgets", {}).keys())
            assert "voice_svs_loud_sl" in wids
            assert "voice_svs_eff_sl" in wids
            assert "voice_svs_br_sl" in wids
            assert "btn_svs_v3_gesture" in wids
            assert "btn_svs_v3_reset" in wids
            png_out = Path("/tmp/wrk013_svs_v3_voice_ui.png")
            png_out.write_bytes(ui.render_png())
            assert png_out.exists() and png_out.stat().st_size > 10_000

        # 3. Verify `phrase.automations` targeting `vocal.effort` & `vocal.breathiness` flow into `FinnishSVSEngine` job!
        p_id = str(app.run_command('phrase.create name="VocalRamp" bars=2', toast=False).data["node"]["id"])
        for i in range(4):
            assert app.run_command(f"note.add {p_id} pitch={60 + i} beat={i * 2} dur=1.8 vel=100", toast=False).ok
        assert app.run_command(f'lyrics.set {p_id} "Täh-ti lois-taa"', toast=False).ok

        # Add `vocal.effort` & `vocal.breathiness` curves onto phrase
        c_eff = str(app.controller.create_node({"kind": "curve", "payload": {"points": [{"beat": 0, "value": 0.15}, {"beat": 8, "value": 0.92}]}, "name": "EffortRamp"})["node"]["id"])
        c_br = str(app.controller.create_node({"kind": "curve", "payload": {"points": [{"beat": 0, "value": 0.85}, {"beat": 8, "value": 0.10}]}, "name": "BreathRamp"})["node"]["id"])
        assert app.run_command(f"phrase.add_auto {p_id} {c_eff} param=vocal.effort beat=0 dur=8", toast=False).ok
        assert app.run_command(f"phrase.add_auto {p_id} {c_br} param=vocal.breathiness beat=0 dur=8", toast=False).ok

        captured_jobs: list[dict[str, Any]] = []

        def _fake_svs_exec(job: dict[str, Any]) -> dict[str, Any]:
            captured_jobs.append(dict(job))
            sr = int(job["sample_rate"])
            n = max(1, int(round(float(job["duration_sec"]) * sr)))
            t = np.arange(n, dtype=np.float32) / float(sr)
            sig = (0.2 * np.sin(2.0 * np.pi * 261.63 * t)).astype(np.float32)
            write_audio_file(Path(job["output_path"]), np.stack([sig, sig], axis=1), sr)
            return {"ok": True, "output_path": job["output_path"], "gen_sec": 0.01, "warm_hit": True, "device": "cpu"}

        # Create dummy checkpoint files in tmp_path so resolve_svs_checkpoint succeeds offline
        (tmp_path / "finnish_svs_v2.pt").write_bytes(b"stub")
        (tmp_path / "finnish_svs_v3.pt").write_bytes(b"stub")
        eng = FinnishSVSEngine(search_roots=[tmp_path], executor=_fake_svs_exec, persistent=False)
        app.controller.runner.register_engine(eng)
        assert app.run_command(f"voice.update {v_id} model=finnish_svs_v3", toast=False).ok
        ren = app.run_command(f"render.run {p_id} {v_id} seed=42", toast=False)
        assert ren.ok, ren.error
        assert len(captured_jobs) == 1
        j = captured_jobs[0]
        assert j["checkpoint_path"].endswith("finnish_svs_v3.pt")
        assert j["vocal_loudness"] == pytest.approx(0.82)
        assert j["vocal_effort"] == pytest.approx(0.88)
        assert j["vocal_breathiness"] == pytest.approx(0.14)
        assert j["vocal_gesture"] is True
        assert "effort" in (j.get("vocal_curves") or {})
        assert "breathiness" in (j.get("vocal_curves") or {})

        # 4. Clearing all SVS v3 params & restoring model_ref restores exact original `v1` `content_hash`!
        assert app.run_command(
            f"voice.update {v_id} model=finnish_svs_v2 vocal_loudness=off vocal_effort=off vocal_breathiness=off vocal_gesture=false",
            toast=False,
        ).ok
        assert app.controller.graph.get(v_id).content_hash == orig_hash
    finally:
        app.close()


def test_neg01_fail_closed_vocal_timbre_validation(tmp_path: Path) -> None:
    """NEG-01: Out-of-range vocal timbre values fail closed without mutating the voice."""
    app = GessoStudioApp(tmp_path / "proj_wrk013_neg", enable_audio=False)
    try:
        v_id = "voice_vocal"
        orig_h = app.controller.graph.get(v_id).content_hash
        assert not app.run_command(f"voice.update {v_id} vocal_loudness=-0.1", toast=False).ok
        assert not app.run_command(f"voice.update {v_id} vocal_effort=1.5", toast=False).ok
        assert not app.run_command(f"voice.update {v_id} vocal_breathiness=2.0", toast=False).ok
        assert not app.run_command(f"voice.update {v_id} vocal_gesture=maybe", toast=False).ok
        assert app.controller.graph.get(v_id).content_hash == orig_h
    finally:
        app.close()


def test_bug075_svs_v3_active_manifold_calibration_prevents_silence_gating() -> None:
    """BUG-075: user `vocal_loudness` maps to smooth post-vocoder gain, while neural effort/breathiness stay clean & in-distribution."""
    import numpy as np

    from engine.svs_worker import calibrate_svs_v3_controls

    ph_ids = np.array([0, 0, 5, 12, 12, 8, 0], dtype=np.int64)
    uv = np.array([0.0, 0.0, 1.0, 1.0, 1.0, 0.0, 0.0], dtype=np.float32)
    loud_u = np.array([0.0, 0.0, 0.0, 0.5, 1.0, 0.2, 0.0], dtype=np.float32)
    eff_u = np.array([0.0, 0.0, 0.0, 0.5, 1.0, 0.0, 0.0], dtype=np.float32)
    br_u = np.array([0.9, 0.9, 1.0, 0.5, 0.0, 1.0, 0.9], dtype=np.float32)

    l_gain, e_cal, b_cal = calibrate_svs_v3_controls(ph_ids, uv, loud_u, eff_u, br_u)
    assert l_gain is not None and e_cal is not None and b_cal is not None
    # Smooth linear gain curve: -8.5 dB (~0.3758) at 0.0 -> 0 dB (1.0) at 1.0, strictly monotonic
    assert 0.35 < float(l_gain[2]) < 0.40
    assert float(l_gain[2]) < float(l_gain[3]) < float(l_gain[4])
    assert abs(float(l_gain[4]) - 1.0) < 1e-5
    # Neural effort maps [0, 1] -> [0.35, 0.92] continuously without frame-step discontinuities
    assert abs(float(e_cal[2]) - 0.35) < 1e-5
    assert abs(float(e_cal[4]) - 0.92) < 1e-5
    # Neural breathiness is strictly gated by uv_mask (0 on unvoiced consonants / SIL)
    assert float(b_cal[0]) == 0.0 and float(b_cal[5]) == 0.0
    assert abs(float(b_cal[2]) - 0.56) < 1e-5
    assert abs(float(b_cal[4]) - 0.08) < 1e-5
