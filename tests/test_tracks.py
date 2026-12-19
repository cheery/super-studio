"""Offline unit & HTTP API tests for Track arrangement nodes & lossless Track bounce (Spec 005)."""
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

from core import PayloadValidationError, ProvenanceGraph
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


# ---------------------------------------------------------------------------
# POS-01 & POS-02: Place Same Clip Twice + Exact Timing + Idempotency + Transitive Stale Recompute
# ---------------------------------------------------------------------------


def test_pos01_and_pos02_track_bounce_timing_idempotency_and_transitive_recompute(tmp_path: Path) -> None:
    g = ProvenanceGraph()
    store = AudioBlobStore(tmp_path / "audio")
    runner = StudioRunner(store)

    bpm = g.create_node("decimal", {"value": Decimal("120"), "unit": "bpm"}, node_id="bpm")
    g.bind_tag("project.bpm", bpm.id)

    phrase = g.create_node(
        "phrase",
        {
            "name": "motif_1bar",
            "length_bars": 1,
            "notes": [
                {"start_beat": 0, "dur_beats": 1, "pitch": 61, "velocity": 100},
                {"start_beat": 1, "dur_beats": 1, "pitch": 65, "velocity": 100},
                {"start_beat": 2, "dur_beats": 2, "pitch": 68, "velocity": 100},
            ],
            "lyrics_text": "",
            "language": "fi",
        },
        node_id="p1",
    )
    voice = g.create_node(
        "voice",
        {
            "name": "Guide Piano",
            "role": "instrument",
            "caption": "piano",
            "engine_id": "guide_synth",
            "model_ref": "guide",
            "default_params": {},
        },
        node_id="v1",
    )
    clip_ex = runner.render_realization(g, phrase.id, voice.id, seed=42)
    clip_id = clip_ex.node.id
    assert float(Decimal(clip_ex.node.payload["duration_sec"])) == pytest.approx(2.0, abs=0.05)

    # Glue the exact same clip at beat 0 (0.0s) and beat 4 (2.0s)
    track = g.create_node(
        "track",
        {
            "name": "Piano Arrangement",
            "length_bars": 4,
            "clips": [
                {"clip_id": "c1", "realization_id": clip_id, "start_beat": 0, "gain_db": 0, "label": "Bar 1"},
                {"clip_id": "c2", "realization_id": clip_id, "start_beat": 4, "gain_db": -3, "label": "Bar 2"},
            ],
        },
        node_id="tr_piano",
    )

    b1 = runner.bounce_track(g, track.id)
    assert b1.cache_hit is False
    assert b1.node.is_derived is True
    assert float(Decimal(b1.node.payload["duration_sec"])) == pytest.approx(4.0, abs=0.05)

    # Verify non-zero audio energy in BOTH [0..2s] and [2..4s]
    bounced_audio, sr = store.get_audio(b1.node.payload["audio_sha256"])
    mid = sr * 2
    rms_first = float(np.sqrt(np.mean(bounced_audio[:mid] ** 2)))
    rms_second = float(np.sqrt(np.mean(bounced_audio[mid:] ** 2)))
    assert rms_first > 0.02
    assert rms_second > 0.01
    # Second clip was placed at -3 dB -> measurably quieter than first clip
    assert rms_second < rms_first

    # Idempotent second bounce -> cache_hit == True!
    b2 = runner.bounce_track(g, track.id)
    assert b2.cache_hit is True
    assert b2.node.id == b1.node.id

    # POS-02: Edit 1 note in upstream Phrase -> BOTH clip AND bounced track become stale!
    p_edit = phrase.payload_copy()
    p_edit["notes"][0]["pitch"] = 72
    g.update_node(phrase.id, p_edit)
    assert g.is_stale(clip_id) is True
    assert g.is_stale(b1.node.id) is True

    # Topological recompute_all_stale refreshes clip FIRST, then re-bounces track SECOND!
    orig_bounce_sha = b1.node.payload["audio_sha256"]
    rep = runner.recompute_all_stale(g)
    assert rep.refreshed_ids == (clip_id, b1.node.id)
    assert g.stale_nodes() == ()
    assert g.get(b1.node.id).payload["audio_sha256"] != orig_bounce_sha


