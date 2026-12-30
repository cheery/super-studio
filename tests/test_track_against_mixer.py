"""Offline unit & HTTP API tests for decoupled Track-Against-Mixer rendering (Spec 007 / WRK-010)."""
from __future__ import annotations

import json
import threading
import urllib.error
import urllib.request
from decimal import Decimal
from pathlib import Path
from typing import Any

import numpy as np
import pytest

from core import CycleError, OverlappingAutomationError, ProvenanceGraph
from engine.runner import StudioRunner
from engine.store import AudioBlobStore
from ui.server import create_http_server


def _http_json(base_url: str, method: str, path: str, body: dict[str, Any] | None = None) -> tuple[int, dict[str, Any]]:
    data = json.dumps(body).encode("utf-8") if body is not None else None
    headers = {"Content-Type": "application/json"} if data is not None else {}
    req = urllib.request.Request(f"{base_url}{path}", data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=5) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read().decode("utf-8"))


def _make_tone_clip(
    g: ProvenanceGraph,
    store: AudioBlobStore,
    node_id: str,
    *,
    freq_hz: float = 440.0,
    dur_sec: float = 2.0,
    sr: int = 48000,
    amp: float = 0.25,
) -> str:
    t = np.arange(int(round(dur_sec * sr)), dtype=np.float64) / float(sr)
    sig = (amp * np.sin(2.0 * np.pi * freq_hz * t)).astype(np.float32)
    stereo = np.stack([sig, sig], axis=-1)
    sha, _ = store.put_audio(stereo, sr)
    g.create_node(
        "realization",
        {
            "audio_sha256": sha,
            "sample_rate": sr,
            "duration_sec": Decimal(str(dur_sec)),
            "lead_in_sec": Decimal("0"),
            "tail_sec": Decimal("0"),
            "section_name": node_id,
            "metrics": {},
        },
        node_id=node_id,
        name=node_id,
    )
    return node_id


# ---------------------------------------------------------------------------
# POS-01: Nested Multi-Stem Section "Chorus" Rendered Against Two Different Mixers
# ---------------------------------------------------------------------------


