"""Pure-stdlib phrase splitting helpers for Phrase Editor Scissors (`WRK-093` / `SPEC-085`)."""
from __future__ import annotations

from copy import deepcopy
from decimal import Decimal
import math
import re
from typing import Any, Mapping

from core.kinds import beats_per_bar

_VOWEL_GROUP_RE = re.compile(r"[aeiouyäöåAEIOUYÄÖÅ]+")


def _approx_syllables(word: str) -> int:
    """Pure-stdlib syllable estimator for clean inline-lyrics boundary splitting (`G06` clean)."""
    return max(1, len(_VOWEL_GROUP_RE.findall(word)))

_PT_SUFFIX_RE = re.compile(r"^(.*?)\s+Pt\s+(\d+)$", re.IGNORECASE)
_EPS = 1e-6


def _fmt_beat(val: float) -> str:
    """Format a beat quantity cleanly as a canonical Decimal string (matching `core/kinds.py`)."""
    q = round(float(val), 4)
    if abs(q - round(q)) < 1e-6:
        return str(int(round(q)))
    s = f"{q:.4f}".rstrip("0").rstrip(".")
    return s or "0"


def next_split_part_names(
    base_label: str,
    existing_names: set[str],
    *,
    in_place: bool,
) -> tuple[str, str]:
    """Compute collision-free sequential `(left_name, right_name)` (`Pt 1`, `Pt 2`, `Pt 3`, ...)."""
    raw = str(base_label or "Phrase").strip() or "Phrase"
    m = _PT_SUFFIX_RE.match(raw)
    if m:
        stem = m.group(1).strip() or "Phrase"
        start_n = max(1, int(m.group(2)))
    else:
        stem = raw
        start_n = 1

    def _pick(n_start: int, taken: set[str]) -> tuple[str, int]:
        n = n_start
        while True:
            cand = f"{stem} Pt {n}"
            if cand not in taken:
                return cand, n
            n += 1

    taken = set(existing_names)
    if in_place:
        if m:
            left_name, left_n = raw, start_n
        else:
            taken.discard(raw)
            left_name, left_n = _pick(1, taken)
        taken.add(left_name)
        right_name, _ = _pick(left_n + 1, taken)
        return left_name, right_name

    left_name, left_n = _pick(start_n, taken)
    taken.add(left_name)
    right_name, _ = _pick(left_n + 1, taken)
    return left_name, right_name


def _split_inline_lyrics(lyrics_text: str, left_note_count: int) -> tuple[str, str]:
    """Split inline lyrics text cleanly at the word boundary closest to `left_note_count` syllables."""
    raw = str(lyrics_text or "")
    if not raw.strip():
        return "", ""
    if left_note_count <= 0:
        return "", raw.lstrip("\n")

    left_lines: list[str] = []
    right_lines: list[str] = []
    syl_acc = 0
    in_right = False

    for line in raw.splitlines():
        if in_right:
            right_lines.append(line)
            continue
        stripped = line.strip()
        if not stripped:
            left_lines.append(line)
            continue
        if stripped.startswith("[") and stripped.endswith("]"):
            left_lines.append(line)
            continue
        words = line.split()
        l_words: list[str] = []
        r_words: list[str] = []
        for w in words:
            if in_right:
                r_words.append(w)
                continue
            w_syls = _approx_syllables(w)
            if syl_acc >= left_note_count:
                in_right = True
                r_words.append(w)
            else:
                l_words.append(w)
                syl_acc += w_syls
        if l_words:
            left_lines.append(" ".join(l_words))
        if r_words:
            right_lines.append(" ".join(r_words))

    return "\n".join(left_lines).strip(), "\n".join(right_lines).strip()


