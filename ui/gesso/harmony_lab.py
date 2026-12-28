"""Functional Harmony `♫ Chd` Studio (Compact + Wide 16-Bar Mode), Split Topbar Root/Mode Selector & Piano Roll Tone-Role Renderer (`SPEC-081` / `WRK-083` / `WRK-085` / `WRK-086`).

Extracted into a dedicated mixin (`GessoHarmonyLabMixin`, inherited by `GessoLabMixin`)
to keep `lab.py`, `phrase_score.py`, and `gesso_app.py` cleanly below the 2,000-line `L02` budget.
"""
from __future__ import annotations

from core.harmony import (
    FUNCTION_COLORS,
    FUNCTION_SHORT,
    ChordSlotAnalysis,
    ChordSubstitute,
    IdentifiedChord,
    analyze_progression,
    append_progression_chord,
    classify_pitch_tone_role,
    identify_chord_pitches,
    infer_chord_root_pc,
    join_progression_bars,
    modal_characteristic_pcs,
    mode_characteristic_summary,
    move_progression_slot,
    replace_progression_slot,
    set_progression_slot_duration,
    split_progression_bars,
    suggest_substitutes,
)
from core.modulation import (
    find_pivot_chords,
    set_slot_modulation_key,
)
from core.procedural import (
    chord_presets_for_key,
    count_progression_bars,
    count_progression_beats,
    generate_chord_phrase,
    parse_chord_symbol,
    parse_key_signature,
)
from .shared import *  # noqa: F401,F403

_HARMONY_SECTION_OPTS: list[tuple[str, str]] = [
    ("verse", "Verse"),
    ("pre_chorus", "Pre-Ch"),
    ("chorus", "Chorus"),
    ("bridge", "Bridge"),
    ("floating", "No-I Float"),
    ("drone", "Drone"),
]

_HARMONY_SPICE_OPTS: list[tuple[str, str]] = [
    ("0.15", "Mild"),
    ("0.40", "Rich"),
    ("0.78", "Wild"),
]

_SUB_CAT_COLORS: dict[str, int] = {
    "functional": 0x0369A1,
    "modal_color": 0x0E7490,
    "borrowed": 0x7E22CE,
    "extension": 0xB45309,
}

_SUB_CAT_BRIGHT: dict[str, int] = {
    "functional": 0x38BDF8,
    "modal_color": 0x22D3EE,
    "borrowed": 0xC084FC,
    "extension": 0xFBBF24,
}

_SUB_CAT_LABELS: dict[str, str] = {
    "functional": "Func",
    "modal_color": "Modal",
    "borrowed": "Borrow",
    "extension": "Ext",
}

_CANON_ROOT_BY_PC: tuple[str, ...] = ("C", "C#", "D", "Eb", "E", "F", "F#", "G", "Ab", "A", "Bb", "B")

_MAX_CHORD_CARDS_COMPACT = 8
_MAX_CHORD_CARDS_WIDE = 16
_MAX_SUB_BUTTONS = 6
_MINI_KB_LO = 48  # C3
_MINI_KB_HI = 71  # B4 (2 full octaves: 14 white keys)


def _fit_pitches_to_mini_keyboard(pitches: Sequence[int]) -> set[int]:
    """Map chord pitches into `[48, 71]` (`C3..B4`) by octave shifts, preserving inversion & bass."""
    pts = sorted({int(p) for p in pitches})
    if not pts:
        return set()
    shift = 0
    while pts[0] + shift < _MINI_KB_LO:
        shift += 12
    while pts[0] + shift >= _MINI_KB_LO + 12 and pts[-1] + shift > _MINI_KB_HI:
        shift -= 12
    fitted: set[int] = set()
    for p in pts:
        q = p + shift
        while q < _MINI_KB_LO:
            q += 12
        while q > _MINI_KB_HI:
            q -= 12
        fitted.add(q)
    return fitted

_MOD_STYLE_OPTS: list[tuple[str, str]] = [
    ("pivot", "Pivot"),
    ("dominant", "Dom V7"),
    ("parallel", "Parallel"),
    ("direct", "Direct"),
]

_CHORD_DUR_OPTS: tuple[tuple[str, float, str], ...] = (
    ("btn_lab_chd_dur_1", 1.0, "1b"),
    ("btn_lab_chd_dur_2", 2.0, "2b"),
    ("btn_lab_chd_dur_3", 3.0, "3b"),
    ("btn_lab_chd_dur_4", 4.0, "4b"),
    ("btn_lab_chd_dur_6", 6.0, "6b"),
    ("btn_lab_chd_dur_8", 8.0, "8b"),
)


def _fmt_beats_short(val: float) -> str:
    fv = float(val)
    if abs(fv - round(fv)) < 1e-6:
        return f"{int(round(fv))}b"
    return f"{fv:.2f}".rstrip("0").rstrip(".") + "b"


def _wrap_lines(text: str, max_chars: int, max_lines: int = 3) -> list[str]:
    words = (text or "").split()
    if not words:
        return []
    lines: list[str] = []
    cur = words[0]
    for w in words[1:]:
        if len(cur) + 1 + len(w) <= max_chars:
            cur = f"{cur} {w}"
        else:
            lines.append(cur)
            cur = w
            if len(lines) >= max_lines - 1:
                break
    rest_idx = sum(len(ln.split()) for ln in lines)
    if rest_idx < len(words):
        tail = " ".join(words[rest_idx:])
        lines.append(tail)
    return lines[:max_lines]