def test_pos01_nested_chorus_rendered_against_two_different_mixers(tmp_path: Path) -> None:
    g = ProvenanceGraph()
    store = AudioBlobStore(tmp_path / "audio")
    runner = StudioRunner(store)
    bpm = g.create_node("decimal", {"value": Decimal("120"), "unit": "bpm"}, node_id="bpm", name="BPM")
    g.bind_tag("project.bpm", bpm.id)

    piano_clip = _make_tone_clip(g, store, "clip_piano", freq_hz=261.63, dur_sec=2.0)
    vocal_clip = _make_tone_clip(g, store, "clip_vocal", freq_hz=523.25, dur_sec=2.0)

    # Reusable multi-stem section "Chorus" (contains both Piano -> piano & Vocal -> lead_vocal)
    chorus = g.create_node(
        "track",
        {
            "name": "Chorus",
            "length_bars": 2,
            "lanes": [
                {"lane_id": "l1", "label": "Piano", "default_channel": "piano"},
                {"lane_id": "l2", "label": "Vocal", "default_channel": "lead_vocal"},
            ],
            "clips": [
                {"clip_id": "cp1", "source_node_id": piano_clip, "lane_id": "l1", "channel": "piano", "start_beat": 0},
                {"clip_id": "cv1", "source_node_id": vocal_clip, "lane_id": "l2", "channel": "lead_vocal", "start_beat": 0},
            ],
        },
        node_id="tr_chorus",
        name="Chorus",
    )

    # "Full Song" places nested Chorus at Beat 0 and Beat 8 (0s and 4s at 120 BPM)
    song = g.create_node(
        "track",
        {
            "name": "Full Song",
            "length_bars": 6,
            "lanes": [{"lane_id": "l_main", "label": "Sections", "default_channel": ""}],
            "clips": [
                {"clip_id": "sec1", "source_node_id": chorus.id, "lane_id": "l_main", "channel": "", "start_beat": 0},
                {"clip_id": "sec2", "source_node_id": chorus.id, "lane_id": "l_main", "channel": "", "start_beat": 8},
            ],
        },
        node_id="tr_song",
        name="Full Song",
    )

    # Stage 1: Dry Stage Mixer (no reverb, zero clips stored in Mixer!)
    ch_dry_p = g.create_node("mix_channel", {"name": "Piano", "channel_key": "piano", "gain_db": 0, "fx": []}, node_id="ch_dry_p")
    ch_dry_v = g.create_node("mix_channel", {"name": "Lead Vocal", "channel_key": "lead_vocal", "gain_db": 0, "fx": []}, node_id="ch_dry_v")
    dry_board = g.create_node("mix_board", {"name": "Dry Stage", "channel_ids": [ch_dry_p.id, ch_dry_v.id]}, node_id="board_dry", name="Dry Stage")

    # Stage 2: Wet Room Stage Mixer (Room Send with 1.8s reverb tail)
    fx_room = g.create_node("fx_chain", {"modules": [{"type": "room", "enabled": True, "wet": 0.9, "decay_sec": 1.8}]}, node_id="fx_room")
    ch_room = g.create_node("mix_channel", {"name": "Room", "channel_key": "room", "fx_chain_node_id": fx_room.id}, node_id="ch_room")
    ch_wet_p = g.create_node(
        "mix_channel",
        {
            "name": "Piano",
            "channel_key": "piano",
            "sends": [{"send_id": "s1", "target_channel_id": ch_room.id, "level": "0.5"}],
        },
        node_id="ch_wet_p",
    )
    ch_wet_v = g.create_node(
        "mix_channel",
        {
            "name": "Lead Vocal",
            "channel_key": "lead_vocal",
            "sends": [{"send_id": "s2", "target_channel_id": ch_room.id, "level": "0.6"}],
        },
        node_id="ch_wet_v",
    )
    wet_board = g.create_node(
        "mix_board",
        {"name": "Wet Room Stage", "channel_ids": [ch_wet_p.id, ch_wet_v.id, ch_room.id]},
        node_id="board_wet",
        name="Wet Room Stage",
    )

    ex_dry = runner.render_track_against_mixer(g, song.id, dry_board.id)
    ex_wet = runner.render_track_against_mixer(g, song.id, wet_board.id)

    assert ex_dry.cache_hit is False
    assert ex_wet.cache_hit is False
    assert ex_dry.node.id != ex_wet.node.id
    assert ex_dry.warnings == ()
    assert ex_wet.warnings == ()
    assert float(Decimal(ex_dry.node.payload["tail_sec"])) == pytest.approx(0.0, abs=0.05)
    assert float(Decimal(ex_wet.node.payload["tail_sec"])) >= 1.2
    assert float(Decimal(ex_wet.node.payload["duration_sec"])) > float(Decimal(ex_dry.node.payload["duration_sec"])) + 1.0

    # Idempotent repeat render -> cache_hit == True!
    ex_dry_2 = runner.render_track_against_mixer(g, song.id, dry_board.id)
    assert ex_dry_2.cache_hit is True
    assert ex_dry_2.node.id == ex_dry.node.id


# ---------------------------------------------------------------------------
# POS-02: Automation Curve Fade-Out + Touching Boundaries + Transitive Stale + Outer Override
# ---------------------------------------------------------------------------


