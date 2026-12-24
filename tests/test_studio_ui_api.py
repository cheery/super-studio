"""Offline HTTP API & static asset tests for Super Studio 3-Lens UI (Spec 004)."""
from __future__ import annotations

import json
import threading
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

import pytest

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


@pytest.fixture()
def live_server(tmp_path: Path):
    server, app = create_http_server(tmp_path / "proj", host="127.0.0.1", port=0)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{port}", app
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


# ---------------------------------------------------------------------------
# POS-01: Starter Session + Static Assets + Auto-Save + Undo/Redo
# ---------------------------------------------------------------------------


def test_pos01_starter_session_static_assets_autosave_and_undo(live_server) -> None:
    base_url, app = live_server

    # Static assets serve cleanly
    with urllib.request.urlopen(f"{base_url}/", timeout=5) as resp:
        html = resp.read().decode("utf-8")
        assert resp.status == 200
        assert "Super Studio" in html
    with urllib.request.urlopen(f"{base_url}/static/app.js", timeout=5) as resp:
        assert resp.status == 200

    status, st = _http_json(base_url, "GET", "/api/state")
    assert status == 200
    assert st["tags"]["project.bpm"] == "bpm"
    assert st["tags"]["project.key"] == "key"
    assert st["tags"]["project.master"] == "mix_master"
    assert (app.project_dir / "studio.json").is_file()

    # Update BPM node -> auto-saves, can_undo flips True, undo restores 120
    status, upd = _http_json(base_url, "PUT", "/api/nodes/bpm", {"payload": {"value": "126", "unit": "bpm"}})
    assert status == 200
    assert upd["node"]["payload"]["value"] == "126"
    assert upd["state"]["can_undo"] is True

    status, und = _http_json(base_url, "POST", "/api/undo", {})
    assert status == 200
    assert und["changed"] is True
    bpm_after = next(n for n in und["state"]["nodes"] if n["id"] == "bpm")
    assert bpm_after["payload"]["value"] == "120"


# ---------------------------------------------------------------------------
# POS-02: Detect Key -> Derived Tag + Render Guide + WAV Serving + Cache Hit
# ---------------------------------------------------------------------------


def test_pos02_detect_key_render_guide_wav_and_cache_hit(live_server) -> None:
    base_url, _app = live_server

    status, dk = _http_json(
        base_url,
        "POST",
        "/api/commands/detect-key",
        {"phrase_id": "phrase_piano", "bind_project_key": True},
    )
    assert status == 200
    assert dk["key"] == "C major"
    assert dk["state"]["tags"]["project.key"] == dk["key_node_id"]

    # Render instant Guide Synth preview
    status, r1 = _http_json(
        base_url,
        "POST",
        "/api/commands/render",
        {
            "phrase_id": "phrase_piano",
            "voice_id": "voice_piano",
            "seed": 42,
            "engine_id": "guide_synth",
            "assign_channel_id": "ch_piano",
        },
    )
    assert status == 200
    assert r1["cache_hit"] is False
    assert r1["audio_url"].startswith("/api/audio/")

    # Serve real WAV bytes (with RIFF header and Range request support)
    with urllib.request.urlopen(f"{base_url}{r1['audio_url']}", timeout=5) as resp:
        wav_bytes = resp.read()
        assert resp.status == 200
        assert wav_bytes[:4] == b"RIFF"

    range_req = urllib.request.Request(f"{base_url}{r1['audio_url']}", headers={"Range": "bytes=0-15"})
    with urllib.request.urlopen(range_req, timeout=5) as resp:
        assert resp.status == 206
        assert len(resp.read()) == 16

    # Second identical render -> idempotent cache hit!
    status, r2 = _http_json(
        base_url,
        "POST",
        "/api/commands/render",
        {
            "phrase_id": "phrase_piano",
            "voice_id": "voice_piano",
            "seed": 42,
            "engine_id": "guide_synth",
        },
    )
    assert status == 200
    assert r2["cache_hit"] is True
    assert r2["node"]["id"] == r1["node"]["id"]


# ---------------------------------------------------------------------------
# POS-03: Immutability 409 + Thaw + Edit + Detach Origin + Metadata No-Stale
# ---------------------------------------------------------------------------


