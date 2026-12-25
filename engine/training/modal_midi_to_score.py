#!/usr/bin/env python3
"""Modal GPU Training Pipeline for `WRK-012` — Streaming MIDI-to-Score Partituuri Transcriber (`SPEC-071`).

3-stage pipeline on `daw-instrument-vol` (`~$0.25` total on `1x L4`, ~12 min):
  - Stage 1 (`prepare_dataset`, CPU ~2 min):
      * Clones & parses real human rubato ASAP piano performances (`midi_performance` + `performance_annotations`)
      * Parses existing `daw-instrument-vol/slakh2100/train` multi-instrument stems (`RH/Lead`, `LH/Bass`, `Inner`)
      * Caches compact `midi_to_score_cache/{asap_real,slakh_scores}.pt` on volume
  - Stage 2 (`train_midi_to_score`, `1x L4` ~9 min, 15,000 steps):
      * Trains ~6.1M `StreamingMidiToScoreModel` on 35% real ASAP rubato + 50% Slakh2100 with
        continuous synthetic rubato/ritardando/micro-timing + 15% triplet/swing/2-hand rubato etudes
      * Randomizes `lookahead_override ∈ {0, 2, 4, 8}` so both 0-latency streaming & buffered modes excel
  - Stage 3 (`eval_midi_to_score`, `1x L4` ~30 s):
      * Evaluates held-out ASAP real rubato, Slakh2100 rubato, and synthetic triplet+rubato benchmarks

Usage:
  modal run engine/training/modal_midi_to_score.py --stage all --max-steps 15000
"""
from __future__ import annotations

import json
import math
from pathlib import Path
import random
import subprocess
import time
from typing import Any

import modal

APP_NAME = "super-studio-midi-to-score-v1"
VOL_NAME = "daw-instrument-vol"
VOL_MOUNT = "/vol"

app = modal.App(APP_NAME)
vol = modal.Volume.from_name(VOL_NAME, create_if_missing=True)

m2s_image = (
    modal.Image.debian_slim(python_version="3.12")
    .apt_install("git")
    .pip_install(
        "torch>=2.4.0",
        "numpy>=1.26.0",
        "mido>=1.3.2",
        "pyyaml>=6.0",
    )
    .add_local_dir("core", remote_path="/app/core")
    .add_local_dir("engine", remote_path="/app/engine")
)


def _sys_path_setup() -> None:
    import sys

    if "/app" not in sys.path:
        sys.path.insert(0, "/app")


# ---------------------------------------------------------------------------
# Stage 1: Parse ASAP (Real Human Rubato) + Slakh2100 (Multi-Instrument)
# ---------------------------------------------------------------------------


def _parse_asap_annotations(ann_path: Path) -> list[tuple[float, bool]]:
    """Parse ASAP beat annotation TSV (`time_sec \\t time_sec \\t label` where `db` marks downbeat)."""
    beats: list[tuple[float, bool]] = []
    for line in ann_path.read_text(encoding="utf-8", errors="ignore").splitlines():
        parts = line.strip().split()
        if len(parts) < 2:
            continue
        try:
            t = float(parts[0])
        except ValueError:
            continue
        lbl = parts[2].lower() if len(parts) >= 3 else ""
        is_db = ("db" in lbl) or (lbl.startswith("b") and lbl.endswith(",1")) or (lbl == "1")
        beats.append((t, is_db))
    beats.sort(key=lambda x: x[0])
    # Deduplicate monotonic timestamps
    clean: list[tuple[float, bool]] = []
    for t, db in beats:
        if not clean or t > clean[-1][0] + 0.05:
            clean.append((t, db))
    return clean


def _parse_midi_wallclock(mid_path: Path) -> list[tuple[int, float, float, int]]:
    """Return sorted list of `(pitch, onset_sec, dur_sec, velocity)` from a performance MIDI."""
    import mido

    mf = mido.MidiFile(str(mid_path))
    tempo = 500_000
    tpb = max(1, int(mf.ticks_per_beat))
    active: dict[tuple[int, int], tuple[float, int]] = {}
    out: list[tuple[int, float, float, int]] = []
    t_sec = 0.0
    for msg in mido.merge_tracks(mf.tracks):
        t_sec += mido.tick2second(msg.time, tpb, tempo)
        if msg.type == "set_tempo":
            tempo = int(msg.tempo)
        elif msg.type == "note_on" and msg.velocity > 0:
            ch = int(getattr(msg, "channel", 0))
            if ch == 9:
                continue  # skip GM drums
            key = (ch, int(msg.note))
            if key in active:
                st, sv = active.pop(key)
                out.append((key[1], st, max(0.03, t_sec - st), sv))
            active[key] = (t_sec, int(msg.velocity))
        elif msg.type == "note_off" or (msg.type == "note_on" and msg.velocity == 0):
            ch = int(getattr(msg, "channel", 0))
            key = (ch, int(msg.note))
            if key in active:
                st, sv = active.pop(key)
                out.append((key[1], st, max(0.03, t_sec - st), sv))
    out.sort(key=lambda x: (round(x[1], 5), x[0]))
    return out