class GessoHarmonyLabMixin:
    """Split Topbar Root+Mode selector, Compact/Wide Instant-Audition `♫ Chd` Studio & Piano Roll tone roles."""

    # --- Split Topbar `#key` (Root + All 7 Modes, `WRK-085`) ---

    def _split_key_root_mode(self, key_str: str) -> tuple[str, str]:
        """Split a key signature like `'D dorian'` or `'F# minor'` into `(root_name, mode)`."""
        raw = (key_str or "C major").strip()
        try:
            root_pc, mode = parse_key_signature(raw)
        except Exception:
            return "C", "major"
        first = raw.split()[0] if raw else "C"
        canon_first = first[0].upper() + (first[1:] if len(first) > 1 else "")
        valid_roots = {r for r, _ in KEY_ROOT_OPTIONS}
        root_name = canon_first if canon_first in valid_roots else _CANON_ROOT_BY_PC[root_pc % 12]
        return root_name, mode

    def _render_topbar_key_controls(self, ctx: Any, C: Any) -> None:
        """Render the split `#key` Topbar chip: Root (`top_key_sel`) + Mode (`top_mode_sel`) (`WRK-085`)."""
        sc = ctx.screen
        nb = self.notebook
        key_node = self._key_node()
        key_derived = key_node is not None and key_node.is_derived
        key_box = (576.0, 9.0, 141.0, 32.0)
        sc.rounded_rect(
            *key_box, corner_radius=5,
            fill=C.from_hex(0x131B2E if key_derived else 0x0F172A),
            border_width=1.1,
            border_color=C.from_hex(0x818CF8 if key_derived else 0x334155),
        )
        prefix_k = "ƒ#" if key_derived else "#k"
        sc.text(
            581.0, 18.0,
            prefix_k,
            font_size=10.0, mono=True, bold=key_derived,
            color=C.from_hex(0xC7D2FE if key_derived else 0x94A3B8),
        )
        root_cur, mode_cur = self._split_key_root_mode(self._get_key())
        nb.dropdown("top_key_sel", "", KEY_ROOT_OPTIONS, value=root_cur, rect=(599.0, 11.0, 48.0, 28.0))
        nb.dropdown("top_mode_sel", "", KEY_MODE_OPTIONS, value=mode_cur, rect=(649.0, 11.0, 66.0, 28.0))
        if key_node is not None:
            sc.hit_region(f"node:{key_node.id}", 576.0, 9.0, 23.0, 32.0, capture_drag=False, cursor="pointer")

    # --- Functional Harmony Studio State & Instant Ear-Audition (`WRK-083` + `WRK-085` + `WRK-086`) ---

    def _ensure_harmony_ui_state(self) -> None:
        if not hasattr(self, "_lab_chd_section"):
            self._lab_chd_section: str = "verse"
        if not hasattr(self, "_lab_chd_spice"):
            self._lab_chd_spice: str = "0.40"
        if not hasattr(self, "_lab_chd_seed"):
            self._lab_chd_seed: int = 42
        if not hasattr(self, "_lab_chd_mel_id"):
            self._lab_chd_mel_id: str = ""
        if not hasattr(self, "_lab_chd_sel_slot"):
            self._lab_chd_sel_slot: int = 0
        if not hasattr(self, "_lab_chd_pins"):
            self._lab_chd_pins: set[int] = set()
        if not hasattr(self, "_lab_chd_last_subs"):
            self._lab_chd_last_subs: list[ChordSubstitute] = []
        if not hasattr(self, "_lab_chd_last_fit"):
            self._lab_chd_last_fit: float | None = None
        if not hasattr(self, "_lab_chd_hearing"):
            self._lab_chd_hearing: bool = False
        if not hasattr(self, "_lab_chd_wide"):
            self._lab_chd_wide: bool = False
        if not hasattr(self, "_lab_chd_keys_open"):
            self._lab_chd_keys_open: bool = False
        if not hasattr(self, "_lab_chd_keys_pitches"):
            self._lab_chd_keys_pitches: set[int] = set()
        if not hasattr(self, "_lab_chd_mod_open"):
            self._lab_chd_mod_open: bool = False
        if not hasattr(self, "_lab_chd_mod_root"):
            self._lab_chd_mod_root: str = "Eb"
        if not hasattr(self, "_lab_chd_mod_mode"):
            self._lab_chd_mod_mode: str = "lydian"
        if not hasattr(self, "_lab_chd_mod_style"):
            self._lab_chd_mod_style: str = "pivot"
        if not hasattr(self, "_lab_chd_mod_note"):
            self._lab_chd_mod_note: str = ""
        if not hasattr(self, "_lab_chd_use_local_key"):
            self._lab_chd_use_local_key: bool = False
        if not hasattr(self, "_lab_chd_local_root"):
            r0, m0 = self._split_key_root_mode(self._get_key())
            self._lab_chd_local_root: str = r0
            self._lab_chd_local_mode: str = m0
        if not hasattr(self, "_lab_chd_meter"):
            self._lab_chd_meter: str = "auto"

    def _harmony_effective_key(self) -> str:
        """Return the active base key for `♫ Chd` (either Local Key lock or `#project.key`, `WRK-089`)."""
        self._ensure_harmony_ui_state()
        if bool(self._lab_chd_use_local_key):
            return f"{self._lab_chd_local_root} {self._lab_chd_local_mode}"
        return self._get_key()

    def _harmony_melody_candidates(self) -> list[Node]:
        cands = [p for p in self._phrases() if bool(p.payload.get("notes"))]
        cands.sort(key=lambda p: (0 if p.id == self.selected_phrase_id else 1, _display_name(p).lower(), p.id))
        return cands

    def _harmony_selected_melody_payload(self) -> dict[str, Any] | None:
        self._ensure_harmony_ui_state()
        g = self.controller.graph
        mid = str(self._lab_chd_mel_id or "").strip()
        if mid and mid in g and g.get(mid).kind == "phrase":
            return dict(g.get(mid).payload)
        return None

    def _harmony_inherited_time_sig(self) -> str:
        """Resolve inherited meter from active Phrase (when non-4/4) else active Track (`BUG-111`)."""
        cur_p = self._active_phrase()
        p_ts = str(cur_p.payload.get("time_sig") or "").strip() if cur_p is not None else ""
        if p_ts and p_ts != "4/4":
            return p_ts
        tr = self._active_track()
        if tr is None:
            trs = self._tracks()
            tr = trs[0] if trs else None
        tr_ts = str(tr.payload.get("time_sig") or "").strip() if tr is not None else ""
        if tr_ts:
            return tr_ts
        return p_ts or "4/4"

    def _harmony_active_time_sig(self) -> str:
        self._ensure_harmony_ui_state()
        raw = str(self._lab_chd_meter or "auto").strip()
        if raw and raw.lower() != "auto":
            return raw
        return self._harmony_inherited_time_sig()

    def _harmony_safe_analyze(self, prog: str, key: str) -> list[ChordSlotAnalysis]:
        try:
            return analyze_progression(prog, key=key, time_sig=self._harmony_active_time_sig())
        except Exception:
            return []

    def _harmony_safe_subs(self, prog: str, slot_idx: int, key: str) -> list[ChordSubstitute]:
        try:
            mel_p = self._harmony_selected_melody_payload()
            sp = float(self._lab_chd_spice or "0.40")
            return suggest_substitutes(prog, slot_idx, key=key, melody_payload=mel_p, spice=sp, limit=_MAX_SUB_BUTTONS)
        except Exception:
            return []

    def _harmony_slot_pitches(self, slot_idx: int) -> list[int]:
        """Resolve the exact voiced MIDI pitches (including `Smooth VL` across modulations) for `slot_idx`."""
        prog = (self._lab_chd_prog or "").strip()
        if not prog:
            return []
        cur_key = self._harmony_effective_key()
        oct_v = int(self._lab_chd_oct or "3")
        voicing = str(self._lab_chd_voicing or "smooth")
        ts_v = self._harmony_active_time_sig()
        try:
            pl = generate_chord_phrase(prog, key=cur_key, bars="auto", octave=oct_v, voicing=voicing, gate=0.95, time_sig=ts_v)
            by_beat: dict[float, list[int]] = {}
            for nt in pl.get("notes") or ():
                b = round(float(nt.get("start_beat", 0.0)), 4)
                by_beat.setdefault(b, []).append(int(nt["pitch"]))
            ordered = [sorted(by_beat[b]) for b in sorted(by_beat)]
            if 0 <= slot_idx < len(ordered):
                return ordered[slot_idx]
        except Exception:
            pass
        slots = self._harmony_safe_analyze(prog, cur_key)
        if 0 <= slot_idx < len(slots):
            try:
                sk = slots[slot_idx].slot_key or cur_key
                return parse_chord_symbol(slots[slot_idx].token, key=sk, octave=oct_v, voicing="close")
            except Exception:
                return []
        return []

    def _sync_harmony_keys_from_slot(self, slot_idx: int) -> list[int]:
        """Mirror `slot_idx`'s voiced pitches onto the interactive `♬ Keys` mini-keyboard."""
        self._ensure_harmony_ui_state()
        pitches = self._harmony_slot_pitches(slot_idx)
        if pitches:
            self._lab_chd_keys_pitches = _fit_pitches_to_mini_keyboard(pitches)
        return pitches

    def _audition_harmony_slot(self, slot_idx: int, *, sync_keys: bool = True) -> list[int]:
        """Play the exact polyphonic voicing of chord `slot_idx` and sync it to `♬ Keys` (`WRK-085` / `WRK-088`)."""
        pitches = self._harmony_slot_pitches(slot_idx)
        if sync_keys and pitches:
            self._ensure_harmony_ui_state()
            self._lab_chd_keys_pitches = _fit_pitches_to_mini_keyboard(pitches)
        if not pitches or self.audio is None:
            return pitches
        dur_sec = 0.85
        slots = self._harmony_safe_analyze(self._lab_chd_prog, self._get_key())
        if 0 <= slot_idx < len(slots):
            bpm = max(30.0, float(self._get_bpm()))
            dur_sec = max(0.32, min(2.2, float(slots[slot_idx].dur_beats) * (60.0 / bpm) * 0.90))
        per_v = max(0.32, min(0.72, 1.85 / max(1, len(pitches))))
        for p in pitches:
            self._audition_step_pitch(p, velocity=per_v, duration_sec=dur_sec)
        return pitches

    def _toggle_hear_harmony_progression(self, ctx: Any) -> None:
        """Play or stop an instant full-progression audio preview directly from `♫ Chd` (`WRK-085`)."""
        self._ensure_harmony_ui_state()
        if self.audio is None:
            return
        if self.is_playing and self._lab_chd_hearing:
            self._lab_chd_hearing = False
            self.stop_playback()
            self._render_studio(ctx)
            return
        prog = (self._lab_chd_prog or "").strip()
        if not prog:
            ctx.toast("Enter or generate a chord progression first")
            return
        cur_key = self._harmony_effective_key()
        raw_b = (self._lab_chd_bars or "auto").strip().lower()
        bars_v: float | str = "auto" if raw_b in ("", "auto", "none") else float(raw_b)
        oct_v = int(self._lab_chd_oct or "3")
        gate_v = float(self._lab_chd_gate or "0.95")
        ts_v = self._harmony_active_time_sig()
        try:
            pl = generate_chord_phrase(
                prog,
                key=cur_key,
                bars=bars_v,
                octave=oct_v,
                voicing=str(self._lab_chd_voicing or "smooth"),
                gate=gate_v,
                time_sig=ts_v,
            )
        except Exception as exc:
            ctx.toast(f"Cannot preview chords: {exc}")
            return
        notes = list(pl.get("notes") or ())
        if not notes:
            return
        bpm = float(self._get_bpm())
        bpb = beats_per_bar(ts_v)
        span_bars = max(1.0, float(Decimal(str(pl.get("length_bars", 4)))))
        loop_sec = span_bars * bpb * 60.0 / max(30.0, bpm)
        loop_frames = max(1, int(round(loop_sec * self.audio.sample_rate)))

        pcm: np.ndarray | None = None
        wv_pair = self._active_wasm_voice()
        if wv_pair is not None:
            wv, cart = wv_pair
            pcm = self._render_wasm_preview_pcm(
                wv, cart, notes, length_bars=span_bars, bpm=bpm, bpb=bpb, sample_rate=self.audio.sample_rate,
            )
        if pcm is None or len(pcm) == 0:
            g_notes, core_dur = phrase_notes_to_guide_notes(notes, bpm=bpm, length_bars=span_bars, beats_per_bar=bpb)
            pcm = render_notes_to_guide(
                g_notes, max(loop_sec, core_dur), sample_rate=self.audio.sample_rate,
                sec_per_beat=60.0 / max(30.0, bpm), tuning=self._active_tuning_table(),
            )
        self._publish_preview_audio(
            pcm,
            fallback_key="harmony_preview",
            trim_db=-6.0 if wv_pair is not None else 0.0,
            start_frame=0,
            loop_frames=loop_frames,
            apply_loop_taper=True,
        )
        self.audio.set_loop(0, loop_frames)
        self.audio.set_transport_gates(mix_enabled=True, notes_enabled=False)
        self.audio.advancing = True
        self.audio.seek(0)
        self.audio.playing = True
        self.is_playing = True
        self.play_mode = "melody"
        self._lab_chd_hearing = True
        self._live_audio_sync_dirty = False
        self._render_studio(ctx)

    def _bind_harmony_lab_handlers(self) -> None:
        """Register all `♫ Chd` Functional Harmony Studio event handlers on `self.notebook`."""
        self._ensure_harmony_ui_state()
        nb = self.notebook

        @nb.on_change("lab_chd_prog")
        def _on_lab_chd_prog(ctx: Any, ev: dict[str, Any]) -> None:
            self._lab_chd_prog = str(ev.get("value", ""))
            self._lab_chd_last_fit = None
            self._render_studio(ctx)

        @nb.on_change("lab_chd_bars")
        def _on_lab_chd_bars(ctx: Any) -> None:
            self._lab_chd_bars = str(ctx.value("lab_chd_bars"))
            self._render_studio(ctx)

        @nb.on_change("lab_chd_meter")
        def _on_lab_chd_meter(ctx: Any) -> None:
            self._ensure_harmony_ui_state()
            self._lab_chd_meter = str(ctx.value("lab_chd_meter") or "auto").strip() or "auto"
            self._lab_chd_bars = "auto"
            self._render_studio(ctx)

        @nb.on_change("lab_chd_oct")
        def _on_lab_chd_oct(ctx: Any) -> None:
            self._lab_chd_oct = str(ctx.value("lab_chd_oct"))
            self._audition_harmony_slot(int(getattr(self, "_lab_chd_sel_slot", 0)))

        @nb.on_change("lab_chd_voicing")
        def _on_lab_chd_voicing(ctx: Any) -> None:
            self._lab_chd_voicing = str(ctx.value("lab_chd_voicing"))
            self._audition_harmony_slot(int(getattr(self, "_lab_chd_sel_slot", 0)))

        @nb.on_change("lab_chd_gate")
        def _on_lab_chd_gate(ctx: Any) -> None:
            self._lab_chd_gate = str(ctx.value("lab_chd_gate"))

        @nb.on_change("lab_chd_section")
        def _on_lab_chd_section(ctx: Any) -> None:
            self._ensure_harmony_ui_state()
            self._lab_chd_section = str(ctx.value("lab_chd_section") or "verse")
            self._render_studio(ctx)

        @nb.on_change("lab_chd_spice")
        def _on_lab_chd_spice(ctx: Any) -> None:
            self._ensure_harmony_ui_state()
            self._lab_chd_spice = str(ctx.value("lab_chd_spice") or "0.40")
            self._render_studio(ctx)

        @nb.on_change("lab_chd_mel_sel")
        def _on_lab_chd_mel_sel(ctx: Any) -> None:
            self._ensure_harmony_ui_state()
            self._lab_chd_mel_id = str(ctx.value("lab_chd_mel_sel") or "")
            self._render_studio(ctx)

        @nb.on_click("btn_lab_chd_wide")
        def _on_lab_chd_wide(ctx: Any) -> None:
            self._ensure_harmony_ui_state()
            self._lab_chd_wide = not bool(self._lab_chd_wide)
            self._render_studio(ctx)

        @nb.on_click("btn_lab_chd_add_bar")
        def _on_lab_chd_add_bar(ctx: Any) -> None:
            self._ensure_harmony_ui_state()
            bars = split_progression_bars(self._lab_chd_prog)
            if len(bars) >= _MAX_CHORD_CARDS_WIDE:
                ctx.toast(f"Max {_MAX_CHORD_CARDS_WIDE} bars reached")
                return
            if not bars:
                bars = [["I"]]
            else:
                bars.append(["?"])
            # Immediately inpaint the newly appended `?` slot functionally while keeping existing chords intact!
            raw_new = join_progression_bars(bars)
            pins_s = ",".join(str(i) for i in range(sum(len(b) for b in bars) - 1)) if len(bars) > 1 else None
            self._lab_chd_seed = (int(self._lab_chd_seed) + 7) % 997 + 1
            res = self.run_command(
                format_command(
                    "harmony.inpaint",
                    raw_new,
                    pins=pins_s,
                    section=self._lab_chd_section,
                    spice=float(self._lab_chd_spice or "0.40"),
                    seed=self._lab_chd_seed,
                ),
                ctx=ctx,
                toast=False,
            )
            self._lab_chd_prog = str(res.data["progression"]) if (res.ok and res.data.get("progression")) else raw_new
            new_slots = self._harmony_safe_analyze(self._lab_chd_prog, self._get_key())
            self._lab_chd_sel_slot = max(0, len(new_slots) - 1)
            self._lab_chd_bars = "auto"
            self._audition_harmony_slot(self._lab_chd_sel_slot)
            self._render_studio(ctx)

        @nb.on_click("btn_lab_chd_del_bar")
        def _on_lab_chd_del_bar(ctx: Any) -> None:
            self._ensure_harmony_ui_state()
            bars = split_progression_bars(self._lab_chd_prog)
            if len(bars) <= 1:
                return
            bars.pop()
            self._lab_chd_prog = join_progression_bars(bars)
            new_slots = self._harmony_safe_analyze(self._lab_chd_prog, self._get_key())
            self._lab_chd_sel_slot = max(0, min(self._lab_chd_sel_slot, len(new_slots) - 1))
            self._lab_chd_pins = {i for i in self._lab_chd_pins if 0 <= i < len(new_slots)}
            self._lab_chd_bars = "auto"
            self._render_studio(ctx)

        @nb.on_click("btn_lab_chd_hear")
        def _on_lab_chd_hear(ctx: Any) -> None:
            self._toggle_hear_harmony_progression(ctx)

        @nb.on_click("btn_lab_chd_gen")
        def _on_lab_chd_gen(ctx: Any) -> None:
            self._ensure_harmony_ui_state()
            self._lab_chd_seed = (int(self._lab_chd_seed) + 17) % 997 + 1
            raw_b = (self._lab_chd_bars or "auto").strip().lower()
            cur_n = count_progression_bars(self._lab_chd_prog, time_sig=self._harmony_active_time_sig())
            bars_n = max(1, min(16, int(round(float(cur_n))) if raw_b in ("", "auto", "none") else int(round(float(raw_b)))))
            res = self.run_command(
                format_command(
                    "harmony.generate",
                    key=self._harmony_effective_key() if self._lab_chd_use_local_key else None,
                    section=self._lab_chd_section,
                    bars=bars_n,
                    spice=float(self._lab_chd_spice or "0.40"),
                    seed=self._lab_chd_seed,
                ),
                ctx=ctx,
                toast=True,
            )
            if res.ok and res.data.get("progression"):
                self._lab_chd_prog = str(res.data["progression"])
                self._lab_chd_pins.clear()
                self._lab_chd_sel_slot = 0
                self._lab_chd_last_fit = None
                self._audition_harmony_slot(0)
                self._render_studio(ctx)

        @nb.on_click("btn_lab_chd_fill")
        def _on_lab_chd_fill(ctx: Any) -> None:
            self._ensure_harmony_ui_state()
            self._lab_chd_seed = (int(self._lab_chd_seed) + 23) % 997 + 1
            prog = self._lab_chd_prog.strip() or chord_presets_for_key(self._get_key())[0][1]
            pins_s = ",".join(str(i) for i in sorted(self._lab_chd_pins)) if self._lab_chd_pins else None
            res = self.run_command(
                format_command(
                    "harmony.inpaint",
                    prog,
                    pins=pins_s,
                    section=self._lab_chd_section,
                    spice=float(self._lab_chd_spice or "0.40"),
                    seed=self._lab_chd_seed,
                ),
                ctx=ctx,
                toast=True,
            )
            if res.ok and res.data.get("progression"):
                self._lab_chd_prog = str(res.data["progression"])
                self._lab_chd_last_fit = None
                self._audition_harmony_slot(int(self._lab_chd_sel_slot))
                self._render_studio(ctx)

        @nb.on_click("btn_lab_chd_from_mel")
        def _on_lab_chd_from_mel(ctx: Any) -> None:
            self._ensure_harmony_ui_state()
            mel_id = str(self._lab_chd_mel_id or "").strip()
            if not mel_id:
                cands = [
                    p for p in self._harmony_melody_candidates()
                    if not (p.is_derived and getattr(p.origin, "command", "") in ("phrase.chords", "phrase.arrange"))
                ] or self._harmony_melody_candidates()
                if not cands:
                    ctx.toast("No melody phrase with notes to harmonize")
                    return
                mel_id = cands[0].id
                self._lab_chd_mel_id = mel_id
            self._lab_chd_seed = (int(self._lab_chd_seed) + 11) % 997 + 1
            res = self.run_command(
                format_command(
                    "harmony.from_melody",
                    mel_id,
                    section=self._lab_chd_section,
                    spice=float(self._lab_chd_spice or "0.40"),
                    seed=self._lab_chd_seed,
                ),
                ctx=ctx,
                toast=True,
            )
            if res.ok and res.data.get("progression"):
                self._lab_chd_prog = str(res.data["progression"])
                self._lab_chd_bars = "auto"
                self._lab_chd_pins.clear()
                self._lab_chd_sel_slot = 0
                self._lab_chd_last_fit = res.data.get("melody_fit")
                self._audition_harmony_slot(0)
                self._render_studio(ctx)

        @nb.on_click("btn_lab_chd_read")
        def _on_lab_chd_read(ctx: Any) -> None:
            self._ensure_harmony_ui_state()
            pid = str(self._lab_chd_mel_id or "").strip()
            if not pid:
                cands = self._harmony_melody_candidates()
                if not cands:
                    ctx.toast("No phrase with chords to read")
                    return
                pid = cands[0].id
                self._lab_chd_mel_id = pid
            res = self.run_command(format_command("harmony.read_phrase", pid), ctx=ctx, toast=True)
            if res.ok and res.data.get("progression"):
                self._lab_chd_prog = str(res.data["progression"])
                self._lab_chd_bars = "auto"
                self._lab_chd_pins.clear()
                self._lab_chd_sel_slot = 0
                self._lab_chd_last_fit = None
                self._audition_harmony_slot(0)
                self._render_studio(ctx)

        def _move_sel_slot(ctx: Any, delta: int) -> None:
            self._ensure_harmony_ui_state()
            prog = self._lab_chd_prog.strip()
            if not prog:
                return
            old_i = int(self._lab_chd_sel_slot)
            try:
                new_prog, new_i = move_progression_slot(prog, old_i, delta)
            except Exception:
                return
            if new_i == old_i:
                return
            # Remap pins alongside moved chord
            new_pins: set[int] = set()
            for pi in self._lab_chd_pins:
                if pi == old_i:
                    new_pins.add(new_i)
                elif delta < 0 and new_i <= pi < old_i:
                    new_pins.add(pi + 1)
                elif delta > 0 and old_i < pi <= new_i:
                    new_pins.add(pi - 1)
                else:
                    new_pins.add(pi)
            self._lab_chd_pins = new_pins
            self._lab_chd_prog = new_prog
            self._lab_chd_sel_slot = new_i
            self._audition_harmony_slot(new_i)
            self._render_studio(ctx)

        @nb.on_click("btn_lab_chd_move_left")
        def _on_lab_chd_move_left(ctx: Any) -> None:
            _move_sel_slot(ctx, -1)

        @nb.on_click("btn_lab_chd_move_right")
        def _on_lab_chd_move_right(ctx: Any) -> None:
            _move_sel_slot(ctx, 1)

        @nb.on_click("btn_lab_chd_mod_open")
        def _on_lab_chd_mod_open(ctx: Any) -> None:
            self._ensure_harmony_ui_state()
            if not self._lab_chd_wide:
                self._lab_chd_wide = True
                self._lab_chd_mod_open = True
            else:
                self._lab_chd_mod_open = not bool(self._lab_chd_mod_open)
            self._render_studio(ctx)

        @nb.on_click("btn_lab_chd_local_key")
        def _on_lab_chd_local_key(ctx: Any) -> None:
            self._ensure_harmony_ui_state()
            self._lab_chd_use_local_key = not bool(self._lab_chd_use_local_key)
            if self._lab_chd_use_local_key:
                r0, m0 = self._split_key_root_mode(self._get_key())
                self._lab_chd_local_root = r0
                self._lab_chd_local_mode = m0
            self._audition_harmony_slot(int(self._lab_chd_sel_slot))
            self._render_studio(ctx)

        @nb.on_change("lab_chd_lkey_root")
        def _on_lab_chd_lkey_root(ctx: Any) -> None:
            self._ensure_harmony_ui_state()
            self._lab_chd_local_root = str(ctx.value("lab_chd_lkey_root") or "C")
            self._lab_chd_mod_note = ""
            self._audition_harmony_slot(int(self._lab_chd_sel_slot))
            self._render_studio(ctx)

        @nb.on_change("lab_chd_lkey_mode")
        def _on_lab_chd_lkey_mode(ctx: Any) -> None:
            self._ensure_harmony_ui_state()
            self._lab_chd_local_mode = str(ctx.value("lab_chd_lkey_mode") or "major")
            self._lab_chd_mod_note = ""
            self._audition_harmony_slot(int(self._lab_chd_sel_slot))
            self._render_studio(ctx)

        @nb.on_change("lab_chd_mod_root")
        def _on_lab_chd_mod_root(ctx: Any) -> None:
            self._ensure_harmony_ui_state()
            self._lab_chd_mod_root = str(ctx.value("lab_chd_mod_root") or "Eb")
            self._lab_chd_mod_note = ""
            self._render_studio(ctx)

        @nb.on_change("lab_chd_mod_mode")
        def _on_lab_chd_mod_mode(ctx: Any) -> None:
            self._ensure_harmony_ui_state()
            self._lab_chd_mod_mode = str(ctx.value("lab_chd_mod_mode") or "lydian")
            self._lab_chd_mod_note = ""
            self._render_studio(ctx)

        @nb.on_change("lab_chd_mod_style")
        def _on_lab_chd_mod_style(ctx: Any) -> None:
            self._ensure_harmony_ui_state()
            self._lab_chd_mod_style = str(ctx.value("lab_chd_mod_style") or "pivot")
            self._lab_chd_mod_note = ""
            self._render_studio(ctx)

        @nb.on_click("btn_lab_chd_gen_mod")
        def _on_lab_chd_gen_mod(ctx: Any) -> None:
            self._ensure_harmony_ui_state()
            self._lab_chd_seed = (int(self._lab_chd_seed) + 19) % 997 + 1
            from_k = self._harmony_effective_key()
            to_k = f"{self._lab_chd_mod_root} {self._lab_chd_mod_mode}"
            res = self.run_command(
                format_command(
                    "harmony.modulate",
                    to=to_k,
                    **{"from": from_k},
                    style=self._lab_chd_mod_style,
                    bars_a=4,
                    bars_b=4,
                    spice=float(self._lab_chd_spice or "0.40"),
                    seed=self._lab_chd_seed,
                ),
                ctx=ctx,
                toast=True,
            )
            if res.ok and res.data.get("progression"):
                self._lab_chd_prog = str(res.data["progression"])
                self._lab_chd_bars = "auto"
                self._lab_chd_pins.clear()
                self._lab_chd_sel_slot = 4 if len(res.data.get("slots") or ()) > 4 else 0
                self._lab_chd_last_fit = None
                self._lab_chd_mod_note = str(res.data.get("bridge_explanation") or "")
                self._audition_harmony_slot(self._lab_chd_sel_slot)
                self._render_studio(ctx)

        @nb.on_click("btn_lab_chd_mod_set")
        def _on_lab_chd_mod_set(ctx: Any) -> None:
            self._ensure_harmony_ui_state()
            prog = self._lab_chd_prog.strip()
            if not prog:
                return
            to_k = f"{self._lab_chd_mod_root} {self._lab_chd_mod_mode}"
            try:
                self._lab_chd_prog = set_slot_modulation_key(prog, int(self._lab_chd_sel_slot), to_k)
            except Exception as exc:
                ctx.toast(str(exc))
                return
            self._lab_chd_mod_note = f"Modulation set at Chord #{int(self._lab_chd_sel_slot) + 1} → {to_k}"
            self._audition_harmony_slot(int(self._lab_chd_sel_slot))
            ctx.toast(self._lab_chd_mod_note)
            self._render_studio(ctx)

        @nb.on_click("btn_lab_chd_mod_clr")
        def _on_lab_chd_mod_clr(ctx: Any) -> None:
            self._ensure_harmony_ui_state()
            prog = self._lab_chd_prog.strip()
            if not prog:
                return
            try:
                self._lab_chd_prog = set_slot_modulation_key(prog, int(self._lab_chd_sel_slot), None)
            except Exception:
                return
            self._lab_chd_mod_note = ""
            self._audition_harmony_slot(int(self._lab_chd_sel_slot))
            self._render_studio(ctx)

        @nb.on_click("btn_lab_chd_keys")
        def _on_lab_chd_keys(ctx: Any) -> None:
            self._ensure_harmony_ui_state()
            if not self._lab_chd_wide:
                self._lab_chd_wide = True
                self._lab_chd_keys_open = True
            else:
                self._lab_chd_keys_open = not bool(self._lab_chd_keys_open)
            if self._lab_chd_keys_open:
                self._sync_harmony_keys_from_slot(int(self._lab_chd_sel_slot))
            self._render_studio(ctx)

        @nb.on_click("btn_lab_chd_keys_play")
        def _on_lab_chd_keys_play(ctx: Any) -> None:
            self._ensure_harmony_ui_state()
            pts = sorted(self._lab_chd_keys_pitches)
            if not pts or self.audio is None:
                return
            per_v = max(0.32, min(0.72, 1.85 / max(1, len(pts))))
            for p in pts:
                self._audition_step_pitch(p, velocity=per_v, duration_sec=0.95)

        @nb.on_click("btn_lab_chd_keys_clear")
        def _on_lab_chd_keys_clear(ctx: Any) -> None:
            self._ensure_harmony_ui_state()
            self._lab_chd_keys_pitches.clear()
            self._render_studio(ctx)

        @nb.on_click("btn_lab_chd_keys_add")
        def _on_lab_chd_keys_add(ctx: Any) -> None:
            self._ensure_harmony_ui_state()
            ident = identify_chord_pitches(sorted(self._lab_chd_keys_pitches), key=self._get_key())
            if ident is None:
                ctx.toast("Click 2+ keys on the keyboard to form a chord first")
                return
            try:
                self._lab_chd_prog = append_progression_chord(
                    self._lab_chd_prog,
                    ident.roman,
                    time_sig=self._harmony_active_time_sig(),
                    max_slots=_MAX_CHORD_CARDS_WIDE,
                )
            except Exception as exc:
                ctx.toast(str(exc))
                return
            new_slots = self._harmony_safe_analyze(self._lab_chd_prog, self._get_key())
            self._lab_chd_sel_slot = max(0, len(new_slots) - 1)
            self._lab_chd_bars = "auto"
            self._audition_harmony_slot(self._lab_chd_sel_slot, sync_keys=False)
            ctx.toast(f"Added {ident.roman} ({ident.symbol}) to progression")
            self._render_studio(ctx)

        @nb.on_click("btn_lab_chd_keys_rep")
        def _on_lab_chd_keys_rep(ctx: Any) -> None:
            self._ensure_harmony_ui_state()
            ident = identify_chord_pitches(sorted(self._lab_chd_keys_pitches), key=self._get_key())
            if ident is None:
                ctx.toast("Click 2+ keys on the keyboard to form a chord first")
                return
            prog = self._lab_chd_prog.strip()
            if not prog:
                self._lab_chd_prog = ident.roman
                self._lab_chd_sel_slot = 0
            else:
                try:
                    self._lab_chd_prog = replace_progression_slot(prog, int(self._lab_chd_sel_slot), ident.roman)
                except Exception as exc:
                    ctx.toast(str(exc))
                    return
            self._audition_harmony_slot(int(self._lab_chd_sel_slot), sync_keys=False)
            ctx.toast(f"Slot #{int(self._lab_chd_sel_slot) + 1} → {ident.roman} ({ident.symbol})")
            self._render_studio(ctx)

        def _selected_pr_chord_and_dur() -> tuple[IdentifiedChord | None, float | None]:
            p_node = self._active_phrase()
            sel_idxs = getattr(self, "selected_note_indices", ())
            if p_node is None or len(sel_idxs) < 2:
                return None, None
            notes = list(p_node.payload.get("notes") or ())
            sel_notes = [notes[i] for i in sorted(sel_idxs) if 0 <= i < len(notes)]
            if len(sel_notes) < 2:
                return None, None
            pitches = [int(n["pitch"]) for n in sel_notes]
            ident = identify_chord_pitches(pitches, key=self._get_key())
            if ident is None:
                return None, None
            durs = [max(0.25, float(Decimal(str(n.get("dur_beats", 1))))) for n in sel_notes]
            med_d = sorted(durs)[len(durs) // 2]
            snapped = max(0.5, min(8.0, round(med_d * 2.0) / 2.0))
            return ident, snapped

        @nb.on_click("btn_pr_add_to_chd")
        def _on_pr_add_to_chd(ctx: Any) -> None:
            self._ensure_harmony_ui_state()
            ident, dur_b = _selected_pr_chord_and_dur()
            if ident is None:
                ctx.toast("Select 2+ notes in Piano Roll to capture a chord")
                return
            try:
                self._lab_chd_prog = append_progression_chord(
                    self._lab_chd_prog,
                    ident.roman,
                    dur_beats=dur_b,
                    time_sig=self._harmony_active_time_sig(),
                    max_slots=_MAX_CHORD_CARDS_WIDE,
                )
            except Exception as exc:
                ctx.toast(str(exc))
                return
            new_slots = self._harmony_safe_analyze(self._lab_chd_prog, self._get_key())
            self._lab_chd_sel_slot = max(0, len(new_slots) - 1)
            self._lab_chd_bars = "auto"
            self._audition_harmony_slot(self._lab_chd_sel_slot)
            ctx.toast(f"Added {ident.roman} ({ident.symbol} · {_fmt_beats_short(dur_b or 4.0)}) → ♫ Chd")
            self._render_studio(ctx)

        @nb.on_click("btn_pr_replace_chd_slot")
        def _on_pr_replace_chd_slot(ctx: Any) -> None:
            self._ensure_harmony_ui_state()
            ident, dur_b = _selected_pr_chord_and_dur()
            if ident is None:
                ctx.toast("Select 2+ notes in Piano Roll to capture a chord")
                return
            prog = self._lab_chd_prog.strip()
            if not prog:
                self._lab_chd_prog = ident.roman
                self._lab_chd_sel_slot = 0
            else:
                try:
                    self._lab_chd_prog = replace_progression_slot(prog, int(self._lab_chd_sel_slot), ident.roman)
                    if dur_b is not None:
                        self._lab_chd_prog = set_progression_slot_duration(
                            self._lab_chd_prog,
                            int(self._lab_chd_sel_slot),
                            dur_b,
                            time_sig=self._harmony_active_time_sig(),
                        )
                except Exception as exc:
                    ctx.toast(str(exc))
                    return
            self._lab_chd_bars = "auto"
            self._audition_harmony_slot(int(self._lab_chd_sel_slot))
            ctx.toast(f"♫ Chd slot #{int(self._lab_chd_sel_slot) + 1} → {ident.roman} ({ident.symbol})")
            self._render_studio(ctx)

        @nb.on_click("btn_lab_chd_pin")
        def _on_lab_chd_pin(ctx: Any) -> None:
            self._ensure_harmony_ui_state()
            si = int(self._lab_chd_sel_slot)
            if si in self._lab_chd_pins:
                self._lab_chd_pins.discard(si)
            else:
                self._lab_chd_pins.add(si)
            self._render_studio(ctx)

        for _dur_btn_id, _dur_val, _dur_lbl in _CHORD_DUR_OPTS:
            def _make_dur_click(dur_beats: float, lbl: str) -> Any:
                def _h(ctx: Any) -> None:
                    self._ensure_harmony_ui_state()
                    prog = self._lab_chd_prog.strip()
                    if not prog:
                        return
                    try:
                        self._lab_chd_prog = set_progression_slot_duration(
                            prog,
                            int(self._lab_chd_sel_slot),
                            dur_beats,
                            time_sig=self._harmony_active_time_sig(),
                        )
                    except Exception:
                        return
                    self._lab_chd_bars = "auto"
                    self._audition_harmony_slot(int(self._lab_chd_sel_slot))
                    ctx.toast(f"Chord #{int(self._lab_chd_sel_slot) + 1} length → {lbl}")
                    self._render_studio(ctx)
                return _h
            nb.on_click(_dur_btn_id)(_make_dur_click(_dur_val, _dur_lbl))

        for _si in range(_MAX_CHORD_CARDS_WIDE):
            def _make_slot_click(idx: int) -> Any:
                def _h(ctx: Any) -> None:
                    self._ensure_harmony_ui_state()
                    self._lab_chd_sel_slot = idx
                    self._audition_harmony_slot(idx)
                    self._render_studio(ctx)
                return _h
            nb.on_click(f"btn_lab_chd_slot_{_si}")(_make_slot_click(_si))

        for _sub_i in range(_MAX_SUB_BUTTONS):
            def _make_sub_click(idx: int) -> Any:
                def _h(ctx: Any) -> None:
                    self._ensure_harmony_ui_state()
                    subs = list(self._lab_chd_last_subs or ())
                    if idx >= len(subs):
                        return
                    chosen = subs[idx]
                    prog = self._lab_chd_prog.strip()
                    try:
                        self._lab_chd_prog = replace_progression_slot(prog, self._lab_chd_sel_slot, chosen.token)
                    except Exception:
                        return
                    self._audition_harmony_slot(int(self._lab_chd_sel_slot))
                    ctx.toast(f"Slot {self._lab_chd_sel_slot + 1} → {chosen.token} ({chosen.sounding_name})")
                    self._render_studio(ctx)
                return _h
            nb.on_click(f"btn_lab_chd_sub_{_sub_i}")(_make_sub_click(_sub_i))

        for _p_idx, _pid_btn in enumerate(("btn_lab_chd_p1", "btn_lab_chd_p2", "btn_lab_chd_p3")):
            def _make_chd_preset(idx: int) -> Any:
                def _h(ctx: Any) -> None:
                    self._ensure_harmony_ui_state()
                    presets = chord_presets_for_key(self._get_key())
                    self._lab_chd_prog = presets[idx][1]
                    self._lab_chd_pins.clear()
                    self._lab_chd_sel_slot = 0
                    self._lab_chd_last_fit = None
                    self._audition_harmony_slot(0)
                    self._render_studio(ctx)
                return _h
            nb.on_click(_pid_btn)(_make_chd_preset(_p_idx))

        @nb.on_click("btn_lab_chd_create")
        def _on_lab_chd_create(ctx: Any) -> None:
            self._ensure_harmony_ui_state()
            self._lab_chd_hearing = False
            eff_key = self._harmony_effective_key()
            prog = self._lab_chd_prog.strip() or chord_presets_for_key(eff_key)[0][1]
            raw_b = (self._lab_chd_bars or "auto").strip().lower()
            bars_v: float | str = "auto" if raw_b in ("", "auto", "none") else float(raw_b)
            oct_v = int(self._lab_chd_oct or "3")
            gate_v = float(self._lab_chd_gate or "0.95")
            ts_v = self._harmony_active_time_sig()
            res = self.run_command(
                format_command(
                    "phrase.chords",
                    prog,
                    key=eff_key if self._lab_chd_use_local_key else None,
                    bars=bars_v,
                    octave=oct_v,
                    voicing=self._lab_chd_voicing,
                    gate=gate_v,
                    time_sig=ts_v if ts_v != "4/4" else None,
                ),
                ctx=ctx,
            )
            if res.ok and res.data.get("node"):
                pid = str(res.data["node"]["id"])
                bd = self._ensure_editable_lab_board(ctx)
                if bd is not None and pid != bd.id:
                    r2 = self.run_command(format_command("lab.add_block", bd.id, phrase=pid), ctx=ctx)
                    if r2.ok and r2.data.get("block_id"):
                        self._lab_selected_block_id = str(r2.data["block_id"])
                        self._lab_chd_wide = False
                        self._lab_right_tab = "fx"
                        self._render_studio(ctx)

        @nb.on_click("btn_lab_chd_update")
        def _on_lab_chd_update(ctx: Any) -> None:
            bd = self._active_lab_board()
            blk = self._lab_selected_block(bd)
            if blk is None:
                return
            spid = str(blk.get("phrase_id") or "")
            if spid not in self.controller.graph:
                return
            src = self.controller.graph.get(spid)
            if not (src.is_derived and getattr(src.origin, "command", "") == "phrase.chords"):
                ctx.toast("Selected block source is not a Chord phrase")
                return
            prog = self._lab_chd_prog.strip() or chord_presets_for_key(self._get_key())[0][1]
            raw_b = (self._lab_chd_bars or "auto").strip().lower()
            bars_v: float | str = "auto" if raw_b in ("", "auto", "none") else float(raw_b)
            ts_v = self._harmony_active_time_sig()
            self.run_command(
                format_command(
                    "phrase.edit_derivation",
                    spid,
                    progression=prog,
                    bars=bars_v,
                    octave=int(self._lab_chd_oct or "3"),
                    voicing=self._lab_chd_voicing,
                    gate=float(self._lab_chd_gate or "0.95"),
                    time_sig=ts_v,
                ),
                ctx=ctx,
            )

    def _harmony_meter_options(self) -> list[tuple[str, str]]:
        inh = self._harmony_inherited_time_sig()
        opts: list[tuple[str, str]] = [("auto", f"Auto {inh}")]
        for ts in TIME_SIG_PRESETS:
            opts.append((ts, ts))
        cur_m = str(self._lab_chd_meter or "auto").strip()
        if cur_m and cur_m != "auto" and not any(k == cur_m for k, _ in opts):
            opts.insert(1, (cur_m, cur_m))
        return opts

    def _harmony_common_dropdowns(self) -> tuple[list[tuple[str, str]], list[tuple[str, str]]]:
        mel_cands = self._harmony_melody_candidates()
        mel_opts: list[tuple[str, str]] = [("", "Melody: (none)")] + [
            (m.id, self._trunc(_display_name(m), 140.0, 9.0)) for m in mel_cands[:16]
        ]
        if self._lab_chd_mel_id and not any(k == self._lab_chd_mel_id for k, _ in mel_opts):
            self._lab_chd_mel_id = ""
        if not self._lab_chd_mel_id and mel_cands:
            self._lab_chd_mel_id = mel_cands[0].id

        ts_v = self._harmony_active_time_sig()
        prog_n = count_progression_bars(self._lab_chd_prog, time_sig=ts_v)
        prog_n_s = str(int(prog_n)) if isinstance(prog_n, int) or abs(float(prog_n) - round(float(prog_n))) < 1e-6 else f"{float(prog_n):.2f}".rstrip("0").rstrip(".")
        chd_bar_opts: list[tuple[str, str]] = [
            ("auto", f"Auto ({prog_n_s}b)"),
            ("1", "1 bar"), ("2", "2 bars"), ("3", "3 bars"), ("4", "4 bars"),
            ("5", "5 bars"), ("6", "6 bars"), ("7", "7 bars"), ("8", "8 bars"),
            ("10", "10 bars"), ("12", "12 bars"), ("16", "16 bars"),
        ]
        if self._lab_chd_bars and not any(k == self._lab_chd_bars for k, _ in chd_bar_opts):
            chd_bar_opts.append((self._lab_chd_bars, f"{self._lab_chd_bars} bars"))
        return mel_opts, chd_bar_opts

    def _render_lab_harmony_wide(
        self,
        ctx: Any,
        *,
        ix: float,
        iy: float,
        iw: float,
        max_y: float,
        sel_blk: dict[str, Any] | None,
    ) -> None:
        """Render spacious Wide Harmony Studio (up to 16 bars, 11–12 px text, rich substitute cards, `WRK-086`)."""
        nb = self.notebook
        sc = ctx.screen
        C = self.gesso.Color
        g = self.controller.graph
        cur_key = self._harmony_effective_key()
        mel_opts, chd_bar_opts = self._harmony_common_dropdowns()

        # === STEP 1: Wide Top Generation & Melody Bar ===
        s1_h = 68.0
        sc.rounded_rect(ix, iy, iw, s1_h, corner_radius=6.0, fill=C.from_hex(0x0B1222), border_width=1.0, border_color=C.from_hex(0x1E293B))
        mc_sum = mode_characteristic_summary(cur_key)
        lk_tag = " [Own Key]" if self._lab_chd_use_local_key else ""
        hdr1 = f"1 · Harmony Studio   ·   Key: {cur_key}{lk_tag}   ·   Meter: {self._harmony_active_time_sig()}" + (f"   ·   ◆ {mc_sum}" if mc_sum else "")
        sc.text(ix + 10.0, iy + 6.0, self._trunc(hdr1, iw - 20.0, 10.5, bold=True), font_size=10.5, bold=True, color=C.from_hex(0x34D399))

        ry = iy + 28.0
        prog_w = max(220.0, iw * 0.36)
        nb.text_input(
            "lab_chd_prog", "",
            value=self._lab_chd_prog,
            placeholder="I | V | vi | IV | I | V | vi | IV",
            rect=(ix + 10.0, ry, prog_w, 28.0),
        )
        bx = ix + 16.0 + prog_w
        nb.dropdown("lab_chd_section", "", _HARMONY_SECTION_OPTS, value=self._lab_chd_section, rect=(bx, ry, 92.0, 28.0))
        bx += 96.0
        nb.dropdown("lab_chd_spice", "", _HARMONY_SPICE_OPTS, value=self._lab_chd_spice, rect=(bx, ry, 68.0, 28.0))
        bx += 72.0
        nb.button("btn_lab_chd_gen", "✦ Gen", accent=C.from_hex(0x059669), rect=(bx, ry, 64.0, 28.0))
        bx += 68.0
        nb.button("btn_lab_chd_fill", "✦ Fill", accent=C.from_hex(0x0284C7), rect=(bx, ry, 62.0, 28.0))
        bx += 70.0
        rem_m = (ix + iw - 10.0) - bx
        if rem_m >= 260.0:
            nb.dropdown("lab_chd_mel_sel", "", mel_opts, value=self._lab_chd_mel_id, rect=(bx, ry, rem_m - 196.0, 28.0))
            nb.button("btn_lab_chd_from_mel", "♪ From Mel", accent=C.from_hex(0x7C3AED), rect=(ix + iw - 200.0, ry, 88.0, 28.0))
            nb.button("btn_lab_chd_read", "↓ Read Chords", accent=C.from_hex(0x0D9488), rect=(ix + iw - 108.0, ry, 98.0, 28.0))
        elif rem_m >= 165.0:
            nb.dropdown("lab_chd_mel_sel", "", mel_opts, value=self._lab_chd_mel_id, rect=(bx, ry, rem_m - 94.0, 28.0))
            nb.button("btn_lab_chd_from_mel", "♪ From Mel", accent=C.from_hex(0x7C3AED), rect=(ix + iw - 100.0, ry, 90.0, 28.0))

        cur_y = iy + s1_h + 8.0
        if bool(self._lab_chd_mod_open):
            cur_y = self._render_harmony_mod_bar(ctx, ix=ix, iy=cur_y, iw=iw)
        if bool(self._lab_chd_keys_open):
            cur_y = self._render_harmony_mini_keyboard(ctx, ix=ix, iy=cur_y, iw=iw)

        # === STEP 2: Up to 16 Color-Coded Chord Cards + `◀`/`▶` Reorder + `+ Bar` / `− Bar` ===
        raw_prog = self._lab_chd_prog.strip()
        slots = self._harmony_safe_analyze(raw_prog, cur_key)
        if slots:
            self._lab_chd_sel_slot = max(0, min(self._lab_chd_sel_slot, len(slots) - 1))
            self._lab_chd_pins = {i for i in self._lab_chd_pins if 0 <= i < len(slots)}
        else:
            self._lab_chd_sel_slot = 0
            self._lab_chd_pins.clear()

        ts_v = self._harmony_active_time_sig()
        tot_bt = count_progression_beats(raw_prog, time_sig=ts_v) if raw_prog else 0.0
        tot_bars = count_progression_bars(raw_prog, time_sig=ts_v) if raw_prog else 0
        bars_lbl = str(int(tot_bars)) if isinstance(tot_bars, int) or abs(float(tot_bars) - round(float(tot_bars))) < 1e-6 else f"{float(tot_bars):.2f}".rstrip("0").rstrip(".")
        bt_lbl = str(int(round(tot_bt))) if abs(tot_bt - round(tot_bt)) < 1e-6 else f"{tot_bt:.2f}".rstrip("0").rstrip(".")
        sc.text(
            ix + 2.0, cur_y + 3.0,
            f"2 · Chord Cards ({len(slots)} chords · {bt_lbl} beats / {bars_lbl} bars — click to hear, resize, reorder or swap)",
            font_size=10.5, bold=True, color=C.from_hex(0x38BDF8),
        )
        nb.button("btn_lab_chd_move_left", "◀", accent=C.from_hex(0x334155), rect=(ix + iw - 194.0, cur_y, 28.0, 22.0))
        nb.button("btn_lab_chd_move_right", "▶", accent=C.from_hex(0x334155), rect=(ix + iw - 162.0, cur_y, 28.0, 22.0))
        nb.button("btn_lab_chd_del_bar", "− Bar", accent=C.from_hex(0x334155), rect=(ix + iw - 126.0, cur_y, 58.0, 22.0))
        nb.button("btn_lab_chd_add_bar", "+ Bar", accent=C.from_hex(0x059669), rect=(ix + iw - 64.0, cur_y, 64.0, 22.0))
        cur_y += 26.0

        vis_slots = slots[:_MAX_CHORD_CARDS_WIDE]
        if vis_slots:
            cols = min(8, max(4, len(vis_slots))) if len(vis_slots) > 4 else max(1, len(vis_slots))
            cw = (iw - (cols - 1) * 6.0) / float(cols)
            ch = 44.0
            for si, sl in enumerate(vis_slots):
                row_i = si // cols
                col_i = si % cols
                cx_c = ix + col_i * (cw + 6.0)
                cy_c = cur_y + row_i * (ch + 6.0)
                fcol = FUNCTION_COLORS.get(sl.function, 0x38BDF8)
                is_sel = si == self._lab_chd_sel_slot
                is_pin = si in self._lab_chd_pins
                pin_pfx = "★ " if is_pin else ""
                card_lbl = f"{pin_pfx}{sl.token}" if sl.sounding_name == sl.token else f"{pin_pfx}{sl.token} · {sl.sounding_name}"
                nb.button(
                    f"btn_lab_chd_slot_{si}",
                    self._trunc(card_lbl, cw - 12.0, 10.5),
                    accent=C.from_hex(fcol if is_sel else 0x131D33),
                    rect=(cx_c, cy_c, cw, ch),
                )
                sc.rounded_rect(cx_c + 1.0, cy_c + 1.0, cw - 2.0, 3.5, corner_radius=1.5, fill=C.from_hex(0xA855F7 if sl.is_modulation else fcol))
                if sl.is_modulation:
                    sc.rounded_rect(cx_c, cy_c, cw, ch, corner_radius=5.0, fill=C(0, 0, 0, 0), border_width=1.6, border_color=C.from_hex(0xA855F7))
                if is_sel:
                    sc.rounded_rect(cx_c, cy_c, cw, ch, corner_radius=5.0, fill=C(0, 0, 0, 0), border_width=1.8, border_color=C.from_hex(0xF8FAFC))
                dur_tag = _fmt_beats_short(sl.dur_beats)
                is_custom_dur = abs(float(sl.dur_beats) - beats_per_bar(ts_v)) > 1e-4
                if sl.is_modulation and sl.slot_key:
                    mk_parts = sl.slot_key.split()
                    mk_short = f"→{mk_parts[0]} {mk_parts[1][:3]}" if len(mk_parts) >= 2 else f"→{sl.slot_key}"
                    bot_lbl = mk_short
                    bot_col = 0xF8FAFC if is_sel else 0xC084FC
                else:
                    bot_lbl = f"#{si + 1} · {dur_tag}"
                    bot_col = (0xFDE68A if is_custom_dur else 0xF8FAFC) if is_sel else (0xFBBF24 if is_custom_dur else 0x64748B)
                sc.text(
                    cx_c + 6.0, cy_c + ch - 13.0,
                    self._trunc(bot_lbl, cw - 24.0, 8.2, mono=True),
                    font_size=8.2, mono=True, bold=is_custom_dur or is_sel or sl.is_modulation,
                    color=C.from_hex(bot_col),
                )
                sc.text(
                    cx_c + cw - 14.0, cy_c + ch - 13.0,
                    FUNCTION_SHORT.get(sl.function, "·"),
                    font_size=8.8, mono=True, bold=True, color=C.from_hex(0xF8FAFC if is_sel else fcol),
                )
            rows_used = (len(vis_slots) + cols - 1) // cols
            cur_y += rows_used * (ch + 6.0) + 2.0
        else:
            chd_presets = chord_presets_for_key(cur_key)
            pw_c = (iw - 12.0) / 3.0
            for _pi, (_pbtn, (_plbl, _pprog)) in enumerate(zip(("btn_lab_chd_p1", "btn_lab_chd_p2", "btn_lab_chd_p3"), chd_presets)):
                nb.button(_pbtn, _plbl, accent=C.from_hex(0x1E293B), rect=(ix + (pw_c + 6.0) * _pi, cur_y, pw_c, 28.0))
            cur_y += 34.0

        # Chord function legend strip
        lx = ix + 2.0
        for fkey, flbl in (("tonic", "● Home (T)"), ("subdominant", "● Travel (S)"), ("dominant", "● Tension (D)"), ("modal_color", "● Modal Color (M)"), ("borrowed", "● Borrowed (B)")):
            sc.text(lx, cur_y, flbl, font_size=9.2, mono=True, bold=True, color=C.from_hex(FUNCTION_COLORS[fkey]))
            lx += len(flbl) * 6.0 + 16.0
        cur_y += 17.0

        # === Large, Readable "Why This Chord?" Card ===
        if slots:
            sel_sl = slots[self._lab_chd_sel_slot]
            fcol = FUNCTION_COLORS.get(sel_sl.function, 0x38BDF8)
            why_h = 74.0
            sc.rounded_rect(ix, cur_y, iw, why_h, corner_radius=6.0, fill=C.from_hex(0x090F1C), border_width=1.1, border_color=C.from_hex(0x1E293B))
            sc.rounded_rect(ix, cur_y + 2.0, 4.5, why_h - 4.0, corner_radius=2.0, fill=C.from_hex(fcol))
            fit_tag = f"   ·   Melody fit {int(round(self._lab_chd_last_fit * 100))}%" if self._lab_chd_last_fit is not None else ""
            dur_s = _fmt_beats_short(sel_sl.dur_beats)
            sk_tag = f" · {sel_sl.slot_key}" if (sel_sl.slot_key and sel_sl.slot_key.lower() != cur_key.lower()) else ""
            hdr_s = f"Chord #{self._lab_chd_sel_slot + 1} ({dur_s}{sk_tag}):  {sel_sl.token} → {sel_sl.sounding_name}   ·   {sel_sl.role_label}   (Tension {int(round(sel_sl.tension * 100))}%){fit_tag}"
            # Right side: Beat-length selector (`Len: 1b 2b 3b 4b 6b 8b`) + Pin button
            pin_x = ix + iw - 98.0
            dur_bw = 32.0
            dur_gap = 4.0
            dur_row_w = len(_CHORD_DUR_OPTS) * (dur_bw + dur_gap) - dur_gap
            dur_x0 = pin_x - dur_row_w - 14.0
            sc.text(ix + 12.0, cur_y + 8.0, self._trunc(hdr_s, max(180.0, dur_x0 - ix - 52.0), 12.0, bold=True), font_size=12.0, bold=True, color=C.from_hex(fcol))
            sc.text(dur_x0 - 34.0, cur_y + 12.0, "Len:", font_size=9.6, mono=True, bold=True, color=C.from_hex(0x94A3B8))
            for di, (dbtn_id, dval, dlbl) in enumerate(_CHORD_DUR_OPTS):
                is_cur_d = abs(float(sel_sl.dur_beats) - dval) < 1e-4
                nb.button(
                    dbtn_id,
                    dlbl,
                    accent=C.from_hex(0x0284C7 if is_cur_d else 0x1E293B),
                    rect=(dur_x0 + di * (dur_bw + dur_gap), cur_y + 7.0, dur_bw, 24.0),
                )
            is_pinned = self._lab_chd_sel_slot in self._lab_chd_pins
            nb.button(
                "btn_lab_chd_pin",
                "★ Pinned" if is_pinned else "☆ Pin Bar",
                accent=C.from_hex(0xD97706 if is_pinned else 0x1E293B),
                rect=(pin_x, cur_y + 7.0, 88.0, 24.0),
            )
            w_lines = _wrap_lines(sel_sl.explanation, max(52, int((iw - 30.0) // 7.2)), max_lines=2)
            for li, ltxt in enumerate(w_lines):
                sc.text(ix + 12.0, cur_y + 31.0 + li * 18.0, ltxt, font_size=12.0, color=C.from_hex(0xF1F5F9 if li == 0 else 0xCBD5E1))
            cur_y += why_h + 10.0

            # === Rich 2-Column Substitute Cards + Explicit Color Legend ===
            subs = self._harmony_safe_subs(raw_prog, self._lab_chd_sel_slot, cur_key)
            self._lab_chd_last_subs = subs
            sc.text(ix + 2.0, cur_y, "Swap & Hear Substitutes:", font_size=10.6, bold=True, color=C.from_hex(0xE2E8F0))
            slx = ix + 174.0
            for ck, clbl in (
                ("functional", "● Functional (same role)"),
                ("modal_color", "● Modal Color"),
                ("borrowed", "● Borrowed (other key)"),
                ("extension", "● Extension (7/9/sus)"),
            ):
                if slx + len(clbl) * 6.0 < ix + iw:
                    sc.text(slx, cur_y + 1.0, clbl, font_size=9.4, mono=True, bold=True, color=C.from_hex(_SUB_CAT_BRIGHT[ck]))
                    slx += len(clbl) * 6.0 + 14.0
            cur_y += 20.0

            if subs:
                col_w2 = (iw - 8.0) / 2.0
                sub_h = 36.0
                for sub_i, sub in enumerate(subs[:_MAX_SUB_BUTTONS]):
                    sr = sub_i // 2
                    scol = sub_i % 2
                    sx_b = ix + scol * (col_w2 + 8.0)
                    sy_b = cur_y + sr * (sub_h + 6.0)
                    if sy_b + sub_h > max_y - 46.0:
                        break
                    cat_tag = _SUB_CAT_LABELS.get(sub.category, sub.category)
                    chd_s = sub.token if sub.sounding_name == sub.token else f"{sub.token} ({sub.sounding_name})"
                    row_lbl = f"{chd_s}  [{cat_tag}]  —  {sub.explanation}"
                    nb.button(
                        f"btn_lab_chd_sub_{sub_i}",
                        self._trunc(row_lbl, col_w2 - 24.0, 11.4),
                        accent=C.from_hex(_SUB_CAT_COLORS.get(sub.category, 0x334155)),
                        rect=(sx_b, sy_b, col_w2, sub_h),
                    )
                sub_rows = (min(len(subs), _MAX_SUB_BUTTONS) + 1) // 2
                cur_y += sub_rows * (sub_h + 6.0) + 4.0
        else:
            self._lab_chd_last_subs = []

        # === STEP 3: Bottom Meter, Voicing, Hear & Drop Strip ===
        fy = max(cur_y + 4.0, max_y - 36.0)
        sc.rounded_rect(ix, fy - 4.0, iw, 38.0, corner_radius=6.0, fill=C.from_hex(0x0B1222), border_width=1.0, border_color=C.from_hex(0x1E293B))
        tight_f = iw < 860.0
        mw_f = 68.0 if tight_f else 78.0
        bw_f = 74.0 if tight_f else 88.0
        ow_f = 58.0 if tight_f else 66.0
        vw_f = 82.0 if tight_f else 94.0
        gw_f = 74.0 if tight_f else 84.0
        fx = ix + 8.0
        nb.dropdown("lab_chd_meter", "", self._harmony_meter_options(), value=self._lab_chd_meter, rect=(fx, fy + 2.0, mw_f, 26.0))
        fx += mw_f + 5.0
        nb.dropdown("lab_chd_bars", "", chd_bar_opts, value=self._lab_chd_bars, rect=(fx, fy + 2.0, bw_f, 26.0))
        fx += bw_f + 5.0
        nb.dropdown("lab_chd_oct", "", [("2", "Oct 2"), ("3", "Oct 3"), ("4", "Oct 4"), ("5", "Oct 5")], value=self._lab_chd_oct, rect=(fx, fy + 2.0, ow_f, 26.0))
        fx += ow_f + 5.0
        nb.dropdown(
            "lab_chd_voicing", "",
            [("smooth", "Smooth VL"), ("close", "Close"), ("open", "Open"), ("drop2", "Drop2"), ("shell", "Shell"), ("power", "Power"), ("spread", "Spread")],
            value=self._lab_chd_voicing,
            rect=(fx, fy + 2.0, vw_f, 26.0),
        )
        fx += vw_f + 5.0
        nb.dropdown(
            "lab_chd_gate", "",
            [("0.5", "Gate 0.50"), ("0.8", "Gate 0.80"), ("0.95", "Gate 0.95"), ("1", "Gate 1.00")],
            value=self._lab_chd_gate,
            rect=(fx, fy + 2.0, gw_f, 26.0),
        )
        is_hr = bool(self.is_playing and self._lab_chd_hearing)
        sel_src = g.get(str(sel_blk["phrase_id"])) if (sel_blk and str(sel_blk.get("phrase_id")) in g) else None
        can_upd = sel_src is not None and sel_src.is_derived and getattr(sel_src.origin, "command", "") == "phrase.chords"
        upd_w = 104.0 if tight_f else 118.0
        drp_w = 112.0 if tight_f else 128.0
        hr_w = 114.0 if tight_f else 132.0
        rx_f = ix + iw - 8.0
        if can_upd:
            nb.button("btn_lab_chd_update", "↻ Update Chords", accent=C.from_hex(0x0284C7), rect=(rx_f - upd_w, fy + 2.0, upd_w, 26.0))
            rx_f -= upd_w + 5.0
        nb.button("btn_lab_chd_create", "✦ Drop on Board", accent=C.from_hex(0x10B981), rect=(rx_f - drp_w, fy + 2.0, drp_w, 26.0))
        rx_f -= drp_w + 5.0
        nb.button("btn_lab_chd_hear", "■ Stop" if is_hr else "▶ Hear Progression", accent=C.from_hex(0xEF4444 if is_hr else 0x0EA5E9), rect=(rx_f - hr_w, fy + 2.0, hr_w, 26.0))

    def _render_lab_harmony_tab(
        self,
        ctx: Any,
        *,
        ix: float,
        iy: float,
        iw: float,
        max_y: float,
        sel_blk: dict[str, Any] | None,
    ) -> None:
        """Render the Compact or Wide 3-step Harmony Studio inside `ƒ Lab` (`WRK-083` / `WRK-085` / `WRK-086`)."""
        self._ensure_harmony_ui_state()
        if not self.is_playing:
            self._lab_chd_hearing = False
        if iw >= 480.0:
            self._render_lab_harmony_wide(ctx, ix=ix, iy=iy, iw=iw, max_y=max_y, sel_blk=sel_blk)
            return

        nb = self.notebook
        sc = ctx.screen
        C = self.gesso.Color
        g = self.controller.graph
        cur_key = self._harmony_effective_key()
        mel_opts, chd_bar_opts = self._harmony_common_dropdowns()

        # === STEP 1: Generate or Fit Melody + `→ Mod` + `⇄ Wide` button ===
        s1_h = 88.0
        sc.rounded_rect(ix - 2.0, iy - 1.0, iw + 4.0, s1_h, corner_radius=6.0, fill=C.from_hex(0x0B1222), border_width=0.9, border_color=C.from_hex(0x1E293B))
        sc.text(ix + 3.0, iy + 3.0, "1 · Generate", font_size=9.0, bold=True, color=C.from_hex(0x34D399))
        nb.button("btn_lab_chd_mod_open", "→ Mod", accent=C.from_hex(0x7C3AED), rect=(ix + iw - 108.0, iy + 1.0, 48.0, 17.0))
        nb.button("btn_lab_chd_wide", "⇄ Wide", accent=C.from_hex(0x0284C7), rect=(ix + iw - 56.0, iy + 1.0, 56.0, 17.0))
        nb.text_input(
            "lab_chd_prog", "",
            value=self._lab_chd_prog,
            placeholder="I | V | vi | IV  or  vi | ? | ? | V",
            rect=(ix + 2.0, iy + 20.0, iw - 4.0, 21.0),
        )
        ry1 = iy + 43.0
        nb.dropdown("lab_chd_section", "", _HARMONY_SECTION_OPTS, value=self._lab_chd_section, rect=(ix + 2.0, ry1, 74.0, 20.0))
        nb.dropdown("lab_chd_spice", "", _HARMONY_SPICE_OPTS, value=self._lab_chd_spice, rect=(ix + 79.0, ry1, 52.0, 20.0))
        nb.button("btn_lab_chd_gen", "✦ Gen", accent=C.from_hex(0x059669), rect=(ix + 134.0, ry1, 48.0, 20.0))
        nb.button("btn_lab_chd_fill", "✦ Fill", accent=C.from_hex(0x0284C7), rect=(ix + 185.0, ry1, iw - 187.0, 20.0))

        ry2 = iy + 65.0
        nb.dropdown("lab_chd_mel_sel", "", mel_opts, value=self._lab_chd_mel_id, rect=(ix + 2.0, ry2, iw - 118.0, 20.0))
        nb.button("btn_lab_chd_from_mel", "♪ Mel", accent=C.from_hex(0x7C3AED), rect=(ix + iw - 113.0, ry2, 52.0, 20.0))
        nb.button("btn_lab_chd_read", "↓ Read", accent=C.from_hex(0x0D9488), rect=(ix + iw - 58.0, ry2, 56.0, 20.0))

        # === STEP 2: Click Chords to Hear, Reorder, Pin & Swap + `+` / `−` Bar ===
        cur_y = iy + s1_h + 4.0
        raw_prog = self._lab_chd_prog.strip()
        slots = self._harmony_safe_analyze(raw_prog, cur_key)
        if slots:
            self._lab_chd_sel_slot = max(0, min(self._lab_chd_sel_slot, len(slots) - 1))
            self._lab_chd_pins = {i for i in self._lab_chd_pins if 0 <= i < len(slots)}
        else:
            self._lab_chd_sel_slot = 0
            self._lab_chd_pins.clear()

        ts_v = self._harmony_active_time_sig()
        bpb_v = beats_per_bar(ts_v)
        tot_bars_c = count_progression_bars(raw_prog, time_sig=ts_v) if raw_prog else 0
        bars_c_s = str(int(tot_bars_c)) if isinstance(tot_bars_c, int) or abs(float(tot_bars_c) - round(float(tot_bars_c))) < 1e-6 else f"{float(tot_bars_c):.2f}".rstrip("0").rstrip(".")
        sc.text(ix + 1.0, cur_y + 2.0, f"2 · Chords ({len(slots)} · {bars_c_s}b)", font_size=8.6, bold=True, color=C.from_hex(0x38BDF8))
        nb.button("btn_lab_chd_move_left", "◀", accent=C.from_hex(0x334155), rect=(ix + iw - 86.0, cur_y, 19.0, 17.0))
        nb.button("btn_lab_chd_move_right", "▶", accent=C.from_hex(0x334155), rect=(ix + iw - 65.0, cur_y, 19.0, 17.0))
        nb.button("btn_lab_chd_del_bar", "−", accent=C.from_hex(0x334155), rect=(ix + iw - 43.0, cur_y, 19.0, 17.0))
        nb.button("btn_lab_chd_add_bar", "+", accent=C.from_hex(0x059669), rect=(ix + iw - 21.0, cur_y, 21.0, 17.0))
        cur_y += 20.0

        vis_slots = slots[:_MAX_CHORD_CARDS_COMPACT]
        if vis_slots:
            cols = min(4, max(1, len(vis_slots)))
            cw = (iw - (cols - 1) * 4.0) / float(cols)
            ch = 29.0
            for si, sl in enumerate(vis_slots):
                row_i = si // 4
                col_i = si % 4
                cx_c = ix + col_i * (cw + 4.0)
                cy_c = cur_y + row_i * (ch + 3.0)
                fcol = FUNCTION_COLORS.get(sl.function, 0x38BDF8)
                is_sel = si == self._lab_chd_sel_slot
                is_pin = si in self._lab_chd_pins
                pin_pfx = "★" if is_pin else ""
                f_pip = FUNCTION_SHORT.get(sl.function, "·")
                card_lbl = f"{pin_pfx}{sl.token}" if sl.sounding_name == sl.token else f"{pin_pfx}{sl.token}·{sl.sounding_name}"
                nb.button(
                    f"btn_lab_chd_slot_{si}",
                    self._trunc(card_lbl, cw - 6.0, 8.2),
                    accent=C.from_hex(fcol if is_sel else 0x131D33),
                    rect=(cx_c, cy_c, cw, ch),
                )
                sc.rounded_rect(cx_c + 1.0, cy_c + 1.0, cw - 2.0, 3.0, corner_radius=1.5, fill=C.from_hex(fcol))
                if is_sel:
                    sc.rounded_rect(cx_c, cy_c, cw, ch, corner_radius=4.0, fill=C(0, 0, 0, 0), border_width=1.4, border_color=C.from_hex(0xF8FAFC))
                is_custom_d = abs(float(sl.dur_beats) - bpb_v) > 1e-4
                if is_custom_d:
                    sc.text(cx_c + 4.0, cy_c + ch - 11.0, _fmt_beats_short(sl.dur_beats), font_size=7.4, mono=True, bold=True, color=C.from_hex(0xFDE68A if is_sel else 0xFBBF24))
                sc.text(cx_c + cw - 10.0, cy_c + ch - 11.0, f_pip, font_size=7.4, mono=True, bold=True, color=C.from_hex(0xF8FAFC if is_sel else fcol))
            rows_used = (len(vis_slots) + 3) // 4
            cur_y += rows_used * (ch + 3.0) + 2.0
            if len(slots) > _MAX_CHORD_CARDS_COMPACT:
                sc.text(ix + 2.0, cur_y, f"+{len(slots) - _MAX_CHORD_CARDS_COMPACT} more bars — click ⇄ Wide to edit all!", font_size=8.6, mono=True, bold=True, color=C.from_hex(0xFBBF24))
                cur_y += 13.0
        else:
            chd_presets = chord_presets_for_key(cur_key)
            pw_c = (iw - 8.0) / 3.0
            for _pi, (_pbtn, (_plbl, _pprog)) in enumerate(zip(("btn_lab_chd_p1", "btn_lab_chd_p2", "btn_lab_chd_p3"), chd_presets)):
                nb.button(_pbtn, _plbl, accent=C.from_hex(0x1E293B), rect=(ix + (pw_c + 4.0) * _pi, cur_y, pw_c, 22.0))
            cur_y += 26.0

        # Readable `10.8 px` fixed-height "Why?" Explanation Box (zero layout jump between slots)
        if slots:
            sel_sl = slots[self._lab_chd_sel_slot]
            fcol = FUNCTION_COLORS.get(sel_sl.function, 0x38BDF8)
            w_lines = _wrap_lines(sel_sl.explanation, 28, max_lines=3)
            why_h = 76.0
            sc.rounded_rect(ix, cur_y, iw, why_h, corner_radius=5.0, fill=C.from_hex(0x090F1C), border_width=1.0, border_color=C.from_hex(0x1E293B))
            sc.rounded_rect(ix, cur_y + 2.0, 3.5, why_h - 4.0, corner_radius=1.5, fill=C.from_hex(fcol))
            fit_tag = f" · {int(round(self._lab_chd_last_fit * 100))}%" if self._lab_chd_last_fit is not None else ""
            hdr_s = f"#{self._lab_chd_sel_slot + 1} {sel_sl.token}→{sel_sl.sounding_name} · {sel_sl.role_label}{fit_tag}"
            sc.text(ix + 7.0, cur_y + 4.0, self._trunc(hdr_s, iw - 62.0, 10.2, bold=True), font_size=10.2, bold=True, color=C.from_hex(fcol))
            is_pinned = self._lab_chd_sel_slot in self._lab_chd_pins
            nb.button(
                "btn_lab_chd_pin",
                "★ Pin" if is_pinned else "☆ Pin",
                accent=C.from_hex(0xD97706 if is_pinned else 0x1E293B),
                rect=(ix + iw - 54.0, cur_y + 2.0, 51.0, 19.0),
            )
            for li, ltxt in enumerate(w_lines):
                sc.text(ix + 7.0, cur_y + 24.0 + li * 15.5, self._trunc(ltxt, iw - 12.0, 10.8), font_size=10.8, color=C.from_hex(0xF1F5F9 if li == 0 else 0xCBD5E1))
            cur_y += why_h + 4.0

            # 1-Click Beat Duration Row (`Len: 1b 2b 3b 4b 6b 8b`, `WRK-087`)
            sc.text(ix + 1.0, cur_y + 4.0, "Len:", font_size=8.6, mono=True, bold=True, color=C.from_hex(0x94A3B8))
            d_x0 = ix + 28.0
            d_gap = 3.0
            d_bw = (iw - 28.0 - (len(_CHORD_DUR_OPTS) - 1) * d_gap) / float(len(_CHORD_DUR_OPTS))
            for di, (dbtn_id, dval, dlbl) in enumerate(_CHORD_DUR_OPTS):
                is_cur_d = abs(float(sel_sl.dur_beats) - dval) < 1e-4
                nb.button(
                    dbtn_id,
                    dlbl,
                    accent=C.from_hex(0x0284C7 if is_cur_d else 0x1E293B),
                    rect=(d_x0 + di * (d_bw + d_gap), cur_y, d_bw, 18.0),
                )
            cur_y += 22.0

            # Explicit Substitute Color Legend + 1-Click Auditioned Substitutes
            subs = self._harmony_safe_subs(raw_prog, self._lab_chd_sel_slot, cur_key)
            self._lab_chd_last_subs = subs
            if subs and (cur_y + 56.0 <= max_y - 96.0):
                lx = ix + 1.0
                for ck, clbl in (("functional", "●Func"), ("modal_color", "●Mode"), ("borrowed", "●Borr"), ("extension", "●Ext")):
                    sc.text(lx, cur_y, clbl, font_size=9.2, mono=True, bold=True, color=C.from_hex(_SUB_CAT_BRIGHT[ck]))
                    lx += 60.0
                cur_y += 14.0
                sw3 = (iw - 8.0) / 3.0
                for sub_i, sub in enumerate(subs[:_MAX_SUB_BUTTONS]):
                    sr = sub_i // 3
                    scol = sub_i % 3
                    sx_b = ix + scol * (sw3 + 4.0)
                    sy_b = cur_y + sr * 21.0
                    full_sub = sub.token if sub.sounding_name == sub.token else f"{sub.token}·{sub.sounding_name}"
                    lbl_sub = full_sub if len(full_sub) <= 8 else sub.sounding_name
                    nb.button(
                        f"btn_lab_chd_sub_{sub_i}",
                        self._trunc(lbl_sub, sw3 - 8.0, 8.4),
                        accent=C.from_hex(_SUB_CAT_COLORS.get(sub.category, 0x334155)),
                        rect=(sx_b, sy_b, sw3, 18.5),
                    )
                sub_rows = (min(len(subs), _MAX_SUB_BUTTONS) + 2) // 3
                cur_y += sub_rows * 21.0 + 4.0
        else:
            self._lab_chd_last_subs = []

        # === STEP 3: Meter, Voicing, Instant `▶ Hear` & Drop on Board ===
        hw = (iw - 6.0) / 2.0
        mw_c = 76.0
        ow_c = 62.0
        bw_c = max(62.0, iw - mw_c - ow_c - 8.0)
        nb.dropdown("lab_chd_meter", "", self._harmony_meter_options(), value=self._lab_chd_meter, rect=(ix, cur_y, mw_c, 21.0))
        nb.dropdown("lab_chd_bars", "", chd_bar_opts, value=self._lab_chd_bars, rect=(ix + mw_c + 4.0, cur_y, bw_c, 21.0))
        nb.dropdown("lab_chd_oct", "", [("2", "Oct 2"), ("3", "Oct 3"), ("4", "Oct 4"), ("5", "Oct 5")], value=self._lab_chd_oct, rect=(ix + mw_c + bw_c + 8.0, cur_y, ow_c, 21.0))
        cur_y += 24.0
        nb.dropdown(
            "lab_chd_voicing", "",
            [("smooth", "Smooth VL"), ("close", "Close"), ("open", "Open"), ("drop2", "Drop2"), ("shell", "Shell"), ("power", "Power"), ("spread", "Spread")],
            value=self._lab_chd_voicing,
            rect=(ix, cur_y, hw, 21.0),
        )
        nb.dropdown(
            "lab_chd_gate", "",
            [("0.5", "Gate 0.50"), ("0.8", "Gate 0.80"), ("0.95", "Gate 0.95"), ("1", "Gate 1.00")],
            value=self._lab_chd_gate,
            rect=(ix + hw + 6.0, cur_y, hw, 21.0),
        )
        cur_y += 25.0
        hear_w = 72.0
        is_hr = bool(self.is_playing and self._lab_chd_hearing)
        nb.button("btn_lab_chd_hear", "■ Stop" if is_hr else "▶ Hear", accent=C.from_hex(0xEF4444 if is_hr else 0x0EA5E9), rect=(ix, cur_y, hear_w, 24.0))
        nb.button("btn_lab_chd_create", "✦ Drop on Board", accent=C.from_hex(0x10B981), rect=(ix + hear_w + 5.0, cur_y, iw - hear_w - 5.0, 24.0))
        cur_y += 27.0
        sel_src = g.get(str(sel_blk["phrase_id"])) if (sel_blk and str(sel_blk.get("phrase_id")) in g) else None
        can_upd_chd = sel_src is not None and sel_src.is_derived and getattr(sel_src.origin, "command", "") == "phrase.chords"
        if can_upd_chd and (cur_y + 22.0 <= max_y):
            nb.button("btn_lab_chd_update", "↻ Update Selected Chords", accent=C.from_hex(0x0284C7), rect=(ix, cur_y, iw, 22.0))

    # --- Piano Roll Harmonic Tone-Role Distinction (`SPEC-081` / `WRK-083`) ---

    def _draw_pr_key_rail_modal_pip(
        self,
        sc: Any,
        C: Any,
        *,
        px: float,
        ry: float,
        row_h: float,
        pitch: int,
        key_str: str,
        drum_lbl: str | None,
    ) -> None:
        """Draw crisp left-edge Tonic (sky) & Modal Characteristic Color (cyan) pips on Piano Roll key rail."""
        if drum_lbl:
            return
        try:
            k_pc, mode = parse_key_signature(key_str)
        except Exception:
            return
        pc = int(pitch) % 12
        if pc == k_pc:
            sc.rounded_rect(px + 1.0, ry + 1.0, 3.0, max(2.0, row_h - 3.0), corner_radius=1.0, fill=C.from_hex(0x38BDF8))
        elif mode not in ("major", "minor") and pc in modal_characteristic_pcs(key_str):
            sc.rounded_rect(px + 1.0, ry + 1.0, 3.5, max(2.0, row_h - 3.0), corner_radius=1.0, fill=C.from_hex(0x22D3EE))

    def _draw_pr_mask_tone_roles(
        self,
        sc: Any,
        C: Any,
        *,
        mask_node: Node,
        key_str: str,
        grid_x: float,
        grid_y0: float,
        grid_w: float,
        row_h: float,
        px: float,
        pw: float,
        total_beats: float,
        visible_rows: int,
    ) -> tuple[list[dict[str, Any]], float]:
        """Paint Root, Chord Tone, Modal Color, and Tension rows for active Phrase Mask (`SPEC-081` / `BUG-107`)."""
        cache = getattr(self, "_pr_mask_enriched_cache", None)
        if cache is None:
            cache = {}
            self._pr_mask_enriched_cache = cache
        m_ckey = (mask_node.id, mask_node.content_hash, key_str)
        hit = cache.get(m_ckey)
        if hit is not None:
            enriched_spans, m_total = hit
        else:
            m_spans, m_total = compute_phrase_mask_spans(mask_node.payload)
            if not m_spans or m_total <= 0.0:
                return [], 0.0
            enriched_spans = []
            m_kcs = mask_node.payload.get("key_changes") or ()
            m_bpb = max(0.25, beats_per_bar(str(mask_node.payload.get("time_sig") or "4/4")))
            for sp in m_spans:
                ep = dict(sp)
                rpc = infer_chord_root_pc(sorted(sp.get("pitches") or ()))
                ep["root_pc"] = rpc
                if m_kcs:
                    b0 = max(0, int(math.floor((float(sp["start_beat"]) + 1e-4) / m_bpb)))
                    sp_key = resolve_key_at_bar(b0, key_str, m_kcs)
                else:
                    sp_key = key_str
                ep["span_key"] = sp_key
                ep["pc_roles"] = tuple(
                    classify_pitch_tone_role(pc, key=sp_key, chord_pcs=sp["pcs"], chord_root_pc=rpc)
                    for pc in range(12)
                )
                enriched_spans.append(ep)
            if len(cache) >= 32:
                cache.clear()
            cache[m_ckey] = (enriched_spans, m_total)

        if not enriched_spans or m_total <= 0.0:
            return [], 0.0
        vis_start_b = max(0.0, self.pr_left_beat)
        vis_end_b = min(total_beats, self.pr_left_beat + grid_w / max(10.0, self.pr_px_per_beat) + 1.0)
        k_start = max(0, int(math.floor(vis_start_b / m_total)))
        k_end = int(math.ceil(vis_end_b / m_total))

        root_exact = C(16, 185, 129, 118)
        root_oct = C(16, 185, 129, 76)
        root_bdr = C(110, 231, 183, 175)
        chd_exact = C(52, 211, 153, 86)
        chd_oct = C(16, 185, 129, 44)
        chd_bdr = C(110, 231, 183, 120)
        mod_fill = C(6, 182, 212, 54)
        mod_bdr = C(34, 211, 238, 125)
        ten_fill = C(245, 158, 11, 28)

        for k_rep in range(k_start, k_end + 1):
            off_b = k_rep * m_total
            if off_b >= total_beats - 1e-4:
                break
            for sp in enriched_spans:
                s_b = off_b + float(sp["start_beat"])
                e_b = min(total_beats, off_b + float(sp["end_beat"]))
                if e_b <= vis_start_b or s_b >= vis_end_b:
                    continue
                mx0 = max(grid_x, grid_x + (s_b - self.pr_left_beat) * self.pr_px_per_beat)
                mx1 = min(px + pw, grid_x + (e_b - self.pr_left_beat) * self.pr_px_per_beat)
                mw_s = mx1 - mx0
                if mw_s <= 1.0:
                    continue
                exact_ps = sp["pitches"]
                pc_roles = sp["pc_roles"]
                for r in range(visible_rows):
                    pitch = self.pr_top_pitch - r
                    role = pc_roles[pitch % 12]
                    if role == "outside":
                        continue
                    ry = grid_y0 + r * row_h
                    is_exact = pitch in exact_ps
                    if role == "root":
                        fill_c = root_exact if is_exact else root_oct
                        bdr_w, bdr_c = (1.0 if is_exact else 0.6), root_bdr
                    elif role == "chord_tone":
                        fill_c = chd_exact if is_exact else chd_oct
                        bdr_w, bdr_c = (0.8 if is_exact else 0.0), chd_bdr
                    elif role == "modal_color":
                        fill_c = mod_fill
                        bdr_w, bdr_c = 0.7, mod_bdr
                    else:
                        fill_c = ten_fill
                        bdr_w, bdr_c = 0.0, C(0, 0, 0, 0)
                    sc.rounded_rect(
                        mx0 + 0.5, ry + 0.5, max(2.0, mw_s - 1.0), max(2.0, row_h - 2.0),
                        corner_radius=2.0,
                        fill=fill_c,
                        border_width=bdr_w,
                        border_color=bdr_c,
                    )
        return enriched_spans, m_total

    def _pr_note_tone_role(
        self,
        *,
        enriched_spans: Sequence[Mapping[str, Any]],
        mask_total: float,
        start_beat: float,
        pitch: int,
        key_str: str,
    ) -> str | None:
        """Resolve exact tone role (`root|chord_tone|modal_color|tension|outside`) for a placed note."""
        if not enriched_spans or mask_total <= 0.0:
            return None
        t = float(start_beat) % mask_total
        for sp in enriched_spans:
            if float(sp["start_beat"]) - 1e-4 <= t < float(sp["end_beat"]) - 1e-4:
                return classify_pitch_tone_role(
                    pitch,
                    key=key_str,
                    chord_pcs=sp["pcs"],
                    chord_root_pc=sp.get("root_pc"),
                )
        return None

    def _draw_pr_tone_role_legend(
        self,
        sc: Any,
        C: Any,
        *,
        px: float,
        py: float,
        pw: float,
        grid_y0: float,
        mask_active: bool,
        key_str: str,
    ) -> None:
        """Draw a compact unobtrusive harmonic tone-role legend pill on the Piano Roll ruler bar."""
        if mask_active:
            items = [
                ("● Chd", 0x34D399),
                ("◆ Col", 0x22D3EE),
                ("▲ Ten", 0xFBBF24),
                ("○ Out", 0xC084FC),
            ]
            leg_w = 186.0
            lx = px + pw - leg_w - 6.0
            ly = grid_y0 - 17.0
            if lx < px + 140.0:
                return
            sc.rounded_rect(
                lx, ly, leg_w, 15.0, corner_radius=3.5,
                fill=C(10, 16, 30, 215), border_width=0.8, border_color=C.from_hex(0x334155),
            )
            cx_i = lx + 6.0
            for txt, hx in items:
                sc.text(cx_i, ly + 2.5, txt, font_size=8.0, mono=True, bold=True, color=C.from_hex(hx))
                cx_i += 44.5
        else:
            mc_sum = mode_characteristic_summary(key_str)
            if not mc_sum:
                return
            lbl = f"◆ {mc_sum}"
            leg_w = min(220.0, max(110.0, len(lbl) * 5.2 + 12.0))
            lx = px + pw - leg_w - 6.0
            ly = grid_y0 - 17.0
            if lx < px + 160.0:
                return
            sc.rounded_rect(
                lx, ly, leg_w, 15.0, corner_radius=3.5,
                fill=C(8, 22, 34, 210), border_width=0.8, border_color=C.from_hex(0x0E7490),
            )
            sc.text(lx + 6.0, ly + 2.5, self._trunc(lbl, leg_w - 10.0, 8.0, mono=True), font_size=8.0, mono=True, bold=True, color=C.from_hex(0x22D3EE))

    # --- Modulation Bar, Wide Mini-Keyboard & Piano Roll Chord Capture (`WRK-088` / `WRK-089`) ---

    def _render_harmony_mod_bar(self, ctx: Any, *, ix: float, iy: float, iw: float) -> float:
        """Render Local Key Lock + Modulation Target/Style/Pivot Bar inside Wide `♫ Chd` (`WRK-089`)."""
        nb = self.notebook
        sc = ctx.screen
        C = self.gesso.Color
        mb_h = 60.0
        sc.rounded_rect(ix, iy, iw, mb_h, corner_radius=6.0, fill=C.from_hex(0x110E24), border_width=1.0, border_color=C.from_hex(0x5B21B6))

        ry = iy + 6.0
        x = ix + 8.0
        lk_on = bool(self._lab_chd_use_local_key)
        nb.button("btn_lab_chd_local_key", "◆ Own Key" if lk_on else "○ Proj Key", accent=C.from_hex(0x7C3AED if lk_on else 0x1E293B), rect=(x, ry, 80.0, 26.0))
        x += 86.0
        if lk_on:
            nb.dropdown("lab_chd_lkey_root", "", KEY_ROOT_OPTIONS, value=self._lab_chd_local_root, rect=(x, ry, 50.0, 26.0))
            x += 54.0
            nb.dropdown("lab_chd_lkey_mode", "", KEY_MODE_OPTIONS, value=self._lab_chd_local_mode, rect=(x, ry, 78.0, 26.0))
            x += 84.0

        sc.text(x, ry + 7.0, "→ To:", font_size=9.8, mono=True, bold=True, color=C.from_hex(0xC084FC))
        x += 40.0
        nb.dropdown("lab_chd_mod_root", "", KEY_ROOT_OPTIONS, value=self._lab_chd_mod_root, rect=(x, ry, 50.0, 26.0))
        x += 54.0
        nb.dropdown("lab_chd_mod_mode", "", KEY_MODE_OPTIONS, value=self._lab_chd_mod_mode, rect=(x, ry, 80.0, 26.0))
        x += 86.0
        nb.dropdown("lab_chd_mod_style", "", _MOD_STYLE_OPTS, value=self._lab_chd_mod_style, rect=(x, ry, 76.0, 26.0))
        x += 82.0
        nb.button("btn_lab_chd_gen_mod", "✦ Gen Mod", accent=C.from_hex(0x7C3AED), rect=(x, ry, 86.0, 26.0))
        x += 92.0
        nb.button("btn_lab_chd_mod_set", f"→ Set @#{int(self._lab_chd_sel_slot) + 1}", accent=C.from_hex(0x0284C7), rect=(x, ry, 88.0, 26.0))
        x += 94.0
        nb.button("btn_lab_chd_mod_clr", "×", accent=C.from_hex(0x334155), rect=(x, ry, 26.0, 26.0))

        # Row 2: Live shared Pivot Chords / last modulation bridge explanation
        from_k = self._harmony_effective_key()
        to_k = f"{self._lab_chd_mod_root} {self._lab_chd_mod_mode}"
        if self._lab_chd_mod_note:
            info_s = f"✦ {self._lab_chd_mod_note}"
        else:
            pivs = find_pivot_chords(from_k, to_k, limit=4)
            if pivs:
                pv_txt = "  ·  ".join(f"{p.sounding_name} ({p.from_token}→{p.to_token})" for p in pivs)
                info_s = f"Shared Pivots ({from_k} → {to_k}):   {pv_txt}"
            else:
                info_s = f"Distant keys ({from_k} → {to_k}) — try Dom V7 (ii–V7 prep) or Direct lift!"
        sc.text(ix + 10.0, iy + 39.0, self._trunc(info_s, iw - 20.0, 10.0), font_size=10.0, color=C.from_hex(0xDDD6FE))
        return iy + mb_h + 8.0

    def _handle_harmony_key_hit(self, rid: str, ctx: Any) -> bool:
        """Toggle a key on the Wide `♫ Chd` mini-keyboard and audition it live (`WRK-088`)."""
        self._ensure_harmony_ui_state()
        try:
            pitch = int(rid.split(":", 1)[1])
        except Exception:
            return False
        if pitch in self._lab_chd_keys_pitches:
            self._lab_chd_keys_pitches.discard(pitch)
        else:
            self._lab_chd_keys_pitches.add(pitch)
            if self.audio is not None:
                self._audition_step_pitch(pitch, velocity=0.65, duration_sec=0.65)
        self._render_studio(ctx)
        return True

    def _render_harmony_mini_keyboard(self, ctx: Any, *, ix: float, iy: float, iw: float) -> float:
        """Render interactive 2-octave chord-drawing mini-keyboard (`C3..B4`) inside Wide `♫ Chd` (`WRK-088`)."""
        nb = self.notebook
        sc = ctx.screen
        C = self.gesso.Color
        kb_h = 74.0
        sc.rounded_rect(ix, iy, iw, kb_h, corner_radius=6.0, fill=C.from_hex(0x09101F), border_width=1.0, border_color=C.from_hex(0x1E293B))

        white_pcs = (0, 2, 4, 5, 7, 9, 11)
        white_pitches = [p for p in range(_MINI_KB_LO, _MINI_KB_HI + 1) if (p % 12) in white_pcs]  # 14 white keys: C3..B4
        kx0 = ix + 10.0
        ky0 = iy + 6.0
        kw = 23.0
        kh = 62.0
        white_x: dict[int, float] = {}
        for wi, wp in enumerate(white_pitches):
            wx = kx0 + wi * (kw + 1.0)
            white_x[wp] = wx
            is_on = wp in self._lab_chd_keys_pitches
            sc.rounded_rect(
                wx, ky0, kw, kh, corner_radius=3.0,
                fill=C.from_hex(0x38BDF8 if is_on else 0xE2E8F0),
                border_width=1.0, border_color=C.from_hex(0x0284C7 if is_on else 0x475569),
            )
            if wp in (48, 60):
                sc.text(wx + 3.0, ky0 + kh - 13.0, f"C{wp // 12 - 1}", font_size=8.0, mono=True, bold=True, color=C.from_hex(0x0F172A))
            sc.hit_region(f"chd_key:{wp}", wx, ky0, kw, kh, capture_drag=False, cursor="pointer")

        # Black keys drawn & hit-tested on top of white keys so black keys win clicks cleanly
        bw = 15.0
        bh = 38.0
        for bp in range(_MINI_KB_LO, _MINI_KB_HI + 1):
            if (bp % 12) in white_pcs:
                continue
            left_wx = white_x.get(bp - 1)
            if left_wx is None:
                continue
            bx = left_wx + kw - bw * 0.5 + 0.5
            is_on = bp in self._lab_chd_keys_pitches
            sc.rounded_rect(
                bx, ky0, bw, bh, corner_radius=2.5,
                fill=C.from_hex(0x22D3EE if is_on else 0x0F172A),
                border_width=1.0, border_color=C.from_hex(0xF8FAFC if is_on else 0x334155),
            )
            sc.hit_region(f"chd_key:{bp}", bx, ky0, bw, bh, capture_drag=False, cursor="pointer")

        # Right side of mini-keyboard: live chord recognition readout + actions
        rx = kx0 + len(white_pitches) * (kw + 1.0) + 16.0
        rw = max(180.0, (ix + iw - 10.0) - rx)
        sel_pts = sorted(self._lab_chd_keys_pitches)
        ident = identify_chord_pitches(sel_pts, key=self._get_key()) if len(sel_pts) >= 2 else None
        if ident is not None:
            name_lbl = f"♬ Keys Chord:  {ident.symbol}" + (f"  ({ident.roman})" if ident.roman != ident.symbol else "")
            col_h = 0x34D399
        elif len(sel_pts) == 1:
            name_lbl = "Click 1+ more keys to form a chord..."
            col_h = 0x94A3B8
        else:
            name_lbl = "Click a chord card to display it here, or click keys (C3–B4) to draw one"
            col_h = 0x94A3B8
        sc.text(rx, iy + 9.0, self._trunc(name_lbl, rw, 11.0, bold=True), font_size=11.0, bold=True, color=C.from_hex(col_h))

        by = iy + 36.0
        nb.button("btn_lab_chd_keys_play", "▶ Hear", accent=C.from_hex(0x0EA5E9), rect=(rx, by, 68.0, 26.0))
        nb.button("btn_lab_chd_keys_add", "+ Add Chord", accent=C.from_hex(0x10B981), rect=(rx + 74.0, by, 98.0, 26.0))
        nb.button("btn_lab_chd_keys_rep", f"↻ Replace #{int(self._lab_chd_sel_slot) + 1}", accent=C.from_hex(0x0284C7), rect=(rx + 178.0, by, 108.0, 26.0))
        nb.button("btn_lab_chd_keys_clear", "× Clear", accent=C.from_hex(0x334155), rect=(rx + 292.0, by, 66.0, 26.0))
        return iy + kb_h + 8.0

    def _draw_pr_selected_chord_pill(
        self,
        sc: Any,
        C: Any,
        *,
        px: float,
        py: float,
        pw: float,
        grid_y0: float,
        notes: Sequence[Mapping[str, Any]],
        mask_active: bool,
        is_drum: bool,
    ) -> None:
        """Show live chord recognition + `+ Chd` / `↻ Slot` buttons when 2+ notes are selected in Piano Roll (`WRK-088`)."""
        sel_idxs = getattr(self, "selected_note_indices", ())
        if is_drum or len(sel_idxs) < 2:
            return
        sel_notes = [notes[i] for i in sorted(sel_idxs) if 0 <= i < len(notes)]
        if len(sel_notes) < 2:
            return
        ident = identify_chord_pitches([int(n["pitch"]) for n in sel_notes], key=self._get_key())
        if ident is None:
            return
        lbl = f"♬ {ident.symbol}" if ident.roman == ident.symbol else f"♬ {ident.symbol} ({ident.roman})"
        txt_w = max(72.0, min(140.0, len(lbl) * 5.8 + 14.0))
        pill_w = txt_w + 96.0
        # Position cleanly to the left of the tone-role legend pill (zero overlap!)
        right_reserved = 198.0 if mask_active else (228.0 if mode_characteristic_summary(self._get_key()) else 6.0)
        lx = px + pw - right_reserved - pill_w - 6.0
        if lx < px + 96.0:
            return
        ly = grid_y0 - 18.0
        sc.rounded_rect(
            lx, ly, pill_w, 17.0, corner_radius=4.0,
            fill=C(10, 26, 36, 232), border_width=0.9, border_color=C.from_hex(0x10B981),
        )
        sc.text(lx + 6.0, ly + 3.0, self._trunc(lbl, txt_w - 8.0, 8.6, bold=True), font_size=8.6, bold=True, color=C.from_hex(0x34D399))
        nb = self.notebook
        nb.button("btn_pr_add_to_chd", "+Chd", accent=C.from_hex(0x059669), rect=(lx + txt_w, ly + 1.0, 44.0, 15.0))
        nb.button("btn_pr_replace_chd_slot", "↻Slot", accent=C.from_hex(0x0284C7), rect=(lx + txt_w + 46.0, ly + 1.0, 46.0, 15.0))
