"""Pure-Python Polyphonic 88-Key MIDI Piano-Roll Planner & Taxonomy (`engine/stem_planner.py`).

Implements Spec 011 Seam A (`WRK-007-light`):
  - Zero heavy ML imports (`numpy` + stdlib only, `< 1 s` offline-testable).
  - 12 canonical pitched instrument classes (`STEM_INSTRUMENTS`); drums explicitly excluded (`NEG-01`).
  - Rasterizes polyphonic MIDI notes onto the exact `86.13 Hz` BigVGAN-v2 grid (`512 / 44100`) as
    `[T, 268]` (`active_vel [88] + onset_imp [88] + note_age [88] + global_feats [4]`).
  - Parses URMP `Notes_*.txt` (`onset_sec \t freq_hz \t duration_sec`) into MIDI notes (`POS-02`).
"""
from __future__ import annotations

import math
import struct
from dataclasses import dataclass
from typing import Any, Mapping, Sequence

import numpy as np

from core.shells import effective_note_duration, evaluate_note_shells
from engine.svs_planner import SVS_HOP_SEC, SVS_SAMPLE_RATE, sec_to_svs_frames

# ---------------------------------------------------------------------------
# 1. Canonical 12-Class Instrument Taxonomy
# ---------------------------------------------------------------------------

STEM_INSTRUMENTS_V1: tuple[str, ...] = (
    "piano",
    "electric_piano",
    "acoustic_guitar",
    "electric_guitar",
    "bass",
    "violin",
    "cello",
    "strings",
    "woodwind",
    "brass",
    "organ",
    "synth_pad",
)
STEM_INSTRUMENTS: tuple[str, ...] = STEM_INSTRUMENTS_V1 + ("drums",)
STEM_INST_TO_ID: dict[str, int] = {name: idx for idx, name in enumerate(STEM_INSTRUMENTS)}

STEM_MIDI_MIN = 21  # A0
STEM_MIDI_MAX = 108  # C8
STEM_N_KEYS = STEM_MIDI_MAX - STEM_MIDI_MIN + 1  # 88
STEM_COND_DIM = STEM_N_KEYS * 3 + 4  # 268
STEM_MPE_DIM = STEM_N_KEYS + 2  # 90 = [pitch_frac(88), global_dev(1), has_mpe(1)]


def map_gm_program_to_stem_class(
    program_num: int,
    *,
    is_drum: bool = False,
    allow_drums: bool = False,
) -> str | None:
    """Map General MIDI program `0..127` to canonical stem class (`allow_drums=True` enables `drums` for `WRK-007-full`)."""
    if is_drum:
        return "drums" if allow_drums else None
    p = int(program_num)
    if p < 0 or p > 127:
        return None
    if p in (0, 1, 2, 3, 6, 7):
        return "piano"
    if p in (4, 5):
        return "electric_piano"
    if 8 <= p <= 15:
        return "synth_pad"  # chromatic percussion / celesta / vibes -> melodic pad/bell family
    if 16 <= p <= 23:
        return "organ"
    if p in (24, 25):
        return "acoustic_guitar"
    if 26 <= p <= 31:
        return "electric_guitar"
    if 32 <= p <= 39:
        return "bass"
    if p in (40, 41):
        return "violin"
    if p == 42:
        return "cello"
    if p == 43:
        return "bass"  # contrabass
    if 44 <= p <= 51:
        return "strings"
    if 52 <= p <= 55:
        return "synth_pad"  # synth choir / voice pads
    if 56 <= p <= 63:
        return "brass"
    if 64 <= p <= 79:
        return "woodwind"
    if 80 <= p <= 103:
        return "synth_pad"
    return None  # ethnic / percussive / SFX excluded in WRK-007-light


_URMP_CODE_MAP: dict[str, str] = {
    "vn": "violin",
    "va": "violin",
    "vc": "cello",
    "db": "bass",
    "fl": "woodwind",
    "ob": "woodwind",
    "cl": "woodwind",
    "bn": "woodwind",
    "sax": "woodwind",
    "tpt": "brass",
    "hn": "brass",
    "tbn": "brass",
    "tba": "brass",
}


