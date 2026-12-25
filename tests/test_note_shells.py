"""Offline unit & headless UI tests for SPEC-026: Composable Note Shells & Lead-In/Tail-Out Note Slides."""
from __future__ import annotations

from pathlib import Path
import numpy as np
import pytest

from core import (
    PayloadValidationError,
    ProvenanceGraph,
    apply_note_shell,
    find_note_shell,
    note_shell_badges,
    remove_note_shell,
    toggle_note_shell,
)
from engine.gesture_engine import _deterministic_physics_fallback
from engine.gesture_schema import GestureStream, ScoreNote
from engine.protocol import GuideSynthEngine, RenderRequest, phrase_notes_to_guide_notes
from engine.stem_planner import rasterize_midi_roll
from engine.svs_planner import plan_phrase_frames
from engine.wasm_synth_engine import apply_shells_to_gesture_stream


def _dominant_hz(stereo: np.ndarray, sr: int) -> float:
    mono = stereo.mean(axis=1).astype(np.float64)
    if len(mono) < 64:
        return 0.0
    win = np.hanning(len(mono))
    spec = np.abs(np.fft.rfft(mono * win))
    freqs = np.fft.rfftfreq(len(mono), 1.0 / sr)
    mask = (freqs >= 60.0) & (freqs <= 2000.0)
    idx = int(np.argmax(spec[mask]))
    return float(freqs[mask][idx])


# ---------------------------------------------------------------------------
# POS-01 & NEG-01: Canonical Schema, Stacking, Exclusivity & Hash Parity
# ---------------------------------------------------------------------------


def test_pos01_and_neg01_note_shell_stacking_exclusivity_and_validation() -> None:
    g = ProvenanceGraph()
    base_notes = [{"start_beat": 0, "dur_beats": 2, "pitch": 69, "velocity": 96}]
    ph = g.create_node("phrase", {"name": "Violin", "length_bars": 2, "notes": base_notes}, name="Violin")
    orig_hash = ph.content_hash
    assert "shells" not in ph.payload["notes"][0]

    # Stack 4 distinct-group shells: slide (pitch) + vibrato + volume (level) + swell (dynamics)
    sh = apply_note_shell([], "slide", in_st=-3.0, in_beats=0.5, out_st=-2.0, out_beats=0.5)
    sh = apply_note_shell(sh, "vibrato", depth_cents=45.0, rate_hz=6.0)
    sh = apply_note_shell(sh, "volume", gain_db=3.5)
    sh = apply_note_shell(sh, "swell", peak_pos=0.7, min_gain=0.2)
    assert [s["type"] for s in sh] == ["slide", "vibrato", "volume", "swell"]
    assert note_shell_badges(sh) == "↗∿♪◊"

    # Applying `accent` replaces `swell` (same `dynamics` group) while preserving the stacked shells!
    sh2 = apply_note_shell(sh, "accent", boost=1.4)
    assert [s["type"] for s in sh2] == ["slide", "vibrato", "volume", "accent"]

    # Toggling `vibrato` removes only `vibrato`
    sh3 = toggle_note_shell(sh2, "vibrato")
    assert [s["type"] for s in sh3] == ["slide", "volume", "accent"]

    # Clearing all shells omits `shells` and restores exact original phrase content hash!
    p_ed = ph.payload_copy()
    p_ed["notes"][0]["shells"] = sh3
    g.update_node(ph.id, p_ed)
    assert g.get(ph.id).content_hash != orig_hash

    p_clean = g.get(ph.id).payload_copy()
    p_clean["notes"][0]["shells"] = remove_note_shell(remove_note_shell(remove_note_shell(sh3, "slide"), "volume"), "accent")
    g.update_node(ph.id, p_clean)
    assert "shells" not in g.get(ph.id).payload["notes"][0]
    assert g.get(ph.id).content_hash == orig_hash

    # NEG-01: Unknown shell type or duplicate group rejected
    with pytest.raises(PayloadValidationError):
        g.create_node(
            "phrase",
            {"name": "Bad1", "length_bars": 1, "notes": [{"start_beat": 0, "dur_beats": 1, "pitch": 60, "shells": [{"type": "laser"}]}]},
        )
    with pytest.raises(PayloadValidationError):
        g.create_node(
            "phrase",
            {
                "name": "Bad2",
                "length_bars": 1,
                "notes": [
                    {
                        "start_beat": 0,
                        "dur_beats": 1,
                        "pitch": 60,
                        "shells": [{"type": "swell"}, {"type": "staccato"}],
                    }
                ],
            },
        )


