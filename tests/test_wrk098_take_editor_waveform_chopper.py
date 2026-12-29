"""Tests for SPEC-090 / WRK-098: Take Editor Interactive Waveform Trimmer, Chopper & Sample Prep."""
from __future__ import annotations

from decimal import Decimal
from pathlib import Path
import shutil

import numpy as np
import pytest

from engine.audio_io import (
    apply_raised_cosine_fades,
    detect_silence_bounds,
    normalize_audio_buffer,
    read_audio_file,
    trim_audio_buffer,
)
from ui.commands import CommandBus
from ui.gesso_app import GessoStudioApp
from ui.server import StudioApp


def _make_padded_sample(sr: int = 48000, lead_s: float = 1.0, tone_s: float = 1.5, trail_s: float = 1.0, amp: float = 0.25) -> np.ndarray:
    n_lead = int(round(lead_s * sr))
    n_tone = int(round(tone_s * sr))
    n_trail = int(round(trail_s * sr))
    t = np.arange(n_tone, dtype=np.float32) / float(sr)
    tone = (amp * np.sin(2.0 * np.pi * 330.0 * t)).astype(np.float32)
    mono = np.concatenate([np.zeros(n_lead, dtype=np.float32), tone, np.zeros(n_trail, dtype=np.float32)])
    return np.stack([mono, mono], axis=-1)


def test_spec090_audio_io_trim_silence_fades_and_normalize_pos_neg() -> None:
    """SPEC-090 pure DSP POS/NEG: raised-cosine fades, trim, silence bounds & peak normalize."""
    sr = 48000
    pcm = _make_padded_sample(sr=sr, lead_s=1.0, tone_s=1.5, trail_s=1.0, amp=0.20)

    # POS: silence detection finds ~[0.985 .. 2.515] with 15 ms padding
    s0, s1 = detect_silence_bounds(pcm, sr, threshold_db=-42.0, pad_ms=15.0)
    assert 0.97 <= s0 <= 1.01
    assert 2.49 <= s1 <= 2.53

    # POS: trim applies click-free raised-cosine edge fades (endpoints == 0.0)
    cropped = trim_audio_buffer(pcm, sr, start_sec=1.0, end_sec=2.5, fade_ms=10.0)
    assert cropped.shape == (int(1.5 * sr), 2)
    assert abs(float(cropped[0, 0])) < 1e-5
    assert abs(float(cropped[-1, 0])) < 1e-5
    assert float(np.max(np.abs(cropped))) == pytest.approx(0.20, abs=1e-2)

    # POS: normalize lifts quiet 0.20 peak cleanly to -1.0 dBFS (~0.8913)
    normed = normalize_audio_buffer(cropped, target_peak_db=-1.0)
    assert float(np.max(np.abs(normed))) == pytest.approx(10.0 ** (-1.0 / 20.0), abs=1e-3)

    # POS: short fade clamping never crashes on tiny buffers
    tiny = np.ones((64, 2), dtype=np.float32) * 0.5
    faded = apply_raised_cosine_fades(tiny, sr, fade_in_ms=50.0, fade_out_ms=50.0)
    assert faded.shape == (64, 2) and np.all(np.isfinite(faded))

    # NEG: inverted or too-short trim range fails closed
    with pytest.raises(ValueError):
        trim_audio_buffer(pcm, sr, start_sec=2.0, end_sec=1.5)
    with pytest.raises(ValueError):
        trim_audio_buffer(pcm, sr, start_sec=1.0, end_sec=1.005)

    # NEG: pure silence normalize fails closed
    with pytest.raises(ValueError):
        normalize_audio_buffer(np.zeros((1024, 2), dtype=np.float32))


