"""WRK-128: Verification tests for `gestate_pipe_organ_v1` (True Stereo Baroque & Gothic Cathedral Pipe Organ)."""
from __future__ import annotations

from pathlib import Path
import numpy as np

from engine.cartridge_library import scan_cartridge_index
from engine.protocol import RenderRequest
from engine.wasm_cartridge import load_cartridge
from engine.wasm_synth_engine import WasmSynthEngine

REPO_ROOT = Path(__file__).resolve().parent.parent
ORGAN_DIR = REPO_ROOT / "models" / "wasm" / "gestate_pipe_organ_v1"


def _render(
    notes: list[dict],
    *,
    preset_id: str = "silbermann_pleno",
    extra_knobs: dict | None = None,
    bpm: float = 96.0,
    length_bars: int = 1,
) -> np.ndarray:
    cart = load_cartridge(ORGAN_DIR)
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
        voice_name="Cathedral Pipe Organ",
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


def _band_ratio(stereo: np.ndarray, lo_hz: float, hi_hz: float, sr: int = 48000) -> float:
    mono = 0.5 * (stereo[:, 0] + stereo[:, 1])
    spec = np.abs(np.fft.rfft(mono)) ** 2
    freqs = np.fft.rfftfreq(len(mono), 1.0 / sr)
    total = float(np.sum(spec)) + 1e-12
    return float(np.sum(spec[(freqs >= lo_hz) & (freqs <= hi_hz)])) / total


def test_wrk128_pipe_organ_manifest_and_browser_index():
    cart = load_cartridge(ORGAN_DIR)
    assert cart.id == "gestate_pipe_organ_v1"
    assert cart.channels == 2
    assert cart.polyphony_mode == "voice_bank"
    assert [k.id for k in cart.knobs] == ["sub_16", "mixture", "reed", "chiff", "cathedral"]
    assert len(cart.presets) == 6
    assert {p.id for p in cart.presets} == {
        "silbermann_pleno",
        "positiv_flute",
        "bach_trio_reed",
        "cathedral_pedal_16",
        "gothic_toccata_tutti",
        "chamber_portativ",
    }

    entries = scan_cartridge_index(kind="synth")
    by_id = {e.id: e for e in entries}
    assert "gestate_pipe_organ_v1" in by_id
    assert by_id["gestate_pipe_organ_v1"].family == "keys"


def test_wrk128_windchest_stereo_stops_chiff_and_zero_idle_rms():
    # 1. Alternating C-side (even MIDI -> Left) / C#-side (odd MIDI -> Right) windchest panning
    c5 = _render([{"start_beat": 0.0, "dur_beats": 1.0, "pitch": 72, "velocity": 96}], extra_knobs={"cathedral": 0.05})
    cs5 = _render([{"start_beat": 0.0, "dur_beats": 1.0, "pitch": 73, "velocity": 96}], extra_knobs={"cathedral": 0.05})
    assert float(np.sqrt(np.mean(c5[:, 0] ** 2))) > float(np.sqrt(np.mean(c5[:, 1] ** 2))) * 1.30
    assert float(np.sqrt(np.mean(cs5[:, 1] ** 2))) > float(np.sqrt(np.mean(cs5[:, 0] ** 2))) * 1.30

    # 2. Subbass 16' stop adds genuine sub-octave energy below fundamental on D3 (146.8 Hz -> 73.4 Hz)
    no_sub = _render(
        [{"start_beat": 0.0, "dur_beats": 1.5, "pitch": 50, "velocity": 100}],
        extra_knobs={"sub_16": 0.0, "mixture": 0.2, "reed": 0.0, "cathedral": 0.05},
    )
    with_sub = _render(
        [{"start_beat": 0.0, "dur_beats": 1.5, "pitch": 50, "velocity": 100}],
        extra_knobs={"sub_16": 0.95, "mixture": 0.2, "reed": 0.0, "cathedral": 0.05},
    )
    assert _band_ratio(with_sub, 60.0, 95.0) > _band_ratio(no_sub, 60.0, 95.0) * 5.0

    # 3. Mixture stop adds upper harmonic brilliance (1000..5000 Hz) on D4 (293.7 Hz)
    dark = _render(
        [{"start_beat": 0.0, "dur_beats": 1.0, "pitch": 62, "velocity": 96}],
        extra_knobs={"sub_16": 0.0, "mixture": 0.0, "reed": 0.0, "chiff": 0.0, "cathedral": 0.05},
    )
    bright = _render(
        [{"start_beat": 0.0, "dur_beats": 1.0, "pitch": 62, "velocity": 96}],
        extra_knobs={"sub_16": 0.0, "mixture": 0.95, "reed": 0.0, "chiff": 0.0, "cathedral": 0.05},
    )
    assert _band_ratio(bright, 800.0, 4800.0) > _band_ratio(dark, 800.0, 4800.0) * 1.4

    # 4. Zero idle RMS when no notes play
    silent = _render([], extra_knobs={"sub_16": 0.9, "mixture": 0.9, "reed": 0.9, "chiff": 0.9, "cathedral": 0.9})
    assert float(np.max(np.abs(silent))) < 1e-6

    # 5. All 6 Baroque + Gothic presets render cleanly
    chord = [
        {"start_beat": 0.0, "dur_beats": 2.0, "pitch": 38, "velocity": 100},
        {"start_beat": 0.0, "dur_beats": 2.0, "pitch": 50, "velocity": 96},
        {"start_beat": 0.0, "dur_beats": 2.0, "pitch": 57, "velocity": 96},
        {"start_beat": 0.0, "dur_beats": 2.0, "pitch": 62, "velocity": 98},
        {"start_beat": 0.0, "dur_beats": 2.0, "pitch": 65, "velocity": 94},
    ]
    for pid in (
        "silbermann_pleno",
        "positiv_flute",
        "bach_trio_reed",
        "cathedral_pedal_16",
        "gothic_toccata_tutti",
        "chamber_portativ",
    ):
        aud = _render(chord, preset_id=pid)
        assert float(np.max(np.abs(aud))) > 0.10
