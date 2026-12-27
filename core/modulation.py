"""Pure-Python Musical Modulation Engine (`core/modulation.py`, `WRK-089` / `SPEC-081`).

Zero third-party, UI, engine, or GPU/ML imports (`G06-core-boundary` clean).
Supports seamless modulations between any two keys/modes (e.g. `C dorian` -> `Eb lydian`):
  - `find_pivot_chords()` — discovers shared diatonic pivot chords with dual-key role explanations
  - `build_modulation_progression()` — generates musical `pivot`, `dominant` (`V7` prep),
    `parallel` (same root, new mode color), or `direct` lift progressions using `@Root_mode` directives
  - `set_slot_modulation_key()` — places/clears `@Root_mode` on any chord slot
  - `extract_progression_key_changes()` — produces canonical `phrase.key_changes` entries for Piano Roll & Sheet
"""
from __future__ import annotations

from dataclasses import dataclass
import math
from typing import Any

from .harmony import (
    FUNCTION_LABELS,
    ChordSlotAnalysis,
    _pc_label_for_key,
    _split_mod_prefix,
    analyze_progression,
    build_mode_palette,
    generate_section_progression,
    join_progression_bars,
    split_progression_bars,
)
from .procedural import (
    _beats_per_bar_local,
    format_modulation_directive,
    format_progression_preview,
    parse_key_signature,
    resolve_chord_symbol_name,
    resolve_progression_slot_timings_with_keys,
)

VALID_MOD_STYLES: tuple[str, ...] = ("pivot", "dominant", "parallel", "direct")


@dataclass(frozen=True)
class PivotChord:
    """A chord belonging cleanly to both `from_key` and `to_key` for seamless modulation."""

    sounding_name: str
    from_token: str
    to_token: str
    from_function: str
    to_function: str
    root_pc: int
    chord_pcs: frozenset[int]
    score: float
    explanation: str


@dataclass(frozen=True)
class ModulationPlan:
    """Full generated two-key modulation progression + bridge metadata & Piano Roll `key_changes`."""

    progression: str
    sounding_progression: str
    from_key: str
    to_key: str
    style: str
    bridge_chord: str
    bridge_explanation: str
    slots: tuple[ChordSlotAnalysis, ...]
    key_changes: tuple[dict[str, Any], ...]


def _canon_key_str(key: str) -> str:
    raw = (key or "C major").strip()
    parts = raw.split()
    r = parts[0] if parts else "C"
    m = parts[1].lower() if len(parts) >= 2 else "major"
    _pc, cm = parse_key_signature(f"{r} {m}")
    cr = r[0].upper() + (r[1:] if len(r) > 1 else "")
    return f"{cr} {cm}"


def find_pivot_chords(from_key: str, to_key: str, *, limit: int = 6) -> list[PivotChord]:
    """Find ranked shared diatonic/modal pivot chords common to both `from_key` and `to_key`."""
    fk = _canon_key_str(from_key)
    tk = _canon_key_str(to_key)
    pal_a = [c for c in build_mode_palette(fk) if c.source != "borrowed" and len(c.chord_pcs) == 3]
    pal_b = [c for c in build_mode_palette(tk) if c.source != "borrowed" and len(c.chord_pcs) == 3]

    # Map `(root_pc, chord_pcs)` -> candidate in target key
    by_b: dict[tuple[int, frozenset[int]], Any] = {}
    for cb in pal_b:
        by_b.setdefault((cb.root_pc, cb.chord_pcs), cb)

    out: list[PivotChord] = []
    seen: set[tuple[int, frozenset[int]]] = set()
    to_func_bonus = {
        "subdominant": 2.4,  # classic predominant pivot (`ii`, `IV`, `iv`)
        "modal_color": 2.2,  # highlights target mode immediately
        "tonic": 1.4,        # smooth tonic/mediant pivot (`vi`, `iii`)
        "dominant": 1.8,     # strong pull directly into target tonic
    }
    for ca in pal_a:
        sig = (ca.root_pc, ca.chord_pcs)
        if sig in seen or sig not in by_b:
            continue
        seen.add(sig)
        cb = by_b[sig]
        sounding = resolve_chord_symbol_name(ca.token, key=fk)
        # Prefer non-diminished triads with strong predominant / modal-color role in `to_key`
        is_dim = "°" in ca.token or "dim" in sounding.lower()
        sc = (
            to_func_bonus.get(cb.function, 1.0)
            + (0.5 if not ca.is_tonic_home else 0.0)
            + (0.4 if not cb.is_tonic_home else 0.0)
            - (2.0 if is_dim else 0.0)
        )
        expl = (
            f"Pivot {sounding}: acts as {ca.token} ({FUNCTION_LABELS.get(ca.function, ca.function)}) in {fk} "
            f"and {cb.token} ({FUNCTION_LABELS.get(cb.function, cb.function)}) in {tk} — seamless bridge."
        )
        out.append(
            PivotChord(
                sounding_name=sounding,
                from_token=ca.token,
                to_token=cb.token,
                from_function=ca.function,
                to_function=cb.function,
                root_pc=ca.root_pc,
                chord_pcs=ca.chord_pcs,
                score=round(float(sc), 3),
                explanation=expl,
            )
        )
    out.sort(key=lambda p: (-p.score, p.sounding_name))
    return out[: max(1, int(limit))]


