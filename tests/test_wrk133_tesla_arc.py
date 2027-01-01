"""WRK-133: Verification tests for `gestate_tesla_arc_v1` (True Stereo High-Voltage Tesla Arc & Lightning)."""
from __future__ import annotations

from pathlib import Path
import numpy as np

from engine.cartridge_library import scan_cartridge_index
from engine.protocol import RenderRequest
from engine.wasm_cartridge import load_cartridge
from engine.wasm_synth_engine import WasmSynthEngine

REPO_ROOT = Path(__file__).resolve().parent.parent
TESLA_DIR = REPO_ROOT / "models" / "wasm" / "gestate_tesla_arc_v1"


def _render(
    notes: list[dict],
    *,
    preset_id: str = "singing_tesla_coil",
    extra_knobs: dict | None = None,
    bpm: float = 120.0,
    length_bars: int = 1,
) -> np.ndarray:
    cart = load_cartridge(TESLA_DIR)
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
        voice_name="Tesla Arc",
        voice_role="instrument",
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


def _band_energy(stereo: np.ndarray, lo_hz: float, hi_hz: float, sr: int = 48000) -> float:
    mono = 0.5 * (stereo[:, 0] + stereo[:, 1])
    spec = np.abs(np.fft.rfft(mono)) ** 2
    freqs = np.fft.rfftfreq(len(mono), 1.0 / sr)
    return float(np.sum(spec[(freqs >= lo_hz) & (freqs <= hi_hz)]))


def test_wrk133_tesla_arc_manifest_and_browser_index() -> None:
    cart = load_cartridge(TESLA_DIR)
    assert cart.id == "gestate_tesla_arc_v1"
    assert cart.channels == 2
    assert cart.polyphony_mode == "voice_bank"
    assert [k.id for k in cart.knobs] == ["voltage", "crackle", "thunder", "arc_hum", "space"]
    assert len(cart.presets) == 6
    assert {p.id for p in cart.presets} == {
        "singing_tesla_coil",
        "short_circuit_zap",
        "close_lightning",
        "rolling_thunderstorm",
        "jacob_ladder_arc",
        "substation_overload",
    }
    assert (TESLA_DIR / "gestate_tesla_arc_v1.sswasm.zip").is_file()

    entries = scan_cartridge_index(kind="synth")
    by_id = {e.id: e for e in entries}
    assert "gestate_tesla_arc_v1" in by_id
    assert by_id["gestate_tesla_arc_v1"].family == "experimental"


def test_wrk133_tesla_arc_knobs_stereo_presets_and_zero_idle_rms() -> None:
    # 1. Strictly 0.000000 idle RMS even with all 5 knobs maxed
    silent = _render([], extra_knobs={"voltage": 0.95, "crackle": 0.95, "thunder": 0.95, "arc_hum": 0.95, "space": 0.95})
    assert float(np.max(np.abs(silent))) < 1e-6

    # 2. Thunder knob drives low-frequency storm rumble (25..180 Hz) on low strike C2 (36)
    dry_th = _render(
        [{"start_beat": 0.0, "dur_beats": 0.5, "pitch": 36, "velocity": 120}],
        extra_knobs={"voltage": 0.2, "crackle": 0.2, "thunder": 0.0, "arc_hum": 0.0, "space": 0.1},
    )
    big_th = _render(
        [{"start_beat": 0.0, "dur_beats": 0.5, "pitch": 36, "velocity": 120}],
        extra_knobs={"voltage": 0.2, "crackle": 0.2, "thunder": 0.95, "arc_hum": 0.0, "space": 0.4},
    )
    assert _band_energy(big_th, 25.0, 180.0) > _band_energy(dry_th, 25.0, 180.0) * 8.0

    # 3. Crackle knob drives high-voltage spark & corona energy (3000..12000 Hz)
    low_cr = _render(
        [{"start_beat": 0.0, "dur_beats": 0.8, "pitch": 62, "velocity": 115}],
        extra_knobs={"voltage": 0.3, "crackle": 0.0, "thunder": 0.0, "arc_hum": 0.0, "space": 0.1},
    )
    hi_cr = _render(
        [{"start_beat": 0.0, "dur_beats": 0.8, "pitch": 62, "velocity": 115}],
        extra_knobs={"voltage": 0.3, "crackle": 0.95, "thunder": 0.0, "arc_hum": 0.0, "space": 0.1},
    )
    assert _band_energy(hi_cr, 3000.0, 12000.0) > _band_energy(low_cr, 3000.0, 12000.0) * 4.0

    # 4. Arc Hum knob adds genuine 50 Hz / 100 Hz European mains hum
    no_hum = _render(
        [{"start_beat": 0.0, "dur_beats": 1.2, "pitch": 69, "velocity": 108}],
        extra_knobs={"voltage": 0.2, "crackle": 0.0, "thunder": 0.0, "arc_hum": 0.0, "space": 0.05},
    )
    with_hum = _render(
        [{"start_beat": 0.0, "dur_beats": 1.2, "pitch": 69, "velocity": 108}],
        extra_knobs={"voltage": 0.2, "crackle": 0.0, "thunder": 0.0, "arc_hum": 0.95, "space": 0.05},
    )
    assert _band_energy(with_hum, 45.0, 110.0) > _band_energy(no_hum, 45.0, 110.0) * 8.0

    # 5. All 6 presets render cleanly with true stereo decorrelation
    hit = [
        {"start_beat": 0.0, "dur_beats": 1.0, "pitch": 48, "velocity": 112},
        {"start_beat": 0.2, "dur_beats": 0.8, "pitch": 62, "velocity": 108},
    ]
    for pid in (
        "singing_tesla_coil",
        "short_circuit_zap",
        "close_lightning",
        "rolling_thunderstorm",
        "jacob_ladder_arc",
        "substation_overload",
    ):
        audio = _render(hit, preset_id=pid)
        rms = float(np.sqrt(np.mean(audio ** 2)))
        diff = float(np.sqrt(np.mean((audio[:, 0] - audio[:, 1]) ** 2)))
        assert rms > 0.02, f"Preset {pid} too quiet ({rms})"
        assert diff > 0.005, f"Preset {pid} lacks stereo width ({diff})"
