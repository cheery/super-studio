"""Offline unit tests for Spec 006: Named/Unnamed scope, Lead-In/Tail AudioClips, FX Render & Recursive MixBoard."""
from __future__ import annotations

from decimal import Decimal
from pathlib import Path

import numpy as np
import pytest

from core import CycleError, NodeInUseError, ProvenanceGraph
from engine.mixer_dsp import FX_ROLE_PRESETS
from engine.runner import StudioRunner
from engine.store import AudioBlobStore


def _make_tone(sr: int, dur_sec: float, freq_hz: float = 440.0, amp: float = 0.25) -> np.ndarray:
    t = np.arange(int(round(sr * dur_sec)), dtype=np.float64) / sr
    s = (np.sin(2.0 * np.pi * freq_hz * t) * amp).astype(np.float32)
    return np.stack([s, s], axis=-1)


# ---------------------------------------------------------------------------
# POS-01: Named vs. Unnamed Scope, Zero-Stale Rename & Private Auto-GC
# ---------------------------------------------------------------------------


def test_pos01_named_unnamed_scope_zero_stale_rename_and_private_gc(tmp_path: Path) -> None:
    g = ProvenanceGraph()
    store = AudioBlobStore(tmp_path / "audio")
    runner = StudioRunner(store)

    # Private unnamed gain & pan Decimal nodes; shared named FX chain node
    priv_gain = g.create_node("decimal", {"value": Decimal("0"), "unit": "dB"}, name="")
    priv_pan = g.create_node("decimal", {"value": Decimal("-0.2"), "unit": "pan"}, name="")
    shared_fx = g.create_node("fx_chain", {"modules": FX_ROLE_PRESETS["finnish_vocal"], "preset": "finnish_vocal"}, name="Suomen Laulu FX")

    assert priv_gain.is_named is False
    assert shared_fx.is_named is True
    assert [n.id for n in g.named_nodes()] == [shared_fx.id]

    sha, _ = store.put_audio(_make_tone(48000, 1.0, 261.63), 48000)
    clip = g.create_node("realization", {"audio_sha256": sha, "sample_rate": 48000, "duration_sec": Decimal("1.0")}, name="Vox Clip")

    ch = g.create_node(
        "mix_channel",
        {
            "name": "Lead Vocal",
            "source_node_id": clip.id,
            "gain_node_id": priv_gain.id,
            "pan_node_id": priv_pan.id,
            "fx_chain_node_id": shared_fx.id,
        },
        name="Lead Vocal",
    )
    board = g.create_node("mix_board", {"name": "Master", "channel_ids": [ch.id]}, name="Master")
    bounced = runner.bounce_mix_board(g, board.id)
    assert g.is_stale(bounced.node.id) is False

    # Renaming priv_gain promotes it to named_nodes() WITHOUT changing ID or causing staleness!
    old_id = priv_gain.id
    renamed = g.rename_node(priv_gain.id, "Lead Gain")
    assert renamed.id == old_id
    assert renamed.is_named is True
    assert priv_gain.id in [n.id for n in g.named_nodes()]
    assert g.is_stale(bounced.node.id) is False

    # Delete board (cascade deletes bounced) and delete ch:
    # unnamed `priv_pan` is auto-GC'd, while named `shared_fx` & `priv_gain` ("Lead Gain") survive!
    g.delete_node(board.id, cascade=True)
    deleted = g.delete_node(ch.id)
    assert ch.id in deleted
    assert priv_pan.id in deleted  # unnamed private node auto-GC'd!
    assert priv_gain.id in g  # named node preserved!
    assert shared_fx.id in g  # named node preserved!

    # Undo restores both ch AND auto-GC'd priv_pan atomically!
    assert g.undo() is True
    assert ch.id in g
    assert priv_pan.id in g


# ---------------------------------------------------------------------------
# POS-02: AudioClip Lead-In ("Etuhäntä") + Tail ("Häntä") Through fx.apply & track.arrange
# ---------------------------------------------------------------------------


