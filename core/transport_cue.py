"""Pure-stdlib Peripheral-Vision End-of-Track / Loop Countdown & Beat Cue Logic (`SPEC-080` / `WRK-082`).

Zero third-party, UI, or ML imports (`G06-core-boundary`).
"""
from __future__ import annotations

from dataclasses import dataclass
import math

VALID_END_CUE_MODES: tuple[str, ...] = ("visual", "audio", "off")
DEFAULT_END_CUE_MODE: str = "visual"


@dataclass(frozen=True)
class EndCueState:
    active: bool = False
    is_loop: bool = False
    is_final_bar: bool = False
    bars_left: int = 0
    beat_in_bar: int = 0
    total_beats_in_bar: int = 4
    beats_left_in_bar: int = 0
    remaining_beats: float = 0.0
    remaining_sec: float = 0.0
    progress_frac: float = 0.0
    headline: str = ""


def normalize_end_cue_mode(raw: object) -> str:
    """Normalize persisted or CLI `end_cue_mode` value to one of `visual|audio|off`."""
    s = str(raw or "").strip().lower()
    if s in VALID_END_CUE_MODES:
        return s
    return DEFAULT_END_CUE_MODE


def next_end_cue_mode(current: str) -> str:
    """Cycle `visual -> audio -> off -> visual`."""
    cur = normalize_end_cue_mode(current)
    idx = VALID_END_CUE_MODES.index(cur)
    return VALID_END_CUE_MODES[(idx + 1) % len(VALID_END_CUE_MODES)]


def compute_end_cue_state(
    cur_beat: float,
    end_beat: float,
    *,
    bpb: float = 4.0,
    bpm: float = 120.0,
    start_beat: float = 0.0,
    warn_bars: int = 2,
    min_span_bars: int = 4,
    is_loop: bool = False,
) -> EndCueState:
    """Compute meter-aware peripheral-vision countdown state for the final `warn_bars` before `end_beat`.

    Suppresses noisy blinking on short `< min_span_bars` loops/phrases, and returns exact
    1-indexed beat positions inside the current warning bar (`1..ceil(bpb)`).
    """
    bpb_f = max(0.25, float(bpb))
    bpm_f = max(30.0, float(bpm))
    st_b = float(start_beat)
    en_b = float(end_beat)
    cb = float(cur_beat)
    wb = max(1, int(warn_bars))
    min_bars = max(1, int(min_span_bars))

    span = en_b - st_b
    if span <= 1e-4 or span < min_bars * bpb_f - 1e-4:
        return EndCueState()
    if cb < st_b - 1e-4 or cb >= en_b - 1e-6:
        return EndCueState()

    rem_b = en_b - cb
    warn_window = wb * bpb_f
    if rem_b > warn_window + 1e-6:
        return EndCueState()

    total_beats = max(1, int(math.ceil(bpb_f - 1e-6)))
    # Determine which warning bar we are in (`bars_left == 1` on final bar, `2` on penultimate bar, ...)
    bars_left = max(1, min(wb, int(math.ceil((rem_b - 1e-6) / bpb_f))))
    is_final = bars_left == 1

    # Beat elapsed inside the current warning bar (`0.0 .. bpb_f`)
    bar_end_rem = (bars_left - 1) * bpb_f
    rem_in_bar = max(0.0, rem_b - bar_end_rem)
    elapsed_in_bar = max(0.0, bpb_f - rem_in_bar)
    beat_in_bar = max(1, min(total_beats, int(math.floor(elapsed_in_bar + 1e-6)) + 1))
    beats_left_in_bar = max(1, total_beats - beat_in_bar + 1)

    rem_sec = rem_b * (60.0 / bpm_f)
    prog = max(0.0, min(1.0, 1.0 - (rem_b / max(1e-6, warn_window))))

    if is_loop:
        headline = "LOOP FINAL" if is_final else f"LOOP IN {bars_left} BARS"
    else:
        headline = "FINAL BAR" if is_final else f"END IN {bars_left} BARS"

    return EndCueState(
        active=True,
        is_loop=bool(is_loop),
        is_final_bar=is_final,
        bars_left=bars_left,
        beat_in_bar=beat_in_bar,
        total_beats_in_bar=total_beats,
        beats_left_in_bar=beats_left_in_bar,
        remaining_beats=round(rem_b, 4),
        remaining_sec=round(rem_sec, 3),
        progress_frac=round(prog, 4),
        headline=headline,
    )
