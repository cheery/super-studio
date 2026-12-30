"""WRK-116: Verification tests for `gestate_living_drums_v1` (Living Stereo Physical Drum Kit)."""
from __future__ import annotations

from pathlib import Path
import numpy as np
import pytest

from engine.cartridge_library import scan_cartridge_index
from engine.protocol import RenderRequest
from engine.wasm_cartridge import load_cartridge
from engine.wasm_synth_engine import WasmSynthEngine

REPO_ROOT = Path(__file__).resolve().parent.parent
LIVING_DIR = REPO_ROOT / "models" / "wasm" / "gestate_living_drums_v1"
LEGACY_DIR = REPO_ROOT / "models" / "wasm" / "gestate_drums_v1"


def _render(notes: list[dict], *, preset_id: str = "modern_stereo_studio", extra_knobs: dict | None = None, bpm: float = 100.0, length_bars: int = 1) -> np.ndarray:
    cart = load_cartridge(LIVING_DIR)
    preset = next(p for p in cart.presets if p.id == preset_id)
    params = {"cartridge_id": cart.id, "preset": preset_id, **preset.knobs}
    if extra_knobs:
        params.update(extra_knobs)
    eng = WasmSynthEngine()
    req = RenderRequest(
        phrase_notes=notes,
        length_bars=length_bars,
        bpm=bpm,
        key="D minor",
        voice_name="Living Stereo Drums",
        voice_role="drums",
        caption="",
        model_ref=cart.id,
        params=params,
        sample_rate=48000,
    )
    res = eng.render(req)
    assert res.audio.ndim == 2 and res.audio.shape[1] == 2
    assert np.all(np.isfinite(res.audio))
    assert float(np.max(np.abs(res.audio))) <= 1.0
    return res.audio


def _hf_ratio(stereo: np.ndarray, sr: int = 48000, lo_hz: float = 1800.0, hi_hz: float = 9000.0) -> float:
    mono = 0.5 * (stereo[:, 0] + stereo[:, 1])
    spec = np.abs(np.fft.rfft(mono)) ** 2
    freqs = np.fft.rfftfreq(len(mono), 1.0 / sr)
    total = float(np.sum(spec)) + 1e-12
    band = float(np.sum(spec[(freqs >= lo_hz) & (freqs <= hi_hz)]))
    return band / total


def test_wrk116_cartridge_manifest_index_and_legacy_untouched():
    cart = load_cartridge(LIVING_DIR)
    assert cart.id == "gestate_living_drums_v1"
    assert cart.channels == 2
    assert cart.polyphony_mode == "voice_bank"
    assert len(cart.knobs) == 5
    assert [k.id for k in cart.knobs] == ["morph", "snare_buzz", "kit_tune", "tightness", "room_tape"]
    assert len(cart.presets) == 6
    assert {p.id for p in cart.presets} == {
        "modern_stereo_studio",
        "noir_brushes_wood",
        "vintage_tape_break",
        "tight_trip_hop",
        "industrial_anvil_kit",
        "huge_live_room",
    }
    assert cart.drum_map.get(40) == "Brush Sweep"
    assert cart.drum_map.get(52) == "Dark China"
    assert cart.drum_map.get(53) == "Ride Bell"

    # Legacy studio drum kit stays 100% intact alongside the new kit
    legacy = load_cartridge(LEGACY_DIR)
    assert legacy.id == "gestate_drums_v1"
    assert legacy.channels == 1

    # Cartridge browser index discovers it under percussion family
    entries = scan_cartridge_index(kind="synth")
    by_id = {e.id: e for e in entries}
    assert "gestate_living_drums_v1" in by_id
    assert "gestate_drums_v1" in by_id
    assert by_id["gestate_living_drums_v1"].family == "percussion"