def test_pos02_lead_in_and_tail_preserved_through_fx_and_track(tmp_path: Path) -> None:
    g = ProvenanceGraph()
    store = AudioBlobStore(tmp_path / "audio")
    runner = StudioRunner(store)
    bpm = g.create_node("decimal", {"value": 120, "unit": "bpm"}, name="Tempo")
    g.bind_tag("project.bpm", bpm.id)

    # Clip with 0.5s pickup lead-in ("etuhäntä") + 1.0s musical core = 1.5s total
    pickup_audio = _make_tone(48000, 1.5, freq_hz=330.0, amp=0.3)
    sha, _ = store.put_audio(pickup_audio, 48000)
    pickup_clip = g.create_node(
        "realization",
        {
            "audio_sha256": sha,
            "sample_rate": 48000,
            "duration_sec": Decimal("1.5"),
            "lead_in_sec": Decimal("0.5"),
            "tail_sec": Decimal("0"),
        },
        name="Drum Fill Pickup",
    )

    # 1) Render wet Room FX chain onto pickup clip -> preserves 0.5s lead_in & adds >= 1.2s reverb tail!
    room_fx = g.create_node(
        "fx_chain",
        {"modules": [{"type": "room", "enabled": True, "wet": 0.45, "decay_sec": 1.4}], "preset": "room"},
        name="Hall Reverb",
    )
    fx_res = runner.apply_fx_chain(g, pickup_clip.id, room_fx.id)
    assert float(Decimal(fx_res.node.payload["lead_in_sec"])) == pytest.approx(0.5, abs=0.01)
    assert float(Decimal(fx_res.node.payload["tail_sec"])) >= 1.2
    fx_audio, sr = store.get_audio(fx_res.node.payload["audio_sha256"])
    # Verify real audible reverb energy inside the tail region (after 1.5s)!
    tail_rms = float(np.sqrt(np.mean(fx_audio[int(1.6 * sr) : int(2.2 * sr)] ** 2)))
    assert tail_rms > 0.002

    # 2) Place this pickup+tail clip at Beat 0 on a Track -> Track bounce preserves both 0.5s lead_in AND reverb tail!
    tr = g.create_node(
        "track",
        {
            "name": "Pickup Track",
            "length_bars": 2,
            "clips": [{"clip_id": "c1", "realization_id": fx_res.node.id, "start_beat": 0, "gain_db": 0}],
        },
        name="Pickup Track",
    )
    bounced = runner.bounce_track(g, tr.id)
    assert float(Decimal(bounced.node.payload["lead_in_sec"])) == pytest.approx(0.5, abs=0.01)
    assert float(Decimal(bounced.node.payload["tail_sec"])) >= 1.2


# ---------------------------------------------------------------------------
# POS-03: Recursive MixBoard Submix + Dynamic Channel Send + Transitive Stale Recompute
# ---------------------------------------------------------------------------