def _split_key_changes(
    key_changes: Any,
    left_bars: int,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    if not isinstance(key_changes, (list, tuple)) or not key_changes:
        return [], []
    left_kc: list[dict[str, Any]] = []
    right_kc: list[dict[str, Any]] = []
    carry_key: str | None = None
    for entry in sorted(
        (e for e in key_changes if isinstance(e, Mapping) and e.get("key")),
        key=lambda e: int(e.get("bar", 1)),
    ):
        bar_no = int(entry.get("bar", 1))
        k_val = str(entry.get("key", "")).strip()
        if not k_val:
            continue
        if bar_no <= left_bars:
            left_kc.append({"bar": bar_no, "key": k_val})
            carry_key = k_val
        else:
            right_kc.append({"bar": max(1, bar_no - left_bars), "key": k_val})
    if carry_key and not any(int(e["bar"]) == 1 for e in right_kc):
        right_kc.insert(0, {"bar": 1, "key": carry_key})
    return left_kc, right_kc


def _split_automations(
    automations: Any,
    cut_beat: float,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    if not isinstance(automations, (list, tuple)) or not automations:
        return [], []
    left_a: list[dict[str, Any]] = []
    right_a: list[dict[str, Any]] = []
    for au in automations:
        if not isinstance(au, Mapping):
            continue
        sb = float(au.get("start_beat", 0.0) or 0.0)
        dur = max(0.25, float(au.get("duration_beats", 4.0) or 4.0))
        eb = sb + dur
        if sb < cut_beat - _EPS:
            la = deepcopy(dict(au))
            if eb > cut_beat + _EPS:
                la["duration_beats"] = round(max(0.25, cut_beat - sb), 4)
            left_a.append(la)
        if eb > cut_beat + _EPS:
            ra = deepcopy(dict(au))
            if sb < cut_beat - _EPS:
                ra["start_beat"] = 0.0
                ra["duration_beats"] = round(max(0.25, eb - cut_beat), 4)
            else:
                ra["start_beat"] = round(max(0.0, sb - cut_beat), 4)
            right_a.append(ra)
    return left_a, right_a


def split_phrase_payload(
    payload: Mapping[str, Any],
    cut_beat: float,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Split a canonical `phrase` payload into `(left_payload, right_payload)` at `cut_beat`.

    Raises `ValueError` if `cut_beat` is not strictly inside `(0, total_beats)`.
    """
    ts = str(payload.get("time_sig") or "4/4")
    bpb = max(0.25, float(beats_per_bar(ts)))
    length_bars = float(Decimal(str(payload.get("length_bars", "4"))))
    total_beats = max(bpb, length_bars * bpb)
    cb = float(cut_beat)
    if not math.isfinite(cb) or cb <= _EPS or cb >= total_beats - _EPS:
        raise ValueError(
            f"Split beat {cb:g} must be strictly inside (0, {total_beats:g}) beats."
        )

    left_notes: list[dict[str, Any]] = []
    right_notes: list[dict[str, Any]] = []
    for raw_n in payload.get("notes") or ():
        nt = deepcopy(dict(raw_n))
        sb = float(Decimal(str(nt.get("start_beat", "0"))))
        dur = max(0.0625, float(Decimal(str(nt.get("dur_beats", "0.5")))))
        if sb < cb - _EPS:
            if sb + dur > cb + _EPS:
                nt["dur_beats"] = _fmt_beat(max(0.0625, cb - sb))
            left_notes.append(nt)
        else:
            nt["start_beat"] = _fmt_beat(max(0.0, sb - cb))
            right_notes.append(nt)

    left_bars = max(1, int(math.ceil((cb - _EPS) / bpb)))
    right_bars = max(1, int(math.ceil((total_beats - cb - _EPS) / bpb)))

    left_p = deepcopy(dict(payload))
    right_p = deepcopy(dict(payload))
    left_p["notes"] = left_notes
    right_p["notes"] = right_notes
    left_p["length_bars"] = str(left_bars)
    right_p["length_bars"] = str(right_bars)
    # Strip back tail from left half and front lead-in from right half cleanly
    left_p.pop("tail_out_beats", None)
    right_p.pop("lead_in_beats", None)

    lkc, rkc = _split_key_changes(payload.get("key_changes"), left_bars)
    if lkc:
        left_p["key_changes"] = lkc
    else:
        left_p.pop("key_changes", None)
    if rkc:
        right_p["key_changes"] = rkc
    else:
        right_p.pop("key_changes", None)

    la, ra = _split_automations(payload.get("automations"), cb)
    if la:
        left_p["automations"] = la
    else:
        left_p.pop("automations", None)
    if ra:
        right_p["automations"] = ra
    else:
        right_p.pop("automations", None)

    if not payload.get("lyrics_node_id") and str(payload.get("lyrics_text") or "").strip():
        l_lyr, r_lyr = _split_inline_lyrics(str(payload.get("lyrics_text") or ""), len(left_notes))
        left_p["lyrics_text"] = l_lyr
        right_p["lyrics_text"] = r_lyr

    return left_p, right_p