def test_pos02_automation_fade_out_touching_boundaries_and_stale_recompute(tmp_path: Path) -> None:
    g = ProvenanceGraph()
    store = AudioBlobStore(tmp_path / "audio")
    runner = StudioRunner(store)
    bpm = g.create_node("decimal", {"value": Decimal("120"), "unit": "bpm"}, node_id="bpm")
    g.bind_tag("project.bpm", bpm.id)

    clip_id = _make_tone_clip(g, store, "clip_long", freq_hz=440.0, dur_sec=4.0, amp=0.35)

    # Fade out from 0 dB -> -24 dB over beats [0, 4) (0.0s .. 2.0s)
    fade_curve = g.create_node(
        "curve",
        {"points": [{"beat": 0, "value": 0}, {"beat": 4, "value": -24}], "unit": "dB"},
        node_id="curve_fade",
        name="Fade Out",
    )
    # Second curve on touching boundary [4, 8) (VALID, must NOT raise OverlappingAutomationError!)
    hold_curve = g.create_node(
        "curve",
        {"points": [{"beat": 0, "value": -18}, {"beat": 4, "value": -18}], "unit": "dB"},
        node_id="curve_hold",
    )

    tr = g.create_node(
        "track",
        {
            "name": "Automated Track",
            "length_bars": 4,
            "lanes": [{"lane_id": "l1", "label": "Piano", "default_channel": "piano"}],
            "clips": [{"clip_id": "c1", "source_node_id": clip_id, "lane_id": "l1", "channel": "piano", "start_beat": 0}],
            "automations": [
                {"auto_id": "a1", "curve_node_id": fade_curve.id, "lane_id": "l1", "channel": "piano", "param": "gain_db", "start_beat": 0, "duration_beats": 4},
                {"auto_id": "a2", "curve_node_id": hold_curve.id, "lane_id": "l1", "channel": "piano", "param": "gain_db", "start_beat": 4, "duration_beats": 4},
            ],
        },
        node_id="tr_auto",
    )

    ch_p = g.create_node("mix_channel", {"name": "Piano", "channel_key": "piano", "gain_db": 0}, node_id="ch_p")
    board = g.create_node("mix_board", {"name": "Main", "channel_ids": [ch_p.id]}, node_id="board_main")

    ex = runner.render_track_against_mixer(g, tr.id, board.id)
    audio, sr = store.get_audio(ex.node.payload["audio_sha256"])

    # First 0.5s (near 0 dB) must be dramatically louder than [1.5s .. 2.0s] (near -24 dB)
    rms_start = float(np.sqrt(np.mean(audio[: int(0.5 * sr)] ** 2)))
    rms_end_fade = float(np.sqrt(np.mean(audio[int(1.5 * sr) : int(2.0 * sr)] ** 2)))
    assert rms_start > rms_end_fade * 4.0

    # Edit upstream curve node -> rendered arrangement immediately flips STALE -> recompute_all_stale refreshes it!
    orig_sha = ex.node.payload["audio_sha256"]
    g.update_node(fade_curve.id, {"points": [{"beat": 0, "value": -24}, {"beat": 4, "value": 0}], "unit": "dB"})
    assert g.is_stale(ex.node.id) is True

    rep = runner.recompute_all_stale(g)
    assert rep.refreshed_ids == (ex.node.id,)
    assert g.stale_nodes() == ()
    new_node = g.get(ex.node.id)
    assert new_node.payload["audio_sha256"] != orig_sha

    # Now it's a Fade IN, so [1.5s .. 2.0s] is louder than [0.0s .. 0.5s]!
    audio2, sr2 = store.get_audio(new_node.payload["audio_sha256"])
    rms_start_2 = float(np.sqrt(np.mean(audio2[: int(0.5 * sr2)] ** 2)))
    rms_end_2 = float(np.sqrt(np.mean(audio2[int(1.5 * sr2) : int(2.0 * sr2)] ** 2)))
    assert rms_end_2 > rms_start_2 * 4.0


# ---------------------------------------------------------------------------
# POS-03: Unmapped Channel Safe Passthrough Warning
# ---------------------------------------------------------------------------


