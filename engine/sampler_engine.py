"""Sampler & Transient Slicer DSP Engine (`engine/sampler_engine.py`, `WRK-058` / `SPEC-064`).

Features:
  - Fast vectorized NumPy spectral-flux + log-RMS transient onset detector (`detect_transients`)
  - High-quality Catmull-Rom cubic pitch resampling, reverse, crossfaded loop tiling, click-free
    attack/release envelopes, choke groups, and `C¹`-smooth soft-clip protection (Trap `T03`)
  - Canonical `SamplerEngine(AudioEngine)` (`engine_id = "sampler"`) supporting both
    `"slices"` (pad-mapped from `base_pitch`) and `"chromatic"` (pitch-mapped around `root_pitch`)
  - `< 1 ms` in-memory `SamplerLiveAuditionCache` routed through `Key: preview` Mixer FX chain
"""
from __future__ import annotations

from collections import OrderedDict
import json
import math
from pathlib import Path
import threading
from typing import Any, Mapping, Sequence

import numpy as np

from core.sampler import (
    MAX_SAMPLER_SLICES,
    SAMPLER_VERSION,
    default_sampler_config,
    default_sampler_slice,
    normalize_sampler_config,
    resolve_note_to_slice,
)

from .audio_io import ensure_stereo_f32, read_audio_file
from .protocol import AudioEngine, RenderRequest, RenderResult
from .wasm_audition import apply_preview_fx_pipeline


def _soft_clip_c1(x: np.ndarray, knee: float = 0.95) -> np.ndarray:
    """`C¹`-smooth symmetric soft limiter above `knee` (Trap `T03`: exact value & slope match at `knee`)."""
    ax = np.abs(x)
    mask = ax > knee
    if not np.any(mask):
        return x
    out = x.copy()
    headroom = max(1e-4, 1.0 - knee)
    excess = (ax[mask] - knee) / headroom
    out[mask] = np.sign(x[mask]) * (knee + headroom * np.tanh(excess))
    return out


def _resample_cubic(stereo: np.ndarray, semitones: float) -> np.ndarray:
    """Vectorized Catmull-Rom cubic pitch-shift resample (`ratio = 2^(semitones/12)`)."""
    if abs(float(semitones)) < 1e-4 or stereo.shape[0] < 4:
        return np.ascontiguousarray(stereo, dtype=np.float32)
    ratio = 2.0 ** (float(semitones) / 12.0)
    n_in = int(stereo.shape[0])
    n_out = max(4, int(round(n_in / ratio)))
    pos = np.linspace(0.0, float(n_in - 1), n_out, dtype=np.float64)
    i1 = np.floor(pos).astype(np.int64)
    t = (pos - i1).reshape(-1, 1)
    i0 = np.maximum(0, i1 - 1)
    i2 = np.minimum(n_in - 1, i1 + 1)
    i3 = np.minimum(n_in - 1, i1 + 2)

    p0 = stereo[i0].astype(np.float64)
    p1 = stereo[i1].astype(np.float64)
    p2 = stereo[i2].astype(np.float64)
    p3 = stereo[i3].astype(np.float64)

    t2 = t * t
    t3 = t2 * t
    out = 0.5 * (
        (2.0 * p1)
        + (-p0 + p2) * t
        + (2.0 * p0 - 5.0 * p1 + 4.0 * p2 - p3) * t2
        + (-p0 + 3.0 * p1 - 3.0 * p2 + p3) * t3
    )
    return np.ascontiguousarray(out, dtype=np.float32)


_TRANSIENT_FEATURE_CACHE: OrderedDict[tuple[Any, ...], dict[str, Any]] = OrderedDict()
_TRANSIENT_FEATURE_CACHE_MAX = 8