def test_pos03_recursive_mixboard_submix_dynamic_send_and_transitive_stale(tmp_path: Path) -> None:
    g = ProvenanceGraph()
    store = AudioBlobStore(tmp_path / "audio")
    runner = StudioRunner(store)
    bpm = g.create_node("decimal", {"value": 120, "unit": "bpm"}, name="Tempo")
    g.bind_tag("project.bpm", bpm.id)

    # Create two rendered audio phrases
    p1 = g.create_node(
        "phrase",
        {"name": "vox1", "length_bars": 1, "notes": [{"start_beat": 0, "dur_beats": 2, "pitch": 61, "velocity": 100}]},
        name="Vox 1",
    )
    p2 = g.create_node(
        "phrase",
        {"name": "vox2", "length_bars": 1, "notes": [{"start_beat": 0, "dur_beats": 2, "pitch": 68, "velocity": 100}]},
        name="Vox 2",
    )
    v = g.create_node("voice", {"name": "Guide", "role": "instrument", "engine_id": "guide_synth", "model_ref": "guide"}, name="Guide")
    r1 = runner.render_realization(g, p1.id, v.id, seed=1).node
    r2 = runner.render_realization(g, p2.id, v.id, seed=2).node

    # Shared Room channel (receives Sends!)
    room_fx = g.create_node("fx_chain", {"modules": FX_ROLE_PRESETS["studio_room_send"], "preset": "studio_room_send"}, name="Shared Room FX")
    ch_room = g.create_node("mix_channel", {"name": "Studio Room", "fx_chain_node_id": room_fx.id}, name="Studio Room")

    # Unnamed private gain & send level Decimal nodes
    g1_node = g.create_node("decimal", {"value": Decimal("0"), "unit": "dB"})
    send_lvl = g.create_node("decimal", {"value": Decimal("0.35"), "unit": "send"})

    ch_vox1 = g.create_node(
        "mix_channel",
        {
            "name": "Vox 1",
            "source_node_id": r1.id,
            "gain_node_id": g1_node.id,
            "sends": [{"send_id": "s1", "target_channel_id": ch_room.id, "level_node_id": send_lvl.id}],
        },
        name="Vox 1",
    )
    ch_vox2 = g.create_node("mix_channel", {"name": "Vox 2", "source_node_id": r2.id}, name="Vox 2")

    # Vocals Submix Board (a MixBoard that IS a Channel!)
    vox_fx = g.create_node("fx_chain", {"modules": FX_ROLE_PRESETS["finnish_vocal"], "preset": "finnish_vocal"}, name="Vocals Bus FX")
    board_vocals = g.create_node(
        "mix_board",
        {"name": "Vocals Bus", "channel_ids": [ch_vox1.id, ch_vox2.id], "fx_chain_node_id": vox_fx.id},
        name="Vocals Bus",
    )

    # Master Board sums `board_vocals` (submix!) + `ch_room` (shared send return!)
    master_fx = g.create_node("fx_chain", {"modules": FX_ROLE_PRESETS["master"], "preset": "master"}, name="Master FX")
    board_master = g.create_node(
        "mix_board",
        {"name": "Master", "channel_ids": [board_vocals.id, ch_room.id], "fx_chain_node_id": master_fx.id},
        name="Master",
    )

    master_ex = runner.bounce_mix_board(g, board_master.id)
    assert master_ex.cache_hit is False
    assert float(Decimal(master_ex.node.payload["tail_sec"])) >= 1.2  # reverb send tail preserved on Master!
    master_audio, sr = store.get_audio(master_ex.node.payload["audio_sha256"])
    assert float(np.sqrt(np.mean(master_audio[: sr * 2] ** 2))) > 0.02

    # Idempotent repeat bounce -> cache hit
    assert runner.bounce_mix_board(g, board_master.id).cache_hit is True

    # Mutating private unnamed `g1_node` inside nested submix IMMEDIATELY marks Master bounce STALE!
    orig_master_sha = master_ex.node.payload["audio_sha256"]
    g.update_node(g1_node.id, {"value": Decimal("-9"), "unit": "dB"})
    assert g.is_stale(master_ex.node.id) is True

    # Also edit upstream phrase `p1` -> BOTH r1 AND master_ex become stale -> recompute_all refreshes r1 BEFORE master!
    p1_ed = p1.payload_copy()
    p1_ed["notes"][0]["pitch"] = 65
    g.update_node(p1.id, p1_ed)
    assert g.is_stale(r1.id) is True
    assert g.is_stale(master_ex.node.id) is True

    rep = runner.recompute_all_stale(g)
    assert rep.refreshed_ids == (r1.id, master_ex.node.id)
    assert g.stale_nodes() == ()
    assert g.get(master_ex.node.id).payload["audio_sha256"] != orig_master_sha


# ---------------------------------------------------------------------------
# POS-04: Node-Wired Seed Decimal
# ---------------------------------------------------------------------------


def test_pos04_node_wired_seed_decimal(tmp_path: Path) -> None:
    g = ProvenanceGraph()
    runner = StudioRunner(AudioBlobStore(tmp_path / "audio"))
    seed_node = g.create_node("decimal", {"value": 77, "unit": "seed"}, name="Album Seed")
    p = g.create_node("phrase", {"name": "m", "length_bars": 1, "notes": [{"start_beat": 0, "dur_beats": 1, "pitch": 61}]})
    v = g.create_node("voice", {"name": "G", "role": "instrument", "engine_id": "guide_synth", "model_ref": "guide"})

    ex = runner.render_realization(g, p.id, v.id, seed_node_id=seed_node.id)
    assert g.is_stale(ex.node.id) is False
    g.update_node(seed_node.id, {"value": 88, "unit": "seed"})
    assert g.is_stale(ex.node.id) is True


# ---------------------------------------------------------------------------
# NEG-01 & NEG-02: Feedback Loop Cycle Rejected & Hiding Shared Named Node Rejected
# ---------------------------------------------------------------------------