def test_pos03_unmapped_channel_safe_passthrough_and_warning(tmp_path: Path) -> None:
    g = ProvenanceGraph()
    store = AudioBlobStore(tmp_path / "audio")
    runner = StudioRunner(store)
    bpm = g.create_node("decimal", {"value": Decimal("120"), "unit": "bpm"}, node_id="bpm")
    g.bind_tag("project.bpm", bpm.id)

    violin_clip = _make_tone_clip(g, store, "clip_violin", freq_hz=660.0, dur_sec=1.5, amp=0.3)
    tr = g.create_node(
        "track",
        {
            "name": "Strings Sketch",
            "clips": [{"clip_id": "v1", "source_node_id": violin_clip, "channel": "violin", "start_beat": 0}],
        },
        node_id="tr_strings",
    )
    ch_p = g.create_node("mix_channel", {"name": "Piano", "channel_key": "piano"}, node_id="ch_p")
    board = g.create_node("mix_board", {"name": "Piano Only Desk", "channel_ids": [ch_p.id]}, node_id="board_p")

    ex = runner.render_track_against_mixer(g, tr.id, board.id)
    assert "violin" in ex.node.payload["metrics"]["unmapped_channels"]
    assert any("violin" in w for w in ex.warnings)

    audio, _sr = store.get_audio(ex.node.payload["audio_sha256"])
    assert float(np.sqrt(np.mean(audio ** 2))) > 0.05


# ---------------------------------------------------------------------------
# NEG-01 & NEG-02: Overlapping Automation Curves & Circular Track Nesting Rejected
# ---------------------------------------------------------------------------


def test_neg01_overlapping_automation_curves_rejected() -> None:
    g = ProvenanceGraph()
    c1 = g.create_node("curve", {"points": [{"beat": 0, "value": 0}, {"beat": 6, "value": -6}], "unit": "dB"}, node_id="c1")
    c2 = g.create_node("curve", {"points": [{"beat": 0, "value": -6}, {"beat": 4, "value": 0}], "unit": "dB"}, node_id="c2")

    # Same (channel, param) overlapping [0, 6) and [4, 8) MUST raise OverlappingAutomationError
    with pytest.raises(OverlappingAutomationError, match="lead_vocal\\.gain_db"):
        g.create_node(
            "track",
            {
                "name": "Overlap Track",
                "automations": [
                    {"auto_id": "a1", "curve_node_id": c1.id, "channel": "lead_vocal", "param": "gain_db", "start_beat": 0, "duration_beats": 6},
                    {"auto_id": "a2", "curve_node_id": c2.id, "channel": "lead_vocal", "param": "gain_db", "start_beat": 4, "duration_beats": 4},
                ],
            },
        )

    # Different param (`pan` vs `gain_db`) on same beat range IS allowed!
    tr_ok = g.create_node(
        "track",
        {
            "name": "Parallel Params OK",
            "automations": [
                {"auto_id": "a1", "curve_node_id": c1.id, "channel": "lead_vocal", "param": "gain_db", "start_beat": 0, "duration_beats": 6},
                {"auto_id": "a2", "curve_node_id": c2.id, "channel": "lead_vocal", "param": "pan", "start_beat": 4, "duration_beats": 4},
            ],
        },
    )
    assert len(tr_ok.payload["automations"]) == 2


def test_neg02_nested_track_cycle_rejected() -> None:
    g = ProvenanceGraph()
    tr_a = g.create_node("track", {"name": "Track A", "clips": []}, node_id="tr_a")
    tr_b = g.create_node(
        "track",
        {"name": "Track B", "clips": [{"clip_id": "c1", "source_node_id": tr_a.id, "start_beat": 0}]},
        node_id="tr_b",
    )
    # Placing Track B inside Track A forms A -> B -> A cycle -> CycleError!
    with pytest.raises(CycleError):
        g.update_node(
            tr_a.id,
            {"name": "Track A", "clips": [{"clip_id": "c2", "source_node_id": tr_b.id, "start_beat": 0}]},
        )


# ---------------------------------------------------------------------------
# HTTP API: Render Arrangement + Add Automation (Atomic Rollback on 400 Overlap)
# ---------------------------------------------------------------------------