def test_pos03_immutability_409_thaw_detach_and_metadata_no_stale(live_server) -> None:
    base_url, _app = live_server

    # Produce a derived key node and a derived realization
    _, dk = _http_json(base_url, "POST", "/api/commands/detect-key", {"phrase_id": "phrase_piano"})
    derived_key_id = dk["key_node_id"]
    _, r1 = _http_json(
        base_url,
        "POST",
        "/api/commands/render",
        {"phrase_id": "phrase_piano", "voice_id": "voice_piano", "engine_id": "guide_synth"},
    )
    real_id = r1["node"]["id"]

    # Direct PUT on immutable derived node -> 409 IMMUTABLE_NODE
    status, err = _http_json(base_url, "PUT", f"/api/nodes/{derived_key_id}", {"payload": "D minor"})
    assert status == 409
    assert err["code"] == "IMMUTABLE_NODE"
    assert err["hint"] == "thaw"

    # Thaw -> Edit -> Detach Origin
    status, thawed = _http_json(base_url, "POST", f"/api/nodes/{derived_key_id}/thaw", {})
    assert status == 201
    copy_id = thawed["node"]["id"]
    assert thawed["node"]["is_thawed"] is True

    status, edited = _http_json(base_url, "PUT", f"/api/nodes/{copy_id}", {"payload": "A# minor"})
    assert status == 200
    assert edited["node"]["payload"]["value"] == "A# minor"

    status, detached = _http_json(base_url, "POST", f"/api/nodes/{copy_id}/detach-thaw", {})
    assert status == 200
    assert detached["node"]["origin"] is None
    assert detached["node"]["is_thawed"] is False

    # PATCH metadata (x, y) on upstream phrase NEVER causes downstream realization staleness!
    status, meta = _http_json(base_url, "PATCH", "/api/nodes/phrase_piano/metadata", {"x": 320, "y": 140})
    assert status == 200
    assert meta["node"]["metadata"]["x"] == 320
    _, st = _http_json(base_url, "GET", "/api/state")
    real_node = next(n for n in st["nodes"] if n["id"] == real_id)
    assert real_node["is_stale"] is False


# ---------------------------------------------------------------------------
# POS-04: Live Finnish Analyzer Endpoint
# ---------------------------------------------------------------------------


def test_pos04_finnish_analyzer_endpoint(live_server) -> None:
    base_url, _app = live_server
    status, rep = _http_json(
        base_url,
        "POST",
        "/api/analyze/finnish",
        {
            "lyrics_text": "[Chorus]\nKatkarapukonsertto",
            "notes": [{"pitch": 61, "dur_beats": 1}, {"pitch": 63, "dur_beats": 1}],
        },
    )
    assert status == 200
    assert rep["status"] == "overflow_warning"
    assert rep["syllable_count"] == 7
    assert rep["ipa"] == "kɑtkɑrɑpukonsertːo"
    assert rep["warnings"]


# ---------------------------------------------------------------------------
# NEG-01 & NEG-02: Vocal Empty Lyrics 400 & Dangling Tag 404
# ---------------------------------------------------------------------------


def test_neg01_and_neg02_error_contracts(live_server) -> None:
    base_url, _app = live_server

    # NEG-01: Vocal voice on empty-lyrics phrase -> 400 EMPTY_LYRICS
    status, err = _http_json(
        base_url,
        "POST",
        "/api/commands/render",
        {"phrase_id": "phrase_piano", "voice_id": "voice_vocal", "engine_id": "guide_synth"},
    )
    assert status == 400
    assert err["code"] == "EMPTY_LYRICS"

    # NEG-02: Dangling tag -> 404 MISSING_NODE
    status, err = _http_json(base_url, "POST", "/api/tags", {"tag": "project.bpm", "node_id": "nonexistent"})
    assert status == 404
    assert err["code"] == "MISSING_NODE"


# ---------------------------------------------------------------------------
# POS-05: Graph Delete (Safe 409 + Cascade + Undo) & Single/All Stale Recompute
# ---------------------------------------------------------------------------