def set_slot_modulation_key(progression: str, slot_index: int, mod_key: str | None) -> str:
    """Place, update, or clear an inline `@Root_mode` modulation directive on `slot_index` (`WRK-089`)."""
    bars = split_progression_bars(progression)
    flat_len = sum(len(b) for b in bars)
    idx = int(slot_index)
    if not (0 <= idx < flat_len):
        raise ValueError(f"slot_index {idx} out of range [0, {flat_len - 1}]")
    new_dir = format_modulation_directive(mod_key) if (mod_key and str(mod_key).strip()) else None
    cur = 0
    new_bars: list[list[str]] = []
    for b in bars:
        nb = list(b)
        for j in range(len(nb)):
            if cur == idx:
                _old_mod, core_tok = _split_mod_prefix(nb[j])
                nb[j] = f"{new_dir} {core_tok}" if new_dir else core_tok
            cur += 1
        new_bars.append(nb)
    return join_progression_bars(new_bars)


def extract_progression_key_changes(
    progression: str,
    *,
    base_key: str = "C major",
    time_sig: str = "4/4",
) -> list[dict[str, Any]]:
    """Extract canonical 1-based `[{"bar": N, "key": "..."}]` modulation markers for Piano Roll & Sheet."""
    raw = (progression or "").strip()
    if not raw:
        return []
    bpb = _beats_per_bar_local(time_sig)
    timings = resolve_progression_slot_timings_with_keys(raw, key=base_key, time_sig=time_sig)
    changes: dict[int, str] = {}
    last_k = _canon_key_str(base_key)
    for st, _dur, _sym, _b_idx, sk, _im in timings:
        ck = _canon_key_str(sk)
        if ck.lower() != last_k.lower():
            bar_1 = int(math.floor((st + 1e-6) / max(1e-6, bpb))) + 1
            changes[bar_1] = ck
            last_k = ck
    return [{"bar": b, "key": k} for b, k in sorted(changes.items())]