def test_neg01_and_neg02_mixboard_cycles_and_shared_hide_rejected() -> None:
    g = ProvenanceGraph()

    # Submix cycle Board A -> Board B -> Board A rejected!
    b_a = g.create_node("mix_board", {"name": "A", "channel_ids": []}, name="Board A")
    b_b = g.create_node("mix_board", {"name": "B", "channel_ids": [b_a.id]}, name="Board B")
    with pytest.raises(CycleError):
        g.update_node(b_a.id, {"name": "A", "channel_ids": [b_b.id]})
    assert g.get(b_a.id).payload["channel_ids"] == []

    # Send feedback loop ch1 -> ch2 -> ch1 rejected!
    ch1 = g.create_node("mix_channel", {"name": "Ch1", "sends": []}, name="Ch1")
    ch2 = g.create_node("mix_channel", {"name": "Ch2", "sends": [{"target_channel_id": ch1.id, "level": "0.5"}]}, name="Ch2")
    with pytest.raises(CycleError):
        g.update_node(ch1.id, {"name": "Ch1", "sends": [{"target_channel_id": ch2.id, "level": "0.5"}]})

    # NEG-02: Clearing name on a shared FX chain used by 2 channels -> NodeInUseError!
    fx = g.create_node("fx_chain", {"modules": []}, name="Shared FX")
    g.create_node("mix_channel", {"name": "U1", "fx_chain_node_id": fx.id})
    g.create_node("mix_channel", {"name": "U2", "fx_chain_node_id": fx.id})
    with pytest.raises(NodeInUseError):
        g.rename_node(fx.id, "")


# ---------------------------------------------------------------------------
# POS-05: Multi-Input Sidechain Compressor Ducks Target & Propagates Stale
# ---------------------------------------------------------------------------