# ---------------------------------------------------------------------------
# POS-02: Engine Integration (GuideSynth, WASM GestureStream, SVS, StemSynth)
# ---------------------------------------------------------------------------


def test_pos02_note_shells_across_guide_wasm_svs_and_stem_engines() -> None:
    sr = 48000
    bpm = 120.0  # 0.5 s / beat -> 4 beats = 2.0 s
    plain_note = {"start_beat": 0, "dur_beats": 4, "pitch": 69, "velocity": 96}  # A4 = 440 Hz
    slid_note = {
        "start_beat": 0,
        "dur_beats": 4,
        "pitch": 69,
        "velocity": 96,
        "shells": [
            {"type": "slide", "in_st": -5.0, "in_beats": 1.0, "out_st": 3.0, "out_beats": 1.0, "curve": "linear"},
            {"type": "volume", "gain_db": 4.0},
        ],
    }

    # 1. GuideSynth: start F0 < 400 Hz (sliding up from E4=329.6 Hz), middle ~440 Hz, tail > 470 Hz (sliding to C5=523 Hz)
    eng = GuideSynthEngine()
    res_plain = eng.render(RenderRequest((plain_note,), 1.0, bpm, "A minor", "G", "instrument", ""))
    res_slid = eng.render(RenderRequest((slid_note,), 1.0, bpm, "A minor", "G", "instrument", ""))

    hz_start = _dominant_hz(res_slid.audio[int(0.02 * sr) : int(0.18 * sr)], sr)
    hz_mid = _dominant_hz(res_slid.audio[int(0.80 * sr) : int(1.20 * sr)], sr)
    hz_end = _dominant_hz(res_slid.audio[int(1.80 * sr) : int(1.98 * sr)], sr)
    assert hz_start < 395.0, f"Expected lead-in slide below 395 Hz, got {hz_start:.1f} Hz"
    assert 430.0 <= hz_mid <= 450.0, f"Expected middle pitch near 440 Hz, got {hz_mid:.1f} Hz"
    assert hz_end > 475.0, f"Expected tail-out slide above 475 Hz, got {hz_end:.1f} Hz"
    # Volume shell (+4 dB) increases RMS over plain note
    rms_plain = float(np.sqrt(np.mean(res_plain.audio.astype(np.float64) ** 2)))
    rms_slid = float(np.sqrt(np.mean(res_slid.audio.astype(np.float64) ** 2)))
    assert rms_slid > rms_plain * 1.30

    # 2. WASM GestureStream: `slide` modifies nominal_midi directly (allowing full ±5st / ±3st glide!)
    g_notes, dur = phrase_notes_to_guide_notes([slid_note], bpm=bpm, length_bars=1.0)
    sc_notes = [ScoreNote(n.start_sec, n.end_sec, n.pitch, n.velocity) for n in g_notes]
    curves, nom_midi = _deterministic_physics_fallback(sc_notes, dur, style="bowed_strings", intensity=0.7, expression_strength=1.0)
    base_stream = GestureStream(curves=curves, nominal_midi=nom_midi, notes=tuple(sc_notes), style="bowed_strings", bpm=bpm)
    shelled_stream = apply_shells_to_gesture_stream(base_stream, g_notes, bpm=bpm)
    assert float(shelled_stream.nominal_midi[1]) < 65.5  # near 64 (E4) at start
    assert 68.5 <= float(shelled_stream.nominal_midi[100]) <= 69.5  # A4 at middle (1.0s)
    assert float(shelled_stream.nominal_midi[196]) > 71.0  # near 72 (C5) at tail

    # 3. SVS 2.0 Planner: `f0_hz` follows lead-in & tail-out slide and `energy` reflects volume shell
    svs_plain = plan_phrase_frames([plain_note], "aa", duration_sec=2.0, bpm=bpm, humanize=0.0)
    svs_slid = plan_phrase_frames([slid_note], "aa", duration_sec=2.0, bpm=bpm, humanize=0.0)
    voiced_idx = np.where(svs_slid.uv_mask > 0.5)[0]
    assert len(voiced_idx) > 40
    assert float(svs_slid.f0_hz[voiced_idx[1]]) < 385.0
    assert 430.0 <= float(svs_slid.f0_hz[voiced_idx[len(voiced_idx) // 2]]) <= 450.0
    assert float(svs_slid.f0_hz[voiced_idx[-2]]) > 475.0
    assert float(np.mean(svs_slid.energy[voiced_idx])) > float(np.mean(svs_plain.energy[voiced_idx])) * 1.25

    # 4. Stem Synth Planner: `staccato` shortens active frames cleanly
    stac_note = {
        "start_beat": 0,
        "dur_beats": 4,
        "pitch": 69,
        "velocity": 96,
        "shells": [{"type": "staccato", "gate": 0.40}],
    }
    stem_plain = rasterize_midi_roll([plain_note], duration_sec=2.0, bpm=bpm)
    stem_stac = rasterize_midi_roll([stac_note], duration_sec=2.0, bpm=bpm)
    assert float(np.sum(stem_stac.active_mask)) < float(np.sum(stem_plain.active_mask)) * 0.50


# ---------------------------------------------------------------------------
# POS-03: Headless UI — Zero-Collision Plain Notes, Shell Toggles & Slide Handle Drag
# ---------------------------------------------------------------------------


def test_pos03_headless_note_shell_ui_zero_collision_and_slide_handle_drag(tmp_path: Path) -> None:
    from ui.gesso_app import GessoStudioApp, KEY_RAIL_W, PR_HEADER_H, PR_RULER_H, VISIBLE_PITCH_ROWS

    app = GessoStudioApp(tmp_path / "shell_proj", enable_audio=True, start_audio_device=False, audio_fade_in=False)
    try:
        ph = app._active_phrase()
        assert ph is not None
        p = ph.payload_copy()
        p["length_bars"] = 2
        p["notes"] = [
            {"start_beat": 0, "dur_beats": 2, "pitch": 69, "velocity": 96},
            {"start_beat": 2, "dur_beats": 2, "pitch": 72, "velocity": 100},
        ]
        app.controller.update_node(ph.id, {"payload": p})
        app.pr_top_pitch = 78
        app.selected_note_indices = {0}

        with app.gesso.HeadlessSession(app.notebook, 1280, 760, software=True) as ui:
            def _sync() -> None:
                ui.apply(app.notebook.build_update_messages())

            _sync()

            # 1. Plain note has ZERO slide handles!
            grid_h = app._pr_grid_h()
            row_h = max(12.0, grid_h / VISIBLE_PITCH_ROWS)
            notes = list(app._active_phrase().payload["notes"])
            assert app._slide_handle_coords(notes[0], row_h, grid_h) is None
            nx = KEY_RAIL_W + (0.0 - app.pr_left_beat) * app.pr_px_per_beat
            ny = (app.pr_top_pitch - 69) * row_h + row_h * 0.5
            hit_plain = app._hit_test_note(notes, nx + 2.0, ny)
            assert hit_plain == (0, "move")  # NOT slide_in!

            # 2. Click shell buttons (via real screen coords) to stack Slide + Vibrato + Volume + Swell on Note 0
            def _click_widget(wid: str) -> None:
                doc = next(m["doc"] for m in reversed(app.notebook.build_update_messages()) if "doc" in m)
                wmap = {w["id"]: w["rect"] for w in doc.get("widgets", [])}
                assert wid in wmap, f"Widget {wid} not rendered (available: {sorted(wmap)})"
                x, y, w, h = wmap[wid]
                ui.click(x + w * 0.5, y + h * 0.5)
                _sync()

            for wid in ("btn_shell_slide", "btn_shell_vibrato", "btn_shell_volume", "btn_shell_swell"):
                _click_widget(wid)
            sh_n0 = app._active_phrase().payload["notes"][0].get("shells") or []
            assert [s["type"] for s in sh_n0] == ["slide", "vibrato", "volume", "swell"]

            # 3. Now Note 0 exposes draggable `slide_in` and `slide_out` diamond handles!
            coords = app._slide_handle_coords(app._active_phrase().payload["notes"][0], row_h, grid_h)
            assert coords is not None
            (hin_x, hin_y), (hout_x, hout_y), _, _, _ = coords
            assert app._hit_test_note(app._active_phrase().payload["notes"], hin_x, hin_y) == (0, "slide_in")
            assert app._hit_test_note(app._active_phrase().payload["notes"], hout_x, hout_y) == (0, "slide_out")

            # Drag right `slide_out` diamond handle downward by 3 semitones!
            px, py, _pw, _ph = app._pr_rect
            sx0, sy0 = px + hout_x, py + PR_HEADER_H + PR_RULER_H + hout_y
            sx1, sy1 = sx0 - 10.0, sy0 + 3.0 * row_h
            ui.drag((sx0, sy0), (sx1, sy1), steps=6)
            _sync()

            sl_after = find_note_shell(app._active_phrase().payload["notes"][0].get("shells"), "slide")
            assert sl_after is not None
            assert float(sl_after["out_st"]) <= -2.0, f"Expected downward tail slide (out_st <= -2.0), got {sl_after}"

            # Dress Note 1 with slide + tremolo + accent for a rich visual verification screenshot!
            app.run_command(f"note.set_slide {ph.id} idx=1 in_st=2.0 in_beats=0.5 out_st=-4.0 out_beats=0.6")
            app.run_command(f"note.set_shell {ph.id} idx=1 type=tremolo")
            app.run_command(f"note.set_shell {ph.id} idx=1 type=accent")
            _sync()

            # Verify live melody playback renders shelled audio cleanly!
            app._sync_audio_for_melody()
            assert app.audio is not None
            app.audio.playing = True
            app.audio.advancing = True
            live_pcm = app.audio.fill(8192)
            assert float(np.sqrt(np.mean(live_pcm.astype(np.float64) ** 2))) > 0.02

            # Save PNG for visual inspection
            out_png = Path("/tmp/note_shells_piano_roll.png")
            out_png.write_bytes(ui.render_png())
            assert out_png.stat().st_size > 5000

            # Undo restores previous state cleanly
            assert app.run_command("undo").ok
            assert find_note_shell(app._active_phrase().payload["notes"][1].get("shells"), "accent") is None
    finally:
        app.close()


# ---------------------------------------------------------------------------
# POS-04: StemSynthEngine Time-Preserving Pitch-Contour DSP & Polyphonic Split
# ---------------------------------------------------------------------------


def test_pos04_stem_synth_slide_vibrato_dsp_and_polyphonic_split(tmp_path: Path) -> None:
    from engine.audio_io import write_audio_file
    from engine.guide_synth import GuideNote, render_notes_to_guide
    from engine.stem_engine import StemSynthEngine

    # Fake checkpoint + deterministic mock worker rendering clean flat-pitched notes (simulating stem_synth_v1)
    ckpt = tmp_path / "stem_synth_v1.pt"
    ckpt.write_bytes(b"fake-ckpt")
    worker_calls: list[dict] = []

    def _mock_worker(job: dict) -> dict:
        worker_calls.append(job)
        sr = int(job["sample_rate"])
        dur = float(job["core_duration_sec"]) + float(job.get("tail_sec", 0.0))
        # Render flat notes WITHOUT slides (just like stem_synth_v1's 88-key MIDI grid!)
        flat_notes = [
            GuideNote(
                start_sec=float(n["start_sec"]),
                end_sec=float(n["end_sec"]),
                pitch=int(n["pitch"]),
                velocity=float(n["velocity"]),
                shells=(),
            )
            for n in job["notes"]
        ]
        pcm = render_notes_to_guide(flat_notes, dur, sample_rate=sr)
        out_p = Path(job["output_path"])
        write_audio_file(out_p, pcm, sr)
        return {"ok": True, "output_path": str(out_p), "device": "mock"}

    eng = StemSynthEngine(search_roots=[tmp_path], executor=_mock_worker, persistent=False)
    sr = 48000
    bpm = 120.0

    # 1. Monophonic sliding violin note -> 1 worker pass + exact pitch-contour slide DSP!
    slid_a4 = {
        "start_beat": 0,
        "dur_beats": 4,
        "pitch": 69,  # A4 = 440 Hz
        "velocity": 100,
        "shells": [
            {"type": "slide", "in_st": -5.0, "in_beats": 1.0, "out_st": 3.0, "out_beats": 1.0, "curve": "linear"},
        ],
    }
    res_mono = eng.render(
        RenderRequest((slid_a4,), 1.0, bpm, "A minor", "Violin", "instrument", "violin", model_ref="stem_synth_v1", params={"tail_sec": 0.2})
    )
    assert len(worker_calls) == 1
    assert res_mono.metrics["shell_pitch_dsp"] is True
    assert res_mono.metrics["shell_split_poly"] is False
    # Verify shells were forwarded to worker job too!
    assert worker_calls[0]["notes"][0]["shells"][0]["type"] == "slide"

    hz_start = _dominant_hz(res_mono.audio[int(0.03 * sr) : int(0.18 * sr)], sr)
    hz_mid = _dominant_hz(res_mono.audio[int(0.80 * sr) : int(1.20 * sr)], sr)
    hz_end = _dominant_hz(res_mono.audio[int(1.80 * sr) : int(1.97 * sr)], sr)
    assert hz_start < 400.0, f"Expected StemSynth lead-in slide < 400 Hz, got {hz_start:.1f} Hz"
    assert 425.0 <= hz_mid <= 455.0, f"Expected StemSynth middle pitch ~440 Hz, got {hz_mid:.1f} Hz"
    assert hz_end > 475.0, f"Expected StemSynth tail-out slide > 475 Hz, got {hz_end:.1f} Hz"

    # 2. Polyphonic chord (plain C4 + overlapping sliding A4) -> automatic 2-pass split!
    worker_calls.clear()
    plain_c4 = {"start_beat": 0, "dur_beats": 4, "pitch": 60, "velocity": 96}
    res_poly = eng.render(
        RenderRequest((plain_c4, slid_a4), 1.0, bpm, "A minor", "Strings", "instrument", "strings", model_ref="stem_synth_v1", params={"tail_sec": 0.2})
    )
    assert len(worker_calls) == 2
    assert res_poly.metrics["shell_pitch_dsp"] is True
    assert res_poly.metrics["shell_split_poly"] is True
    assert len(res_poly.audio) == len(res_mono.audio)


def test_bug032_svs_engine_forwards_note_shells_in_worker_job(tmp_path: Path) -> None:
    from engine.svs_engine import FinnishSVSEngine

    ckpt = tmp_path / "finnish_svs_v2.pt"
    ckpt.write_bytes(b"fake-svs-ckpt")
    eng = FinnishSVSEngine(search_roots=[tmp_path], persistent=False)

    plain = {"start_beat": 0.0, "dur_beats": 2.0, "pitch": 67, "velocity": 100}
    slid = {
        "start_beat": 2.0,
        "dur_beats": 2.0,
        "pitch": 72,
        "velocity": 110,
        "shells": [
            {"type": "slide", "in_st": 0.0, "in_beats": 0.25, "out_st": 3.0, "out_beats": 1.0, "curve": "smooth"},
            {"type": "vibrato", "depth_cents": 38.0, "rate_hz": 6.0, "delay_frac": 0.15},
        ],
    }
    req = RenderRequest(
        phrase_notes=(plain, slid),
        length_bars=1.0,
        bpm=120.0,
        key="C minor",
        voice_name="Neito",
        voice_role="vocal",
        caption="",
        model_ref="finnish_svs_v2",
        lyrics_text="kiitos",
    )
    job, _model_name, _warns = eng.build_worker_job(req, output_path=tmp_path / "out.wav", duration_sec=2.0)
    assert "shells" not in job["notes"][0]
    assert len(job["notes"][1]["shells"]) == 2
    assert job["notes"][1]["shells"][0]["type"] == "slide"
    assert job["notes"][1]["shells"][0]["out_st"] == 3.0
    assert job["notes"][1]["shells"][1]["type"] == "vibrato"

    # End-to-end check: feeding job["notes"] straight into plan_phrase_frames shifts tail F0 upward!
    plan = plan_phrase_frames(job["notes"], "kiitos", duration_sec=2.0, bpm=120.0, humanize=0.0, vibrato_depth_cents=0.0)
    voiced = np.where(plan.uv_mask > 0.5)[0]
    assert len(voiced) > 20
    # Tail of note 2 (pitch 72 = C5 = 523 Hz, sliding +3 st -> D#5 = 622 Hz) rises cleanly above 580 Hz!
    assert float(np.max(plan.f0_hz[voiced[-10:]])) > 580.0


def test_bug078_voice_bank_wasm_volume_shells_apply_exact_db() -> None:
    """BUG-078: `volume` Note Shells apply exact dB attenuation/boost on `voice_bank` WASM synths (Acid 303)."""
    import math
    from engine.wasm_synth_engine import WasmSynthEngine

    eng = WasmSynthEngine(persistent=False)
    notes = (
        {"pitch": 36, "start_beat": 0.0, "dur_beats": 1.5, "velocity": 96, "shells": [{"type": "volume", "gain_db": -12.0}]},
        {"pitch": 36, "start_beat": 2.0, "dur_beats": 1.5, "velocity": 96},
        {"pitch": 36, "start_beat": 4.0, "dur_beats": 1.5, "velocity": 96, "shells": [{"type": "volume", "gain_db": 6.0}]},
    )
    res = eng.render(
        RenderRequest(
            phrase_notes=notes,
            length_bars=2.0,
            bpm=120.0,
            key="C minor",
            voice_name="Acid303",
            voice_role="instrument",
            caption="acid",
            model_ref="gestate_acid_303_v1",
            params={"skip_eval": True},
        )
    )
    sr = res.sample_rate

    def _rms_db(t0: float, t1: float) -> float:
        seg = res.audio[int(t0 * sr) : int(t1 * sr)]
        return 20.0 * math.log10(float(np.sqrt(np.mean(seg**2))) + 1e-9)

    r_quiet, r_mid, r_loud = _rms_db(0.05, 0.70), _rms_db(1.05, 1.70), _rms_db(2.05, 2.70)
    assert r_mid - r_quiet >= 9.0
    assert r_loud - r_mid >= 3.0