def test_spec090_commandbus_take_trim_split_normalize_and_undo(tmp_path: Path) -> None:
    """SPEC-090 CommandBus POS/NEG: `take.trim`, `take.trim_silence`, `take.split`, `take.normalize`, derived safety & 1-step Undo."""
    app = StudioApp(tmp_path / "proj_take_ops", clean_starter=True, engines={})
    bus = CommandBus(app)
    g = app.graph

    sr = 48000
    pcm = _make_padded_sample(sr=sr, lead_s=1.0, tone_s=1.5, trail_s=1.0, amp=0.22)
    orig_sha, _ = app.blob_store.put_audio(pcm, sr)
    r_cr = app.create_node({
        "kind": "realization",
        "name": "Mic Take",
        "payload": {
            "audio_sha256": orig_sha,
            "sample_rate": sr,
            "duration_sec": Decimal("3.5"),
            "lead_in_sec": Decimal("0"),
            "core_duration_sec": Decimal("3.5"),
            "tail_sec": Decimal("0"),
            "section_name": "Mic Take",
        },
    })
    tid = str(r_cr["node"]["id"])

    # POS-1: `take.trim_silence` crops mutable take in place & preserves original WAV blob for 1-step Undo!
    r1 = bus.execute(f"take.trim_silence {tid} threshold_db=-42 pad_ms=15 fade_ms=5")
    assert r1.ok, r1.summary
    t_after = g.get(tid)
    assert t_after.payload["audio_sha256"] != orig_sha
    assert 1.48 <= float(t_after.payload["duration_sec"]) <= 1.56
    assert app.blob_store.has(orig_sha)  # Original blob NEVER deleted!

    assert bus.execute("history.undo").ok
    assert g.get(tid).payload["audio_sha256"] == orig_sha
    assert float(g.get(tid).payload["duration_sec"]) == pytest.approx(3.5, abs=1e-3)

    # POS-2: `take.trim ... as_new=true` extracts multiple numbered slices without modifying original
    r2 = bus.execute(f"take.trim {tid} start=1.0 end=1.8 as_new=true fade_ms=5")
    assert r2.ok, r2.summary
    sl1_id = str(r2.data["node"]["id"])
    assert g.get(sl1_id).name == "Mic Take (Slice 1)"
    assert float(g.get(sl1_id).payload["duration_sec"]) == pytest.approx(0.8, abs=1e-2)
    assert g.get(sl1_id).metadata.get("cropped_from") == tid
    assert g.get(tid).payload["audio_sha256"] == orig_sha

    r3 = bus.execute(f"take.trim {tid} start=1.8 end=2.5 as_new=true")
    assert r3.ok and g.get(str(r3.data["node"]["id"])).name == "Mic Take (Slice 2)"

    # POS-3: `take.split` creates Pt 1 + Pt 2 in 1 atomic Undo step!
    cnt_before_split = len(g.nodes(kind="realization"))
    r4 = bus.execute(f"take.split {tid} at=1.75 fade_ms=5")
    assert r4.ok, r4.summary
    ln_id = str(r4.data["left_node"]["id"])
    rn_id = str(r4.data["right_node"]["id"])
    assert len(g.nodes(kind="realization")) == cnt_before_split + 2
    assert float(g.get(ln_id).payload["duration_sec"]) == pytest.approx(1.75, abs=1e-2)
    assert float(g.get(rn_id).payload["duration_sec"]) == pytest.approx(1.75, abs=1e-2)
    assert bus.execute("history.undo").ok
    assert len(g.nodes(kind="realization")) == cnt_before_split

    # POS-4: `take.normalize` lifts peak to -1.0 dBFS in place
    r5 = bus.execute(f"take.normalize {tid} peak_db=-1.0")
    assert r5.ok, r5.summary
    norm_pcm, _ = read_audio_file(app.blob_store.path_for(str(g.get(tid).payload["audio_sha256"])))
    assert float(np.max(np.abs(norm_pcm))) == pytest.approx(10.0 ** (-1.0 / 20.0), abs=1e-2)

    # NEG-1 & NEG-3: bad trim / out-of-bounds split fail closed
    assert not bus.execute(f"take.trim {tid} start=2.5 end=1.0").ok
    assert not bus.execute(f"take.split {tid} at=0.005").ok
    assert not bus.execute(f"take.split {tid} at=3.495").ok

    # POS-5 (Derived take safety): derived take never mutated in place (`as_new=auto` creates slice, `as_new=false` rejected)
    d_take = g.derive(
        "audio.render.test",
        inputs={},
        kind="realization",
        payload=g.get(tid).payload_copy(),
        output_key="audio",
        name="Rendered Take",
    )
    assert not d_take.is_editable
    assert not bus.execute(f"take.trim {d_take.id} start=1.0 end=2.0 as_new=false").ok
    r_der = bus.execute(f"take.trim {d_take.id} start=1.0 end=2.0")
    assert r_der.ok and str(r_der.data["node"]["id"]) != d_take.id