def test_wrk116_true_stereo_pan_velocity_timbre_sympathetic_wires_and_morph():
    # 1. True per-piece stereo panning: Closed Hat (42) Left vs Ride Bow (51) Right
    hat = _render([{"start_beat": 0.0, "dur_beats": 0.25, "pitch": 42, "velocity": 100}], extra_knobs={"room_tape": 0.10})
    hat_l = float(np.sqrt(np.mean(hat[:, 0] ** 2)))
    hat_r = float(np.sqrt(np.mean(hat[:, 1] ** 2)))
    assert hat_l > hat_r * 1.35, f"Expected Closed Hat panned Left (L={hat_l:.4f}, R={hat_r:.4f})"

    ride = _render([{"start_beat": 0.0, "dur_beats": 0.25, "pitch": 51, "velocity": 100}], extra_knobs={"room_tape": 0.10})
    ride_l = float(np.sqrt(np.mean(ride[:, 0] ** 2)))
    ride_r = float(np.sqrt(np.mean(ride[:, 1] ** 2)))
    assert ride_r > ride_l * 1.35, f"Expected Ride Bow panned Right (L={ride_l:.4f}, R={ride_r:.4f})"

    # 2. Velocity-reactive timbre on Snare (38): rimshot (v127) brighter HF ratio than ghost note (v28)
    sn_ghost = _render([{"start_beat": 0.0, "dur_beats": 0.4, "pitch": 38, "velocity": 28}], extra_knobs={"room_tape": 0.12})
    sn_rim = _render([{"start_beat": 0.0, "dur_beats": 0.4, "pitch": 38, "velocity": 127}], extra_knobs={"room_tape": 0.12})
    assert _hf_ratio(sn_rim, lo_hz=2000.0, hi_hz=9000.0) > _hf_ratio(sn_ghost, lo_hz=2000.0, hi_hz=9000.0) * 1.15

    # 3. Sympathetic snare-wire bus: solo Kick excites HF snare rattle when snare_buzz=0.90 vs 0.0
    k_dry = _render([{"start_beat": 0.0, "dur_beats": 0.5, "pitch": 36, "velocity": 115}], extra_knobs={"snare_buzz": 0.0, "room_tape": 0.05})
    k_buzz = _render([{"start_beat": 0.0, "dur_beats": 0.5, "pitch": 36, "velocity": 115}], extra_knobs={"snare_buzz": 0.90, "room_tape": 0.05})
    assert _hf_ratio(k_buzz, lo_hz=2200.0, hi_hz=9000.0) > _hf_ratio(k_dry, lo_hz=2200.0, hi_hz=9000.0) * 1.35

    # 4. Continuous Material Morph: wood/brushes (0.05) vs industrial anvil (0.95)
    groove = [
        {"start_beat": 0.0, "dur_beats": 0.4, "pitch": 36, "velocity": 110},
        {"start_beat": 1.0, "dur_beats": 0.4, "pitch": 38, "velocity": 115},
        {"start_beat": 2.0, "dur_beats": 0.4, "pitch": 40, "velocity": 85},
        {"start_beat": 3.0, "dur_beats": 0.4, "pitch": 56, "velocity": 100},
    ]
    a_wood = _render(groove, preset_id="noir_brushes_wood")
    a_ind = _render(groove, preset_id="industrial_anvil_kit")
    diff_rms = float(np.sqrt(np.mean((a_ind - a_wood) ** 2)))
    assert diff_rms > 0.04

    # 5. Extended articulations & remaining presets produce clean non-silent audio
    ext = [
        {"start_beat": 0.0, "dur_beats": 0.4, "pitch": 37, "velocity": 95},  # Cross-Stick
        {"start_beat": 0.5, "dur_beats": 0.6, "pitch": 40, "velocity": 80},  # Brush Sweep
        {"start_beat": 1.5, "dur_beats": 0.25, "pitch": 44, "velocity": 85}, # Pedal Chick
        {"start_beat": 2.0, "dur_beats": 0.4, "pitch": 53, "velocity": 90},  # Ride Bell
        {"start_beat": 2.5, "dur_beats": 0.4, "pitch": 52, "velocity": 100}, # Dark China
        {"start_beat": 3.25, "dur_beats": 0.3, "pitch": 39, "velocity": 95}, # Multi-tap Handclap
    ]
    for pid in ("vintage_tape_break", "tight_trip_hop", "huge_live_room"):
        aud = _render(ext, preset_id=pid)
        assert float(np.max(np.abs(aud))) > 0.15
