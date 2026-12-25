"""Tests for WRK-058 / SPEC-064: Sampler & Transient Slicer (`sampler_v1`).

Covers:
  - POS-01: Transient slicing of a 4-hit percussive break, `sampler.from_take`, deterministic rendering
  - POS-02: Per-slice reverse, pitch shift, attack/release envelope, choke groups, chromatic pitch-mapping, and `sampler.to_phrase`
  - POS-03: `< 1 ms` warm live MIDI pad/keyboard audition through Mixer `Key: preview` FX chain + Piano Roll preview
  - POS-04: Self-contained `project.bundle` export, deleting external WAV, moving project folder, and re-rendering
  - NEG-01 / NEG-02: Fail-closed validation (out-of-range pitch, last-slice deletion, OOB split, missing audio, non-sampler voice)
  - Gesso Headless UI visual verification (`/tmp/wrk058_sampler_editor.png`) & ear-check WAV (`/tmp/wrk058_sampler_earcheck.wav`)
"""
from __future__ import annotations

from pathlib import Path
import shutil
import sys
import time
import zipfile

import numpy as np
import pytest

from core.sampler import (
    MAX_SAMPLER_SLICES,
    normalize_sampler_config,
    remove_sampler_slice_at,
    resolve_note_to_slice,
    split_sampler_slice_at,
)
from engine.audio_io import read_audio_file, write_audio_file
from engine.bundle import audit_project
from engine.sampler_engine import (
    SamplerLiveAuditionCache,
    detect_transients,
    render_slice_audio,
    slice_audio_by_transients,
)
from ui.commands import CommandBus
from ui.server import StudioApp


def _make_synthetic_break(sr: int = 48000) -> np.ndarray:
    """Create a musical 2.0 s 4-hit stereo drum/percussion break at 0.0, 0.5, 1.0, 1.5 s."""
    n_tot = int(2.0 * sr)
    out = np.zeros((n_tot, 2), dtype=np.float32)
    rng = np.random.default_rng(1234)

    def _add_hit(start_s: float, kind: str) -> None:
        s0 = int(round(start_s * sr))
        if kind == "kick":
            dur = int(0.32 * sr)
            t = np.arange(dur, dtype=np.float64) / sr
            f = 155.0 * np.exp(-t / 0.032) + 48.0
            ph = 2.0 * np.pi * np.cumsum(f) / sr
            env = np.exp(-t / 0.085) * np.minimum(1.0, t / 0.002)
            sig = (0.85 * np.sin(ph) * env).astype(np.float32)
            st = np.stack([sig, sig], axis=1)
        elif kind == "snare":
            dur = int(0.28 * sr)
            t = np.arange(dur, dtype=np.float64) / sr
            body = 0.45 * np.sin(2.0 * np.pi * 195.0 * t) * np.exp(-t / 0.045)
            noise = 0.55 * rng.standard_normal(dur) * np.exp(-t / 0.070)
            sig = ((body + noise) * np.minimum(1.0, t / 0.0015)).astype(np.float32)
            st = np.stack([sig * 0.95, sig * 1.0], axis=1)
        elif kind == "hat":
            dur = int(0.18 * sr)
            t = np.arange(dur, dtype=np.float64) / sr
            raw = rng.standard_normal(dur)
            hp = np.diff(raw, prepend=0.0)
            sig = (0.48 * hp * np.exp(-t / 0.035) * np.minimum(1.0, t / 0.001)).astype(np.float32)
            st = np.stack([sig * 0.85, sig * 1.0], axis=1)
        else:  # melodic chime / stab
            dur = int(0.42 * sr)
            t = np.arange(dur, dtype=np.float64) / sr
            sig_l = (0.55 * np.sin(2.0 * np.pi * 523.25 * t) + 0.25 * np.sin(2.0 * np.pi * 783.99 * t)) * np.exp(-t / 0.14)
            sig_r = (0.55 * np.sin(2.0 * np.pi * 524.8 * t) + 0.25 * np.sin(2.0 * np.pi * 785.0 * t)) * np.exp(-t / 0.14)
            ramp = np.minimum(1.0, t / 0.002)
            st = np.stack([(sig_l * ramp).astype(np.float32), (sig_r * ramp).astype(np.float32)], axis=1)
        end = min(n_tot, s0 + len(st))
        out[s0:end] += st[: end - s0]

    _add_hit(0.0, "kick")
    _add_hit(0.5, "snare")
    _add_hit(1.0, "hat")
    _add_hit(1.5, "chime")
    return np.clip(out, -0.98, 0.98).astype(np.float32)


