"""Pinned & Collapsible Top Chord Lane, Live Harmony Audition & Full-Track Roll Mask (`SPEC-088` / `WRK-096`).

Keeps `track_mixer.py`, `track_compose.py`, `audio.py`, and `handlers_input.py` compact (`<= 2000 L`)
while delivering:
  - Pinned collapsible top `♫ Chords` lane in Track Timeline (`54 px` expanded / `26 px` collapsed ribbon)
  - Inline detected chord badges on Chord Lane clips & collapsed Chord Ribbon
  - Live soft stereo Chord Audition (`♪`) during `▶ Track` playback (100% silent in offline bounce/export)
  - Track Roll song-wide Harmony Strip, 5-color Tone-Role shading, and `Lock`/`Free` enforcement
"""
from __future__ import annotations

from core.harmony import classify_pitch_tone_role
from core.track_harmony import (
    TRACK_CONTEXT_MASK_ID,
    TrackChordSpan,
    build_track_context_mask_for_phrase,
    chord_lane_ids,
    extract_clip_chord_labels,
    extract_track_harmony_spans,
    find_chord_lane,
    is_chord_lane,
    resolve_track_harmony_at_beat,
    track_harmony_is_allowed,
    track_harmony_max_dur,
)
from .score_roll import SCORE_ROLL_MAX_PITCH, SCORE_ROLL_MIN_PITCH, SCORE_ROLL_VISIBLE_ROWS
from .shared import *  # noqa: F401,F403

TR_CHORD_EXPANDED_H = 54.0
TR_CHORD_COLLAPSED_H = 26.0
TR_ROLL_CHORD_STRIP_H = 26.0
CHORD_AUDITION_CHANNEL_KEY = "__chord_audition__"
_CHORD_AUDITION_GAIN = 0.28  # warm -11 dB guide bed behind melodies & live MIDI jamming

_SHORT_MODE_MAP: dict[str, str] = {
    "major": "maj", "minor": "min", "dorian": "dor", "phrygian": "phr",
    "lydian": "lyd", "mixolydian": "mix", "locrian": "loc",
}


def _short_key_tag(key_str: str) -> str:
    parts = str(key_str or "").strip().split()
    if len(parts) >= 2:
        return f"{parts[0]} {_SHORT_MODE_MAP.get(parts[1].lower(), parts[1][:3])}"
    return str(key_str or "")[:6]