def map_urmp_code_to_stem_class(code: str) -> str | None:
    """Map a URMP instrument abbreviation (`vn`, `vc`, `db`, `fl`, `tpt`, ...) to canonical stem class."""
    return _URMP_CODE_MAP.get(str(code).strip().lower())


def resolve_stem_instrument(text: str) -> str:
    """Resolve a Super Studio Voice name, `model_ref`, or caption into one of the 12 canonical stem classes."""
    low = str(text or "").strip().lower()
    if low in STEM_INST_TO_ID:
        return low
    if any(k in low for k in ("rhodes", "wurlitzer", "electric piano", "electric_piano", "epiano", "e-piano")):
        return "electric_piano"
    if any(k in low for k in ("piano", "grand", "felt", "upright piano", "keys")):
        return "piano"
    if any(k in low for k in ("cello", "violoncello")):
        return "cello"
    if any(k in low for k in ("violin", "viola", "fiddle")):
        return "violin"
    if any(k in low for k in ("string", "orchestr", "ensemble")):
        return "strings"
    if any(k in low for k in ("bass", "contrabass", "double bass", "upright")):
        return "bass"
    if any(k in low for k in ("nylon", "steel", "acoustic guitar", "acoustic_guitar", "fingerstyle")):
        return "acoustic_guitar"
    if any(k in low for k in ("electric guitar", "electric_guitar", "jazz guitar", "guitar")):
        return "electric_guitar" if "electric" in low else "acoustic_guitar"
    if any(k in low for k in ("organ", "hammond", "accordion", "harmonica")):
        return "organ"
    if any(k in low for k in ("trumpet", "trombone", "horn", "brass", "tuba")):
        return "brass"
    if any(k in low for k in ("flute", "clarinet", "oboe", "sax", "bassoon", "woodwind")):
        return "woodwind"
    if any(k in low for k in ("drum", "kit", "percussion", "snare", "kick", "cymbal", "hihat", "hi-hat", "triangle", "timpani")):
        return "drums"
    if any(k in low for k in ("pad", "synth", "bell", "vibe", "marimba")):
        return "synth_pad"
    return "piano"


# ---------------------------------------------------------------------------
# 2. URMP Notes Parser (POS-02)
# ---------------------------------------------------------------------------


def parse_urmp_notes_txt(text: str) -> list[dict[str, float]]:
    """Parse URMP `Notes_*.txt` (`onset_sec \\t freq_hz \\t duration_sec`) into normalized MIDI note dicts."""
    notes: list[dict[str, float]] = []
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        parts = line.split()
        if len(parts) < 3:
            continue
        try:
            onset = float(parts[0])
            freq_hz = float(parts[1])
            dur = float(parts[2])
        except ValueError:
            continue
        if freq_hz <= 20.0 or dur <= 0.01:
            continue
        midi = int(round(69.0 + 12.0 * math.log2(freq_hz / 440.0)))
        notes.append(
            {
                "start_sec": max(0.0, onset),
                "end_sec": max(0.0, onset) + dur,
                "pitch": float(midi),
                "velocity": 0.80,
            }
        )
    notes.sort(key=lambda n: (n["start_sec"], n["pitch"]))
    return notes


def _read_vlq(buf: bytes, pos: int) -> tuple[int, int]:
    val = 0
    while pos < len(buf):
        b = buf[pos]
        pos += 1
        val = (val << 7) | (b & 0x7F)
        if not (b & 0x80):
            break
    return val, pos