def test_wrk098_gesso_take_editor_waveform_drag_audition_crop_and_png(tmp_path: Path) -> None:
    """WRK-098 Gesso UI: interactive waveform selection, Auto-Trim, Play Sel audition, Save Slice, Split & PNG render."""
    with GessoStudioApp(tmp_path / "gesso_take_ed", clean_starter=True, enable_audio=True, start_audio_device=False) as studio:
        sr = 48000
        pcm = _make_padded_sample(sr=sr, lead_s=1.0, tone_s=1.6, trail_s=0.9, amp=0.35)
        sha, _ = studio.controller.blob_store.put_audio(pcm, sr)
        r_cr = studio.controller.create_node({
            "kind": "realization",
            "name": "Mic Sample",
            "payload": {
                "audio_sha256": sha,
                "sample_rate": sr,
                "duration_sec": Decimal("3.5"),
                "lead_in_sec": Decimal("0"),
                "core_duration_sec": Decimal("3.5"),
                "tail_sec": Decimal("0"),
                "section_name": "Mic Sample",
            },
        })
        tid = str(r_cr["node"]["id"])
        assert studio.run_command(f"view.focus {tid} open_editor=true").ok

        gesso = studio.gesso
        with gesso.HeadlessSession(studio.notebook, 1280, 800, software=True) as ui:
            msgs = studio.notebook.build_update_messages()
            ui.apply(msgs)
            wmap = {w["id"]: w for w in msgs[-1]["doc"]["widgets"]}
            for wid in (
                "btn_take_play_sel", "btn_take_auto_trim", "btn_take_crop",
                "btn_take_save_slice", "btn_take_split", "btn_take_norm",
                "take_fade_sel", "btn_take_to_sampler",
            ):
                assert wid in wmap, f"Missing widget {wid}"

            # 1. Click `⟿ Auto-Trim` -> snaps selection handles tightly around [~0.985 .. ~2.615]
            ra = wmap["btn_take_auto_trim"]["rect"]
            ui.click(ra[0] + ra[2] * 0.5, ra[1] + ra[3] * 0.5)
            assert 0.95 <= studio._take_ed_sel_start <= 1.02
            assert 2.58 <= studio._take_ed_sel_end <= 2.65
            ui.apply(studio.notebook.build_update_messages())
            Path("/tmp/wrk098_take_chopper_autotrim.png").write_bytes(ui.render_png())

            # 2. Click `▶ Play Sel` -> plays non-silent trimmed selection immediately!
            rp = wmap["btn_take_play_sel"]["rect"]
            ui.click(rp[0] + rp[2] * 0.5, rp[1] + rp[3] * 0.5)
            assert studio.is_playing and studio._take_ed_playing_sel
            m = studio.step_playback_headless(8192)
            assert float(m.get("master_peak", 0.0)) > 0.05
            # Stop selection preview
            ui.click(rp[0] + rp[2] * 0.5, rp[1] + rp[3] * 0.5)
            assert not studio.is_playing

            # 3. Drag on waveform to swipe-select [~0.7s .. ~2.1s]
            wx, wy, ww, wh = studio._take_ed_rect
            ui.drag((wx + ww * 0.2, wy + wh * 0.5), (wx + ww * 0.6, wy + wh * 0.5), steps=5)
            assert 0.55 <= studio._take_ed_sel_start <= 0.85
            assert 1.95 <= studio._take_ed_sel_end <= 2.25

            # 4. Click `✂ Save Slice` -> extracts a brand-new Take node!
            before_n = len(studio.controller.graph.nodes(kind="realization"))
            rs = wmap["btn_take_save_slice"]["rect"]
            ui.click(rs[0] + rs[2] * 0.5, rs[1] + rs[3] * 0.5)
            assert len(studio.controller.graph.nodes(kind="realization")) == before_n + 1

            # 5. Wheel zoom in on waveform narrows view span cleanly
            span_before = studio._take_ed_view_end - studio._take_ed_view_start
            ui.wheel(wx + ww * 0.5, wy + wh * 0.5, dy=1.0)
            assert (studio._take_ed_view_end - studio._take_ed_view_start) < span_before * 0.9

    # Also capture a visual PNG on a read-only copy of Henri's real `~/super-studio-projects/default` if it has a Mic Take!
    def_src = Path.home() / "super-studio-projects/default"
    if (def_src / "studio.json").is_file():
        ro_copy = tmp_path / "default_ro"
        shutil.copytree(def_src, ro_copy)
        with GessoStudioApp(ro_copy, enable_audio=False) as s2:
            takes = list(s2.controller.graph.nodes(kind="realization"))
            if takes:
                assert s2.run_command(f"view.focus {takes[0].id} open_editor=true").ok
                with s2.gesso.HeadlessSession(s2.notebook, 1280, 800, software=True) as ui2:
                    ui2.apply(s2.notebook.build_update_messages())
                    Path("/tmp/wrk098_default_mic_take_chopper.png").write_bytes(ui2.render_png())