def test_pos05_graph_delete_and_topological_recompute_single_and_all(live_server) -> None:
    base_url, _app = live_server

    # Derive key -> bind #project.key -> derive guide realization (2-hop DAG: phrase -> key -> realization)
    _, dk = _http_json(
        base_url,
        "POST",
        "/api/commands/detect-key",
        {"phrase_id": "phrase_piano", "bind_project_key": True},
    )
    key_id = dk["key_node_id"]
    _, r1 = _http_json(
        base_url,
        "POST",
        "/api/commands/render",
        {"phrase_id": "phrase_piano", "voice_id": "voice_piano", "seed": 42, "engine_id": "guide_synth"},
    )
    real_id = r1["node"]["id"]
    orig_sha = r1["node"]["payload"]["audio_sha256"]

    # Edit phrase_piano to an A minor melody -> BOTH key_id AND real_id become stale!
    a_minor_payload = {
        "name": "Evening Piano Motif",
        "length_bars": 2,
        "notes": [
            {"start_beat": 0, "dur_beats": 2, "pitch": 57, "velocity": 96},
            {"start_beat": 2, "dur_beats": 1, "pitch": 60, "velocity": 96},
            {"start_beat": 3, "dur_beats": 1, "pitch": 64, "velocity": 96},
            {"start_beat": 4, "dur_beats": 2, "pitch": 69, "velocity": 96},
            {"start_beat": 6, "dur_beats": 2, "pitch": 57, "velocity": 96},
        ],
        "lyrics_text": "",
        "language": "fi",
    }
    status, upd = _http_json(base_url, "PUT", "/api/nodes/phrase_piano", {"payload": a_minor_payload})
    assert status == 200
    assert key_id in upd["state"]["stale_nodes"]
    assert real_id in upd["state"]["stale_nodes"]

    # Single-node recompute on real_id automatically recomputes stale upstream key_id FIRST, then real_id!
    status, rec1 = _http_json(base_url, "POST", f"/api/nodes/{real_id}/recompute", {})
    assert status == 200
    assert rec1["refreshed_ids"] == [key_id, real_id]
    assert rec1["node"]["is_stale"] is False
    assert rec1["node"]["payload"]["audio_sha256"] != orig_sha
    key_after = next(n for n in rec1["state"]["nodes"] if n["id"] == key_id)
    assert key_after["payload"]["value"] == "A minor"

    # Change BPM -> real_id becomes stale again -> Refresh All Stale clears it!
    _http_json(base_url, "PUT", "/api/nodes/bpm", {"payload": {"value": "132", "unit": "bpm"}})
    status, rec_all = _http_json(base_url, "POST", "/api/commands/recompute-all", {})
    assert status == 200
    assert real_id in rec_all["refreshed_ids"]
    assert rec_all["state"]["stale_nodes"] == []

    # Delete upstream phrase_piano without cascade -> 409 conflict!
    status, err = _http_json(base_url, "DELETE", "/api/nodes/phrase_piano")
    assert status == 409
    assert err["code"] == "NODEINUSEERROR"

    # Delete with cascade=true -> deletes phrase_piano + downstream derived nodes + unbinds #project.key
    status, deleted = _http_json(base_url, "DELETE", "/api/nodes/phrase_piano?cascade=true")
    assert status == 200
    assert "phrase_piano" in deleted["deleted_ids"]
    assert real_id in deleted["deleted_ids"]
    assert "project.key" not in deleted["state"]["tags"]

    # Undo restores deleted nodes AND tag cleanly!
    status, undone = _http_json(base_url, "POST", "/api/undo", {})
    assert status == 200
    assert undone["state"]["tags"]["project.key"] == key_id
    assert any(n["id"] == real_id for n in undone["state"]["nodes"])


# ---------------------------------------------------------------------------
# POS-06: Phase 2 API — Rename ("Mikä tämä on?"), Create Channel, Apply FX & Bounce MixBoard
# ---------------------------------------------------------------------------