def test_spec064_pos01_transient_slicer_and_from_take_deterministic_render(tmp_path: Path) -> None:
    """POS-01: Detect 4 transients accurately, slice from a take, and render deterministically."""
    sr = 48000
    brk = _make_synthetic_break(sr)
    onsets = detect_transients(brk, sr, sensitivity=0.45, min_slice_ms=80.0)
    assert len(onsets) == 4, f"Expected 4 detected transients, got {onsets}"
    for got, exp in zip(onsets, (0.0, 0.5, 1.0, 1.5)):
        assert abs(got - exp) <= 0.025, f"Onset {got:.4f}s drifted from expected {exp:.2f}s"

    app = StudioApp(tmp_path / "proj_pos01")
    bus = CommandBus(app)
    sha, _ = app.blob_store.put_audio(brk, sr)
    take = app.graph.create_node(
        "realization",
        {
            "audio_sha256": sha,
            "sample_rate": sr,
            "duration_sec": "2.0",
            "section_name": "Mic Break",
            "metrics": {"engine_id": "mic_record"},
        },
        node_id="take_mic_1",
        name="Mic Break",
    )
    app._save()

    res = bus.execute('sampler.from_take take_mic_1 name="Break Slicer" sensitivity=0.45 min_ms=80')
    assert res.ok, res.error
    vid = str(res.data["node"]["id"])
    assert res.data["slice_count"] == 4
    vnode = app.graph.get(vid)
    assert vnode.payload["engine_id"] == "sampler"
    assert vnode.payload["role"] == "instrument"
    assert vnode.payload["timbre_ref_node_id"] == take.id
    assert vnode.payload["timbre_ref_sha"] == sha
    # Source take is structurally owned by the sampler voice -> safe from unused-take pruning!
    assert vid in app.graph.owner_ids(take.id)
    assert take.id not in app.runner.find_unused_take_ids(app.graph)

    # Create a phrase triggering slices 0..3 (MIDI 36..39)
    phr = app.graph.create_node(
        "phrase",
        {
            "name": "Chopped Beat",
            "length_bars": 1,
            "notes": [
                {"start_beat": 0.0, "dur_beats": 0.5, "pitch": 36, "velocity": 118},
                {"start_beat": 1.0, "dur_beats": 0.5, "pitch": 37, "velocity": 115},
                {"start_beat": 2.0, "dur_beats": 0.5, "pitch": 38, "velocity": 110},
                {"start_beat": 3.0, "dur_beats": 0.75, "pitch": 39, "velocity": 116},
            ],
            "lyrics_text": "",
            "language": "fi",
        },
        node_id="phr_chop",
        name="Chopped Beat",
    )
    ex1 = app.runner.render_realization(app.graph, phr.id, vid, seed=42)
    ex2 = app.runner.render_realization(app.graph, phr.id, vid, seed=42)
    assert ex2.cache_hit is True
    assert ex1.node.payload["audio_sha256"] == ex2.node.payload["audio_sha256"]

    pcm, r_sr = read_audio_file(ex1.audio_path)
    assert r_sr == 48000
    assert float(np.max(np.abs(pcm))) > 0.25
    # Verify energy on all 4 beats (at 120 BPM: 0.0, 0.5, 1.0, 1.5 s)
    for b_sec in (0.0, 0.5, 1.0, 1.5):
        i0 = int(b_sec * r_sr)
        i1 = min(len(pcm), i0 + int(0.12 * r_sr))
        assert float(np.max(np.abs(pcm[i0:i1]))) > 0.15, f"Missing beat energy at {b_sec}s"