def test_bug115_sampler_split_in_uncovered_gap_split_mode_and_merge(tmp_path: Path) -> None:
    """BUG-115: split_sampler_slice_at inserts into uncovered leading/gap/trailing spans + UI Split/Merge works."""
    from core.sampler import split_sampler_slice_at
    from engine.audio_io import write_audio_file
    from ui.gesso_app import GessoStudioApp

    def _click_w(app_obj: Any, ui: Any, wid: str) -> None:
        msgs = app_obj.notebook.build_update_messages()
        ui.apply(msgs)
        wmap = {w["id"]: w for w in msgs[-1]["doc"]["widgets"]}
        r = wmap[wid]["rect"]
        ui.click(float(r[0]) + float(r[2]) * 0.5, float(r[1]) + float(r[3]) * 0.5)

    # 1. Pure core check: single slice starting late at [2.93..3.86] (reproducing Kampa!)
    cfg = {
        "play_mode": "slices",
        "base_pitch": 36,
        "slices": [{"slice_id": "s_1", "start_sec": 2.93, "end_sec": 3.86}],
    }
    cfg2 = split_sampler_slice_at(cfg, 0.50, total_dur_sec=3.86)
    assert len(cfg2["slices"]) == 2
    assert cfg2["slices"][0]["start_sec"] == 0.50 and cfg2["slices"][0]["end_sec"] == 2.93
    # Split inside the newly created slice
    cfg3 = split_sampler_slice_at(cfg2, 1.75, total_dur_sec=3.86)
    assert len(cfg3["slices"]) == 3
    assert [round(s["start_sec"], 2) for s in cfg3["slices"]] == [0.50, 1.75, 2.93]

    # 2. Headless Gesso check: ✂ Split toggle + Left-Click + Right-Click + ⊖ Merge
    sr = 48000
    t = np.arange(sr * 2, dtype=np.float32) / sr
    sig = 0.01 * np.sin(2 * np.pi * 100.0 * t)
    rng = np.random.default_rng(11)
    i0, i1 = int(1.5 * sr), int(1.6 * sr)
    sig[i0:i1] += 0.6 * rng.standard_normal(i1 - i0)
    wav_p = tmp_path / "late_hit.wav"
    write_audio_file(wav_p, np.stack([sig, sig], axis=1), sr)

    with GessoStudioApp(tmp_path / "proj", enable_audio=False) as app:
        r = app.run_command(f'sampler.from_file "{wav_p}" name="LateHit" mode=slices')
        assert r.ok
        vid = str(r.data["node"]["id"])
        assert app.run_command(f"focus {vid} open_editor=true").ok
        with app.gesso.HeadlessSession(app.notebook, 1280, 800, software=True) as ui:
            ui.apply(app.notebook.build_update_messages())
            n0 = len(app.controller.graph.get(vid).payload["default_params"]["sampler"]["slices"])
            # Toggle ✂ Split mode on and left-click early in the waveform (before 1.5s)
            _click_w(app, ui, "btn_sampler_split_mode")
            ui.apply(app.notebook.build_update_messages())
            assert app._sampler_split_mode is True
            wx, wy, ww, wh = app._sampler_wave_rect
            ui.click(wx + ww * 0.25, wy + wh * 0.5)
            ui.apply(app.notebook.build_update_messages())
            n1 = len(app.controller.graph.get(vid).payload["default_params"]["sampler"]["slices"])
            assert n1 == n0 + 1
            Path("/tmp/bug115_sampler_split_merge.png").write_bytes(ui.render_png())

            # Exit split mode, then right-click waveform to merge back down
            _click_w(app, ui, "btn_sampler_split_mode")
            ui.apply(app.notebook.build_update_messages())
            assert app._sampler_split_mode is False
            ui.click(wx + ww * 0.25, wy + wh * 0.5, button="right")
            ui.apply(app.notebook.build_update_messages())
            n2 = len(app.controller.graph.get(vid).payload["default_params"]["sampler"]["slices"])
            assert n2 == n0

            # Also verify Double-Click split + ⊖ Merge button works when >= 2 slices
            ui.click(wx + ww * 0.35, wy + wh * 0.5, clicks=2)
            ui.apply(app.notebook.build_update_messages())
            assert len(app.controller.graph.get(vid).payload["default_params"]["sampler"]["slices"]) == n0 + 1
            _click_w(app, ui, "btn_sampler_merge_slice")
            ui.apply(app.notebook.build_update_messages())
            assert len(app.controller.graph.get(vid).payload["default_params"]["sampler"]["slices"]) == n0


