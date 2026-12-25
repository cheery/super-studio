"""Pure stdlib MIDI-to-Score feature extraction, rubato beat reconstruction & Gestate `.notes` export (`SPEC-071` / `WRK-012`).

Strictly pure stdlib (`G06-core-boundary` clean — zero torch/numpy/ui imports).
Shared identically between Modal training (`engine/training/modal_midi_to_score.py`)
and local streaming/offline inference (`engine/midi_to_score.py`) for zero train/infer skew.
"""
from __future__ import annotations

from dataclasses import dataclass, field
import math
from typing import Any, Sequence

SCORE_SUBDIVS_PER_BEAT: int = 12  # LCM(4, 3): exact straight 16ths AND triplets!
SCORE_DUR_CLASSES: tuple[float, ...] = (
    1.0 / 6.0,   # 0: 16th-triplet (0.1667)
    0.25,        # 1: 16th note
    1.0 / 3.0,   # 2: 8th-triplet (0.3333)
    0.5,         # 3: 8th note
    2.0 / 3.0,   # 4: quarter-triplet (0.6667)
    0.75,        # 5: dotted 8th
    1.0,         # 6: quarter note
    1.5,         # 7: dotted quarter
    2.0,         # 8: half note
    3.0,         # 9: dotted half
    4.0,         # 10: whole note
)
SCORE_VOICE_NAMES: tuple[str, ...] = ("RH / Lead", "LH / Bass", "Inner")
NOTE_FEATURE_DIM: int = 14
CHORD_SIMUL_SEC: float = 0.045


@dataclass(frozen=True)
class RawMidiNote:
    pitch: int
    onset_sec: float
    dur_sec: float
    velocity: int = 96
    channel: int = 0


@dataclass(frozen=True)
class NoteScorePrediction:
    beat_dur_sec: float
    subdiv_12: int
    dur_class: int
    voice_id: int
    downbeat_prob: float = 0.0
    phrase_break_prob: float = 0.0


@dataclass
class TranscribedScoreResult:
    estimated_bpm: float
    time_sig: str
    length_bars: int
    all_notes: list[dict[str, Any]]
    voices: dict[int, list[dict[str, Any]]]
    phrase_breaks_beats: list[float] = field(default_factory=list)
    tempo_points: list[dict[str, float]] = field(default_factory=list)
    expressive_offsets_sec: list[float] = field(default_factory=list)
    used_neural: bool = False


def nearest_dur_class(dur_beats: float) -> int:
    """Map continuous beat duration onto the closest canonical `SCORE_DUR_CLASSES` index in log space."""
    d = max(0.08, float(dur_beats))
    ld = math.log(d)
    best_i = 0
    best_err = 1e9
    for i, c in enumerate(SCORE_DUR_CLASSES):
        err = abs(ld - math.log(c))
        if err < best_err:
            best_err = err
            best_i = i
    return best_i


def quantize_subdiv_12(beat: float) -> tuple[int, int]:
    """Return `(whole_beat, subdiv_12 ∈ 0..11)` for a continuous beat value."""
    ticks = int(round(float(beat) * SCORE_SUBDIVS_PER_BEAT))
    wb = ticks // SCORE_SUBDIVS_PER_BEAT
    sd = ticks % SCORE_SUBDIVS_PER_BEAT
    return wb, sd


def sort_raw_notes(notes: Sequence[RawMidiNote]) -> list[RawMidiNote]:
    return sorted(notes, key=lambda n: (round(n.onset_sec, 5), n.pitch, round(n.dur_sec, 5)))