def test_http_api_render_arrangement_and_atomic_automation_overlap(tmp_path: Path) -> None:
    server, _app = create_http_server(tmp_path / "proj", host="127.0.0.1", port=0)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base_url = f"http://127.0.0.1:{port}"
    try:
        # Render instant guide clip
        status, r1 = _http_json(
            base_url,
            "POST",
            "/api/commands/render",
            {"phrase_id": "phrase_piano", "voice_id": "voice_piano", "engine_id": "guide_synth"},
        )
        assert status == 200
        clip_id = r1["node"]["id"]

        # Place clip on starter `track_song` routed to `"piano"` AND one routed to unmapped `"synth_pad"`
        status, _upd = _http_json(
            base_url,
            "PUT",
            "/api/nodes/track_song",
            {
                "payload": {
                    "name": "Main Arrangement",
                    "length_bars": 8,
                    "lanes": [
                        {"lane_id": "lane_piano", "label": "Piano", "default_channel": "piano"},
                        {"lane_id": "lane_pad", "label": "Pad", "default_channel": "synth_pad"},
                    ],
                    "clips": [
                        {"clip_id": "c1", "source_node_id": clip_id, "lane_id": "lane_piano", "channel": "piano", "start_beat": 0},
                        {"clip_id": "c2", "source_node_id": clip_id, "lane_id": "lane_pad", "channel": "synth_pad", "start_beat": 4},
                    ],
                    "automations": [],
                }
            },
        )
        assert status == 200

        # Add valid automation curve [0, 4) on piano.gain_db
        status, a1 = _http_json(
            base_url,
            "POST",
            "/api/commands/add-automation",
            {
                "track_id": "track_song",
                "channel": "piano",
                "param": "gain_db",
                "start_beat": 0,
                "duration_beats": 4,
                "points": [{"beat": 0, "value": -12}, {"beat": 4, "value": 0}],
            },
        )
        assert status == 201
        curve_count_before = len([n for n in a1["state"]["nodes"] if n["kind"] == "curve"])

        # Add overlapping automation curve [2, 6) on piano.gain_db -> 400 OVERLAPPING_AUTOMATION + NO orphan curve!
        status, err = _http_json(
            base_url,
            "POST",
            "/api/commands/add-automation",
            {
                "track_id": "track_song",
                "channel": "piano",
                "param": "gain_db",
                "start_beat": 2,
                "duration_beats": 4,
                "points": [{"beat": 0, "value": 0}, {"beat": 4, "value": -12}],
            },
        )
        assert status == 400
        assert err["code"] == "OVERLAPPING_AUTOMATION"

        _, st = _http_json(base_url, "GET", "/api/state")
        curve_count_after = len([n for n in st["nodes"] if n["kind"] == "curve"])
        assert curve_count_after == curve_count_before
        assert st["track_routing"]["track_song"]["piano"] == 1
        assert st["track_routing"]["track_song"]["synth_pad"] == 1
        assert "piano" in st["board_channels"]["mix_master"]
        assert "synth_pad" not in st["board_channels"]["mix_master"]

        # Render Track × Mixer -> serves real RIFF WAV + flags `synth_pad` as unmapped
        status, rend = _http_json(
            base_url,
            "POST",
            "/api/commands/render-arrangement",
            {"track_id": "track_song", "mixer_id": "mix_master"},
        )
        assert status == 200
        assert rend["cache_hit"] is False
        assert rend["unmapped_channels"] == ["synth_pad"]
        assert len(rend["warnings"]) == 1
        with urllib.request.urlopen(f"{base_url}{rend['audio_url']}", timeout=5) as resp:
            assert resp.read(4) == b"RIFF"
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


def test_bug008_and_bug009_clean_mixer_and_live_automation_playback() -> None:
    """BUG-008 & BUG-009 regression: Mixer strips have zero Direct source override; live playback evaluates automation curves."""
    app_js = Path("/home/henri/super-studio/ui/static/app.js").read_text(encoding="utf-8")
    assert "Direct source" not in app_js
    assert "assign_channel_id:" not in app_js
    assert "playTrackAgainstMixer" in app_js
    assert "buildAutomationCurveArray" in app_js
    assert "setValueCurveAtTime" in app_js


