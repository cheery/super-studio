"""Tests for `WRK-079` / `SPEC-077`: Shared FX Chain Binding & Forking in Mixer FX Rack."""
from __future__ import annotations

from decimal import Decimal
from pathlib import Path
import numpy as np

from engine.audio_io import read_audio_file
from ui.gesso_app import GessoStudioApp


def _tone_stereo(hz: float, dur_s: float = 0.8, sr: int = 48000, amp: float = 0.45) -> np.ndarray:
    t = np.arange(int(dur_s * sr), dtype=np.float64) / float(sr)
    sig = (amp * np.sin(2.0 * np.pi * hz * t)).astype(np.float32)
    return np.stack([sig, sig], axis=-1)


def _band_energy(wav_p: Path, target_hz: float, sr: int = 48000) -> float:
    pcm, r_sr = read_audio_file(wav_p, target_sr=sr)
    mono = pcm.mean(axis=1)
    freqs = np.fft.rfftfreq(len(mono), d=1.0 / r_sr)
    spec = np.abs(np.fft.rfft(mono))
    mask = (freqs >= target_hz - 18.0) & (freqs <= target_hz + 18.0)
    return float(np.max(spec[mask]))


def test_pos01_shared_fx_chain_filters_both_channels_and_forks_cleanly(tmp_path: Path) -> None:
    """`POS-01`: Binding two channels to one shared `fx_chain` applies a single HPF edit to BOTH channels
    simultaneously in offline bounce, and `mixer.fork_fx_chain` detaches a private copy with 1-step Undo."""
    with GessoStudioApp(tmp_path / "shared_fx_proj", enable_audio=False) as app:
        g = app.controller.graph
        sr = 48000
        # Channel A has 120 Hz + 1200 Hz; Channel B has 150 Hz + 1500 Hz
        sha_a, _ = app.controller.blob_store.put_audio(_tone_stereo(120.0, 0.8, sr) + _tone_stereo(1200.0, 0.8, sr, 0.3), sr)
        sha_b, _ = app.controller.blob_store.put_audio(_tone_stereo(150.0, 0.8, sr) + _tone_stereo(1500.0, 0.8, sr, 0.3), sr)
        ph = g.get("phrase_piano")
        v = g.get("voice_piano")
        s1 = g.create_node("decimal", {"value": Decimal("1"), "unit": "seed"}, name="", label="S1")
        s2 = g.create_node("decimal", {"value": Decimal("2"), "unit": "seed"}, name="", label="S2")
        ra = g.derive("render.realization", inputs={"phrase": ph.id, "voice": v.id, "seed": s1.id}, kind="realization", payload={"audio_sha256": sha_a, "sample_rate": sr, "duration_sec": Decimal("0.8")}, label="A")
        rb = g.derive("render.realization", inputs={"phrase": ph.id, "voice": v.id, "seed": s2.id}, kind="realization", payload={"audio_sha256": sha_b, "sample_rate": sr, "duration_sec": Decimal("0.8")}, label="B")

        bd = app._active_mix_board()
        tr = app._active_track()
        assert bd is not None and tr is not None
        r_chb = app.run_command(f'mixer.create_channel {bd.id} name="Strings" key=strings')
        assert r_chb.ok, r_chb.error
        ch_a_id = "ch_piano"
        ch_b_id = str(r_chb.data["node"]["id"])
        assert app.run_command(f"track.add_lane {tr.id} label=Strings channel=strings").ok
        ln_b = g.get(tr.id).payload["lanes"][-1]["lane_id"]
        assert app.run_command(f"track.add_clip {tr.id} {ra.id} lane=lane_piano beat=0").ok
        assert app.run_command(f"track.add_clip {tr.id} {rb.id} lane={ln_b} beat=0").ok

        # Create one shared FX chain with a steep 900 Hz HPF and bind BOTH ch_a and ch_b to it!
        fx_shared = g.create_node(
            "fx_chain",
            {"preset": "custom", "modules": [{"type": "hpf", "enabled": True, "freq_hz": 900}]},
            name="Shared Bus HPF",
            label="Shared Bus HPF",
        )
        assert app.run_command(f"mixer.set_fx_chain {ch_a_id} {fx_shared.id}").ok
        assert app.run_command(f"mixer.set_fx_chain {ch_b_id} {fx_shared.id}").ok
        assert app._fx_chain_usage_counts()[fx_shared.id] == 2

        # Export WAV -> BOTH 120 Hz (ch_a) and 150 Hz (ch_b) are attenuated by the single shared HPF!
        r_exp1 = app.run_command("project.export mode=wav name=shared_on")
        assert r_exp1.ok, r_exp1.error
        w1 = Path(r_exp1.data["path"])
        assert _band_energy(w1, 120.0) < _band_energy(w1, 1200.0) * 0.25
        assert _band_energy(w1, 150.0) < _band_energy(w1, 1500.0) * 0.25

        # Fork `ch_b` to its own private copy (verify 1-step Undo & Redo!) & remove HPF from `ch_b`'s private copy!
        r_fork = app.run_command(f'mixer.fork_fx_chain {ch_b_id} name="Strings Private FX"')
        assert r_fork.ok, r_fork.error
        new_fid = str(r_fork.data["fx_chain_id"])
        assert new_fid != fx_shared.id
        assert app.run_command("undo").ok
        assert g.get(ch_b_id).payload["fx_chain_node_id"] == fx_shared.id
        assert app.run_command("redo").ok
        assert g.get(ch_b_id).payload["fx_chain_node_id"] == new_fid
        assert app._fx_chain_usage_counts()[fx_shared.id] == 1
        assert app._fx_chain_usage_counts()[new_fid] == 1

        # Remove HPF module on forked chain only -> 150 Hz returns while 120 Hz stays filtered!
        assert app.run_command(f"fx.remove_module {new_fid} idx=0").ok
        r_exp2 = app.run_command("project.export mode=wav name=forked_b")
        assert r_exp2.ok, r_exp2.error
        w2 = Path(r_exp2.data["path"])
        assert _band_energy(w2, 120.0) < _band_energy(w2, 1200.0) * 0.25  # ch_a still filtered!
        assert _band_energy(w2, 150.0) > _band_energy(w2, 1500.0) * 0.80  # ch_b low tone restored!