def _assign_piano_voices(pitches: list[int], onsets: list[float]) -> list[int]:
    """Smoothly separate 2-hand piano notes into RH (`0`), LH (`1`), and occasional inner (`2`) using pitch + continuity."""
    n = len(pitches)
    if n == 0:
        return []
    voices = [0] * n
    rh_ema = 67.0
    lh_ema = 50.0
    i = 0
    while i < n:
        j = i + 1
        while j < n and (onsets[j] - onsets[i]) <= 0.045:
            j += 1
        grp = sorted(range(i, j), key=lambda k: pitches[k])
        if len(grp) == 1:
            k = grp[0]
            p = float(pitches[k])
            if p < 55.0 or (p < 62.0 and abs(p - lh_ema) + 3.0 < abs(p - rh_ema)):
                voices[k] = 1
                lh_ema = 0.85 * lh_ema + 0.15 * p
            else:
                voices[k] = 0
                rh_ema = 0.85 * rh_ema + 0.15 * p
        else:
            lo_p = pitches[grp[0]]
            hi_p = pitches[grp[-1]]
            if hi_p - lo_p >= 14:
                mid = 0.5 * (lo_p + hi_p)
                for idx_r, k in enumerate(grp):
                    p = pitches[k]
                    if p <= mid - 2.0:
                        voices[k] = 1
                        lh_ema = 0.88 * lh_ema + 0.12 * float(p)
                    elif p >= mid + 2.0:
                        voices[k] = 0
                        rh_ema = 0.88 * rh_ema + 0.12 * float(p)
                    else:
                        voices[k] = 2 if len(grp) >= 4 else (1 if p < 58 else 0)
            else:
                v_all = 1 if (0.5 * (lo_p + hi_p) < 57.0) else 0
                for k in grp:
                    voices[k] = v_all
                if v_all == 1:
                    lh_ema = 0.85 * lh_ema + 0.15 * float(lo_p)
                else:
                    rh_ema = 0.85 * rh_ema + 0.15 * float(hi_p)
        i = j
    return voices


def _parse_slakh_track_score(track_dir: Path) -> dict[str, Any] | None:
    """Extract clean score-beat multi-voice note sequence from one Slakh2100 track."""
    import mido
    import yaml

    meta_p = track_dir / "metadata.yaml"
    midi_dir = track_dir / "MIDI"
    if not meta_p.is_file() or not midi_dir.is_dir():
        return None
    meta = yaml.safe_load(meta_p.read_text(encoding="utf-8", errors="ignore")) or {}
    stems = meta.get("stems") or {}
    notes_all: list[tuple[float, float, int, int, int]] = []  # (beat, dur_beats, pitch, vel, voice_id)

    for sid, info in stems.items():
        if not isinstance(info, dict):
            continue
        if bool(info.get("is_drum", False)):
            continue
        inst_cls = str(info.get("inst_class", "")).lower()
        mid_p = midi_dir / f"{sid}.mid"
        if not mid_p.is_file():
            continue
        try:
            mf = mido.MidiFile(str(mid_p))
        except Exception:
            continue
        tpb = max(1, int(mf.ticks_per_beat))
        # Assign role: Bass -> 1, Pad/Strings/Organ/Choir -> 2, Piano/Guitar/Lead/Brass/Reed/Synth -> 0 (or split piano)
        is_bass = "bass" in inst_cls
        is_inner = any(k in inst_cls for k in ("pad", "strings", "organ", "choir", "ensemble"))
        is_piano = "piano" in inst_cls

        active: dict[int, tuple[float, int]] = {}
        beat_cur = 0.0
        stem_notes: list[tuple[float, float, int, int]] = []
        for msg in mido.merge_tracks(mf.tracks):
            beat_cur += float(msg.time) / float(tpb)
            if msg.type == "note_on" and msg.velocity > 0:
                p = int(msg.note)
                if p in active:
                    sb, sv = active.pop(p)
                    stem_notes.append((sb, max(0.08, beat_cur - sb), p, sv))
                active[p] = (beat_cur, int(msg.velocity))
            elif msg.type == "note_off" or (msg.type == "note_on" and msg.velocity == 0):
                p = int(msg.note)
                if p in active:
                    sb, sv = active.pop(p)
                    stem_notes.append((sb, max(0.08, beat_cur - sb), p, sv))
        if not stem_notes:
            continue
        # Cap super-dense tracks to keep balanced voice representation (max ~3 stems)
        for sb, db, p, sv in stem_notes:
            if is_bass:
                vid = 1
            elif is_piano:
                vid = 1 if p < 57 else 0
            elif is_inner:
                vid = 2
            else:
                vid = 0
            notes_all.append((sb, db, p, sv, vid))
        if len(notes_all) > 6000:
            break

    if len(notes_all) < 64:
        return None
    notes_all.sort(key=lambda x: (round(x[0], 4), x[2]))
    return {
        "track_id": track_dir.name,
        "beats": [round(x[0], 4) for x in notes_all],
        "durs": [round(min(8.0, x[1]), 4) for x in notes_all],
        "pitches": [int(x[2]) for x in notes_all],
        "vels": [int(x[3]) for x in notes_all],
        "voices": [int(x[4]) for x in notes_all],
    }


