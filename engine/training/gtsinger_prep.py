"""Cross-lingual GTSinger 48 kHz human-singing preparation & shared score features (`engine/training/gtsinger_prep.py`).

Implements Spec 010 (`WRK-006` v2):
  - Strictly excludes `Paired_Speech_Group` and `Pharyngeal` clips (`NEG-01`).
  - Maps shared studio singing phonemes from English (ARPAbet), Italian, Spanish, and German
    into the exact 55-token `FINNISH_IPA_VOCAB` without expanding the vocabulary.
  - Marks foreign/non-Finnish phonemes (`TH, DH, SH, R, AH, IH, ...`, German `r/ä/ch/sch`) as
    `<unk>` with `loss_valid=False` (`POS-01`), so the acoustic CFM loss never pollutes Finnish
    articulation while still learning real human studio singing resonance, vibrato, and `<br>` breath.
  - Provides `build_score_frame_features(...)` shared identically between training (GTSinger +
    Finnish Stage 5 singing) and local Super Studio inference (`FlowF0ExpressionPredictor`).
"""
from __future__ import annotations

import math
import re
from typing import Any, Mapping, Sequence

import numpy as np

from engine.svs_planner import SVS_HOP_SEC, midi_to_hz
from engine.training.alignment import (
    FINNISH_IPA_VOCAB,
    PAD_TOKEN,
    SIL_TOKEN,
    SP_TOKEN,
)

# Alias used for foreign/unmapped phonemes (`loss_valid=False`, zeroed out by acoustic `loss_mask`).
MASKED_FOREIGN_TOKEN = PAD_TOKEN
BREATH_TOKEN = SP_TOKEN

# ---------------------------------------------------------------------------
# 1. Corpus Hygiene Filter (NEG-01)
# ---------------------------------------------------------------------------

SUPPORTED_GTSINGER_LANGS = ("English", "German", "Italian", "Spanish")


def classify_gtsinger_clip(
    rel_path: str,
    meta: Sequence[Mapping[str, Any]] | None = None,
    *,
    allow_pharyngeal: bool = False,
) -> tuple[bool, str, str]:
    """Return `(accepted, reason_or_lang, singing_method)` for a GTSinger clip path + JSON metadata."""
    norm = rel_path.replace("\\", "/")
    low = norm.lower()
    if "paired_speech" in low:
        return False, "paired_speech", ""
    if "pharyngeal" in low and not allow_pharyngeal:
        return False, "pharyngeal", ""

    lang = ""
    for candidate in SUPPORTED_GTSINGER_LANGS:
        if f"/{candidate.lower()}/" in f"/{low}" or low.startswith(f"{candidate.lower()}/"):
            lang = candidate
            break
    if not lang:
        return False, "unsupported_lang", ""

    singing_method = "pop"
    if meta:
        for item in meta:
            sm = str(item.get("singing_method", "")).strip().lower()
            if sm:
                singing_method = sm
                break
    return True, lang, singing_method


# ---------------------------------------------------------------------------
# 2. Zero-Pollution Cross-Lingual Phoneme Mapping (POS-01, POS-02)
# ---------------------------------------------------------------------------

# English ARPAbet (stress digits stripped) -> faithful Finnish IPA equivalents only.
_ARPABET_TO_FI_IPA: dict[str, str] = {
    "<AP>": BREATH_TOKEN,
    "<SP>": SIL_TOKEN,
    "SP": SIL_TOKEN,
    "SIL": SIL_TOKEN,
    "AP": BREATH_TOKEN,
    # Pure shared vowels
    "AA": "ɑ",
    "AE": "æ",
    "EH": "e",
    "IY": "i",
    "OW": "o",
    "UW": "u",
    # Pure shared consonants
    "P": "p",
    "T": "t",
    "K": "k",
    "B": "b",
    "D": "d",
    "G": "ɡ",
    "F": "f",
    "V": "ʋ",
    "S": "s",
    "SH": "ʃ",
    "ZH": "ʒ",
    "H": "h",
    "HH": "h",
    "M": "m",
    "N": "n",
    "NG": "ŋ",
    "L": "l",
    "Y": "j",
}

_ARPABET_STRESS_RE = re.compile(r"[012]$")