def extract_note_event_features(notes: Sequence[RawMidiNote]) -> list[list[float]]:
    """Extract exact 14-D causal/local-window features per sorted MIDI note event (`SPEC-071`).

    Features per note `i`:
      0: pitch_norm       `(pitch - 60) / 36.0`
      1: pitch_pc_sin     `sin(2π * (pitch % 12) / 12)`
      2: pitch_pc_cos     `cos(2π * (pitch % 12) / 12)`
      3: vel_norm         `velocity / 127.0`
      4: log_dur_sec      `clamp(log(max(dur_sec, 0.02)), -4, 3) / 3.0`
      5: log_ioi_prev     `clamp(log(max(ioi_prev, 0.005)), -5.3, 2.5) / 3.0`
      6: log_ioi_next     `clamp(log(max(ioi_next, 0.005)), -5.3, 2.5) / 3.0`
      7: is_chord_prev    `1.0` if `ioi_prev <= 0.045s` else `0.0`
      8: is_chord_next    `1.0` if `ioi_next <= 0.045s` else `0.0`
      9: chord_rank_norm  normalized vertical rank within simultaneous chord `[0, 1]`
     10: dpitch_prev      `clamp((pitch[i] - pitch[i-1]) / 24.0, -2, 2)`
     11: dpitch_next      `clamp((pitch[i+1] - pitch[i]) / 24.0, -2, 2)`
     12: local_density    `min(1.0, notes_within_1s / 12.0)`
     13: rel_pitch_win    `(pitch[i] - median_pitch_window) / 24.0`
    """
    n = len(notes)
    if n == 0:
        return []

    # Precompute simultaneous chord groups for chord_rank_norm
    chord_rank = [0.5] * n
    i = 0
    while i < n:
        j = i + 1
        t0 = notes[i].onset_sec
        while j < n and (notes[j].onset_sec - t0) <= CHORD_SIMUL_SEC:
            j += 1
        sz = j - i
        if sz > 1:
            order = sorted(range(i, j), key=lambda idx: notes[idx].pitch)
            for r, idx in enumerate(order):
                chord_rank[idx] = float(r) / float(sz - 1)
        i = j

    feats: list[list[float]] = []
    for idx, nt in enumerate(notes):
        p = int(nt.pitch)
        pc_ang = 2.0 * math.pi * float(p % 12) / 12.0
        ioi_prev = (nt.onset_sec - notes[idx - 1].onset_sec) if idx > 0 else 0.5
        ioi_next = (notes[idx + 1].onset_sec - nt.onset_sec) if idx + 1 < n else 0.5
        ioi_prev = max(0.0, ioi_prev)
        ioi_next = max(0.0, ioi_next)

        log_dur = max(-4.0, min(3.0, math.log(max(0.02, nt.dur_sec)))) / 3.0
        log_ip = max(-5.3, min(2.5, math.log(max(0.005, ioi_prev)))) / 3.0
        log_in = max(-5.3, min(2.5, math.log(max(0.005, ioi_next)))) / 3.0
        ch_prev = 1.0 if (idx > 0 and ioi_prev <= CHORD_SIMUL_SEC) else 0.0
        ch_next = 1.0 if (idx + 1 < n and ioi_next <= CHORD_SIMUL_SEC) else 0.0

        dp_prev = max(-2.0, min(2.0, float(p - notes[idx - 1].pitch) / 24.0)) if idx > 0 else 0.0
        dp_next = max(-2.0, min(2.0, float(notes[idx + 1].pitch - p) / 24.0)) if idx + 1 < n else 0.0

        # Local 1.0s density & ±12-note median pitch context
        lo_w = max(0, idx - 12)
        hi_w = min(n, idx + 13)
        dens_cnt = 0
        win_pitches: list[int] = []
        for k in range(lo_w, hi_w):
            win_pitches.append(notes[k].pitch)
            if abs(notes[k].onset_sec - nt.onset_sec) <= 0.5:
                dens_cnt += 1
        win_pitches.sort()
        med_p = float(win_pitches[len(win_pitches) // 2])
        rel_p = max(-2.0, min(2.0, (float(p) - med_p) / 24.0))

        feats.append([
            (float(p) - 60.0) / 36.0,
            math.sin(pc_ang),
            math.cos(pc_ang),
            max(0.0, min(1.0, float(nt.velocity) / 127.0)),
            log_dur,
            log_ip,
            log_in,
            ch_prev,
            ch_next,
            chord_rank[idx],
            dp_prev,
            dp_next,
            min(1.0, float(dens_cnt) / 12.0),
            rel_p,
        ])
    return feats


def _estimate_heuristic_beat_dur(onsets: Sequence[float]) -> float:
    """Estimate dominant quarter-note beat duration (seconds, `60..165 BPM`) via multi-lag onset autocorrelation."""
    if len(onsets) < 2:
        return 0.5  # 120 BPM
    # Collapse simultaneous chord onsets while recording chord multiplicity (heavier chord hits mark real beats!)
    uniq: list[float] = [onsets[0]]
    weights: list[float] = [1.0]
    for t in onsets[1:]:
        if (t - uniq[-1]) > CHORD_SIMUL_SEC:
            uniq.append(t)
            weights.append(1.0)
        else:
            weights[-1] += 0.65
    if len(uniq) < 2:
        return 0.5

    # Collect multi-lag intervals (1..4 steps ahead) so beat-level pulse beats 1.5x triplet-8th harmonics!
    lags: list[tuple[float, float]] = []
    m = len(uniq)
    for i in range(m):
        for j in range(i + 1, min(m, i + 5)):
            d = uniq[j] - uniq[i]
            if 0.14 <= d <= 2.4:
                lags.append((d, weights[i] * weights[j]))
    if not lags:
        return 0.5

    best_bd = 0.5
    best_score = -1e9
    for step in range(65):
        bd = 0.36 + step * 0.01  # 0.36s (~167 BPM) .. 1.00s (60 BPM)
        score = 0.0
        for d, w in lags:
            r = d / bd
            # Strong score for integer beat multiples (1, 2, 3 beats) — immune to 1.5x triplet aliasing!
            if 0.75 <= r <= 3.3:
                err_int = abs(r - round(r))
                if err_int < 0.16:
                    score += w * (1.8 if round(r) == 1 else 1.1) * math.exp(-((err_int / 0.08) ** 2))
            # Secondary support for true 1/2, 1/3, 2/3 subdivisions
            err_sub = min(abs(r - g) for g in (1.0 / 3.0, 0.5, 2.0 / 3.0))
            if err_sub < 0.08:
                score += w * 0.35 * math.exp(-((err_sub / 0.045) ** 2))
        bpm = 60.0 / bd
        prior = math.exp(-(((bpm - 108.0) / 42.0) ** 2))
        tot = score * (0.80 + 0.20 * prior)
        if tot > best_score:
            best_score = tot
            best_bd = bd
    return best_bd


def heuristic_predict_note_score(notes: Sequence[RawMidiNote]) -> list[NoteScorePrediction]:
    """Zero-dependency pure-stdlib MIDI-to-Score predictor with Beat PLL rubato tracking (offline fallback)."""
    if not notes:
        return []
    ordered = sort_raw_notes(notes)
    onsets = [n.onset_sec for n in ordered]
    base_bd = _estimate_heuristic_beat_dur(onsets)

    # Global pitch split heuristic (if wide piano span >= 16 semitones, split RH vs LH around adaptive split)
    pitches = [n.pitch for n in ordered]
    span = max(pitches) - min(pitches)
    sorted_p = sorted(pitches)
    split_pitch = max(52, min(64, sorted_p[len(sorted_p) // 2])) if span >= 16 else -1

    # Group simultaneous chord notes so chord jitter never corrupts beat phase!
    groups: list[list[int]] = []
    i = 0
    n_ord = len(ordered)
    while i < n_ord:
        g = [i]
        t0 = ordered[i].onset_sec
        j = i + 1
        while j < n_ord and (ordered[j].onset_sec - t0) <= CHORD_SIMUL_SEC:
            g.append(j)
            j += 1
        groups.append(g)
        i = j

    preds: list[NoteScorePrediction | None] = [None] * n_ord
    ema_bd = base_bd
    cur_beat = 0.0
    prev_gt = sum(ordered[k].onset_sec for k in groups[0]) / float(len(groups[0]))
    last_beat_t = prev_gt
    last_beat_idx = 0

    for g_idx, g in enumerate(groups):
        gt = sum(ordered[k].onset_sec for k in g) / float(len(g))
        dt = max(0.0, gt - prev_gt)
        prev_gt = gt
        if g_idx > 0:
            cur_beat += dt / ema_bd
            # Phase-Locked Loop: whenever a group lands near an integer beat (`±0.14` beat),
            # update local rubato `ema_bd` from the actual elapsed beat duration!
            nearest_b = int(round(cur_beat))
            if nearest_b > last_beat_idx and abs(cur_beat - float(nearest_b)) <= 0.14:
                db_int = nearest_b - last_beat_idx
                meas_bd = (gt - last_beat_t) / float(db_int)
                if 0.72 * base_bd <= meas_bd <= 1.38 * base_bd:
                    ema_bd = 0.55 * ema_bd + 0.45 * meas_bd
                # Pull phase tightly onto exact beat grid (eliminates rubato phase lag before triplets!)
                cur_beat = float(nearest_b)
                last_beat_t = gt
                last_beat_idx = nearest_b

        wb, sd = quantize_subdiv_12(cur_beat)
        db_prob = 0.9 if (sd == 0 and (wb % 4 == 0)) else 0.05
        pb_prob = 0.85 if (g_idx > 0 and dt >= 1.8 * ema_bd) else 0.02
        for k in g:
            nt = ordered[k]
            dc = nearest_dur_class(nt.dur_sec / ema_bd)
            vid = 1 if (split_pitch > 0 and nt.pitch < split_pitch) else 0
            preds[k] = NoteScorePrediction(
                beat_dur_sec=ema_bd,
                subdiv_12=sd,
                dur_class=dc,
                voice_id=vid,
                downbeat_prob=db_prob,
                phrase_break_prob=pb_prob,
            )
    return [p for p in preds if p is not None]


def reconstruct_score_notes(
    notes: Sequence[RawMidiNote],
    preds: Sequence[NoteScorePrediction],
    *,
    time_sig: str = "4/4",
    split_voices: bool = True,
    used_neural: bool = False,
    reference_bpm: float | None = None,
) -> TranscribedScoreResult:
    """Integrate per-note tempo, 1/12-beat phase, duration & voice predictions into canonical Super Studio notes."""
    if not notes:
        return TranscribedScoreResult(
            estimated_bpm=120.0,
            time_sig=time_sig,
            length_bars=4,
            all_notes=[],
            voices={},
            used_neural=used_neural,
        )
    if len(notes) != len(preds):
        raise ValueError(f"Expected len(preds)==len(notes), got {len(preds)} vs {len(notes)}")

    bpb = 4.0
    if "/" in time_sig:
        try:
            num, den = time_sig.split("/", 1)
            bpb = float(int(num)) * (4.0 / float(int(den)))
        except Exception:
            bpb = 4.0

    # Group simultaneous chord notes (dt <= CHORD_SIMUL_SEC) so rolled chords align cleanly!
    groups: list[list[int]] = []
    i = 0
    n = len(notes)
    while i < n:
        g = [i]
        t0 = notes[i].onset_sec
        j = i + 1
        while j < n and (notes[j].onset_sec - t0) <= CHORD_SIMUL_SEC:
            g.append(j)
            j += 1
        groups.append(g)
        i = j

    # Initialize beat duration from IOI autocorrelation (zero barline drift!), gently informed by neural tempo
    ioi_bd = _estimate_heuristic_beat_dur([notes[g[0]].onset_sec for g in groups])
    all_raw_bds = sorted(max(0.28, min(1.35, pr.beat_dur_sec)) for pr in preds)
    med_raw_bd = all_raw_bds[len(all_raw_bds) // 2]
    bd_scale = 1.0
    if used_neural:
        ref_bd = (
            60.0 / max(30.0, min(240.0, float(reference_bpm)))
            if (reference_bpm is not None and len(groups) < 16)
            else ioi_bd
        )
        ratio = med_raw_bd / max(0.20, ref_bd)
        if ratio > 1.55:
            bd_scale = 0.5
        elif ratio < 0.65:
            bd_scale = 2.0
    neural_med_scaled = max(0.25, min(1.50, med_raw_bd * bd_scale))
    # Anchor base tempo to measured IOI (with gentle neural prior) so barlines never drift by 10%+!
    if used_neural and abs(neural_med_scaled - ioi_bd) / max(0.20, ioi_bd) <= 0.14:
        base_bd = 0.70 * ioi_bd + 0.30 * neural_med_scaled
    else:
        base_bd = ioi_bd
    ema_bd = base_bd

    t_origin = notes[groups[0][0]].onset_sec
    prev_group_t = t_origin
    last_beat_t = t_origin
    last_beat_idx = 0
    cont_beat = 0.0
    prev_quant_beat = -1.0

    all_out: list[dict[str, Any]] = []
    voice_buckets: dict[int, list[dict[str, Any]]] = {}
    expr_offsets: list[float] = []
    phrase_breaks: list[float] = []
    tempo_knots_raw: list[tuple[float, float]] = []

    for g_idx, g in enumerate(groups):
        g_t = sum(notes[k].onset_sec for k in g) / float(len(g))
        g_bds = sorted(max(0.25, min(1.50, preds[k].beat_dur_sec * bd_scale)) for k in g)
        raw_bd = g_bds[len(g_bds) // 2]

        dt = max(0.0, g_t - prev_group_t)
        prev_group_t = g_t
        if g_idx > 0:
            cont_beat += dt / max(0.25, ema_bd)
            # Phase-Locked Loop: whenever an onset lands near an integer beat (`±0.16` beat),
            # measure true elapsed rubato tempo and lock beat phase tightly onto the barline!
            nearest_b = int(round(cont_beat))
            if nearest_b > last_beat_idx and abs(cont_beat - float(nearest_b)) <= 0.16:
                db_int = nearest_b - last_beat_idx
                meas_bd = (g_t - last_beat_t) / float(db_int)
                if 0.72 * base_bd <= meas_bd <= 1.38 * base_bd:
                    ema_bd = 0.55 * ema_bd + 0.45 * meas_bd
                cont_beat = float(nearest_b)
                last_beat_t = g_t
                last_beat_idx = nearest_b
            elif used_neural and 0.80 * base_bd <= raw_bd <= 1.25 * base_bd:
                ema_bd = 0.90 * ema_bd + 0.10 * raw_bd

        # Pick consensus 1/12-beat subdivision within chord group, anchored near `cont_beat`
        sd_votes: dict[int, int] = {}
        for k in g:
            sd_k = int(preds[k].subdiv_12) % SCORE_SUBDIVS_PER_BEAT
            sd_votes[sd_k] = sd_votes.get(sd_k, 0) + 1
        best_sd = max(
            sd_votes.items(),
            key=lambda kv: (kv[1], -abs(((cont_beat * SCORE_SUBDIVS_PER_BEAT) % SCORE_SUBDIVS_PER_BEAT) - kv[0])),
        )[0]

        # Trust-region phase snap: accept neural `best_sd` only within ±0.16 beat of `cont_beat`,
        # otherwise quantize `cont_beat` directly to the nearest 1/12-beat grid slot!
        cand_wb = int(round(cont_beat - float(best_sd) / float(SCORE_SUBDIVS_PER_BEAT)))
        cand_q = max(0.0, float(cand_wb) + float(best_sd) / float(SCORE_SUBDIVS_PER_BEAT))
        if abs(cand_q - cont_beat) <= 0.16:
            q_beat = cand_q
        else:
            wb_c, sd_c = quantize_subdiv_12(cont_beat)
            q_beat = max(0.0, float(wb_c) + float(sd_c) / float(SCORE_SUBDIVS_PER_BEAT))

        # Strictly preserve temporal order: distinct non-simultaneous groups (`dt > CHORD_SIMUL_SEC`)
        # MUST NEVER collapse backwards onto `prev_quant_beat` into a mashed chord!
        if prev_quant_beat >= 0.0:
            min_next = prev_quant_beat + (1.0 / float(SCORE_SUBDIVS_PER_BEAT)) if dt > CHORD_SIMUL_SEC else prev_quant_beat
            if q_beat < min_next - 1e-6:
                wb_m, sd_m = quantize_subdiv_12(max(cont_beat, min_next))
                q_beat = max(min_next, float(wb_m) + float(sd_m) / float(SCORE_SUBDIVS_PER_BEAT))

        cont_beat = 0.70 * cont_beat + 0.30 * q_beat
        prev_quant_beat = q_beat

        if g_idx == 0 or (q_beat - tempo_knots_raw[-1][0]) >= 2.0:
            tempo_knots_raw.append((round(q_beat, 4), round(60.0 / ema_bd, 2)))

        # Phrase boundary detection
        max_pb = max(preds[k].phrase_break_prob for k in g)
        if g_idx > 0 and (max_pb >= 0.55 or dt >= 2.0 * ema_bd):
            if not phrase_breaks or (q_beat - phrase_breaks[-1]) >= 2.0:
                phrase_breaks.append(round(q_beat, 4))

        for k in g:
            nt = notes[k]
            pr = preds[k]
            dc = max(0, min(len(SCORE_DUR_CLASSES) - 1, int(pr.dur_class)))
            pred_dur_b = SCORE_DUR_CLASSES[dc]
            meas_dur_b = max(1.0 / 12.0, nt.dur_sec / max(0.25, ema_bd))
            # Physical duration sanity guard: never chop a sustained note or stretch a staccato note by > 2x!
            if pred_dur_b < meas_dur_b * 0.50 or pred_dur_b > meas_dur_b * 2.0:
                dur_b = SCORE_DUR_CLASSES[nearest_dur_class(meas_dur_b)]
            else:
                dur_b = pred_dur_b
            ideal_t = t_origin + q_beat * ema_bd
            off_s = round(nt.onset_sec - ideal_t, 4)
            expr_offsets.append(off_s)

            vid = max(0, min(len(SCORE_VOICE_NAMES) - 1, int(pr.voice_id))) if split_voices else 0
            ev = {
                "start_beat": round(q_beat, 4),
                "dur_beats": round(dur_b, 4),
                "pitch": max(0, min(127, int(nt.pitch))),
                "velocity": max(1, min(127, int(nt.velocity))),
            }
            all_out.append(ev)
            voice_buckets.setdefault(vid, []).append(dict(ev))

    # Merge tiny stray voices (< 2 notes) into the nearest populated voice
    if split_voices and len(voice_buckets) > 1:
        major = [v for v, ns in voice_buckets.items() if len(ns) >= 2]
        if major:
            for v in list(voice_buckets.keys()):
                if v not in major:
                    target = min(major, key=lambda m: abs(m - v))
                    voice_buckets[target].extend(voice_buckets.pop(v))
            for v in voice_buckets:
                voice_buckets[v].sort(key=lambda d: (d["start_beat"], d["pitch"]))

    # Estimate global median BPM
    all_bpms = sorted(60.0 / max(0.28, min(1.35, p.beat_dur_sec)) for p in preds)
    est_bpm = round(all_bpms[len(all_bpms) // 2], 1)

    max_end = max((d["start_beat"] + d["dur_beats"] for d in all_out), default=bpb)
    length_bars = max(1, int(math.ceil(max_end / max(1.0, bpb))))

    tempo_pts = [{"beat": b, "bpm": bpm} for (b, bpm) in tempo_knots_raw]
    return TranscribedScoreResult(
        estimated_bpm=est_bpm,
        time_sig=time_sig,
        length_bars=length_bars,
        all_notes=all_out,
        voices=voice_buckets,
        phrase_breaks_beats=phrase_breaks,
        tempo_points=tempo_pts,
        expressive_offsets_sec=expr_offsets,
        used_neural=used_neural,
    )


def format_gestate_notes(
    notes: Sequence[dict[str, Any]],
    *,
    bpm: float = 120.0,
    title: str = "Transcribed Score",
) -> str:
    """Serialize quantized score notes into clean Gestate `.notes` event text (`WRK-012`)."""
    lines = [
        f"# {title}",
        f"# tempo: {round(float(bpm), 2)} BPM",
        "# format: start_beat dur_beats midi_pitch velocity",
    ]
    for nt in sorted(notes, key=lambda d: (float(d["start_beat"]), int(d["pitch"]))):
        sb = float(nt["start_beat"])
        db = float(nt["dur_beats"])
        p = int(nt["pitch"])
        v = int(nt.get("velocity", 96))
        lines.append(f"{sb:.4f} {db:.4f} {p} {v}")
    return "\n".join(lines) + "\n"