@app.function(image=m2s_image, volumes={VOL_MOUNT: vol}, cpu=4.0, memory=12288, timeout=900)
def prepare_dataset(force: bool = False) -> dict[str, Any]:
    """Cache ASAP real human rubato performances + Slakh2100 multi-instrument scores on volume."""
    _sys_path_setup()
    import bisect
    import csv
    import torch

    from core.score_transcribe import nearest_dur_class, quantize_subdiv_12

    vol.reload()
    cache_dir = Path(VOL_MOUNT) / "midi_to_score_cache"
    cache_dir.mkdir(parents=True, exist_ok=True)
    asap_pt = cache_dir / "asap_real.pt"
    slakh_pt = cache_dir / "slakh_scores.pt"

    # 1. ASAP real classical rubato performances
    asap_items: list[dict[str, Any]] = []
    if asap_pt.is_file() and not force:
        asap_items = torch.load(asap_pt, map_location="cpu", weights_only=False)
        print(f"[prepare] Loaded cached ASAP items: {len(asap_items)}", flush=True)
    else:
        asap_repo = Path("/tmp/asap-dataset")
        if not asap_repo.is_dir():
            print("[prepare] Cloning ASAP dataset (fosfrancesco/asap-dataset)...", flush=True)
            subprocess.run(
                ["git", "clone", "--depth", "1", "https://github.com/fosfrancesco/asap-dataset.git", str(asap_repo)],
                check=True,
            )
        meta_csv = asap_repo / "metadata.csv"
        if meta_csv.is_file():
            with meta_csv.open("r", encoding="utf-8") as fh:
                rows = list(csv.DictReader(fh))
            print(f"[prepare] Parsing {len(rows)} ASAP performances...", flush=True)
            for r_idx, row in enumerate(rows):
                mid_rel = row.get("midi_performance") or ""
                ann_rel = row.get("performance_annotations") or ""
                if not mid_rel or not ann_rel:
                    continue
                mid_p = asap_repo / mid_rel
                ann_p = asap_repo / ann_rel
                if not mid_p.is_file() or not ann_p.is_file():
                    continue
                beats = _parse_asap_annotations(ann_p)
                if len(beats) < 16:
                    continue
                try:
                    raw_notes = _parse_midi_wallclock(mid_p)
                except Exception:
                    continue
                if len(raw_notes) < 48:
                    continue

                b_times = [b[0] for b in beats]
                b_dbs = [b[1] for b in beats]
                t_min, t_max = b_times[0], b_times[-1]

                # Filter notes inside annotated beat window & compute ground-truth rubato targets
                onsets: list[float] = []
                durs_s: list[float] = []
                pitches: list[int] = []
                vels: list[int] = []
                beat_durs: list[float] = []
                subdivs: list[int] = []
                dur_cls: list[int] = []
                downbeats: list[int] = []
                pbreaks: list[int] = []

                prev_b = 0.0
                for p, t_on, dur_s, vel in raw_notes:
                    if t_on < t_min or t_on >= t_max:
                        continue
                    pos = bisect.bisect_right(b_times, t_on) - 1
                    pos = max(0, min(len(b_times) - 2, pos))
                    bd = max(0.25, min(1.50, b_times[pos + 1] - b_times[pos]))
                    frac = (t_on - b_times[pos]) / bd
                    cont_b = float(pos) + frac
                    wb, sd = quantize_subdiv_12(cont_b)
                    # Downbeat check: note quantized onto an annotated downbeat (`sd == 0` and `b_dbs[wb]`)
                    db_idx = max(0, min(len(b_dbs) - 1, wb))
                    is_db = 1 if (sd == 0 and b_dbs[db_idx]) else 0
                    dc = nearest_dur_class(dur_s / bd)
                    is_pb = 1 if (len(onsets) > 0 and (cont_b - prev_b) >= 1.75) else 0
                    prev_b = cont_b

                    onsets.append(round(t_on, 4))
                    durs_s.append(round(dur_s, 4))
                    pitches.append(p)
                    vels.append(vel)
                    beat_durs.append(round(bd, 4))
                    subdivs.append(sd)
                    dur_cls.append(dc)
                    downbeats.append(is_db)
                    pbreaks.append(is_pb)

                if len(onsets) < 48:
                    continue
                voices = _assign_piano_voices(pitches, onsets)
                asap_items.append(
                    {
                        "id": f"asap_{r_idx:04d}",
                        "split": "val" if (r_idx % 10 == 0) else "train",
                        "onsets": onsets,
                        "durs_s": durs_s,
                        "pitches": pitches,
                        "vels": vels,
                        "beat_durs": beat_durs,
                        "subdivs": subdivs,
                        "dur_cls": dur_cls,
                        "voices": voices,
                        "downbeats": downbeats,
                        "pbreaks": pbreaks,
                    }
                )
        torch.save(asap_items, asap_pt)
        print(f"[prepare] Saved {len(asap_items)} ASAP real rubato performances!", flush=True)

    # 2. Slakh2100 multi-instrument clean scores
    slakh_items: list[dict[str, Any]] = []
    if slakh_pt.is_file() and not force:
        slakh_items = torch.load(slakh_pt, map_location="cpu", weights_only=False)
        print(f"[prepare] Loaded cached Slakh2100 tracks: {len(slakh_items)}", flush=True)
    else:
        slakh_root = Path(VOL_MOUNT) / "slakh2100" / "train"
        if slakh_root.is_dir():
            tracks = sorted(p for p in slakh_root.iterdir() if p.is_dir())
            print(f"[prepare] Parsing {len(tracks)} Slakh2100 tracks...", flush=True)
            for idx, td in enumerate(tracks):
                item = _parse_slakh_track_score(td)
                if item is not None:
                    item["split"] = "val" if (idx % 10 == 0) else "train"
                    slakh_items.append(item)
        torch.save(slakh_items, slakh_pt)
        print(f"[prepare] Saved {len(slakh_items)} Slakh2100 score tracks!", flush=True)

    vol.commit()
    return {
        "asap_total": len(asap_items),
        "asap_val": sum(1 for x in asap_items if x["split"] == "val"),
        "slakh_total": len(slakh_items),
        "slakh_val": sum(1 for x in slakh_items if x["split"] == "val"),
    }


