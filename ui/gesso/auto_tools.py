"""Interactive Track & Mixer FX Automation Tools Mixin (`ui/gesso/auto_tools.py`).

Provides tactile mouse-driven UI controls for creating and editing Track automations without CLI commands:
  1. Dynamic Track `+ Auto` target picker discovering presets, channel WASM FX knobs (`<idx>:knob.<id>`),
     Voice WASM synth knobs (`knob.<id>`), and Master Tempo (`bpm`).
  2. Selected Automation Block Inspector strip on the Track bottom bar (switch target param, channel,
     start beat, duration, `⇄ Flip`, `✎ Curve`, `× Del`) + direct right-edge drag resize & double-click edit.
  3. 1-click `∿` Automate button on every WASM FX knob row inside the Mixer FX Rack.
"""
from __future__ import annotations

from core.track_harmony import find_chord_lane
from .shared import *  # noqa: F401,F403


class GessoAutomationToolsMixin:
    def _find_mixer_channel_by_key(self, channel_key: str) -> Node | None:
        ck = str(channel_key or "").strip().lower()
        if not ck:
            return None
        g = self.controller.graph
        board = self._active_mix_board()
        if board is not None:
            if ck == "master":
                return board
            for cid in board.payload.get("channel_ids") or ():
                if str(cid) in g:
                    cn = g.get(str(cid))
                    if cn.kind == "mix_channel" and str(cn.payload.get("channel_key") or cn.id).strip().lower() == ck:
                        return cn
        for cn in g.nodes(kind="mix_channel"):
            if str(cn.payload.get("channel_key") or cn.id).strip().lower() == ck:
                return cn
        return None

    def _collect_track_auto_targets(self, track: Node | None, channel_key: str) -> list[dict[str, Any]]:
        """Collect all automatable targets for the active Track lane's channel (presets + FX knobs + synth knobs + BPM)."""
        g = self.controller.graph
        ch_clean = str(channel_key or "master").strip() or "master"
        targets: list[dict[str, Any]] = []

        # 1. Classic presets (Fade In/Out, Boost, Duck, Pan L->R / R->L)
        for pkey, pspec in AUTOMATION_PRESETS.items():
            targets.append({
                "key": f"preset:{pkey}",
                "label": str(pspec["label"]),
                "kind": "preset",
                "preset": pkey,
                "channel": ch_clean,
                "param": str(pspec["param"]),
                "lo": -12.0 if pspec["param"] == "gain_db" else -0.8,
                "hi": 0.0 if pspec["param"] == "gain_db" else 0.8,
            })

        # 2. All Mixer Sends on this lane's channel (`send.<send_id>` dub-throw automation, `SPEC-089`)
        ch_node = self._find_mixer_channel_by_key(ch_clean)
        send_owner = ch_node if ch_node is not None else (self._active_mix_board() if ch_clean.lower() == "master" else None)
        if send_owner is not None:
            for s_item in send_owner.payload.get("sends") or ():
                sid = str(s_item.get("send_id") or "").strip()
                if not sid:
                    continue
                tgt_id = str(s_item.get("target_channel_id") or "")
                tgt_lbl = (
                    _display_name(g.get(tgt_id)).replace("Mix: ", "").replace(" (Send)", "").strip()[:14]
                    if (tgt_id and tgt_id in g)
                    else sid[:14]
                )
                p_str = f"send.{sid}"
                targets.append({
                    "key": f"param:{p_str}",
                    "label": f"↗ Send · {tgt_lbl}",
                    "kind": "custom",
                    "channel": ch_clean,
                    "param": p_str,
                    "lo": 0.0,
                    "hi": 0.85,
                })

        # 3. All enabled WASM FX knobs on this lane's Mixer channel (and Master bus if master)
        if ch_node is not None:
            fx_id = str(ch_node.payload.get("fx_chain_node_id") or "")
            if fx_id and fx_id in g:
                fx_node = g.get(fx_id)
                wasm_fx_by_id = {c.id: c for c in self._get_wasm_fx_cartridges()}
                for mi, mod in enumerate(fx_node.payload.get("modules") or ()):
                    if str(mod.get("type") or "").lower() != "wasm_fx":
                        continue
                    wc = wasm_fx_by_id.get(str(mod.get("cartridge_id") or ""))
                    if wc is None:
                        continue
                    short_fx = wc.name.split("(")[0].strip()[:12]
                    for kspec in wc.knobs:
                        p_str = f"{mi}:knob.{kspec.id}"
                        targets.append({
                            "key": f"param:{p_str}",
                            "label": f"⚡ {short_fx} · {kspec.label}",
                            "kind": "custom",
                            "channel": ch_clean,
                            "param": p_str,
                            "lo": float(kspec.min_val),
                            "hi": float(kspec.max_val),
                        })

        # 3. Chambered WASM Synth Voice knobs (for per-block synth knob automation!)
        wv_pair = self._active_wasm_voice()
        if wv_pair is not None:
            _wv, cart = wv_pair
            short_v = _display_name(_wv)[:10]
            for kspec in cart.knobs:
                p_str = f"knob.{kspec.id}"
                targets.append({
                    "key": f"param:{p_str}",
                    "label": f"♪ {short_v} · {kspec.label}",
                    "kind": "custom",
                    "channel": ch_clean,
                    "param": p_str,
                    "lo": float(kspec.min_val),
                    "hi": float(kspec.max_val),
                })

        # 4. Master Tempo Map (`master · bpm`)
        cur_bpm = round(float(self._get_bpm()), 1)
        targets.append({
            "key": "bpm:master",
            "label": "BPM · Tempo Ramp",
            "kind": "custom",
            "channel": "master",
            "param": "bpm",
            "lo": cur_bpm,
            "hi": min(320.0, cur_bpm + 12.0),
        })
        return targets

    def _set_track_cursor_beat(self, beat: float | None) -> None:
        """Set Track insert/paste cursor beat and bump monotonic freshness sequence (`BUG-089`)."""
        self._tr_cursor_beat = None if beat is None else round(max(0.0, float(beat)) * 2.0) / 2.0
        self._tr_cursor_seq = int(getattr(self, "_tr_cursor_seq", 0)) + 1

    def _mark_track_selection_changed(self) -> None:
        """Mark Track item selection as at least as recent as the current cursor beat (`BUG-089`)."""
        self._tr_sel_seq = int(getattr(self, "_tr_cursor_seq", 0))

    def _tr_visible_window(self, track: Node | None = None) -> tuple[float, float]:
        vis_lo = max(0.0, float(self.tr_left_beat))
        vis_b = max(4.0, float(self._tr_visible_beats(track)))
        return vis_lo, vis_lo + vis_b

    def _tr_is_beat_visible(self, beat: float, track: Node | None = None, *, margin_right: float = 0.5) -> bool:
        vis_lo, vis_hi = self._tr_visible_window(track)
        return (vis_lo - 1e-4) <= float(beat) <= (vis_hi - margin_right)

    def _tr_screen_fallback_beat(self, track: Node) -> float:
        """Pick a clean beat inside the currently visible Track viewport (`BUG-089`)."""
        vis_lo, vis_hi = self._tr_visible_window(track)
        if vis_lo <= 1e-4:
            return 0.0
        bpb = max(1.0, beats_per_bar(str(track.payload.get("time_sig") or "4/4")))
        bar_b = math.ceil(vis_lo / bpb) * bpb
        if bar_b <= vis_hi - 1.0:
            return round(bar_b, 4)
        return round(math.ceil(vis_lo * 2.0) / 2.0, 4)

    def _ensure_track_range_visible(self, track: Node | None, start_beat: float, end_beat: float) -> None:
        """Pan `tr_left_beat` smoothly only when `[start_beat, end_beat]` lies outside the visible viewport (`BUG-089`)."""
        if track is None:
            return
        vis_lo, vis_hi = self._tr_visible_window(track)
        vis_b = max(4.0, vis_hi - vis_lo)
        sb = max(0.0, float(start_beat))
        eb = max(sb + 1.0, float(end_beat))
        if sb >= vis_lo - 1e-4 and eb <= vis_hi + 1e-4:
            return
        if sb < vis_lo:
            self._set_tr_left_beat(max(0.0, sb - vis_b * 0.15), track)
        elif eb > vis_hi:
            if (eb - sb) <= vis_b * 0.85:
                self._set_tr_left_beat(max(0.0, eb - vis_b * 0.80), track)
            else:
                self._set_tr_left_beat(max(0.0, sb - vis_b * 0.10), track)

    def _clip_core_beats(self, clip: Mapping[str, Any]) -> float:
        """Return musical core span in beats (excluding reverb/release tail) so `Dup`/`Ctrl+D`/Paste lands on top of tails (`BUG-106`)."""
        _lead_b, core_b, _tail_b = self._clip_timing_beats(clip)
        return max(0.25, core_b)

    def _payload_span_beats(self, payload: Mapping[str, Any]) -> float:
        max_e = 0.0
        for cl in payload.get("clips") or ():
            try:
                dur = self._clip_core_beats(cl)
            except Exception:
                dur = 4.0
            max_e = max(max_e, float(cl.get("rel_beat", 0.0)) + dur)
        for au in payload.get("autos") or ():
            max_e = max(max_e, float(au.get("rel_beat", 0.0)) + float(au.get("duration_beats", 4.0)))
        return max(1.0, max_e)

    @staticmethod
    def _non_overlapping_paste_offset(tr: Node, payload: Mapping[str, Any], start_offset: float) -> float:
        """Advance `start_offset` if any pasted automation would overlap an existing same-(channel,param) automation."""
        autos_in = list(payload.get("autos") or ())
        existing = list(tr.payload.get("automations") or ())
        if not autos_in or not existing:
            return max(0.0, float(start_offset))
        off = max(0.0, float(start_offset))
        for _ in range(48):
            bumped = False
            for pa in autos_in:
                ch = str(pa.get("channel") or "master").strip().lower()
                pm = str(pa.get("param") or "gain_db").strip().lower()
                s0 = off + float(pa.get("rel_beat", 0.0))
                s1 = s0 + float(pa.get("duration_beats", 4.0))
                for ex in existing:
                    if str(ex.get("channel") or "").strip().lower() != ch or str(ex.get("param") or "").strip().lower() != pm:
                        continue
                    e0 = float(ex.get("start_beat", 0.0))
                    e1 = e0 + float(ex.get("duration_beats", 4.0))
                    if s0 < e1 - 1e-6 and s1 > e0 + 1e-6:
                        off = math.ceil(e1 - float(pa.get("rel_beat", 0.0)))
                        bumped = True
                        break
                if bumped:
                    break
            if not bumped:
                break
        return max(0.0, off)

    def _resolve_non_overlapping_track_offset(self, tr: Node, payload: Mapping[str, Any], target_beat: float) -> float:
        """Find a non-overlapping Track paste/duplicate beat near `target_beat`, preferring a free on-screen slot (`BUG-089`)."""
        tgt = max(0.0, float(target_beat))
        if not (payload.get("autos") or ()):
            return round(tgt * 4.0) / 4.0
        cand = self._non_overlapping_paste_offset(tr, payload, tgt)
        vis_lo, vis_hi = self._tr_visible_window(tr)
        if cand > tgt + 1e-6 and self._tr_is_beat_visible(tgt, tr) and cand >= vis_hi - 0.5:
            # Collision pushed the item off-screen right: search for a free gap inside the visible viewport first!
            span_b = self._payload_span_beats(payload)
            best_vis: float | None = None
            probe = max(0.0, math.ceil(vis_lo * 2.0) / 2.0)
            for _ in range(48):
                if probe >= vis_hi - 0.5:
                    break
                free_b = self._non_overlapping_paste_offset(tr, payload, probe)
                if free_b >= vis_hi - 0.5:
                    break
                if best_vis is None or abs(free_b - tgt) < abs(best_vis - tgt):
                    best_vis = free_b
                if free_b < tgt:
                    step_b = max(1.0, min(span_b, tgt - free_b))
                    probe = free_b + step_b
                else:
                    probe = free_b + max(1.0, span_b)
            if best_vis is not None:
                return max(0.0, round(best_vis * 4.0) / 4.0)
        return max(0.0, round(cand * 4.0) / 4.0)

    def _resolve_track_paste_beat(self, tr: Node, *, from_keyboard: bool = False) -> float:
        """Pick smart Track Paste beat: visible cursor > mouse hover (kbd) > visible selection end > visible loop > screen (`BUG-089`)."""
        cur_b = getattr(self, "_tr_cursor_beat", None)
        cursor_fresh = int(getattr(self, "_tr_cursor_seq", 0)) > int(getattr(self, "_tr_sel_seq", 0))
        sel_clips = [cl for cl in (tr.payload.get("clips") or ()) if str(cl.get("clip_id")) in self._tr_selected_clip_ids]
        sel_autos = [au for au in (tr.payload.get("automations") or ()) if str(au.get("auto_id")) in self._tr_selected_auto_ids]
        has_sel = bool(sel_clips or sel_autos)
        sel_min = min(
            [float(cl.get("start_beat", 0.0)) for cl in sel_clips]
            + [float(au.get("start_beat", 0.0)) for au in sel_autos],
            default=0.0,
        )
        sel_end = max(
            [float(cl.get("start_beat", 0.0)) + self._clip_core_beats(cl) for cl in sel_clips]
            + [float(au.get("start_beat", 0.0)) + float(au.get("duration_beats", 4.0)) for au in sel_autos],
            default=0.0,
        )
        if cur_b is not None and self._tr_is_beat_visible(cur_b, tr) and ((not has_sel) or cursor_fresh):
            return round(max(0.0, float(cur_b)) * 4.0) / 4.0
        if from_keyboard:
            hov_b = getattr(self, "_tr_hover_beat", None)
            if hov_b is not None and self._tr_is_beat_visible(hov_b, tr):
                if (not has_sel) or not (sel_min - 0.5 <= float(hov_b) <= sel_end + 0.5):
                    return round(max(0.0, float(hov_b)) * 2.0) / 2.0
        if has_sel and self._tr_is_beat_visible(sel_end, tr):
            return float(math.ceil(sel_end))
        if self._tr_loop_range is not None and self._tr_is_beat_visible(min(self._tr_loop_range), tr):
            return round(max(0.0, float(min(self._tr_loop_range))) * 4.0) / 4.0
        if cur_b is not None and self._tr_is_beat_visible(cur_b, tr):
            return round(max(0.0, float(cur_b)) * 4.0) / 4.0
        return self._tr_screen_fallback_beat(tr)

    def _resolve_track_duplicate_beat(self, tr: Node, sel_min: float, sel_end: float) -> float:
        """Pick smart Track Duplicate beat: fresh visible cursor > sequential after visible selection > on-screen (`BUG-089`)."""
        cur_b = getattr(self, "_tr_cursor_beat", None)
        cursor_fresh = int(getattr(self, "_tr_cursor_seq", 0)) > int(getattr(self, "_tr_sel_seq", 0))
        if cursor_fresh and cur_b is not None and self._tr_is_beat_visible(cur_b, tr):
            return round(max(0.0, float(cur_b)) * 4.0) / 4.0
        vis_lo, vis_hi = self._tr_visible_window(tr)
        if sel_min < vis_hi - 1e-4 and sel_end > vis_lo + 1e-4:
            return float(sel_end)
        if cur_b is not None and self._tr_is_beat_visible(cur_b, tr):
            return round(max(0.0, float(cur_b)) * 4.0) / 4.0
        if self._tr_loop_range is not None and self._tr_is_beat_visible(min(self._tr_loop_range), tr):
            return round(max(0.0, float(min(self._tr_loop_range))) * 4.0) / 4.0
        return self._tr_screen_fallback_beat(tr)

    def _next_free_auto_beat(self, track: Node, channel: str, param: str, dur: float = 4.0) -> float:
        """Pick the earliest non-overlapping beat under the Track cursor or inside the visible viewport (`BUG-089`)."""
        cur_b = getattr(self, "_tr_cursor_beat", None)
        if cur_b is not None and self._tr_is_beat_visible(cur_b, track):
            pref_b = float(cur_b)
        elif self._tr_loop_range is not None and self._tr_is_beat_visible(min(self._tr_loop_range), track):
            pref_b = float(min(self._tr_loop_range))
        else:
            pref_b = self._tr_screen_fallback_beat(track)
        synth = {"clips": [], "autos": [{"rel_beat": 0.0, "channel": channel, "param": param, "duration_beats": float(dur)}]}
        return round(self._resolve_non_overlapping_track_offset(track, synth, pref_b), 4)

    def _add_track_auto_from_target(
        self,
        track: Node,
        target: Mapping[str, Any],
        *,
        lane_id: str,
        dur: float = 4.0,
        ctx: Any | None = None,
    ) -> Any:
        ch = str(target.get("channel") or "master")
        param = str(target.get("param") or "gain_db")
        beat = self._next_free_auto_beat(track, ch, param, dur=dur)
        if target.get("kind") == "preset":
            pkey = str(target.get("preset") or "fade_in")
            res = self.run_command(
                format_command("track.add_auto_preset", track.id, preset=pkey, lane=lane_id, beat=beat, dur=dur, channel=ch),
                ctx=ctx,
            )
        else:
            lo = round(float(target.get("lo", 0.0)), 4)
            hi = round(float(target.get("hi", 1.0)), 4)
            lbl = str(target.get("label") or f"{ch} · {param}")
            auto_kw: dict[str, Any] = {"from": lo, "to": hi}
            if param.lower().startswith("send."):
                auto_kw["shape"] = "throw"
            res = self.run_command(
                format_command(
                    "track.add_auto",
                    track.id,
                    channel=ch,
                    param=param,
                    lane=lane_id,
                    beat=beat,
                    dur=dur,
                    label=lbl,
                    **auto_kw,
                ),
                ctx=ctx,
            )
        if res.ok and res.data.get("auto_id"):
            aid = str(res.data["auto_id"])
            self._tr_selected_auto_ids = {aid}
            self._tr_selected_clip_ids.clear()
            self._mark_track_selection_changed()
            self._ensure_track_range_visible(self._active_track(), beat, beat + float(dur))
        return res

    def _automate_fx_knob_on_track(self, fx_id: str, mod_idx: int, knob_id: str, lo: float, hi: float, label: str, ctx: Any) -> None:
        """1-click `∿` from Mixer FX Rack: create a Track automation block for this WASM FX knob and focus Track!"""
        g = self.controller.graph
        tr = self._active_track()
        if tr is None or not tr.is_editable:
            if ctx is not None:
                ctx.toast("No editable Track found for automation")
            return
        # Resolve which mixer channel owns this `fx_chain`
        ch_key = "master"
        board = self._active_mix_board()
        if board is not None and str(board.payload.get("fx_chain_node_id") or "") == fx_id:
            ch_key = "master"
        else:
            for cn in g.nodes(kind="mix_channel"):
                if str(cn.payload.get("fx_chain_node_id") or "") == fx_id:
                    ch_key = str(cn.payload.get("channel_key") or cn.id).strip() or "master"
                    break
        lanes = list(tr.payload.get("lanes") or [])
        match_lane = next((ln for ln in lanes if str(ln.get("default_channel", "")).strip().lower() == ch_key.lower()), None)
        lane_id = str(match_lane["lane_id"]) if match_lane is not None else (str(lanes[-1]["lane_id"]) if lanes else "lane_1")
        bpb = max(1.0, beats_per_bar(str(tr.payload.get("time_sig") or "4/4")))
        dur = round(bpb * 2.0, 4)
        p_str = f"{int(mod_idx)}:knob.{knob_id}"
        res = self._add_track_auto_from_target(
            tr,
            {"kind": "custom", "channel": ch_key, "param": p_str, "lo": lo, "hi": hi, "label": f"⚡ {ch_key} · {label}"},
            lane_id=lane_id,
            dur=dur,
            ctx=ctx,
        )
        if res.ok:
            self._tr_selected_lane_id = lane_id
            self.run_command(format_command("view.focus", tr.id), ctx=ctx, toast=False)

    def _automate_send_on_track(self, owner_id: str, send_id: str, ctx: Any) -> None:
        """1-click `∿` from Mixer Send bar: create a Track `send.<id>` dub-throw automation block and focus Track (`SPEC-089`)."""
        g = self.controller.graph
        tr = self._active_track()
        if tr is None or not tr.is_editable:
            if ctx is not None:
                ctx.toast("No editable Track found for automation")
            return
        if owner_id not in g:
            return
        owner = g.get(owner_id)
        ch_key = (
            "master"
            if owner.kind == "mix_board"
            else (str(owner.payload.get("channel_key") or owner.id).strip() or "master")
        )
        s_obj = next((s for s in (owner.payload.get("sends") or ()) if str(s.get("send_id") or "") == send_id), None)
        tgt_id = str(s_obj.get("target_channel_id") or "") if s_obj else ""
        tgt_lbl = (
            _display_name(g.get(tgt_id)).replace("Mix: ", "").replace(" (Send)", "").strip()[:14]
            if (tgt_id and tgt_id in g)
            else send_id[:14]
        )
        lanes = list(tr.payload.get("lanes") or [])
        match_lane = next((ln for ln in lanes if str(ln.get("default_channel", "")).strip().lower() == ch_key.lower()), None)
        lane_id = str(match_lane["lane_id"]) if match_lane is not None else (str(lanes[-1]["lane_id"]) if lanes else "lane_1")
        bpb = max(1.0, beats_per_bar(str(tr.payload.get("time_sig") or "4/4")))
        dur = round(bpb * 2.0, 4)
        res = self._add_track_auto_from_target(
            tr,
            {"kind": "custom", "channel": ch_key, "param": f"send.{send_id}", "lo": 0.0, "hi": 0.85, "label": f"↗ {ch_key} → {tgt_lbl}"},
            lane_id=lane_id,
            dur=dur,
            ctx=ctx,
        )
        if res.ok:
            self._tr_selected_lane_id = lane_id
            self.run_command(format_command("view.focus", tr.id, open_editor=True), ctx=ctx, toast=False)

    def _render_selected_auto_inspector_bar(
        self,
        ctx: Any,
        track: Node,
        *,
        tx: float,
        tw: float,
        bar_y: float,
        compact: bool,
    ) -> bool:
        """Render tactile Inspector controls on the Track bottom bar when an automation block is selected."""
        aid = self._tr_selected_auto_id
        if not aid or not track.is_editable:
            return False
        au = next((a for a in (track.payload.get("automations") or ()) if str(a.get("auto_id")) == aid), None)
        if au is None:
            return False

        nb = self.notebook
        sc = ctx.screen
        C = self.gesso.Color
        lx = tx + 8.0
        max_x = tx + tw - 8.0

        sc.rounded_rect(lx, bar_y + 4.0, 46.0, 24.0, corner_radius=4.0, fill=C(109, 40, 217, 210))
        sc.text(lx + 6.0, bar_y + 9.0, "∿ AUTO", font_size=8.8, mono=True, bold=True, color=C.from_hex(0xF5F3FF))
        lx += 52.0

        cur_ch = str(au.get("channel") or "master")
        cur_param = str(au.get("param") or "gain_db")
        cur_sb = float(Decimal(str(au.get("start_beat", 0.0))))
        cur_dur = float(Decimal(str(au.get("duration_beats", 4.0))))

        # 1. Target Parameter dropdown (includes Gain dB, Pan, channel WASM FX knobs, Voice knobs, BPM + current param)
        raw_tgts = self._collect_track_auto_targets(track, cur_ch)
        p_opts: list[tuple[str, str]] = [("gain_db", "Gain (dB)"), ("pan", "Pan (L/R)")]
        seen_p = {"gain_db", "pan"}
        for tg in raw_tgts:
            pv = str(tg["param"])
            if pv not in seen_p:
                seen_p.add(pv)
                p_opts.append((pv, str(tg["label"])[:24]))
        if cur_param not in seen_p:
            p_opts.insert(0, (cur_param, cur_param[:24]))

        p_w = 192.0 if not compact else 140.0
        nb.dropdown("tr_auto_param_sel", "", p_opts, value=cur_param, rect=(lx, bar_y + 3.0, p_w, 26.0))
        lx += p_w + 6.0

        # 2. Target Channel input
        sc.text(lx, bar_y + 9.0, "Ch", font_size=9.2, mono=True, color=C.from_hex(0x94A3B8))
        lx += 18.0
        ch_w = 78.0 if not compact else 64.0
        nb.text_input("tr_auto_ch_in", "", value=cur_ch, rect=(lx, bar_y + 3.0, ch_w, 26.0))
        lx += ch_w + 6.0

        # 3. Start Beat & Duration inputs + quick -/+ duration buttons
        sc.text(lx, bar_y + 9.0, "@", font_size=9.2, mono=True, color=C.from_hex(0x94A3B8))
        lx += 12.0
        nb.text_input("tr_auto_start_in", "", value=f"{cur_sb:g}", rect=(lx, bar_y + 3.0, 44.0, 26.0))
        lx += 48.0
        sc.text(lx, bar_y + 9.0, "Dur", font_size=9.2, mono=True, color=C.from_hex(0x94A3B8))
        lx += 24.0
        nb.text_input("tr_auto_dur_in", "", value=f"{cur_dur:g}", rect=(lx, bar_y + 3.0, 44.0, 26.0))
        lx += 48.0
        if lx + 56.0 < max_x - 320.0:
            nb.button("btn_tr_auto_dur_dec", "−b", accent=C.from_hex(0x334155), rect=(lx, bar_y + 3.0, 26.0, 26.0))
            nb.button("btn_tr_auto_dur_inc", "+b", accent=C.from_hex(0x334155), rect=(lx + 28.0, bar_y + 3.0, 26.0, 26.0))
            lx += 60.0

        # 4. Right-aligned action buttons: `[Copy] [Paste] [Dup] [⇄ Flip] [∿ LFO] [✎ Curve] [× Del]`
        rx = max_x
        auto_btns: list[tuple[str, str, int, float]] = [
            ("btn_tr_auto_del", "× Del", 0xDC2626, 52.0),
            ("btn_tr_edit_curve", "✎ Curve", 0x7C3AED, 74.0),
            ("btn_tr_auto_lfo", "∿ LFO", 0x06B6D4, 58.0),
            ("btn_tr_auto_flip", "⇄ Flip", 0x0284C7, 56.0),
            ("btn_tr_dup", "Dup", 0x4F46E5, 38.0),
        ]
        if self._tr_clipboard is not None:
            auto_btns.append(("btn_tr_paste", "Paste", 0x0284C7, 46.0))
        auto_btns.append(("btn_tr_copy", "Copy", 0x334155, 44.0))
        for wid, lbl, acc, bw in auto_btns:
            rx -= bw
            if rx >= lx + 2.0:
                nb.button(wid, lbl, accent=C.from_hex(acc), rect=(rx, bar_y + 3.0, bw, 26.0))
            rx -= 4.0
        return True

    def _wire_auto_tool_handlers(self, nb: Any) -> None:
        @nb.on_change("tr_auto_param_sel")
        def _on_tr_auto_param_sel(ctx: Any) -> None:
            tr = self._active_track()
            aid = self._tr_selected_auto_id
            if tr is None or not tr.is_editable or not aid:
                return
            new_p = str(ctx.value("tr_auto_param_sel") or "").strip()
            if not new_p:
                return
            au = next((a for a in (tr.payload.get("automations") or ()) if str(a.get("auto_id")) == aid), None)
            if au is None or str(au.get("param")) == new_p:
                return
            ch = "master" if new_p == "bpm" else str(au.get("channel") or "master")
            # Pick sensible default endpoints when switching parameter type (e.g. gain_db -> knob.wet)
            kw_extra: dict[str, Any] = {}
            if new_p == "gain_db":
                kw_extra = {"from": -12.0, "to": 0.0}
            elif new_p == "pan":
                kw_extra = {"from": -0.75, "to": 0.75}
            elif new_p == "bpm":
                b = round(float(self._get_bpm()), 1)
                kw_extra = {"from": b, "to": min(320.0, b + 12.0)}
            elif ":knob." in new_p or new_p.startswith("knob."):
                tgts = self._collect_track_auto_targets(tr, ch)
                mt = next((t for t in tgts if t["param"] == new_p), None)
                kw_extra = {"from": mt["lo"] if mt else 0.0, "to": mt["hi"] if mt else 1.0}
            self.run_command(
                format_command("track.update_auto", tr.id, auto_id=aid, channel=ch, param=new_p, **kw_extra),
                ctx=ctx,
            )

        @nb.on_change("tr_auto_ch_in")
        def _on_tr_auto_ch_in(ctx: Any, ev: dict[str, Any]) -> None:
            if not ev.get("submitted"):
                return
            tr = self._active_track()
            aid = self._tr_selected_auto_id
            val = str(ev.get("value", "")).strip()
            if tr is not None and tr.is_editable and aid and val:
                self.run_command(format_command("track.update_auto", tr.id, auto_id=aid, channel=val), ctx=ctx)

        @nb.on_change("tr_auto_start_in")
        def _on_tr_auto_start_in(ctx: Any, ev: dict[str, Any]) -> None:
            if not ev.get("submitted"):
                return
            tr = self._active_track()
            aid = self._tr_selected_auto_id
            if tr is None or not tr.is_editable or not aid:
                return
            try:
                sb = max(0.0, float(str(ev.get("value", "0")).strip()))
            except ValueError:
                return
            self.run_command(format_command("track.update_auto", tr.id, auto_id=aid, beat=sb), ctx=ctx)

        @nb.on_change("tr_auto_dur_in")
        def _on_tr_auto_dur_in(ctx: Any, ev: dict[str, Any]) -> None:
            if not ev.get("submitted"):
                return
            tr = self._active_track()
            aid = self._tr_selected_auto_id
            if tr is None or not tr.is_editable or not aid:
                return
            try:
                db = max(0.5, float(str(ev.get("value", "4")).strip()))
            except ValueError:
                return
            self.run_command(format_command("track.update_auto", tr.id, auto_id=aid, dur=db), ctx=ctx)

        @nb.on_click("btn_tr_auto_dur_dec")
        def _on_tr_auto_dur_dec(ctx: Any) -> None:
            tr = self._active_track()
            aid = self._tr_selected_auto_id
            au = next((a for a in ((tr.payload.get("automations") or ()) if tr else ()) if str(a.get("auto_id")) == aid), None)
            if tr is not None and tr.is_editable and au is not None:
                nxt = max(0.5, round(float(Decimal(str(au.get("duration_beats", 4)))) - 1.0, 4))
                self.run_command(format_command("track.update_auto", tr.id, auto_id=aid, dur=nxt), ctx=ctx, toast=False)

        @nb.on_click("btn_tr_auto_dur_inc")
        def _on_tr_auto_dur_inc(ctx: Any) -> None:
            tr = self._active_track()
            aid = self._tr_selected_auto_id
            au = next((a for a in ((tr.payload.get("automations") or ()) if tr else ()) if str(a.get("auto_id")) == aid), None)
            if tr is not None and tr.is_editable and au is not None:
                nxt = round(float(Decimal(str(au.get("duration_beats", 4)))) + 1.0, 4)
                self.run_command(format_command("track.update_auto", tr.id, auto_id=aid, dur=nxt), ctx=ctx, toast=False)

        @nb.on_click("btn_tr_auto_flip")
        def _on_tr_auto_flip(ctx: Any) -> None:
            tr = self._active_track()
            aid = self._tr_selected_auto_id
            if tr is not None and tr.is_editable and aid:
                self.run_command(format_command("track.update_auto", tr.id, auto_id=aid, flip="true"), ctx=ctx)

        @nb.on_click("btn_tr_auto_del")
        def _on_tr_auto_del(ctx: Any) -> None:
            tr = self._active_track()
            aid = self._tr_selected_auto_id
            if tr is not None and tr.is_editable and aid:
                res = self.run_command(format_command("track.delete_auto", tr.id, auto_id=aid), ctx=ctx)
                if res.ok:
                    self._tr_selected_auto_ids.discard(aid)

        # 1-click `∿` Automate buttons inside the Mixer's bottom Horizontal FX Rack (`mi=0..15, pi=0..3`)
        def _make_fx_auto_handler(mod_i: int, param_i: int) -> Any:
            def _h(ctx: Any) -> None:
                meta = self._fx_bar_meta.get((mod_i, param_i))
                if meta is None:
                    return
                fid, pkey, lo, hi, _step, _bw = meta
                if not pkey.startswith("knob."):
                    return
                kid = pkey[len("knob.") :]
                lbl = kid.replace("_", " ").title()
                if fid in self.controller.graph:
                    mods = list(self.controller.graph.get(fid).payload.get("modules") or ())
                    if 0 <= mod_i < len(mods):
                        cid = str(mods[mod_i].get("cartridge_id") or "")
                        wc = next((c for c in self._get_wasm_fx_cartridges() if c.id == cid), None)
                        if wc is not None:
                            ks = next((k for k in wc.knobs if k.id == kid), None)
                            if ks is not None:
                                lbl = f"{wc.name.split('(')[0].strip()[:12]} {ks.label}"
                self._automate_fx_knob_on_track(fid, mod_i, kid, float(lo), float(hi), lbl, ctx)
            return _h

        for _mi in range(16):
            for _pi in range(4):
                nb.on_click(f"btn_fx_auto_{_mi}_{_pi}")(_make_fx_auto_handler(_mi, _pi))

    def _auto_block_visual_rect(
        self,
        tr: Node,
        au: Mapping[str, Any],
        lane_h: float,
    ) -> tuple[float, float, float, float, bool]:
        """Single source of truth for a Track automation block's `(y_off, height, start_beat, vis_end_beat, over_clip)`.

        When an automation overlaps a clip on the same lane, it sits cleanly below the clip's ~18 px
        top title strip (`y_off = 25` or `22`) so BOTH remain visually legible and 100% WYSIWYG-clickable:
        top title bar -> Clip, purple automation body -> Automation (`BUG-088`).
        """
        lid = str(au.get("lane_id") or "")
        sb = float(au.get("start_beat", 0.0))
        db = float(au.get("duration_beats", 4.0))
        px_per_b = max(10.0, float(self.tr_px_per_beat))
        vis_end_b = sb + max(db, 28.0 / px_per_b)
        over_clip = False
        for cl in tr.payload.get("clips") or ():
            if str(cl.get("lane_id") or "") != lid:
                continue
            csb = float(cl.get("start_beat", 0.0))
            lead_b, core_b, tail_b = self._clip_timing_beats(cl)
            if (csb - lead_b) < vis_end_b and (csb + core_b + tail_b) > sb:
                over_clip = True
                break
        if over_clip:
            y_off = 25.0 if lane_h >= 62.0 else 22.0
            ah0 = max(22.0, lane_h - y_off - 9.0)
        else:
            y_off = 8.0
            ah0 = max(24.0, lane_h - 18.0)
        return y_off, ah0, sb, vis_end_b, over_clip

    def _start_auto_block_interaction(
        self,
        ctx: Any,
        tr: Node,
        au: Mapping[str, Any],
        *,
        beat: float,
        lane_id: str,
        clicks: int,
    ) -> None:
        """Handle single/double-click & right-edge resize start on a Track automation block."""
        aid = str(au.get("auto_id"))
        sb = float(au.get("start_beat", 0.0))
        db = float(au.get("duration_beats", 4.0))
        cnid = str(au.get("curve_node_id") or "")
        if clicks >= 2 and cnid and cnid in self.controller.graph:
            self._curve_selected_pt = 0
            self.run_command(format_command("view.focus", cnid, open_editor=True), ctx=ctx, toast=False)
            return
        px_per_b = max(10.0, float(self.tr_px_per_beat))
        edge_b = 10.0 / px_per_b
        if db * px_per_b >= 24.0 and (sb + db - beat) <= edge_b:
            self._tr_drag = {
                "kind": "auto_resize",
                "auto_id": aid,
                "orig_start": sb,
                "orig_dur": db,
                "start_beat": beat,
                "last_dur": db,
            }
        else:
            self._tr_drag = {
                "kind": "auto",
                "auto_id": aid,
                "orig_beat": sb,
                "start_beat": beat,
                "last_beat": sb,
                "last_lane": lane_id,
            }

    def _handle_auto_resize_drag_move(self, ctx: Any, tr: Node, beat: float) -> bool:
        if not self._tr_drag or str(self._tr_drag.get("kind") or "") != "auto_resize":
            return False
        delta_b = beat - float(self._tr_drag["start_beat"])
        new_dur = max(0.5, round((float(self._tr_drag["orig_dur"]) + delta_b) * 2.0) / 2.0)
        if abs(new_dur - float(self._tr_drag["last_dur"])) > 1e-6:
            res = self.run_command(
                format_command("track.update_auto", tr.id, auto_id=str(self._tr_drag["auto_id"]), dur=new_dur),
                ctx=ctx,
                toast=False,
            )
            if res.ok:
                self._tr_drag["last_dur"] = new_dur
        return True

    def _tr_auto_dropdown_options(self, track: Node) -> tuple[list[tuple[str, str]], str]:
        """Build dynamic `(key, label)` options for Track toolbar `+ Auto` picker and normalize current value."""
        lanes = list(track.payload.get("lanes") or [])
        lane_obj = next((ln for ln in lanes if ln.get("lane_id") == self._tr_selected_lane_id), None)
        if lane_obj is None and lanes:
            lane_obj = lanes[-1]
        ch = str(lane_obj.get("default_channel", "master")) if lane_obj else "master"
        targets = self._collect_track_auto_targets(track, ch)
        opts = [(str(t["key"]), str(t["label"])[:18]) for t in targets]
        cur = str(self._tr_auto_preset or "preset:fade_in")
        if cur in AUTOMATION_PRESETS:
            cur = f"preset:{cur}"
        if not any(k == cur for k, _ in opts) and opts:
            cur = opts[0][0]
            self._tr_auto_preset = cur
        return opts, cur

    # --- Track Bulk Selection & Mass-Edit Tools (Marquee / Range / From-Here / Nudge / Delete) ---

    def _select_track_items_in_range(self, b0: float, b1: float | None = None, *, ctx: Any | None = None) -> int:
        """Select all clips & automations across ALL lanes overlapping `[b0, b1]` (or `[b0, inf)` when `b1 is None`)."""
        tr = self._active_track()
        if tr is None:
            return 0
        sel_c: set[str] = set()
        sel_a: set[str] = set()
        for cl in tr.payload.get("clips") or ():
            sb = float(cl.get("start_beat", 0.0))
            lead_b, core_b, tail_b = self._clip_timing_beats(cl)
            end_b = sb + core_b + tail_b
            if b1 is None:
                if sb >= b0 - 1e-4:
                    sel_c.add(str(cl["clip_id"]))
            else:
                if end_b > b0 + 1e-4 and (sb - lead_b) < b1 - 1e-4:
                    sel_c.add(str(cl["clip_id"]))
        for au in tr.payload.get("automations") or ():
            sb = float(au.get("start_beat", 0.0))
            db = float(au.get("duration_beats", 4.0))
            if b1 is None:
                if sb >= b0 - 1e-4:
                    sel_a.add(str(au["auto_id"]))
            else:
                if (sb + db) > b0 + 1e-4 and sb < b1 - 1e-4:
                    sel_a.add(str(au["auto_id"]))
        self._tr_selected_clip_ids = sel_c
        self._tr_selected_auto_ids = sel_a
        total = len(sel_c) + len(sel_a)
        if ctx is not None:
            span_txt = f"beat {b0:g} → end" if b1 is None else f"beats {b0:g}–{b1:g}"
            ctx.toast(f"Selected {total} item(s) ({span_txt})" if total else f"No items in {span_txt}")
        return total

    def _bulk_nudge_selected(self, dbeat: float, ctx: Any) -> None:
        tr = self._active_track()
        if tr is None or not tr.is_editable:
            return
        cids = sorted(self._tr_selected_clip_ids)
        aids = sorted(self._tr_selected_auto_ids)
        if not cids and not aids:
            return
        self.run_command(
            format_command(
                "track.move_many",
                tr.id,
                clips=",".join(cids) if cids else None,
                autos=",".join(aids) if aids else None,
                dbeat=round(float(dbeat), 4),
                dlane=0,
            ),
            ctx=ctx,
            toast=False,
        )

    def _bulk_delete_selected(self, ctx: Any) -> None:
        tr = self._active_track()
        if tr is None or not tr.is_editable:
            return
        cids = sorted(self._tr_selected_clip_ids)
        aids = sorted(self._tr_selected_auto_ids)
        if not cids and not aids:
            return
        res = self.run_command(
            format_command(
                "track.delete_many",
                tr.id,
                clips=",".join(cids) if cids else None,
                autos=",".join(aids) if aids else None,
            ),
            ctx=ctx,
        )
        if res.ok:
            self._tr_selected_clip_ids.clear()
            self._tr_selected_auto_ids.clear()

    def _render_track_bulk_selection_bar(
        self,
        ctx: Any,
        track: Node,
        *,
        tx: float,
        tw: float,
        bar_y: float,
        compact: bool,
    ) -> bool:
        """Render full Bulk Edit Strip on Track bottom bar whenever >= 2 items are selected across lanes."""
        sel_c = len(self._tr_selected_clip_ids)
        sel_a = len(self._tr_selected_auto_ids)
        total = sel_c + sel_a
        if total < 2 or not track.is_editable:
            return False

        nb = self.notebook
        sc = ctx.screen
        C = self.gesso.Color
        lx = tx + 8.0
        max_x = tx + tw - 8.0

        pill_txt = f"{total} SEL"
        pill_w = max(56.0, len(pill_txt) * 7.0 + 14.0)
        sc.rounded_rect(lx, bar_y + 4.0, pill_w, 24.0, corner_radius=4.0, fill=C(8, 145, 178, 220))
        sc.text(lx + 7.0, bar_y + 9.0, pill_txt, font_size=9.2, mono=True, bold=True, color=C.from_hex(0xF0F9FF))
        lx += pill_w + 6.0

        # Nudge buttons (`←4b`, `←1b`, `1b→`, `4b→`) + `Sel →` + Copy/Dup + `⊞ Section` (`WRK-091`)
        bulk_btns: list[tuple[str, str, int, float]] = [
            ("btn_tr_nudge_m4", "←4b", 0x334155, 38.0),
            ("btn_tr_nudge_m1", "←1b", 0x334155, 38.0),
            ("btn_tr_nudge_p1", "1b→", 0x334155, 38.0),
            ("btn_tr_nudge_p4", "4b→", 0x334155, 38.0),
            ("btn_tr_sel_from_here", "Sel →", 0x0369A1, 50.0),
            ("btn_tr_copy", "Copy", 0x334155, 44.0),
            ("btn_tr_dup", "Dup", 0x4F46E5, 38.0),
        ]
        if sel_c > 0:
            bulk_btns.append(("btn_tr_make_section", "⊞ Section", 0x0D9488, 76.0))
        for wid, lbl, acc, bw in bulk_btns:
            if lx + bw < max_x - 140.0:
                nb.button(wid, lbl, accent=C.from_hex(acc), rect=(lx, bar_y + 3.0, bw, 26.0))
                lx += bw + 4.0
        if self._tr_clipboard is not None and lx + 48.0 < max_x - 140.0:
            nb.button("btn_tr_paste", "Paste", accent=C.from_hex(0x0284C7), rect=(lx, bar_y + 3.0, 46.0, 26.0))
            lx += 50.0

        # Right-aligned `Clear` & prominent red `× Del (N)`
        del_lbl = f"× Del ({total})"
        del_w = max(72.0, len(del_lbl) * 6.5 + 16.0)
        nb.button("btn_tr_bulk_del", del_lbl, accent=C.from_hex(0xDC2626), rect=(max_x - del_w, bar_y + 3.0, del_w, 26.0))
        nb.button("btn_tr_sel_clear", "Esc", accent=C.from_hex(0x334155), rect=(max_x - del_w - 42.0, bar_y + 3.0, 38.0, 26.0))
        return True

    def _wire_track_bulk_handlers(self, nb: Any) -> None:
        @nb.on_click("btn_tr_sel_range")
        def _on_tr_sel_range(ctx: Any) -> None:
            if self._tr_loop_range is not None:
                b0, b1 = self._tr_loop_range
                self._select_track_items_in_range(min(b0, b1), max(b0, b1), ctx=ctx)

        @nb.on_click("btn_tr_sel_from_here")
        def _on_tr_sel_from_here(ctx: Any) -> None:
            tr = self._active_track()
            if tr is None:
                return
            anchor_b: float | None = None
            for cl in tr.payload.get("clips") or ():
                if str(cl.get("clip_id")) in self._tr_selected_clip_ids:
                    sb = float(cl.get("start_beat", 0.0))
                    anchor_b = sb if anchor_b is None else min(anchor_b, sb)
            for au in tr.payload.get("automations") or ():
                if str(au.get("auto_id")) in self._tr_selected_auto_ids:
                    sb = float(au.get("start_beat", 0.0))
                    anchor_b = sb if anchor_b is None else min(anchor_b, sb)
            if anchor_b is None:
                if self._tr_loop_range is not None:
                    anchor_b = min(self._tr_loop_range)
                else:
                    anchor_b = max(0.0, float(self.tr_left_beat))
            self._select_track_items_in_range(anchor_b, None, ctx=ctx)

        @nb.on_click("btn_tr_nudge_m4")
        def _on_nudge_m4(ctx: Any) -> None:
            self._bulk_nudge_selected(-4.0, ctx)

        @nb.on_click("btn_tr_nudge_m1")
        def _on_nudge_m1(ctx: Any) -> None:
            self._bulk_nudge_selected(-1.0, ctx)

        @nb.on_click("btn_tr_nudge_p1")
        def _on_nudge_p1(ctx: Any) -> None:
            self._bulk_nudge_selected(1.0, ctx)

        @nb.on_click("btn_tr_nudge_p4")
        def _on_nudge_p4(ctx: Any) -> None:
            self._bulk_nudge_selected(4.0, ctx)

        @nb.on_click("btn_tr_bulk_del")
        def _on_bulk_del(ctx: Any) -> None:
            self._bulk_delete_selected(ctx)

        @nb.on_click("btn_tr_sel_clear")
        def _on_sel_clear(_ctx: Any) -> None:
            self._tr_selected_clip_ids.clear()
            self._tr_selected_auto_ids.clear()

        @nb.on_click("btn_tr_cut_mode")
        def _on_tr_cut_mode(ctx: Any) -> None:
            nxt = not bool(getattr(self, "_tr_cut_mode", False))
            self._tr_cut_mode = nxt
            if ctx is not None:
                ctx.toast("✂ Cut Tool ON — click any clip to slice at exact beat" if nxt else "↖ Select Tool ON")

        def _nudge_selected_clip_offset(delta_b: float | None, ctx: Any) -> None:
            tr = self._active_track()
            cid = self._tr_selected_clip_id
            if tr is None or not tr.is_editable or not cid:
                return
            if delta_b is None:
                self.run_command(format_command("track.trim_clip", tr.id, cid, offset="none"), ctx=ctx)
            else:
                self.run_command(format_command("track.trim_clip", tr.id, cid, nudge_offset=delta_b), ctx=ctx)

        @nb.on_click("btn_tr_offset_dec")
        def _on_tr_offset_dec(ctx: Any) -> None:
            _nudge_selected_clip_offset(-0.25, ctx)

        @nb.on_click("btn_tr_offset_inc")
        def _on_tr_offset_inc(ctx: Any) -> None:
            _nudge_selected_clip_offset(0.25, ctx)

        @nb.on_click("btn_tr_offset_reset")
        def _on_tr_offset_reset(ctx: Any) -> None:
            _nudge_selected_clip_offset(None, ctx)

        @nb.on_click("btn_tr_new_phrase_at_cur")
        def _on_tr_new_phrase_at_cur(ctx: Any) -> None:
            tr = self._active_track()
            if tr is None or not tr.is_editable:
                return
            lanes = list(tr.payload.get("lanes") or [])
            lid = str(self._tr_selected_lane_id or (lanes[0]["lane_id"] if lanes else "lane_1"))
            b_ins = self._resolve_track_insert_beat(tr, lid)
            bpb = max(0.25, beats_per_bar(str(tr.payload.get("time_sig") or "4/4")))
            bars_n = 4
            if self._tr_loop_range is not None:
                lb0, lb1 = sorted(self._tr_loop_range)
                if lb1 - lb0 >= bpb - 1e-4:
                    bars_n = max(1, min(32, int(round((lb1 - lb0) / bpb))))
            seed_nid = self._ensure_seed_node().id
            self.run_command(
                format_command("track.new_phrase", tr.id, lane=lid, beat=b_ins, bars=bars_n, seed_node_id=seed_nid, open=True),
                ctx=ctx,
            )

    def _try_track_cut_clip_at(self, ctx: Any, tr: Node, cl: Mapping[str, Any], beat: float, *, fine: bool = False) -> bool:
        """When Track `✂ Cut` tool is active, left-clicking a clip slices it cleanly at the exact snapped beat (`BUG-085`)."""
        if not bool(getattr(self, "_tr_cut_mode", False)) or not tr.is_editable:
            return False
        cid = str(cl.get("clip_id"))
        sb = float(cl.get("start_beat", 0.0))
        _lead_b, core_b, _tail_b = self._clip_timing_beats(cl)
        step = 0.25 if fine else 0.5
        cut_b = round(float(beat) / step) * step
        if not (sb + 0.25 <= cut_b <= sb + core_b - 0.25):
            cut_b = round(float(beat) * 4.0) / 4.0
        if not (sb + 0.25 <= cut_b <= sb + core_b - 0.25):
            if ctx is not None:
                ctx.toast("Click further inside the clip to split")
            return True
        res = self.run_command(format_command("track.split_clip", tr.id, cid, beat=cut_b), ctx=ctx)
        if res.ok and res.data.get("right_clip_id"):
            self._tr_selected_clip_ids = {str(res.data["right_clip_id"])}
            self._tr_selected_auto_ids.clear()
        return True

    def _resolve_track_insert_beat(self, track: Node, lane_id: str) -> float:
        """Pick smart placement beat for Outliner `+`/`◉`: Loop Range > Track cursor > visible lane end > screen (`BUG-085`/`BUG-089`)."""
        if self._tr_loop_range is not None:
            return round(max(0.0, float(min(self._tr_loop_range))) * 4.0) / 4.0
        cur_c = getattr(self, "_tr_cursor_beat", None)
        if cur_c is not None:
            return round(max(0.0, float(cur_c)) * 4.0) / 4.0
        next_beat = 0.0
        for cl in track.payload.get("clips") or ():
            if cl.get("lane_id") == lane_id:
                end_b = float(cl.get("start_beat", 0.0)) + self._clip_core_beats(cl)
                next_beat = max(next_beat, math.ceil(end_b))
        if self.tr_left_beat > 1e-4 and not self._tr_is_beat_visible(next_beat, track):
            return self._tr_screen_fallback_beat(track)
        return float(next_beat)

    def _build_track_empty_context_items(self, node: Node) -> list[tuple[str, str, int]]:
        """Context items when right-clicking empty space on an editable Track (`Place Here` / `Paste Here` / `Insert 4 Bars Here`)."""
        focal = self._focal_node()
        if self.view_mode != "editor" or focal is None or focal.id != node.id or not node.is_editable:
            return []
        click_b = getattr(self, "_tr_ctx_click_beat", None)
        if click_b is None:
            return []
        b_ins = round(max(0.0, float(click_b)) * 2.0) / 2.0
        lanes = list(node.payload.get("lanes") or [])
        lid = str(getattr(self, "_tr_ctx_click_lane_id", "") or self._tr_selected_lane_id or (lanes[0]["lane_id"] if lanes else "lane_1"))
        bpb = max(1.0, beats_per_bar(str(node.payload.get("time_sig") or "4/4")))
        at_bar = max(1, int(b_ins // bpb) + 1)
        seed_nid = self._ensure_seed_node().id
        out: list[tuple[str, str, int]] = [
            (
                f"+ New Phrase Here (@ {b_ins:g}b)",
                format_command("track.new_phrase", node.id, lane=lid, beat=b_ins, bars=4, seed_node_id=seed_nid, open=True),
                0x10B981,
            )
        ]
        if self._tr_clipboard:
            safe_b = self._resolve_non_overlapping_track_offset(node, self._tr_clipboard, b_ins)
            cnt_cb = len(self._tr_clipboard.get("clips") or ()) + len(self._tr_clipboard.get("autos") or ())
            out.append((
                f"+ Paste {cnt_cb} Item(s) Here (@ {safe_b:g}b)",
                format_command("track.paste_items", node.id, items_json=json.dumps(self._tr_clipboard), offset_beat=safe_b),
                0x0284C7,
            ))
        v_act = self._active_voice()
        p_act = self._active_phrase()
        r_id = self.selected_realization_id
        if r_id and r_id in self.controller.graph and self.controller.graph.get(r_id).kind == "realization":
            rn = self.controller.graph.get(r_id)
            out.append((
                f"+ Place Take: {_display_name(rn)[:14]} (@ {b_ins:g}b)",
                format_command("track.add_clip", node.id, rn.id, lane=lid, beat=b_ins),
                0x22C55E,
            ))
        if p_act is not None:
            out.append((
                f"+ Place Phrase: {_display_name(p_act)[:12]} (@ {b_ins:g}b)",
                format_command("track.add_clip", node.id, p_act.id, lane=lid, beat=b_ins, voice=v_act.id if v_act else None),
                0x38BDF8,
            ))
        out.append((
            f"+ Insert 4 Bars Here (Bar {at_bar})",
            format_command("track.insert_bars", node.id, 4, at_bar=at_bar),
            0x0F766E,
        ))
        if find_chord_lane(node) is None:
            out.append(("+ ♫ Chords Lane", format_command("track.add_chord_lane", node.id, audition=True), 0x0D9488))
        out.append(("+ Add Lane", format_command("track.add_lane", node.id), 0x64748B))
        return out

    def _track_beat_to_sec(self, track: Node, beat: float) -> float:
        """Convert a Track beat position to wall-clock seconds, honoring BPM automation curves (`TempoMap`)."""
        bpm = max(20.0, float(self._get_bpm()))
        b = max(0.0, float(beat))
        g = self.controller.graph
        bpm_segs: list[tuple[float, float, list[dict[str, Any]]]] = []
        for au in track.payload.get("automations") or ():
            if str(au.get("param") or "") == "bpm" and str(au.get("channel") or "master").lower() == "master":
                cnid = str(au.get("curve_node_id") or "")
                pts = list(g.get(cnid).payload.get("points") or ()) if (cnid in g and g.get(cnid).kind == "curve") else []
                if pts:
                    bpm_segs.append((float(au.get("start_beat", 0.0)), max(0.01, float(au.get("duration_beats", 4.0))), pts))
        if bpm_segs:
            return float(TempoMap.from_automation_segments(bpm, bpm_segs).beat_to_sec(b))
        return b * (60.0 / bpm)

    def _track_duration_sec(self, track: Node) -> float:
        """Return actual musical duration of `track` in seconds (from latest non-muted clip end, or total grid beats if empty)."""
        lanes_muted = {str(ln.get("lane_id")) for ln in (track.payload.get("lanes") or ()) if ln.get("mute")}
        max_end_b = 0.0
        for cl in track.payload.get("clips") or ():
            if cl.get("mute") or str(cl.get("lane_id") or "") in lanes_muted:
                continue
            sb = float(cl.get("start_beat", 0.0))
            _lead_b, core_b, tail_b = self._clip_timing_beats(cl)
            max_end_b = max(max_end_b, sb + core_b + tail_b)
        end_b = max_end_b if max_end_b > 1e-4 else self._tr_total_beats(track)
        return self._track_beat_to_sec(track, end_b)

    def _format_track_duration(self, track: Node) -> str:
        """Format Track duration compactly as `M:SS (Xs)` for the Arrangement header."""
        sec = max(0.0, float(self._track_duration_sec(track)))
        total_s = int(round(sec))
        mins, rem = divmod(total_s, 60)
        return f"{mins}:{rem:02d} ({total_s}s)"

    def _draw_track_insert_cursor(
        self, sc: Any, C: Any, grid_x: float, grid_right: float, view_top: float, grid_h: float
    ) -> None:
        """Draw crisp amber insert/split cursor vertical line with beat + seconds badge at `_tr_cursor_beat` (`BUG-085`)."""
        cur_b = getattr(self, "_tr_cursor_beat", None)
        if cur_b is None or self.is_playing:
            return
        cx = grid_x + (float(cur_b) - self.tr_left_beat) * self.tr_px_per_beat
        if not (grid_x <= cx <= grid_right):
            return
        sc.rounded_rect(cx - 0.75, view_top, 1.5, grid_h, fill=C(251, 191, 36, 200))
        tr = self._active_track()
        sec_s = self._track_beat_to_sec(tr, float(cur_b)) if tr is not None else (float(cur_b) * 60.0 / max(20.0, float(self._get_bpm())))
        lbl = f"@{float(cur_b):g}b · {sec_s:.1f}s"
        bw = max(44.0, len(lbl) * 5.6 + 8.0)
        bx = min(grid_right - bw - 2.0, max(grid_x + 2.0, cx - bw * 0.5))
        sc.rounded_rect(bx, view_top + 2.0, bw, 13.0, corner_radius=3.0, fill=C(217, 119, 6, 230))
        sc.text(bx + 4.0, view_top + 3.0, lbl, font_size=8.5, mono=True, bold=True, color=C.from_hex(0xFFFBEB))

    def _render_track_header_tools(self, nb: Any, C: Any, mx_ctrl: float, ty: float) -> None:
        """Render Track header `⊞ Form`, `+ Phrase` (at cursor/lane) + `✂ Cut` tool toggle (`BUG-085` / `WRK-120`)."""
        compact_hdr = (mx_ctrl - float(getattr(self, "_tr_rect", (0.0, 0.0, 1000.0, 400.0))[0])) < 380.0
        cut_w = 34.0 if compact_hdr else 54.0
        phr_w = 64.0 if compact_hdr else 74.0
        frm_w = 56.0 if compact_hdr else 66.0
        cut_x = mx_ctrl - 72.0 - cut_w
        phr_x = cut_x - 4.0 - phr_w
        frm_x = phr_x - 4.0 - frm_w
        nb.button(
            "btn_tr_song_form",
            "⊞ Form",
            accent=C.from_hex(0x0284C7 if getattr(self, "show_song_form", False) else 0x4F46E5),
            rect=(frm_x, ty + 3.0, frm_w, 22.0),
        )
        nb.button("btn_tr_new_phrase_at_cur", "+ Phr" if compact_hdr else "+ Phrase", accent=C.from_hex(0x059669), rect=(phr_x, ty + 3.0, phr_w, 22.0))
        cut_on = bool(getattr(self, "_tr_cut_mode", False))
        nb.button("btn_tr_cut_mode", "✂ Cut" if (cut_on and not compact_hdr) else "✂", accent=C.from_hex(0xD97706 if cut_on else 0x334155), rect=(cut_x, ty + 3.0, cut_w, 22.0))

    def _render_track_meter_widget(self, nb: Any, base_ts: str, meter_opts: list[tuple[str, str]], rect: tuple[float, float, float, float]) -> None:
        """Render Track meter dropdown with `Custom…` inline text input fallback for arbitrary `<num>/<den>`."""
        if bool(getattr(self, "_tr_meter_custom_mode", False)):
            nb.text_input(
                "track_meter_custom_in", "",
                value=str(getattr(self, "_tr_meter_custom_str", base_ts) or base_ts),
                placeholder="11/8",
                rect=rect,
            )
            return
        nb.dropdown("track_meter_sel", "", meter_opts + [("__custom__", "Custom…")], value=base_ts, rect=rect)