def test_spec064_pos02_reverse_pitch_choke_chromatic_and_to_phrase(tmp_path: Path) -> None:
    """POS-02: Per-slice reverse, pitch shift, choke group truncation, chromatic mode & sampler.to_phrase."""
    sr = 48000
    brk = _make_synthetic_break(sr)
    wav_p = tmp_path / "break.wav"
    write_audio_file(wav_p, brk, sr)

    app = StudioApp(tmp_path / "proj_pos02")
    bus = CommandBus(app)
    res = bus.execute(f'sampler.from_file "{wav_p}" name="Chop Kit" sensitivity=0.45 min_ms=80')
    assert res.ok, res.error
    vid = str(res.data["node"]["id"])

    # Split slice 0 manually and then verify undo / remove
    r_add = bus.execute(f"sampler.add_slice {vid} 0.25")
    assert r_add.ok and r_add.data["slice_count"] == 5
    r_rem = bus.execute(f"sampler.remove_slice {vid} 1")
    assert r_rem.ok and r_rem.data["slice_count"] == 4

    # Edit slice 3 (chime): reverse + pitch +7 st + choke group 1; slice 0 also choke group 1
    assert bus.execute(f"sampler.update_slice {vid} 3 reverse=true pitch=7 attack_ms=5 release_ms=25 choke=1").ok
    assert bus.execute(f"sampler.update_slice {vid} 0 choke=1").ok

    v = app.graph.get(vid)
    sl3 = v.payload["default_params"]["sampler"]["slices"][3]
    assert sl3["reverse"] is True
    assert sl3["pitch_semi"] == 7.0
    assert sl3["choke_group"] == 1

    # Verify reverse flips temporal energy (chime decays forward -> builds backward when reversed!)
    fwd_sl = dict(sl3, reverse=False, pitch_semi=0.0)
    rev_sl = dict(sl3, reverse=True, pitch_semi=0.0)
    fwd_pcm = render_slice_audio(brk, sr, fwd_sl)
    rev_pcm = render_slice_audio(brk, sr, rev_sl)
    mid = len(fwd_pcm) // 2
    assert float(np.sqrt(np.mean(fwd_pcm[:mid] ** 2))) > float(np.sqrt(np.mean(fwd_pcm[mid:] ** 2)))
    assert float(np.sqrt(np.mean(rev_pcm[mid:] ** 2))) > float(np.sqrt(np.mean(rev_pcm[:mid] ** 2)))

    # Verify choke group cuts slice 3 cleanly when slice 0 fires 100 ms later
    phr_choke = app.graph.create_node(
        "phrase",
        {
            "name": "Choke Test",
            "length_bars": 1,
            "notes": [
                {"start_beat": 0.0, "dur_beats": 1.0, "pitch": 39, "velocity": 120},
                {"start_beat": 0.2, "dur_beats": 0.5, "pitch": 36, "velocity": 10},
            ],
            "lyrics_text": "",
            "language": "fi",
        },
        node_id="phr_choke",
        name="Choke Test",
    )
    # Without choke vs with choke: render choke test and verify late tail of slice 3 is silenced
    ex_choke = app.runner.render_realization(app.graph, phr_choke.id, vid, seed=1)
    pcm_choke, _ = read_audio_file(ex_choke.audio_path)
    # At 120 BPM, beat 0.2 = 0.10 s; by 0.25 s the quiet velocity=10 kick has decayed and slice 3 was choked!
    tail_rms = float(np.sqrt(np.mean(pcm_choke[int(0.28 * sr) : int(0.36 * sr)] ** 2)))
    assert tail_rms < 0.03, f"Expected choked slice 3 to be cut before 0.28s, got rms={tail_rms:.4f}"

    # Verify `sampler.to_phrase` generates a playable groove phrase matching the 4 slices
    r_phr = bus.execute(f'sampler.to_phrase {vid} name="Groove From Slices" quantize=0.25')
    assert r_phr.ok, r_phr.error
    assert r_phr.data["note_count"] == 4
    gp = app.graph.get(str(r_phr.data["node"]["id"]))
    assert [n["pitch"] for n in gp.payload["notes"]] == [36, 37, 38, 39]

    # Verify chromatic mode pitch shifts +12 st = half duration
    assert bus.execute(f"sampler.update_config {vid} play_mode=chromatic root_pitch=60 active_slice=3").ok
    v_chr = app.graph.get(vid)
    cfg_chr = v_chr.payload["default_params"]["sampler"]
    _, sl_lo, semi_lo = resolve_note_to_slice(cfg_chr, 60)
    _, sl_hi, semi_hi = resolve_note_to_slice(cfg_chr, 72)
    assert abs((semi_hi - semi_lo) - 12.0) < 1e-6
    pcm_lo = render_slice_audio(brk, sr, sl_lo, pitch_semi_offset=semi_lo - sl_lo["pitch_semi"])
    pcm_hi = render_slice_audio(brk, sr, sl_hi, pitch_semi_offset=semi_hi - sl_hi["pitch_semi"])
    assert abs((len(pcm_lo) / max(1, len(pcm_hi))) - 2.0) < 0.08

    # Save an audible ear-check WAV demonstrating slices + reverse + chromatic melody (`/tmp/wrk058_sampler_earcheck.wav`)
    assert bus.execute(f"sampler.update_config {vid} play_mode=slices base_pitch=36").ok
    assert bus.execute(f"sampler.update_slice {vid} 3 reverse=true pitch=5 choke=0").ok
    ear_phr = app.graph.create_node(
        "phrase",
        {
            "name": "Earcheck Groove",
            "length_bars": 2,
            "notes": [
                {"start_beat": 0.0, "dur_beats": 0.5, "pitch": 36, "velocity": 120},
                {"start_beat": 0.5, "dur_beats": 0.25, "pitch": 38, "velocity": 95},
                {"start_beat": 1.0, "dur_beats": 0.5, "pitch": 37, "velocity": 118},
                {"start_beat": 1.5, "dur_beats": 0.25, "pitch": 38, "velocity": 90},
                {"start_beat": 2.0, "dur_beats": 0.5, "pitch": 36, "velocity": 115},
                {"start_beat": 2.5, "dur_beats": 0.5, "pitch": 36, "velocity": 100},
                {"start_beat": 3.0, "dur_beats": 0.5, "pitch": 37, "velocity": 122},
                {"start_beat": 3.5, "dur_beats": 0.75, "pitch": 39, "velocity": 115},
                {"start_beat": 4.0, "dur_beats": 0.5, "pitch": 36, "velocity": 120},
                {"start_beat": 4.5, "dur_beats": 0.25, "pitch": 38, "velocity": 95},
                {"start_beat": 5.0, "dur_beats": 0.5, "pitch": 37, "velocity": 118},
                {"start_beat": 6.0, "dur_beats": 0.75, "pitch": 39, "velocity": 120},
                {"start_beat": 7.0, "dur_beats": 0.5, "pitch": 37, "velocity": 118},
            ],
            "lyrics_text": "",
            "language": "fi",
        },
        node_id="phr_ear",
        name="Earcheck Groove",
    )
    ex_ear = app.runner.render_realization(app.graph, ear_phr.id, vid, seed=7)
    shutil.copy2(ex_ear.audio_path, Path("/tmp/wrk058_sampler_earcheck.wav"))