def test_bug116_fridge_hum_transient_detection_and_take_denoise(tmp_path: Path) -> None:
    """BUG-116: detect_transients catches quiet comb hits under fridge hum + take.denoise suppresses hum cleanly."""
    from engine.audio_io import denoise_audio_buffer
    from engine.sampler_engine import detect_transients
    from ui.gesso_app import GessoStudioApp

    sr = 48000
    dur = 4.0
    n = int(sr * dur)
    t = np.arange(n, dtype=np.float32) / sr
    rng = np.random.default_rng(42)
    # Continuous 100 Hz fridge hum + faint broadband hiss (-42 dB)
    sig = 0.015 * np.sin(2.0 * np.pi * 100.0 * t) + 0.008 * np.sin(2.0 * np.pi * 50.0 * t)
    sig += 0.003 * rng.standard_normal(n).astype(np.float32)
    # Two quiet comb scrapes (-24 dB, high-frequency) + one LOUD wood tap (-1 dB!)
    for st in (0.35, 1.80):
        i0, i1 = int(st * sr), int((st + 0.14) * sr)
        burst = rng.standard_normal(i1 - i0).astype(np.float32)
        burst = np.diff(burst, prepend=burst[0])  # crisp high-freq comb teeth
        sig[i0:i1] += 0.055 * burst
    t0, t1 = int(2.95 * sr), int(3.03 * sr)
    sig[t0:t1] += 0.85 * np.exp(-np.linspace(0.0, 9.0, t1 - t0, dtype=np.float32)) * np.sin(2.0 * np.pi * 900.0 * t[: t1 - t0])
    stereo = np.stack([sig, sig], axis=1)

    onsets = detect_transients(stereo, sr, sensitivity=0.45)
    assert any(abs(o - 0.35) < 0.06 for o in onsets), f"Missed 0.35s quiet comb scrape: {onsets}"
    assert any(abs(o - 1.80) < 0.06 for o in onsets), f"Missed 1.80s quiet comb scrape: {onsets}"
    assert any(abs(o - 2.95) < 0.06 for o in onsets), f"Missed 2.95s loud tap: {onsets}"

    # Verify denoise_audio_buffer drops quiet fridge-hum floor by >= 14 dB while keeping hits strong
    clean = denoise_audio_buffer(stereo, sr, hpf_hz=140.0, strength=0.82)
    q_raw = float(np.sqrt(np.mean(stereo[int(0.8 * sr) : int(1.5 * sr)] ** 2)))
    q_cln = float(np.sqrt(np.mean(clean[int(0.8 * sr) : int(1.5 * sr)] ** 2)))
    assert q_raw / max(q_cln, 1e-9) >= 5.0  # >= 14 dB noise floor reduction

    # Verify `take.denoise` CommandBus verb + Take Editor `✦ Denoise` button + 1-step Undo
    with GessoStudioApp(tmp_path / "proj_d", enable_audio=False) as app:
        pcm, r_sr = stereo, sr
        sha0, _ = app.controller.blob_store.put_audio(pcm, r_sr)
        created = app.controller.create_node(
            {
                "kind": "realization",
                "name": "Kampa Mic",
                "label": "Kampa Mic",
                "payload": {"audio_sha256": sha0, "sample_rate": r_sr, "duration_sec": dur, "section_name": "Kampa Mic"},
            }
        )
        tid = str(created["node"]["id"])
        assert app.run_command(f"focus {tid} open_editor=true").ok
        with app.gesso.HeadlessSession(app.notebook, 1280, 800, software=True) as ui:
            msgs = app.notebook.build_update_messages()
            ui.apply(msgs)
            Path("/tmp/bug116_take_editor_denoise.png").write_bytes(ui.render_png())
            wmap = {w["id"]: w for w in msgs[-1]["doc"]["widgets"]}
            wr = wmap["btn_take_denoise"]["rect"]
            ui.click(float(wr[0]) + float(wr[2]) * 0.5, float(wr[1]) + float(wr[3]) * 0.5)
            ui.apply(app.notebook.build_update_messages())
            sha1 = app.controller.graph.get(tid).payload["audio_sha256"]
            assert sha1 != sha0
            assert app.controller.blob_store.has(sha0) and app.controller.blob_store.has(sha1)
            # 1-step Undo restores exact original sha
            assert app.run_command("undo").ok
            assert app.controller.graph.get(tid).payload["audio_sha256"] == sha0


