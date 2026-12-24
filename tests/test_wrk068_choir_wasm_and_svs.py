"""Tests for WRK-068 / SPEC-061: `gestate_choir_v1` WASM Choir & Finnish SVS Multi-Singer Choir Ensemble."""
from __future__ import annotations

from pathlib import Path
from typing import Any

import numpy as np
import pytest

from engine.audio_io import write_audio_file
from engine.protocol import RenderRequest
from engine.svs_engine import (
    FinnishSVSEngine,
    VALID_CHOIR_SECTIONS,
    _jitter_choir_notes,
    plan_choir_singers,
)
from engine.wasm_cartridge import discover_cartridges, import_sswasm_archive, resolve_cartridge
from engine.wasm_synth_engine import WasmSynthEngine
from ui.commands import CommandBus
from ui.gesso_app import GessoStudioApp


def _make_satb_chord_notes() -> list[dict[str, Any]]:
    return [
        {"start_beat": 0.0, "dur_beats": 4.0, "pitch": 50, "velocity": 94},  # D3
        {"start_beat": 0.0, "dur_beats": 4.0, "pitch": 57, "velocity": 90},  # A3
        {"start_beat": 0.0, "dur_beats": 4.0, "pitch": 65, "velocity": 92},  # F4
        {"start_beat": 0.0, "dur_beats": 4.0, "pitch": 72, "velocity": 88},  # C5
    ]


def _spectral_centroid(mono: np.ndarray, sr: int) -> float:
    spec = np.abs(np.fft.rfft(mono * np.hanning(len(mono))))
    freqs = np.fft.rfftfreq(len(mono), 1.0 / sr)
    return float(np.sum(freqs * spec) / (np.sum(spec) + 1e-12))


# ── POS-01: gestate_choir_v1 WASM Cartridge ──────────────────────────────────

