"""Tests for `WRK-037` / `SPEC-033`: Portable Gestate WASM Audio FX Cartridges."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import sys

import numpy as np
import pytest

from core import PayloadValidationError, ProvenanceGraph
from engine.mixer_dsp import estimate_fx_added_tail_sec, process_fx_chain
from engine.wasm_cartridge import UnsafeWasmImportError, WasmCartridgeError
from engine.wasm_fx import (
    FX_CARTRIDGE_FORMAT_VERSION,
    WASM_FX_ABI_GESTATE_V1,
    discover_fx_cartridges,
    import_sswasmfx_archive,
    load_fx_cartridge,
    process_wasm_fx,
)
from ui.commands import CommandBus
from ui.server import StudioApp


def _build_malicious_wasm_bytes() -> bytes:
    """Minimal valid WASM module importing disallowed `wasi_snapshot_preview1.fd_write`."""
    def _str(s: str) -> bytes:
        b = s.encode("utf-8")
        return bytes([len(b)]) + b

    # Type section: 1 func type `() -> ()`
    type_sec = bytes([1, 0x60, 0, 0])
    # Import section: 1 import `wasi_snapshot_preview1.fd_write` func type 0
    imp_sec = bytes([1]) + _str("wasi_snapshot_preview1") + _str("fd_write") + bytes([0x00, 0x00])
    return (
        b"\x00asm\x01\x00\x00\x00"
        + bytes([1, len(type_sec)]) + type_sec
        + bytes([2, len(imp_sec)]) + imp_sec
    )


def test_wasm_fx_security_sandbox_and_core_validation(tmp_path: Path) -> None:
    """SPEC-033 NEG Examples: reject unsafe WASI imports, SHA mismatch, and empty `cartridge_id` in `core/`."""
    # 1. Core `fx_chain` rejects empty `cartridge_id` on `wasm_fx`
    g = ProvenanceGraph()
    with pytest.raises(PayloadValidationError):
        g.create_node("fx_chain", {"modules": [{"type": "wasm_fx", "cartridge_id": ""}]})

    # Valid `wasm_fx` normalizes cleanly in pure `core/`
    fx_n = g.create_node(
        "fx_chain",
        {"modules": [{"type": "wasm_fx", "cartridge_id": "gestate_shimmer_reverb_v1", "knobs": {"wet": 0.4}}]},
        name="Shimmer Chain",
    )
    assert fx_n.payload["modules"][0]["type"] == "wasm_fx"
    assert fx_n.payload["modules"][0]["cartridge_id"] == "gestate_shimmer_reverb_v1"

    # 2. Malicious WASM binary importing WASI `fd_write` is rejected BEFORE instantiation
    bad_dir = tmp_path / "bad_fx"
    bad_dir.mkdir()
    bad_wasm = _build_malicious_wasm_bytes()
    (bad_dir / "fx.wasm").write_bytes(bad_wasm)
    manifest = {
        "format": FX_CARTRIDGE_FORMAT_VERSION,
        "id": "evil_fx_v1",
        "name": "Evil FX",
        "wasm": {
            "file": "fx.wasm",
            "sha256": hashlib.sha256(bad_wasm).hexdigest(),
            "abi": WASM_FX_ABI_GESTATE_V1,
            "sample_rate": 48000,
            "in_channels": 2,
            "out_channels": 2,
            "in_l_slot": 0,
            "in_r_slot": 1,
            "state_bytes": 64,
            "slot_count": 2,
            "slot_types": ["Float", "Float"],
        },
        "knobs": [],
    }
    (bad_dir / "cartridge.json").write_text(json.dumps(manifest), encoding="utf-8")
    with pytest.raises(UnsafeWasmImportError):
        load_fx_cartridge(bad_dir)

    # 3. Tampered SHA-256 rejected
    manifest["wasm"]["sha256"] = "0" * 64
    (bad_dir / "cartridge.json").write_text(json.dumps(manifest), encoding="utf-8")
    with pytest.raises(WasmCartridgeError):
        load_fx_cartridge(bad_dir)


def test_all_4_starter_wasm_fx_cartridges_process_audio_and_tails(tmp_path: Path) -> None:
    """SPEC-033 POS Example 1: all 4 compiled starter cartridges run cleanly through `mixer_dsp.process_fx_chain`."""
    carts = discover_fx_cartridges()
    ids = {c.id for c in carts}
    expected = {
        "gestate_shimmer_reverb_v1",
        "gestate_spring_tank_v1",
        "gestate_tape_chorus_v1",
        "gestate_resonator_sat_v1",
    }
    assert expected.issubset(ids), f"Missing starter FX cartridges: {expected - ids}"

    sr = 48000
    t = np.arange(sr, dtype=np.float32) / sr  # 1.0s stereo pluck burst
    env = np.exp(-t * 6.0) * (t < 0.45)
    mono = (0.35 * np.sin(2.0 * np.pi * 220.0 * t) + 0.25 * np.sin(2.0 * np.pi * 330.0 * t)) * env
    dry = np.stack([mono, mono * 0.9], axis=1).astype(np.float32)

    for cid in sorted(expected):
        mods = [{"type": "wasm_fx", "enabled": True, "cartridge_id": cid, "knobs": {"wet": 0.5}}]
        est_tail = estimate_fx_added_tail_sec(mods)
        assert est_tail > 0.0
        out, added_tail = process_fx_chain(dry, sr, mods, extend_tail=True)
        assert added_tail == pytest.approx(est_tail)
        assert out.ndim == 2 and out.shape[1] == 2
        assert len(out) > len(dry)
        assert np.all(np.isfinite(out))
        diff_rms = float(np.sqrt(np.mean((out[: len(dry)] - dry) ** 2)))
        assert diff_rms > 1e-3, f"{cid} had negligible wet effect (diff_rms={diff_rms})"

        # Verify `wet=0.0` passes dry audio through cleanly!
        out_dry, _, metrics = process_wasm_fx(dry, sr, cid, knobs={"wet": 0.0}, extend_tail=False)
        assert metrics["wasm_nonfinite_samples"] == 0
        dry_err = float(np.max(np.abs(out_dry - dry)))
        assert dry_err < 1e-3, f"{cid} wet=0.0 diverged from dry (max_err={dry_err})"

    # Verify `.sswasmfx.zip` import round-trip into an isolated directory
    zip_cand = Path(__file__).resolve().parent.parent / "models" / "wasm_fx" / "gestate_shimmer_reverb_v1.sswasmfx.zip"
    assert zip_cand.is_file()
    imported = import_sswasmfx_archive(zip_cand, dest_root=tmp_path / "imported_fx")
    assert imported.id == "gestate_shimmer_reverb_v1"
    assert imported.wasm_path.is_file()


def _import_gesso():
    gesso_py = Path.home() / "gesso" / "python"
    if gesso_py.is_dir() and str(gesso_py) not in sys.path:
        sys.path.insert(0, str(gesso_py))
    return pytest.importorskip("gesso")


def test_commandbus_and_gesso_mixer_wasm_fx_rack_ui(tmp_path: Path) -> None:
    """SPEC-033 UI & CommandBus: add WASM FX cartridges, tweak dynamic knobs, swap cartridge, Undo/Redo & golden PNG."""
    app = StudioApp(tmp_path / "fx_cmd_proj")
    bus = CommandBus(app)
    fx_chains = app.graph.nodes(kind="fx_chain")
    assert len(fx_chains) >= 1
    fid = fx_chains[0].id
    n0 = len(app.graph.get(fid).payload["modules"])

    r_add = bus.execute(f"fx.add_module {fid} type=wasm_fx cartridge=gestate_shimmer_reverb_v1")
    assert r_add.ok
    mods = app.graph.get(fid).payload["modules"]
    assert len(mods) == n0 + 1
    assert mods[-1]["type"] == "wasm_fx"
    assert mods[-1]["cartridge_id"] == "gestate_shimmer_reverb_v1"

    # Tweak dynamic knob & verify clamp + Undo/Redo
    r_set = bus.execute(f"fx.set_param {fid} idx={n0} key=knob.shimmer value=0.85")
    assert r_set.ok
    assert float(app.graph.get(fid).payload["modules"][n0]["knobs"]["shimmer"]) == pytest.approx(0.85)

    # Swap cartridge in-place -> resets knobs to new cartridge defaults
    r_sw = bus.execute(f"fx.set_param {fid} idx={n0} key=cartridge_id value=gestate_spring_tank_v1")
    assert r_sw.ok
    mod_sw = app.graph.get(fid).payload["modules"][n0]
    assert mod_sw["cartridge_id"] == "gestate_spring_tank_v1"
    assert "boing" in mod_sw["knobs"]

    assert bus.execute("history.undo").ok
    assert app.graph.get(fid).payload["modules"][n0]["cartridge_id"] == "gestate_shimmer_reverb_v1"

    # Gesso HeadlessSession Mixer FX Rack visual & interactive test
    gesso = _import_gesso()
    from ui.gesso_app import GessoStudioApp

    studio = GessoStudioApp(tmp_path / "gesso_wasm_fx_proj", enable_audio=True, start_audio_device=False)
    try:
        bd = studio._active_mix_board()
        assert bd is not None
        assert studio.run_command(f"view.focus {bd.id} open_editor=true").ok
        # Select first channel (`ch_piano`) and add Shimmer Hall + Tape Chorus to its FX Rack!
        ch0_id = str(bd.payload["channel_ids"][0])
        studio.selected_mixer_channel_id = ch0_id
        ch0 = studio.controller.graph.get(ch0_id)
        fx0_id = str(ch0.payload["fx_chain_node_id"])
        assert studio.run_command(f"fx.add_module {fx0_id} type=wasm_fx:gestate_shimmer_reverb_v1").ok
        assert studio.run_command(f"fx.add_module {fx0_id} type=wasm_fx:gestate_tape_chorus_v1").ok

        with gesso.HeadlessSession(studio.notebook, 1280, 780, software=True) as ui:
            msgs = studio.notebook.build_update_messages()
            ui.apply(msgs)
            wmap = {w["id"]: w for w in msgs[-1]["doc"]["widgets"]}
            assert "fx_add_sel" in wmap
            assert "btn_fx_add" in wmap
            # Click `+` button on Shimmer Hall's first dynamic knob (`wet`)!
            mods_now = studio.controller.graph.get(fx0_id).payload["modules"]
            shim_idx = next(i for i, m in enumerate(mods_now) if m.get("cartridge_id") == "gestate_shimmer_reverb_v1")
            old_wet = float(mods_now[shim_idx]["knobs"]["wet"])
            inc_id = f"btn_fx_inc_{shim_idx}_0"
            assert inc_id in wmap
            assert f"fx_wasm_cart_{shim_idx}" in wmap
            w_rect = wmap[inc_id]["rect"]
            ui.click(w_rect[0] + w_rect[2] * 0.5, w_rect[1] + w_rect[3] * 0.5)
            ui.apply(studio.notebook.build_update_messages())
            new_wet = float(studio.controller.graph.get(fx0_id).payload["modules"][shim_idx]["knobs"]["wet"])
            assert new_wet > old_wet

            Path("/tmp/mixer_wasm_fx_rack.png").write_bytes(ui.render_png())
            assert Path("/tmp/mixer_wasm_fx_rack.png").stat().st_size > 10_000
    finally:
        studio.close()


def test_bug054_wasm_fx_pool_chain_trim_and_anti_denormal_speed() -> None:
    """BUG-054: Shimmer Hall / chained WASM FX must not hit x86 denormal stalls during silent passages,
    must trim leading/trailing silence bit-faithfully, and must match sequential 2-stage output."""
    import time
    from engine.mixer_dsp import process_fx_chain
    from engine.wasm_fx import process_wasm_fx, process_wasm_fx_chain

    sr = 48000
    # 20-second sparse buffer (1s tone at t=5..6s, 14s trailing silence -> triggers denormals without fix!)
    buf = np.zeros((sr * 20, 2), dtype=np.float32)
    t = np.arange(sr, dtype=np.float32) / sr
    tone = (0.3 * np.sin(2.0 * np.pi * 440.0 * t)).astype(np.float32)
    buf[sr * 5 : sr * 6, 0] = tone
    buf[sr * 5 : sr * 6, 1] = tone

    t0 = time.perf_counter()
    out_chain, _tail, m = process_wasm_fx_chain(
        buf,
        sr,
        [
            ("gestate_tape_chorus_v1", {"wet": 0.35, "rate": 0.6, "depth": 0.4, "feedback": 0.15}),
            ("gestate_shimmer_reverb_v1", {"wet": 0.4, "decay": 0.72, "shimmer": 0.5, "tone": 0.62}),
        ],
        extend_tail=False,
    )
    elapsed_ms = (time.perf_counter() - t0) * 1000.0
    assert out_chain.shape == buf.shape
    # Leading 5 s silence stays silent (exact 0.0 before block start, <= 1e-20 anti-denormal inside start block)!
    assert float(np.max(np.abs(out_chain[: sr * 5 - 256]))) == 0.0
    assert float(np.max(np.abs(out_chain[: sr * 5]))) < 1e-18
    assert float(np.max(np.abs(out_chain[sr * 5 : sr * 7]))) > 0.05
    assert float(np.max(np.abs(out_chain[sr * 6 : sr * 8]))) > 1e-3  # reverb tail preserved!
    assert elapsed_ms < 3000.0, f"WASM FX chain took too long ({elapsed_ms:.1f} ms — denormal stall?)"
    assert m["wasm_nonfinite_samples"] == 0

    # Chained output in `process_fx_chain` matches 2 separate sequential `process_wasm_fx` calls closely
    s1, _, _ = process_wasm_fx(buf, sr, "gestate_tape_chorus_v1", knobs={"wet": 0.35, "rate": 0.6, "depth": 0.4, "feedback": 0.15}, extend_tail=False)
    s2, _, _ = process_wasm_fx(s1, sr, "gestate_shimmer_reverb_v1", knobs={"wet": 0.4, "decay": 0.72, "shimmer": 0.5, "tone": 0.62}, extend_tail=False)
    max_diff = float(np.max(np.abs(out_chain - s2)))
    assert max_diff < 1e-4, f"Chained WASM FX diverged from sequential: max_diff={max_diff}"

    # Verify `process_fx_chain` coalesces consecutive wasm_fx cleanly
    out_fx, _ = process_fx_chain(
        buf,
        sr,
        [
            {"type": "wasm_fx", "enabled": True, "cartridge_id": "gestate_tape_chorus_v1", "knobs": {"wet": 0.35, "rate": 0.6, "depth": 0.4, "feedback": 0.15}},
            {"type": "wasm_fx", "enabled": True, "cartridge_id": "gestate_shimmer_reverb_v1", "knobs": {"wet": 0.4, "decay": 0.72, "shimmer": 0.5, "tone": 0.62}},
        ],
        extend_tail=False,
    )
    assert float(np.max(np.abs(out_fx - out_chain))) < 1e-5


def test_gestate_tapeloop_v1_long_echo_chalk_and_silent_idle(tmp_path: Path) -> None:
    """Verify `gestate_tapeloop_v1` echoes cleanly, stays silent at idle, and round-trips `.sswasmfx.zip`."""
    carts = {c.id: c for c in discover_fx_cartridges()}
    assert "gestate_tapeloop_v1" in carts
    c = carts["gestate_tapeloop_v1"]
    assert [k.id for k in c.knobs] == ["wet", "time", "decay", "chalk"]
    assert len(c.presets) == 4
    zpath = c.cartridge_dir.parent / "gestate_tapeloop_v1.sswasmfx.zip"
    assert zpath.is_file()
    imp = import_sswasmfx_archive(zpath, dest_root=tmp_path / "imp_tapeloop")
    assert imp.wasm_sha256 == c.wasm_sha256

    sr = 48000
    # Zero input must remain completely silent even with max chalk & decay (signal-excited chalk!)
    sil = np.zeros((sr // 2, 2), dtype=np.float32)
    out_sil, _, m_sil = process_wasm_fx(
        sil, sr, "gestate_tapeloop_v1", knobs={"wet": 0.9, "decay": 0.98, "chalk": 1.0}, extend_tail=False
    )
    assert m_sil["wasm_nonfinite_samples"] == 0
    assert float(np.max(np.abs(out_sil))) < 1e-6

    # Short melodic burst should produce a long-decaying, bounded stereo echo tail
    t = np.arange(sr // 2, dtype=np.float32) / float(sr)
    burst = (0.45 * np.sin(2.0 * np.pi * 330.0 * t) * np.exp(-6.0 * t)).astype(np.float32)
    st = np.stack([burst, burst], axis=1)
    out_wet, _, m_wet = process_wasm_fx(
        st, sr, "gestate_tapeloop_v1", knobs={"wet": 0.65, "time": 0.58, "decay": 0.92, "chalk": 0.6}, extend_tail=True
    )
    assert m_wet["wasm_nonfinite_samples"] == 0
    assert out_wet.shape[0] > st.shape[0] + 4 * sr
    assert float(np.max(np.abs(out_wet))) <= 0.96
    assert float(np.sqrt(np.mean(out_wet[-sr:] ** 2))) > 1e-3


def test_gestate_tape_memory_5s_and_chalk_bow_cartridges(tmp_path: Path) -> None:
    """Verify `gestate_tape_memory_v1` (5s disintegrating memory) and `gestate_chalk_bow_v1` (sul ponticello chalk)."""
    carts = {c.id: c for c in discover_fx_cartridges()}
    for cid, expected_knobs in (
        ("gestate_tape_memory_v1", ["wet", "loop_sec", "warp", "hall"]),
        ("gestate_chalk_bow_v1", ["wet", "ponticello", "pressure", "chalk"]),
    ):
        assert cid in carts, f"Missing FX cartridge {cid}"
        c = carts[cid]
        assert [k.id for k in c.knobs] == expected_knobs
        assert len(c.presets) == 4
        zpath = c.cartridge_dir.parent / f"{cid}.sswasmfx.zip"
        assert zpath.is_file()
        imp = import_sswasmfx_archive(zpath, dest_root=tmp_path / f"imp_{cid}")
        assert imp.wasm_sha256 == c.wasm_sha256

    sr = 48000
    # 1. Silent idle check on both (zero noise floor when no input!)
    sil = np.zeros((sr // 2, 2), dtype=np.float32)
    for cid in ("gestate_tape_memory_v1", "gestate_chalk_bow_v1"):
        out_s, _, m_s = process_wasm_fx(sil, sr, cid, extend_tail=False)
        assert m_s["wasm_nonfinite_samples"] == 0
        assert float(np.max(np.abs(out_s))) < 1e-6

    # 2. Tape Memory 5s: 1s burst still audibly echoing > 14 s later!
    t = np.arange(sr, dtype=np.float32) / float(sr)
    burst = (0.45 * np.sin(2.0 * np.pi * 261.63 * t) * np.exp(-3.0 * t)).astype(np.float32)
    st = np.stack([burst, burst], axis=1)
    tm_out, _, tm_m = process_wasm_fx(
        st, sr, "gestate_tape_memory_v1", knobs={"wet": 0.85, "loop_sec": 4.6, "warp": 0.7, "hall": 0.5}, extend_tail=True
    )
    assert tm_m["wasm_nonfinite_samples"] == 0
    assert tm_out.shape[0] > st.shape[0] + 14 * sr
    assert float(np.max(np.abs(tm_out))) <= 0.96
    assert float(np.sqrt(np.mean(tm_out[-sr * 2 :] ** 2))) > 1e-3

    # 3. Chalk Bow: transforms clean tone into bright high-frequency chalk/bridge overtones
    cb_out, _, cb_m = process_wasm_fx(
        st, sr, "gestate_chalk_bow_v1", knobs={"wet": 0.8, "ponticello": 0.75, "pressure": 0.6, "chalk": 0.8}, extend_tail=True
    )
    assert cb_m["wasm_nonfinite_samples"] == 0
    assert float(np.max(np.abs(cb_out))) <= 0.96
    assert float(np.max(np.abs(cb_out[:sr] - st))) > 0.08


def test_bug062_tape_loop_never_cuts_off_when_extending_track_bars(tmp_path: Path) -> None:
    """BUG-062 regression: Tape Loop / Tape Memory 5s keeps looping across full extended Track bars
    in BOTH live playback (`_sync_audio_for_track` + `_live_fx_cache`) and offline mix bounce."""
    from engine.wasm_fx import process_wasm_fx_chain

    sr = 48000
    # 1. Direct WASM FX check: 1 s burst inside a 60 s buffer must NEVER be chopped at 49 s!
    long_buf = np.zeros((60 * sr, 2), dtype=np.float32)
    t = np.arange(sr, dtype=np.float32) / float(sr)
    burst = (0.45 * np.sin(2.0 * np.pi * 220.0 * t) * np.exp(-3.0 * t)).astype(np.float32)
    long_buf[:sr, 0] = burst
    long_buf[:sr, 1] = burst
    out_60, _, _ = process_wasm_fx_chain(long_buf, sr, [("gestate_tape_memory_v1", {})], extend_tail=False)
    assert float(np.max(np.abs(out_60[54 * sr : 58 * sr]))) > 0.02

    # 2. Live Track playback + Track `+b` bar expansion + Offline bounce parity!
    from engine.audio_io import read_audio_file
    from ui.gesso_app import GessoStudioApp

    app = GessoStudioApp(tmp_path / "proj_bug062", enable_audio=True, start_audio_device=False)
    try:
        p_id = str(app.run_command('phrase.create name="Ping" bars=2', toast=False).data["node"]["id"])
        assert app.run_command(f"note.add {p_id} pitch=60 beat=0 dur=1.5 vel=110", toast=False).ok
        v_id = str(app.run_command('voice.create name="Bell" role=instrument engine=guide_synth', toast=False).data["node"]["id"])
        tk_id = str(app.run_command(f"render.run {p_id} {v_id} seed=1", toast=False).data["node"]["id"])

        # Attach Tape Memory 5s to the `piano` Mixer channel's FX chain
        fx_id = str(app.controller.graph.get("ch_piano").payload.get("fx_chain_node_id") or "")
        if not fx_id:
            fx_id = str(app.run_command('fx.create name="Piano Tape"', toast=False).data["node"]["id"])
            ch_p = app.controller.graph.get("ch_piano").payload_copy()
            ch_p["fx_chain_node_id"] = fx_id
            app.controller.update_node("ch_piano", {"payload": ch_p})
        assert app.run_command(f"fx.add_module {fx_id} type=wasm_fx cartridge=gestate_tape_memory_v1", toast=False).ok

        # Create a short 4-bar Track (`8 s` at 120 BPM) with the 2-bar clip at beat 0 on `piano`
        tr_id = str(app.run_command("track.create name=LoopTest bars=4", toast=False).data["node"]["id"])
        ln_id = app.controller.graph.get(tr_id).payload["lanes"][0]["lane_id"]
        assert app.run_command(f"track.add_clip {tr_id} {tk_id} lane={ln_id} beat=0 channel=piano", toast=False).ok
        assert app.run_command(f"view.focus {tr_id} open_editor=true", toast=False).ok

        # Warm live audio & `_live_fx_cache` at 4 bars (`8 s`)
        assert app._sync_audio_for_track()
        short_len = max(len(v) for v in app._live_fx_cache.values())

        # Extend Track to 24 bars (`48 s`) so Tape Memory 5s can loop much longer!
        assert app.run_command(f"track.set_bars {tr_id} 24", toast=False).ok
        assert app._sync_audio_for_track()
        long_len = max(len(v) for v in app._live_fx_cache.values())
        assert long_len >= 48 * sr > short_len
        # Pull real live audio at t = 35..44 s directly from LiveAudioEngine (far past old 13 s cutoff!)
        app.audio.set_transport_gates(mix_enabled=True, notes_enabled=False)
        app.audio.playing = True
        app.audio.advancing = True
        app.audio.seek(35 * sr)
        live_chunks = [app.audio.fill(4096) for _ in range(int((9 * sr) // 4096))]
        live_late = np.concatenate(live_chunks, axis=0)
        assert float(np.max(np.abs(live_late))) > 0.02

        # Offline bounce (`track.render` with Master Mixer) must match live playback!
        b_res = app.run_command(f"track.render {tr_id} mixer=mix_master seed=1", toast=False)
        assert b_res.ok, b_res.error
        mix_node = app.controller.graph.get(str(b_res.data["node"]["id"]))
        off_pcm, off_sr = read_audio_file(app.controller.blob_store.path_for(str(mix_node.payload["audio_sha256"])))
        assert len(off_pcm) >= 48 * off_sr
        assert float(np.max(np.abs(off_pcm[35 * off_sr : 44 * off_sr]))) > 0.02
    finally:
        app.close()


def test_bug065_wasm_fx_supports_full_length_songs_over_three_minutes() -> None:
    """BUG-065 regression: full-length (> 3 min / > 8,640,000 frames) mixer/send buses through WASM FX must not trip the old 3-minute per-clip cap."""
    from engine.wasm_fx import process_wasm_fx_chain

    sr = 48000
    # 184 s stereo buffer (> 180 s = 8,640,000 old cap!) with active bursts at start and end so active-span is > 183 s
    n_frames = 184 * sr
    buf = np.zeros((n_frames, 2), dtype=np.float32)
    t = np.arange(sr // 4, dtype=np.float32) / float(sr)
    ping = (0.35 * np.sin(2.0 * np.pi * 440.0 * t) * np.exp(-8.0 * t)).astype(np.float32)
    buf[: len(ping), 0] = ping
    buf[: len(ping), 1] = ping
    buf[-len(ping) :, 0] = ping
    buf[-len(ping) :, 1] = ping

    out, tail_s, m = process_wasm_fx_chain(
        buf,
        sr,
        [("gestate_shimmer_reverb_v1", {"wet": 0.6, "decay": 0.5, "shimmer": 0.2, "tone": 0.5})],
        extend_tail=True,
    )
    assert tail_s > 0.0
    assert len(out) > 186 * sr
    assert m["wasm_nonfinite_samples"] == 0
    assert float(np.max(np.abs(out[-sr * 4 : -sr]))) > 1e-4