def test_spec064_pos03_live_midi_sub_millisecond_audition_with_preview_fx(tmp_path: Path) -> None:
    """POS-03: SamplerLiveAuditionCache hits in < 1 ms warm and routes through Mixer `Key: preview` FX."""
    sr = 48000
    brk = _make_synthetic_break(sr)
    wav_p = tmp_path / "loop.wav"
    write_audio_file(wav_p, brk, sr)

    app = StudioApp(tmp_path / "proj_pos03")
    bus = CommandBus(app)
    res = bus.execute(f'sampler.from_file "{wav_p}" name="Live Pads" sensitivity=0.45 min_ms=80')
    assert res.ok
    vid = str(res.data["node"]["id"])
    vnode = app.graph.get(vid)
    src_path = app.runner._resolve_timbre_ref_path(app.graph, vnode)
    assert src_path is not None and src_path.is_file()

    cache = SamplerLiveAuditionCache(sample_rate=sr)
    fx_dry = None
    fx_wet = {
        "sig": ("preview", "room_drive"),
        "has_fx": True,
        "fx_modules": [
            {"type": "drive", "enabled": True, "drive": 0.55, "tone": 0.6},
            {"type": "room", "enabled": True, "wet": 0.45, "decay_sec": 1.2},
        ],
        "sends": [],
        "master_modules": [],
        "gain_db": 0.0,
        "pan": 0.0,
    }
    warmed = cache.prewarm_voice(vnode.payload, src_path, fx_spec=fx_wet)
    assert warmed == 4

    # Warm lookup must be < 1 ms (measure median over 20 lookups to avoid OS jitter)
    t0 = time.perf_counter()
    for _ in range(20):
        hit_wet = cache.get_note_sample(vnode.payload, src_path, 36, fx_spec=fx_wet)
    avg_ms = ((time.perf_counter() - t0) * 1000.0) / 20.0
    assert hit_wet is not None
    assert avg_ms < 1.0, f"Expected < 1 ms warm sampler audition hit, got {avg_ms:.3f} ms"

    hit_dry = cache.get_note_sample(vnode.payload, src_path, 36, fx_spec=fx_dry)
    assert hit_dry is not None
    # Wet preview FX (`room` tail) extends buffer longer and alters samples vs dry
    assert len(hit_wet[0]) > len(hit_dry[0])