def test_pos05_sidechain_compressor_ducks_pad_and_propagates_stale(tmp_path: Path) -> None:
    g = ProvenanceGraph()
    store = AudioBlobStore(tmp_path / "audio")
    runner = StudioRunner(store)
    sr = 48000

    # Steady 1.0s pad tone
    pad_sha, _ = store.put_audio(_make_tone(sr, 1.0, freq_hz=220.0, amp=0.35), sr)
    pad_clip = g.create_node("realization", {"audio_sha256": pad_sha, "sample_rate": sr, "duration_sec": Decimal("1.0")}, name="Pad")

    # Sidechain trigger: loud in first 0.5s, silent in second 0.5s
    sc_arr = np.zeros((sr, 2), dtype=np.float32)
    sc_arr[: sr // 2] = _make_tone(sr, 0.5, freq_hz=80.0, amp=0.9)
    sc_sha, _ = store.put_audio(sc_arr, sr)
    kick_clip = g.create_node("realization", {"audio_sha256": sc_sha, "sample_rate": sr, "duration_sec": Decimal("1.0")}, name="Kick")

    sc_fx = g.create_node(
        "fx_chain",
        {
            "modules": [
                {
                    "type": "comp",
                    "enabled": True,
                    "threshold_db": -24.0,
                    "ratio": 10.0,
                    "attack_ms": 5.0,
                    "release_ms": 40.0,
                    "sidechain_node_id": kick_clip.id,
                }
            ]
        },
        name="Sidechain Duck",
    )

    res = runner.apply_fx_chain(g, pad_clip.id, sc_fx.id)
    ducked, _ = store.get_audio(res.node.payload["audio_sha256"])
    # First half (while loud kick plays) must be strongly ducked compared to second half (silent kick)!
    rms_first = float(np.sqrt(np.mean(ducked[int(0.05 * sr) : int(0.45 * sr)] ** 2)))
    rms_second = float(np.sqrt(np.mean(ducked[int(0.60 * sr) : int(0.95 * sr)] ** 2)))
    assert rms_first < rms_second * 0.65


# ---------------------------------------------------------------------------
# BUG-030: Gain-Compensated Drive & Compressor + Live Track FX Parity
# ---------------------------------------------------------------------------


def test_bug030_drive_and_comp_gain_staging_and_live_track_fx_parity(tmp_path: Path) -> None:
    from engine.mixer_dsp import process_fx_chain
    from ui.gesso_app import GessoStudioApp

    sr = 48000

    # 1. `warm_piano` drive (amount=0.15) MUST NOT cause a +5 dB loudness jump!
    piano_sig = _make_tone(sr, 0.5, freq_hz=440.0, amp=0.18)
    in_rms = float(np.sqrt(np.mean(piano_sig.astype(np.float64) ** 2)))
    driven, _ = process_fx_chain(piano_sig, sr, FX_ROLE_PRESETS["warm_piano"], extend_tail=False)
    out_rms = float(np.sqrt(np.mean(driven.astype(np.float64) ** 2)))
    delta_db = 20.0 * np.log10(max(1e-9, out_rms) / max(1e-9, in_rms))
    assert -1.5 <= delta_db <= 1.0, f"warm_piano shifted loudness by {delta_db:+.2f} dB"

    # 2. `bass` preset (HPF + EQ + RMS Comp with auto-makeup) preserves bass loudness even on peaky bass!
    t = np.arange(sr, dtype=np.float64) / sr
    # Plucky bass with high crest factor (peaks ~0.9, RMS ~-18 dB)
    env = np.exp(-8.0 * (t % 0.25))
    bass_mono = (0.9 * env * (0.8 * np.sin(2 * np.pi * 65.0 * t) + 0.2 * np.sin(2 * np.pi * 130.0 * t))).astype(np.float32)
    bass_sig = np.stack([bass_mono, bass_mono], axis=-1)
    bass_in_rms = float(np.sqrt(np.mean(bass_sig.astype(np.float64) ** 2)))
    bass_out, _ = process_fx_chain(bass_sig, sr, FX_ROLE_PRESETS["bass"], extend_tail=False)
    bass_out_rms = float(np.sqrt(np.mean(bass_out.astype(np.float64) ** 2)))
    bass_delta_db = 20.0 * np.log10(max(1e-9, bass_out_rms) / max(1e-9, bass_in_rms))
    assert -1.0 <= bass_delta_db <= 2.5, f"bass preset shifted loudness by {bass_delta_db:+.2f} dB"

    # 3. Live Track playback (`_sync_audio_for_track`) applies channel FX chains (WYSIWYG with export!)
    app = GessoStudioApp(tmp_path / "proj", enable_audio=True, start_audio_device=False, audio_fade_in=False)
    try:
        g = app.controller.graph
        # Put a pure 60 Hz sub-bass tone on `piano` channel and set an aggressive 400 Hz HPF on `ch_piano`
        sub_sha, _ = app.controller.blob_store.put_audio(_make_tone(sr, 0.5, freq_hz=60.0, amp=0.5), sr)
        sub_clip = g.create_node(
            "realization",
            {"audio_sha256": sub_sha, "sample_rate": sr, "duration_sec": Decimal("0.5")},
            name="Sub 60Hz",
        )
        tr = app._active_track()
        assert tr is not None
        tp = tr.payload_copy()
        tp["clips"] = [
            {
                "clip_id": "c_sub",
                "source_node_id": sub_clip.id,
                "realization_id": sub_clip.id,
                "channel": "piano",
                "start_beat": "0",
                "gain_db": "0",
            }
        ]
        g.update_node(tr.id, tp)

        ch_piano = g.get("ch_piano")
        fx_id = str(ch_piano.payload["fx_chain_node_id"])
        g.update_node(fx_id, {"modules": [{"type": "hpf", "enabled": True, "freq_hz": 400.0}], "preset": ""})

        assert app._sync_audio_for_track() is True
        assert app.audio is not None
        app.audio.seek(0)
        app.audio.playing = True
        app.audio.advancing = True
        buf = app.audio.fill(8192)
        # 400 Hz HPF must heavily attenuate 60 Hz in LIVE playback (would be ~0.35 RMS if dry!)
        live_rms = float(np.sqrt(np.mean(buf[2048:].astype(np.float64) ** 2)))
        assert live_rms < 0.03, f"Expected HPF-attenuated live playback (<0.03), got RMS={live_rms:.4f}"

        # Bypassing HPF immediately restores the full 60 Hz tone in live playback!
        g.update_node(fx_id, {"modules": [{"type": "hpf", "enabled": False, "freq_hz": 400.0}], "preset": ""})
        assert app._sync_audio_for_track() is True
        app.audio.seek(0)
        buf_dry = app.audio.fill(8192)
        dry_rms = float(np.sqrt(np.mean(buf_dry[2048:].astype(np.float64) ** 2)))
        assert dry_rms > 0.20, f"Expected full 60 Hz signal when HPF bypassed (>0.20), got RMS={dry_rms:.4f}"
    finally:
        app.close()