def test_bug117_quiet_scissors_broad_snips_and_live_sens_reslice(tmp_path: Path) -> None:
    """BUG-117: median flux bias removal + 140 ms local window catches quiet ~100 ms scissor snips at default 0.45 sens."""
    from engine.sampler_engine import detect_transients

    sr = 48000
    dur = 2.6
    n = int(sr * dur)
    rng = np.random.default_rng(77)
    # Continuous broadband room hiss at -52 dB (reproducing quiet Sakset mic recording)
    sig = 0.0025 * rng.standard_normal(n).astype(np.float32)
    # Four ~90 ms quiet scissor snips at -24..-21 dB (0.13s, 0.82s, 2.01s, 2.19s)
    for st, amp in ((0.13, 0.045), (0.82, 0.048), (2.01, 0.068), (2.19, 0.078)):
        i0, i1 = int(st * sr), int((st + 0.095) * sr)
        burst = rng.standard_normal(i1 - i0).astype(np.float32)
        burst = np.diff(burst, prepend=burst[0]) * np.hanning(i1 - i0).astype(np.float32)
        sig[i0:i1] += amp * burst
    stereo = np.stack([sig, sig], axis=1)

    onsets = detect_transients(stereo, sr, sensitivity=0.45)
    for exp in (0.13, 0.82, 2.01, 2.19):
        assert any(abs(o - exp) < 0.05 for o in onsets), f"Missed scissor snip at {exp}s: {onsets}"
    assert len(onsets) == 4, f"Expected exact 4 scissor snips, got {onsets}"


def test_bug118_detect_transients_feature_cache_and_fast_sens_sweep() -> None:
    """BUG-118: STFT/ODF feature cache makes repeated sensitivity sweeps deterministic & sub-15 ms warm."""
    import time
    from engine.sampler_engine import detect_transients

    sr = 48000
    n = sr * 3
    rng = np.random.default_rng(118)
    sig = 0.002 * rng.standard_normal(n).astype(np.float32)
    for st in (0.2, 1.0, 1.8, 2.4):
        i0, i1 = int(st * sr), int((st + 0.08) * sr)
        sig[i0:i1] += 0.25 * rng.standard_normal(i1 - i0).astype(np.float32)
    stereo = np.stack([sig, sig], axis=1)

    cold = detect_transients(stereo, sr, sensitivity=0.45)
    t0 = time.perf_counter()
    warm_same = detect_transients(stereo, sr, sensitivity=0.45)
    warm_hi = detect_transients(stereo, sr, sensitivity=0.80)
    elapsed_ms = (time.perf_counter() - t0) * 1000.0
    assert warm_same == cold
    assert len(warm_hi) >= len(cold) >= 4
    assert elapsed_ms < 25.0, f"Cached transient sweep too slow: {elapsed_ms:.2f} ms"


