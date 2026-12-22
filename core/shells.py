"""Pure-Python Composable Note Shells ("Nuottikuoret") Schema, Stacking & Evaluator (`SPEC-026`).

Zero third-party, UI, or ML imports (`G06-core-boundary`).
"""
from __future__ import annotations

from decimal import Decimal
import math
from typing import Any, Mapping, Sequence

from .errors import PayloadValidationError
from .hashing import canonical_decimal_str

# Deterministic canonical ordering of shell groups (stackable across groups, mutually exclusive within a group)
NOTE_SHELL_GROUP_ORDER: tuple[str, ...] = (
    "pitch",
    "grace",
    "fall",
    "vibrato",
    "mod",
    "level",
    "dynamics",
    "sustain",
)
_GROUP_RANK: dict[str, int] = {g: i for i, g in enumerate(NOTE_SHELL_GROUP_ORDER)}

VALID_SLIDE_CURVES: tuple[str, ...] = ("smooth", "linear", "exp")

NOTE_SHELL_SPECS: dict[str, dict[str, Any]] = {
    "slide": {
        "group": "pitch",
        "label": "Slide",
        "badge": "↗",
        "color_hex": 0x38BDF8,
        "defaults": {
            "in_st": -2.0,
            "in_beats": 0.25,
            "out_st": 0.0,
            "out_beats": 0.25,
            "curve": "smooth",
        },
        "bounds": {
            "in_st": (-24.0, 24.0),
            "in_beats": (0.0, 8.0),
            "out_st": (-24.0, 24.0),
            "out_beats": (0.0, 8.0),
        },
    },
    "vibrato": {
        "group": "vibrato",
        "label": "Vibrato",
        "badge": "∿",
        "color_hex": 0xA855F7,
        "defaults": {
            "depth_cents": 38.0,
            "rate_hz": 5.8,
            "delay_frac": 0.2,
        },
        "bounds": {
            "depth_cents": (5.0, 150.0),
            "rate_hz": (2.0, 12.0),
            "delay_frac": (0.0, 0.7),
        },
    },
    "tremolo": {
        "group": "mod",
        "label": "Tremolo",
        "badge": "≡",
        "color_hex": 0xF59E0B,
        "defaults": {
            "rate_hz": 10.0,
            "depth": 0.55,
        },
        "bounds": {
            "rate_hz": (3.0, 20.0),
            "depth": (0.05, 0.95),
        },
    },
    "volume": {
        "group": "level",
        "label": "Volume",
        "badge": "♪",
        "color_hex": 0x22C55E,
        "defaults": {
            "gain_db": 3.0,
        },
        "bounds": {
            "gain_db": (-18.0, 12.0),
        },
    },
    "swell": {
        "group": "dynamics",
        "label": "Swell",
        "badge": "◊",
        "color_hex": 0x14B8A6,
        "defaults": {
            "peak_pos": 0.65,
            "min_gain": 0.25,
        },
        "bounds": {
            "peak_pos": (0.15, 0.9),
            "min_gain": (0.05, 0.9),
        },
    },
    "accent": {
        "group": "dynamics",
        "label": "Accent",
        "badge": ">",
        "color_hex": 0xEF4444,
        "defaults": {
            "boost": 1.35,
            "decay_frac": 0.35,
        },
        "bounds": {
            "boost": (1.05, 1.8),
            "decay_frac": (0.1, 0.8),
        },
    },
    "staccato": {
        "group": "dynamics",
        "label": "Staccato",
        "badge": "·",
        "color_hex": 0xEC4899,
        "defaults": {
            "gate": 0.45,
        },
        "bounds": {
            "gate": (0.15, 0.85),
        },
    },
    "grace": {
        "group": "grace",
        "label": "Grace",
        "badge": "♩",
        "color_hex": 0xFBBF24,
        "defaults": {
            "in_st": -1.0,
            "in_beats": 0.08,
        },
        "bounds": {
            "in_st": (-12.0, 12.0),
            "in_beats": (0.02, 0.35),
        },
    },
    "fall": {
        "group": "fall",
        "label": "Fall",
        "badge": "↘",
        "color_hex": 0xFB923C,
        "defaults": {
            "out_st": -4.0,
            "out_beats": 0.35,
        },
        "bounds": {
            "out_st": (-12.0, 12.0),
            "out_beats": (0.08, 2.0),
        },
    },
    "sustain": {
        "group": "sustain",
        "label": "Sustain",
        "badge": "Ped",
        "color_hex": 0x34D399,
        "defaults": {
            "extra_beats": 1.5,
        },
        "bounds": {
            "extra_beats": (0.25, 8.0),
        },
    },
}

