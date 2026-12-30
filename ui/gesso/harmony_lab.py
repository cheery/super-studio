"""Functional Harmony Studio handlers & Topbar `#k` split selector (`WRK-085` / `WRK-107`)."""
from __future__ import annotations

from .shared import *  # noqa: F401,F403
from .harmony_lab_draw import *  # noqa: F401,F403
from .harmony_lab_draw import (
    _CANON_ROOT_BY_PC,
    _CHORD_DUR_OPTS,
    _HARMONY_SECTION_OPTS,
    _HARMONY_SPICE_OPTS,
    _MAX_CHORD_CARDS_COMPACT,
    _MAX_CHORD_CARDS_WIDE,
    _MAX_SUB_BUTTONS,
    _MINI_KB_HI,
    _MINI_KB_LO,
    _MOD_STYLE_OPTS,
    _SUB_CAT_BRIGHT,
    _SUB_CAT_COLORS,
    _SUB_CAT_LABELS,
    _fit_pitches_to_mini_keyboard,
    _fmt_beats_short,
    _wrap_lines,
)


class GessoHarmonyLabMixin(GessoHarmonyLabDrawMixin):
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
        key_box = (532.0, 9.0, 141.0, 32.0)
        sc.rounded_rect(
            *key_box, corner_radius=5,
            fill=C.from_hex(0x131B2E if key_derived else 0x0F172A),
            border_width=1.1,
            border_color=C.from_hex(0x818CF8 if key_derived else 0x334155),
        )
        prefix_k = "ƒ#" if key_derived else "#k"
        sc.text(
            537.0, 18.0,
            prefix_k,
            font_size=10.0, mono=True, bold=key_derived,
            color=C.from_hex(0xC7D2FE if key_derived else 0x94A3B8),
        )
        root_cur, mode_cur = self._split_key_root_mode(self._get_key())
        nb.dropdown("top_key_sel", "", KEY_ROOT_OPTIONS, value=root_cur, rect=(555.0, 11.0, 48.0, 28.0))
        nb.dropdown("top_mode_sel", "", KEY_MODE_OPTIONS, value=mode_cur, rect=(605.0, 11.0, 66.0, 28.0))
        if key_node is not None:
            sc.hit_region(f"node:{key_node.id}", 532.0, 9.0, 23.0, 32.0, capture_drag=False, cursor="pointer")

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

    def _harmony_direct_node(self) -> Node | None:
        """Return the bound `phrase.chords` node when in Direct DAG Chord Editor mode (`WRK-112`), else `None`."""
        if self.view_mode != "editor" or getattr(self, "phrase_view_mode", "piano") != "chords":
            return None
        phr = self._active_phrase()
        if phr is not None and phr.is_derived and getattr(phr.origin, "command", "") == "phrase.chords":
            return phr
        return None

    def _sync_harmony_state_from_node(self, src: Node) -> None:
        """Populate `_lab_chd_*` editor state from any live `phrase.chords` node (shared by `ƒ Lab` & Direct Editor)."""
        if not (src.is_derived and src.origin is not None and getattr(src.origin, "command", "") == "phrase.chords"):
            return
        self._ensure_harmony_ui_state()
        g = self.controller.graph
        pid_txt = src.origin.inputs.get("progression", ("",))[0]
        if pid_txt and pid_txt in g:
            self._lab_chd_prog = g.get(pid_txt).as_text()
        raw_b_p = src.origin.params.get("bars", "auto")
        if raw_b_p is None or (isinstance(raw_b_p, str) and raw_b_p.strip().lower() in ("", "auto", "none")):
            self._lab_chd_bars = "auto"
        else:
            self._lab_chd_bars = f"{float(raw_b_p):g}"
        self._lab_chd_oct = str(int(src.origin.params.get("octave", 3)))
        self._lab_chd_voicing = str(src.origin.params.get("voicing", "close"))
        self._lab_chd_gate = f"{float(src.origin.params.get('gate', 0.95)):g}"
        src_ts = str(src.origin.params.get("time_sig") or src.payload.get("time_sig") or "").strip()
        self._lab_chd_meter = src_ts if src_ts else "auto"
        ko_str = str(src.origin.params.get("key_override") or "").strip()
        if ko_str:
            self._lab_chd_use_local_key = True
            r_l, m_l = self._split_key_root_mode(ko_str)
            self._lab_chd_local_root = r_l
            self._lab_chd_local_mode = m_l
        else:
            self._lab_chd_use_local_key = False
        if self._lab_chd_mel_id == src.id:
            self._lab_chd_mel_id = ""
        self._lab_chd_pins.clear()
        self._lab_chd_last_fit = None
        self._lab_chd_mod_note = ""

    def _commit_harmony_to_node(self, ctx: Any, target: Node | None = None, *, toast: bool = False) -> bool:
        """Apply current `_lab_chd_*` state live in-place to `target` via `phrase.edit_derivation` (1-step Undo)."""
        self._ensure_harmony_ui_state()
        node = target or self._harmony_direct_node()
        if node is None or not (node.is_derived and getattr(node.origin, "command", "") == "phrase.chords"):
            return False
        eff_key = self._harmony_effective_key()
        prog = self._lab_chd_prog.strip() or chord_presets_for_key(eff_key)[0][1]
        raw_b = (self._lab_chd_bars or "auto").strip().lower()
        bars_v: float | str = "auto" if raw_b in ("", "auto", "none") else float(raw_b)
        ts_v = self._harmony_active_time_sig()
        ko_arg = eff_key if self._lab_chd_use_local_key else "none"
        res = self.run_command(
            format_command(
                "phrase.edit_derivation",
                node.id,
                progression=prog,
                bars=bars_v,
                octave=int(self._lab_chd_oct or "3"),
                voicing=self._lab_chd_voicing,
                gate=float(self._lab_chd_gate or "0.95"),
                time_sig=ts_v,
                key_override=ko_arg,
            ),
            ctx=ctx,
            toast=toast,
        )
        if res.ok and node.id in self.controller.graph:
            updated = self.controller.graph.get(node.id)
            self._direct_proc_synced_sig = (updated.id, updated.content_hash)
            return True
        return False

    def _auto_commit_direct_chord(self, ctx: Any) -> None:
        tgt = self._harmony_direct_node()
        if tgt is not None:
            self._commit_harmony_to_node(ctx, tgt, toast=False)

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
            if ev.get("submitted"):
                self._auto_commit_direct_chord(ctx)
            self._render_studio(ctx)

        @nb.on_change("lab_chd_bars")
        def _on_lab_chd_bars(ctx: Any) -> None:
            self._lab_chd_bars = str(ctx.value("lab_chd_bars"))
            self._auto_commit_direct_chord(ctx)
            self._render_studio(ctx)

        @nb.on_change("lab_chd_meter")
        def _on_lab_chd_meter(ctx: Any) -> None:
            self._ensure_harmony_ui_state()
            self._lab_chd_meter = str(ctx.value("lab_chd_meter") or "auto").strip() or "auto"
            self._lab_chd_bars = "auto"
            self._auto_commit_direct_chord(ctx)
            self._render_studio(ctx)

        @nb.on_change("lab_chd_oct")
        def _on_lab_chd_oct(ctx: Any) -> None:
            self._lab_chd_oct = str(ctx.value("lab_chd_oct"))
            self._audition_harmony_slot(int(getattr(self, "_lab_chd_sel_slot", 0)))
            self._auto_commit_direct_chord(ctx)

        @nb.on_change("lab_chd_voicing")
        def _on_lab_chd_voicing(ctx: Any) -> None:
            self._lab_chd_voicing = str(ctx.value("lab_chd_voicing"))
            self._audition_harmony_slot(int(getattr(self, "_lab_chd_sel_slot", 0)))
            self._auto_commit_direct_chord(ctx)

        @nb.on_change("lab_chd_gate")
        def _on_lab_chd_gate(ctx: Any) -> None:
            self._lab_chd_gate = str(ctx.value("lab_chd_gate"))
            self._auto_commit_direct_chord(ctx)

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
                    key=self._harmony_effective_key() if self._lab_chd_use_local_key else None,
                    pins=pins_s,
                    section=self._lab_chd_section,
                    spice=float(self._lab_chd_spice or "0.40"),
                    seed=self._lab_chd_seed,
                ),
                ctx=ctx,
                toast=False,
            )
            self._lab_chd_prog = str(res.data["progression"]) if (res.ok and res.data.get("progression")) else raw_new
            new_slots = self._harmony_safe_analyze(self._lab_chd_prog, self._harmony_effective_key())
            self._lab_chd_sel_slot = max(0, len(new_slots) - 1)
            self._lab_chd_bars = "auto"
            self._audition_harmony_slot(self._lab_chd_sel_slot)
            self._auto_commit_direct_chord(ctx)
            self._render_studio(ctx)

        @nb.on_click("btn_lab_chd_del_bar")
        def _on_lab_chd_del_bar(ctx: Any) -> None:
            self._ensure_harmony_ui_state()
            bars = split_progression_bars(self._lab_chd_prog)
            if len(bars) <= 1:
                return
            bars.pop()
            self._lab_chd_prog = join_progression_bars(bars)
            new_slots = self._harmony_safe_analyze(self._lab_chd_prog, self._harmony_effective_key())
            self._lab_chd_sel_slot = max(0, min(self._lab_chd_sel_slot, len(new_slots) - 1))
            self._lab_chd_pins = {i for i in self._lab_chd_pins if 0 <= i < len(new_slots)}
            self._lab_chd_bars = "auto"
            self._auto_commit_direct_chord(ctx)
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
                self._auto_commit_direct_chord(ctx)
                self._render_studio(ctx)

        @nb.on_click("btn_lab_chd_fill")
        def _on_lab_chd_fill(ctx: Any) -> None:
            self._ensure_harmony_ui_state()
            self._lab_chd_seed = (int(self._lab_chd_seed) + 23) % 997 + 1
            prog = self._lab_chd_prog.strip() or chord_presets_for_key(self._harmony_effective_key())[0][1]
            pins_s = ",".join(str(i) for i in sorted(self._lab_chd_pins)) if self._lab_chd_pins else None
            res = self.run_command(
                format_command(
                    "harmony.inpaint",
                    prog,
                    key=self._harmony_effective_key() if self._lab_chd_use_local_key else None,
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
                self._auto_commit_direct_chord(ctx)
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
            raw_m = str(self._lab_chd_meter or "auto").strip()
            explicit_ts = raw_m if (raw_m and raw_m.lower() != "auto") else None
            self._lab_chd_seed = (int(self._lab_chd_seed) + 11) % 997 + 1
            res = self.run_command(
                format_command(
                    "harmony.from_melody",
                    mel_id,
                    key=self._harmony_effective_key() if self._lab_chd_use_local_key else None,
                    section=self._lab_chd_section,
                    spice=float(self._lab_chd_spice or "0.40"),
                    time_sig=explicit_ts,
                    seed=self._lab_chd_seed,
                ),
                ctx=ctx,
                toast=True,
            )
            if res.ok and res.data.get("progression"):
                self._lab_chd_prog = str(res.data["progression"])
                self._lab_chd_bars = "auto"
                res_ts = str(res.data.get("time_sig") or "").strip()
                if res_ts and explicit_ts is None and res_ts != self._harmony_inherited_time_sig():
                    self._lab_chd_meter = res_ts
                self._lab_chd_pins.clear()
                self._lab_chd_sel_slot = 0
                self._lab_chd_last_fit = res.data.get("melody_fit")
                self._audition_harmony_slot(0)
                self._auto_commit_direct_chord(ctx)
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
                res_ts = str(res.data.get("time_sig") or "").strip()
                if res_ts and str(self._lab_chd_meter or "auto").strip().lower() == "auto":
                    if res_ts != self._harmony_inherited_time_sig():
                        self._lab_chd_meter = res_ts
                self._lab_chd_pins.clear()
                self._lab_chd_sel_slot = 0
                self._lab_chd_last_fit = None
                self._audition_harmony_slot(0)
                self._auto_commit_direct_chord(ctx)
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
            self._auto_commit_direct_chord(ctx)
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
            if self._harmony_direct_node() is not None:
                self._lab_chd_mod_open = not bool(self._lab_chd_mod_open)
            elif not self._lab_chd_wide:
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
            self._auto_commit_direct_chord(ctx)
            self._render_studio(ctx)

        @nb.on_change("lab_chd_lkey_root")
        def _on_lab_chd_lkey_root(ctx: Any) -> None:
            self._ensure_harmony_ui_state()
            self._lab_chd_local_root = str(ctx.value("lab_chd_lkey_root") or "C")
            self._lab_chd_mod_note = ""
            self._audition_harmony_slot(int(self._lab_chd_sel_slot))
            self._auto_commit_direct_chord(ctx)
            self._render_studio(ctx)

        @nb.on_change("lab_chd_lkey_mode")
        def _on_lab_chd_lkey_mode(ctx: Any) -> None:
            self._ensure_harmony_ui_state()
            self._lab_chd_local_mode = str(ctx.value("lab_chd_lkey_mode") or "major")
            self._lab_chd_mod_note = ""
            self._audition_harmony_slot(int(self._lab_chd_sel_slot))
            self._auto_commit_direct_chord(ctx)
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
                self._auto_commit_direct_chord(ctx)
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
            self._auto_commit_direct_chord(ctx)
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
            self._auto_commit_direct_chord(ctx)
            self._render_studio(ctx)

        @nb.on_click("btn_lab_chd_keys")
        def _on_lab_chd_keys(ctx: Any) -> None:
            self._ensure_harmony_ui_state()
            if self._harmony_direct_node() is not None:
                self._lab_chd_keys_open = not bool(self._lab_chd_keys_open)
            elif not self._lab_chd_wide:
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
            eff_key = self._harmony_effective_key()
            ident = identify_chord_pitches(sorted(self._lab_chd_keys_pitches), key=eff_key)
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
            new_slots = self._harmony_safe_analyze(self._lab_chd_prog, eff_key)
            self._lab_chd_sel_slot = max(0, len(new_slots) - 1)
            self._lab_chd_bars = "auto"
            self._audition_harmony_slot(self._lab_chd_sel_slot, sync_keys=False)
            self._auto_commit_direct_chord(ctx)
            ctx.toast(f"Added {ident.roman} ({ident.symbol}) to progression")
            self._render_studio(ctx)

        @nb.on_click("btn_lab_chd_keys_rep")
        def _on_lab_chd_keys_rep(ctx: Any) -> None:
            self._ensure_harmony_ui_state()
            eff_key = self._harmony_effective_key()
            ident = identify_chord_pitches(sorted(self._lab_chd_keys_pitches), key=eff_key)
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
            self._auto_commit_direct_chord(ctx)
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
                    self._auto_commit_direct_chord(ctx)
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
                    self._auto_commit_direct_chord(ctx)
                    ctx.toast(f"Slot {self._lab_chd_sel_slot + 1} → {chosen.token} ({chosen.sounding_name})")
                    self._render_studio(ctx)
                return _h
            nb.on_click(f"btn_lab_chd_sub_{_sub_i}")(_make_sub_click(_sub_i))

        for _p_idx, _pid_btn in enumerate(("btn_lab_chd_p1", "btn_lab_chd_p2", "btn_lab_chd_p3")):
            def _make_chd_preset(idx: int) -> Any:
                def _h(ctx: Any) -> None:
                    self._ensure_harmony_ui_state()
                    presets = chord_presets_for_key(self._harmony_effective_key())
                    self._lab_chd_prog = presets[idx][1]
                    self._lab_chd_pins.clear()
                    self._lab_chd_sel_slot = 0
                    self._lab_chd_last_fit = None
                    self._audition_harmony_slot(0)
                    self._auto_commit_direct_chord(ctx)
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
            direct_node = self._harmony_direct_node()
            if direct_node is not None:
                self._commit_harmony_to_node(ctx, direct_node, toast=True)
                return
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
            self._commit_harmony_to_node(ctx, src, toast=True)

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
            direct_node = self._harmony_direct_node()
            direct_id = direct_node.id if direct_node is not None else ""
            pref = [
                p for p in mel_cands
                if p.id != direct_id
                and not (p.is_derived and getattr(p.origin, "command", "") in ("phrase.chords", "phrase.arrange"))
            ]
            self._lab_chd_mel_id = (pref[0] if pref else mel_cands[0]).id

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