def map_english_arpabet_to_finnish_ipa(ph: str) -> tuple[str, bool]:
    """Map an English ARPAbet phoneme to `(finnish_ipa, loss_valid)`.

    Foreign English phones (e.g. `DH`, `TH`, `SH`, `R`, `ER`, `AH`, `IH`) map to `<unk>`
    with `loss_valid=False` so they never pollute Finnish vowel/consonant acoustics (`POS-01`).
    """
    raw = str(ph).strip()
    if not raw:
        return SIL_TOKEN, True
    if raw in _ARPABET_TO_FI_IPA:
        return _ARPABET_TO_FI_IPA[raw], True
    upper = _ARPABET_STRESS_RE.sub("", raw.upper())
    if upper in _ARPABET_TO_FI_IPA:
        return _ARPABET_TO_FI_IPA[upper], True
    return MASKED_FOREIGN_TOKEN, False


def extract_gtsinger_english_phonemes(
    meta: Sequence[Mapping[str, Any]],
    duration_sec: float,
) -> list[dict[str, Any]]:
    """Extract contiguous phoneme timeline with `loss_valid` from GTSinger English JSON `ph`/`ph_start`/`ph_end`."""
    raw_spans: list[dict[str, Any]] = []
    for entry in meta:
        phs = entry.get("ph") or []
        starts = entry.get("ph_start") or []
        ends = entry.get("ph_end") or []
        n = min(len(phs), len(starts), len(ends))
        for i in range(n):
            s0 = max(0.0, float(starts[i]))
            s1 = min(float(duration_sec), float(ends[i]))
            if s1 <= s0 + 1e-4:
                continue
            ipa, valid = map_english_arpabet_to_finnish_ipa(str(phs[i]))
            raw_spans.append({"ipa": ipa, "start_sec": s0, "end_sec": s1, "loss_valid": bool(valid)})
    return _finalize_contiguous_spans(raw_spans, duration_sec)


# Transparent Latin-script mappings for Italian, Spanish, German (MMS_FA char spans -> Finnish IPA)
_IT_ES_CHAR_TO_IPA: dict[str, str] = {
    "a": "ɑ",
    "à": "ɑ",
    "á": "ɑ",
    "e": "e",
    "è": "e",
    "é": "e",
    "i": "i",
    "ì": "i",
    "í": "i",
    "o": "o",
    "ò": "o",
    "ó": "o",
    "u": "u",
    "ù": "u",
    "ú": "u",
    "p": "p",
    "t": "t",
    "k": "k",
    "b": "b",
    "d": "d",
    "m": "m",
    "n": "n",
    "l": "l",
    "r": "r",
    "s": "s",
    "f": "f",
    "v": "ʋ",
}

_IT_GEMINATES: dict[str, str] = {
    "p": "pː",
    "t": "tː",
    "k": "kː",
    "m": "mː",
    "n": "nː",
    "l": "lː",
    "r": "rː",
    "s": "sː",
}

_DE_CHAR_TO_IPA: dict[str, str] = {
    "a": "ɑ",
    "e": "e",
    "i": "i",
    "o": "o",
    "u": "u",
    "ö": "ø",
    "ü": "y",
    "p": "p",
    "t": "t",
    "k": "k",
    "b": "b",
    "d": "d",
    "g": "ɡ",
    "m": "m",
    "n": "n",
    "l": "l",
    "s": "s",
    "f": "f",
    "h": "h",
    "j": "j",
    "w": "ʋ",
    # Note: German r (uvular), ä, c, ch, sch, z, v are intentionally omitted -> <unk> (loss_valid=False)
}