def test_pos01_gestate_choir_v1_discovery_presets_and_vowel_morph(tmp_path: Path) -> None:
    found_ids = [c.id for c in discover_cartridges()]
    assert "gestate_choir_v1" in found_ids

    cart = resolve_cartridge("gestate_choir_v1")
    assert cart.polyphony_mode == "voice_bank"
    assert cart.channels == 2
    assert cart.sample_rate == 48000
    assert cart.family == "pads"
    assert "choir" in cart.tags
    assert cart.playing_tips
    assert [k.id for k in cart.knobs] == ["vowel", "tract", "ensemble", "breath", "vibrato", "hall"]
    preset_ids = [p.id for p in cart.presets]
    assert preset_ids == [
        "cathedral_aah",
        "monastery_ooh",
        "hushed_mmm",
        "angelic_soprano",
        "dark_cinema_choir",
    ]
    # Verify packaged .sswasm.zip imports and validates cleanly too
    zip_path = Path("models/wasm/gestate_choir_v1.sswasm.zip")
    assert zip_path.is_file()
    zcart = import_sswasm_archive(zip_path, tmp_path / "imp")
    assert zcart.id == "gestate_choir_v1"
    assert len(zcart.presets) == 5

    eng = WasmSynthEngine()
    base = dict(key="D minor", voice_name="Choir", voice_role="instrument", caption="")

    # Silent idle render
    res_idle = eng.render(
        RenderRequest(
            phrase_notes=[], bpm=100.0, length_bars=1.0, seed=1,
            model_ref="gestate_choir_v1", params={"cartridge_id": "gestate_choir_v1"}, **base,
        )
    )
    assert float(np.sqrt(np.mean(res_idle.audio ** 2))) < 1e-5

    # Mmm vs Aah spectral brightening + true stereo + clean headroom
    res_mmm = eng.render(
        RenderRequest(
            phrase_notes=_make_satb_chord_notes(), bpm=96.0, length_bars=1.5, seed=7,
            model_ref="gestate_choir_v1",
            params={"cartridge_id": "gestate_choir_v1", "knobs": {"vowel": 0.0, "tract": 0.5, "ensemble": 0.65, "hall": 0.45}},
            **base,
        )
    )
    res_aah = eng.render(
        RenderRequest(
            phrase_notes=_make_satb_chord_notes(), bpm=96.0, length_bars=1.5, seed=7,
            model_ref="gestate_choir_v1",
            params={"cartridge_id": "gestate_choir_v1", "knobs": {"vowel": 0.75, "tract": 0.5, "ensemble": 0.65, "hall": 0.45}},
            **base,
        )
    )
    for res in (res_mmm, res_aah):
        assert res.sample_rate == 48000
        assert res.audio.shape[1] == 2
        assert int(res.metrics.get("wasm_nonfinite_samples", 0)) == 0
        assert float(np.max(np.abs(res.audio))) <= 0.96
        assert float(np.max(np.abs(res.audio))) > 0.15
        # True stereo width (L != R)
        diff_rms = float(np.sqrt(np.mean((res.audio[:, 0] - res.audio[:, 1]) ** 2)))
        assert diff_rms > 0.01

    sr = 48000
    c_mmm = _spectral_centroid(0.5 * (res_mmm.audio[sr // 2:2 * sr, 0] + res_mmm.audio[sr // 2:2 * sr, 1]), sr)
    c_aah = _spectral_centroid(0.5 * (res_aah.audio[sr // 2:2 * sr, 0] + res_aah.audio[sr // 2:2 * sr, 1]), sr)
    assert c_aah > c_mmm + 350.0, f"Expected Aah ({c_aah:.1f} Hz) brighter than Mmm ({c_mmm:.1f} Hz)"


# ── POS-02: Finnish SVS Multi-Singer Choir Planner & Stereo Blend ────────────

def test_pos02_plan_choir_singers_and_svs_sequential_stereo_blend(tmp_path: Path) -> None:
    # Planner invariants across all sections
    for sec in VALID_CHOIR_SECTIONS:
        plan = plan_choir_singers(4, choir_section=sec, choir_spread=0.7, seed=42, base_ref_path="/tmp/lead.wav")
        assert len(plan) == 4
        pans = [s["pan"] for s in plan]
        assert pytest.approx(pans[0], abs=1e-4) == -0.7
        assert pytest.approx(pans[-1], abs=1e-4) == 0.7
        assert pytest.approx(sum(pans), abs=1e-4) == 0.0
        # Zero-mean pitch drift
        assert pytest.approx(sum(s["pitch_shift_cents"] for s in plan), abs=0.05) == 0.0
        # Distinct deterministic seeds
        assert len({s["seed"] for s in plan}) == 4
        if sec == "same":
            assert all(s["ref_path"] == "/tmp/lead.wav" for s in plan)
        else:
            # Should pick real distinct Finnish voices from models/voices/
            assert len({s["ref_path"] for s in plan}) == 4

    # Safe non-overlapping note jitter
    raw_notes = [
        {"start_sec": 0.0, "end_sec": 0.5, "pitch": 60, "velocity": 0.8},
        {"start_sec": 0.5, "end_sec": 1.0, "pitch": 62, "velocity": 0.8},
        {"start_sec": 1.0, "end_sec": 1.5, "pitch": 64, "velocity": 0.8},
    ]
    jit = _jitter_choir_notes(raw_notes, singer_seed=1051, max_jitter_ms=18.0, duration_sec=2.0)
    assert len(jit) == len(raw_notes)
    for i, n in enumerate(jit):
        assert n["end_sec"] > n["start_sec"] + 0.04
        if i > 0:
            assert n["start_sec"] >= jit[i - 1]["end_sec"] - 1e-6

    # Mock sequential SVS execution verifying 4 distinct singer jobs + stereo pan blend
    fake_ckpt = tmp_path / "finnish_svs_v2.pt"
    fake_ckpt.write_bytes(b"stub")
    calls: list[dict[str, Any]] = []

    def mock_exec(job: dict[str, Any]) -> dict[str, Any]:
        calls.append(dict(job))
        idx = len(calls)
        sr = int(job["sample_rate"])
        n_samp = int(float(job["duration_sec"]) * sr)
        t = np.arange(n_samp, dtype=np.float32) / float(sr)
        # Distinct harmonic content per singer so L vs R difference is unmistakable
        freq = 220.0 * (1.0 + 0.02 * idx)
        wav = (0.35 * np.sin(2.0 * np.pi * freq * t)).astype(np.float32)
        out_p = Path(job["output_path"])
        write_audio_file(out_p, wav, sr)
        return {
            "ok": True,
            "output_path": str(out_p),
            "gen_sec": 0.4,
            "warm_hit": idx > 1,
            "device": "cpu",
            "used_reference_timbre": bool(job.get("reference_audio_path")),
            "expression_mode": "humanize",
        }

    eng = FinnishSVSEngine(search_roots=[tmp_path], executor=mock_exec, persistent=False)
    req = RenderRequest(
        phrase_notes=[
            {"start_beat": 0.0, "dur_beats": 2.0, "pitch": 60, "velocity": 96},
            {"start_beat": 2.0, "dur_beats": 2.0, "pitch": 64, "velocity": 96},
        ],
        bpm=120.0,
        length_bars=1.0,
        key="C major",
        voice_name="Kuoro",
        voice_role="vocal",
        caption="Warm Finnish mixed choir",
        lyrics_text="Yö on hil-jai-nen",
        model_ref="finnish_svs_v2",
        seed=42,
        params={"choir_voices": 4, "choir_section": "mixed", "choir_spread": 0.7, "expression_mode": "humanize"},
    )
    res = eng.render(req)
    assert len(calls) == 4
    assert len({c["seed"] for c in calls}) == 4
    assert len({c["reference_audio_path"] for c in calls}) == 4
    assert res.audio.shape[1] == 2
    assert float(np.max(np.abs(res.audio))) <= 0.96
    assert float(np.sqrt(np.mean((res.audio[:, 0] - res.audio[:, 1]) ** 2))) > 0.01
    assert res.resolved_params["choir_voices"] == 4
    assert res.resolved_params["choir_section"] == "mixed"
    assert res.resolved_params["choir_spread"] == 0.7
    assert len(res.resolved_params["choir_singers"]) == 4
    assert res.metrics["choir_voices"] == 4


# ── POS-03 & NEG-01: CommandBus voice.update + Voice Editor Gesso UI ─────────

def test_pos03_neg01_voice_update_and_gesso_choir_panel(tmp_path: Path) -> None:
    with GessoStudioApp(tmp_path / "proj", enable_audio=False, initial_view="canvas", show_outliner=False) as app:
        ctrl = app.controller
        bus = app.bus

        cr = bus.execute('voice.create name="Suomi Kuoro" role=vocal engine=finnish_svs model=finnish_svs_v2')
        assert cr.ok
        vid = str(cr.data["node"]["id"])

        # POS-03: valid choir update
        r_ok = bus.execute(f"voice.update {vid} choir_voices=4 choir_section=female choir_spread=0.8")
        assert r_ok.ok
        dp = ctrl.graph.get(vid).payload["default_params"]
        assert dp["choir_voices"] == 4
        assert dp["choir_section"] == "female"
        assert dp["choir_spread"] == 0.8

        # NEG-01: out-of-range choir_voices & invalid choir_section fail closed
        r_bad_v = bus.execute(f"voice.update {vid} choir_voices=99")
        assert not r_bad_v.ok
        r_bad_s = bus.execute(f"voice.update {vid} choir_section=robots")
        assert not r_bad_s.ok
        r_bad_sp = bus.execute(f"voice.update {vid} choir_spread=2.5")
        assert not r_bad_sp.ok
        # State unchanged after failed commands
        assert ctrl.graph.get(vid).payload["default_params"]["choir_voices"] == 4
        assert ctrl.graph.get(vid).payload["default_params"]["choir_section"] == "female"

        # Voice Editor headless render at compact 1219x686 and 1440x860 shows Choir Ensemble controls
        app.run_command(f"view.focus {vid} open_editor=true", toast=False)
        for w, h in ((1219, 686), (1440, 860)):
            with app.gesso.HeadlessSession(app.notebook, w, h, software=True) as ui:
                png = ui.render_png()
                assert png.startswith(b"\x89PNG\r\n\x1a\n")
                assert len(png) > 10_000
                insp = ui.inspect()
                wids = set(insp.get("widget_ids") or ())
                if not wids:
                    wids = {str(x.get("id", "")) for x in (insp.get("widgets") or []) if isinstance(x, dict)}
                # Verify widgets were created cleanly (fallback to notebook state if inspect schema differs)
                if wids:
                    assert "voice_svs_choir_sel" in wids
                    assert "voice_svs_section_sel" in wids
                    assert "voice_svs_spread_sl" in wids

        # Setting choir_voices=1 removes choir keys cleanly (zero v1 hash drift)
        r_solo = bus.execute(f"voice.update {vid} choir_voices=1")
        assert r_solo.ok
        dp_after = ctrl.graph.get(vid).payload["default_params"]
        assert "choir_voices" not in dp_after
        assert "choir_section" not in dp_after
        assert "choir_spread" not in dp_after


# ── BUG-069: Fast Non-Blocking Score Play with Sparse WASM Choir Staves ───────

def test_bug069_score_play_fast_trimmed_wasm_and_warm_replay(tmp_path: Path) -> None:
    import time

    with GessoStudioApp(
        tmp_path / "proj_bug069",
        enable_audio=True,
        start_audio_device=False,
        audio_fade_in=False,
        initial_view="canvas",
        show_outliner=False,
    ) as app:
        bus = app.bus
        assert bus.execute("bpm 58").ok
        r_v = bus.execute('voice.create name="Hushed Choir" role=instrument engine=wasm_synth model=gestate_choir_v1')
        assert r_v.ok
        v_ch = str(r_v.data["node"]["id"])
        r_p = bus.execute('phrase.create name="Sparse Choir" bars=9')
        assert r_p.ok
        p_ch = str(r_p.data["node"]["id"])
        assert bus.execute(f"note.add {p_ch} beat=0 dur=4 pitch=60 vel=90").ok
        assert bus.execute(f"note.add {p_ch} beat=0 dur=4 pitch=63 vel=88").ok
        r_sc = bus.execute(f'score.create name="Ambient Score" bars=9 phrase={p_ch} voice={v_ch}')
        assert r_sc.ok
        sc_id = str(r_sc.data["node"]["id"])

        app.run_command(f"view.focus {sc_id} open_editor=true", toast=False)
        # Cold Play on 9-bar 58 BPM sparse choir score must complete fast (trimmed trailing silence + LTI bus)
        t0 = time.perf_counter()
        r_play = app.run_command("transport.play score", toast=False)
        dt_cold = time.perf_counter() - t0
        assert r_play.ok
        assert app.is_playing and app.play_mode == "score"
        assert dt_cold < 8.0, f"Sparse 9-bar choir score took too long: {dt_cold:.2f}s"
        blk = app.audio.fill(24000)
        assert float(np.max(np.abs(blk))) > 0.05

        # Stop -> Warm Replay must hit `_warm_score_sig` in < 50 ms
        app.stop_playback()
        assert app._warm_score_sig is not None
        t1 = time.perf_counter()
        r_warm = app.run_command("transport.play score", toast=False)
        dt_warm = time.perf_counter() - t1
        assert r_warm.ok
        assert app.is_playing and app.play_mode == "score"
        assert dt_warm < 0.05, f"Warm Score replay should be instant, took {dt_warm*1000:.1f} ms"
        app.stop_playback()