def test_neg01_fail_closed_and_headless_shared_fx_rack_ui(tmp_path: Path) -> None:
    """`NEG-01` + headless PNG visual check of Shared FX `Chain:` dropdown, amber `⇄ ×2` pill, and `Fork` button."""
    with GessoStudioApp(tmp_path / "shared_fx_ui", enable_audio=False) as app:
        g = app.controller.graph
        bd = app._active_mix_board()
        assert bd is not None
        fx0 = str(g.get("ch_piano").payload["fx_chain_node_id"])

        assert not app.run_command(f"mixer.set_fx_chain phrase_piano {fx0}").ok
        assert not app.run_command("mixer.set_fx_chain ch_piano phrase_piano").ok
        assert not app.run_command("mixer.fork_fx_chain phrase_piano").ok

        # Bind `ch_vocal` to `ch_piano`'s FX chain so `fx0` is shared across 2 channels!
        assert app.run_command(f"mixer.set_fx_chain ch_vocal {fx0}").ok
        app.selected_mixer_channel_id = "ch_piano"
        app.run_command(f"view.focus {bd.id} open_editor=true", toast=False)

        with app.gesso.HeadlessSession(app.notebook, 1280, 720, software=True) as ui:
            msgs = app.notebook.build_update_messages()
            ui.apply(msgs)
            doc = next(m["doc"] for m in reversed(msgs) if "doc" in m)
            wids = {w["id"] for w in doc["widgets"]}
            assert {"fx_chain_sel", "btn_fx_fork"} <= wids
            texts = " | ".join(str(c.get("text", "")) for c in doc["screen_commands"] if c.get("type") == "text")
            assert "×2" in texts
            Path("/tmp/wrk079_shared_fx_chain_ui.png").write_bytes(ui.render_png())