def test_pos06_phase2_rename_create_channel_apply_fx_and_bounce_mix(live_server) -> None:
    base_url, _app = live_server

    status, st = _http_json(base_url, "GET", "/api/state")
    assert status == 200
    assert "finnish_vocal" in st["fx_presets"]
    assert st["unnamed_count"] >= 1

    # 1) Create a new channel attached to `mix_master` (gets private unnamed gain/pan/fx_chain)
    status, ch_res = _http_json(
        base_url,
        "POST",
        "/api/commands/create-channel",
        {"board_id": "mix_master", "name": "Bass", "preset": "bass"},
    )
    assert status == 201
    fx_id = ch_res["node"]["payload"]["fx_chain_node_id"]
    fx_node = next(n for n in ch_res["state"]["nodes"] if n["id"] == fx_id)
    assert fx_node["is_named"] is False

    # 2) Rename private fx_chain -> becomes Named · Shared!
    status, ren = _http_json(base_url, "PATCH", f"/api/nodes/{fx_id}/name", {"name": "Warm Bass FX"})
    assert status == 200
    assert ren["node"]["is_named"] is True
    assert ren["node"]["name"] == "Warm Bass FX"

    # 3) Render guide clip -> apply shared Room FX -> verify reverb tail > 1.0s!
    _, r1 = _http_json(
        base_url,
        "POST",
        "/api/commands/render",
        {"phrase_id": "phrase_piano", "voice_id": "voice_piano", "engine_id": "guide_synth", "assign_channel_id": "ch_piano"},
    )
    clip_id = r1["node"]["id"]
    room_fx_id = next(n["id"] for n in r1["state"]["nodes"] if n["kind"] == "fx_chain" and n["name"] == "Studio Room FX")
    status, fx_clip = _http_json(
        base_url,
        "POST",
        "/api/commands/apply-fx",
        {"source_realization_id": clip_id, "fx_chain_id": room_fx_id},
    )
    assert status == 200
    assert float(fx_clip["node"]["payload"]["tail_sec"]) >= 1.2

    # 4) Bounce entire `mix_master` MixBoard -> serves valid RIFF WAV!
    status, mix_b = _http_json(base_url, "POST", "/api/commands/bounce-mix", {"board_id": "mix_master"})
    assert status == 200
    with urllib.request.urlopen(f"{base_url}{mix_b['audio_url']}", timeout=5) as resp:
        assert resp.read(4) == b"RIFF"

    # 5) Starter `phrase_vocal` uses an unnamed linked `text` lyrics node -> naming it makes it shareable & editing marks vocal render stale!
    vox_phrase = next(n for n in mix_b["state"]["nodes"] if n["id"] == "phrase_vocal")
    lyr_id = vox_phrase["payload"]["lyrics_node_id"]
    status, r_vox = _http_json(
        base_url,
        "POST",
        "/api/commands/render",
        {"phrase_id": "phrase_vocal", "voice_id": "voice_vocal", "engine_id": "guide_synth"},
    )
    assert status == 200
    status, lyr_named = _http_json(base_url, "PATCH", f"/api/nodes/{lyr_id}/name", {"name": "Kertosäe 1"})
    assert status == 200
    assert lyr_named["node"]["is_named"] is True
    assert r_vox["node"]["id"] not in lyr_named["state"]["stale_nodes"]
    # Editing the named lyrics text node marks the vocal realization stale automatically!
    status, lyr_upd = _http_json(
        base_url,
        "PUT",
        f"/api/nodes/{lyr_id}",
        {"payload": {"value": "[Chorus]\nHiljainen yö, tähti syttyy", "language": "fi", "role": "lyrics"}},
    )
    assert status == 200
    assert r_vox["node"]["id"] in lyr_upd["state"]["stale_nodes"]

    # 6) Create a new Super-Instrument Voice -> gets private caption text node -> editing caption marks renders stale!
    status, v_res = _http_json(
        base_url,
        "POST",
        "/api/commands/create-voice",
        {
            "name": "Solo Cello (Turbo)",
            "role": "instrument",
            "engine_id": "guide_synth",
            "model_ref": "stage2_turbo_super",
            "caption": "warm dry solo cello",
        },
    )
    assert status == 201
    cap_id = v_res["node"]["payload"]["caption_node_id"]
    cap_node = next(n for n in v_res["state"]["nodes"] if n["id"] == cap_id)
    assert cap_node["is_named"] is False
    assert cap_node["payload"]["value"] == "warm dry solo cello"

    _, r_cello = _http_json(
        base_url,
        "POST",
        "/api/commands/render",
        {"phrase_id": "phrase_piano", "voice_id": v_res["node"]["id"], "engine_id": "guide_synth"},
    )
    # Naming the caption never causes staleness; editing caption text marks cello render stale!
    _, cap_named = _http_json(base_url, "PATCH", f"/api/nodes/{cap_id}/name", {"name": "Cello Description"})
    assert cap_named["node"]["is_named"] is True
    assert r_cello["node"]["id"] not in cap_named["state"]["stale_nodes"]
    _, cap_edited = _http_json(
        base_url,
        "PUT",
        f"/api/nodes/{cap_id}",
        {"payload": {"value": "dark expressive baroque solo cello", "language": "en", "role": "caption"}},
    )
    assert r_cello["node"]["id"] in cap_edited["state"]["stale_nodes"]


