"""Tests for `WRK-106` / `SPEC-096`: Non-Destructive Audio Clip Time-Stretch, Pitch-Shift & Live BPM Fit."""
from __future__ import annotations

from pathlib import Path
import time

import numpy as np
import pytest

from engine.audio_io import read_audio_file, stretch_audio_buffer
from ui.gesso_app import GessoStudioApp, _import_gesso


def _dominant_freq_hz(mono: np.ndarray, sr: int) -> float:
    seg = mono[len(mono) // 6 : (len(mono) * 5) // 6]
    spec = np.abs(np.fft.rfft(seg * np.hanning(len(seg))))
    freqs = np.fft.rfftfreq(len(seg), d=1.0 / float(sr))
    return float(freqs[int(np.argmax(spec))])


def test_wrk106_pos01_neg01_dsp_pv_wsola_tape_pitch_stereo_and_bounds() -> None:
    """SPEC-096 POS-01 & NEG-01: Stereo phase-locked PV, transient-preserving WSOLA, Tape varispeed & fail-closed bounds."""
    sr = 48000
    t = np.arange(sr * 2, dtype=np.float64) / float(sr)
    # Stereo asymmetric 440 Hz tone (L louder than R to verify stereo image preservation)
    s_l = 0.60 * np.sin(2.0 * np.pi * 440.0 * t)
    s_r = 0.20 * np.sin(2.0 * np.pi * 440.0 * t)
    stereo = np.stack([s_l, s_r], axis=1).astype(np.float32)

    # 1. PV half-speed stretch (rate=0.5 -> 2x duration, pitch preserved @ 440 Hz, stereo L/R balance preserved)
    t0 = time.perf_counter()
    slow = stretch_audio_buffer(stereo, sr, rate=0.5, semitones=0.0, mode="pv", fade_ms=5.0)
    elapsed_ms = (time.perf_counter() - t0) * 1000.0
    assert slow.shape == (sr * 4, 2)
    assert np.all(np.isfinite(slow))
    assert abs(_dominant_freq_hz(slow[:, 0], sr) - 440.0) < 8.0
    l_rms = float(np.sqrt(np.mean(slow[sr : 3 * sr, 0] ** 2)))
    r_rms = float(np.sqrt(np.mean(slow[sr : 3 * sr, 1] ** 2)))
    assert abs((l_rms / max(r_rms, 1e-6)) - 3.0) < 0.25, f"Stereo L/R balance drifted: {l_rms / r_rms:.2f}"
    assert elapsed_ms < 1200.0, f"PV stretch too slow ({elapsed_ms:.1f} ms)"

    # 2. PV independent pitch-shift (+7 semitones = perfect fifth ~659.25 Hz, exact duration unchanged)
    fifth = stretch_audio_buffer(stereo, sr, rate=1.0, semitones=7.0, mode="pv", fade_ms=5.0)
    assert fifth.shape == stereo.shape
    f_dom = _dominant_freq_hz(fifth[:, 0], sr)
    cents = 1200.0 * np.log2(f_dom / (440.0 * (2.0 ** (7.0 / 12.0))))
    assert abs(cents) < 20.0, f"Pitch accuracy off by {cents:.1f} cents (got {f_dom:.1f} Hz)"

    # 3. WSOLA percussive drum-pulse time-stretch (rate=1.25 -> 1.6s, crisp transients preserved)
    drums = np.zeros((sr * 2, 2), dtype=np.float32)
    for beat_i in range(4):
        p = int(beat_i * 0.5 * sr)
        tt = np.arange(2400, dtype=np.float64) / float(sr)
        hit = (0.85 * np.exp(-tt / 0.015) * np.sin(2.0 * np.pi * 110.0 * tt)).astype(np.float32)
        drums[p : p + len(hit), 0] += hit
        drums[p : p + len(hit), 1] += hit
    w_fast = stretch_audio_buffer(drums, sr, rate=1.25, semitones=0.0, mode="wsola", fade_ms=5.0)
    assert w_fast.shape == (int(round(sr * 2 / 1.25)), 2)
    assert float(np.max(np.abs(w_fast))) > 0.45

    # 4. Tape varispeed (-12 semitones -> 2x length, half pitch ~220 Hz)
    tape = stretch_audio_buffer(stereo, sr, rate=1.0, semitones=-12.0, mode="tape", fade_ms=5.0)
    assert tape.shape == (sr * 4, 2)
    assert abs(_dominant_freq_hz(tape[:, 0], sr) - 220.0) < 6.0

    # NEG-01: Fail-closed invalid parameters
    with pytest.raises(ValueError):
        stretch_audio_buffer(np.zeros((0, 2), dtype=np.float32), sr)
    with pytest.raises(ValueError):
        stretch_audio_buffer(stereo, sr, rate=0.1)
    with pytest.raises(ValueError):
        stretch_audio_buffer(stereo, sr, rate=5.0)
    with pytest.raises(ValueError):
        stretch_audio_buffer(stereo, sr, semitones=30.0)
    with pytest.raises(ValueError):
        stretch_audio_buffer(stereo, sr, mode="invalid_mode")


def test_wrk106_pos02_neg01_provenance_take_stretch_bpm_fit_recompute_and_ui(tmp_path: Path) -> None:
    """SPEC-096 POS-02 & NEG-01: `take.stretch` live BPM DAG linkage, stale recompute, immutability guard & UI strip."""
    sr = 48000
    t = np.arange(int(2.5 * sr), dtype=np.float64) / float(sr)
    loop_pcm = np.stack([
        0.55 * np.sin(2.0 * np.pi * 330.0 * t),
        0.55 * np.sin(2.0 * np.pi * 330.0 * t),
    ], axis=1).astype(np.float32)

    gesso = _import_gesso()
    with GessoStudioApp(
        tmp_path / "wrk106_proj",
        clean_starter=False,
        enable_audio=False,
        start_audio_device=False,
        auto_sync_external=False,
    ) as studio:
        g = studio.controller.graph
        sha, _ = studio.controller.blob_store.put_audio(loop_pcm, sr)
        src = g.create_node(
            "realization",
            {
                "audio_sha256": sha,
                "sample_rate": sr,
                "duration_sec": 2.5,
                "section_name": "Imported Loop",
            },
            name="Imported Loop",
            label="Imported Loop",
        )
        studio.controller._save()

        # 1. Fit 2.5s loop to 1 bar @ 120 BPM (target = 2.0s) with live `#project.bpm` linkage
        r_fit = studio.run_command(f"take.stretch {src.id} fit_bars=1 mode=wsola")
        assert r_fit.ok, r_fit.summary
        fit_id = str(r_fit.data["node"]["id"])
        fit_node = g.get(fit_id)
        assert fit_node.origin is not None
        assert fit_node.origin.command == "take.stretch"
        assert "take" in fit_node.origin.inputs and "bpm" in fit_node.origin.inputs
        assert float(fit_node.payload["duration_sec"]) == pytest.approx(2.0, abs=0.02)

        # NEG-01: Immutable derived take refuses in-place `as_new=false` until thawed
        r_bad = studio.run_command(f"take.stretch {fit_id} rate=1.1 as_new=false")
        assert not r_bad.ok
        assert "thaw" in r_bad.summary.lower() or "immutable" in r_bad.summary.lower()

        # 2. Change `#project.bpm` 120 -> 150 -> `fit_node` becomes STALE; recompute re-stretches to 1.60s!
        r_bpm = studio.run_command("bpm 150")
        assert r_bpm.ok
        assert g.is_stale(fit_id) is True

        r_rec = studio.run_command(f"node.recompute {fit_id}")
        assert r_rec.ok, r_rec.summary
        assert g.is_stale(fit_id) is False
        fit_after = g.get(fit_id)
        assert float(fit_after.payload["duration_sec"]) == pytest.approx(1.60, abs=0.02)
        arr_after, _ = read_audio_file(studio.controller.blob_store.path_for(fit_after.payload["audio_sha256"]))
        assert abs((len(arr_after) / float(sr)) - 1.60) < 0.02

        # 3. Undo reverts recompute cleanly
        assert studio.run_command("undo").ok

        # 4. Take Editor UI strip renders cleanly at 1280x720 and 1024x720 with zero overlap
        studio.run_command(f"view.focus {fit_id} open_editor=true")
        for ww, hh in ((1280, 720), (1024, 720)):
            with gesso.HeadlessSession(studio.notebook, ww, hh, software=True) as ui:
                studio._render_studio(studio.notebook.ctx)
                ui.apply(studio.notebook.build_update_messages())
                wmap = {w.id: w.rect for w in studio.notebook._widgets if getattr(w, "rect", None)}
                for wid in (
                    "btn_take_rate_dec",
                    "btn_take_rate_inc",
                    "btn_take_pitch_dec",
                    "btn_take_pitch_inc",
                    "take_stretch_mode_sel",
                    "btn_take_stretch",
                    "take_fit_bars_sel",
                    "btn_take_fit_bpm",
                ):
                    assert wid in wmap, f"Missing widget {wid} at {ww}x{hh}"
                st_r = wmap["btn_take_stretch"]
                dd_r = wmap["take_fit_bars_sel"]
                assert st_r[0] + st_r[2] < dd_r[0], f"Stretch btn ({st_r}) overlaps fit bars ({dd_r}) at {ww}x{hh}"
                Path(f"/tmp/wrk106_take_stretch_{ww}x{hh}.png").write_bytes(ui.render_png())

        # Click pitch +2 and Stretch button on derived take -> derives live child cleanly!
        studio.notebook.handle_event({"type": "widget_event", "id": "btn_take_pitch_inc", "kind": "button"})
        studio.notebook.handle_event({"type": "widget_event", "id": "btn_take_pitch_inc", "kind": "button"})
        assert studio._take_ed_stretch_st == 2
        before_n = len(g.nodes(kind="realization"))
        studio.notebook.handle_event({"type": "widget_event", "id": "btn_take_stretch", "kind": "button"})
        assert len(g.nodes(kind="realization")) == before_n + 1