def map_latin_char_spans_to_finnish_ipa(
    char_spans: Sequence[Mapping[str, Any]],
    lang: str,
    duration_sec: float,
) -> list[dict[str, Any]]:
    """Map aligned character spans (`char`, `start_sec`, `end_sec`) for Italian/Spanish/German to Finnish IPA (`POS-02`)."""
    table = _DE_CHAR_TO_IPA if lang == "German" else _IT_ES_CHAR_TO_IPA
    allow_it_gem = lang == "Italian"

    raw_spans: list[dict[str, Any]] = []
    i = 0
    n = len(char_spans)
    while i < n:
        sp = char_spans[i]
        ch = str(sp.get("char", "")).lower().strip()
        s0 = max(0.0, float(sp["start_sec"]))
        s1 = min(float(duration_sec), float(sp["end_sec"]))
        if s1 <= s0 + 1e-4:
            i += 1
            continue
        if not ch or ch in ("<sil>", "<sp>", " "):
            raw_spans.append({"ipa": SIL_TOKEN, "start_sec": s0, "end_sec": s1, "loss_valid": True})
            i += 1
            continue
        if ch in ("<br>", "<ap>"):
            raw_spans.append({"ipa": BREATH_TOKEN, "start_sec": s0, "end_sec": s1, "loss_valid": True})
            i += 1
            continue

        # German digraphs (ch, sch, ei, eu, ie) -> mask ambiguous clusters safely
        if lang == "German" and i + 1 < n:
            nxt = str(char_spans[i + 1].get("char", "")).lower().strip()
            gap = float(char_spans[i + 1]["start_sec"]) - s1
            if gap < 0.08 and ch == "c" and nxt == "h":
                raw_spans.append({"ipa": MASKED_FOREIGN_TOKEN, "start_sec": s0, "end_sec": min(float(duration_sec), float(char_spans[i + 1]["end_sec"])), "loss_valid": False})
                i += 2
                continue
            if gap < 0.08 and ch == "s" and nxt == "c" and i + 2 < n and str(char_spans[i + 2].get("char", "")).lower().strip() == "h":
                raw_spans.append({"ipa": "ʃ", "start_sec": s0, "end_sec": min(float(duration_sec), float(char_spans[i + 2]["end_sec"])), "loss_valid": True})
                i += 3
                continue

        # Italian true geminates (e.g. "bella" -> lː, POS-02)
        if allow_it_gem and ch in _IT_GEMINATES and i + 1 < n:
            nxt_sp = char_spans[i + 1]
            nxt_ch = str(nxt_sp.get("char", "")).lower().strip()
            gap = float(nxt_sp["start_sec"]) - s1
            if nxt_ch == ch and gap < 0.08:
                gem_end = min(float(duration_sec), float(nxt_sp["end_sec"]))
                raw_spans.append({"ipa": _IT_GEMINATES[ch], "start_sec": s0, "end_sec": gem_end, "loss_valid": True})
                i += 2
                continue

        # Italian/Spanish 'g' before a/o/u is hard /ɡ/, before e/i is affricate/fricative -> <unk>
        if lang in ("Italian", "Spanish") and ch == "g":
            nxt_ch = str(char_spans[i + 1].get("char", "")).lower().strip() if i + 1 < n else ""
            if nxt_ch in ("e", "i", "è", "é", "ì", "í"):
                raw_spans.append({"ipa": MASKED_FOREIGN_TOKEN, "start_sec": s0, "end_sec": s1, "loss_valid": False})
            else:
                raw_spans.append({"ipa": "ɡ", "start_sec": s0, "end_sec": s1, "loss_valid": True})
            i += 1
            continue

        if ch in table:
            raw_spans.append({"ipa": table[ch], "start_sec": s0, "end_sec": s1, "loss_valid": True})
        else:
            raw_spans.append({"ipa": MASKED_FOREIGN_TOKEN, "start_sec": s0, "end_sec": s1, "loss_valid": False})
        i += 1

    return _finalize_contiguous_spans(raw_spans, duration_sec)


