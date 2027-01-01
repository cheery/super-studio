"""Unified Track Composition (`SPEC-063` / `WRK-070`):
- Direct Draft `(phrase, voice)` clips on Track lanes + live synthesis + `✦ Freeze`
- Track Editor `Timeline | Roll | Sheet` multi-instrument views backed by `core/track_context.py`
- Phrase Editor Revolver Track-Context switcher (`Ctx: @B<n>`), sibling ghost notes, `Alt+Click` jump & `▶ In Trk`
"""
from __future__ import annotations

from core.track_context import (
    PhraseTrackContext,
    ProjectedTrackStaff,
    TrackPhraseEvent,
    build_combined_staff_notes,
    compute_clip_timing_beats,
    extract_track_phrase_events,
    find_phrase_contexts_in_track,
    project_track_staves,
)
from core.track_harmony import chord_lane_ids, find_chord_lane
from .score_roll import SCORE_ROLL_MAX_PITCH, SCORE_ROLL_MIN_PITCH, SCORE_ROLL_VISIBLE_ROWS, SCORE_STAFF_PALETTE
from .shared import *  # noqa: F401,F403
from .track_chords import GessoTrackChordsMixin, TR_ROLL_CHORD_STRIP_H
from .track_recipes import GessoTrackRecipesMixin

TR_ROLL_RAIL_W = 184.0
TR_ROLL_KEY_W = 40.0
TR_ROLL_HEADER_H = 26.0


def _rgb(h: int) -> tuple[int, int, int]:
    return ((h >> 16) & 0xFF, (h >> 8) & 0xFF, h & 0xFF)