def parse_smf_notes(data: bytes, *, honor_sustain_pedal: bool = True) -> list[dict[str, float]]:
    """Pure-stdlib Standard MIDI File (SMF type 0/1) note extractor with exact tempo map & CC64 sustain."""
    if len(data) < 14 or data[:4] != b"MThd":
        raise ValueError("Invalid Standard MIDI File header")
    hdr_len = struct.unpack(">I", data[4:8])[0]
    _fmt, n_tracks, division = struct.unpack(">HHH", data[8:14])
    if division & 0x8000:
        raise ValueError("SMPTE MIDI timecode division not supported")
    tpq = max(1, int(division))

    pos = 8 + hdr_len
    tempo_events: list[tuple[int, int]] = [(0, 500000)]  # (tick, us_per_quarter)
    # Collect raw events across all tracks: (tick, kind, ch, d1, d2)
    raw_events: list[tuple[int, int, int, int, int]] = []

    for _ in range(n_tracks):
        if pos + 8 > len(data) or data[pos : pos + 4] != b"MTrk":
            break
        trk_len = struct.unpack(">I", data[pos + 4 : pos + 8])[0]
        t_end = min(len(data), pos + 8 + trk_len)
        p = pos + 8
        tick = 0
        running_status = 0
        while p < t_end:
            delta, p = _read_vlq(data, p)
            tick += delta
            if p >= t_end:
                break
            status = data[p]
            if status & 0x80:
                p += 1
                if status < 0xF0:
                    running_status = status
            else:
                status = running_status

            if status == 0xFF:  # Meta event
                if p >= t_end:
                    break
                meta_type = data[p]
                p += 1
                mlen, p = _read_vlq(data, p)
                mdata = data[p : p + mlen]
                p += mlen
                if meta_type == 0x51 and len(mdata) == 3:
                    us_pq = (mdata[0] << 16) | (mdata[1] << 8) | mdata[2]
                    tempo_events.append((tick, max(1000, us_pq)))
                elif meta_type == 0x2F:
                    break
            elif status in (0xF0, 0xF7):  # SysEx
                slen, p = _read_vlq(data, p)
                p += slen
            else:
                msg_type = status & 0xF0
                ch = status & 0x0F
                if msg_type in (0xC0, 0xD0):
                    p += 1
                elif msg_type in (0x80, 0x90, 0xA0, 0xB0, 0xE0):
                    if p + 2 > t_end:
                        break
                    d1, d2 = data[p], data[p + 1]
                    p += 2
                    if msg_type == 0x90 and d2 > 0:
                        raw_events.append((tick, 1, ch, d1, d2))  # note_on
                    elif msg_type == 0x80 or (msg_type == 0x90 and d2 == 0):
                        raw_events.append((tick, 0, ch, d1, 0))  # note_off
                    elif msg_type == 0xB0 and d1 == 64:
                        raw_events.append((tick, 2, ch, d1, d2))  # CC64 sustain pedal
                else:
                    break
        pos = t_end

    # Build piecewise-linear tick -> sec tempo table
    tempo_events.sort(key=lambda x: x[0])
    tempo_segs: list[tuple[int, float, float]] = []  # (start_tick, start_sec, sec_per_tick)
    cur_t, cur_sec, cur_us = 0, 0.0, 500000
    for tk, us in tempo_events:
        if tk > cur_t:
            cur_sec += (tk - cur_t) * (cur_us / 1_000_000.0) / float(tpq)
            cur_t = tk
        cur_us = us
        if tempo_segs and tempo_segs[-1][0] == tk:
            tempo_segs[-1] = (tk, cur_sec, (cur_us / 1_000_000.0) / float(tpq))
        else:
            tempo_segs.append((tk, cur_sec, (cur_us / 1_000_000.0) / float(tpq)))
    if not tempo_segs:
        tempo_segs.append((0, 0.0, 0.5 / float(tpq)))

    def _tick_to_sec(tk: int) -> float:
        lo, hi = 0, len(tempo_segs) - 1
        while lo < hi:
            mid = (lo + hi + 1) // 2
            if tempo_segs[mid][0] <= tk:
                lo = mid
            else:
                hi = mid - 1
        t0, s0, spt = tempo_segs[lo]
        return s0 + (tk - t0) * spt

    # Match note_on / note_off with optional CC64 sustain pedal
    raw_events.sort(key=lambda e: (e[0], e[1]))  # note_off(0) before note_on(1) at same tick
    active: dict[tuple[int, int], tuple[float, float]] = {}  # (ch, pitch) -> (start_sec, vel)
    sustained: dict[tuple[int, int], tuple[float, float]] = {}
    pedal_down: dict[int, bool] = {}
    notes: list[dict[str, float]] = []

    for tk, kind, ch, d1, d2 in raw_events:
        t_sec = _tick_to_sec(tk)
        if kind == 1:  # note_on
            key = (ch, d1)
            if key in active:
                s0, v0 = active.pop(key)
                if t_sec > s0 + 0.01:
                    notes.append({"start_sec": s0, "end_sec": t_sec, "pitch": float(d1), "velocity": v0})
            if key in sustained:
                s0, v0 = sustained.pop(key)
                if t_sec > s0 + 0.01:
                    notes.append({"start_sec": s0, "end_sec": t_sec, "pitch": float(d1), "velocity": v0})
            active[key] = (t_sec, max(0.05, min(1.0, float(d2) / 127.0)))
        elif kind == 0:  # note_off
            key = (ch, d1)
            if key in active:
                s0, v0 = active.pop(key)
                if honor_sustain_pedal and pedal_down.get(ch, False):
                    sustained[key] = (s0, v0)
                elif t_sec > s0 + 0.01:
                    notes.append({"start_sec": s0, "end_sec": t_sec, "pitch": float(d1), "velocity": v0})
        elif kind == 2 and honor_sustain_pedal:  # CC64
            is_down = d2 >= 64
            was_down = pedal_down.get(ch, False)
            pedal_down[ch] = is_down
            if was_down and not is_down:
                for key in [k for k in sustained if k[0] == ch]:
                    s0, v0 = sustained.pop(key)
                    if t_sec > s0 + 0.01:
                        notes.append({"start_sec": s0, "end_sec": t_sec, "pitch": float(key[1]), "velocity": v0})

    # Close any lingering held notes cleanly
    last_sec = _tick_to_sec(raw_events[-1][0]) if raw_events else 0.0
    for (_, pitch), (s0, v0) in list(active.items()) + list(sustained.items()):
        e = max(s0 + 0.2, last_sec)
        notes.append({"start_sec": s0, "end_sec": e, "pitch": float(pitch), "velocity": v0})

    notes.sort(key=lambda n: (n["start_sec"], n["pitch"]))
    return notes