class GessoTrackChordsMixin:
    def _init_track_chords_state(self) -> None:
        self._tr_roll_mask_source: str = "auto"  # "auto" | "off" | <lane_id>
        self._tr_roll_mask_lock: bool = True
        self._tr_roll_harmony_spans_cache: list[TrackChordSpan] = []
        self._tr_harmony_extract_cache: dict[tuple[Any, ...], list[TrackChordSpan]] = {}
        self._tr_ctx_mask_node_cache: dict[tuple[Any, ...], Node] = {}
        self._tr_chord_lane_rect: tuple[float, float, float, float] = (0.0, 0.0, 0.0, 0.0)
        self._tr_chord_label_cache: dict[tuple[str, str, str], list[tuple[float, float, str]]] = {}

    # --- Lane Geometry Helpers (Pinned Top Chord Lane vs. Scrollable Normal Lanes) ---

    def _tr_chord_lane(self, track: Node | None) -> dict[str, Any] | None:
        return find_chord_lane(track)

    def _tr_scroll_lanes(self, track: Node | None) -> list[dict[str, Any]]:
        if track is None or track.kind != "track":
            return []
        return [dict(ln) for ln in (track.payload.get("lanes") or ()) if not is_chord_lane(ln)]

    def _tr_chord_lane_h(self, track: Node | None) -> float:
        cln = find_chord_lane(track)
        if cln is None:
            return 0.0
        return TR_CHORD_COLLAPSED_H if bool(cln.get("collapsed", False)) else TR_CHORD_EXPANDED_H

    def _render_track_add_chords_btn(self, nb: Any, C: Any, track: Node, bx: float, compact: bool) -> float:
        """Render `+ Chords` directly beside `+ Inst` so it never folds off narrow viewports."""
        if track.is_editable and find_chord_lane(track) is None:
            w = 56.0 if compact else 68.0
            nb.button("btn_tr_add_chords", "+ Chd" if compact else "+ Chords", accent=C.from_hex(0x0D9488), rect=(bx, 87.0, w, 28.0))
            return bx + w + 5.0
        return bx

    def _track_clip_sources_sig(self, track: Node) -> tuple[Any, ...]:
        """Cheap content signature of `track` and its clip-referenced phrases/takes for per-frame UI caching (`BUG-107`)."""
        g = self.controller.graph
        src_sigs: list[tuple[str, str]] = []
        seen: set[str] = set()
        for cl in track.payload.get("clips") or ():
            sid = str(cl.get("source_node_id") or cl.get("realization_id") or "")
            if not sid or sid in seen or sid not in g:
                continue
            seen.add(sid)
            sn = g.get(sid)
            src_sigs.append((sid, sn.content_hash))
            if sn.kind == "realization" and sn.origin is not None:
                for pid in sn.origin.inputs.get("phrase", ()):
                    spid = str(pid)
                    if spid not in seen and spid in g:
                        seen.add(spid)
                        src_sigs.append((spid, g.get(spid).content_hash))
        return (track.id, track.content_hash, tuple(src_sigs))

    def _cached_track_harmony_spans(self, track: Node, source_lane_id: str = "") -> list[TrackChordSpan]:
        """Return cached `TrackChordSpan`s for `(track, source_lane_id, key, bpm)` (`BUG-107`)."""
        ckey = (self._track_clip_sources_sig(track), str(source_lane_id or ""), self._get_key(), round(float(self._get_bpm()), 2))
        hit = self._tr_harmony_extract_cache.get(ckey)
        if hit is not None:
            return hit
        spans = extract_track_harmony_spans(
            self.controller.graph,
            track.id,
            source_lane_id=source_lane_id,
            default_key=self._get_key(),
            bpm=float(self._get_bpm()),
        )
        if len(self._tr_harmony_extract_cache) >= 32:
            self._tr_harmony_extract_cache.clear()
        self._tr_harmony_extract_cache[ckey] = spans
        return spans

    def _build_track_context_mask_node(self, phrase: Node) -> Node | None:
        """Build & cache a virtual `phrase` mask Node sliced from the Revolver Track's `♫ Chords` lane (`SPEC-088` / `BUG-107`)."""
        tr = self._revolver_context_track()
        if tr is None or find_chord_lane(tr) is None:
            tr = next((t for t in self._tracks() if find_chord_lane(t) is not None), None)
        if tr is None:
            return None
        p_ctx, _idx, _cnt = self._current_phrase_track_context(phrase)
        occ_b = float(p_ctx.occurrence.start_beat) if (p_ctx is not None and p_ctx.track_id == tr.id) else None
        key_s = self._get_key()
        bpm_r = round(float(self._get_bpm()), 2)
        tr_sig = self._track_clip_sources_sig(tr)
        mkey = (tr_sig, phrase.id, phrase.content_hash, occ_b, key_s, bpm_r)
        cached = self._tr_ctx_mask_node_cache.get(mkey)
        if cached is not None:
            return cached
        spans = self._cached_track_harmony_spans(tr, "")
        ts = str(phrase.payload.get("time_sig") or "4/4")
        bars_f = float(Decimal(str(phrase.payload.get("length_bars", "4"))))
        if spans:
            from core.track_harmony import build_track_context_mask_payload
            start_b = float(occ_b) if occ_b is not None else 0.0
            payload = build_track_context_mask_payload(
                spans, start_beat=start_b, length_bars=bars_f, time_sig=ts, default_key=key_s
            )
        else:
            payload = {"name": "♫ Context", "time_sig": ts, "length_bars": str(bars_f), "notes": []}
        chash = f"track_ctx:{hash(mkey)}"
        node = Node(id=TRACK_CONTEXT_MASK_ID, kind="phrase", payload=payload, content_hash=chash, name="♫ Context", label="♫ Context")
        if len(self._tr_ctx_mask_node_cache) >= 32:
            self._tr_ctx_mask_node_cache.clear()
        self._tr_ctx_mask_node_cache[mkey] = node
        return node

    def _phrase_mask_dropdown_options(self, phrase: Node | None) -> list[tuple[str, str]]:
        """Build Phrase Editor `Mask:` dropdown options, offering `♫ Context` whenever a Track Chord Lane exists."""
        mask_opts: list[tuple[str, str]] = [("off", "Mask: Off")]
        has_chord_tr = any(find_chord_lane(t) is not None for t in self._tracks())
        cur_mid = str(phrase.metadata.get("mask_phrase_id") or "").strip() if phrase is not None else ""
        if has_chord_tr or cur_mid == TRACK_CONTEXT_MASK_ID:
            p_ctx, _i, _n = self._current_phrase_track_context(phrase) if phrase is not None else (None, 0, 0)
            ctx_lbl = f"♫ Context @B{p_ctx.bar_1based}" if p_ctx is not None else "♫ Context (Track)"
            mask_opts.append((TRACK_CONTEXT_MASK_ID, self._trunc(ctx_lbl, 118.0, 9.5)))
        mask_cands = [p for p in self._phrases() if phrase is None or p.id != phrase.id]
        mask_cands.sort(key=lambda p: (0 if (p.is_derived and getattr(p.origin, "command", "") == "phrase.chords") else 1, p.id))
        for mp_n in mask_cands:
            is_chd_m = mp_n.is_derived and getattr(mp_n.origin, "command", "") == "phrase.chords"
            mp_lbl = ("♫ " if is_chd_m else "") + _display_name(mp_n)
            mask_opts.append((mp_n.id, self._trunc(mp_lbl, 118.0, 9.5)))
        return mask_opts

    def _cached_clip_chord_labels(self, phrase: Node, key_str: str) -> list[tuple[float, float, str]]:
        ckey = (phrase.id, phrase.content_hash, key_str)
        hit = self._tr_chord_label_cache.get(ckey)
        if hit is not None:
            return hit
        labels = extract_clip_chord_labels(phrase, default_key=key_str)
        if len(self._tr_chord_label_cache) >= 128:
            self._tr_chord_label_cache.clear()
        self._tr_chord_label_cache[ckey] = labels
        return labels

    # --- CommandBus View Hook (`view.track_harmony`) ---

    def _set_track_harmony(self, *, source: str | None = None, lock: Any = None) -> dict[str, Any]:
        tr = self._active_track()
        if source is not None:
            s_raw = str(source).strip()
            s_low = s_raw.lower()
            if s_low in ("auto", "off"):
                self._tr_roll_mask_source = s_low
            else:
                lanes = list(tr.payload.get("lanes") or ()) if tr is not None else []
                valid_lids = {str(ln.get("lane_id") or "") for ln in lanes}
                if s_raw not in valid_lids:
                    raise LookupError(f"Lane `{s_raw}` not found on active track")
                self._tr_roll_mask_source = s_raw
        if lock is not None:
            ls = str(lock).strip().lower()
            if ls == "toggle":
                self._tr_roll_mask_lock = not self._tr_roll_mask_lock
            elif ls in ("1", "true", "on", "yes", "lock"):
                self._tr_roll_mask_lock = True
            elif ls in ("0", "false", "off", "no", "free"):
                self._tr_roll_mask_lock = False
            else:
                raise ValueError(f"Invalid lock value `{lock}` (expected true|false|toggle)")
        return {"source": self._tr_roll_mask_source, "lock": self._tr_roll_mask_lock}

    def _resolve_active_track_harmony_spans(self, track: Node | None) -> list[TrackChordSpan]:
        if track is None or track.kind != "track":
            return []
        src = str(self._tr_roll_mask_source or "auto").strip()
        if src == "off":
            return []
        lanes = list(track.payload.get("lanes") or ())
        lane_ids = {str(ln.get("lane_id") or "") for ln in lanes}
        if src == "auto":
            src_lid = ""
        elif src in lane_ids:
            src_lid = src
        else:
            src_lid = ""
        return self._cached_track_harmony_spans(track, src_lid)

    # --- Live Chord Lane Audition (100% Silent in Offline Bounce/Export!) ---

    def _chord_audition_live_sig(self, track: Node | None) -> tuple[Any, ...]:
        """Return content signature for active Track's live Chord Lane audition state."""
        if track is None or track.kind != "track":
            return ()
        cln = find_chord_lane(track)
        if cln is None or not bool(cln.get("audition", False)) or bool(cln.get("mute", False)):
            return ()
        clid = str(cln.get("lane_id") or "")
        g = self.controller.graph
        items: list[tuple[Any, ...]] = []
        for cl in track.payload.get("clips") or ():
            if str(cl.get("lane_id") or "") != clid:
                continue
            sid = str(cl.get("source_node_id") or cl.get("realization_id") or "")
            if sid in g and g.get(sid).kind == "phrase":
                pn = g.get(sid)
                items.append((sid, pn.content_hash, round(float(Decimal(str(cl.get("start_beat", "0")))), 4)))
        return ("chord_aud", clid, tuple(items))

    def _inject_chord_audition_buffer(
        self,
        *,
        track: Node | None,
        ch_bufs: dict[str, np.ndarray],
        ch_clip_sigs: dict[str, list[tuple[Any, ...]]],
        bpm: float,
        sr: int,
        sec_per_beat: float,
        tempo_map: Any,
        max_end_frame: int,
        total_frames: int,
    ) -> tuple[int, int]:
        """Mix soft warm stereo Chord Lane audition bed into live playback when `audition=True` (`SPEC-088`)."""
        if track is None or track.kind != "track":
            return max_end_frame, total_frames
        cln = find_chord_lane(track)
        if cln is None or not bool(cln.get("audition", False)) or bool(cln.get("mute", False)):
            return max_end_frame, total_frames
        clid = str(cln.get("lane_id") or "")
        g = self.controller.graph
        spb = 60.0 / max(30.0, float(bpm))
        for cl in track.payload.get("clips") or ():
            if str(cl.get("lane_id") or "") != clid:
                continue
            sid = str(cl.get("source_node_id") or cl.get("realization_id") or "")
            if sid not in g or g.get(sid).kind != "phrase":
                continue
            pn = g.get(sid)
            raw_notes = list(pn.payload.get("notes") or ())
            if not raw_notes:
                continue
            p_bpb = self._phrase_bpb(pn)
            p_bars = max(0.5, float(Decimal(str(pn.payload.get("length_bars", 4)))))
            g_notes, core_dur = phrase_notes_to_guide_notes(
                raw_notes, bpm=bpm, length_bars=p_bars, beats_per_bar=p_bpb
            )
            pcm = render_notes_to_guide(g_notes, max(0.25, core_dur), sample_rate=sr, sec_per_beat=spb)
            seg = ensure_stereo_f32(pcm) * np.float32(_CHORD_AUDITION_GAIN)
            if len(seg) == 0:
                continue
            cl_sb = float(Decimal(str(cl.get("start_beat", "0"))))
            beat_s = tempo_map.beat_to_sec(max(0.0, cl_sb)) if not tempo_map.is_constant else (cl_sb * sec_per_beat)
            start_f = max(0, int(round(beat_s * sr)))
            end_f = start_f + len(seg)
            max_end_frame = max(max_end_frame, end_f)
            total_frames = max(total_frames, end_f)
            buf = ch_bufs.get(CHORD_AUDITION_CHANNEL_KEY)
            if buf is None:
                buf = np.zeros((end_f, 2), dtype=np.float32)
            elif len(buf) < end_f:
                padded = np.zeros((end_f, 2), dtype=np.float32)
                padded[: len(buf)] = buf
                buf = padded
            buf[start_f:end_f] += seg
            ch_bufs[CHORD_AUDITION_CHANNEL_KEY] = buf
            ch_clip_sigs.setdefault(CHORD_AUDITION_CHANNEL_KEY, []).append(
                ("chord_aud", pn.id, pn.content_hash, start_f, len(seg))
            )
        return max_end_frame, total_frames

    # --- Pinned & Collapsible Top Chord Lane in Track Timeline ---

    def _render_pinned_chord_lane(
        self,
        ctx: Any,
        track: Node,
        *,
        tx: float,
        chord_top: float,
        tw: float,
        vscroll_w: float,
        grid_x: float,
        grid_w: float,
        grid_right: float,
        bar_grid: Sequence[Mapping[str, Any]],
        total_beats: float,
    ) -> float:
        """Render the pinned & collapsible top `♫ Chords` lane directly under the Bar/Meter Ruler.

        Returns the height consumed (`0.0`, `26.0`, or `54.0`).
        """
        cln = find_chord_lane(track)
        if cln is None:
            self._tr_chord_lane_rect = (0.0, 0.0, 0.0, 0.0)
            return 0.0

        sc = ctx.screen
        C = self.gesso.Color
        g = self.controller.graph
        lid = str(cln.get("lane_id") or "lane_chords")
        collapsed = bool(cln.get("collapsed", False))
        aud_on = bool(cln.get("audition", False)) and not bool(cln.get("mute", False))
        chord_h = TR_CHORD_COLLAPSED_H if collapsed else TR_CHORD_EXPANDED_H
        is_sel_lane = lid == self._tr_selected_lane_id
        self._tr_chord_lane_rect = (tx, chord_top, tw - vscroll_w, chord_h)

        # Left Pinned Header
        sc.rounded_rect(
            tx + 1.0, chord_top, TR_LANE_W - 2.0, chord_h - 1.5,
            fill=C.from_hex(0x102235 if is_sel_lane else 0x0C1A2B),
            border_width=1.2 if is_sel_lane else 0.8,
            border_color=C.from_hex(0x22D3EE if is_sel_lane else 0x164E63),
        )
        chev = "▸" if collapsed else "▾"
        sc.text(tx + 7.0, chord_top + (5.5 if collapsed else 7.0), chev, font_size=10.5, mono=True, bold=True, color=C.from_hex(0x22D3EE))
        sc.text(
            tx + 19.0, chord_top + (5.5 if collapsed else 7.0),
            "♫ Chords", font_size=10.2, bold=True, color=C.from_hex(0xE0F2FE if is_sel_lane else 0xA5F3FC),
        )

        # Audition (`♪`) & Quick-Add (`+`) pills on Header
        aud_x = tx + TR_LANE_W - 49.0
        add_x = tx + TR_LANE_W - 24.0
        pill_y = chord_top + (3.5 if collapsed else 25.0)
        pill_h = 18.0 if collapsed else 20.0
        sc.rounded_rect(
            aud_x, pill_y, 22.0, pill_h, corner_radius=4.0,
            fill=C.from_hex(0x059669 if aud_on else 0x1E293B),
            border_width=0.7, border_color=C.from_hex(0x34D399 if aud_on else 0x334155),
        )
        sc.text(aud_x + 6.5, pill_y + (3.0 if collapsed else 4.0), "♪", font_size=9.8, bold=True, color=C.from_hex(0xF8FAFC if aud_on else 0x64748B))
        sc.rounded_rect(
            add_x, pill_y, 20.0, pill_h, corner_radius=4.0,
            fill=C.from_hex(0x0284C7 if track.is_editable else 0x1E293B),
            border_width=0.7, border_color=C.from_hex(0x38BDF8 if track.is_editable else 0x334155),
        )
        sc.text(add_x + 5.5, pill_y + (2.5 if collapsed else 3.5), "+", font_size=10.5, mono=True, bold=True, color=C.from_hex(0xF8FAFC if track.is_editable else 0x64748B))
        if not collapsed:
            aud_txt = "♪ preview" if aud_on else "guide only"
            sc.text(tx + 9.0, chord_top + 28.0, aud_txt, font_size=8.6, mono=True, color=C.from_hex(0x34D399 if aud_on else 0x64748B))

        # Right Pinned Timeline Strip
        sc.rounded_rect(grid_x, chord_top, grid_w, chord_h - 1.5, fill=C.from_hex(0x081322))
        sc.rounded_rect(tx + 1.0, chord_top + chord_h - 1.5, tw - 2.0 - vscroll_w, 1.5, fill=C.from_hex(0x164E63))

        sc.push_clip(grid_x, chord_top, grid_w - 1.0, chord_h - 1.5)
        for bg in bar_grid:
            b_start = float(bg["start_beat"])
            if b_start > total_beats + 0.01:
                break
            bx_bar = grid_x + (b_start - self.tr_left_beat) * self.tr_px_per_beat
            if bx_bar > grid_right:
                break
            if bx_bar >= grid_x - 2.0:
                sc.rounded_rect(bx_bar, chord_top, 1.0, chord_h - 1.5, fill=C.from_hex(0x1E3A5F))

        eff_key = self._get_key()
        chord_clips = [cl for cl in (track.payload.get("clips") or ()) if str(cl.get("lane_id") or "") == lid]
        if collapsed:
            spans = self._cached_track_harmony_spans(track, lid)
            if not spans:
                sc.text(
                    grid_x + 8.0, chord_top + 6.0,
                    "Drop or click + to paste harmony phrases here",
                    font_size=8.8, mono=True, color=C.from_hex(0x475569),
                )
            else:
                prev_k = ""
                for sp in spans:
                    sx0 = grid_x + (sp.start_beat - self.tr_left_beat) * self.tr_px_per_beat
                    sx1 = grid_x + (sp.end_beat - self.tr_left_beat) * self.tr_px_per_beat
                    if sx1 < grid_x or sx0 > grid_right:
                        prev_k = sp.key_str
                        continue
                    cx0 = max(grid_x, sx0)
                    cw_s = max(6.0, min(grid_right, sx1) - cx0)
                    is_sel = bool(sp.clip_id and sp.clip_id in self._tr_selected_clip_ids)
                    sc.rounded_rect(
                        cx0 + 0.5, chord_top + 2.5, max(4.0, cw_s - 1.0), chord_h - 6.0, corner_radius=3.5,
                        fill=C(14, 116, 144, 145) if is_sel else C(15, 76, 102, 130),
                        border_width=1.2 if is_sel else 0.7,
                        border_color=C.from_hex(0xF8FAFC if is_sel else 0x22D3EE),
                    )
                    lbl_c = sp.chord_symbol or "?"
                    if prev_k and sp.key_str != prev_k and cw_s >= 64.0:
                        lbl_c = f"{lbl_c} · {_short_key_tag(sp.key_str)}"
                    if cw_s >= 16.0:
                        sc.text(
                            cx0 + 4.5, chord_top + 5.5,
                            self._trunc(lbl_c, cw_s - 7.0, 9.2, mono=True, bold=True),
                            font_size=9.2, mono=True, bold=True, color=C.from_hex(0xECFEFF),
                        )
                    prev_k = sp.key_str
        else:
            if not chord_clips:
                sc.text(
                    grid_x + 10.0, chord_top + 19.0,
                    "♫ Chords lane — select a harmony phrase & click + (or Outliner +) to paste chord blocks here",
                    font_size=9.4, mono=True, color=C.from_hex(0x475569),
                )
            for cl in chord_clips:
                sb = float(cl.get("start_beat", 0.0))
                _lb, core_b, _tb = self._clip_timing_beats(cl)
                cx0 = grid_x + (sb - self.tr_left_beat) * self.tr_px_per_beat
                cw_c = max(24.0, core_b * self.tr_px_per_beat)
                if cx0 + cw_c < grid_x or cx0 > grid_right:
                    continue
                is_sel = str(cl.get("clip_id")) in self._tr_selected_clip_ids
                sc.rounded_rect(
                    cx0, chord_top + 4.0, cw_c, chord_h - 9.0, corner_radius=5.0,
                    fill=C.from_hex(0x155E75 if is_sel else 0x0E4A5C),
                    border_width=1.8 if is_sel else 1.0,
                    border_color=C.from_hex(0xF8FAFC if is_sel else 0x22D3EE),
                )
                src_id = str(cl.get("source_node_id") or cl.get("realization_id") or "")
                pn = g.get(src_id) if (src_id in g and g.get(src_id).kind == "phrase") else None
                ttl = f"♫ {self._clip_display_label(cl)}"
                sc.text(
                    max(grid_x + 4.0, cx0 + 6.0), chord_top + 7.0,
                    self._trunc(ttl, max(20.0, cw_c - 10.0), 9.2, bold=True),
                    font_size=9.2, bold=True, color=C.from_hex(0xECFEFF),
                )
                if pn is not None:
                    c_labels = self._cached_clip_chord_labels(pn, eff_key)
                    for ls, le, sym in c_labels:
                        px0 = grid_x + (sb + ls - self.tr_left_beat) * self.tr_px_per_beat
                        pw_c = max(14.0, (le - ls) * self.tr_px_per_beat)
                        if px0 + pw_c < max(grid_x, cx0) or px0 > min(grid_right, cx0 + cw_c):
                            continue
                        dx0 = max(cx0 + 3.0, px0 + 1.5)
                        dw_c = min(cx0 + cw_c - 3.0, px0 + pw_c - 1.5) - dx0
                        if dw_c < 12.0:
                            continue
                        sc.rounded_rect(
                            dx0, chord_top + 23.0, dw_c, 20.0, corner_radius=3.5,
                            fill=C(6, 182, 212, 62), border_width=0.7, border_color=C(34, 211, 238, 165),
                        )
                        sc.text(
                            dx0 + 4.0, chord_top + 27.0,
                            self._trunc(sym, dw_c - 6.0, 9.2, mono=True, bold=True),
                            font_size=9.2, mono=True, bold=True, color=C.from_hex(0xCFFAFE),
                        )
        sc.pop_clip()
        sc.hit_region("track_chord_lane", tx, chord_top, tw - vscroll_w, chord_h, capture_drag=True, capture_wheel=True, cursor="pointer")
        return chord_h

    def _handle_track_chord_pointer_down(
        self, ctx: Any, lx: float, _ly: float, btn: str, sx: float, sy: float, *, shift_held: bool = False, clicks: int = 1
    ) -> None:
        tr = self._active_track()
        cln = find_chord_lane(tr)
        if tr is None or cln is None:
            return
        lid = str(cln.get("lane_id") or "lane_chords")
        self._tr_selected_lane_id = lid

        if lx < TR_LANE_W:
            if btn == "right":
                self.open_context_menu(tr.id, sx, sy)
                return
            if btn != "left" or not tr.is_editable:
                return
            if lx <= 24.0:
                self.run_command(
                    format_command("track.update_lane", tr.id, lane_id=lid, collapsed=not bool(cln.get("collapsed", False))),
                    ctx=ctx, toast=False,
                )
                return
            if (TR_LANE_W - 49.0) <= lx <= (TR_LANE_W - 25.0):
                new_aud = not bool(cln.get("audition", False))
                self.run_command(
                    format_command("track.update_lane", tr.id, lane_id=lid, audition=new_aud),
                    ctx=ctx, toast=False,
                )
                return
            if (TR_LANE_W - 24.0) <= lx <= (TR_LANE_W - 4.0):
                self._quick_place_phrase_on_chord_lane(ctx, tr, lid)
                return
            return

        beat = max(0.0, self.tr_left_beat + (lx - TR_LANE_W) / max(10.0, self.tr_px_per_beat))
        for cl in reversed(list(tr.payload.get("clips") or ())):
            if str(cl.get("lane_id") or "") != lid:
                continue
            sb = float(cl.get("start_beat", 0.0))
            _lb, core_b, _tb = self._clip_timing_beats(cl)
            if sb <= beat <= sb + core_b:
                cid = str(cl.get("clip_id"))
                if shift_held and btn == "left":
                    if cid in self._tr_selected_clip_ids:
                        self._tr_selected_clip_ids.discard(cid)
                    else:
                        self._tr_selected_clip_ids.add(cid)
                    return
                self._tr_selected_clip_ids = {cid}
                self._tr_selected_auto_ids.clear()
                self._mark_track_selection_changed()
                src_id = str(cl.get("source_node_id") or "")
                if btn == "right":
                    self._tr_last_clip_click_id = None
                    self._tr_ctx_click_beat = round(beat * 4.0) / 4.0
                    self._tr_ctx_click_lane_id = lid
                    self.open_context_menu(src_id if src_id in self.controller.graph else tr.id, sx, sy)
                elif btn == "left":
                    now_ts = time.monotonic()
                    prev_cid = getattr(self, "_tr_last_clip_click_id", None)
                    prev_ts = float(getattr(self, "_tr_last_clip_click_ts", 0.0) or 0.0)
                    is_dbl = (clicks >= 2) or (prev_cid == cid and (now_ts - prev_ts) < 0.38)
                    if is_dbl and not shift_held and self._open_track_clip_target(ctx, tr, cl):
                        return
                    self._tr_last_clip_click_id = cid
                    self._tr_last_clip_click_ts = now_ts
                    if tr.is_editable:
                        self._tr_drag = {
                            "kind": "chord_clip",
                            "clip_id": cid,
                            "orig_beat": sb,
                            "start_beat": beat,
                            "last_beat": sb,
                            "last_lane": lid,
                        }
                return

        self._tr_last_clip_click_id = None
        self._tr_selected_clip_ids.clear()
        self._tr_selected_auto_ids.clear()
        self._set_track_cursor_beat(beat)
        if btn == "right":
            self._tr_ctx_click_beat = round(beat * 2.0) / 2.0
            self._tr_ctx_click_lane_id = lid
            self.open_context_menu(tr.id, sx, sy)

    def _handle_track_chord_pointer_move(self, ctx: Any, lx: float) -> None:
        tr = self._active_track()
        if tr is None or not tr.is_editable or not self._tr_drag or self._tr_drag.get("kind") != "chord_clip":
            return
        beat = max(0.0, self.tr_left_beat + (lx - TR_LANE_W) / max(10.0, self.tr_px_per_beat))
        delta_b = beat - float(self._tr_drag["start_beat"])
        new_beat = max(0.0, round((float(self._tr_drag["orig_beat"]) + delta_b) * 2.0) / 2.0)
        if abs(new_beat - float(self._tr_drag["last_beat"])) > 1e-6:
            self._tr_last_clip_click_id = None
            self._tr_drag["last_beat"] = new_beat
            self.run_command(
                format_command("track.move_clip", tr.id, clip_id=str(self._tr_drag["clip_id"]), beat=new_beat, lane=str(self._tr_drag["last_lane"])),
                ctx=ctx, toast=False,
            )

    def _quick_place_phrase_on_chord_lane(self, ctx: Any, track: Node, chord_lid: str) -> None:
        ph = self._active_phrase()
        if ph is None:
            phrases = list(self.controller.graph.nodes(kind="phrase"))
            ph = phrases[0] if phrases else None
        if ph is None:
            ctx.toast("Create or generate a harmony phrase first, then click + on ♫ Chords")
            return
        next_beat = self._resolve_track_insert_beat(track, chord_lid)
        res = self.run_command(format_command("track.add_clip", track.id, ph.id, lane=chord_lid, beat=next_beat), ctx=ctx)
        if res.ok and res.data.get("clip_id"):
            self._tr_selected_clip_ids = {str(res.data["clip_id"])}
            self._tr_selected_auto_ids.clear()
            self._mark_track_selection_changed()

    # --- Track Roll Song-Wide Harmony Strip, 5-Color Tone-Role Shading & Lock ---

    def _render_track_roll_harmony_strip(
        self,
        ctx: Any,
        track: Node,
        *,
        tx: float,
        strip_y: float,
        rail_w: float,
        key_w: float,
        grid_x: float,
        grid_w: float,
    ) -> list[TrackChordSpan]:
        """Render the Track Roll top Harmony Strip & mask controls; return resolved `TrackChordSpan`s."""
        nb = self.notebook
        sc = ctx.screen
        C = self.gesso.Color
        cln = find_chord_lane(track)
        spans = self._resolve_active_track_harmony_spans(track)
        self._tr_roll_harmony_spans_cache = spans

        # Left control cluster: Mask source dropdown + Lock/Free + ♪ Audition (or + Chd)
        sc.rounded_rect(tx + 2.0, strip_y, rail_w + key_w - 4.0, TR_ROLL_CHORD_STRIP_H, fill=C.from_hex(0x0B1526))
        mask_opts: list[tuple[str, str]] = [
            ("auto", "♫ Chords" if cln is not None else "Auto (Off)"),
            ("off", "Mask: Off"),
        ]
        for ln in track.payload.get("lanes") or ():
            lid_o = str(ln.get("lane_id") or "")
            if not lid_o or is_chord_lane(ln):
                continue
            lbl_o = str(ln.get("label") or lid_o)[:12]
            mask_opts.append((lid_o, f"L: {lbl_o}"))
        valid_vals = {k for k, _ in mask_opts}
        cur_src = self._tr_roll_mask_source if self._tr_roll_mask_source in valid_vals else "auto"

        cx0 = tx + 5.0
        nb.dropdown("tr_roll_mask_src", "", mask_opts, value=cur_src, rect=(cx0, strip_y + 2.0, 108.0, 22.0))
        lock_on = bool(self._tr_roll_mask_lock)
        nb.button(
            "btn_tr_roll_mask_lock",
            "Lock" if lock_on else "Free",
            accent=C.from_hex(0x059669 if lock_on else 0x7C3AED),
            rect=(cx0 + 111.0, strip_y + 2.0, 44.0, 22.0),
        )
        if cln is not None:
            aud_on = bool(cln.get("audition", False)) and not bool(cln.get("mute", False))
            nb.button(
                "btn_tr_chord_audition",
                "♪ On" if aud_on else "♪ Off",
                accent=C.from_hex(0x0D9488 if aud_on else 0x334155),
                rect=(cx0 + 158.0, strip_y + 2.0, 52.0, 22.0),
            )
        elif track.is_editable:
            nb.button(
                "btn_tr_add_chords",
                "+ Chd",
                accent=C.from_hex(0x0D9488),
                rect=(cx0 + 158.0, strip_y + 2.0, 52.0, 22.0),
            )

        # Right song-wide Chord Strip
        sc.rounded_rect(grid_x, strip_y, grid_w, TR_ROLL_CHORD_STRIP_H, fill=C.from_hex(0x081322))
        sc.rounded_rect(tx + 2.0, strip_y + TR_ROLL_CHORD_STRIP_H - 1.0, rail_w + key_w + grid_w - 4.0, 1.0, fill=C.from_hex(0x164E63))
        sc.push_clip(grid_x, strip_y, grid_w, TR_ROLL_CHORD_STRIP_H - 1.0)
        if not spans:
            hint = "Mask off" if cur_src == "off" else "♫ No chords yet — click + Chd or paste harmony phrases on Chords lane"
            sc.text(grid_x + 8.0, strip_y + 6.5, self._trunc(hint, max(40.0, grid_w - 16.0), 8.6, mono=True), font_size=8.6, mono=True, color=C.from_hex(0x475569))
        else:
            prev_k = ""
            for sp in spans:
                sx0 = grid_x + (sp.start_beat - self.tr_left_beat) * self.tr_px_per_beat
                sx1 = grid_x + (sp.end_beat - self.tr_left_beat) * self.tr_px_per_beat
                if sx1 < grid_x or sx0 > grid_x + grid_w:
                    prev_k = sp.key_str
                    continue
                bx0 = max(grid_x, sx0)
                bw = max(5.0, min(grid_x + grid_w, sx1) - bx0)
                key_mod = bool(prev_k and sp.key_str != prev_k)
                sc.rounded_rect(
                    bx0 + 0.5, strip_y + 2.5, max(3.0, bw - 1.0), TR_ROLL_CHORD_STRIP_H - 6.0, corner_radius=3.5,
                    fill=C(109, 40, 217, 130) if key_mod else C(15, 76, 102, 145),
                    border_width=1.0 if key_mod else 0.7,
                    border_color=C.from_hex(0xC084FC if key_mod else 0x22D3EE),
                )
                lbl = sp.chord_symbol or "?"
                if (key_mod or not prev_k) and bw >= 72.0:
                    lbl = f"{lbl} ({_short_key_tag(sp.key_str)})"
                if bw >= 16.0:
                    sc.text(
                        bx0 + 4.5, strip_y + 6.0,
                        self._trunc(lbl, bw - 7.0, 9.2, mono=True, bold=True),
                        font_size=9.2, mono=True, bold=True, color=C.from_hex(0xECFEFF),
                    )
                prev_k = sp.key_str
        sc.pop_clip()
        return spans

    def _draw_track_roll_tone_roles(
        self,
        sc: Any,
        C: Any,
        *,
        spans: Sequence[TrackChordSpan],
        grid_x: float,
        grid_y: float,
        grid_w: float,
        row_h: float,
    ) -> None:
        """Paint song-wide 5-color Tone-Role shading (`Root / Chord / Modal Color / Tension`) in Track Roll."""
        if not spans:
            return
        vis_b0 = max(0.0, float(self.tr_left_beat))
        vis_b1 = vis_b0 + grid_w / max(8.0, self.tr_px_per_beat) + 1.0

        root_exact = C(16, 185, 129, 118)
        root_oct = C(16, 185, 129, 76)
        root_bdr = C(110, 231, 183, 175)
        chd_exact = C(52, 211, 153, 86)
        chd_oct = C(16, 185, 129, 44)
        chd_bdr = C(110, 231, 183, 120)
        mod_fill = C(6, 182, 212, 54)
        mod_bdr = C(34, 211, 238, 125)
        ten_fill = C(245, 158, 11, 28)

        for sp in spans:
            if sp.end_beat <= vis_b0 or sp.start_beat >= vis_b1:
                continue
            mx0 = max(grid_x, grid_x + (sp.start_beat - self.tr_left_beat) * self.tr_px_per_beat)
            mx1 = min(grid_x + grid_w, grid_x + (sp.end_beat - self.tr_left_beat) * self.tr_px_per_beat)
            mw_s = mx1 - mx0
            if mw_s <= 1.0:
                continue
            for r in range(SCORE_ROLL_VISIBLE_ROWS):
                pitch = self._tr_roll_top_pitch - r
                if pitch < SCORE_ROLL_MIN_PITCH or pitch > SCORE_ROLL_MAX_PITCH:
                    continue
                role = classify_pitch_tone_role(pitch, key=sp.key_str, chord_pcs=sp.pcs, chord_root_pc=sp.root_pc)
                if role == "outside":
                    continue
                ry = grid_y + r * row_h
                is_exact = pitch in sp.pitches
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
                    mx0 + 0.5, ry + 0.5, max(2.0, mw_s - 1.0), max(2.0, row_h - 1.5),
                    corner_radius=2.0, fill=fill_c, border_width=bdr_w, border_color=bdr_c,
                )

    def _track_roll_note_tone_role(self, spans: Sequence[TrackChordSpan], abs_beat: float, pitch: int) -> str | None:
        if not spans:
            return None
        sp = resolve_track_harmony_at_beat(spans, abs_beat)
        if sp is None:
            return None
        return classify_pitch_tone_role(pitch, key=sp.key_str, chord_pcs=sp.pcs, chord_root_pc=sp.root_pc)

    def _check_track_roll_harmony_lock(
        self, ctx: Any, abs_beat: float, pitch: int, desired_dur: float
    ) -> tuple[bool, float]:
        """Enforce Track Roll Harmony `Lock` when active; returns `(allowed, clamped_dur)`."""
        spans = self._tr_roll_harmony_spans_cache
        if not self._tr_roll_mask_lock or not spans:
            return True, desired_dur
        if not track_harmony_is_allowed(spans, abs_beat, pitch):
            sp = resolve_track_harmony_at_beat(spans, abs_beat)
            sym = sp.chord_symbol if sp is not None and sp.chord_symbol else "chord"
            ctx.toast(f"Blocked by Harmony Lock ({sym}) — click Free or a highlighted chord row")
            return False, desired_dur
        max_d = track_harmony_max_dur(spans, abs_beat, pitch, desired_dur)
        if max_d >= 0.25:
            return True, min(desired_dur, max_d)
        return True, desired_dur

    def _wire_track_chords_handlers(self, nb: Any) -> None:
        @nb.on_click("btn_tr_add_chords")
        def _on_tr_add_chords(ctx: Any) -> None:
            tr = self._active_track()
            if tr is None or not tr.is_editable:
                return
            res = self.run_command(format_command("track.add_chord_lane", tr.id, audition=True), ctx=ctx)
            if res.ok and res.data.get("lane_id"):
                self._tr_selected_lane_id = str(res.data["lane_id"])

        @nb.on_click("btn_tr_chord_audition")
        def _on_tr_chord_audition(ctx: Any) -> None:
            tr = self._active_track()
            cln = find_chord_lane(tr)
            if tr is None or cln is None or not tr.is_editable:
                return
            new_aud = not bool(cln.get("audition", False))
            self.run_command(
                format_command("track.update_lane", tr.id, lane_id=str(cln["lane_id"]), audition=new_aud),
                ctx=ctx, toast=False,
            )

        @nb.on_change("tr_roll_mask_src")
        def _on_tr_roll_mask_src(ctx: Any) -> None:
            val = str(ctx.value("tr_roll_mask_src") or "auto").strip()
            if val != self._tr_roll_mask_source:
                self.run_command(format_command("view.track_harmony", source=val), ctx=ctx, toast=False)

        @nb.on_click("btn_tr_roll_mask_lock")
        def _on_tr_roll_mask_lock(ctx: Any) -> None:
            self.run_command("view.track_harmony lock=toggle", ctx=ctx, toast=False)