def _finalize_contiguous_spans(raw_spans: list[dict[str, Any]], duration_sec: float) -> list[dict[str, Any]]:
    """Fill gaps with `<sil>` so spans tile `[0.0, duration_sec]` contiguously without overlap."""
    dur = max(1e-3, float(duration_sec))
    if not raw_spans:
        return [{"ipa": SIL_TOKEN, "start_sec": 0.0, "end_sec": dur, "loss_valid": True}]

    raw_spans.sort(key=lambda s: (float(s["start_sec"]), float(s["end_sec"])))
    out: list[dict[str, Any]] = []
    cursor = 0.0
    for sp in raw_spans:
        s0 = max(cursor, float(sp["start_sec"]))
        s1 = min(dur, float(sp["end_sec"]))
        if s1 <= s0 + 1e-4:
            continue
        if s0 > cursor + 0.025:
            out.append({"ipa": SIL_TOKEN, "start_sec": cursor, "end_sec": s0, "loss_valid": True})
        elif out:
            out[-1]["end_sec"] = s0
        else:
            s0 = 0.0
        ipa = str(sp["ipa"])
        if ipa not in FINNISH_IPA_VOCAB:
            ipa = MASKED_FOREIGN_TOKEN
            valid = False
        else:
            valid = bool(sp.get("loss_valid", ipa != MASKED_FOREIGN_TOKEN))
        out.append({"ipa": ipa, "start_sec": s0, "end_sec": s1, "loss_valid": valid})
        cursor = s1

    if cursor < dur - 1e-4:
        out.append({"ipa": SIL_TOKEN, "start_sec": cursor, "end_sec": dur, "loss_valid": True})
    elif out:
        out[-1]["end_sec"] = dur
    return out


def rasterize_loss_mask(
    phonemes: Sequence[Mapping[str, Any]],
    n_frames: int,
    hop_sec: float = SVS_HOP_SEC,
) -> np.ndarray:
    """Rasterize boolean `loss_valid` `[T]` (float32 0/1) aligned to frame centers."""
    mask = np.ones(n_frames, dtype=np.float32)
    if not phonemes:
        return mask
    span_idx = 0
    n_spans = len(phonemes)
    for t in range(n_frames):
        center_sec = (t + 0.5) * float(hop_sec)
        while span_idx + 1 < n_spans and center_sec >= float(phonemes[span_idx]["end_sec"]):
            span_idx += 1
        sp = phonemes[span_idx]
        valid = bool(sp.get("loss_valid", str(sp.get("ipa", "")) != MASKED_FOREIGN_TOKEN))
        mask[t] = 1.0 if valid else 0.0
    return mask


# ---------------------------------------------------------------------------
# 3. Shared Score-MIDI Feature Builder (Training & Inference Identical!)
# ---------------------------------------------------------------------------


def extract_gtsinger_note_events(meta: Sequence[Mapping[str, Any]]) -> list[dict[str, float]]:
    """Extract sorted pitched MIDI note events `[{pitch, start_sec, end_sec}]` from GTSinger JSON."""
    events: list[dict[str, float]] = []
    for entry in meta:
        notes = entry.get("note") or []
        starts = entry.get("note_start") or []
        ends = entry.get("note_end") or []
        n = min(len(notes), len(starts), len(ends))
        for i in range(n):
            p = int(round(float(notes[i])))
            s0 = float(starts[i])
            s1 = float(ends[i])
            if p >= 24 and s1 > s0 + 0.015:
                events.append({"pitch": float(p), "start_sec": s0, "end_sec": s1})
    events.sort(key=lambda e: (e["start_sec"], e["end_sec"]))
    return events


def extract_note_events_from_f0(
    f0_hz: np.ndarray,
    hop_sec: float = SVS_HOP_SEC,
    min_note_frames: int = 5,
) -> list[dict[str, float]]:
    """Quantize a singing clip's continuous F0 into clean score-level MIDI note events (fallback when score JSON absent)."""
    f0 = np.asarray(f0_hz, dtype=np.float32).reshape(-1)
    T = len(f0)
    if T == 0:
        return []
    midi = np.zeros(T, dtype=np.int32)
    voiced = f0 > 40.0
    if np.any(voiced):
        midi[voiced] = np.round(69.0 + 12.0 * np.log2(np.maximum(f0[voiced], 1e-3) / 440.0)).astype(np.int32)

    # 5-frame median filter on voiced MIDI to remove vibrato oscillations from score notes
    smooth = midi.copy()
    for t in range(T):
        if midi[t] == 0:
            continue
        lo, hi = max(0, t - 4), min(T, t + 5)
        win = midi[lo:hi]
        nz = win[win > 0]
        if len(nz) > 0:
            smooth[t] = int(np.median(nz))

    events: list[dict[str, float]] = []
    t = 0
    while t < T:
        p = int(smooth[t])
        if p < 24:
            t += 1
            continue
        t_end = t + 1
        while t_end < T and int(smooth[t_end]) == p:
            t_end += 1
        if t_end - t >= min_note_frames:
            events.append(
                {
                    "pitch": float(p),
                    "start_sec": float(t) * hop_sec,
                    "end_sec": float(t_end) * hop_sec,
                }
            )
        t = t_end
    return events