def test_bug034_automation_fade_out_holds_terminal_value_through_tail() -> None:
    """BUG-034: Fade-out automation must hold its final attenuated value past end_beat instead of popping back to 0 dB."""
    from engine.mixer_dsp import evaluate_automation_samples

    sr = 48000
    bpm = 120.0  # 2 beats/sec -> 4 beats = 2.0s; total audio = 4.0s (2.0s fade + 2.0s tail!)
    segs = [(0.0, 4.0, [{"beat": 0.0, "value": 0.0, "interp": "linear"}, {"beat": 4.0, "value": -28.0, "interp": "linear"}])]
    vals = evaluate_automation_samples(
        segs,
        num_samples=int(4.0 * sr),
        sample_rate=sr,
        bpm=bpm,
        lead_in_sec=0.0,
        default_value=0.0,
    )
    assert vals[0] == pytest.approx(0.0, abs=0.05)
    assert vals[int(1.99 * sr)] < -27.5
    # Critical: samples AFTER beat 4 (2.0s .. 4.0s tail) must stay latched at -28.0 dB, NEVER snap back to 0.0 dB!
    assert float(np.max(vals[int(2.0 * sr) :])) == pytest.approx(-28.0, abs=1e-6)
    assert float(np.min(vals[int(2.0 * sr) :])) == pytest.approx(-28.0, abs=1e-6)


def test_bug128_automation_holds_value_across_gaps_between_blocks() -> None:
    """BUG-128: Fade-in block followed by a gap and fade-out block must hold the fade-in end value across the gap (and preserve outer-track overlap precedence)."""
    from engine.mixer_dsp import evaluate_automation_samples

    sr = 48000
    bpm = 120.0  # 2 beats/sec -> 16 beats = 8.0s
    segs = [
        (2.0, 2.0, [{"beat": 0.0, "value": 0.0, "interp": "linear"}, {"beat": 2.0, "value": 1.0, "interp": "linear"}]),
        (10.0, 2.0, [{"beat": 0.0, "value": 1.0, "interp": "linear"}, {"beat": 2.0, "value": 0.0, "interp": "linear"}]),
    ]
    vals = evaluate_automation_samples(
        segs,
        num_samples=int(8.0 * sr),
        sample_rate=sr,
        bpm=bpm,
        lead_in_sec=0.0,
        default_value=0.0,
    )
    def _at_beat(b: float) -> float:
        return float(vals[int(round(b * 0.5 * sr))])

    assert _at_beat(1.0) == pytest.approx(0.0, abs=1e-5)   # Before block 1: default
    assert _at_beat(3.0) == pytest.approx(0.5, abs=1e-3)   # Mid fade-in
    assert _at_beat(4.5) == pytest.approx(1.0, abs=1e-5)   # Gap start: MUST HOLD 1.0!
    assert _at_beat(7.0) == pytest.approx(1.0, abs=1e-5)   # Gap middle: MUST HOLD 1.0!
    assert _at_beat(9.5) == pytest.approx(1.0, abs=1e-5)   # Gap end: MUST HOLD 1.0!
    assert _at_beat(11.0) == pytest.approx(0.5, abs=1e-3)  # Mid fade-out
    assert _at_beat(14.0) == pytest.approx(0.0, abs=1e-5)  # Tail after block 2: holds 0.0

    # Outer-track overlap precedence still wins over inner-track curve without clobbering inner tail!
    overlap_segs = [
        (0.0, 10.0, [{"beat": 0.0, "value": 0.0, "interp": "linear"}, {"beat": 10.0, "value": 1.0, "interp": "linear"}]),
        (2.0, 4.0, [{"beat": 0.0, "value": 0.9, "interp": "linear"}, {"beat": 4.0, "value": 0.9, "interp": "linear"}]),
    ]
    ov = evaluate_automation_samples(
        overlap_segs,
        num_samples=int(6.0 * sr),
        sample_rate=sr,
        bpm=bpm,
        lead_in_sec=0.0,
        default_value=0.0,
    )
    assert float(ov[int(round(4.0 * 0.5 * sr))]) == pytest.approx(0.9, abs=1e-3)   # Inside outer override
    assert float(ov[int(round(8.0 * 0.5 * sr))]) == pytest.approx(0.8, abs=1e-3)   # Inner resumes cleanly after outer
    assert float(ov[int(round(11.0 * 0.5 * sr))]) == pytest.approx(1.0, abs=1e-3)  # Final hold from latest end_beat



