"""Tests for WRK-071 / SPEC-067: Audio-to-MIDI Pitch & Onset Tracker (`audio.to_phrase`).

Covers:
  - POS-01: Synthetic vocal/hum melody with vibrato, harmonics, breath noise & repeated same-pitch notes (`< 1 s` CPU)
  - POS-02: Key-aware scale snapping (`snap_key=true` vs `false`) & high-register whistling (`C5..C6`)
  - POS-03: Real human Finnish voice recordings (`models/voices/fi_soprano_clear.flac`, `henri_vocal.wav`) + Undo/Redo + ear-check WAV
  - POS-04: Headless Gesso Take context menu (`"♪ Audio → Phrase (MIDI)"`) & Take Inspector `♪ → Phrase` button + visual PNG
  - NEG-01: Fail-closed validation (silence, unpitched noise, wrong node kind, missing file, bad params)
"""
from __future__ import annotations

from pathlib import Path
import shutil
import sys

import numpy as np
import pytest

from engine.audio_io import read_audio_file, write_audio_file
from engine.audio_to_midi import estimate_f0_yin, transcribe_audio_to_notes
from ui.commands import CommandBus
from ui.server import StudioApp

REPO_ROOT = Path(__file__).resolve().parent.parent


def _synth_hum_melody(
    events: list[tuple[float, float, float, float]],
    *,
    sr: int = 48000,
    bpm: float = 120.0,
    vibrato_cents: float = 18.0,
    harmonics: tuple[float, ...] = (1.0, 0.45, 0.22, 0.10),
    noise_level: float = 0.012,
    seed: int = 42,
) -> np.ndarray:
    """Synthesize a realistic sung/hummed melody (`(start_beat, dur_beats, midi_float, amp)`)."""
    spb = 60.0 / bpm
    total_s = max(sb + db for sb, db, _, _ in events) * spb + 0.15
    n_tot = int(round(total_s * sr))
    rng = np.random.default_rng(seed)
    mono = rng.standard_normal(n_tot) * noise_level

    for sb, db, midi_f, amp in events:
        i0 = int(round(sb * spb * sr))
        dur_s = max(0.05, db * spb)
        # Leave small 35 ms breath gap before next note for natural syllable articulation
        n_seg = min(n_tot - i0, max(32, int(round((dur_s - 0.035) * sr))))
        if n_seg <= 16:
            continue
        t = np.arange(n_seg, dtype=np.float64) / float(sr)
        base_f = 440.0 * (2.0 ** ((midi_f - 69.0) / 12.0))
        vib = 2.0 ** ((vibrato_cents * np.sin(2.0 * np.pi * 5.4 * t)) / 1200.0)
        inst_f = base_f * vib
        phase = 2.0 * np.pi * np.cumsum(inst_f) / float(sr)
        sig = np.zeros(n_seg, dtype=np.float64)
        for h_i, h_amp in enumerate(harmonics, start=1):
            sig += h_amp * np.sin(h_i * phase)
        # Smooth attack/release syllable envelope
        atk = min(n_seg // 3, int(round(0.025 * sr)))
        rel = min(n_seg // 3, int(round(0.030 * sr)))
        env = np.ones(n_seg, dtype=np.float64)
        if atk > 1:
            env[:atk] = np.linspace(0.0, 1.0, atk)
        if rel > 1:
            env[-rel:] = np.linspace(1.0, 0.0, rel)
        mono[i0 : i0 + n_seg] += amp * env * (sig / max(1.0, sum(harmonics)))

    mono = np.clip(mono, -0.95, 0.95).astype(np.float32)
    return np.ascontiguousarray(np.stack([mono, mono], axis=1), dtype=np.float32)


def test_spec067_pos01_synthetic_hum_vibrato_and_repeated_notes_fast_cpu() -> None:
    """POS-01: Transcribe 7-note hummed melody with vibrato & repeated G4-G4 accurately in < 1 s CPU."""
    sr = 48000
    # C4, D4, E4, G4, G4 (repeated same pitch!), A4, G4
    events = [
        (0.0, 1.0, 60.0, 0.72),
        (1.0, 1.0, 62.0, 0.76),
        (2.0, 1.0, 64.0, 0.80),
        (3.0, 1.0, 67.0, 0.84),
        (4.0, 1.0, 67.0, 0.84),
        (5.0, 1.0, 69.0, 0.88),
        (6.0, 2.0, 67.0, 0.82),
    ]
    pcm = _synth_hum_melody(events, sr=sr, bpm=120.0, vibrato_cents=20.0)
    res = transcribe_audio_to_notes(pcm, sr, bpm=120.0, key="C major", snap_key=True, quantize_beats=0.25)

    assert res.elapsed_ms < 1000.0, f"Expected < 1000 ms CPU runtime, got {res.elapsed_ms:.1f} ms"
    assert [n["pitch"] for n in res.notes] == [60, 62, 64, 67, 67, 69, 67], f"Got notes: {res.notes}"
    for got, (exp_b, _, _, _) in zip(res.notes, events):
        assert abs(float(got["start_beat"]) - exp_b) <= 0.25, f"Beat drift: {got} vs {exp_b}"


def test_spec067_pos02_key_aware_snapping_and_high_whistle() -> None:
    """POS-02: Key-aware snapping corrects off-key drift in C major; whistling C5..C6 tracks without octave drops."""
    sr = 48000
    # Off-key F#4 (66.0) & C#4 (61.0) drift in C major
    off_key = _synth_hum_melody(
        [(0.0, 1.0, 60.0, 0.75), (1.0, 1.0, 61.2, 0.75), (2.0, 1.0, 65.8, 0.75), (3.0, 1.0, 67.0, 0.75)],
        sr=sr,
        bpm=120.0,
        vibrato_cents=8.0,
    )
    res_chrom = transcribe_audio_to_notes(off_key, sr, bpm=120.0, key="C major", snap_key=False, quantize_beats=0.25)
    res_snapped = transcribe_audio_to_notes(off_key, sr, bpm=120.0, key="C major", snap_key=True, quantize_beats=0.25)
    assert [n["pitch"] for n in res_chrom.notes] == [60, 61, 66, 67]
    c_maj_pcs = {0, 2, 4, 5, 7, 9, 11}
    assert all((n["pitch"] % 12) in c_maj_pcs for n in res_snapped.notes)
    assert [n["pitch"] for n in res_snapped.notes] == [60, 62, 65, 67]

    # High-register pure-sine whistle (C5=72, E5=76, G5=79, C6=84 -> 523..1046 Hz)
    whistle = _synth_hum_melody(
        [(0.0, 1.0, 72.0, 0.65), (1.0, 1.0, 76.0, 0.65), (2.0, 1.0, 79.0, 0.65), (3.0, 1.0, 84.0, 0.65)],
        sr=sr,
        bpm=120.0,
        vibrato_cents=6.0,
        harmonics=(1.0, 0.04),
        noise_level=0.005,
    )
    res_w = transcribe_audio_to_notes(whistle, sr, bpm=120.0, key="C major", snap_key=False, quantize_beats=0.25)
    assert [n["pitch"] for n in res_w.notes] == [72, 76, 79, 84]
    assert res_w.elapsed_ms < 1000.0


def test_spec067_pos03_real_human_voice_recordings_undo_and_earcheck(tmp_path: Path) -> None:
    """POS-03: Real Finnish voice recordings transcribe in < 1 s CPU into editable phrases with Undo/Redo."""
    voices_dir = REPO_ROOT / "models" / "voices"
    real_files = [p for p in (voices_dir / "henri_vocal.wav", voices_dir / "human_soprano_de.wav") if p.is_file()]
    if not real_files:
        pytest.skip("No real voice recordings available in models/voices/")

    app = StudioApp(tmp_path / "proj_real_voice")
    bus = CommandBus(app)
    for rf in real_files:
        res = bus.execute(f'audio.to_phrase "{rf}" name="{rf.stem} Transcribed" snap_key=true quantize=0.25')
        assert res.ok, res.error
        assert res.data["elapsed_ms"] < 1000.0, f"Too slow on {rf.name}: {res.data['elapsed_ms']} ms"
        assert res.data["note_count"] >= 3, f"Expected >= 3 notes from real voice {rf.name}, got {res.data['note_count']}"
        lo_p, hi_p = res.data["pitch_range"]
        assert 36 <= lo_p <= hi_p <= 90, f"Unexpected human vocal pitch range {lo_p}..{hi_p} on {rf.name}"
        pid = str(res.data["phrase_id"])
        assert pid in app.graph and app.graph.get(pid).is_editable

        # Verify 1-step Undo removes the transcribed phrase and Redo restores it!
        assert bus.execute("history.undo").ok
        assert pid not in app.graph
        assert bus.execute("history.redo").ok
        assert pid in app.graph

        # Render first real-voice transcription with guide_synth for Rule #4 ear-check
        if rf == real_files[0]:
            ex = app.runner.render_realization(app.graph, pid, "voice_piano", seed=1, engine_id="guide_synth")
            shutil.copy2(ex.audio_path, Path("/tmp/wrk071_transcribed_earcheck.wav"))


def test_spec067_pos04_gesso_context_menu_and_take_inspector_ui(tmp_path: Path) -> None:
    """POS-04: Take context menu & Take Inspector `♪ → Phrase` create & open editable phrase in Phrase Editor."""
    gesso_py = Path.home() / "gesso" / "python"
    if not gesso_py.is_dir():
        pytest.skip("gesso python bindings not installed")
    if str(gesso_py) not in sys.path:
        sys.path.insert(0, str(gesso_py))
    import gesso
    from ui.gesso_app import GessoStudioApp

    sr = 48000
    pcm = _synth_hum_melody(
        [(0.0, 1.0, 60.0, 0.78), (1.0, 1.0, 64.0, 0.80), (2.0, 1.0, 67.0, 0.82), (3.0, 1.0, 72.0, 0.85)],
        sr=sr,
        bpm=120.0,
    )
    studio = GessoStudioApp(tmp_path / "gesso_a2m_ui", enable_audio=False, start_audio_device=False)
    try:
        sha, _ = studio.controller.blob_store.put_audio(pcm, sr)
        studio.controller.graph.create_node(
            "realization",
            {"audio_sha256": sha, "sample_rate": sr, "duration_sec": "2.15", "metrics": {"engine_id": "mic_record"}},
            node_id="take_hum",
            name="Hum Idea",
        )
        # Verify Take right-click context menu offers `"♪ Audio → Phrase (MIDI)"`
        ctx_items = studio._build_context_menu_items(studio.controller.graph.get("take_hum"))
        assert any("Audio → Phrase" in lbl for lbl, _, _ in ctx_items)

        studio.run_command("view.focus take_hum open_editor=true")
        with gesso.HeadlessSession(studio.notebook, 1280, 760, software=True) as ui:
            ui.apply(studio.notebook.build_update_messages())
            # Click Take Inspector `♪ → Phrase` button -> transcribes & opens Phrase Editor!
            studio.notebook.handle_event({"type": "widget_event", "id": "btn_take_to_phrase", "kind": "button"})
            focal = studio._focal_node()
            assert focal is not None and focal.kind == "phrase"
            assert [n["pitch"] for n in focal.payload["notes"]] == [60, 64, 67, 72]
            ui.apply(studio.notebook.build_update_messages())
            Path("/tmp/wrk071_take_to_phrase_ui.png").write_bytes(ui.render_png())
    finally:
        studio.close()


def test_spec067_neg01_fail_closed_validation(tmp_path: Path) -> None:
    """NEG-01: Silent audio, unpitched noise, wrong node kind, missing file, and invalid params fail closed."""
    sr = 48000
    app = StudioApp(tmp_path / "proj_neg_a2m")
    bus = CommandBus(app)

    # Silent WAV
    sil_p = tmp_path / "silence.wav"
    write_audio_file(sil_p, np.zeros((sr, 2), dtype=np.float32), sr)
    assert not bus.execute(f'audio.to_phrase "{sil_p}"').ok

    # Unpitched white noise
    rng = np.random.default_rng(7)
    noise_p = tmp_path / "noise.wav"
    write_audio_file(noise_p, (rng.standard_normal((sr, 2)) * 0.25).astype(np.float32), sr)
    assert not bus.execute(f'audio.to_phrase "{noise_p}"').ok

    # Wrong node kind (`phrase_piano`) & missing file
    assert not bus.execute("audio.to_phrase phrase_piano").ok
    assert not bus.execute('audio.to_phrase "/nonexistent/no_such_hum.wav"').ok

    # Invalid pitch bounds / negative quantize
    tone = _synth_hum_melody([(0.0, 1.0, 60.0, 0.7)], sr=sr)
    tone_p = tmp_path / "tone.wav"
    write_audio_file(tone_p, tone, sr)
    assert not bus.execute(f'audio.to_phrase "{tone_p}" fmin=800 fmax=200').ok
    assert not bus.execute(f'audio.to_phrase "{tone_p}" quantize=-0.25').ok