# ---------------------------------------------------------------------------
# BUG-005 & BUG-006 Regression: BPM Guard [30..260] + Active-Only Refresh + Prune Unused
# ---------------------------------------------------------------------------


def test_bug005_and_bug006_bpm_guard_active_only_refresh_and_prune(live_server) -> None:
    base_url, _app = live_server

    # BUG-005: Setting #project.bpm to 10 -> 400 BAD_REQUEST (prevents 96s garbage renders!)
    status, err = _http_json(base_url, "PUT", "/api/nodes/bpm", {"payload": {"value": "10", "unit": "bpm"}})
    assert status == 400
    assert "30 and 260" in err["error"]

    # BUG-006: Create two takes: one assigned to ch_piano (IN USE in #project.master), one abandoned (UNUSED)
    _, r_used = _http_json(
        base_url,
        "POST",
        "/api/commands/render",
        {"phrase_id": "phrase_piano", "voice_id": "voice_piano", "seed": 1, "engine_id": "guide_synth", "assign_channel_id": "ch_piano"},
    )
    _, r_unused = _http_json(
        base_url,
        "POST",
        "/api/commands/render",
        {"phrase_id": "phrase_piano", "voice_id": "voice_piano", "seed": 2, "engine_id": "guide_synth"},
    )
    used_id = r_used["node"]["id"]
    unused_id = r_unused["node"]["id"]

    # Change BPM to 128 -> BOTH become stale, but ONLY used_id is in `active_stale_nodes`!
    status, upd = _http_json(base_url, "PUT", "/api/nodes/bpm", {"payload": {"value": "128", "unit": "bpm"}})
    assert status == 200
    assert used_id in upd["state"]["active_stale_nodes"]
    assert unused_id not in upd["state"]["active_stale_nodes"]
    assert unused_id in upd["state"]["stale_nodes"]

    # Refresh with `active_only: True` refreshes ONLY used_id, leaving unused_id untouched!
    status, rec = _http_json(base_url, "POST", "/api/commands/recompute-all", {"active_only": True})
    assert status == 200
    assert rec["refreshed_ids"] == [used_id]
    assert unused_id in rec["state"]["stale_nodes"]
    assert unused_id in rec["state"]["unused_takes"]

    # Prune Unused deletes unused_id while keeping used_id intact!
    status, pruned = _http_json(base_url, "POST", "/api/commands/prune-unused", {})
    assert status == 200
    assert unused_id in pruned["pruned_ids"]
    assert used_id not in pruned["pruned_ids"]
    assert any(n["id"] == used_id for n in pruned["state"]["nodes"])


def test_bug072_prune_unused_preserves_score_tracks_and_structurally_owned_takes(live_server) -> None:
    """BUG-072 regression: Score Tracks (`score.to_track`, not marked `active=True`) and any takes referenced by
    clips or bounces on non-active tracks must NEVER appear in `unused_takes` or be deleted by `prune-unused`."""
    base_url, app = live_server

    # 1. Create a Score and derive a Score Track (`score.to_track`, NOT placed on `track_song` and NOT `active=True`)
    sc = app.graph.create_node(
        "score",
        {
            "name": "Test Score",
            "time_sig": "4/4",
            "staves": [{"staff_id": "s1", "phrase_id": "phrase_piano", "voice_id": "voice_piano", "channel": "piano"}],
        },
        name="Test Score",
    )
    res_st = app.command_score_to_track({"score_id": sc.id, "seed": 42, "engine_override": "guide_synth"})
    st_track_id = res_st["track"]["id"]
    st_take_ids = list(res_st["realization_ids"])
    assert st_take_ids
    assert app.graph.get(st_track_id).metadata.get("active") is not True

    # 2. Also bounce the unplaced Score Track (`arrangement.render`) + create one genuinely orphaned take
    bounce_res = app.command_render_arrangement({"track_id": st_track_id, "mixer_id": "mix_master"})
    bounce_id = bounce_res["node"]["id"]
    _, r_orphan = _http_json(
        base_url,
        "POST",
        "/api/commands/render",
        {"phrase_id": "phrase_piano", "voice_id": "voice_piano", "seed": 999, "engine_id": "guide_synth"},
    )
    orphan_id = r_orphan["node"]["id"]

    # 3. Verify ONLY the genuine orphan is listed in `unused_takes`; all Score Track takes + bounce are in_use!
    st = app.get_state()
    assert orphan_id in st["unused_takes"]
    for rid in st_take_ids + [bounce_id]:
        assert rid not in st["unused_takes"], f"In-use score render {rid} falsely flagged as unused!"

    # 4. Run `prune-unused` -> deletes ONLY the orphan; every clip in `st_track_id` and its bounce remain intact!
    status, pruned = _http_json(base_url, "POST", "/api/commands/prune-unused", {})
    assert status == 200
    assert orphan_id in pruned["pruned_ids"]
    for rid in st_take_ids + [bounce_id]:
        assert rid not in pruned["pruned_ids"]
        assert rid in app.graph
    for cl in app.graph.get(st_track_id).payload["clips"]:
        assert cl["realization_id"] in app.graph