def test_pos02_key_based_sidechain_ducks_across_different_mix_boards_and_ui(tmp_path: Path) -> None:
    """Key-based sidechain (`sidechain_channel_key`) lets ONE shared `fx_chain` duck against each
    `mix_board`'s own `lead_vocal` channel (and renders `SC: #lead_vocal` cleanly in Mixer FX Rack)."""
    with GessoStudioApp(tmp_path / "key_sidechain_proj", enable_audio=False) as app:
        g = app.controller.graph
        sr = 48000
        # Sustained 220 Hz piano pad (`0.8s`), plus loud 880 Hz vocal burst in the second half (`0.4..0.8s`)
        pad = _tone_stereo(220.0, 0.8, sr, amp=0.55)
        vox = np.zeros((int(0.8 * sr), 2), dtype=np.float32)
        vox[int(0.4 * sr) :] = _tone_stereo(880.0, 0.4, sr, amp=0.85)
        sha_p, _ = app.controller.blob_store.put_audio(pad, sr)
        sha_v, _ = app.controller.blob_store.put_audio(vox, sr)

        ph = g.get("phrase_piano")
        v = g.get("voice_piano")
        s1 = g.create_node("decimal", {"value": Decimal("11"), "unit": "seed"}, name="", label="S1")
        s2 = g.create_node("decimal", {"value": Decimal("12"), "unit": "seed"}, name="", label="S2")
        rp = g.derive("render.realization", inputs={"phrase": ph.id, "voice": v.id, "seed": s1.id}, kind="realization", payload={"audio_sha256": sha_p, "sample_rate": sr, "duration_sec": Decimal("0.8")}, label="Pad")
        rv = g.derive("render.realization", inputs={"phrase": ph.id, "voice": v.id, "seed": s2.id}, kind="realization", payload={"audio_sha256": sha_v, "sample_rate": sr, "duration_sec": Decimal("0.8")}, label="Vox")

        tr = app._active_track()
        bd1 = app._active_mix_board()
        assert tr is not None and bd1 is not None
        assert app.run_command(f"track.add_clip {tr.id} {rp.id} lane=lane_piano beat=0").ok
        assert app.run_command(f"track.add_clip {tr.id} {rv.id} lane=lane_vocal beat=0").ok

        # Shared FX chain with a strong key-based sidechain compressor ducking against `key:lead_vocal`!
        fx_duck = g.create_node(
            "fx_chain",
            {
                "preset": "custom",
                "modules": [
                    {"type": "comp", "enabled": True, "threshold_db": -28.0, "ratio": 10.0, "attack_ms": 4.0, "release_ms": 40.0}
                ],
            },
            name="Portable Duck",
            label="Portable Duck",
        )
        r_sc = app.run_command(f"fx.set_sidechain {fx_duck.id} idx=0 source=key:lead_vocal")
        assert r_sc.ok, r_sc.error
        assert g.get(fx_duck.id).payload["modules"][0]["sidechain_channel_key"] == "lead_vocal"
        assert "sidechain_node_id" not in g.get(fx_duck.id).payload["modules"][0]
        assert app.run_command(f"mixer.set_fx_chain ch_piano {fx_duck.id}").ok

        # Create a second independent MixBoard with its OWN separate `piano` & `lead_vocal` channel nodes sharing `fx_duck`!
        ch_p2 = g.create_node("mix_channel", {"name": "Piano B", "channel_key": "piano", "gain_db": Decimal("0"), "pan": Decimal("0"), "fx_chain_node_id": fx_duck.id}, name="Piano B")
        ch_v2 = g.create_node("mix_channel", {"name": "Vocal B", "channel_key": "lead_vocal", "gain_db": Decimal("-40"), "pan": Decimal("0")}, name="Vocal B")
        bd2 = g.create_node("mix_board", {"name": "Alt Mix B", "channel_ids": [ch_p2.id, ch_v2.id]}, name="Alt Mix B")

        # Export Alt Mix B -> vocal is quiet (-40 dB post-fader, or routed raw), wait: ch_v2 is -40 dB so check Piano B
        # Actually give ch_v2 gain 0 dB & mute ch_v2? Better: measure 220 Hz pad energy in 1st half (0.05..0.35s) vs 2nd half (0.50..0.75s)!
        g.update_node(ch_v2.id, payload={**ch_v2.payload_copy(), "gain_db": Decimal("0")})
        r_exp = app.run_command(f"project.export mode=wav mixer={bd2.id} name=alt_mix_duck")
        assert r_exp.ok, r_exp.error
        pcm, r_sr = read_audio_file(Path(r_exp.data["path"]), target_sr=sr)
        mono = pcm.mean(axis=1)

        def _tone220(seg: np.ndarray) -> float:
            freqs = np.fft.rfftfreq(len(seg), d=1.0 / r_sr)
            spec = np.abs(np.fft.rfft(seg))
            return float(np.max(spec[(freqs >= 200.0) & (freqs <= 240.0)]))

        e_first = _tone220(mono[int(0.05 * r_sr) : int(0.35 * r_sr)])
        e_second = _tone220(mono[int(0.50 * r_sr) : int(0.75 * r_sr)])
        assert e_second < e_first * 0.45, f"Expected key:lead_vocal sidechain to duck 220 Hz pad in Alt Mix B ({e_second:.1f} vs {e_first:.1f})"

        # UI check: COMP card shows `SC: #lead_vocal`
        app.selected_mixer_channel_id = "ch_piano"
        app.run_command(f"view.focus {bd1.id} open_editor=true", toast=False)
        with app.gesso.HeadlessSession(app.notebook, 1280, 720, software=True) as ui:
            msgs = app.notebook.build_update_messages()
            ui.apply(msgs)
            doc = next(m["doc"] for m in reversed(msgs) if "doc" in m)
            sc_btn = next(w for w in doc["widgets"] if w["id"] == "btn_fx_sc_0")
            assert sc_btn["label"] == "SC: #lead_vocal", sc_btn
            Path("/tmp/wrk079_key_sidechain_ui.png").write_bytes(ui.render_png())