def _transient_audio_key(mono: np.ndarray, sr: int) -> tuple[Any, ...]:
    n = int(mono.shape[0])
    step = max(1, n // 256)
    probe = np.ascontiguousarray(mono[::step][:256], dtype=np.float32)
    return (n, int(sr), float(mono[0]), float(mono[-1]), hash(probe.tobytes()))


def _compute_transient_features(mono: np.ndarray, sr: int) -> dict[str, Any]:
    """Compute & cache STFT/ODF features independent of `sensitivity` & `min_slice_ms` (`BUG-118`)."""
    key = _transient_audio_key(mono, sr)
    cached = _TRANSIENT_FEATURE_CACHE.get(key)
    if cached is not None:
        _TRANSIENT_FEATURE_CACHE.move_to_end(key)
        return cached

    n_frames = int(mono.shape[0])
    m = mono - float(np.mean(mono))
    peak_all = float(np.max(np.abs(m)))
    if peak_all < 1e-4:
        res: dict[str, Any] = {"silent": True}
    else:
        m = m / peak_all
        win = min(1024, max(128, 1 << int(round(math.log2(max(128, sr * 0.021))))))
        hop = max(64, win // 4)
        if n_frames < win + hop:
            res = {"silent": True}
        else:
            n_hops = 1 + (n_frames - win) // hop
            idx = (np.arange(n_hops, dtype=np.int64)[:, None] * hop) + np.arange(win, dtype=np.int64)[None, :]
            frames = m[idx]
            hann = np.hanning(win)[None, :]
            spec = np.abs(np.fft.rfft(frames * hann, axis=1))
            freqs = np.fft.rfftfreq(win, d=1.0 / float(sr))
            hp_mask = np.clip((freqs - 110.0) / 80.0, 0.0, 1.0)[None, :]
            spec_hp = spec * hp_mask

            hp_energy = np.sqrt(np.mean(spec_hp * spec_hp, axis=1) + 1e-12)
            raw_floor = float(np.percentile(hp_energy, 20))
            noise_floor = max(raw_floor, 0.006)
            snr_db = 20.0 * np.log10((hp_energy + 1e-8) / (noise_floor + 1e-8))

            spec_floor = np.percentile(spec_hp, 20, axis=0, keepdims=True)
            spec_excess = np.maximum(0.0, spec_hp - 1.20 * spec_floor)
            log_spec = np.log1p(16.0 * spec_excess / max(noise_floor, 0.02))

            spec_diff = np.diff(log_spec, axis=0, prepend=log_spec[:1])
            flux_raw = np.sum(np.maximum(0.0, spec_diff), axis=1)
            flux = np.maximum(0.0, flux_raw - float(np.median(flux_raw)))

            rms = np.sqrt(np.mean(frames * frames, axis=1) + 1e-12)
            log_hp = np.log1p(16.0 * np.maximum(0.0, hp_energy - raw_floor) / max(noise_floor, 0.02))
            rms_diff_raw = np.maximum(0.0, np.diff(log_hp, prepend=log_hp[:1]))
            rms_diff = np.maximum(0.0, rms_diff_raw - float(np.median(rms_diff_raw)))

            flux_scale = max(float(np.percentile(flux, 98)), 0.45 * float(np.max(flux)))
            rms_d_scale = max(float(np.percentile(rms_diff, 98)), 0.45 * float(np.max(rms_diff)))
            flux_n = np.minimum(1.35, flux / flux_scale) if flux_scale > 1e-9 else flux
            rms_dn = np.minimum(1.35, rms_diff / rms_d_scale) if rms_d_scale > 1e-9 else rms_diff
            odf = 0.72 * flux_n + 0.28 * rms_dn

            rad = max(4, int(round((0.140 * sr) / hop)))
            k_len = 2 * rad + 1
            padded = np.pad(odf, (rad, rad), mode="edge")
            csum = np.cumsum(np.insert(padded, 0, 0.0))
            local_mean = (csum[k_len:] - csum[:-k_len]) / float(k_len)

            head_rms = float(np.sqrt(np.mean(m[: min(n_frames, win)] ** 2)))
            head_snr = float(np.max(snr_db[: min(n_hops, 3)])) if n_hops > 0 else 0.0
            res = {
                "silent": False,
                "mono": m,
                "win": win,
                "hop": hop,
                "n_hops": n_hops,
                "odf": odf,
                "local_mean": local_mean,
                "rms": rms,
                "snr_db": snr_db,
                "head_rms": head_rms,
                "head_snr": head_snr,
            }

    _TRANSIENT_FEATURE_CACHE[key] = res
    while len(_TRANSIENT_FEATURE_CACHE) > _TRANSIENT_FEATURE_CACHE_MAX:
        _TRANSIENT_FEATURE_CACHE.popitem(last=False)
    return res


def detect_transients(
    audio: np.ndarray,
    sample_rate: int,
    *,
    sensitivity: float = 0.45,
    min_slice_ms: float = 60.0,
    max_slices: int = 32,
) -> list[float]:
    """Detect musical transient onset timestamps (seconds) via spectral flux + log-RMS onset envelope.

    Deterministic, zero external dependencies beyond NumPy, and sub-millisecond warm via STFT feature caching.
    """
    sr = max(8000, int(sample_rate))
    arr = ensure_stereo_f32(audio)
    n_frames = int(arr.shape[0])
    if n_frames <= 0:
        return [0.0]
    raw_mono = arr.mean(axis=1).astype(np.float64)
    feat = _compute_transient_features(raw_mono, sr)
    if feat.get("silent"):
        return [0.0]

    mono = feat["mono"]
    win = int(feat["win"])
    hop = int(feat["hop"])
    n_hops = int(feat["n_hops"])
    odf = feat["odf"]
    local_mean = feat["local_mean"]
    rms = feat["rms"]
    snr_db = feat["snr_db"]
    head_rms = float(feat["head_rms"])
    head_snr = float(feat["head_snr"])

    sens = max(0.0, min(1.0, float(sensitivity)))
    min_ms = max(15.0, min(2000.0, float(min_slice_ms)))
    cap_slices = max(1, min(MAX_SAMPLER_SLICES, int(max_slices)))
    dur_sec = float(n_frames) / float(sr)

    delta = 0.03 + (1.0 - sens) * 0.34
    mult = 1.05 + (1.0 - sens) * 1.45
    thresh = local_mean * mult + delta
    energy_floor = 0.015
    snr_gate_db = 7.5 + (1.0 - sens) * 6.5

    min_hop_gap = max(1, int(round((min_ms / 1000.0) * sr / hop)))
    candidates: list[tuple[int, float]] = []
    for h_i in range(n_hops):
        val = float(odf[h_i])
        if val < float(thresh[h_i]):
            continue
        hi_end = min(n_hops, h_i + 3)
        onset_rms = float(np.max(rms[h_i : min(n_hops, h_i + 2)]))
        onset_snr = float(np.max(snr_db[h_i:hi_end]))
        if onset_rms < energy_floor:
            continue
        # Reject stationary room/fridge hum while keeping both sparse high-SNR hits & dense loops
        if onset_snr < snr_gate_db and onset_rms < 0.08:
            continue
        left_v = float(odf[h_i - 1]) if h_i > 0 else -1.0
        right_v = float(odf[h_i + 1]) if h_i + 1 < n_hops else -1.0
        if val >= left_v and val >= right_v:
            if candidates and (h_i - candidates[-1][0]) < min_hop_gap:
                if val > candidates[-1][1]:
                    candidates[-1] = (h_i, val)
            else:
                candidates.append((h_i, val))

    # Check if frame 0 itself starts immediately with a strong transient (onset at t=0 has diff=0!)
    if head_rms >= max(energy_floor * 2.0, 0.04) or head_snr >= snr_gate_db + 3.0:
        if not candidates or candidates[0][0] >= min_hop_gap:
            candidates.insert(0, (0, float(max(1.0, head_rms))))
        elif candidates[0][0] <= 2:
            candidates[0] = (0, max(candidates[0][1], head_rms))

    if not candidates:
        return [0.0]

    # Enforce max_slices by keeping the first onset + strongest remaining peaks
    if len(candidates) > cap_slices:
        first_c = candidates[0]
        rest = sorted(candidates[1:], key=lambda x: x[1], reverse=True)[: cap_slices - 1]
        candidates = sorted([first_c, *rest], key=lambda x: x[0])

    # Refine each detected window to the exact pre-attack rise point (`< 3 ms` accuracy)
    zc_win = max(8, int(round(0.002 * sr)))
    onsets_sec: list[float] = []
    for h_i, _strength in candidates:
        if h_i == 0:
            onsets_sec.append(0.0)
            continue
        w_start = min(n_frames - 1, h_i * hop)
        w_end = min(n_frames, w_start + win + hop)
        seg = np.abs(mono[w_start:w_end])
        if seg.size > 0:
            loc_pk = float(np.max(seg))
            # Find first sample inside the triggering window reaching 15% of the attack peak
            above = np.where(seg >= max(0.015, loc_pk * 0.15))[0]
            rise_f = (w_start + int(above[0])) if above.size > 0 else w_start
            # Step back <= 2 ms to nearest quiet/zero-crossing sample so attack is crisp & click-free
            lo_f = max(0, rise_f - zc_win)
            pre = np.abs(mono[lo_f : rise_f + 1])
            best_f = lo_f + int(np.argmin(pre)) if pre.size > 0 else rise_f
        else:
            best_f = w_start
        t_sec = round(float(best_f) / float(sr), 5)
        if t_sec < dur_sec - 0.015:
            if not onsets_sec or (t_sec - onsets_sec[-1]) >= (min_ms / 1000.0) * 0.75:
                onsets_sec.append(t_sec)

    if not onsets_sec:
        return [0.0]
    # Anchor leading slice to 0.0 if first detected onset is right near the start
    if onsets_sec[0] < min(0.035, min_ms / 1000.0):
        onsets_sec[0] = 0.0
    return onsets_sec


def slice_audio_by_transients(
    audio: np.ndarray,
    sample_rate: int,
    *,
    sensitivity: float = 0.45,
    min_slice_ms: float = 60.0,
    max_slices: int = 32,
) -> list[dict[str, Any]]:
    """Build contiguous normalized `sampler_v1` slices from transient onsets in `audio`."""
    sr = max(8000, int(sample_rate))
    arr = ensure_stereo_f32(audio)
    dur_sec = max(0.02, round(float(arr.shape[0]) / float(sr), 5))
    onsets = detect_transients(
        arr,
        sr,
        sensitivity=sensitivity,
        min_slice_ms=min_slice_ms,
        max_slices=max_slices,
    )
    slices: list[dict[str, Any]] = []
    for i, s0 in enumerate(onsets):
        s1 = onsets[i + 1] if (i + 1 < len(onsets)) else dur_sec
        if s1 - s0 < 0.010:
            continue
        slices.append(default_sampler_slice(len(slices), s0, s1))
    if not slices:
        slices.append(default_sampler_slice(0, 0.0, dur_sec, label="Full Clip"))
    return slices


def compute_waveform_peaks(audio: np.ndarray, num_bins: int = 220) -> list[float]:
    """Compute normalized `[0..1]` peak amplitude envelope for fast UI waveform drawing."""
    arr = ensure_stereo_f32(audio)
    n = int(arr.shape[0])
    bins = max(16, int(num_bins))
    if n <= 0:
        return [0.0] * bins
    mono = np.max(np.abs(arr), axis=1)
    if n < bins:
        idx = np.linspace(0, n - 1, bins).astype(np.int64)
        peaks = mono[idx]
    else:
        edges = np.linspace(0, n, bins + 1, dtype=np.int64)
        peaks = np.array([float(np.max(mono[edges[i] : max(edges[i] + 1, edges[i + 1])])) for i in range(bins)], dtype=np.float32)
    mx = float(np.max(peaks)) if peaks.size else 0.0
    if mx > 1e-6:
        peaks = peaks / mx
    return [round(float(v), 4) for v in peaks]


def _tile_with_crossfade(seg: np.ndarray, target_frames: int, sample_rate: int) -> np.ndarray:
    """Loop `seg` seamlessly up to `target_frames` with a 4 ms equal-power crossfade splice."""
    n = int(seg.shape[0])
    if n <= 0 or target_frames <= n:
        return seg[: max(1, target_frames)].copy()
    xf = min(n // 4, max(16, int(round(0.004 * sample_rate))))
    step = max(1, n - xf)
    out = np.zeros((target_frames, 2), dtype=np.float32)
    t_xf = np.linspace(0.0, math.pi * 0.5, xf, dtype=np.float32).reshape(-1, 1)
    fade_in = np.sin(t_xf)
    fade_out = np.cos(t_xf)

    pos = 0
    first = True
    while pos < target_frames:
        rem = target_frames - pos
        take = min(n, rem)
        chunk = seg[:take].copy()
        if not first and xf > 0 and take >= xf:
            chunk[:xf] *= fade_in
            out[pos : pos + xf] *= fade_out
            out[pos : pos + xf] += chunk[:xf]
            if take > xf:
                out[pos + xf : pos + take] = chunk[xf:take]
        else:
            out[pos : pos + take] = chunk
        first = False
        pos += step
    return out


def render_slice_audio(
    source_stereo: np.ndarray,
    sample_rate: int,
    slice_cfg: Mapping[str, Any],
    *,
    pitch_semi_offset: float = 0.0,
    target_dur_sec: float | None = None,
    loop_mode: str = "one_shot",
    velocity: int = 100,
) -> np.ndarray:
    """Render a single sampler slice with reverse, cubic pitch shift, loop, and click-free envelope."""
    sr = max(8000, int(sample_rate))
    src = ensure_stereo_f32(source_stereo)
    n_src = int(src.shape[0])
    if n_src <= 0:
        return np.zeros((0, 2), dtype=np.float32)

    s0 = max(0, min(n_src - 1, int(round(float(slice_cfg.get("start_sec", 0.0)) * sr))))
    s1 = max(s0 + 1, min(n_src, int(round(float(slice_cfg.get("end_sec", float(n_src) / sr)) * sr))))
    seg = src[s0:s1].copy()
    if seg.shape[0] < 4:
        return np.zeros((0, 2), dtype=np.float32)

    if bool(slice_cfg.get("reverse", False)):
        seg = np.ascontiguousarray(seg[::-1], dtype=np.float32)

    total_semi = float(slice_cfg.get("pitch_semi", 0.0)) + float(pitch_semi_offset)
    if abs(total_semi) >= 1e-4:
        seg = _resample_cubic(seg, total_semi)

    do_loop = bool(slice_cfg.get("loop", False)) or str(loop_mode).strip().lower() == "loop"
    is_gate = str(loop_mode).strip().lower() == "gate"
    atk_ms = max(1.0, float(slice_cfg.get("attack_ms", 2.0)))
    rel_ms = max(2.0, float(slice_cfg.get("release_ms", 15.0)))
    atk_n = max(1, int(round((atk_ms / 1000.0) * sr)))
    rel_n = max(1, int(round((rel_ms / 1000.0) * sr)))

    if target_dur_sec is not None and target_dur_sec > 0.0:
        gate_frames = max(16, int(round(float(target_dur_sec) * sr)))
        if do_loop:
            seg = _tile_with_crossfade(seg, gate_frames + rel_n, sr)
        elif is_gate and seg.shape[0] > gate_frames + rel_n:
            seg = seg[: gate_frames + rel_n].copy()

    n_seg = int(seg.shape[0])
    # Click-free onset attack ramp (`>= 1 ms`)
    eff_atk = min(atk_n, max(1, n_seg // 2))
    if eff_atk > 1:
        r_in = (0.5 * (1.0 - np.cos(np.linspace(0.0, math.pi, eff_atk, dtype=np.float32)))).reshape(-1, 1)
        seg[:eff_atk] *= r_in

    # Click-free release ramp
    if (is_gate or do_loop) and target_dur_sec is not None and target_dur_sec > 0.0:
        gate_frames = max(16, int(round(float(target_dur_sec) * sr)))
        rel_start = min(n_seg - 1, gate_frames)
        eff_rel = max(1, min(rel_n, n_seg - rel_start))
        if eff_rel > 1:
            r_out = (0.5 * (1.0 + np.cos(np.linspace(0.0, math.pi, eff_rel, dtype=np.float32)))).reshape(-1, 1)
            seg[rel_start : rel_start + eff_rel] *= r_out
        if rel_start + eff_rel < n_seg:
            seg = seg[: rel_start + eff_rel].copy()
    else:
        eff_rel = min(rel_n, max(1, n_seg // 3))
        if eff_rel > 1:
            r_out = (0.5 * (1.0 + np.cos(np.linspace(0.0, math.pi, eff_rel, dtype=np.float32)))).reshape(-1, 1)
            seg[n_seg - eff_rel :] *= r_out

    gain_db = float(slice_cfg.get("gain_db", 0.0))
    vel_norm = max(1, min(127, int(velocity))) / 127.0
    gain_lin = float((10.0 ** (gain_db / 20.0)) * (vel_norm ** 1.35))
    if abs(gain_lin - 1.0) > 1e-5:
        seg = np.ascontiguousarray(seg * gain_lin, dtype=np.float32)
    return np.ascontiguousarray(seg, dtype=np.float32)


class SamplerEngine(AudioEngine):
    """Canonical `engine_id = 'sampler'` (`sampler_v1`) polyphonic transient-slicer AudioEngine."""

    engine_id = "sampler"

    def render(self, req: RenderRequest) -> RenderResult:
        ref_path = req.reference_audio_path
        if ref_path is None or not Path(ref_path).is_file():
            raise ValueError(
                f"Sampler voice `{req.voice_name}` has no bound source audio file "
                "(slice a mic take via `sampler.from_take` or import a WAV via `sampler.from_file`)."
            )
        sr = max(8000, int(req.sample_rate or 48000))
        source_stereo, _ = read_audio_file(ref_path, target_sr=sr)
        if source_stereo.shape[0] <= 0:
            raise ValueError(f"Sampler source audio `{ref_path}` is empty.")
        src_dur_sec = float(source_stereo.shape[0]) / float(sr)

        raw_cfg = (req.params or {}).get("sampler")
        cfg = normalize_sampler_config(raw_cfg, max_dur_sec=src_dur_sec + 0.01) if raw_cfg else default_sampler_config(duration_sec=src_dur_sec)
        loop_mode = str(cfg.get("loop_mode", "one_shot"))

        bpm = max(20.0, float(req.bpm or 120.0))
        bpb = max(0.25, float(req.beats_per_bar or 4.0))
        spb = 60.0 / bpm
        core_sec = max(0.1, float(req.length_bars) * bpb * spb)
        core_frames = max(1, int(round(core_sec * sr)))

        tempo_map = (req.params or {}).get("tempo_map")

        def _beat_to_sec(b: float) -> float:
            if tempo_map is not None and hasattr(tempo_map, "beat_to_sec"):
                return float(tempo_map.beat_to_sec(b))
            return float(b) * spb

        sorted_notes = sorted(
            (dict(nt) for nt in (req.phrase_notes or ())),
            key=lambda nt: (float(nt.get("start_beat", 0.0)), int(nt.get("pitch", 60))),
        )

        # Render each triggered slice event, applying choke-group truncation cleanly before summing
        # Event tuple: [start_frame, end_frame, choke_group, pcm_f32]
        rendered_events: list[list[Any]] = []
        choke_fade_n = max(16, int(round(0.006 * sr)))

        for nt in sorted_notes:
            pitch = int(nt.get("pitch", 60))
            resolved = resolve_note_to_slice(cfg, pitch)
            if resolved is None:
                continue
            _sl_idx, sl_cfg, total_semi = resolved
            # In `slices` mode `total_semi` already equals `sl_cfg["pitch_semi"]`; compute extra offset cleanly
            extra_semi = total_semi - float(sl_cfg.get("pitch_semi", 0.0))
            sb = max(0.0, float(nt.get("start_beat", 0.0)))
            db = max(0.05, float(nt.get("dur_beats", 0.5)))
            start_s = _beat_to_sec(sb)
            end_s = _beat_to_sec(sb + db)
            note_dur_s = max(0.02, end_s - start_s)
            vel = int(nt.get("velocity", 100))

            pcm = render_slice_audio(
                source_stereo,
                sr,
                sl_cfg,
                pitch_semi_offset=extra_semi,
                target_dur_sec=note_dur_s,
                loop_mode=loop_mode,
                velocity=vel,
            )
            if pcm.shape[0] <= 0:
                continue
            st_f = max(0, int(round(start_s * sr)))
            cg = int(sl_cfg.get("choke_group", 0))

            # Truncate earlier events in the same non-zero choke group cleanly over 6 ms
            if cg > 0:
                for prev in rendered_events:
                    if prev[2] == cg and prev[0] <= st_f < prev[1]:
                        cut_len = max(0, st_f - prev[0])
                        p_buf = prev[3]
                        fade_end = min(p_buf.shape[0], cut_len + choke_fade_n)
                        fn = fade_end - cut_len
                        if fn > 1:
                            p_buf = p_buf[:fade_end].copy()
                            ramp = (0.5 * (1.0 + np.cos(np.linspace(0.0, math.pi, fn, dtype=np.float32)))).reshape(-1, 1)
                            p_buf[cut_len:fade_end] *= ramp
                            prev[3] = p_buf
                            prev[1] = prev[0] + fade_end
                        elif cut_len == 0:
                            prev[3] = np.zeros((0, 2), dtype=np.float32)
                            prev[1] = prev[0]

            rendered_events.append([st_f, st_f + int(pcm.shape[0]), cg, pcm])

        max_end_frame = core_frames
        for ev in rendered_events:
            if ev[1] > max_end_frame:
                max_end_frame = int(ev[1])

        out = np.zeros((max(1, max_end_frame), 2), dtype=np.float32)
        for st_f, _en_f, _cg, pcm in rendered_events:
            if pcm.shape[0] <= 0:
                continue
            en_f = min(out.shape[0], st_f + int(pcm.shape[0]))
            out[st_f:en_f] += pcm[: en_f - st_f]

        out = _soft_clip_c1(out, knee=0.95)
        total_dur_sec = round(float(out.shape[0]) / float(sr), 4)
        tail_sec = round(max(0.0, total_dur_sec - core_sec), 4)
        peak = float(np.max(np.abs(out))) if out.size else 0.0
        peak_db = round(20.0 * math.log10(max(1e-6, peak)), 2)

        return RenderResult(
            audio=np.ascontiguousarray(out, dtype=np.float32),
            sample_rate=sr,
            duration_sec=total_dur_sec,
            engine_id=self.engine_id,
            model_ref=str(req.model_ref or SAMPLER_VERSION),
            lead_in_sec=0.0,
            tail_sec=tail_sec,
            metrics={
                "sampler_version": SAMPLER_VERSION,
                "play_mode": str(cfg.get("play_mode", "slices")),
                "slice_count": len(cfg.get("slices") or ()),
                "notes_rendered": len(rendered_events),
                "peak_db": peak_db,
            },
        )


class SamplerLiveAuditionCache:
    """In-memory `< 1 ms` per-pad / per-key PCM cache for live Sampler MIDI auditioning (`SPEC-064`)."""

    def __init__(self, *, sample_rate: int = 48000, max_entries: int = 128) -> None:
        self.sample_rate = int(sample_rate)
        self.max_entries = max(16, int(max_entries))
        self._lock = threading.Lock()
        self._src_cache: OrderedDict[tuple[str, int], np.ndarray] = OrderedDict()
        self._note_cache: OrderedDict[tuple[str, str, Any, int], tuple[np.ndarray, bool, int]] = OrderedDict()

    def clear(self) -> None:
        with self._lock:
            self._note_cache.clear()

    def load_source(self, source_path: Path | str) -> np.ndarray | None:
        p = Path(source_path)
        if not p.is_file():
            return None
        key = (str(p.resolve()), self.sample_rate)
        with self._lock:
            hit = self._src_cache.get(key)
            if hit is not None:
                self._src_cache.move_to_end(key)
                return hit
        try:
            pcm, _ = read_audio_file(p, target_sr=self.sample_rate)
        except Exception:
            return None
        with self._lock:
            self._src_cache[key] = pcm
            while len(self._src_cache) > 16:
                self._src_cache.popitem(last=False)
        return pcm

    @staticmethod
    def _config_sig(voice_payload: Mapping[str, Any]) -> str:
        dp = voice_payload.get("default_params")
        scfg = dp.get("sampler") if isinstance(dp, Mapping) else None
        return json.dumps(scfg or {}, sort_keys=True)

    def get_note_sample(
        self,
        voice_payload: Mapping[str, Any],
        source_path: Path | str | None,
        pitch: int,
        *,
        fx_spec: Mapping[str, Any] | None = None,
    ) -> tuple[np.ndarray, bool, int] | None:
        """Return `(stereo_f32, is_oneshot, choke_group)` for live MIDI audition (`< 1 ms` warm hit)."""
        if source_path is None:
            return None
        if str(voice_payload.get("engine_id") or "").strip().lower() != "sampler":
            return None
        p_int = int(pitch)
        dp = voice_payload.get("default_params")
        raw_cfg = dp.get("sampler") if isinstance(dp, Mapping) else None
        if not isinstance(raw_cfg, Mapping):
            return None
        resolved = resolve_note_to_slice(raw_cfg, p_int)
        if resolved is None:
            return None

        src_key = str(Path(source_path).resolve())
        cfg_sig = self._config_sig(voice_payload)
        fx_sig = fx_spec.get("sig") if isinstance(fx_spec, Mapping) else ()
        cache_key = (src_key, cfg_sig, fx_sig, p_int)

        with self._lock:
            cached = self._note_cache.get(cache_key)
            if cached is not None:
                self._note_cache.move_to_end(cache_key)
                return cached

        src_pcm = self.load_source(source_path)
        if src_pcm is None or src_pcm.shape[0] <= 0:
            return None

        _sl_idx, sl_cfg, total_semi = resolved
        extra_semi = total_semi - float(sl_cfg.get("pitch_semi", 0.0))
        loop_mode = str(raw_cfg.get("loop_mode", "one_shot")).strip().lower()
        target_dur = 2.0 if (bool(sl_cfg.get("loop", False)) or loop_mode == "loop") else None
        pcm = render_slice_audio(
            src_pcm,
            self.sample_rate,
            sl_cfg,
            pitch_semi_offset=extra_semi,
            target_dur_sec=target_dur,
            loop_mode="one_shot" if target_dur is None else loop_mode,
            velocity=118,
        )
        if pcm.shape[0] <= 0:
            return None
        if isinstance(fx_spec, Mapping) and fx_spec.get("has_fx"):
            pcm = apply_preview_fx_pipeline(
                pcm,
                self.sample_rate,
                fx_spec,
                apply_pan=True,
                apply_gain=False,
                extend_tail=True,
            )
        is_oneshot = loop_mode == "one_shot" and not bool(sl_cfg.get("loop", False))
        choke_group = int(sl_cfg.get("choke_group", 0))
        entry = (np.ascontiguousarray(pcm, dtype=np.float32), is_oneshot, choke_group)
        with self._lock:
            self._note_cache[cache_key] = entry
            while len(self._note_cache) > self.max_entries:
                self._note_cache.popitem(last=False)
        return entry

    def prewarm_voice(
        self,
        voice_payload: Mapping[str, Any],
        source_path: Path | str | None,
        *,
        fx_spec: Mapping[str, Any] | None = None,
    ) -> int:
        """Warm all active slice pads (or chromatic anchors) into RAM for `< 1 ms` MIDI pad play."""
        if source_path is None or str(voice_payload.get("engine_id") or "").strip().lower() != "sampler":
            return 0
        dp = voice_payload.get("default_params")
        raw_cfg = dp.get("sampler") if isinstance(dp, Mapping) else None
        if not isinstance(raw_cfg, Mapping):
            return 0
        play_mode = str(raw_cfg.get("play_mode", "slices")).strip().lower()
        if play_mode == "chromatic":
            root_p = int(raw_cfg.get("root_pitch", 60))
            pitches = [p for p in range(max(0, root_p - 12), min(128, root_p + 13))]
        else:
            base_p = int(raw_cfg.get("base_pitch", 36))
            n_sl = min(32, len(raw_cfg.get("slices") or ()))
            pitches = [base_p + i for i in range(n_sl) if base_p + i <= 127]
        count = 0
        for p in pitches:
            if self.get_note_sample(voice_payload, source_path, p, fx_spec=fx_spec) is not None:
                count += 1
        return count