# ---------------------------------------------------------------------------
# POS-03: HTTP API Track Bounce + Stale Propagation on Clip Move
# ---------------------------------------------------------------------------


def test_pos03_http_api_track_bounce_and_move_recompute(tmp_path: Path) -> None:
    server, _app = create_http_server(tmp_path / "proj", host="127.0.0.1", port=0)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base_url = f"http://127.0.0.1:{port}"
    try:
        # Render a guide clip
        status, r1 = _http_json(
            base_url,
            "POST",
            "/api/commands/render",
            {"phrase_id": "phrase_piano", "voice_id": "voice_piano", "engine_id": "guide_synth"},
        )
        assert status == 200
        clip_real_id = r1["node"]["id"]

        # Place clip on starter `track_piano` at beat 2
        status, tr_upd = _http_json(
            base_url,
            "PUT",
            "/api/nodes/track_piano",
            {
                "payload": {
                    "name": "Piano Track",
                    "length_bars": 8,
                    "clips": [
                        {"clip_id": "c1", "realization_id": clip_real_id, "start_beat": 2, "gain_db": 0, "label": "Intro"}
                    ],
                }
            },
        )
        assert status == 200

        # Bounce track via API -> serves RIFF WAV
        status, b1 = _http_json(base_url, "POST", "/api/commands/bounce-track", {"track_id": "track_piano"})
        assert status == 200
        assert b1["cache_hit"] is False
        with urllib.request.urlopen(f"{base_url}{b1['audio_url']}", timeout=5) as resp:
            assert resp.read(4) == b"RIFF"

        # Repeat bounce -> idempotent cache hit
        status, b2 = _http_json(base_url, "POST", "/api/commands/bounce-track", {"track_id": "track_piano"})
        assert status == 200
        assert b2["cache_hit"] is True

        # Move clip from beat 2 -> beat 4 -> bounced track becomes stale -> recompute-all refreshes it!
        tr_payload = tr_upd["node"]["payload"]
        tr_payload["clips"][0]["start_beat"] = "4"
        _http_json(base_url, "PUT", "/api/nodes/track_piano", {"payload": tr_payload})
        _, st = _http_json(base_url, "GET", "/api/state")
        assert b1["node"]["id"] in st["stale_nodes"]

        status, rec = _http_json(base_url, "POST", "/api/commands/recompute-all", {})
        assert status == 200
        assert b1["node"]["id"] in rec["refreshed_ids"]
        assert rec["state"]["stale_nodes"] == []

        # NEG-01 via HTTP: bouncing empty `track_vocal` returns 400
        status, err = _http_json(base_url, "POST", "/api/commands/bounce-track", {"track_id": "track_vocal"})
        assert status == 400
        assert err["code"] == "BAD_REQUEST"
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


# ---------------------------------------------------------------------------
# NEG-01 & NEG-02: Empty Track Bounce & Invalid Clip Placement Rejected
# ---------------------------------------------------------------------------


def test_neg01_and_neg02_validation(tmp_path: Path) -> None:
    g = ProvenanceGraph()
    runner = StudioRunner(AudioBlobStore(tmp_path / "audio"))
    empty_tr = g.create_node("track", {"name": "Empty", "length_bars": 4, "clips": []}, node_id="tr_empty")
    with pytest.raises(ValueError, match="no clips"):
        runner.bounce_track(g, empty_tr.id)

    with pytest.raises(PayloadValidationError):
        g.create_node(
            "track",
            {"name": "BadBeat", "clips": [{"realization_id": "r1", "start_beat": -1}]},
        )

    with pytest.raises(PayloadValidationError):
        g.create_node(
            "track",
            {"name": "BadTrim", "clips": [{"realization_id": "r1", "start_beat": 0, "trim_start_sec": 2, "trim_end_sec": 1}]},
        )