def build_modulation_progression(
    *,
    from_key: str = "C dorian",
    to_key: str = "Eb lydian",
    style: str = "pivot",
    bars_a: int = 4,
    bars_b: int = 4,
    section_a: str = "verse",
    section_b: str = "chorus",
    spice: float = 0.40,
    seed: int = 42,
) -> ModulationPlan:
    """Generate a cohesive two-key/mode modulating progression with musical bridge logic (`WRK-089`)."""
    st = (style or "pivot").strip().lower()
    if st not in VALID_MOD_STYLES:
        raise ValueError(f"Unsupported modulation style `{style}` (expected {', '.join(VALID_MOD_STYLES)})")
    fk = _canon_key_str(from_key)
    tk = _canon_key_str(to_key)
    na = max(1, min(8, int(bars_a)))
    nb = max(1, min(8, int(bars_b)))

    # Parallel style locks target root to source root if user didn't change root, or honors explicit target mode
    if st == "parallel":
        fk_r, _fk_m = fk.split()[0], fk.split()[1]
        _tk_r, tk_m = tk.split()[0], tk.split()[1]
        tk = _canon_key_str(f"{fk_r} {tk_m}")

    res_a = generate_section_progression(key=fk, section=section_a, bars=na, spice=spice, seed=int(seed))
    res_b = generate_section_progression(key=tk, section=section_b, bars=nb, spice=spice, seed=int(seed) + 31)
    toks_a = [b[0] for b in split_progression_bars(res_a.progression)]
    toks_b = [b[0] for b in split_progression_bars(res_b.progression)]

    bridge_chord = ""
    bridge_expl = ""

    if st == "pivot":
        pivots = find_pivot_chords(fk, tk, limit=4)
        if pivots:
            pv = pivots[0]
            toks_a[-1] = pv.from_token
            bridge_chord = pv.sounding_name
            bridge_expl = pv.explanation
            # Avoid repeating the exact same chord immediately on bar 1 of B
            if toks_b and toks_b[0] == pv.to_token and len(toks_b) >= 2:
                pal_b = build_mode_palette(tk)
                home_b = next((c.token for c in pal_b if c.is_tonic_home), toks_b[0])
                toks_b[0] = home_b
        else:
            # No strict shared diatonic triad -> fall back cleanly to target V7 dominant bridge!
            to_pc, _ = parse_key_signature(tk)
            dom_name = f"{_pc_label_for_key((to_pc + 7) % 12, tk)}7"
            toks_a[-1] = dom_name
            bridge_chord = dom_name
            bridge_expl = f"Distant keys ({fk} → {tk}): using dominant {dom_name} to pull cleanly into {tk}."
    elif st == "dominant":
        to_pc, _ = parse_key_signature(tk)
        dom_name = f"{_pc_label_for_key((to_pc + 7) % 12, tk)}7"
        ii_name = f"{_pc_label_for_key((to_pc + 2) % 12, tk)}m7"
        if len(toks_a) >= 4:
            toks_a[-2] = ii_name
            toks_a[-1] = dom_name
            bridge_chord = f"{ii_name} → {dom_name}"
            bridge_expl = f"Classic ii–V7 modulation ({ii_name} → {dom_name}) pulls magnetically into {tk}."
        else:
            toks_a[-1] = dom_name
            bridge_chord = dom_name
            bridge_expl = f"Dominant V7 prep ({dom_name}) leads directly into {tk}."
        # Start B firmly on target home
        pal_b = build_mode_palette(tk)
        home_b = next((c.token for c in pal_b if c.is_tonic_home), toks_b[0])
        if toks_b:
            toks_b[0] = home_b
    elif st == "parallel":
        # Anchor shared tonic root, then spotlight the target mode's signature modal color right on bar 2 of B!
        pal_b = build_mode_palette(tk)
        home_b = next((c.token for c in pal_b if c.is_tonic_home), toks_b[0] if toks_b else "I")
        color_b = next((c for c in pal_b if c.function == "modal_color"), None)
        if toks_b:
            toks_b[0] = home_b
            if color_b is not None and len(toks_b) >= 2:
                toks_b[1] = color_b.token
        bridge_chord = f"{resolve_chord_symbol_name(home_b, key=tk)}" + (
            f" → {resolve_chord_symbol_name(color_b.token, key=tk)}" if color_b else ""
        )
        bridge_expl = f"Parallel mode shift ({fk} → {tk}): keeps the shared tonic root while unveiling {tk}'s signature color."
    else:
        # Direct lift: clean cut straight into target key's home chord
        pal_b = build_mode_palette(tk)
        home_b = next((c.token for c in pal_b if c.is_tonic_home), toks_b[0] if toks_b else "I")
        if toks_b:
            toks_b[0] = home_b
        bridge_chord = resolve_chord_symbol_name(home_b, key=tk)
        bridge_expl = f"Direct modulation ({fk} → {tk}): bold immediate lift straight into {bridge_chord}."

    mod_dir = format_modulation_directive(tk)
    if toks_b:
        toks_b[0] = f"{mod_dir} {toks_b[0]}"
    prog = " | ".join(toks_a + toks_b)
    slots = tuple(analyze_progression(prog, key=fk))
    sounding = format_progression_preview(prog, key=fk)
    kcs = tuple(extract_progression_key_changes(prog, base_key=fk))
    return ModulationPlan(
        progression=prog,
        sounding_progression=sounding,
        from_key=fk,
        to_key=tk,
        style=st,
        bridge_chord=bridge_chord,
        bridge_explanation=bridge_expl,
        slots=slots,
        key_changes=kcs,
    )