def test_bug011_per_realization_private_seed_isolation(live_server) -> None:
    """BUG-011 regression: each realization gets its own private seed node so rerolling one take never stales others."""
    base_url, _app = live_server

    # Render two different takes with the same initial seed=42
    status, r_piano = _http_json(
        base_url,
        "POST",
        "/api/commands/render",
        {"phrase_id": "phrase_piano", "voice_id": "voice_piano", "seed": 42, "engine_id": "guide_synth"},
    )
    assert status == 200
    status, r_vocal = _http_json(
        base_url,
        "POST",
        "/api/commands/render",
        {"phrase_id": "phrase_vocal", "voice_id": "voice_vocal", "seed": 42, "engine_id": "guide_synth"},
    )
    assert status == 200

    piano_id = r_piano["node"]["id"]
    vocal_id = r_vocal["node"]["id"]
    piano_seed_id = r_piano["node"]["origin"]["inputs"]["seed"][0]
    vocal_seed_id = r_vocal["node"]["origin"]["inputs"]["seed"][0]
    assert piano_seed_id != vocal_seed_id

    # Repeat identical piano render -> still idempotent cache hit!
    status, r_piano_2 = _http_json(
        base_url,
        "POST",
        "/api/commands/render",
        {"phrase_id": "phrase_piano", "voice_id": "voice_piano", "seed": 42, "engine_id": "guide_synth"},
    )
    assert status == 200
    assert r_piano_2["cache_hit"] is True
    assert r_piano_2["node"]["id"] == piano_id

    # Change ONLY vocal's private seed from 42 -> 999 -> ONLY vocal becomes STALE, piano stays FRESH!
    status, upd = _http_json(
        base_url,
        "PUT",
        f"/api/nodes/{vocal_seed_id}",
        {"payload": {"value": "999", "unit": "seed"}},
    )
    assert status == 200
    assert vocal_id in upd["state"]["stale_nodes"]
    assert piano_id not in upd["state"]["stale_nodes"]

    # Recompute ONLY vocal in-place -> fresh again, no extra duplicate node created!
    status, rec = _http_json(base_url, "POST", f"/api/nodes/{vocal_id}/recompute", {})
    assert status == 200
    assert rec["refreshed_ids"] == [vocal_id]
    assert rec["state"]["stale_nodes"] == []


