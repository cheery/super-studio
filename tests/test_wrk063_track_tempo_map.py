"""Offline & audio-DSP tests for `WRK-063` / `SPEC-056`:
Closed-form Track Tempo Map (`channel="master", param="bpm"`) supporting accelerando, ritardando,
and section tempo changes across offline bounce, live playback, beat-locked automation, and playhead.
"""
from __future__ import annotations

import math
import os
from pathlib import Path
import wave

import numpy as np

from core.tempo_map import TempoMap, clamp_bpm
from engine.audio_io import read_audio_file
from engine.mixer_dsp import evaluate_automation_samples
from ui.gesso_app import GessoStudioApp


def _detect_peak_onsets_sec(stereo: np.ndarray, sr: int, *, min_gap_sec: float = 0.22) -> list[float]:
    """Simple RMS-envelope onset detector for crisp percussive/staccato beat pulses."""
    mono = 0.5 * (stereo[:, 0] + stereo[:, 1]) if stereo.ndim == 2 else stereo
    hop = 240  # 5 ms at 48 kHz
    win = 480  # 10 ms
    n_hops = max(0, (len(mono) - win) // hop)
    env = np.empty(n_hops, dtype=np.float64)
    for i in range(n_hops):
        seg = mono[i * hop : i * hop + win]
        env[i] = float(np.sqrt(np.mean(seg * seg) + 1e-12))
    if len(env) < 4:
        return []
    diff = np.maximum(0.0, np.diff(env, prepend=env[0]))
    thresh = max(0.015, float(np.max(diff)) * 0.28)
    onsets: list[float] = []
    min_gap_hops = int(round(min_gap_sec * sr / hop))
    last_i = -min_gap_hops
    for i in range(1, len(diff) - 1):
        if i - last_i < min_gap_hops:
            continue
        if diff[i] >= thresh and diff[i] >= diff[i - 1] and diff[i] >= diff[i + 1]:
            onsets.append((i * hop) / float(sr))
            last_i = i
    return onsets


def test_pos01_tempo_map_closed_form_math_and_invertibility() -> None:
    """POS-01: Exact analytical integration `60 -> 120 BPM` over 4 beats == `4 * ln(2)` and exact inverse."""
    pts = [
        {"beat": 0.0, "value": 60.0, "interp": "linear"},
        {"beat": 4.0, "value": 120.0, "interp": "step"},
        {"beat": 8.0, "value": 90.0, "interp": "linear"},
        {"beat": 12.0, "value": 150.0, "interp": "linear"},
    ]
    tm = TempoMap.from_automation_segments(100.0, [(0.0, 12.0, pts)])
    assert not tm.is_constant

    # Exact closed-form integral: int_0^4 60 / (60 + 15*b) db = 4 * ln(2)
    expected_b4 = 4.0 * math.log(2.0)
    assert abs(tm.beat_to_sec(4.0) - expected_b4) < 1e-10
    assert abs(tm.bpm_at_beat(2.0) - 90.0) < 1e-9

    # Step segment beats 4..8 stays at 120 BPM (exact 2.0 s)
    assert abs((tm.beat_to_sec(8.0) - tm.beat_to_sec(4.0)) - 2.0) < 1e-10
    assert abs(tm.bpm_at_beat(6.0) - 120.0) < 1e-9

    # Tail past beat 12 latches at 150 BPM (0.4 s per beat)
    assert abs((tm.beat_to_sec(16.0) - tm.beat_to_sec(12.0)) - 1.6) < 1e-10
    assert abs(tm.bpm_at_beat(20.0) - 150.0) < 1e-9

    # Strict monotonicity & round-trip invertibility across ramps, steps, and tail
    prev_t = -1.0
    for b in np.linspace(0.0, 24.0, 121):
        t = tm.beat_to_sec(float(b))
        assert t > prev_t
        prev_t = t
        b_back = tm.sec_to_beat(t)
        assert abs(b_back - float(b)) < 1e-9, f"Round-trip drift at beat {b}: got {b_back}"

    # Beat-locked automation evaluation under tempo ramp: linear 0..1 over beats 0..4 must hit 0.5 at beat 2.0!
    sr = 1000
    n_s = int(math.ceil(tm.beat_to_sec(5.0) * sr))
    arr = evaluate_automation_samples(
        [(0.0, 4.0, [{"beat": 0.0, "value": 0.0, "interp": "linear"}, {"beat": 4.0, "value": 1.0, "interp": "linear"}])],
        num_samples=n_s,
        sample_rate=sr,
        bpm=100.0,
        lead_in_sec=0.0,
        default_value=0.0,
        tempo_map=tm,
    )
    idx_b2 = int(round(tm.beat_to_sec(2.0) * sr))
    assert abs(float(arr[idx_b2]) - 0.5) < 0.005


def test_pos02_accelerando_ritardando_offline_live_and_playhead(tmp_path: Path) -> None:
    """POS-02: 4-bar Track sweeping 90 -> 160 -> 75 BPM renders accelerando + ritardando in offline & live Play."""
    app = GessoStudioApp(tmp_path / "proj_wrk063", enable_audio=True, start_audio_device=False)
    try:
        # 1. Create a crisp 4-bar Acid 303 + Drum quarter-note pulse (16 beats)
        p_id = str(app.run_command('phrase.create name="TempoPulse" bars=4', toast=False).data["node"]["id"])
        mel = [48, 55, 51, 58, 48, 55, 53, 60, 48, 55, 51, 58, 53, 55, 51, 48]
        for i, pitch in enumerate(mel):
            assert app.run_command(f"note.add {p_id} pitch={pitch} beat={i} dur=0.45 vel=112", toast=False).ok
        v_id = str(
            app.run_command(
                'voice.create name="AcidTempo" role=instrument engine=wasm_synth cartridge=gestate_acid_303_v1',
                toast=False,
            ).data["node"]["id"]
        )
        assert app.run_command(f"voice.update {v_id} knob.cutoff=0.55 knob.resonance=0.65 knob.decay=0.32", toast=False).ok
        tk_id = str(app.run_command(f"render.run {p_id} {v_id} seed=11", toast=False).data["node"]["id"])

        tr_id = str(app.run_command("track.create name=TempoMapDemo bars=4", toast=False).data["node"]["id"])
        ln_id = app.controller.graph.get(tr_id).payload["lanes"][0]["lane_id"]
        assert app.run_command(f"track.add_clip {tr_id} {tk_id} lane={ln_id} beat=0 channel=piano", toast=False).ok
        assert app.run_command(f"view.focus {tr_id} open_editor=true", toast=False).ok

        # 2. Create canonical `master.bpm` tempo curve: 90 BPM (beat 0) -> 160 BPM (beat 8) -> 75 BPM (beat 16)
        r_bpm = app.run_command(
            f"track.add_auto {tr_id} channel=master param=bpm beat=0 dur=16 from=90 to=75",
            toast=False,
        )
        assert r_bpm.ok, r_bpm.error
        cid_bpm = str(r_bpm.data["curve"]["id"])
        assert app.run_command(f"curve.add_point {cid_bpm} beat=8 value=160 interp=linear", toast=False).ok

        # Also combine with a `WRK-062` cutoff curve so both features are verified together!
        r_cut = app.run_command(
            f"track.add_auto {tr_id} channel=voice:{v_id} param=knob.cutoff beat=0 dur=16 from=0.25 to=0.30",
            toast=False,
        )
        assert r_cut.ok, r_cut.error
        cid_cut = str(r_cut.data["curve"]["id"])
        assert app.run_command(f"curve.add_point {cid_cut} beat=8 value=0.85 interp=linear", toast=False).ok

        tm_ref = TempoMap.from_automation_segments(
            120.0,
            [(0.0, 16.0, [{"beat": 0.0, "value": 90.0, "interp": "linear"}, {"beat": 8.0, "value": 160.0, "interp": "linear"}, {"beat": 16.0, "value": 75.0, "interp": "linear"}])],
        )
        expected_sec = tm_ref.beat_to_sec(16.0)
        exact_formula = (480.0 / 70.0) * math.log(160.0 / 90.0) + (480.0 / 85.0) * math.log(160.0 / 75.0)
        assert abs(expected_sec - exact_formula) < 1e-9

        # 3. Offline bounce (`track.render`)
        b_res = app.run_command(f"track.render {tr_id} mixer=mix_master seed=11", toast=False)
        assert b_res.ok, b_res.error
        mix_n = app.controller.graph.get(str(b_res.data["node"]["id"]))
        off_pcm, sr = read_audio_file(app.controller.blob_store.path_for(str(mix_n.payload["audio_sha256"])))
        off_dur = len(off_pcm) / float(sr)
        # Duration is exact `expected_sec` + WASM cartridge tail (0.6s) + mixer room send tail (up to 3.0s)
        assert expected_sec <= off_dur <= expected_sec + 4.0, f"Expected ~{expected_sec:.2f}s (+tail), got {off_dur:.2f}s"

        # Verify actual acoustic onset spacing matches accelerando (fast near beat 8) -> ritardando (slow near beat 15)!
        onsets = _detect_peak_onsets_sec(off_pcm, sr, min_gap_sec=0.25)
        assert len(onsets) >= 14, f"Expected >= 14 detected note onsets, got {len(onsets)}: {onsets}"
        iois = [onsets[i + 1] - onsets[i] for i in range(len(onsets) - 1)]
        # Beats 0..2 (~90-105 BPM -> ~0.62s/beat), beats 6..9 (~145-160 BPM -> ~0.39s/beat), beats 12..15 (~85-95 BPM -> ~0.66s/beat)
        early_ioi = float(np.median(iois[:3]))
        mid_ioi = float(np.median(iois[5:9]))
        late_ioi = float(np.median(iois[-3:]))
        assert mid_ioi < early_ioi * 0.78, f"Expected accelerando in middle: early={early_ioi:.3f}s, mid={mid_ioi:.3f}s"
        assert late_ioi > mid_ioi * 1.40, f"Expected ritardando at end: mid={mid_ioi:.3f}s, late={late_ioi:.3f}s"

        dump_path = os.environ.get("WRK063_DUMP_WAV")
        if dump_path:
            out_p = Path(dump_path)
            out_p.parent.mkdir(parents=True, exist_ok=True)
            i16 = np.clip(off_pcm * 32767.0, -32768, 32767).astype(np.int16)
            with wave.open(str(out_p), "wb") as wf:
                wf.setnchannels(2); wf.setsampwidth(2); wf.setframerate(sr)
                wf.writeframes(i16.tobytes())

        # 4. Live Track playback (`_sync_audio_for_track`) + loop range + playhead `sec_to_beat`
        assert app._sync_audio_for_track()
        live_tm = app._live_track_tempo_map
        assert live_tm is not None and not live_tm.is_constant
        assert abs(live_tm.beat_to_sec(16.0) - expected_sec) < 1e-6

        # Loop bounds beats 4..8 must match exact tempo-mapped frame window
        app._tr_loop_range = (4.0, 8.0)
        app._tr_loop_enabled = True
        lf0, lf1 = app._compute_track_loop_frames(app._tr_loop_max_frames)
        assert abs((lf0 / float(sr)) - live_tm.beat_to_sec(4.0)) < 0.005
        assert abs((lf1 / float(sr)) - live_tm.beat_to_sec(8.0)) < 0.005

        # Live audio stream has same accelerando/ritardando timing as offline bounce!
        app.audio.set_loop(0, app._tr_loop_max_frames)
        app.audio.set_transport_gates(mix_enabled=True, notes_enabled=False)
        app.audio.playing = True
        app.audio.advancing = True
        app.audio.seek(0)
        n_blocks = int(math.ceil(expected_sec * sr / 4096.0))
        live_pcm = np.concatenate([app.audio.fill(4096) for _ in range(n_blocks)], axis=0)
        live_onsets = _detect_peak_onsets_sec(live_pcm, sr, min_gap_sec=0.25)
        assert len(live_onsets) >= 14
        live_iois = [live_onsets[i + 1] - live_onsets[i] for i in range(len(live_onsets) - 1)]
        assert float(np.median(live_iois[5:9])) < float(np.median(live_iois[:3])) * 0.78
        assert float(np.median(live_iois[-3:])) > float(np.median(live_iois[5:9])) * 1.40

        # Live transport overlay playhead converts `pos_sec` back via `live_tm.sec_to_beat` without crashing
        app.play_mode = "track"
        app.is_playing = True
        app.audio.seek(int(round(live_tm.beat_to_sec(8.0) * sr)))
        app.audio.fill(64)
        ov = app._build_transport_overlay()
        assert ov is not None
        assert abs(live_tm.sec_to_beat(app.audio.position / float(sr)) - 8.0) < 0.02
    finally:
        app.close()


def test_neg01_extreme_bpm_clamping_and_constant_parity() -> None:
    """NEG-01: Extreme/zero/negative/NaN BPM values clamp safely into [20, 320]; constant maps preserve exact timing."""
    assert clamp_bpm(0.0) == 20.0
    assert clamp_bpm(-50.0) == 20.0
    assert clamp_bpm(999.0) == 320.0
    assert clamp_bpm(float("nan")) == 120.0

    tm_bad = TempoMap.from_automation_segments(
        120.0,
        [(0.0, 8.0, [{"beat": 0.0, "value": -50.0, "interp": "linear"}, {"beat": 4.0, "value": 0.0, "interp": "linear"}, {"beat": 8.0, "value": 999.0, "interp": "linear"}])],
    )
    for b in (0.0, 2.0, 4.0, 6.0, 8.0, 12.0):
        t = tm_bad.beat_to_sec(b)
        assert math.isfinite(t) and t >= 0.0
        assert abs(tm_bad.sec_to_beat(t) - b) < 1e-8
    assert tm_bad.bpm_at_beat(0.0) == 20.0
    assert tm_bad.bpm_at_beat(8.0) == 320.0

    tm_const = TempoMap.from_automation_segments(128.0, [])
    assert tm_const.is_constant
    for b in (0.0, 1.0, 4.5, 16.0, 64.0):
        assert abs(tm_const.beat_to_sec(b) - (b * 60.0 / 128.0)) < 1e-12
        assert abs(tm_const.sec_to_beat(b * 60.0 / 128.0) - b) < 1e-12


def test_bug068_tempo_map_local_sig_dedup_and_disk_cache(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """BUG-068: constant-BPM spans skip re-synthesis, identical flat-tempo placements share 1 render & disk cache hits."""
    from engine import runner_mix
    from ui.server import StudioApp

    cache_dir = tmp_path / "wasm_auto_cache"
    monkeypatch.setenv("SUPER_STUDIO_WASM_AUTO_CACHE_DIR", str(cache_dir))
    runner_mix._AUTO_WASM_RAM_CACHE.clear()

    # 1) Pure TempoMap.clip_local_signature checks
    tm = TempoMap.from_automation_segments(
        82.0,
        [(0.0, 48.0, [
            {"beat": 0.0, "value": 82.0, "interp": "linear"},
            {"beat": 16.0, "value": 82.0, "interp": "linear"},
            {"beat": 32.0, "value": 138.0, "interp": "linear"},
            {"beat": 48.0, "value": 138.0, "interp": "linear"},
        ])],
    )
    # Flat 82 BPM span matching ref_bpm=82.0 -> None (0 ms skip!)
    assert tm.clip_local_signature(0.0, 16.0, ref_bpm=82.0) is None
    # Two clips inside the flat 138 BPM region produce identical shift-invariant signatures!
    sig_a = tm.clip_local_signature(32.0, 40.0, ref_bpm=82.0)
    sig_b = tm.clip_local_signature(40.0, 48.0, ref_bpm=82.0)
    assert sig_a is not None and sig_a == sig_b
    # Ramp region differs from flat region
    sig_ramp = tm.clip_local_signature(16.0, 32.0, ref_bpm=82.0)
    assert sig_ramp is not None and sig_ramp != sig_a

    # 2) End-to-end batch_render_automated_wasm_clips deduplicates & persists to disk cache
    app = StudioApp(tmp_path / "proj_bug068")
    g = app.graph
    g.update_node(g.resolve_tag("project.bpm").id, {"value": "82", "unit": "bpm"})
    ph = g.create_node(
        "phrase",
        {
            "name": "Acid Riff",
            "length_bars": 2,
            "notes": [
                {"start_beat": 0.0, "dur_beats": 1.0, "pitch": 48, "velocity": 100},
                {"start_beat": 2.0, "dur_beats": 1.0, "pitch": 55, "velocity": 100},
            ],
        },
    )
    vc = g.create_node(
        "voice",
        {
            "name": "Acid",
            "role": "instrument",
            "engine_id": "wasm_synth",
            "model_ref": "gestate_acid_303_v1",
            "default_params": {},
        },
    )
    take = app.runner.render_realization(g, ph.id, vc.id, seed=7).node
    render_calls = 0
    orig_render = app.runner._engines["wasm_synth"].render

    def _counting_render(req):
        nonlocal render_calls
        render_calls += 1
        return orig_render(req)

    monkeypatch.setattr(app.runner._engines["wasm_synth"], "render", _counting_render)

    # 3 placements: beat 0 (flat 82 BPM -> skipped!), beat 32 & beat 40 (both flat 138 BPM -> 1 shared render!)
    items = [(0, take, "acid", 0.0), (1, take, "acid", 32.0), (2, take, "acid", 40.0)]
    res1 = app.runner.batch_render_automated_wasm_clips(
        g, items, auto_by_target={}, bpm=82.0, sample_rate=48000, tempo_map=tm, skip_eval=True
    )
    assert 0 not in res1  # Beat 0 reused cached take WAV with 0 renders!
    assert 1 in res1 and 2 in res1
    assert render_calls == 1  # Beats 32 & 40 deduplicated into 1 WASM synthesis!

    # Simulate process restart: clear RAM cache -> disk cache serves both with 0 WASM renders!
    runner_mix._AUTO_WASM_RAM_CACHE.clear()
    res2 = app.runner.batch_render_automated_wasm_clips(
        g, items, auto_by_target={}, bpm=82.0, sample_rate=48000, tempo_map=tm, skip_eval=True
    )
    assert 1 in res2 and 2 in res2
    assert render_calls == 1  # Zero extra renders on restart!
    assert np.allclose(res1[1][0], res2[1][0])


def test_bug126_bpm_curve_bounds_presets_and_corrupted_unit_recovery(tmp_path: Path) -> None:
    """BUG-126: BPM curves use full `[20, 320]` bounds (so `222 -> 234 BPM` is grabbable inside plot), BPM/send/norm presets never overwrite `unit` with `dB`, and corrupted `unit="dB"` on `target_param="bpm"` still opens & recovers as BPM."""
    from ui.gesso_app import GessoStudioApp

    with GessoStudioApp(tmp_path / "proj_bug126", clean_starter=True, enable_audio=False) as studio:
        g = studio.controller.graph
        assert studio.run_command("node.set #project.bpm 222").ok

        # 1. Creating BPM Tempo Ramp at 222 BPM sets unit="bpm" and stays inside [20, 320]
        r_add = studio.run_command("track.add_auto track_song channel=master param=bpm beat=0 dur=4 from=222 to=234")
        assert r_add.ok
        cid = str(r_add.data["curve_id"])
        cv = g.get(cid)
        assert cv.payload.get("unit") == "bpm"
        lo, hi, lo_l, hi_l, hard = studio._curve_bounds_meta(cv)
        assert (lo, hi, hard) == (20.0, 320.0, True)
        assert "20 BPM" in lo_l and "320 BPM" in hi_l

        # 2. Simulate pre-fix corrupted curve (`target_param="bpm"`, `unit="dB"`, points `0/-6`):
        #    `_curve_bounds_meta` must STILL classify it as BPM `[20, 320]`, NOT `-24..+6 dB`!
        corrupt = cv.payload_copy()
        corrupt["unit"] = "dB"
        corrupt["points"] = [
            {"beat": 0.0, "value": 0.0, "interp": "linear"},
            {"beat": 0.8, "value": -6.0, "interp": "linear"},
            {"beat": 3.2, "value": -6.0, "interp": "linear"},
            {"beat": 4.0, "value": 0.0, "interp": "linear"},
        ]
        assert studio.controller.update_node(cid, {"payload": corrupt})
        assert studio._curve_bounds_meta(g.get(cid))[:2] == (20.0, 320.0)

        # 3. `curve.apply_preset` on BPM curve keeps `unit="bpm"` and generates real BPM ramps around 222 BPM!
        assert studio.run_command(f"curve.apply_preset {cid} preset=fade_out").ok
        cv_rit = g.get(cid)
        assert cv_rit.payload.get("unit") == "bpm"
        pts_rit = [(float(p["beat"]), float(p["value"])) for p in cv_rit.payload["points"]]
        assert pts_rit == [(0.0, 222.0), (4.0, 202.0)]

        assert studio.run_command(f"curve.apply_preset {cid} preset=fade_in").ok
        pts_acc = [(float(p["beat"]), float(p["value"])) for p in g.get(cid).payload["points"]]
        assert pts_acc == [(0.0, 222.0), (4.0, 242.0)]

        assert studio.run_command(f"curve.apply_preset {cid} preset=duck").ok
        pts_dip = [(float(p["beat"]), float(p["value"])) for p in g.get(cid).payload["points"]]
        assert pts_dip == [(0.0, 222.0), (0.8, 206.0), (3.2, 206.0), (4.0, 222.0)]

        assert studio.run_command(f"curve.apply_preset {cid} preset=flat").ok
        pts_fl = [(float(p["beat"]), float(p["value"])) for p in g.get(cid).payload["points"]]
        assert pts_fl == [(0.0, 222.0), (4.0, 222.0)]

        # Pan presets must be rejected cleanly on a BPM curve (fail-closed)
        assert not studio.run_command(f"curve.apply_preset {cid} preset=pan_lr").ok

        # 4. Headless Curve Editor UI: shows BPM presets (`Accel ↑`, `Ritard ↓`, `Push +`, `Dip −`, `= Base`),
        #    hides Pan presets, renders `222 -> 202 BPM` inside the plot, and clicking `Ritard ↓` works live!
        assert studio.run_command(f"view.focus {cid} open_editor=true").ok
        gesso = studio.gesso
        with gesso.HeadlessSession(studio.notebook, 1280, 720, software=True) as ui:
            msgs = studio.notebook.build_update_messages()
            ui.apply(msgs)
            wmap = {w["id"]: w for w in msgs[-1]["doc"]["widgets"]}
            assert wmap["btn_cv_pre_fade_in"]["label"] == "Accel ↑"
            assert wmap["btn_cv_pre_fade_out"]["label"] == "Ritard ↓"
            assert wmap["btn_cv_pre_boost"]["label"] == "Push +"
            assert wmap["btn_cv_pre_duck"]["label"] == "Dip −"
            assert wmap["btn_cv_pre_flat"]["label"] == "= Base"
            assert "btn_cv_pre_pan_lr" not in wmap
            assert "btn_cv_pre_pan_rl" not in wmap

            # Click `Ritard ↓` -> sets `222 -> 202 BPM` and keeps both points inside visible plot Y!
            rr = wmap["btn_cv_pre_fade_out"]["rect"]
            ui.click(rr[0] + rr[2] * 0.5, rr[1] + rr[3] * 0.5)
            msgs2 = studio.notebook.build_update_messages()
            ui.apply(msgs2)
            cv_now = g.get(cid)
            assert [(float(p["beat"]), float(p["value"])) for p in cv_now.payload["points"]] == [(0.0, 222.0), (4.0, 202.0)]
            _, ly0 = studio._curve_bv_to_local(cv_now, 0.0, 222.0)
            _, ly1 = studio._curve_bv_to_local(cv_now, 4.0, 202.0)
            _, _, _, ch = studio._curve_rect
            assert 18.0 <= ly0 <= ch - 38.0
            assert 18.0 <= ly1 <= ch - 38.0
            Path("/tmp/bug126_bpm_curve_editor.png").write_bytes(ui.render_png())

        # 5. Send curve preset must preserve `unit="send"` (never overwrite to `"dB"`)
        r_snd = studio.run_command("track.add_auto track_song channel=master param=send.room beat=0 dur=4 from=0 to=0.85")
        assert r_snd.ok
        sid = str(r_snd.data["curve_id"])
        assert studio.run_command(f"curve.apply_preset {sid} preset=fade_in").ok
        scv = g.get(sid)
        assert scv.payload.get("unit") == "send"
        assert [(float(p["beat"]), float(p["value"])) for p in scv.payload["points"]] == [(0.0, 0.0), (4.0, 0.85)]