SCORE_COND_DIM = 9


def build_score_frame_features(
    note_events: Sequence[Mapping[str, Any]],
    n_frames: int,
    *,
    hop_sec: float = SVS_HOP_SEC,
    bpm: float = 120.0,
) -> tuple[np.ndarray, np.ndarray]:
    """Build exact 9-dim frame-level score conditioning `[T, 9]` and `score_midi_hz[T]`.

    Channels (`SCORE_COND_DIM = 9`):
      0: `score_midi_norm` = `(pitch - 60) / 12` (0 when rest)
      1: `note_pos_frac`   = `[0, 1]` linear progress within active note
      2: `note_dur_norm`   = `clip(dur_sec, 0, 2.5) / 2.5`
      3: `onset_prox`      = `tanh(time_since_onset_sec / 0.25)`
      4: `offset_prox`     = `tanh(time_to_offset_sec / 0.25)`
      5: `prev_midi_delta` = `clip((pitch - prev_pitch) / 12, -1, 1)`
      6: `next_midi_delta` = `clip((next_pitch - pitch) / 12, -1, 1)`
      7: `is_note_active`  = `1.0` inside note, `0.0` outside
      8: `phrase_pos_frac` = `[0, 1]` progress across whole phrase

    Works identically for GTSinger JSON notes, Finnish Stage 5 notes, and Super Studio MIDI phrases.
    """
    sec_per_beat = 60.0 / max(30.0, float(bpm))
    norm_notes: list[tuple[float, float, float]] = []
    for ev in note_events:
        pitch = float(ev["pitch"])
        if pitch < 24.0:
            continue
        if "start_sec" in ev and "end_sec" in ev:
            s0, s1 = float(ev["start_sec"]), float(ev["end_sec"])
        else:
            sb = float(ev.get("start_beat", 0.0))
            db = float(ev.get("dur_beats", 1.0))
            s0 = sb * sec_per_beat
            s1 = (sb + db) * sec_per_beat
        if s1 > s0 + 1e-4:
            norm_notes.append((s0, s1, pitch))
    norm_notes.sort(key=lambda x: (x[0], x[1]))

    cond = np.zeros((n_frames, SCORE_COND_DIM), dtype=np.float32)
    score_hz = np.zeros((n_frames,), dtype=np.float32)
    denom_t = float(max(1, n_frames - 1))
    cond[:, 8] = np.arange(n_frames, dtype=np.float32) / denom_t

    n_ev = len(norm_notes)
    for i, (s0, s1, pitch) in enumerate(norm_notes):
        dur = max(1e-3, s1 - s0)
        prev_p = norm_notes[i - 1][2] if i > 0 else pitch
        next_p = norm_notes[i + 1][2] if i + 1 < n_ev else pitch
        prev_delta = max(-1.0, min(1.0, (pitch - prev_p) / 12.0))
        next_delta = max(-1.0, min(1.0, (next_p - pitch) / 12.0))
        p_norm = (pitch - 60.0) / 12.0
        d_norm = min(2.5, dur) / 2.5
        hz = float(midi_to_hz(pitch))

        f0 = max(0, int(math.floor(s0 / hop_sec)))
        f1 = min(n_frames, int(math.ceil(s1 / hop_sec)))
        for t in range(f0, f1):
            center = (t + 0.5) * hop_sec
            if center < s0 or center > s1:
                continue
            dt_on = max(0.0, center - s0)
            dt_off = max(0.0, s1 - center)
            cond[t, 0] = p_norm
            cond[t, 1] = min(1.0, dt_on / dur)
            cond[t, 2] = d_norm
            cond[t, 3] = math.tanh(dt_on / 0.25)
            cond[t, 4] = math.tanh(dt_off / 0.25)
            cond[t, 5] = prev_delta
            cond[t, 6] = next_delta
            cond[t, 7] = 1.0
            score_hz[t] = hz

    return cond, score_hz