def test_phrase_rename_zero_stale_delete_cascade_and_ui_controls(live_server) -> None:
    """Verify zero-stale phrase rename, cascade delete + undo, and new Composer UI hooks."""
    base_url, _app = live_server

    # Verify static UI serves phrase rename/delete, collapsible renders drawer, and cross-lens selection
    with urllib.request.urlopen(f"{base_url}/", timeout=5) as resp:
        html = resp.read().decode("utf-8")
        assert resp.status == 200
        assert 'id="composerPhraseNameInput"' in html
        assert 'id="btnDeletePhrase"' in html
        assert 'id="phraseRendersDrawer"' in html
        assert 'id="phraseRendersToggleBar"' in html
        assert 'id="phraseRendersBody"' in html
        assert 'class="phrase-renders-body hidden"' in html
        assert 'id="pianoRollCanvas" width="960" height="420" tabindex="-1"' in html

    with urllib.request.urlopen(f"{base_url}/static/app.js", timeout=5) as resp:
        js = resp.read().decode("utf-8")
        assert resp.status == 200
        for sym in (
            "selectEntity",
            "persistSelectionState",
            "restoreSelectionState",
            "renderPhraseRendersDrawer",
            "focusPianoRoll",
            "move-lane-up",
            "move-lane-down",
            "lane-label-input",
        ):
            assert sym in js

    # Render a realization for phrase_vocal, then rename phrase_vocal via PATCH /name -> ZERO stale!
    status, r1 = _http_json(
        base_url,
        "POST",
        "/api/commands/render",
        {"phrase_id": "phrase_vocal", "voice_id": "voice_vocal", "seed": 42, "engine_id": "guide_synth"},
    )
    assert status == 200
    r1_id = r1["node"]["id"]

    status, ren = _http_json(base_url, "PATCH", "/api/nodes/phrase_vocal/name", {"name": "Kertosäe A"})
    assert status == 200
    assert ren["node"]["name"] == "Kertosäe A"
    assert r1_id not in ren["state"]["stale_nodes"]

    # New render after rename picks up the renamed phrase in its label
    status, r2 = _http_json(
        base_url,
        "POST",
        "/api/commands/render",
        {"phrase_id": "phrase_vocal", "voice_id": "voice_vocal", "seed": 77, "engine_id": "guide_synth"},
    )
    assert status == 200
    assert "Kertosäe A" in r2["node"]["label"]

    # Cascade delete phrase_vocal -> removes phrase + both derived realizations, undo restores all
    status, deleted = _http_json(base_url, "DELETE", "/api/nodes/phrase_vocal?cascade=true")
    assert status == 200
    assert "phrase_vocal" in deleted["deleted_ids"]
    assert r1_id in deleted["deleted_ids"]
    assert r2["node"]["id"] in deleted["deleted_ids"]
    assert not any(n["id"] == "phrase_vocal" for n in deleted["state"]["nodes"])

    status, undone = _http_json(base_url, "POST", "/api/undo", {})
    assert status == 200
    assert undone["changed"] is True
    restored = next(n for n in undone["state"]["nodes"] if n["id"] == "phrase_vocal")
    assert restored["name"] == "Kertosäe A"


def test_mixer_channel_rename_and_atomic_delete_with_undo(live_server) -> None:
    """Mixer channels can be renamed zero-stale and deleted atomically (detaching board + sends) with single-step Undo."""
    base_url, _app = live_server

    # 1. Rename ch_piano -> zero-stale, updates node.name
    status, ren = _http_json(base_url, "PATCH", "/api/nodes/ch_piano/name", {"name": "Grand Piano"})
    assert status == 200
    assert ren["node"]["name"] == "Grand Piano"

    # 2. Delete ch_room (which is inside mix_master.channel_ids AND targeted by ch_piano & ch_vocal sends!)
    status, deleted = _http_json(base_url, "POST", "/api/commands/delete-channel", {"channel_id": "ch_room"})
    assert status == 200
    assert "ch_room" in deleted["deleted_ids"]
    nodes_by_id = {n["id"]: n for n in deleted["state"]["nodes"]}
    assert "ch_room" not in nodes_by_id
    assert "ch_room" not in nodes_by_id["mix_master"]["payload"]["channel_ids"]
    assert all(s["target_channel_id"] != "ch_room" for s in nodes_by_id["ch_piano"]["payload"]["sends"])
    assert all(s["target_channel_id"] != "ch_room" for s in nodes_by_id["ch_vocal"]["payload"]["sends"])
    # Named shared FX chain ("Studio Room FX") survives channel deletion!
    assert any(n["kind"] == "fx_chain" and n["name"] == "Studio Room FX" for n in deleted["state"]["nodes"])

    # 3. Single Ctrl+Z undo restores ch_room, mix_master.channel_ids, AND sends atomically!
    status, undone = _http_json(base_url, "POST", "/api/undo", {})
    assert status == 200
    assert undone["changed"] is True
    restored_by_id = {n["id"]: n for n in undone["state"]["nodes"]}
    assert "ch_room" in restored_by_id
    assert "ch_room" in restored_by_id["mix_master"]["payload"]["channel_ids"]
    assert any(s["target_channel_id"] == "ch_room" for s in restored_by_id["ch_piano"]["payload"]["sends"])