def test_spec064_pos04_portable_project_bundle_survives_move(tmp_path: Path) -> None:
    """POS-04: Bundled Sampler project survives deleting external WAV and moving project directory."""
    ext_wav = tmp_path / "external_drum_loop.wav"
    write_audio_file(ext_wav, _make_synthetic_break(48000), 48000)

    proj_dir = tmp_path / "sampler_orig"
    app = StudioApp(proj_dir)
    bus = CommandBus(app)
    res = bus.execute(f'sampler.from_file "{ext_wav}" name="Portable Slicer" sensitivity=0.45 min_ms=80')
    assert res.ok
    vid = str(res.data["node"]["id"])
    sha = str(app.graph.get(vid).payload["timbre_ref_sha"])

    r_bun = bus.execute("project.bundle zip=true")
    assert r_bun.ok, r_bun.error
    zip_p = Path(r_bun.data["zip_path"])
    assert zip_p.is_file()
    with zipfile.ZipFile(zip_p, "r") as zf:
        assert f"audio/{sha}.wav" in set(zf.namelist())

    # Delete original external WAV and move project folder
    ext_wav.unlink()
    moved_dir = tmp_path / "sampler_moved"
    shutil.move(str(proj_dir), str(moved_dir))

    app_moved = StudioApp(moved_dir)
    rep = audit_project(moved_dir, app_moved.graph)
    assert rep.is_self_contained is True
    assert rep.missing_audio_blobs == []

    # Render using the moved Sampler voice
    phr = app_moved.graph.create_node(
        "phrase",
        {
            "name": "Moved Test",
            "length_bars": 1,
            "notes": [{"start_beat": 0.0, "dur_beats": 0.5, "pitch": 36, "velocity": 110}],
            "lyrics_text": "",
            "language": "fi",
        },
        node_id="phr_moved",
        name="Moved Test",
    )
    ex = app_moved.runner.render_realization(app_moved.graph, phr.id, vid, seed=1)
    assert ex.audio_path.is_file()
    pcm, _ = read_audio_file(ex.audio_path)
    assert float(np.max(np.abs(pcm))) > 0.1


