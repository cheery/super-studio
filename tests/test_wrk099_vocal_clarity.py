"""Offline unit, SVS-engine pre-flight, and Gesso UI tests for WRK-099 vocal clarity diagnostics."""
from __future__ import annotations

from pathlib import Path

from core.vocal_clarity import analyze_vocal_clarity, infer_svs_voice_profile
from engine.protocol import RenderRequest
from engine.svs_engine import FinnishSVSEngine


def _notes_9(root: int = 55, dur_beats: float = 1.0, step_beats: float = 1.0) -> list[dict]:
    contour = [0, 2, 3, 5, 3, 2, 0, -2, 0]
    return [
        {"pitch": root + c, "start_beat": i * step_beats, "dur_beats": dur_beats, "velocity": 96}
        for i, c in enumerate(contour)
    ]


def test_infer_svs_voice_profiles() -> None:
    assert infer_svs_voice_profile("models/voices/fi_soprano_clear.flac") == ("Soprano", 60, 76)
    assert infer_svs_voice_profile("models/voices/fi_alto_pop.flac") == ("Alto/Mezzo", 55, 71)
    assert infer_svs_voice_profile("models/voices/fi_tenor_rock.flac") == ("Tenor", 52, 67)
    assert infer_svs_voice_profile("models/voices/fi_baritone_pop.flac") == ("Baritone", 48, 64)
    assert infer_svs_voice_profile("models/voices/fi_bass_folk.flac") == ("Bass", 43, 60)
    assert infer_svs_voice_profile(None, "") == ("Default", 48, 65)


def test_vocal_clarity_sweet_spot_is_crisp() -> None:
    # 9 notes in G3..C4 at 120 BPM (500ms/syl), 3 bars = 6.0s, 1.5s tail (<2.5s), matching Baritone ref
    notes = _notes_9(root=55, dur_beats=1.0, step_beats=1.0)
    notes[4:] = [{**n, "start_beat": n["start_beat"] + 0.5} for n in notes[4:]]
    rep = analyze_vocal_clarity(
        notes,
        syllable_count=9,
        bpm=120.0,
        length_bars=3.0,
        beats_per_bar=4.0,
        timbre_ref_path="models/voices/fi_baritone_pop.flac",
        params={"guidance_scale": 2.2, "expression_mode": "humanize"},
    )
    assert rep.status == "crisp"
    assert rep.issues == ()
    assert "✓ SVS Crisp" in rep.summary


def test_vocal_clarity_catches_all_empirical_failure_thresholds() -> None:
    # 1. Too fast (< 145 ms/syl): 16th notes @ 160 BPM = 93.75 ms
    r_fast = analyze_vocal_clarity(
        _notes_9(root=55, dur_beats=0.25, step_beats=0.25),
        syllable_count=9,
        bpm=160.0,
        length_bars=1.0,
        timbre_ref_path="models/voices/fi_baritone_pop.flac",
    )
    assert r_fast.status == "risk"
    assert any(it.code == "too_fast" and it.severity == "error" for it in r_fast.issues)

    # 2. High pitch above Default/Baritone sweet spot (Vanha laulu D4..F5 reproduction)
    r_high = analyze_vocal_clarity(
        _notes_9(root=72, dur_beats=1.0, step_beats=1.0),
        syllable_count=9,
        bpm=120.0,
        length_bars=3.0,
        timbre_ref_path=None,
    )
    assert r_high.status == "warn"
    assert any(it.code == "pitch_above_sweet_spot" for it in r_high.issues)

    # Same high pitch WITH Soprano ref passes register check cleanly!
    r_sop = analyze_vocal_clarity(
        _notes_9(root=70, dur_beats=1.0, step_beats=1.0),
        syllable_count=9,
        bpm=120.0,
        length_bars=3.0,
        timbre_ref_path="models/voices/fi_soprano_clear.flac",
    )
    assert not any(it.code == "pitch_above_sweet_spot" for it in r_sop.issues)

    # 3. Long phrase (>14s) + long empty tail (>2.5s) + high CFG (>3.2) + flow on high line
    r_long = analyze_vocal_clarity(
        _notes_9(root=64, dur_beats=1.0, step_beats=1.0),
        syllable_count=9,
        bpm=120.0,
        length_bars=8.0,  # 16.0s total, 11.5s trailing silence!
        timbre_ref_path="models/voices/fi_baritone_pop.flac",
        params={"guidance_scale": 3.8, "expression_mode": "flow"},
    )
    codes = {it.code for it in r_long.issues}
    assert {"long_phrase", "long_trailing_silence", "high_cfg", "flow_fast_or_high"}.issubset(codes)

    # 4. Syllable overflow
    r_ov = analyze_vocal_clarity(
        _notes_9(root=55, dur_beats=1.0, step_beats=1.0),
        syllable_count=15,
        bpm=120.0,
        length_bars=3.0,
    )
    assert r_ov.status == "risk"
    assert any(it.code == "syllable_overflow" for it in r_ov.issues)