class GessoTrackComposeMixin(GessoTrackChordsMixin, GessoTrackRecipesMixin):
    def _init_track_compose_state(self) -> None:
        self._init_track_chords_state()
        self._init_track_recipes_state()
        self._init_counterpoint_state()
        self._init_compass_state()
        self.track_view_mode: str = "timeline"  # "timeline" | "roll" | "sheet"
        self._tr_roll_staff_idx: int = 0
        self._tr_roll_top_pitch: int = DEFAULT_VIEW_TOP_PITCH
        self._tr_roll_hidden_staves: set[str] = set()
        self._tr_roll_show_ghosts: bool = True
        self._tr_roll_grid_rect: tuple[float, float, float, float] = (0.0, 0.0, 1.0, 1.0)
        self._tr_roll_row_h: float = 16.0
        self._tr_roll_ghost_boxes: list[tuple[float, float, float, float, int, str, float]] = []
        self._tr_roll_staves_cache: list[ProjectedTrackStaff] = []
        self._tr_sheet_scroll_y: float = 0.0
        self._tr_sheet_measure_x0: float = 180.0
        self._tr_sheet_measure_w: float = 400.0
        # Revolver Track Context inside Phrase Editor (`SPEC-063`)
        self.pr_track_ctx_enabled: bool = True
        self.pr_track_ctx_show_ghosts: bool = True
        self._pr_track_ctx_idx_by_phrase: dict[str, int] = {}
        self._pr_track_ctx_cache: dict[tuple[Any, ...], list[PhraseTrackContext]] = {}
        self._pr_track_ctx_ghost_boxes: list[tuple[float, float, float, float, str, float]] = []
        self.pr_draft_inject_enabled: bool = False

    # --- Revolver Track Context Resolution ---

    def _revolver_context_track(self) -> Node | None:
        """Return the chambered Track in the Revolver (preferring pinned or enclosing arrangement Track)."""
        if self._pinned_track_id and self._pinned_track_id in self.controller.graph:
            pn = self.controller.graph.get(self._pinned_track_id)
            if pn.kind == "track":
                return pn
        active = self._active_track()
        tracks = self._tracks()
        if not tracks:
            return None
        # Prefer `active=True` parent arrangement track (e.g. `track_song`) over a derived score sub-track
        if active is not None and not (active.is_derived and getattr(active.origin, "command", "") == "score.to_track"):
            return active
        for t in tracks:
            if t.metadata.get("active") is True:
                return t
        for t in tracks:
            if t.payload.get("clips"):
                return t
        return active or tracks[0]

    def _active_phrase_track_contexts(self, phrase: Node | None = None) -> list[PhraseTrackContext]:
        ph = phrase if phrase is not None else self._active_phrase()
        tr = self._revolver_context_track()
        if ph is None or tr is None:
            return []
        bpm_r = round(float(self._get_bpm()), 2)
        ov_t = tuple(sorted((k, tuple(sorted(v.items()))) for k, v in self._tr_derived_lane_ms.items()))
        ckey = (self._track_clip_sources_sig(tr), ph.id, ph.content_hash, bpm_r, ov_t)
        hit = self._pr_track_ctx_cache.get(ckey)
        if hit is not None:
            return hit
        ctxs = find_phrase_contexts_in_track(
            self.controller.graph,
            tr.id,
            ph.id,
            bpm=bpm_r,
            lane_overrides=self._tr_derived_lane_ms,
        )
        if len(self._pr_track_ctx_cache) >= 32:
            self._pr_track_ctx_cache.clear()
        self._pr_track_ctx_cache[ckey] = ctxs
        return ctxs

    def _current_phrase_track_context(
        self, phrase: Node | None = None
    ) -> tuple[PhraseTrackContext | None, int, int]:
        ph = phrase if phrase is not None else self._active_phrase()
        if ph is None:
            return None, 0, 0
        ctxs = self._active_phrase_track_contexts(ph)
        if not ctxs:
            return None, 0, 0
        idx = int(self._pr_track_ctx_idx_by_phrase.get(ph.id, 0)) % len(ctxs)
        return ctxs[idx], idx, len(ctxs)

    def _active_phrase_draft_plan(self, track: Node | None = None) -> dict[str, Any] | None:
        """Return stale realization IDs to live-substitute with fast draft phrase audio during Track context playback."""
        tr = track if track is not None else self._playback_track()
        if tr is None or tr.kind != "track":
            return None
        focal = self._focal_node()
        if self.view_mode != "editor" or focal is None:
            return None
        # Live-substitute stale takes of the actively edited phrase when playing in Track context,
        # OR stale takes of any phrase when editing inside Track `Roll` / `Sheet` mode!
        target_phrase_ids: set[str] = set()
        primary_beat: float | None = None
        if focal.kind == "phrase" and self.pr_draft_inject_enabled:
            target_phrase_ids.add(focal.id)
            ctx, _i, _n = self._current_phrase_track_context(focal)
            if ctx is not None:
                primary_beat = float(ctx.occurrence.start_beat)
        elif focal.kind == "track" and focal.id == tr.id and self.track_view_mode in ("roll", "sheet"):
            # Any stale take on the track gets live draft substitution while editing in Track Roll/Sheet!
            evs = extract_track_phrase_events(
                self.controller.graph, tr.id, bpm=float(self._get_bpm()), lane_overrides=self._tr_derived_lane_ms
            )
            for ev in evs:
                if ev.phrase_id and ev.is_stale:
                    target_phrase_ids.add(ev.phrase_id)
        else:
            return None

        if not target_phrase_ids:
            return None
        evs_all = extract_track_phrase_events(
            self.controller.graph, tr.id, bpm=float(self._get_bpm()), lane_overrides=self._tr_derived_lane_ms
        )
        sub_rids: set[str] = set()
        sub_events: list[TrackPhraseEvent] = []
        for ev in evs_all:
            if ev.phrase_id in target_phrase_ids and not ev.is_draft and ev.realization_id and ev.is_stale:
                sub_rids.add(ev.realization_id)
                sub_events.append(ev)
        if not sub_rids and primary_beat is None:
            return None
        return {
            "track_id": tr.id,
            "phrase_ids": frozenset(target_phrase_ids),
            "exclude_realization_ids": frozenset(sub_rids),
            "sub_events": tuple(sub_events),
            "primary_beat": primary_beat,
        }

    def _synthesize_draft_phrase_pcm(
        self,
        phrase: Node,
        voice: Node | None,
        *,
        bpm: float,
        sr: int,
    ) -> tuple[np.ndarray, float, tuple[Any, ...]]:
        """Fast live stereo draft synthesis for a `phrase` + optional `voice` (`SPEC-063`).

        Returns `(stereo_f32_pcm, lead_in_sec, content_sig)`.
        """
        raw_notes = list(phrase.payload.get("notes") or [])
        p_bars = float(Decimal(str(phrase.payload.get("length_bars", 4))))
        p_bpb = self._phrase_bpb(phrase)
        lead_b = self._phrase_lead_beats(phrase)
        tail_b = self._phrase_tail_beats(phrase)
        spb = 60.0 / max(30.0, float(bpm))
        lead_s = lead_b * spb
        span_bars = (lead_b + p_bars * p_bpb + tail_b) / max(0.25, p_bpb)
        shifted = (
            [{**nt, "start_beat": round(max(0.0, float(Decimal(str(nt.get("start_beat", "0")))) + lead_b), 4)} for nt in raw_notes]
            if lead_b > 1e-6
            else raw_notes
        )
        if not shifted:
            return np.zeros((max(1, int(round(0.05 * sr))), 2), dtype=np.float32), lead_s, ("empty", phrase.id)

        pcm: np.ndarray | None = None
        ksig: tuple[Any, ...] = ()
        if voice is not None and str(voice.payload.get("engine_id", "")) == "wasm_synth":
            carts_by_id = {c.id: c for c in self._get_wasm_cartridges()}
            cart = carts_by_id.get(str(voice.payload.get("model_ref", "")).strip())
            if cart is not None:
                p_kc, _p_cids, ksig = self.controller.runner.collect_phrase_knob_curves(
                    self.controller.graph, phrase, lead_in_beats=lead_b
                )
                pcm = self._render_wasm_preview_pcm(
                    voice,
                    cart,
                    shifted,
                    length_bars=span_bars,
                    bpm=bpm,
                    bpb=p_bpb,
                    sample_rate=sr,
                    knob_curves=p_kc or None,
                    knob_curves_sig=ksig,
                )
        if pcm is None:
            g_notes, core_dur = phrase_notes_to_guide_notes(
                shifted, bpm=bpm, length_bars=span_bars, beats_per_bar=p_bpb
            )
            pcm = render_notes_to_guide(g_notes, max(0.25, core_dur), sample_rate=sr, sec_per_beat=spb)
        buf = ensure_stereo_f32(pcm)
        vh = voice.content_hash if voice is not None else ""
        sig = ("draft_phrase", phrase.id, phrase.content_hash, vh, ksig, round(float(bpm), 4))
        return buf, lead_s, sig

    def _track_draft_clip_count(self, track: Node | None) -> int:
        if track is None or track.kind != "track":
            return 0
        g = self.controller.graph
        c_lids = chord_lane_ids(track)
        cnt = 0
        for cl in track.payload.get("clips") or ():
            if str(cl.get("lane_id") or "") in c_lids:
                continue
            sid = str(cl.get("source_node_id") or cl.get("realization_id") or "")
            if sid in g and g.get(sid).kind == "phrase":
                cnt += 1
        return cnt

    # --- CommandBus View Hooks (`view.track_mode`, `view.phrase_context`) ---

    def _auto_frame_track_roll_pitch(self, track: Node | None = None) -> None:
        tr = track if track is not None else self._active_track()
        if tr is None or tr.kind != "track":
            return
        g = self.controller.graph
        staves = project_track_staves(g, tr.id, bpm=float(self._get_bpm()), include_muted=True, lane_overrides=self._tr_derived_lane_ms)
        if not staves:
            return
        vis_b0 = max(0.0, float(self.tr_left_beat))
        vis_b1 = vis_b0 + 24.0
        vis_pitches: list[int] = []
        all_pitches: list[int] = []
        for st in staves:
            for ev in st.events:
                if ev.phrase_id and ev.phrase_id in g:
                    for nt in g.get(ev.phrase_id).payload.get("notes") or ():
                        if isinstance(nt, Mapping) and "pitch" in nt:
                            p = int(nt["pitch"])
                            all_pitches.append(p)
                            nb = ev.start_beat + float(Decimal(str(nt.get("start_beat", "0"))))
                            if vis_b0 - 0.5 <= nb <= vis_b1 + 0.5:
                                vis_pitches.append(p)
        pitches = vis_pitches or all_pitches
        if not pitches:
            return
        lo_p, hi_p = min(pitches), max(pitches)
        mid = (lo_p + hi_p) // 2
        top = mid + (SCORE_ROLL_VISIBLE_ROWS // 2)
        min_top = SCORE_ROLL_MIN_PITCH + SCORE_ROLL_VISIBLE_ROWS - 1
        self._tr_roll_top_pitch = max(min_top, min(SCORE_ROLL_MAX_PITCH, top))

    def _set_track_view_mode(self, action: str = "toggle") -> dict[str, Any]:
        act = str(action or "toggle").strip().lower()
        if act == "toggle":
            order = ("timeline", "roll", "sheet")
            cur_i = order.index(self.track_view_mode) if self.track_view_mode in order else 0
            self.track_view_mode = order[(cur_i + 1) % len(order)]
        elif act in ("timeline", "roll", "sheet"):
            self.track_view_mode = act
        else:
            raise ValueError(f"Invalid track_view_mode `{action}` (expected timeline|roll|sheet|toggle)")
        if self.track_view_mode == "roll":
            self._auto_frame_track_roll_pitch()
        if self.track_view_mode in ("roll", "sheet") and self.is_playing and self.play_mode == "track":
            self._live_track_sig = None
            self._sync_live_audio_if_needed(verb="view.track_mode")
        return {"track_view_mode": self.track_view_mode}

    def _set_phrase_context(self, action: str = "next", *, ghosts: Any = None) -> dict[str, Any]:
        if ghosts is not None:
            gs = str(ghosts).strip().lower()
            if gs in ("on", "true", "1"):
                self.pr_track_ctx_show_ghosts = True
            elif gs in ("off", "false", "0"):
                self.pr_track_ctx_show_ghosts = False
            elif gs == "toggle":
                self.pr_track_ctx_show_ghosts = not self.pr_track_ctx_show_ghosts
            else:
                raise ValueError(f"Invalid ghosts value `{ghosts}`")

        ph = self._active_phrase()
        ctxs = self._active_phrase_track_contexts(ph) if ph is not None else []
        act = str(action or "next").strip().lower()
        if act == "off":
            self.pr_track_ctx_enabled = False
        elif act == "auto":
            self.pr_track_ctx_enabled = True
            if ph is not None:
                self._pr_track_ctx_idx_by_phrase[ph.id] = 0
        elif act == "keep":
            pass
        elif act == "next":
            self.pr_track_ctx_enabled = True
            if ph is not None and ctxs:
                cur = int(self._pr_track_ctx_idx_by_phrase.get(ph.id, 0))
                self._pr_track_ctx_idx_by_phrase[ph.id] = (cur + 1) % len(ctxs)
        elif act == "prev":
            self.pr_track_ctx_enabled = True
            if ph is not None and ctxs:
                cur = int(self._pr_track_ctx_idx_by_phrase.get(ph.id, 0))
                self._pr_track_ctx_idx_by_phrase[ph.id] = (cur - 1) % len(ctxs)
        else:
            idx_i = int(act)
            if idx_i < 0:
                raise ValueError(f"Context index must be >= 0, got {idx_i}")
            self.pr_track_ctx_enabled = True
            if ph is not None and ctxs:
                self._pr_track_ctx_idx_by_phrase[ph.id] = idx_i % len(ctxs)

        cur_ctx, cur_i, total_n = self._current_phrase_track_context(ph)
        return {
            "enabled": self.pr_track_ctx_enabled,
            "ghosts": self.pr_track_ctx_show_ghosts,
            "index": cur_i,
            "count": total_n,
            "bar": cur_ctx.bar_1based if cur_ctx is not None else None,
            "track_id": cur_ctx.track_id if cur_ctx is not None else None,
        }

    # --- Phrase Editor Revolver Track-Context Ghost Layer & Header Controls ---

    def _render_phrase_track_ctx_ghosts(
        self,
        sc: Any,
        phrase: Node,
        *,
        grid_x: float,
        grid_y: float,
        grid_w: float,
        grid_h: float,
        row_h: float,
    ) -> None:
        """Draw sibling instruments playing at the selected Revolver Track occurrence behind the Piano Roll."""
        self._pr_track_ctx_ghost_boxes = []
        if not (self.pr_track_ctx_enabled and self.pr_track_ctx_show_ghosts):
            return
        ctx, _idx, _cnt = self._current_phrase_track_context(phrase)
        if ctx is None or not ctx.siblings:
            return
        g = self.controller.graph
        C = self.gesso.Color
        sc.push_clip(grid_x, grid_y, grid_w, grid_h)
        for s_i, sib in enumerate(ctx.siblings):
            ev = sib.event
            if not ev.phrase_id or ev.phrase_id not in g:
                continue
            spn = g.get(ev.phrase_id)
            col_hex = SCORE_STAFF_PALETTE[(s_i + 1) % len(SCORE_STAFF_PALETTE)]
            r, gr, b = _rgb(col_hex)
            fill_c = C(r, gr, b, 52)
            bdr_c = C(r, gr, b, 138)
            txt_c = C(min(255, r + 55), min(255, gr + 55), min(255, b + 55), 185)
            short_lbl = (ev.label or ev.channel)[:10]
            for nt in spn.payload.get("notes") or ():
                pitch = int(nt.get("pitch", 60))
                row = self.pr_top_pitch - pitch
                if not (0 <= row < VISIBLE_PITCH_ROWS):
                    continue
                nb_rel = sib.rel_start_beat + float(Decimal(str(nt.get("start_beat", "0"))))
                nd = _note_dur(nt)
                nx = grid_x + (nb_rel - self.pr_left_beat) * self.pr_px_per_beat
                nw = max(8.0, nd * self.pr_px_per_beat)
                if nx + nw < grid_x or nx > grid_x + grid_w:
                    continue
                ny = grid_y + row * row_h + 1.5
                nh = max(5.0, row_h - 3.0)
                sc.rounded_rect(nx, ny, nw, nh, corner_radius=3.0, fill=fill_c, border_width=0.9, border_color=bdr_c)
                if nw >= 44.0 and nh >= 10.0:
                    sc.text(nx + 4.0, ny + 1.5, f"{short_lbl}·{midi_name(pitch)}", font_size=7.6, mono=True, color=txt_c)
                self._pr_track_ctx_ghost_boxes.append((nx, ny, nw, nh, ev.phrase_id, ev.start_beat))
        sc.pop_clip()

    def _try_alt_click_phrase_ctx_ghost(self, sx: float, sy: float, ctx: Any) -> bool:
        """`Alt+Click` any Revolver Track ghost note in Phrase Editor to jump to that sibling Phrase at the same bar."""
        for gx, gy, gw, gh, sib_pid, sib_start_b in reversed(self._pr_track_ctx_ghost_boxes):
            if gx <= sx <= gx + gw and gy <= sy <= gy + gh:
                if sib_pid in self.controller.graph:
                    # Lock the sibling phrase's context index to the matching Track occurrence beat!
                    sib_ctxs = self._active_phrase_track_contexts(self.controller.graph.get(sib_pid))
                    for ci, scx in enumerate(sib_ctxs):
                        if abs(scx.occurrence.start_beat - sib_start_b) < 0.25:
                            self._pr_track_ctx_idx_by_phrase[sib_pid] = ci
                            break
                    self.run_command(format_command("view.focus", sib_pid, open_editor=True), ctx=ctx, toast=False)
                    return True
        return False

    # --- Track Editor Multi-Instrument `Roll` View (`SPEC-063`) ---

    def _render_track_roll_body(
        self,
        ctx: Any,
        track: Node,
        *,
        tx: float,
        ty: float,
        tw: float,
        th: float,
    ) -> None:
        """Render multi-instrument Piano Roll directly backed by the active Track's clips/lanes (`SPEC-063`)."""
        nb = self.notebook
        sc = ctx.screen
        C = self.gesso.Color
        g = self.controller.graph
        bpm = float(self._get_bpm())
        staves = project_track_staves(g, track.id, bpm=bpm, include_muted=True, lane_overrides=self._tr_derived_lane_ms)
        self._tr_roll_staves_cache = staves
        self._tr_roll_ghost_boxes = []

        rail_w = TR_ROLL_RAIL_W
        strip_y = ty + TR_ROLL_HEADER_H
        grid_x = tx + rail_w + TR_ROLL_KEY_W
        grid_y = strip_y + TR_ROLL_CHORD_STRIP_H
        grid_w = max(80.0, tw - rail_w - TR_ROLL_KEY_W - 14.0)
        grid_h = max(80.0, th - TR_ROLL_HEADER_H - TR_ROLL_CHORD_STRIP_H - TR_HSCROLL_H - 22.0)
        self._tr_roll_grid_rect = (grid_x, grid_y, grid_w, grid_h)
        row_h = max(10.0, grid_h / float(SCORE_ROLL_VISIBLE_ROWS))
        self._tr_roll_row_h = row_h

        # Bar Ruler along top of grid (using `tr_left_beat` & `tr_px_per_beat`!)
        ts = str(track.payload.get("time_sig") or "4/4")
        bpb = max(0.25, beats_per_bar(ts))
        tot_b = self._tr_total_beats(track)
        sc.rounded_rect(tx + 2.0, ty + 2.0, tw - 4.0, TR_ROLL_HEADER_H - 2.0, fill=C.from_hex(0x0D1526))
        sc.text(tx + 10.0, ty + 8.0, "TRACK ROLL · HARMONY", font_size=8.6, mono=True, bold=True, color=C.from_hex(0x38BDF8))
        sc.push_clip(grid_x, ty, grid_w, TR_ROLL_HEADER_H)
        n_bars = max(1, int(math.ceil(tot_b / bpb)))
        for bi in range(n_bars + 1):
            bx = grid_x + (bi * bpb - self.tr_left_beat) * self.tr_px_per_beat
            if bx < grid_x - 40.0 or bx > grid_x + grid_w + 10.0:
                continue
            sc.rounded_rect(bx, ty + 4.0, 1.0, TR_ROLL_HEADER_H - 4.0, fill=C.from_hex(0x334155))
            if bi < n_bars:
                sc.text(bx + 4.0, ty + 7.0, f"B{bi + 1}", font_size=9.2, mono=True, color=C.from_hex(0x94A3B8))
        sc.pop_clip()

        # Song-Wide Harmony Strip + Mask/Lock/Audition controls (`SPEC-088`)
        harmony_spans = self._render_track_roll_harmony_strip(
            ctx, track, tx=tx, strip_y=strip_y, rail_w=rail_w, key_w=TR_ROLL_KEY_W, grid_x=grid_x, grid_w=grid_w
        )

        # Left Lane Rail background (strictly below the top Harmony Strip!)
        rail_top = grid_y
        rail_h = max(40.0, th - (rail_top - ty) - 4.0)
        sc.rounded_rect(tx + 2.0, rail_top, rail_w - 4.0, rail_h, corner_radius=6.0, fill=C.from_hex(0x0B1325), border_width=1.0, border_color=C.from_hex(0x1E293B))
        nb.button("btn_tr_add_draft", "+ Draft", accent=C.from_hex(0x0D9488), rect=(tx + 8.0, rail_top + 6.0, 96.0, 24.0))
        cp_tr_acc = (0x7C3AED if self.cp_lens == "dark" else 0x0D9488) if self.cp_overlay_enabled else 0x334155
        cp_tr_lbl = ("⇄ Drk" if self.cp_lens == "dark" else "⇄ Bar") if self.cp_overlay_enabled else "⇄ CP"
        nb.button("btn_tr_roll_cp", cp_tr_lbl, accent=C.from_hex(cp_tr_acc), rect=(tx + 108.0, rail_top + 6.0, rail_w - 116.0, 24.0))

        if not staves:
            sc.text(
                grid_x + 24.0, grid_y + 44.0,
                "No phrases on this Track yet — click `+ Draft Lane` or `+` next to any Phrase in the DAG Outliner.",
                font_size=11.0, mono=True, color=C.from_hex(0x94A3B8),
            )
            return

        self._tr_roll_staff_idx = max(0, min(len(staves) - 1, self._tr_roll_staff_idx))
        active_st = staves[self._tr_roll_staff_idx]

        # Render Left Lane Rail Cards
        cy = rail_top + 36.0
        for idx, st in enumerate(staves):
            if cy + 44.0 > ty + th - 6.0:
                break
            is_sel = idx == self._tr_roll_staff_idx
            col_hex = SCORE_STAFF_PALETTE[idx % len(SCORE_STAFF_PALETTE)]
            r, gr, b = _rgb(col_hex)
            sc.rounded_rect(
                tx + 6.0, cy, rail_w - 12.0, 42.0, corner_radius=5.0,
                fill=C.from_hex(0x13223D if is_sel else 0x0E172A),
                border_width=1.4 if is_sel else 1.0,
                border_color=C.from_hex(col_hex if is_sel else 0x1E293B),
            )
            sc.rounded_rect(tx + 10.0, cy + 7.0, 6.0, 28.0, corner_radius=3.0, fill=C.from_hex(col_hex))
            n_draft = sum(1 for e in st.events if e.is_draft)
            sub_s = f"{len(st.events)} clip" + ("s" if len(st.events) != 1 else "") + (f" · {n_draft} draft" if n_draft else "")
            sc.text(tx + 21.0, cy + 6.0, self._trunc(st.label, rail_w - 64.0, 10.0, bold=True), font_size=10.0, bold=True, color=C.from_hex(0xF8FAFC if is_sel else 0xCBD5E1))
            sc.text(tx + 21.0, cy + 23.0, self._trunc(f"{st.channel} · {sub_s}", rail_w - 58.0, 8.6, mono=True), font_size=8.6, mono=True, color=C.from_hex(0x94A3B8))
            if is_sel:
                sc.rounded_rect(tx + rail_w - 36.0, cy + 6.0, 24.0, 14.0, corner_radius=3.0, fill=C.from_hex(col_hex))
                sc.text(tx + rail_w - 32.0, cy + 8.0, "ED", font_size=8.0, mono=True, bold=True, color=C.from_hex(0x0B1020))
            else:
                g_vis = st.staff_id not in self._tr_roll_hidden_staves
                sc.rounded_rect(tx + rail_w - 32.0, cy + 12.0, 20.0, 18.0, corner_radius=4.0, fill=C(r, gr, b, 90 if g_vis else 22))
                sc.text(tx + rail_w - 27.0, cy + 15.0, "◉" if g_vis else "◌", font_size=9.5, mono=True, color=C.from_hex(0xF8FAFC if g_vis else 0x64748B))
                sc.hit_region(f"tr_roll_ghost:{st.staff_id}", tx + rail_w - 32.0, cy + 12.0, 20.0, 18.0, capture_drag=False, cursor="pointer")
            sc.hit_region(f"tr_roll_staff:{idx}", tx + 6.0, cy, rail_w - 40.0, 42.0, capture_drag=False, cursor="pointer")
            cy += 46.0

        # Piano Key Rail + Grid Rows
        self._tr_roll_top_pitch = max(
            SCORE_ROLL_MIN_PITCH + SCORE_ROLL_VISIBLE_ROWS - 1,
            min(SCORE_ROLL_MAX_PITCH, self._tr_roll_top_pitch),
        )
        eff_key = self._get_key()
        sc_pcs = parse_scale_pcs(eff_key)
        try:
            root_pc, _mode_k = parse_key_signature(eff_key)
        except Exception:
            root_pc = 0
        has_hmask = bool(harmony_spans)
        for row_i in range(SCORE_ROLL_VISIBLE_ROWS):
            p = self._tr_roll_top_pitch - row_i
            if p < SCORE_ROLL_MIN_PITCH or p > SCORE_ROLL_MAX_PITCH:
                continue
            ry = grid_y + row_i * row_h
            is_blk = (p % 12) in BLACK_PCS
            in_sc = (p % 12) in sc_pcs
            is_root = (p % 12) == root_pc
            key_col = 0x0B1020 if is_blk else (0x1E3A5F if is_root else 0x1E293B)
            sc.rounded_rect(tx + rail_w, ry, TR_ROLL_KEY_W - 1.0, max(1.0, row_h - 0.5), fill=C.from_hex(key_col))
            if (p % 12 == 0) or is_root or row_h >= 14.0:
                sc.text(
                    tx + rail_w + 4.0, ry + max(0.5, (row_h - 9.0) * 0.5),
                    midi_name(p), font_size=8.2, mono=True,
                    color=C.from_hex(0x38BDF8 if (p % 12 == 0) else (0x93C5FD if is_root else 0x64748B)),
                )
            if has_hmask:
                row_col = 0x060A14 if is_blk else 0x080D1A
            else:
                row_col = 0x091121 if is_blk else (0x0F1C33 if is_root else (0x0C1629 if in_sc else 0x080D18))
            sc.rounded_rect(grid_x, ry, grid_w, max(1.0, row_h - 0.5), fill=C.from_hex(row_col))

        # Beat & Bar Gridlines + Full-Track 5-Color Tone-Role Shading + Ghost Notes + Active Editable Notes
        sc.push_clip(grid_x, grid_y, grid_w, grid_h)
        if has_hmask:
            self._draw_track_roll_tone_roles(
                sc, C, spans=harmony_spans, grid_x=grid_x, grid_y=grid_y, grid_w=grid_w, row_h=row_h
            )
        vis_b = grid_w / max(8.0, self.tr_px_per_beat)
        b_start = max(0, int(math.floor(self.tr_left_beat)))
        b_end = int(math.ceil(self.tr_left_beat + vis_b)) + 1
        for bi in range(b_start, b_end):
            bx = grid_x + (bi - self.tr_left_beat) * self.tr_px_per_beat
            is_bar = (bi % max(1, int(round(bpb)))) == 0
            sc.rounded_rect(bx, grid_y, 1.0 if is_bar else 0.7, grid_h, fill=C.from_hex(0x283548 if is_bar else 0x141E30))

        # 1. Ghost notes from all other visible staves
        if self._tr_roll_show_ghosts:
            for s_idx, st in enumerate(staves):
                if s_idx == self._tr_roll_staff_idx or st.staff_id in self._tr_roll_hidden_staves:
                    continue
                col_hex = SCORE_STAFF_PALETTE[s_idx % len(SCORE_STAFF_PALETTE)]
                r, gr, b = _rgb(col_hex)
                fill_c = C(r, gr, b, 52)
                bdr_c = C(r, gr, b, 138)
                txt_c = C(min(255, r + 55), min(255, gr + 55), min(255, b + 55), 185)
                for ev in st.events:
                    if not ev.phrase_id or ev.phrase_id not in g:
                        continue
                    pn = g.get(ev.phrase_id)
                    for nt in pn.payload.get("notes") or ():
                        pitch = int(nt.get("pitch", 60))
                        row = self._tr_roll_top_pitch - pitch
                        if not (0 <= row < SCORE_ROLL_VISIBLE_ROWS):
                            continue
                        nb_abs = ev.start_beat + float(Decimal(str(nt.get("start_beat", "0"))))
                        nd = _note_dur(nt)
                        nx = grid_x + (nb_abs - self.tr_left_beat) * self.tr_px_per_beat
                        nw = max(7.0, nd * self.tr_px_per_beat)
                        if nx + nw < grid_x or nx > grid_x + grid_w:
                            continue
                        ny = grid_y + row * row_h + 1.5
                        nh = max(4.5, row_h - 3.0)
                        sc.rounded_rect(nx, ny, nw, nh, corner_radius=3.0, fill=fill_c, border_width=0.9, border_color=bdr_c)
                        if nw >= 46.0 and nh >= 10.0:
                            sc.text(nx + 4.0, ny + 1.0, f"{st.label[:9]}·{midi_name(pitch)}", font_size=7.4, mono=True, color=txt_c)
                        self._tr_roll_ghost_boxes.append((nx, ny, nw, nh, s_idx, ev.phrase_id, ev.start_beat))

        # 2. Active staff's clip bounds + editable notes
        act_col = SCORE_STAFF_PALETTE[self._tr_roll_staff_idx % len(SCORE_STAFF_PALETTE)]
        ar, ag, ab = _rgb(act_col)
        for ev in active_st.events:
            if not ev.phrase_id or ev.phrase_id not in g:
                continue
            cx0 = grid_x + (ev.start_beat - self.tr_left_beat) * self.tr_px_per_beat
            cw_ev = max(12.0, ev.dur_beats * self.tr_px_per_beat)
            if cx0 + cw_ev >= grid_x and cx0 <= grid_x + grid_w:
                sc.rounded_rect(cx0, grid_y + 1.0, cw_ev, 14.0, corner_radius=3.0, fill=C(ar, ag, ab, 36), border_width=0.8, border_color=C(ar, ag, ab, 140))
                tag = "✎ " if ev.is_draft else ""
                sc.text(max(grid_x + 4.0, cx0 + 4.0), grid_y + 2.5, self._trunc(f"{tag}{_display_name(g.get(ev.phrase_id))}", max(40.0, cw_ev - 8.0), 8.2, mono=True), font_size=8.2, mono=True, color=C.from_hex(0xE2E8F0))
            pn = g.get(ev.phrase_id)
            for nt in pn.payload.get("notes") or ():
                pitch = int(nt.get("pitch", 60))
                row = self._tr_roll_top_pitch - pitch
                if not (0 <= row < SCORE_ROLL_VISIBLE_ROWS):
                    continue
                nb_abs = ev.start_beat + float(Decimal(str(nt.get("start_beat", "0"))))
                nd = _note_dur(nt)
                nx = grid_x + (nb_abs - self.tr_left_beat) * self.tr_px_per_beat
                nw = max(8.0, nd * self.tr_px_per_beat)
                if nx + nw < grid_x or nx > grid_x + grid_w:
                    continue
                ny = grid_y + row * row_h + 1.0
                nh = max(6.0, row_h - 2.0)
                t_role = self._track_roll_note_tone_role(harmony_spans, nb_abs, pitch) if has_hmask else None
                bdr_hex = (
                    0x22D3EE if t_role == "modal_color"
                    else (0xFBBF24 if t_role == "tension" else (0xC084FC if t_role == "outside" else 0xF8FAFC))
                )
                sc.rounded_rect(nx, ny, nw, nh, corner_radius=3.0, fill=C.from_hex(act_col), border_width=1.3 if t_role in ("modal_color", "tension", "outside") else 1.0, border_color=C.from_hex(bdr_hex))
                if nw >= 22.0 and nh >= 10.0:
                    badge = "◆" if t_role == "modal_color" else ("▲" if t_role == "tension" else ("○" if t_role == "outside" else ""))
                    lbl_n = f"{midi_name(pitch)}{badge}" if (badge and nw >= 30.0) else midi_name(pitch)
                    sc.text(nx + 4.0, ny + 1.5, lbl_n, font_size=8.0, mono=True, bold=True, color=C.from_hex(0x0B1020))
        self._draw_track_roll_counterpoint_overlay(
            sc, C, staves=staves, active_idx=self._tr_roll_staff_idx,
            grid_x=grid_x, grid_y=grid_y, grid_w=grid_w, grid_h=grid_h,
            row_h=row_h, bpb=bpb, visible_rows=SCORE_ROLL_VISIBLE_ROWS,
        )
        sc.pop_clip()

        sc.hit_region("track_roll_grid", grid_x, grid_y, grid_w, grid_h, capture_drag=False, capture_wheel=True, cursor="pointer")

        # Footer Status Strip + Tone-Role Legend + Horizontal Scrollbar (shared with Track Timeline!)
        hs_y = ty + th - TR_HSCROLL_H
        sc.rounded_rect(grid_x, hs_y - 20.0, grid_w, 18.0, fill=C.from_hex(0x0B1324))
        leg_reserve = 196.0 if has_hmask else 0.0
        sc.text(
            grid_x + 6.0, hs_y - 16.0,
            self._trunc(
                f"Track Roll ({len(staves)} lanes · Editing: {active_st.label})  ·  Click: Add · R-Click: Delete · Alt+Click ghost: Switch · Wheel: Pitch",
                max(60.0, grid_w - 14.0 - leg_reserve), 9.0, mono=True,
            ),
            font_size=9.0, mono=True, color=C.from_hex(0x94A3B8),
        )
        if has_hmask and grid_w >= 260.0:
            lx = grid_x + grid_w - 190.0
            for idx_l, (l_txt, l_col) in enumerate((("●Chd", 0x34D399), ("◆Col", 0x22D3EE), ("▲Ten", 0xFBBF24), ("○Out", 0xC084FC))):
                sc.text(lx + idx_l * 46.0, hs_y - 16.0, l_txt, font_size=8.6, mono=True, bold=True, color=C.from_hex(l_col))
        sc.rounded_rect(grid_x, hs_y, grid_w, TR_HSCROLL_H, fill=C.from_hex(0x0A101E))
        max_l = max(0.0, tot_b - vis_b)
        frac_w = min(1.0, vis_b / max(1.0, tot_b))
        thumb_w = max(32.0, grid_w * frac_w)
        thumb_x = grid_x + ((self.tr_left_beat / max_l) * max(0.0, grid_w - thumb_w) if max_l > 1e-4 else 0.0)
        sc.rounded_rect(thumb_x, hs_y + 2.0, thumb_w, TR_HSCROLL_H - 4.0, corner_radius=4.0, fill=C.from_hex(0x38BDF8 if max_l > 1e-4 else 0x334155))
        sc.hit_region("track_hscroll", grid_x, hs_y, grid_w, TR_HSCROLL_H, capture_drag=True, capture_wheel=True, cursor="pointer")

    def _handle_track_roll_pointer_down(self, ctx: Any, sx: float, sy: float, btn: str, mods: Mapping[str, Any]) -> None:
        track = self._active_track()
        if track is None or not self._tr_roll_staves_cache:
            return
        # Alt+Click ghost switches directly to that sibling lane!
        if btn == "left" and mods.get("alt"):
            for gx, gy, gw, gh, s_idx, _pid, _sb in reversed(self._tr_roll_ghost_boxes):
                if gx <= sx <= gx + gw and gy <= sy <= gy + gh:
                    self._tr_roll_staff_idx = s_idx
                    return
        gx, gy, gw, gh = self._tr_roll_grid_rect
        if not (gx <= sx <= gx + gw and gy <= sy <= gy + gh):
            return
        st = self._tr_roll_staves_cache[max(0, min(len(self._tr_roll_staves_cache) - 1, self._tr_roll_staff_idx))]
        track_beat = max(0.0, self.tr_left_beat + (sx - gx) / max(8.0, self.tr_px_per_beat))
        row_i = int(math.floor((sy - gy) / max(8.0, self._tr_roll_row_h)))
        pitch = max(SCORE_ROLL_MIN_PITCH, min(SCORE_ROLL_MAX_PITCH, self._tr_roll_top_pitch - row_i))
        g = self.controller.graph

        # Find the clip event covering `track_beat` on the active staff (or nearest clip)
        ev_hit: TrackPhraseEvent | None = None
        for ev in st.events:
            if ev.phrase_id and ev.phrase_id in g and ev.start_beat - 1e-4 <= track_beat <= ev.start_beat + ev.dur_beats + 1e-4:
                ev_hit = ev
                break
        if ev_hit is None and st.events:
            ev_hit = min(st.events, key=lambda e: abs(e.start_beat - track_beat))
        if ev_hit is None or not ev_hit.phrase_id or ev_hit.phrase_id not in g:
            return
        pn = g.get(ev_hit.phrase_id)
        if not pn.is_editable:
            ctx.toast("Derived phrase is read-only — thaw it first")
            return
        local_b = max(0.0, track_beat - ev_hit.start_beat)
        notes = list(pn.payload.get("notes") or [])

        if btn == "right":
            for n_idx in range(len(notes) - 1, -1, -1):
                nt = notes[n_idx]
                if int(nt.get("pitch", -1)) == pitch:
                    ns = float(Decimal(str(nt.get("start_beat", "0"))))
                    nd = _note_dur(nt)
                    if ns - 0.15 <= local_b <= ns + nd + 0.15:
                        self.run_command(format_command("note.delete", pn.id, idx=n_idx), ctx=ctx, toast=False)
                        return
            return

        if btn == "left":
            step = max(0.0625, float(self.snap_beats))
            snapped = round(local_b / step) * step
            dur = round(step, 4)
            ok_lock, dur = self._check_track_roll_harmony_lock(ctx, ev_hit.start_beat + snapped, pitch, dur)
            if not ok_lock:
                return
            self.run_command(
                format_command("note.add", pn.id, beat=round(snapped, 4), dur=round(dur, 4), pitch=pitch, vel=100),
                ctx=ctx,
                toast=False,
            )

    # --- Track Editor Multi-Stave `Sheet` View (`SPEC-063`) ---

    def _render_track_sheet_body(
        self,
        ctx: Any,
        track: Node,
        *,
        tx: float,
        ty: float,
        tw: float,
        th: float,
    ) -> None:
        """Render multi-stave engraved Partituuri directly from the active Track's lanes (`SPEC-063`)."""
        nb = self.notebook
        sc = ctx.screen
        C = self.gesso.Color
        g = self.controller.graph
        bpm = float(self._get_bpm())
        staves = project_track_staves(g, track.id, bpm=bpm, include_muted=False, lane_overrides=self._tr_derived_lane_ms)
        ts = str(track.payload.get("time_sig") or "4/4")
        bpb = max(0.25, beats_per_bar(ts))
        tot_b = self._tr_total_beats(track)
        tot_bars = max(1, int(math.ceil(tot_b / bpb)))
        eff_key = self._get_key()

        # Compact header bar with MusicXML & PDF export straight from the Track!
        sc.rounded_rect(tx + 4.0, ty + 4.0, tw - 8.0, 30.0, corner_radius=5.0, fill=C.from_hex(0x0D1526), border_width=1.0, border_color=C.from_hex(0x1E293B))
        sc.text(
            tx + 12.0, ty + 12.0,
            f"Track Partituuri ({len(staves)} staves · {tot_bars} bars · {eff_key} · {ts})",
            font_size=10.2, mono=True, bold=True, color=C.from_hex(0xCBD5E1),
        )
        nb.button("btn_tr_export_mxml", "⬇ MusicXML", accent=C.from_hex(0x1D4ED8), rect=(tx + tw - 186.0, ty + 7.0, 86.0, 24.0))
        nb.button("btn_tr_export_pdf", "⬇ Sheet PDF", accent=C.from_hex(0x6D28D9), rect=(tx + tw - 94.0, ty + 7.0, 86.0, 24.0))

        body_y = ty + 38.0
        body_h = max(100.0, th - 38.0 - TR_HSCROLL_H - 4.0)
        if not staves:
            sc.text(tx + 24.0, body_y + 36.0, "No phrase-backed clips on this Track to engrave.", font_size=11.0, mono=True, color=C.from_hex(0x94A3B8))
            return

        line_gap = 8.5
        pre_items: list[dict[str, Any]] = []
        shared_header_w = 72.0
        for idx, st in enumerate(staves):
            comb_notes = build_combined_staff_notes(g, st)
            eng = engrave_phrase_to_measures(
                comb_notes,
                length_bars=float(tot_bars),
                time_sig=ts,
                key=eff_key,
                clef=st.clef,
            )
            shared_header_w = max(shared_header_w, compute_staff_header_width(eng, line_gap))
            row_h = max(96.0, recommended_staff_height(eng.clef, line_gap, has_lyrics=False))
            pre_items.append(
                {
                    "idx": idx,
                    "staff": st,
                    "engraved": eng,
                    "height": row_h,
                    "color": SCORE_STAFF_PALETTE[idx % len(SCORE_STAFF_PALETTE)],
                }
            )

        rail_w = 124.0
        staff_area_x = tx + rail_w
        staff_area_w = max(140.0, tw - rail_w - 8.0)
        mx0 = staff_area_x + shared_header_w
        mw = max(60.0, staff_area_w - shared_header_w)
        self._tr_sheet_measure_x0 = mx0
        self._tr_sheet_measure_w = mw

        sc.push_clip(tx + 4.0, body_y, tw - 8.0, body_h)
        cy = body_y + 6.0 - self._tr_sheet_scroll_y
        first_visible_top: float | None = None
        last_visible_bot: float | None = None
        for it in pre_items:
            st = it["staff"]
            eng = it["engraved"]
            row_h = float(it["height"])
            row_top = cy
            row_bot = cy + row_h
            cy = row_bot
            if row_bot < body_y or row_top > body_y + body_h:
                continue
            sc.rounded_rect(tx + 6.0, row_top + 4.0, rail_w - 10.0, row_h - 8.0, corner_radius=5.0, fill=C.from_hex(0x0E1627), border_width=0.8, border_color=C.from_hex(0x1E293B))
            sc.rounded_rect(tx + 8.0, row_top + 8.0, 4.0, max(12.0, row_h - 16.0), corner_radius=2.0, fill=C.from_hex(it["color"]))
            sc.text(tx + 16.0, row_top + 18.0, self._trunc(st.label, rail_w - 24.0, 10.0, bold=True), font_size=10.0, bold=True, color=C.from_hex(0xE2E8F0))
            sc.text(tx + 16.0, row_top + 34.0, f"{st.clef} · {st.channel}", font_size=8.6, mono=True, color=C.from_hex(0x64748B))
            sout = draw_engraved_staff(
                sc,
                C,
                eng,
                staff_area_x,
                row_top,
                staff_area_w,
                row_h,
                left_beat=self.tr_left_beat,
                px_per_beat=self.tr_px_per_beat,
                line_gap=line_gap,
                selected_note_indices=(),
                is_derived=False,
                phrase_id="",
                staff_id=st.staff_id,
                show_bar_numbers=(it["idx"] == 0),
                header_w_override=shared_header_w,
                accent_hex=0xF8FAFC,
            )
            sc.rounded_rect(tx + 4.0, row_bot - 1.0, tw - 8.0, 1.0, fill=C.from_hex(0x162033))
            if first_visible_top is None and sout.sub_staves:
                first_visible_top = sout.sub_staves[0].step_to_y(8)
            if sout.sub_staves:
                last_visible_bot = sout.sub_staves[-1].step_to_y(0)

        # Continuous vertical system brace & barlines connecting all visible Track staves
        if len(pre_items) >= 2 and first_visible_top is not None and last_visible_bot is not None:
            sys_h = max(1.0, last_visible_bot - first_visible_top)
            sc.rounded_rect(staff_area_x + 7.5, first_visible_top, 2.2, sys_h, fill=C.from_hex(0x94A3B8))
            sc.push_clip(mx0, body_y, mw, body_h)
            for b_i in range(1, tot_bars):
                bx = mx0 + (b_i * bpb - self.tr_left_beat) * self.tr_px_per_beat
                if mx0 <= bx <= mx0 + mw:
                    sc.rounded_rect(bx, first_visible_top, 1.0, sys_h, fill=C.from_hex(0x334155))
            sc.pop_clip()
        sc.pop_clip()

        # Horizontal scrollbar
        hs_y = ty + th - TR_HSCROLL_H
        sc.rounded_rect(mx0, hs_y, mw, TR_HSCROLL_H, fill=C.from_hex(0x0A101E))
        vis_b = mw / max(8.0, self.tr_px_per_beat)
        max_l = max(0.0, tot_b - vis_b)
        frac_w = min(1.0, vis_b / max(1.0, tot_b))
        thumb_w = max(32.0, mw * frac_w)
        thumb_x = mx0 + ((self.tr_left_beat / max_l) * max(0.0, mw - thumb_w) if max_l > 1e-4 else 0.0)
        sc.rounded_rect(thumb_x, hs_y + 2.0, thumb_w, TR_HSCROLL_H - 4.0, corner_radius=4.0, fill=C.from_hex(0x38BDF8 if max_l > 1e-4 else 0x334155))
        sc.hit_region("track_hscroll", mx0, hs_y, mw, TR_HSCROLL_H, capture_drag=True, capture_wheel=True, cursor="pointer")

    def _build_phrase_track_context_items(self, phrase: Node) -> list[tuple[str, str, int]]:
        """When Track Editor is active, offer 1-click Resolve/Render Take with the chambered Voice -> Track."""
        focal = self._focal_node()
        if focal is None or focal.kind != "track" or not focal.is_editable:
            return []
        vo = self._active_voice()
        if vo is None:
            return []
        lanes = list(focal.payload.get("lanes") or [])
        lane_id = self._tr_selected_lane_id if any(ln.get("lane_id") == self._tr_selected_lane_id for ln in lanes) else (lanes[0]["lane_id"] if lanes else "lane_1")
        next_beat = 0.0
        for cl in focal.payload.get("clips") or ():
            if cl.get("lane_id") == lane_id:
                end_b = float(cl.get("start_beat", 0.0)) + self._clip_core_beats(cl)
                next_beat = max(next_beat, math.ceil(end_b))
        existing = self.controller.runner.find_existing_phrase_voice_take(self.controller.graph, phrase.id, vo.id)
        v_lbl = _display_name(vo)[:16]
        cmd_s = format_command(
            "track.add_clip",
            focal.id,
            phrase.id,
            lane=lane_id,
            beat=next_beat,
            voice=vo.id,
            render=True,
            seed=self.seed_value,
            **{"async": True},
        )
        if existing is not None:
            return [(f"◉ Place Take ({v_lbl}) → Track", cmd_s, 0x0284C7)]
        return [(f"✦ Render ({v_lbl}) → Track", cmd_s, 0x7C3AED)]

    # --- Widget Handlers ---

    def _wire_track_compose_handlers(self, nb: Any) -> None:
        self._wire_track_chords_handlers(nb)
        self._wire_track_recipes_handlers(nb)
        @nb.on_change("tr_view_tabs")
        def _on_tr_view_tabs(ctx: Any) -> None:
            mode = str(ctx.value("tr_view_tabs") or "timeline").strip().lower()
            if mode in ("timeline", "roll", "sheet") and mode != self.track_view_mode:
                self.run_command(format_command("view.track_mode", mode), ctx=ctx, toast=False)

        @nb.on_click("btn_tr_freeze_drafts")
        def _on_tr_freeze_drafts(ctx: Any) -> None:
            tr = self._active_track()
            if tr is not None:
                self.run_command(format_command("track.freeze_drafts", tr.id, seed=self.seed_value, **{"async": True}), ctx=ctx)

        @nb.on_click("btn_tr_add_draft")
        def _on_tr_add_draft(ctx: Any) -> None:
            tr = self._active_track()
            if tr is None:
                return
            ph = self._active_phrase()
            vo = self._active_voice()
            if ph is None:
                res_p = self.run_command("phrase.create", ctx=ctx, toast=False)
                if not res_p.ok:
                    return
                pid = str(res_p.data["node"]["id"])
            else:
                pid = ph.id
            vid = vo.id if vo is not None else None
            lane_id = self._tr_selected_lane_id or (
                str((tr.payload.get("lanes") or [{}])[0].get("lane_id") or "lane_1")
            )
            self.run_command(
                format_command("track.add_clip", tr.id, pid, lane=lane_id, beat=round(max(0.0, self.tr_left_beat), 2), voice=vid),
                ctx=ctx,
            )

        @nb.on_click("btn_tr_export_mxml")
        def _on_tr_export_mxml(ctx: Any) -> None:
            tr = self._active_track()
            if tr is not None:
                self.run_command(format_command("export.musicxml", tr.id), ctx=ctx)

        @nb.on_click("btn_tr_export_pdf")
        def _on_tr_export_pdf(ctx: Any) -> None:
            tr = self._active_track()
            if tr is not None:
                self.run_command(format_command("export.pdf", tr.id), ctx=ctx)

        @nb.on_click("btn_pr_trk_ctx")
        def _on_pr_trk_ctx(ctx: Any) -> None:
            self.run_command("view.phrase_context next", ctx=ctx, toast=False)

        @nb.on_click("btn_pr_trk_ghosts")
        def _on_pr_trk_ghosts(ctx: Any) -> None:
            self.run_command("view.phrase_context keep ghosts=toggle", ctx=ctx, toast=False)

        @nb.on_click("btn_pr_play_in_trk")
        def _on_pr_play_in_trk(ctx: Any) -> None:
            if self._play_loading or (self.is_playing and self.play_mode == "track" and self.pr_draft_inject_enabled):
                self.run_command("transport.stop", ctx=ctx, toast=False)
            else:
                self.run_command("transport.play phrase_ctx", ctx=ctx, toast=False)

    def _render_track_view_controls(
        self,
        ctx: Any,
        track: Node,
        *,
        bx: float,
        limit_x: float,
        compact: bool,
    ) -> float:
        """Render `Timeline | Roll | Sheet` switcher & optional `✦ Freeze (N)` pill on Track toolbar."""
        nb = self.notebook
        C = self.gesso.Color
        tabs_w = 136.0 if compact else 156.0
        if bx + tabs_w <= limit_x:
            nb.segmented_tabs(
                "tr_view_tabs",
                [("timeline", "Time" if compact else "Timeline"), ("roll", "Roll"), ("sheet", "Sheet")],
                value=self.track_view_mode,
                rect=(bx, 87.0, tabs_w, 28.0),
            )
            bx += tabs_w + 5.0
        n_drafts = self._track_draft_clip_count(track)
        if n_drafts > 0 and track.is_editable:
            fr_w = 80.0 if compact else 92.0
            if bx + fr_w <= limit_x:
                nb.button(
                    "btn_tr_freeze_drafts",
                    f"✦ Frz ({n_drafts})" if compact else f"✦ Freeze ({n_drafts})",
                    accent=C.from_hex(0x0D9488),
                    rect=(bx, 87.0, fr_w, 28.0),
                )
                bx += fr_w + 5.0
        return bx

    def _render_phrase_track_ctx_take_bar_controls(
        self,
        ctx: Any,
        phrase: Node | None,
        *,
        right_x: float,
        bar_y: float,
        min_x: float,
    ) -> float:
        """Render compact Revolver Track-Context controls (`Ctx @B<n>`, `◉`, `▶ In Trk`) in Phrase Take Bar.

        Returns the updated left edge `right_x` so Take Bar text truncates cleanly with zero overlap.
        """
        if phrase is None:
            return right_x
        p_ctx, idx, cnt = self._current_phrase_track_context(phrase)
        if p_ctx is None:
            return right_x
        nb = self.notebook
        C = self.gesso.Color
        is_ctx_load = self._play_loading and self.play_mode == "track" and self.pr_draft_inject_enabled
        is_ctx_play = self.is_playing and self.play_mode == "track" and self.pr_draft_inject_enabled
        play_w = 68.0
        ghost_w = 26.0
        ctx_lbl = f"B{p_ctx.bar_1based}" + (f" ({idx + 1}/{cnt})" if cnt > 1 else "")
        ctx_w = max(46.0, min(88.0, len(ctx_lbl) * 6.4 + 14.0))
        tot_w = ctx_w + 4.0 + ghost_w + 4.0 + play_w + 6.0
        if right_x - tot_w < min_x:
            return right_x

        px_play = right_x - play_w - 6.0
        px_gh = px_play - ghost_w - 4.0
        px_ctx = px_gh - ctx_w - 4.0
        nb.button(
            "btn_pr_trk_ctx",
            ctx_lbl if self.pr_track_ctx_enabled else "Ctx Off",
            accent=C.from_hex(0x0F766E if self.pr_track_ctx_enabled else 0x334155),
            rect=(px_ctx, bar_y + 2.0, ctx_w, 28.0),
        )
        nb.button(
            "btn_pr_trk_ghosts",
            "◉" if self.pr_track_ctx_show_ghosts else "◌",
            accent=C.from_hex(0x0284C7 if (self.pr_track_ctx_enabled and self.pr_track_ctx_show_ghosts) else 0x334155),
            rect=(px_gh, bar_y + 2.0, ghost_w, 28.0),
        )
        nb.button(
            "btn_pr_play_in_trk",
            "⏳" if is_ctx_load else ("■ Trk" if is_ctx_play else "▶ Trk"),
            accent=C.from_hex(0xF59E0B if is_ctx_load else (0xEF4444 if is_ctx_play else 0x0D9488)),
            rect=(px_play, bar_y + 2.0, play_w, 28.0),
        )
        return px_ctx

    def _get_clip_peaks(self, sha: str, bins: int = 48) -> list[float]:
        if not sha:
            return []
        cached = self._waveform_cache.get(sha)
        if cached is not None:
            return cached
        if not self.controller.blob_store.has(sha):
            self._waveform_cache[sha] = []
            return []
        try:
            peaks = read_audio_peaks(self.controller.blob_store.path_for(sha), bins=bins)
            self._waveform_cache[sha] = peaks
            return peaks
        except Exception:
            self._waveform_cache[sha] = []
            return []

    def _clip_timing_beats(self, clip: Mapping[str, Any]) -> tuple[float, float, float]:
        """Return `(lead_in_beats, core_beats, tail_beats)` for a Track clip (`SPEC-027` + `SPEC-063` + `BUG-090`)."""
        return compute_clip_timing_beats(self.controller.graph, clip, bpm=self._get_bpm())

    def _inject_live_draft_buffers(
        self,
        *,
        track: Node | None = None,
        draft_plan: Mapping[str, Any] | None,
        ph_plan: Mapping[str, Any] | None,
        ch_bufs: dict[str, np.ndarray],
        ch_clip_sigs: dict[str, list[tuple[Any, ...]]],
        bpm: float,
        sr: int,
        sec_per_beat: float,
        tempo_map: Any,
        max_end_frame: int,
        total_frames: int,
    ) -> tuple[int, int]:
        """Mix live Score draft staves (`SPEC-062`) & Phrase-in-Track substitutions (`SPEC-063`) into `ch_bufs`."""
        g = self.controller.graph
        if draft_plan is not None:
            sc_n = g.get(draft_plan["score_id"]) if draft_plan["score_id"] in g else None
            if sc_n is not None and sc_n.kind == "score":
                draft_staves = self._synthesize_score_draft_staves(sc_n, bpm=bpm, sr=sr)
                for ab in draft_plan["anchor_beats"]:
                    ab_s = tempo_map.beat_to_sec(float(ab)) if not tempo_map.is_constant else (float(ab) * sec_per_beat)
                    ab_f = max(0, int(round(ab_s * sr)))
                    for d_ck, d_buf, d_sig in draft_staves:
                        end_f = ab_f + len(d_buf)
                        max_end_frame = max(max_end_frame, end_f)
                        total_frames = max(total_frames, end_f)
                        buf = ch_bufs.get(d_ck)
                        if buf is None:
                            buf = np.zeros((end_f, 2), dtype=np.float32)
                        elif len(buf) < end_f:
                            padded = np.zeros((end_f, 2), dtype=np.float32)
                            padded[: len(buf)] = buf
                            buf = padded
                        buf[ab_f:end_f] += d_buf
                        ch_bufs[d_ck] = buf
                        ch_clip_sigs.setdefault(d_ck, []).append((*d_sig, ab_f, len(d_buf)))

        if ph_plan is not None and ph_plan["sub_events"]:
            for ev in ph_plan["sub_events"]:
                if ev.phrase_id not in g or g.get(ev.phrase_id).kind != "phrase":
                    continue
                vn_s = g.get(ev.voice_id) if (ev.voice_id in g and g.get(ev.voice_id).kind == "voice") else None
                d_buf, d_lead_s, d_sig = self._synthesize_draft_phrase_pcm(g.get(ev.phrase_id), vn_s, bpm=bpm, sr=sr)
                ab_s = (tempo_map.beat_to_sec(ev.start_beat) if not tempo_map.is_constant else (ev.start_beat * sec_per_beat)) - d_lead_s
                ab_f = max(0, int(round(ab_s * sr)))
                end_f = ab_f + len(d_buf)
                max_end_frame = max(max_end_frame, end_f)
                total_frames = max(total_frames, end_f)
                buf = ch_bufs.get(ev.channel)
                if buf is None:
                    buf = np.zeros((end_f, 2), dtype=np.float32)
                elif len(buf) < end_f:
                    padded = np.zeros((end_f, 2), dtype=np.float32)
                    padded[: len(buf)] = buf
                    buf = padded
                buf[ab_f:end_f] += d_buf
                ch_bufs[ev.channel] = buf
                ch_clip_sigs.setdefault(ev.channel, []).append((*d_sig, ab_f, len(d_buf)))

        max_end_frame, total_frames = self._inject_chord_audition_buffer(
            track=track,
            ch_bufs=ch_bufs,
            ch_clip_sigs=ch_clip_sigs,
            bpm=bpm,
            sr=sr,
            sec_per_beat=sec_per_beat,
            tempo_map=tempo_map,
            max_end_frame=max_end_frame,
            total_frames=total_frames,
        )
        return max_end_frame, total_frames