def test_spec064_neg01_and_neg02_fail_closed_validation(tmp_path: Path) -> None:
    """NEG-01 & NEG-02: Invalid slice params, last-slice deletion, OOB split, missing audio, non-sampler voice."""
    app = StudioApp(tmp_path / "proj_neg")
    bus = CommandBus(app)

    # NEG-02: Non-realization passed to sampler.from_take
    assert not bus.execute("sampler.from_take phrase_piano").ok
    # NEG-02: Non-sampler voice passed to sampler.slice
    assert not bus.execute("sampler.slice voice_piano").ok

    # Create sampler voice with no audio -> render must fail closed
    r_v = bus.execute('voice.create name="Empty Sampler" engine=sampler')
    assert r_v.ok
    empty_vid = str(r_v.data["node"]["id"])
    with pytest.raises(ValueError, match="no bound source audio"):
        app.runner.render_realization(app.graph, "phrase_piano", empty_vid, seed=1)

    # NEG-01: Out-of-range pitch & deleting last slice fail closed
    assert not bus.execute(f"sampler.update_slice {empty_vid} 0 pitch=99").ok
    assert not bus.execute(f"sampler.remove_slice {empty_vid} 0").ok

    # Bind real audio, verify OOB split fails closed
    wav_p = tmp_path / "short.wav"
    write_audio_file(wav_p, _make_synthetic_break(48000), 48000)
    assert bus.execute(f'sampler.bind_file {empty_vid} "{wav_p}"').ok
    assert not bus.execute(f"sampler.add_slice {empty_vid} 999.0").ok


def test_spec064_gesso_sampler_editor_headless_ui_and_live_midi(tmp_path: Path) -> None:
    """Render Gesso Sampler Voice Editor in headless mode, click slice pad, test MIDI & save visual PNG."""
    gesso_py = Path.home() / "gesso" / "python"
    if not gesso_py.is_dir():
        pytest.skip("gesso python bindings not installed")
    if str(gesso_py) not in sys.path:
        sys.path.insert(0, str(gesso_py))
    import gesso
    from engine.midi_input import MidiEvent
    from ui.gesso_app import GessoStudioApp

    wav_p = tmp_path / "ui_break.wav"
    write_audio_file(wav_p, _make_synthetic_break(48000), 48000)

    studio = GessoStudioApp(tmp_path / "gesso_sampler_ui", enable_audio=True, start_audio_device=False)
    try:
        res = studio.run_command(f'sampler.from_file "{wav_p}" name="Studio Break" sensitivity=0.45 min_ms=80')
        assert res.ok, res.error
        vid = str(res.data["node"]["id"])
        studio.run_command(f"view.focus {vid} open_editor=true")

        with gesso.HeadlessSession(studio.notebook, 1280, 760, software=True) as ui:
            msgs = studio.notebook.build_update_messages()
            ui.apply(msgs)
            Path("/tmp/wrk058_sampler_editor.png").write_bytes(ui.render_png())

            # Click pad 2 via pointer event -> updates active_slice to 1 and triggers sample audition
            studio.notebook.handle_event(
                {"type": "pointer_down", "region_id": "sampler_pad:1", "button": "left", "screen": [760.0, 320.0]}
            )
            assert studio.controller.graph.get(vid).payload["default_params"]["sampler"]["active_slice"] == 1

            # Trigger live MIDI note 36 (Slice 1) and verify zero-GIL audio engine outputs non-silent PCM!
            studio._on_midi_event(MidiEvent(kind="note_on", channel=0, pitch=36, velocity=118))
            buf = studio.audio.fill(4096)
            assert float(np.max(np.abs(buf))) > 0.05, "Expected audible live MIDI sampler pad playback"
    finally:
        studio.close()