# ---------------------------------------------------------------------------
# On-the-Fly Synthetic Rubato + Triplet Etude Generators
# ---------------------------------------------------------------------------


def _apply_synthetic_rubato_to_score(
    beats: list[float],
    durs: list[float],
    pitches: list[int],
    vels: list[int],
    voices: list[int],
    rng: random.Random,
    *,
    seq_len: int = 256,
    bpb: int = 4,
) -> dict[str, Any]:
    """Synthesize realistic continuous rubato, ritardando, chord roll & micro-timing on a clean score window."""
    from core.score_transcribe import RawMidiNote, extract_note_event_features, nearest_dur_class, quantize_subdiv_12

    n = len(beats)
    if n > seq_len:
        s0 = rng.randint(0, n - seq_len)
        s1 = s0 + seq_len
    else:
        s0, s1 = 0, n

    b_sub = beats[s0:s1]
    d_sub = durs[s0:s1]
    p_sub = pitches[s0:s1]
    v_sub = vels[s0:s1]
    vo_sub = voices[s0:s1]
    L = len(b_sub)

    b_off = math.floor(b_sub[0] / float(bpb)) * float(bpb)
    base_bpm = rng.uniform(66.0, 168.0)
    base_bd = 60.0 / base_bpm
    # Smooth rubato curve: base + slow sinusoidal wave + gentle drift (up to ±22%!)
    rub_amp = rng.uniform(0.03, 0.20)
    rub_freq = rng.uniform(0.08, 0.28)
    rub_phase = rng.uniform(0.0, 2.0 * math.pi)
    drift = rng.uniform(-0.12, 0.12)
    jitter_s = rng.uniform(0.004, 0.022)
    transp = rng.randint(-5, 5)
    dur_scale = rng.uniform(0.78, 1.15)
    total_beats = max(1.0, b_sub[-1] - b_sub[0])

    # Build piecewise-integrated wall-clock time at each note's beat position
    def _bd_at(rel_b: float) -> float:
        u = rel_b / total_beats
        factor = 1.0 + rub_amp * math.sin(2.0 * math.pi * rub_freq * rel_b + rub_phase) + drift * (u - 0.5)
        return max(0.28, min(1.30, base_bd * factor))

    # Numerical integration on 0.25-beat grid for exact monotonic beat -> sec mapping
    max_rel = max(1.0, b_sub[-1] - b_off) + 2.0
    n_grid = int(math.ceil(max_rel * 4.0)) + 2
    t_grid = [0.0] * n_grid
    for gi in range(1, n_grid):
        rb = (gi - 0.5) * 0.25
        t_grid[gi] = t_grid[gi - 1] + 0.25 * _bd_at(rb)

    def _beat_to_sec(b_val: float) -> float:
        rel = max(0.0, b_val - b_off)
        idx = min(n_grid - 2, int(rel * 4.0))
        frac = rel * 4.0 - idx
        return t_grid[idx] + frac * (t_grid[idx + 1] - t_grid[idx])

    raw_list: list[RawMidiNote] = []
    t_bd: list[float] = []
    t_sd: list[int] = []
    t_du: list[int] = []
    t_vo: list[int] = []
    t_db: list[float] = []
    t_pb: list[float] = []

    prev_b = b_sub[0]
    for i in range(L):
        b_i = b_sub[i]
        rel = max(0.0, b_i - b_off)
        bd_i = _bd_at(rel)
        # Human micro-timing + slight chord roll
        t_on = max(0.0, _beat_to_sec(b_i) + rng.gauss(0.0, jitter_s))
        dur_s = max(0.03, d_sub[i] * bd_i * dur_scale)
        p_i = max(21, min(108, int(p_sub[i]) + transp))
        v_i = max(20, min(127, int(v_sub[i]) + rng.randint(-8, 8)))

        wb, sd = quantize_subdiv_12(b_i - b_off)
        is_db = 1.0 if (sd == 0 and (wb % bpb == 0)) else 0.0
        is_pb = 1.0 if (i > 0 and (b_i - prev_b) >= 1.75) else 0.0
        prev_b = b_i

        raw_list.append(RawMidiNote(pitch=p_i, onset_sec=t_on, dur_sec=dur_s, velocity=v_i))
        t_bd.append(math.log(bd_i))
        t_sd.append(sd)
        t_du.append(nearest_dur_class(d_sub[i]))
        t_vo.append(int(vo_sub[i]))
        t_db.append(is_db)
        t_pb.append(is_pb)

    # Re-sort by jittered onset_sec while carrying all targets together
    order = sorted(range(L), key=lambda k: (round(raw_list[k].onset_sec, 5), raw_list[k].pitch))
    raw_sorted = [raw_list[k] for k in order]
    feats = extract_note_event_features(raw_sorted)
    return {
        "feats": feats,
        "log_bd": [t_bd[k] for k in order],
        "subdiv": [t_sd[k] for k in order],
        "dur": [t_du[k] for k in order],
        "voice": [t_vo[k] for k in order],
        "downbeat": [t_db[k] for k in order],
        "pbreak": [t_pb[k] for k in order],
    }