VALID_NOTE_SHELL_TYPES: tuple[str, ...] = tuple(NOTE_SHELL_SPECS.keys())


def shell_group(shell_type: str) -> str:
    st = str(shell_type or "").strip().lower()
    if st not in NOTE_SHELL_SPECS:
        raise PayloadValidationError(
            f"Unknown note shell type {shell_type!r} (valid: {', '.join(VALID_NOTE_SHELL_TYPES)})"
        )
    return str(NOTE_SHELL_SPECS[st]["group"])


def default_note_shell(shell_type: str, **overrides: Any) -> dict[str, Any]:
    """Build a normalized default shell dict for `shell_type` with optional parameter overrides."""
    st = str(shell_type or "").strip().lower()
    if st not in NOTE_SHELL_SPECS:
        raise PayloadValidationError(
            f"Unknown note shell type {shell_type!r} (valid: {', '.join(VALID_NOTE_SHELL_TYPES)})"
        )
    raw = {"type": st, **NOTE_SHELL_SPECS[st]["defaults"]}
    for k, v in overrides.items():
        if v is not None:
            raw[k] = v
    return normalize_note_shell(raw)


def normalize_note_shell(raw: Any, *, field_name: str = "shell") -> dict[str, Any]:
    """Validate and canonicalize a single note shell dict."""
    if not isinstance(raw, Mapping):
        raise PayloadValidationError(f"`{field_name}` must be a dict")
    st = str(raw.get("type", "")).strip().lower()
    if st not in NOTE_SHELL_SPECS:
        raise PayloadValidationError(
            f"`{field_name}.type` must be one of {VALID_NOTE_SHELL_TYPES}, got {raw.get('type')!r}"
        )
    spec = NOTE_SHELL_SPECS[st]
    defaults = spec["defaults"]
    bounds = spec["bounds"]
    out: dict[str, Any] = {"type": st}
    for key, def_val in defaults.items():
        val = raw.get(key, def_val)
        if key == "curve":
            c_str = str(val or def_val).strip().lower()
            if c_str not in VALID_SLIDE_CURVES:
                raise PayloadValidationError(
                    f"`{field_name}.curve` must be one of {VALID_SLIDE_CURVES}, got {val!r}"
                )
            out["curve"] = c_str
        else:
            if isinstance(val, bool):
                raise PayloadValidationError(f"`{field_name}.{key}` must be numeric, got bool")
            try:
                fval = float(Decimal(str(val)))
            except Exception as exc:
                raise PayloadValidationError(f"`{field_name}.{key}` must be numeric, got {val!r}") from exc
            if not math.isfinite(fval):
                raise PayloadValidationError(f"`{field_name}.{key}` must be finite, got {val!r}")
            lo, hi = bounds[key]
            if fval < lo - 1e-6 or fval > hi + 1e-6:
                raise PayloadValidationError(
                    f"`{field_name}.{key}` must be in [{lo}, {hi}], got {fval}"
                )
            fval = max(lo, min(hi, fval))
            out[key] = float(Decimal(canonical_decimal_str(round(fval, 4))))
    return out


def normalize_note_shells(raw_shells: Any, *, field_name: str = "note.shells") -> list[dict[str, Any]]:
    """Validate, reject same-group duplicates, and canonically order a note's `shells` list."""
    if raw_shells is None:
        return []
    if not isinstance(raw_shells, list):
        raise PayloadValidationError(f"`{field_name}` must be a list")
    out: list[dict[str, Any]] = []
    seen_groups: dict[str, str] = {}
    for idx, item in enumerate(raw_shells):
        norm = normalize_note_shell(item, field_name=f"{field_name}[{idx}]")
        grp = shell_group(norm["type"])
        if grp in seen_groups:
            raise PayloadValidationError(
                f"`{field_name}` cannot stack two shells in the same `{grp}` group "
                f"(`{seen_groups[grp]}` and `{norm['type']}`)"
            )
        seen_groups[grp] = norm["type"]
        out.append(norm)
    out.sort(key=lambda s: _GROUP_RANK.get(shell_group(s["type"]), 99))
    return out


def find_note_shell(shells: Sequence[Mapping[str, Any]] | None, shell_type: str) -> dict[str, Any] | None:
    """Return a copy of the shell matching `shell_type`, or `None` if not worn."""
    if not shells:
        return None
    st = str(shell_type or "").strip().lower()
    for s in shells:
        if str(s.get("type", "")).strip().lower() == st:
            return dict(s)
    return None