# ---------------------------------------------------------------------------
# 3. Polyphonic 88-Key Piano-Roll Rasterizer (POS-01, NEG-02)
# ---------------------------------------------------------------------------


def fold_midi_to_88_key(pitch: int) -> int:
    """Fold any MIDI note number by octaves safely into `[21, 108]` (`NEG-02`)."""
    p = int(pitch)
    while p < STEM_MIDI_MIN:
        p += 12
    while p > STEM_MIDI_MAX:
        p -= 12
    return p - STEM_MIDI_MIN


@dataclass(frozen=True)
class StemRollFeatures:
    """Exact 86.13 Hz polyphonic MIDI piano-roll + optional MPE pitch-bend conditioning for `StemFlowModel`."""

    n_frames: int
    duration_sec: float
    roll_cond: np.ndarray  # [T, 268] float32 = [active_vel(88), onset_imp(88), note_age(88), global(4)]
    active_mask: np.ndarray  # [T] float32 (1.0 when any note or onset is active, 0.0 during rests/tails)
    mpe_cond: np.ndarray | None = None  # [T, 90] float32 = [pitch_frac(88), global_dev(1), has_mpe(1)]


def rasterize_midi_roll(
    notes: Sequence[Mapping[str, Any]],
    duration_sec: float,
    *,
    bpm: float = 120.0,
    hop_sec: float = SVS_HOP_SEC,
    target_frames: int | None = None,
    allow_empty: bool = False,
    is_drum: bool = False,
    f0_hz_curve: np.ndarray | None = None,
) -> StemRollFeatures:
    """Rasterize polyphonic MIDI notes into `[T, 268]` conditioning + optional `[T, 90]` MPE pitch-bend (`SPEC-072`).

    Supports both time-domain notes (`start_sec`, `end_sec`) and beat-domain notes
    (`start_beat`, `dur_beats` with `bpm`), GM drums (`is_drum=True`), `SPEC-026` pitch Note Shells
    (`slide`/`vibrato`/`fall`/`grace`), and continuous solo `f0_hz_curve` (`WRK-007-full`).
    """
    if not notes and not allow_empty:
        raise ValueError("Cannot rasterize an empty MIDI note sequence")
    n_frames = int(target_frames) if target_frames is not None else sec_to_svs_frames(duration_sec)
    if n_frames <= 0:
        raise ValueError(f"target_frames must be > 0, got {n_frames}")

    sec_per_beat = 60.0 / max(20.0, float(bpm))
    active_vel = np.zeros((n_frames, STEM_N_KEYS), dtype=np.float32)
    onset_imp = np.zeros((n_frames, STEM_N_KEYS), dtype=np.float32)
    note_age = np.zeros((n_frames, STEM_N_KEYS), dtype=np.float32)
    mpe_pitch = np.zeros((n_frames, STEM_N_KEYS), dtype=np.float32)
    mpe_glob = np.zeros((n_frames,), dtype=np.float32)
    has_shell_mpe = False

    for ev in notes:
        if "start_sec" in ev and "end_sec" in ev:
            s0 = float(ev["start_sec"])
            s1 = float(ev["end_sec"])
        else:
            sb = float(ev.get("start_beat", 0.0))
            db = float(ev.get("dur_beats", 1.0))
            s0 = sb * sec_per_beat
            s1 = (sb + db) * sec_per_beat
        if s1 <= s0 + 1e-4 or s1 <= 0.0 or s0 >= n_frames * hop_sec:
            continue

        raw_midi_p = int(round(float(ev["pitch"])))
        key_idx = fold_midi_to_88_key(raw_midi_p)
        raw_vel = float(ev.get("velocity", 0.8))
        vel = raw_vel / 127.0 if raw_vel > 1.5 else raw_vel
        vel = max(0.05, min(1.0, vel))
        shells = tuple(ev.get("shells") or ())
        raw_dur = max(0.02, s1 - s0)
        if is_drum:
            # Crisp percussive windows: cymbals/rides/triangles ring longer than kick/snare/closed hat
            max_drum_dur = 1.20 if raw_midi_p in (46, 49, 51, 52, 53, 55, 57, 59, 80, 81) else 0.35
            eff_dur = min(raw_dur, max_drum_dur)
        else:
            eff_dur = effective_note_duration(shells, raw_dur, sec_per_beat=sec_per_beat) if shells else raw_dur
        eff_s1 = s0 + eff_dur

        f0 = max(0, int(math.floor(s0 / hop_sec)))
        f1 = min(n_frames, max(f0 + 1, int(math.ceil(eff_s1 / hop_sec))))

        # Active velocity, note age & native MPE pitch-bend from Note Shells (`SPEC-026` / `SPEC-072`)
        onset_extra = 0.0
        for t in range(f0, f1):
            elapsed = max(0.0, (t + 0.5) * hop_sec - s0)
            frame_vel = vel
            p_off_st = 0.0
            if shells and not is_drum:
                p_off_st, amp_m, _br, on_b = evaluate_note_shells(shells, elapsed, raw_dur, sec_per_beat=sec_per_beat)
                frame_vel = max(0.05, min(1.0, vel * amp_m))
                if abs(p_off_st) > 1e-3:
                    has_shell_mpe = True
                    mpe_v = max(-1.0, min(1.0, float(p_off_st) / 2.0))
                    mpe_pitch[t, key_idx] = mpe_v
                    mpe_glob[t] = mpe_v
                if t == f0:
                    onset_extra = max(onset_extra, on_b)
            if frame_vel > active_vel[t, key_idx]:
                active_vel[t, key_idx] = frame_vel
            age_v = math.tanh(elapsed / 1.0)
            if active_vel[t, key_idx] == frame_vel:
                note_age[t, key_idx] = age_v

        # Crisp 3-frame attack impulse (~35 ms), boosted for `accent` / `staccato` shells
        imp0 = min(1.0, 1.0 + 0.25 * onset_extra)
        if 0 <= f0 < n_frames:
            onset_imp[f0, key_idx] = max(onset_imp[f0, key_idx], imp0)
        if 0 <= f0 + 1 < n_frames:
            onset_imp[f0 + 1, key_idx] = max(onset_imp[f0 + 1, key_idx], 0.55)
        if 0 <= f0 + 2 < n_frames:
            onset_imp[f0 + 2, key_idx] = max(onset_imp[f0 + 2, key_idx], 0.25)

    # Optional ground-truth continuous F0 curve (e.g. solo URMP strings/winds/brass via torchfcpe)
    has_f0_mpe = False
    if f0_hz_curve is not None and not is_drum and len(f0_hz_curve) > 0:
        f0_arr = np.asarray(f0_hz_curve, dtype=np.float32)
        if len(f0_arr) != n_frames:
            src_x = np.linspace(0.0, 1.0, len(f0_arr), dtype=np.float64)
            dst_x = np.linspace(0.0, 1.0, n_frames, dtype=np.float64)
            f0_arr = np.interp(dst_x, src_x, f0_arr).astype(np.float32)
        for t in range(n_frames):
            f_hz = float(f0_arr[t])
            if f_hz <= 25.0:
                continue
            row = active_vel[t]
            if float(row.max()) <= 0.0:
                continue
            dom_key = int(np.argmax(row))
            note_midi = float(dom_key + STEM_MIDI_MIN)
            meas_midi = 69.0 + 12.0 * math.log2(f_hz / 440.0)
            diff_st = meas_midi - note_midi
            if abs(diff_st) <= 2.5:
                mpe_v = max(-1.0, min(1.0, diff_st / 2.0))
                mpe_pitch[t, dom_key] = mpe_v
                mpe_glob[t] = mpe_v
                has_f0_mpe = True

    mpe_cond: np.ndarray | None = None
    if has_shell_mpe or has_f0_mpe:
        has_flag = np.ones((n_frames, 1), dtype=np.float32)
        mpe_cond = np.concatenate([mpe_pitch, mpe_glob[:, None], has_flag], axis=-1)

    # 4 global summary channels: [polyphony_norm, mean_pitch_norm, active_flag, phrase_pos_frac]
    glob = np.zeros((n_frames, 4), dtype=np.float32)
    key_norm = (np.arange(STEM_N_KEYS, dtype=np.float32) + float(STEM_MIDI_MIN) - 60.0) / 24.0
    active_bin = (active_vel > 0.0).astype(np.float32)
    poly = active_bin.sum(axis=1)
    glob[:, 0] = np.minimum(1.0, poly / 8.0)
    has_any = poly > 0.5
    if np.any(has_any):
        weighted_p = (active_vel[has_any] @ key_norm) / (active_vel[has_any].sum(axis=1) + 1e-6)
        glob[has_any, 1] = np.clip(weighted_p, -2.0, 2.0)
        glob[has_any, 2] = 1.0
    glob[:, 3] = np.arange(n_frames, dtype=np.float32) / float(max(1, n_frames - 1))

    roll_cond = np.concatenate([active_vel, onset_imp, note_age, glob], axis=-1)
    active_mask = np.where((poly > 0.5) | (onset_imp.max(axis=1) > 0.1), 1.0, 0.0).astype(np.float32)
    return StemRollFeatures(
        n_frames=n_frames,
        duration_sec=float(duration_sec),
        roll_cond=roll_cond,
        active_mask=active_mask,
        mpe_cond=mpe_cond,
    )