def _generate_synthetic_triplet_etude(rng: random.Random, *, seq_len: int = 256) -> dict[str, Any]:
    """Generate a rich 2-hand rubato piano etude packed with triplets, swing, chords & phrase rests."""
    bpb = rng.choice([4, 4, 4, 3])
    scales = [
        [0, 2, 4, 5, 7, 9, 11],
        [0, 2, 3, 5, 7, 8, 10],
        [0, 2, 3, 5, 7, 9, 10],
    ]
    scale = rng.choice(scales)
    root = rng.randint(55, 67)
    beats: list[float] = []
    durs: list[float] = []
    pitches: list[int] = []
    vels: list[int] = []
    voices: list[int] = []

    rh_patterns = [
        [(0.0, 1.0 / 3.0), (1.0 / 3.0, 1.0 / 3.0), (2.0 / 3.0, 1.0 / 3.0)],  # exact triplet!
        [(0.0, 2.0 / 3.0), (2.0 / 3.0, 1.0 / 3.0)],                          # triplet swing!
        [(0.0, 0.5), (0.5, 0.5)],                                             # 8ths
        [(0.0, 0.25), (0.25, 0.25), (0.5, 0.25), (0.75, 0.25)],               # 16ths
        [(0.0, 0.75), (0.75, 0.25)],                                          # dotted 8th + 16th
        [(0.0, 1.0)],                                                         # quarter
    ]
    bar = 0
    while len(beats) < seq_len + 32:
        # Occasional 2-beat phrase breath
        if bar > 0 and bar % 4 == 0 and rng.random() < 0.45:
            bar += 1
            continue
        for bt in range(bpb):
            b0 = float(bar * bpb + bt)
            # LH bass/chord on beat 0 (and beat 2 in 4/4)
            if bt == 0 or (bpb == 4 and bt == 2 and rng.random() < 0.7):
                deg = rng.choice([0, 3, 4, 5])
                bass_p = root - 12 + scale[deg % len(scale)]
                bass_dur = 2.0 if (bpb == 4 and bt == 0 and rng.random() < 0.5) else 1.0
                beats.append(b0)
                durs.append(bass_dur)
                pitches.append(bass_p)
                vels.append(rng.randint(72, 104))
                voices.append(1)
                if rng.random() < 0.45:
                    beats.append(b0)
                    durs.append(bass_dur)
                    pitches.append(bass_p + 7)
                    vels.append(rng.randint(64, 92))
                    voices.append(1)
            # RH melody pattern (strongly biased toward triplets & mixed rhythms!)
            pat = rng.choice(rh_patterns)
            for off, d_b in pat:
                deg = rng.randint(0, 10)
                p = root + scale[deg % len(scale)] + 12 * (deg // len(scale))
                beats.append(b0 + off)
                durs.append(d_b)
                pitches.append(p)
                vels.append(rng.randint(78, 114))
                voices.append(0)
        bar += 1

    return _apply_synthetic_rubato_to_score(beats, durs, pitches, vels, voices, rng, seq_len=seq_len, bpb=bpb)


def _sample_asap_window(item: dict[str, Any], rng: random.Random, *, seq_len: int = 256, augment: bool = True) -> dict[str, Any]:
    from core.score_transcribe import RawMidiNote, extract_note_event_features

    n = len(item["onsets"])
    if n > seq_len:
        s0 = rng.randint(0, n - seq_len) if augment else 0
        s1 = s0 + seq_len
    else:
        s0, s1 = 0, n

    speed = rng.uniform(0.84, 1.18) if augment else 1.0
    transp = rng.randint(-5, 5) if augment else 0
    t0 = item["onsets"][s0]
    raw_list: list[RawMidiNote] = []
    log_bd: list[float] = []
    for k in range(s0, s1):
        t_on = (item["onsets"][k] - t0) / speed
        dur_s = max(0.03, item["durs_s"][k] / speed)
        p = max(21, min(108, int(item["pitches"][k]) + transp))
        bd = max(0.25, min(1.50, item["beat_durs"][k] / speed))
        raw_list.append(RawMidiNote(pitch=p, onset_sec=t_on, dur_sec=dur_s, velocity=int(item["vels"][k])))
        log_bd.append(math.log(bd))

    feats = extract_note_event_features(raw_list)
    return {
        "feats": feats,
        "log_bd": log_bd,
        "subdiv": list(item["subdivs"][s0:s1]),
        "dur": list(item["dur_cls"][s0:s1]),
        "voice": list(item["voices"][s0:s1]),
        "downbeat": [float(x) for x in item["downbeats"][s0:s1]],
        "pbreak": [float(x) for x in item["pbreaks"][s0:s1]],
    }


# ---------------------------------------------------------------------------
# Stage 2: Train ~6.1M Streaming MIDI-to-Score Transformer (1x L4)
# ---------------------------------------------------------------------------


@app.function(
    image=m2s_image,
    volumes={VOL_MOUNT: vol},
    gpu="L4",
    cpu=4.0,
    memory=16384,
    timeout=3600,
)
def train_midi_to_score(
    run_name: str = "midi_to_score_v1",
    max_steps: int = 15000,
    batch_size: int = 48,
    seq_len: int = 256,
    lr: float = 4e-4,
    min_lr: float = 2e-5,
    warmup_steps: int = 600,
    val_every: int = 2500,
) -> dict[str, Any]:
    _sys_path_setup()
    import copy
    import torch

    from engine.midi_to_score_model import MidiToScoreConfig, StreamingMidiToScoreModel

    vol.reload()
    device = torch.device("cuda" if torch.cuda.is_available() else "cpu")
    dtype = torch.bfloat16 if device.type == "cuda" else torch.float32
    t0 = time.time()

    cache_dir = Path(VOL_MOUNT) / "midi_to_score_cache"
    asap_all = torch.load(cache_dir / "asap_real.pt", map_location="cpu", weights_only=False)
    slakh_all = torch.load(cache_dir / "slakh_scores.pt", map_location="cpu", weights_only=False)

    asap_tr = [x for x in asap_all if x["split"] == "train"]
    asap_val = [x for x in asap_all if x["split"] == "val"]
    slakh_tr = [x for x in slakh_all if x["split"] == "train"]
    slakh_val = [x for x in slakh_all if x["split"] == "val"]
    print(
        f"[train_m2s] Pools: asap_tr={len(asap_tr)}, asap_val={len(asap_val)}, "
        f"slakh_tr={len(slakh_tr)}, slakh_val={len(slakh_val)}",
        flush=True,
    )

    cfg = MidiToScoreConfig.default_6m()
    model = StreamingMidiToScoreModel(cfg).to(device)
    ema_model = copy.deepcopy(model).eval()
    print(f"[train_m2s] StreamingMidiToScoreModel params={model.count_parameters():,}", flush=True)

    opt = torch.optim.AdamW(model.parameters(), lr=lr, betas=(0.9, 0.98), weight_decay=0.01)

    def _collate(samples: list[dict[str, Any]]) -> dict[str, torch.Tensor]:
        B = len(samples)
        max_T = max(len(s["feats"]) for s in samples)
        feats = torch.zeros((B, max_T, cfg.in_dim), dtype=torch.float32)
        vm = torch.zeros((B, max_T), dtype=torch.bool)
        log_bd = torch.zeros((B, max_T), dtype=torch.float32)
        subdiv = torch.zeros((B, max_T), dtype=torch.long)
        dur = torch.zeros((B, max_T), dtype=torch.long)
        voice = torch.zeros((B, max_T), dtype=torch.long)
        db = torch.zeros((B, max_T), dtype=torch.float32)
        pb = torch.zeros((B, max_T), dtype=torch.float32)
        for i, s in enumerate(samples):
            L = len(s["feats"])
            feats[i, :L] = torch.tensor(s["feats"], dtype=torch.float32)
            vm[i, :L] = True
            log_bd[i, :L] = torch.tensor(s["log_bd"], dtype=torch.float32)
            subdiv[i, :L] = torch.tensor(s["subdiv"], dtype=torch.long)
            dur[i, :L] = torch.tensor(s["dur"], dtype=torch.long)
            voice[i, :L] = torch.tensor(s["voice"], dtype=torch.long)
            db[i, :L] = torch.tensor(s["downbeat"], dtype=torch.float32)
            pb[i, :L] = torch.tensor(s["pbreak"], dtype=torch.float32)
        return {
            "feats": feats.to(device, non_blocking=True),
            "vm": vm.to(device, non_blocking=True),
            "log_bd": log_bd.to(device, non_blocking=True),
            "subdiv": subdiv.to(device, non_blocking=True),
            "dur": dur.to(device, non_blocking=True),
            "voice": voice.to(device, non_blocking=True),
            "db": db.to(device, non_blocking=True),
            "pb": pb.to(device, non_blocking=True),
        }

    # Build deterministic validation suite once (real ASAP + rubato Slakh + rubato triplets)
    val_rng = random.Random(2026)
    val_samples: list[dict[str, Any]] = []
    for it in asap_val[:48]:
        val_samples.append(_sample_asap_window(it, val_rng, seq_len=seq_len, augment=False))
    for it in slakh_val[:24]:
        val_samples.append(
            _apply_synthetic_rubato_to_score(
                it["beats"], it["durs"], it["pitches"], it["vels"], it["voices"], val_rng, seq_len=seq_len
            )
        )
    for _ in range(16):
        val_samples.append(_generate_synthetic_triplet_etude(val_rng, seq_len=seq_len))

    def _eval_val() -> dict[str, float]:
        ema_model.eval()
        tot_loss = 0.0
        n_b = 0
        bpm_err_sum = 0.0
        sd_ok = 0
        du_ok = 0
        vo_ok = 0
        tot_n = 0
        with torch.inference_mode():
            for off in range(0, len(val_samples), 16):
                b = _collate(val_samples[off : off + 16])
                with torch.amp.autocast("cuda", dtype=dtype):
                    losses = ema_model.compute_loss(
                        b["feats"],
                        b["vm"],
                        target_log_beat_dur=b["log_bd"],
                        target_subdiv=b["subdiv"],
                        target_dur=b["dur"],
                        target_voice=b["voice"],
                        target_downbeat=b["db"],
                        target_phrase_break=b["pb"],
                    )
                    out = ema_model(b["feats"], b["vm"])
                tot_loss += float(losses["loss"])
                n_b += 1
                vm = b["vm"]
                pred_bd = torch.exp(out["log_beat_dur"].float()[vm])
                true_bd = torch.exp(b["log_bd"].float()[vm])
                bpm_err_sum += float(((pred_bd - true_bd).abs() / true_bd.clamp(min=0.1)).sum().item())
                sd_ok += int((out["subdiv_logits"].argmax(-1)[vm] == b["subdiv"][vm]).sum().item())
                du_ok += int((out["dur_logits"].argmax(-1)[vm] == b["dur"][vm]).sum().item())
                vo_ok += int((out["voice_logits"].argmax(-1)[vm] == b["voice"][vm]).sum().item())
                tot_n += int(vm.sum().item())
        return {
            "val_loss": tot_loss / max(1, n_b),
            "bpm_mape_pct": 100.0 * bpm_err_sum / max(1, tot_n),
            "subdiv_acc_pct": 100.0 * sd_ok / max(1, tot_n),
            "dur_acc_pct": 100.0 * du_ok / max(1, tot_n),
            "voice_acc_pct": 100.0 * vo_ok / max(1, tot_n),
        }

    run_dir = Path(VOL_MOUNT) / "runs" / run_name
    (run_dir / "best").mkdir(parents=True, exist_ok=True)
    (run_dir / "final").mkdir(parents=True, exist_ok=True)

    def _save_ckpt(path: Path, step: int, metrics: dict[str, float]) -> None:
        torch.save(
            {
                "format": "super-studio-midi-to-score-v1",
                "step": int(step),
                "metrics": metrics,
                "config": cfg.to_dict(),
                "params": ema_model.count_parameters(),
                "state_dict": {k: v.detach().cpu() for k, v in ema_model.state_dict().items()},
            },
            path,
        )

    rng = random.Random(42)
    n_asap = int(round(batch_size * 0.35)) if asap_tr else 0
    n_etude = int(round(batch_size * 0.15))
    n_slakh = max(1, batch_size - n_asap - n_etude) if slakh_tr else 0
    if n_slakh == 0:
        n_etude = batch_size - n_asap

    class _M2SStreamDataset(torch.utils.data.IterableDataset):
        def __iter__(self):
            wi = torch.utils.data.get_worker_info()
            w_rng = random.Random(42 + (wi.id * 9973 if wi is not None else 0) + int(time.time() * 1000) % 99991)
            while True:
                u = w_rng.random()
                if asap_tr and u < 0.35:
                    yield _sample_asap_window(w_rng.choice(asap_tr), w_rng, seq_len=seq_len, augment=True)
                elif slakh_tr and u < 0.85:
                    it = w_rng.choice(slakh_tr)
                    yield _apply_synthetic_rubato_to_score(
                        it["beats"], it["durs"], it["pitches"], it["vels"], it["voices"], w_rng, seq_len=seq_len
                    )
                else:
                    yield _generate_synthetic_triplet_etude(w_rng, seq_len=seq_len)

    def _collate_cpu(samples: list[dict[str, Any]]) -> dict[str, torch.Tensor]:
        B = len(samples)
        max_T = max(len(s["feats"]) for s in samples)
        feats = torch.zeros((B, max_T, cfg.in_dim), dtype=torch.float32)
        vm = torch.zeros((B, max_T), dtype=torch.bool)
        log_bd = torch.zeros((B, max_T), dtype=torch.float32)
        subdiv = torch.zeros((B, max_T), dtype=torch.long)
        dur = torch.zeros((B, max_T), dtype=torch.long)
        voice = torch.zeros((B, max_T), dtype=torch.long)
        db = torch.zeros((B, max_T), dtype=torch.float32)
        pb = torch.zeros((B, max_T), dtype=torch.float32)
        for i, s in enumerate(samples):
            L = len(s["feats"])
            feats[i, :L] = torch.tensor(s["feats"], dtype=torch.float32)
            vm[i, :L] = True
            log_bd[i, :L] = torch.tensor(s["log_bd"], dtype=torch.float32)
            subdiv[i, :L] = torch.tensor(s["subdiv"], dtype=torch.long)
            dur[i, :L] = torch.tensor(s["dur"], dtype=torch.long)
            voice[i, :L] = torch.tensor(s["voice"], dtype=torch.long)
            db[i, :L] = torch.tensor(s["downbeat"], dtype=torch.float32)
            pb[i, :L] = torch.tensor(s["pbreak"], dtype=torch.float32)
        return {
            "feats": feats,
            "vm": vm,
            "log_bd": log_bd,
            "subdiv": subdiv,
            "dur": dur,
            "voice": voice,
            "db": db,
            "pb": pb,
        }

    loader = torch.utils.data.DataLoader(
        _M2SStreamDataset(),
        batch_size=batch_size,
        num_workers=4,
        prefetch_factor=4,
        pin_memory=(device.type == "cuda"),
        collate_fn=_collate_cpu,
    )
    loader_it = iter(loader)

    best_loss = 999.0
    best_metrics: dict[str, float] = {}
    model.train()

    for step in range(1, max_steps + 1):
        if step <= warmup_steps:
            cur_lr = lr * float(step) / float(max(1, warmup_steps))
        else:
            prog = float(step - warmup_steps) / float(max(1, max_steps - warmup_steps))
            cur_lr = min_lr + 0.5 * (lr - min_lr) * (1.0 + math.cos(math.pi * prog))
        for pg in opt.param_groups:
            pg["lr"] = cur_lr

        b_cpu = next(loader_it)
        b = {k: v.to(device, non_blocking=True) for k, v in b_cpu.items()}
        # Randomly train with shorter lookahead (0, 2, 4, 8) on 25% of steps for crisp live streaming!
        la_ovr = rng.choice([0, 2, 4, 8]) if rng.random() < 0.25 else None

        with torch.amp.autocast("cuda", dtype=dtype):
            losses = model.compute_loss(
                b["feats"],
                b["vm"],
                target_log_beat_dur=b["log_bd"],
                target_subdiv=b["subdiv"],
                target_dur=b["dur"],
                target_voice=b["voice"],
                target_downbeat=b["db"],
                target_phrase_break=b["pb"],
                lookahead_override=la_ovr,
            )

        opt.zero_grad(set_to_none=True)
        losses["loss"].backward()
        torch.nn.utils.clip_grad_norm_(model.parameters(), 1.0)
        opt.step()

        decay = min(0.998, (1.0 + step) / (10.0 + step))
        with torch.no_grad():
            for ep, p in zip(ema_model.parameters(), model.parameters()):
                ep.mul_(decay).add_(p.detach(), alpha=1.0 - decay)

        if step % 500 == 0 or step == 1:
            el = (time.time() - t0) / 60.0
            print(
                f"[m2s {step:05d}/{max_steps}] loss={float(losses['loss'].detach()):.4f} "
                f"(bd={float(losses['beat_dur_loss']):.4f} sd={float(losses['subdiv_loss']):.3f} "
                f"du={float(losses['dur_loss']):.3f} vo={float(losses['voice_loss']):.3f}) "
                f"lr={cur_lr:.2e} t={el:.1f}m",
                flush=True,
            )

        if step % val_every == 0 or step == max_steps:
            met = _eval_val()
            model.train()
            print(
                f"[m2s val @ {step:05d}] loss={met['val_loss']:.4f} "
                f"bpm_mape={met['bpm_mape_pct']:.2f}% subdiv={met['subdiv_acc_pct']:.1f}% "
                f"dur={met['dur_acc_pct']:.1f}% voice={met['voice_acc_pct']:.1f}%",
                flush=True,
            )
            if met["val_loss"] < best_loss:
                best_loss = met["val_loss"]
                best_metrics = met
                _save_ckpt(run_dir / "best" / "model.pt", step, met)
                vol.commit()

    _save_ckpt(run_dir / "final" / "model.pt", max_steps, best_metrics)
    vol.commit()
    return {
        "run_name": run_name,
        "best_metrics": best_metrics,
        "best_ckpt": f"runs/{run_name}/best/model.pt",
        "elapsed_min": round((time.time() - t0) / 60.0, 2),
    }


@app.local_entrypoint()
def main(stage: str = "all", max_steps: int = 15000, force_prep: bool = False) -> None:
    if stage in ("prep", "all"):
        prep = prepare_dataset.remote(force=force_prep)
        print("PREP RESULT:", json.dumps(prep, indent=2), flush=True)
    if stage in ("train", "all"):
        tr = train_midi_to_score.remote(max_steps=max_steps)
        print("TRAIN RESULT:", json.dumps(tr, indent=2), flush=True)