def apply_note_shell(
    shells: Sequence[Mapping[str, Any]] | None,
    shell_type: str,
    **overrides: Any,
) -> list[dict[str, Any]]:
    """Wear or update `shell_type`, replacing any existing shell in the same exclusivity group."""
    st = str(shell_type or "").strip().lower()
    grp = shell_group(st)
    existing_same = find_note_shell(shells, st)
    merged_overrides: dict[str, Any] = {}
    if existing_same is not None:
        for k, v in existing_same.items():
            if k != "type":
                merged_overrides[k] = v
    for k, v in overrides.items():
        if v is not None:
            merged_overrides[k] = v
    new_sh = default_note_shell(st, **merged_overrides)
    kept = [
        normalize_note_shell(s)
        for s in (shells or ())
        if shell_group(str(s.get("type", ""))) != grp
    ]
    kept.append(new_sh)
    return normalize_note_shells(kept)


def toggle_note_shell(
    shells: Sequence[Mapping[str, Any]] | None,
    shell_type: str,
    **overrides: Any,
) -> list[dict[str, Any]]:
    """Toggle `shell_type` off if already worn (with no param overrides), else wear/replace its group."""
    st = str(shell_type or "").strip().lower()
    _ = shell_group(st)
    if find_note_shell(shells, st) is not None and not any(v is not None for v in overrides.values()):
        return remove_note_shell(shells, st)
    return apply_note_shell(shells, st, **overrides)


def remove_note_shell(shells: Sequence[Mapping[str, Any]] | None, shell_type: str) -> list[dict[str, Any]]:
    """Remove `shell_type` from a note's shells list if present."""
    st = str(shell_type or "").strip().lower()
    kept = [
        normalize_note_shell(s)
        for s in (shells or ())
        if str(s.get("type", "")).strip().lower() != st
    ]
    return normalize_note_shells(kept)


def note_shell_badges(shells: Sequence[Mapping[str, Any]] | None) -> str:
    """Compact visual badge string (e.g. '↗∿◊') for a note's worn shells."""
    if not shells:
        return ""
    parts: list[str] = []
    for s in shells:
        st = str(s.get("type", "")).strip().lower()
        spec = NOTE_SHELL_SPECS.get(st)
        if spec is not None:
            parts.append(str(spec["badge"]))
    return "".join(parts)


# ---------------------------------------------------------------------------
# Pure-Python Note Shell Evaluator (`SH-2`)
# ---------------------------------------------------------------------------


def _shape_curve(u: float, curve: str) -> float:
    """Map linear progress `u` in `[0, 1]` through `smooth` (cosine), `linear`, or `exp` shaping."""
    u = max(0.0, min(1.0, float(u)))
    if curve == "linear":
        return u
    if curve == "exp":
        return u * u
    # default: smooth S-curve (half-cosine)
    return 0.5 * (1.0 - math.cos(math.pi * u))


def effective_note_duration(
    shells: Sequence[Mapping[str, Any]] | None,
    note_dur_sec: float,
    *,
    sec_per_beat: float = 0.5,
) -> float:
    """Return effective sounding duration after any `staccato` gate or `sustain` pedal overhang."""
    dur = max(0.02, float(note_dur_sec))
    stac = find_note_shell(shells, "staccato")
    if stac is not None:
        gate = max(0.15, min(0.85, float(stac.get("gate", 0.45))))
        return max(0.025, dur * gate)
    sust = find_note_shell(shells, "sustain")
    if sust is not None:
        extra_b = max(0.25, min(8.0, float(sust.get("extra_beats", 1.5))))
        return dur + extra_b * max(0.05, float(sec_per_beat))
    return dur


def slide_pitch_offset_st(
    slide: Mapping[str, Any],
    t_local: float,
    note_dur: float,
    *,
    sec_per_beat: float = 0.5,
) -> float:
    """Evaluate a `slide` shell's pitch offset in semitones at `t_local` inside `[0, note_dur]`."""
    dur = max(1e-4, float(note_dur))
    t = max(0.0, min(dur, float(t_local)))
    in_st = float(slide.get("in_st", 0.0))
    out_st = float(slide.get("out_st", 0.0))
    in_sec = max(0.0, float(slide.get("in_beats", 0.25)) * float(sec_per_beat)) if abs(in_st) > 1e-5 else 0.0
    out_sec = max(0.0, float(slide.get("out_beats", 0.25)) * float(sec_per_beat)) if abs(out_st) > 1e-5 else 0.0
    curve = str(slide.get("curve", "smooth")).lower()

    # Proportionally scale if lead-in + tail-out overlap inside a short note
    if in_sec + out_sec > dur and (in_sec + out_sec) > 1e-6:
        scale = dur / (in_sec + out_sec)
        in_sec *= scale
        out_sec *= scale

    offset = 0.0
    if in_sec > 1e-5 and t < in_sec:
        u = t / in_sec  # 0 -> 1 as note enters target pitch
        offset += in_st * (1.0 - _shape_curve(u, curve))
    if out_sec > 1e-5 and t > (dur - out_sec):
        u = (t - (dur - out_sec)) / out_sec  # 0 -> 1 as note leaves target pitch
        offset += out_st * _shape_curve(u, curve)
    return offset