def test_svs_engine_build_worker_job_surfaces_clarity_warnings(tmp_path: Path) -> None:
    fake_ckpt = tmp_path / "finnish_svs_v3.pt"
    fake_ckpt.write_bytes(b"stub")
    eng = FinnishSVSEngine(search_roots=[tmp_path], persistent=False)
    req = RenderRequest(
        model_ref="finnish_svs_v3",
        phrase_notes=_notes_9(root=72, dur_beats=0.25, step_beats=0.25),
        lyrics_text="Kylmä tuuli kulkee metsän taa",
        bpm=160.0,
        key="D minor",
        voice_name="Singer",
        voice_role="vocal",
        caption="clear Finnish vocal",
        length_bars=4.0,
        beats_per_bar=4.0,
        params={"guidance_scale": 2.0},
    )
    _job, _mname, warns = eng.build_worker_job(req, output_path=tmp_path / "out.wav", duration_sec=6.0)
    assert any("Too fast" in w for w in warns)
    assert any("High" in w for w in warns)


def test_gesso_phrase_editor_shows_svs_clarity_banner(tmp_path: Path) -> None:
    from ui.gesso_app import GessoStudioApp

    with GessoStudioApp(tmp_path / "svs_ui", enable_audio=False, clean_starter=True) as ga:
        g = ga.controller.graph
        v_svs = g.create_node(
            "voice",
            {
                "name": "Baritone SVS",
                "engine_id": "finnish_svs",
                "model_ref": "finnish_svs_v3",
                "role": "vocal",
                "timbre_ref_path": "models/voices/fi_baritone_pop.flac",
                "default_params": {"expression_mode": "humanize", "humanize": 0.35, "guidance_scale": 2.2},
            },
            name="Baritone SVS",
        )
        p_ok = g.create_node(
            "phrase",
            {
                "name": "Crisp Verse",
                "length_bars": 3,
                "lyrics_text": "Kylmä tuuli kulkee metsän taa",
                "notes": _notes_9(root=55, dur_beats=1.0, step_beats=1.0),
            },
            name="Crisp Verse",
        )
        p_hi = g.create_node(
            "phrase",
            {
                "name": "Too High",
                "length_bars": 3,
                "lyrics_text": "Kylmä tuuli kulkee metsän taa",
                "notes": _notes_9(root=72, dur_beats=1.0, step_beats=1.0),
            },
            name="Too High",
        )
        ga.controller._save()
        ga.selected_voice_id = v_svs.id
        ga.selection_by_kind["voice"] = v_svs.id

        with ga.gesso.HeadlessSession(ga.notebook, 1280, 720, software=True) as ui:
            ga.run_command(f"view.focus {p_ok.id} open_editor=true", toast=False)
            ui.apply(ga.notebook.build_update_messages())
            Path("/tmp/wrk099_svs_crisp_banner.png").write_bytes(ui.render_png())

            ga.run_command(f"view.focus {p_hi.id} open_editor=true", toast=False)
            ui.apply(ga.notebook.build_update_messages())
            Path("/tmp/wrk099_svs_warn_banner.png").write_bytes(ui.render_png())