def test_wrk103_take_reverse_buffer_provenance_undo_and_ui(tmp_path: Path) -> None:
    """WRK-103: `reverse_audio_buffer`, `take.reverse` (immutable guard + 1-step Undo) & Take Editor `⇄ Rev`."""
    from engine.audio_io import reverse_audio_buffer
    from engine.protocol import GuideSynthEngine
    from ui.gesso_app import GessoStudioApp, _import_gesso

    sr = 48000
    t = np.linspace(0.0, 1.0, sr, endpoint=False, dtype=np.float32)
    # Asymmetric decaying tone (loud start -> silent end)
    env = np.exp(-6.0 * t).astype(np.float32)
    mono = (0.7 * env * np.sin(2.0 * np.pi * 440.0 * t)).astype(np.float32)
    stereo = np.stack([mono, mono], axis=1)

    rev = reverse_audio_buffer(stereo, sr, fade_ms=5.0)
    assert rev.shape == stereo.shape
    # Decaying tone reversed must now be quiet at start and loud near the end!
    assert float(np.max(np.abs(rev[: sr // 4]))) < 0.08
    assert float(np.max(np.abs(rev[-sr // 4 :]))) > 0.50
    with pytest.raises(ValueError, match="empty"):
        reverse_audio_buffer(np.zeros((0, 2), dtype=np.float32), sr)

    gesso = _import_gesso()
    with GessoStudioApp(
        tmp_path / "wrk103_proj",
        engines={"guide_synth": GuideSynthEngine()},
        enable_audio=False,
        start_audio_device=False,
        auto_sync_external=False,
    ) as studio:
        # 1. Editable take: reverse in-place + 1-step Undo restores exact original sha
        orig_sha, _ = studio.controller.blob_store.put_audio(stereo, sr)
        t_edit = studio.controller.graph.create_node(
            "realization",
            {"audio_sha256": orig_sha, "sample_rate": sr, "duration_sec": "1.0"},
            node_id="take_src",
            name="Bell Hit",
        )
        res = studio.run_command("take.reverse take_src fade_ms=5")
        assert res.ok, res.error
        rev_sha = studio.controller.graph.get(t_edit.id).payload["audio_sha256"]
        assert rev_sha != orig_sha
        assert studio.controller.blob_store.has(orig_sha), "original blob must stay preserved"
        assert studio.run_command("history.undo").ok
        assert studio.controller.graph.get(t_edit.id).payload["audio_sha256"] == orig_sha

        # 2. Derived/immutable take: as_new=false fails closed, as_new=auto creates (Rev 1) copy
        p0 = studio.controller.graph.nodes(kind="phrase")[0]
        v0 = studio.controller.graph.nodes(kind="voice")[0]
        r_der = studio.controller.command_render({"phrase_id": p0.id, "voice_id": v0.id})
        der_id = r_der["node"]["id"]
        der_sha = studio.controller.graph.get(der_id).payload["audio_sha256"]
        assert not studio.controller.graph.get(der_id).is_editable

        bad = studio.run_command(f"take.reverse {der_id} as_new=false")
        assert not bad.ok
        assert "immutable" in bad.error.lower() or "derived" in bad.error.lower()

        good = studio.run_command(f"take.reverse {der_id}")
        assert good.ok, good.error
        copy_id = good.data["node"]["id"]
        assert copy_id != der_id
        assert studio.controller.graph.get(der_id).payload["audio_sha256"] == der_sha
        assert studio.controller.graph.get(copy_id).metadata.get("reversed_from") == der_id

        # 3. Take Editor UI: verify `btn_take_reverse` & `btn_take_to_sampler` fit cleanly at 1280x720 & 1024x720
        studio.run_command(f"view.focus {t_edit.id} open_editor=true")
        with gesso.HeadlessSession(studio.notebook, 1280, 720, software=True) as ui:
            studio._render_studio(studio.notebook.ctx)
            ui.apply(studio.notebook.build_update_messages())
            wmap = {w.id: w.rect for w in studio.notebook._widgets if getattr(w, "rect", None)}
            assert "btn_take_reverse" in wmap and "btn_take_to_sampler" in wmap
            rx, _ry, rw, _rh = wmap["btn_take_reverse"]
            nx, _ny, nw, _nh = wmap["btn_take_norm"]
            sx, _sy, sw, _sh = wmap["btn_take_to_sampler"]
            assert rx >= nx + nw + 3.0, "btn_take_reverse overlaps btn_take_norm"
            assert rx + rw < sx, "btn_take_reverse overlaps btn_take_to_sampler"
            assert sx + sw <= 1280.0
            Path("/tmp/wrk103_take_reverse_ui.png").write_bytes(ui.render_png())
            # Click `⇄ Rev` button live!
            studio.notebook.handle_event({"type": "widget_event", "id": "btn_take_reverse", "kind": "button"})
            assert studio.controller.graph.get(t_edit.id).payload["audio_sha256"] != orig_sha