def evaluate_note_shells(
    shells: Sequence[Mapping[str, Any]] | None,
    t_local: float,
    note_dur: float,
    *,
    sec_per_beat: float = 0.5,
) -> tuple[float, float, float, float]:
    """Evaluate all worn shells at `t_local` inside `[0, note_dur]`.

    Returns `(pitch_offset_st, amp_mult, brightness_mult, onset_boost)`.
    """
    if not shells:
        return 0.0, 1.0, 1.0, 0.0

    eff_dur = effective_note_duration(shells, note_dur, sec_per_beat=sec_per_beat)
    t = max(0.0, min(eff_dur, float(t_local)))
    rel = t / max(1e-4, eff_dur)

    pitch_st = 0.0
    amp_mult = 1.0
    bright_mult = 1.0
    onset_boost = 0.0

    for sh in shells:
        st = str(sh.get("type", "")).strip().lower()
        if st == "slide":
            pitch_st += slide_pitch_offset_st(sh, t, eff_dur, sec_per_beat=sec_per_beat)
        elif st == "grace":
            in_sec = max(0.015, float(sh.get("in_beats", 0.08)) * float(sec_per_beat))
            if t < in_sec:
                pitch_st += float(sh.get("in_st", -1.0)) * (1.0 - _shape_curve(t / in_sec, "exp"))
        elif st == "fall":
            out_sec = max(0.03, min(eff_dur * 0.85, float(sh.get("out_beats", 0.35)) * float(sec_per_beat)))
            if t > (eff_dur - out_sec):
                u = (t - (eff_dur - out_sec)) / max(1e-4, out_sec)
                pitch_st += float(sh.get("out_st", -4.0)) * _shape_curve(u, "exp")
                amp_mult *= max(0.25, 1.0 - 0.55 * u)
        elif st == "vibrato":
            depth_c = float(sh.get("depth_cents", 38.0))
            rate_hz = float(sh.get("rate_hz", 5.8))
            delay_f = float(sh.get("delay_frac", 0.2))
            if rel > delay_f:
                ramp = min(1.0, (rel - delay_f) / max(0.08, 0.25 * (1.0 - delay_f)))
                tail_taper = min(1.0, max(0.0, (1.0 - rel) / 0.08))
                pitch_st += (depth_c / 100.0) * ramp * tail_taper * math.sin(2.0 * math.pi * rate_hz * t)
        elif st == "tremolo":
            rate_hz = float(sh.get("rate_hz", 10.0))
            depth = float(sh.get("depth", 0.55))
            # Smooth unipolar cosine shimmer in [1 - depth, 1.0]
            lfo = 0.5 * (1.0 + math.cos(2.0 * math.pi * rate_hz * t))
            trem_g = (1.0 - depth) + depth * lfo
            amp_mult *= trem_g
            bright_mult *= 0.75 + 0.25 * trem_g
        elif st == "volume":
            gdb = float(sh.get("gain_db", 0.0))
            lin = 10.0 ** (gdb / 20.0)
            amp_mult *= lin
            bright_mult *= max(0.65, min(1.35, 1.0 + gdb * 0.02))
        elif st == "swell":
            peak_p = max(0.1, min(0.95, float(sh.get("peak_pos", 0.65))))
            min_g = max(0.05, min(0.95, float(sh.get("min_gain", 0.25))))
            if rel <= peak_p:
                u = rel / peak_p
                env = min_g + (1.0 - min_g) * _shape_curve(u, "smooth")
            else:
                u = (rel - peak_p) / max(1e-4, 1.0 - peak_p)
                env = min_g + (1.0 - min_g) * (1.0 - _shape_curve(u, "smooth"))
            amp_mult *= env
            bright_mult *= 0.65 + 0.45 * env
        elif st == "accent":
            boost = max(1.0, float(sh.get("boost", 1.35)))
            decay_f = max(0.08, float(sh.get("decay_frac", 0.35)))
            if rel < decay_f:
                u = rel / decay_f
                env = 1.0 + (boost - 1.0) * (1.0 - u) * (1.0 - u)
            else:
                env = 1.0
            amp_mult *= env
            bright_mult *= 1.0 + 0.35 * (env - 1.0)
            if t < 0.06:
                onset_boost = max(onset_boost, min(1.0, (boost - 1.0) * 1.4))
        elif st == "staccato":
            if t < 0.04:
                onset_boost = max(onset_boost, 0.35)

    return pitch_st, amp_mult, bright_mult, onset_boost
