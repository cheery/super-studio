"""Searchable Gesso Cartridge Browser, Favorites, 1-Click Audition & 2D Timbre Map (`SPEC-053` / `WRK-061`)."""
from __future__ import annotations

import math
from typing import Any

import numpy as np

from engine.audio_io import ensure_stereo_f32, resample_linear
from engine.cartridge_library import (
    CartridgeIndexEntry,
    CartridgeLibraryStore,
    FAMILY_COLORS,
    FAMILY_LABELS,
    FX_FAMILIES,
    SYNTH_FAMILIES,
    index_cartridge_fingerprint,
    scan_cartridge_index,
    search_cartridge_entries,
)
from engine.protocol import RenderRequest
from engine.wasm_cartridge import load_cartridge
from engine.wasm_fx import process_wasm_fx
from engine.wasm_synth_engine import WasmSynthEngine
from .shared import *  # noqa: F401,F403

_CB_VISIBLE_ROWS = 8


class GessoCartridgeBrowserMixin:
    def _init_cartridge_browser_state(self) -> None:
        self.show_cartridge_browser: bool = False
        self._cb_kind: str = "synth"  # "synth" | "fx"
        self._cb_target_fx_index: int | None = None
        self._cb_view_mode: str = "list"  # "list" | "map"
        self._cb_search: str = ""
        self._cb_family: str = "all"
        self._cb_origin: str = "all"  # "all" | "builtin" | "user" | "project"
        self._cb_fav_only: bool = False
        self._cb_recent_only: bool = False
        self._cb_similar_to: str = ""
        self._cb_audition_source: str = "note"  # "note" | "phrase"
        self._cb_selected_id: str = ""
        self._cb_scroll: int = 0
        self._cb_scroll_accum: float = 0.0
        self._cb_entries_cache: dict[str, list[CartridgeIndexEntry]] = {}
        self._cb_visible_ids: list[str] = []
        self._cb_map_dots: list[tuple[str, float, float, float]] = []
        self._cb_audition_cache: dict[tuple[Any, ...], np.ndarray] = {}
        self._cb_midi_play: bool = False
        self._cb_last_midi_note: str = ""
        self._cb_last_prewarm_sig: tuple[Any, ...] | None = None
        self._cb_last_warm_pair: tuple[int, int] = (0, 0)
        self._cb_pb_dir: int = 0
        self._cb_pb_raw: int = 0
        self._cb_pb_last_step_mono: float = 0.0
        self._cb_status: str = ""

    def _cb_store(self) -> CartridgeLibraryStore:
        st = getattr(self.controller, "_cartridge_library_store", None)
        if st is None:
            st = CartridgeLibraryStore()
            self.controller._cartridge_library_store = st
        return st

    def _cb_entries(self, *, force: bool = False) -> list[CartridgeIndexEntry]:
        k = "fx" if self._cb_kind == "fx" else "synth"
        if force or k not in self._cb_entries_cache:
            self._cb_entries_cache[k] = scan_cartridge_index(k)
        return self._cb_entries_cache[k]

    def _cb_filtered_entries(self) -> list[CartridgeIndexEntry]:
        entries = self._cb_entries()
        return search_cartridge_entries(
            entries,
            query=self._cb_search,
            family="" if self._cb_family == "all" else self._cb_family,
            origin="" if self._cb_origin == "all" else self._cb_origin,
            favorites_only=self._cb_fav_only,
            recent_only=self._cb_recent_only,
            similar_to=self._cb_similar_to,
            library_store=self._cb_store(),
        )

    def _cb_selected_entry(self, visible: list[CartridgeIndexEntry]) -> CartridgeIndexEntry | None:
        if not visible:
            return None
        for e in visible:
            if e.id == self._cb_selected_id:
                return e
        self._cb_selected_id = visible[0].id
        return visible[0]

    def open_cartridge_browser(
        self,
        kind: str = "synth",
        *,
        current_id: str = "",
        target_fx_index: int | None = None,
        ctx: Any | None = None,
    ) -> None:
        self._cb_kind = "fx" if str(kind).lower() == "fx" else "synth"
        self._cb_target_fx_index = target_fx_index
        self._cb_scroll = 0
        self._cb_scroll_accum = 0.0
        self._cb_similar_to = ""
        self._cb_status = ""
        self._cb_entries(force=True)
        if current_id:
            self._cb_selected_id = str(current_id)
        elif self._cb_kind == "synth":
            v = self._active_voice()
            if v is not None:
                self._cb_selected_id = str(v.payload.get("model_ref") or "")
        # Close competing modals cleanly
        self.show_projects_modal = False
        self.show_export_modal = False
        self.show_compose = False
        self.show_voice_designer = False
        self.show_midi_modal = False
        self.show_mic_modal = False
        self.show_song_info = False
        self.show_help = False
        self.show_cartridge_browser = True
        self._cb_last_midi_note = ""
        self._cb_last_prewarm_sig = None
        self._cb_pb_dir = 0
        self._cb_pb_raw = 0
        self._cb_pb_last_step_mono = 0.0
        if self._cb_kind == "synth" and self._cb_midi_play:
            self._cb_prewarm_selected_for_midi(prioritize=True)
        if ctx is not None:
            self._render_studio(ctx)

    def _cb_close_browser(self) -> None:
        self.show_cartridge_browser = False
        self._cb_last_midi_note = ""
        self._cb_last_prewarm_sig = None
        self._cb_pb_dir = 0
        self._cb_pb_raw = 0
        self._cb_pb_last_step_mono = 0.0
        if self._cb_midi_play and self.audio is not None:
            self.audio.audition_sample_off(-1)

    def _cb_midi_voice_payload(self) -> dict[str, Any] | None:
        """Return a synthetic WASM voice payload for the currently selected synth when MIDI audition is active."""
        if not (self.show_cartridge_browser and self._cb_midi_play and self._cb_kind == "synth"):
            return None
        vis = self._cb_filtered_entries()
        ent = self._cb_selected_entry(vis)
        if ent is None:
            return None
        return {
            "engine_id": "wasm_synth",
            "model_ref": str(ent.cartridge_dir),
            "default_params": {},
            "_cb_entry_id": ent.id,
            "_cb_entry_name": ent.name,
        }

    def _cb_prewarm_selected_for_midi(self, *, prioritize: bool = False) -> None:
        payload = self._cb_midi_voice_payload()
        if payload is None:
            return
        fx_spec = self._build_preview_fx_spec(include_pan_in_sig=True)
        fx_sig = fx_spec["sig"] if fx_spec is not None else ()
        sig = (payload["_cb_entry_id"], payload["model_ref"], fx_sig)
        if not prioritize and sig == self._cb_last_prewarm_sig:
            return
        self._cb_last_prewarm_sig = sig
        self._wasm_audition.prewarm_voice(payload, fx_spec=fx_spec, prioritize=prioritize)

    def _cb_toggle_midi_play(self, *, enabled: bool | None = None, ctx: Any | None = None) -> bool:
        """Toggle live MIDI keyboard auditioning for the Cartridge Browser (`btn_cb_midi_play`)."""
        if self._cb_kind != "synth":
            return False
        new_val = (not self._cb_midi_play) if enabled is None else bool(enabled)
        self._cb_midi_play = new_val
        self._cb_last_midi_note = ""
        self._cb_last_prewarm_sig = None
        if new_val:
            if self.midi.connected_port is None:
                self._midi_ports_cache = self.midi.list_ports()
                if self._midi_ports_cache:
                    try:
                        self.midi.connect("auto")
                    except Exception:
                        pass
            self._cb_prewarm_selected_for_midi(prioritize=True)
            vis = self._cb_filtered_entries()
            sel = self._cb_selected_entry(vis)
            sel_nm = sel.name if sel is not None else "synth"
            conn = self.midi.connected_port
            if conn is not None:
                self._cb_status = f"▦ MIDI ON ({conn.name}) — play keys to test {sel_nm}"
            else:
                self._cb_status = "▦ MIDI ON — no MIDI controller detected (plug in USB MIDI & click ▦ MIDI)"
        else:
            if self.audio is not None:
                self.audio.audition_sample_off(-1)
            self._cb_status = "▦ MIDI audition off"
        if ctx is not None:
            self._render_studio(ctx)
        return new_val

    def _cb_apply_entry(self, entry: CartridgeIndexEntry, *, ctx: Any | None = None) -> bool:
        store = self._cb_store()
        if entry.kind == "synth":
            v = self._active_voice()
            if v is None or not v.is_editable:
                self._cb_status = "No editable Voice selected"
                return False
            res = self.run_command(
                format_command(
                    "voice.update",
                    v.id,
                    engine="wasm_synth",
                    model=entry.id,
                    wasm_sha256=entry.wasm_sha256 or None,
                ),
                ctx=ctx,
            )
            if res.ok:
                store.record_recent(entry.id, "synth")
                self._wasm_cart_cache = None
                self._cb_close_browser()
                self._maybe_prewarm_midi_voice()
                return True
            self._cb_status = res.error or "Failed to apply synth cartridge"
            return False

        # FX cartridge -> add module to active FX chain (or swap existing slot)
        fid = self._fx_active_chain_id
        if not fid or fid not in self.controller.graph:
            self._cb_status = "Select a Mixer channel with an FX chain first"
            return False
        if self._cb_target_fx_index is not None:
            res = self.run_command(
                format_command(
                    "fx.set_param",
                    fid,
                    index=self._cb_target_fx_index,
                    param="cartridge_id",
                    value=entry.id,
                ),
                ctx=ctx,
            )
        else:
            res = self.run_command(
                format_command(
                    "fx.add_module",
                    fid,
                    type="wasm_fx",
                    cartridge=entry.id,
                    wasm_sha256=entry.wasm_sha256 or None,
                ),
                ctx=ctx,
            )
        if res.ok:
            store.record_recent(entry.id, "fx")
            self._wasm_fx_cart_cache = None
            self._cb_close_browser()
            return True
        self._cb_status = res.error or "Failed to apply FX cartridge"
        return False

    def _cb_warm_wasm_engine(self) -> tuple[WasmSynthEngine, bool]:
        """Reuse the persistent warm `WasmSynthEngine` so auditions never spawn/leak cold Node workers (`BUG-064`)."""
        eng = getattr(self.controller.runner, "_engines", {}).get("wasm_synth")
        if isinstance(eng, WasmSynthEngine):
            return eng, False
        eng = WasmSynthEngine()
        return eng, True

    def _cb_audition_entry(self, entry: CartridgeIndexEntry, *, ctx: Any | None = None) -> bool:
        """1-click lazy audition using the warm WASM worker + LRU cache (`BUG-064` zero UI freeze / zero leaked Node)."""
        if self.audio is None:
            self._cb_status = "Audio engine unavailable"
            return False
        try:
            sr = int(self.audio.sample_rate)
            ph_hash = ""
            if entry.kind == "synth" and self._cb_audition_source == "phrase":
                ph = self._active_phrase()
                if ph is not None:
                    ph_hash = str(ph.content_hash)
            cache_key = (entry.kind, entry.id, entry.wasm_sha256, self._cb_audition_source, ph_hash, sr)
            pcm = self._cb_audition_cache.get(cache_key)
            if pcm is None:
                if entry.kind == "synth":
                    cart = load_cartridge(entry.cartridge_dir)
                    use_phrase = self._cb_audition_source == "phrase"
                    notes: list[dict[str, Any]] = []
                    bpm = float(self._get_bpm())
                    length_bars = 1.0
                    if use_phrase:
                        ph = self._active_phrase()
                        if ph is not None:
                            raw_ns = list(ph.payload.get("notes") or [])
                            notes = [
                                {
                                    "start_beat": float(n.get("start_beat", 0.0)),
                                    "dur_beats": float(n.get("dur_beats", 0.5)),
                                    "pitch": int(n.get("pitch", 60)),
                                    "velocity": int(n.get("velocity", 96)),
                                }
                                for n in raw_ns
                                if float(n.get("start_beat", 0.0)) < 16.0
                            ]
                            length_bars = min(4.0, max(1.0, float(ph.payload.get("length_bars", 2.0))))
                    if not notes:
                        if cart.drum_map:
                            pitches = sorted(int(k) for k in cart.drum_map.keys())
                            p0 = 36 if 36 in cart.drum_map else pitches[0]
                            p1 = 38 if 38 in cart.drum_map else (pitches[1] if len(pitches) > 1 else p0)
                            p2 = 42 if 42 in cart.drum_map else (pitches[-1] if pitches else p0)
                            notes = [
                                {"start_beat": 0.0, "dur_beats": 0.5, "pitch": p0, "velocity": 115},
                                {"start_beat": 0.5, "dur_beats": 0.25, "pitch": p2, "velocity": 82},
                                {"start_beat": 1.0, "dur_beats": 0.5, "pitch": p1, "velocity": 112},
                                {"start_beat": 1.5, "dur_beats": 0.25, "pitch": p2, "velocity": 80},
                            ]
                            bpm = 116.0
                        elif entry.family in ("brass", "percussion") or "deep" in entry.tags or "titanic" in entry.tags:
                            notes = [
                                {"start_beat": 0.0, "dur_beats": 1.8, "pitch": 33, "velocity": 110},
                                {"start_beat": 2.0, "dur_beats": 1.8, "pitch": 28, "velocity": 106},
                            ]
                            bpm = 104.0
                        elif entry.family == "pads":
                            notes = [
                                {"start_beat": 0.0, "dur_beats": 3.0, "pitch": 50, "velocity": 94},
                                {"start_beat": 0.0, "dur_beats": 3.0, "pitch": 57, "velocity": 84},
                                {"start_beat": 0.0, "dur_beats": 3.0, "pitch": 65, "velocity": 80},
                            ]
                            bpm = 104.0
                        else:
                            notes = [
                                {"start_beat": 0.0, "dur_beats": 0.85, "pitch": 60, "velocity": 100},
                                {"start_beat": 1.0, "dur_beats": 0.85, "pitch": 64, "velocity": 104},
                                {"start_beat": 2.0, "dur_beats": 0.85, "pitch": 67, "velocity": 108},
                                {"start_beat": 3.0, "dur_beats": 1.0, "pitch": 72, "velocity": 110},
                            ]
                            bpm = 124.0
                    eng, owned = self._cb_warm_wasm_engine()
                    try:
                        res = eng.render(
                            RenderRequest(
                                phrase_notes=tuple(notes),
                                length_bars=length_bars,
                                bpm=bpm,
                                key=self._get_key(),
                                voice_name=entry.name,
                                voice_role="instrument",
                                caption="browser audition",
                                model_ref=str(entry.cartridge_dir),
                                params={
                                    "tail_sec": min(1.8, float(entry.default_tail_sec)),
                                    "skip_eval": True,
                                    "use_physics_fallback": True,
                                },
                            )
                        )
                    finally:
                        if owned:
                            eng.close()
                    pcm = ensure_stereo_f32(res.audio)
                    if res.sample_rate != sr:
                        pcm = resample_linear(pcm, res.sample_rate, sr)
                else:
                    # FX audition: clean harmonic + transient test chord through the FX cartridge
                    dur = 1.4
                    n_s = int(dur * sr)
                    t = np.arange(n_s, dtype=np.float64) / float(sr)
                    sig = (
                        0.34 * np.sin(2.0 * math.pi * 220.0 * t) * np.exp(-2.6 * t)
                        + 0.24 * np.sin(2.0 * math.pi * 261.63 * t) * np.exp(-2.9 * t)
                        + 0.22 * np.sin(2.0 * math.pi * 329.63 * t) * np.exp(-3.2 * t)
                        + 0.16 * np.sin(2.0 * math.pi * 440.0 * t) * np.exp(-4.5 * t)
                    ).astype(np.float32)
                    probe = np.stack([sig, sig], axis=-1)
                    pcm, _, _ = process_wasm_fx(probe, sr, str(entry.cartridge_dir), extend_tail=True)
                    max_n = int(3.8 * sr)
                    if len(pcm) > max_n:
                        pcm = pcm[:max_n]
                if len(pcm) > 0:
                    if len(self._cb_audition_cache) >= 48:
                        self._cb_audition_cache.pop(next(iter(self._cb_audition_cache)))
                    self._cb_audition_cache[cache_key] = pcm

            if len(pcm) == 0:
                return False
            self._warm_track_sig = None
            self._warm_score_sig = None
            self._warm_melody_sig = None
            pub_len = self._publish_preview_audio(pcm, fallback_key="wasm_audition", trim_db=-6.0, start_frame=0)
            self.audio.set_transport_gates(mix_enabled=True, notes_enabled=False)
            self.audio.set_loop(0, max(1, pub_len))
            self.audio.seek(0)
            self.audio.advancing = True
            self.audio.playing = True
            self.play_mode = "realization"
            self.is_playing = True
            self._cb_status = f"▶ Auditioning {entry.name}"
            self._sync_shell_policy()
            return True
        except Exception as exc:
            self._cb_status = f"Audition failed: {exc}"
            return False

    def _cb_move_selection(self, delta: int, *, ctx: Any | None = None) -> None:
        visible = self._cb_filtered_entries()
        if not visible:
            return
        ids = [e.id for e in visible]
        cur_idx = ids.index(self._cb_selected_id) if self._cb_selected_id in ids else 0
        nxt_idx = max(0, min(len(ids) - 1, cur_idx + delta))
        self._cb_selected_id = ids[nxt_idx]
        if nxt_idx < self._cb_scroll:
            self._cb_scroll = nxt_idx
        elif nxt_idx >= self._cb_scroll + _CB_VISIBLE_ROWS:
            self._cb_scroll = max(0, nxt_idx - _CB_VISIBLE_ROWS + 1)
        if self._cb_midi_play and self._cb_kind == "synth":
            self._cb_prewarm_selected_for_midi(prioritize=True)
        if ctx is not None:
            self._render_studio(ctx)

    def _cb_pick_random(self, *, ctx: Any | None = None, audition: bool = True) -> CartridgeIndexEntry | None:
        """Pick a random cartridge from the current filtered list, scroll to it, and audition it (`WRK-110`)."""
        visible = self._cb_filtered_entries()
        if not visible:
            self._cb_status = "No cartridges match current filter"
            return None
        pool = [e for e in visible if e.id != self._cb_selected_id] if len(visible) >= 2 else list(visible)
        picked = random.choice(pool)
        self._cb_selected_id = picked.id
        idx = next((i for i, e in enumerate(visible) if e.id == picked.id), 0)
        max_scroll = max(0, len(visible) - _CB_VISIBLE_ROWS)
        self._cb_scroll = max(0, min(max_scroll, idx - _CB_VISIBLE_ROWS // 2))
        if self._cb_midi_play and self._cb_kind == "synth":
            self._cb_prewarm_selected_for_midi(prioritize=True)
        if audition and self.audio is not None:
            self._cb_audition_entry(picked, ctx=ctx)
        self._cb_status = f"✦ Random: {picked.name}"
        if ctx is not None:
            self._render_studio(ctx)
        return picked

    def _audition_cartridge_id(self, cart_id: str, *, ctx: Any | None = None) -> None:
        """Play a short preview of a synth cartridge by ID when audio is active (`WRK-110`)."""
        if self.audio is None or not cart_id:
            return
        entries = scan_cartridge_index("synth")
        ent = next((e for e in entries if e.id == cart_id), None)
        if ent is not None:
            prev_kind = self._cb_kind
            self._cb_kind = "synth"
            try:
                self._cb_audition_entry(ent, ctx=ctx)
            finally:
                self._cb_kind = prev_kind

    def _cb_pb_repeat_interval(self, raw_val: int) -> float:
        """Map pitch-bend throw depth (`2200..8191`) to smooth cassette hold-scroll interval (`0.36s..0.13s`)."""
        mag = max(0.0, min(1.0, (abs(int(raw_val)) - 2200.0) / (8191.0 - 2200.0)))
        return 0.36 - 0.23 * mag

    def _cb_handle_midi_pitch_bend(self, raw_val: int, *, now_mono: float | None = None) -> bool:
        """Scroll Cartridge Browser cassettes with MIDI Pitch Bend wheel when open and no keys are held."""
        if not self.show_cartridge_browser or self.midi.held_pitches:
            self._cb_pb_dir = 0
            return False
        now = time.monotonic() if now_mono is None else float(now_mono)
        raw = int(raw_val)
        self._cb_pb_raw = raw
        if abs(raw) < 2200:
            self._cb_pb_dir = 0
            self._cb_pb_last_step_mono = 0.0
            return True
        direction = 1 if raw <= -2200 else -1
        if direction != self._cb_pb_dir:
            self._cb_pb_dir = direction
            self._cb_pb_last_step_mono = now
            self._cb_move_selection(direction)
            vis = self._cb_filtered_entries()
            sel = self._cb_selected_entry(vis)
            if sel is not None:
                self._cb_status = f"PB {'↓' if direction > 0 else '↑'} {sel.name}"
            return True
        if now - self._cb_pb_last_step_mono >= self._cb_pb_repeat_interval(raw):
            self._cb_pb_last_step_mono = now
            self._cb_move_selection(direction)
            vis = self._cb_filtered_entries()
            sel = self._cb_selected_entry(vis)
            if sel is not None:
                self._cb_status = f"PB {'↓' if direction > 0 else '↑'} {sel.name}"
            return True
        return True

    def _cb_poll_midi_pitch_bend(self, *, now_mono: float | None = None) -> bool:
        """Advance cassette scroll continuously while the hardware Pitch Bend wheel is held deflected."""
        if not self.show_cartridge_browser or self._cb_pb_dir == 0 or self.midi.held_pitches:
            self._cb_pb_dir = 0
            return False
        now = time.monotonic() if now_mono is None else float(now_mono)
        if now - self._cb_pb_last_step_mono >= self._cb_pb_repeat_interval(self._cb_pb_raw):
            self._cb_pb_last_step_mono = now
            self._cb_move_selection(self._cb_pb_dir)
            vis = self._cb_filtered_entries()
            sel = self._cb_selected_entry(vis)
            if sel is not None:
                self._cb_status = f"PB {'↓' if self._cb_pb_dir > 0 else '↑'} {sel.name}"
            return True
        return False

    def _handle_cartridge_browser_key(self, key: str, mods: Mapping[str, Any], ctx: Any) -> bool:
        """Handle keyboard navigation (`Up`/`Down`/`Enter`/`Space`/`Escape`) while Browser is open."""
        if not self.show_cartridge_browser:
            return False
        if key == "Escape":
            self._cb_close_browser()
            self._render_studio(ctx)
            return True
        if key in ("ArrowDown", "Down"):
            self._cb_move_selection(+1, ctx=ctx)
            return True
        if key in ("ArrowUp", "Up"):
            self._cb_move_selection(-1, ctx=ctx)
            return True
        if key in ("Enter", "Return"):
            vis = self._cb_filtered_entries()
            sel = self._cb_selected_entry(vis)
            if sel is not None:
                self._cb_apply_entry(sel, ctx=ctx)
                self._render_studio(ctx)
            return True
        if key == " " and bool(mods.get("ctrl")):
            vis = self._cb_filtered_entries()
            sel = self._cb_selected_entry(vis)
            if sel is not None:
                self._cb_audition_entry(sel, ctx=ctx)
                self._render_studio(ctx)
            return True
        return False

    def _handle_cartridge_browser_pointer(self, rid: str, sx: float, sy: float, clicks: int, ctx: Any) -> bool:
        if rid == "cb_backdrop":
            self._cb_close_browser()
            return True
        if rid == "cb_body":
            return True
        if rid.startswith("cb_row:"):
            cid = rid[len("cb_row:") :]
            self._cb_selected_id = cid
            if clicks >= 2:
                vis = self._cb_filtered_entries()
                ent = next((e for e in vis if e.id == cid), None)
                if ent is not None:
                    self._cb_apply_entry(ent, ctx=ctx)
            elif self._cb_midi_play and self._cb_kind == "synth":
                self._cb_prewarm_selected_for_midi(prioritize=True)
            self._render_studio(ctx)
            return True
        if rid.startswith("cb_fav:"):
            cid = rid[len("cb_fav:") :]
            now_f = self._cb_store().toggle_favorite(cid, self._cb_kind)
            self._cb_status = f"{'★ Added favorite' if now_f else '☆ Removed favorite'}: {cid}"
            self._render_studio(ctx)
            return True
        if rid.startswith("cb_play:"):
            cid = rid[len("cb_play:") :]
            self._cb_selected_id = cid
            ent = next((e for e in self._cb_entries() if e.id == cid), None)
            if ent is not None:
                self._cb_audition_entry(ent, ctx=ctx)
            self._render_studio(ctx)
            return True
        if rid.startswith("cb_sim:"):
            cid = rid[len("cb_sim:") :]
            self._cb_similar_to = "" if self._cb_similar_to == cid else cid
            self._cb_scroll = 0
            self._cb_selected_id = cid
            self._cb_status = f"≈ Showing cartridges similar to {cid}" if self._cb_similar_to else "Cleared similarity filter"
            self._render_studio(ctx)
            return True
        if rid == "cb_timbre_map":
            best_id = ""
            best_d = 26.0
            for cid, dx, dy, _r in self._cb_map_dots:
                dist = math.hypot(sx - dx, sy - dy)
                if dist < best_d:
                    best_d = dist
                    best_id = cid
            if best_id:
                self._cb_selected_id = best_id
                ent = next((e for e in self._cb_entries() if e.id == best_id), None)
                if ent is not None:
                    if clicks >= 2:
                        self._cb_apply_entry(ent, ctx=ctx)
                    else:
                        if self._cb_midi_play and self._cb_kind == "synth":
                            self._cb_prewarm_selected_for_midi(prioritize=True)
                        self._cb_audition_entry(ent, ctx=ctx)
                self._render_studio(ctx)
            return True
        return False

    def _render_cartridge_browser_modal(self, ctx: Any, vw: float, vh: float) -> None:
        nb = self.notebook
        sc = ctx.screen
        ov = self.gesso.ScreenCanvas()
        C = self.gesso.Color
        store = self._cb_store()

        # Full-screen dim backdrop (z_layer=10 overlay renders cleanly ABOVE all editor widgets!)
        ov.rounded_rect(0.0, 0.0, vw, vh, fill=C(4, 8, 18, 178))
        sc.hit_region("cb_backdrop", 0.0, 0.0, vw, vh, layer=10, capture_drag=False)

        mw = min(880.0, vw - 48.0)
        mh = min(610.0, vh - 44.0)
        mx = (vw - mw) * 0.5
        my = (vh - mh) * 0.5

        midi_live = self._cb_kind == "synth" and self._cb_midi_play
        border_hex = 0xA855F7 if self._cb_kind == "fx" else (0x10B981 if midi_live else 0x38BDF8)
        ov.rounded_rect(
            mx, my, mw, mh, corner_radius=12,
            fill=C(11, 18, 34, 253),
            border_width=1.8 if midi_live else 1.6,
            border_color=C.from_hex(border_hex),
        )
        # IMPORTANT (`BUG-064`): ALL modal hit regions & widgets MUST share `layer=10`!
        # Rust Gesso's `active_modal_layer()` takes max(widgets.layer, hit_regions.layer), so any
        # hit region with layer > 10 silently disables all layer=10 buttons, dropdowns & text inputs!
        sc.hit_region("cb_body", mx, my, mw, mh, layer=10, capture_drag=False)

        all_entries = self._cb_entries()
        visible = self._cb_filtered_entries()
        self._cb_visible_ids = [e.id for e in visible]
        sel = self._cb_selected_entry(visible)
        favs = store.favorites_set(self._cb_kind)

        # Header row
        kind_lbl = "WASM FX" if self._cb_kind == "fx" else "WASM Synths"
        title_col = 0xC084FC if self._cb_kind == "fx" else 0x38BDF8
        title_max_w = max(160.0, mw - (412.0 if self._cb_kind == "synth" else 232.0))
        ov.text(
            mx + 16.0, my + 14.0,
            self._trunc(f"◈ Cartridge Browser · {kind_lbl} ({len(visible)}/{len(all_entries)})", title_max_w, 14.0),
            font_size=14.0, bold=True, color=C.from_hex(title_col),
        )
        if self._cb_kind == "synth":
            conn = self.midi.connected_port
            midi_lbl = "▦ MIDI ON" if self._cb_midi_play else "▦ MIDI"
            midi_col = (
                (0x10B981 if conn is not None else 0xD97706)
                if self._cb_midi_play
                else 0x334155
            )
            nb.button(
                "btn_cb_midi_play",
                midi_lbl,
                accent=C.from_hex(midi_col),
                rect=(mx + mw - 384.0, my + 10.0, 96.0, 26.0),
                layer=10,
            )
            src_lbl = "♪ Phrase" if self._cb_audition_source == "phrase" else "♪ Test"
            nb.button(
                "btn_cb_aud_src",
                src_lbl,
                accent=C.from_hex(0x0F766E if self._cb_audition_source == "phrase" else 0x334155),
                rect=(mx + mw - 282.0, my + 10.0, 74.0, 26.0),
                layer=10,
            )
        nb.button(
            "btn_cb_view_list",
            "≡ List",
            accent=C.from_hex(0x0284C7 if self._cb_view_mode == "list" else 0x334155),
            rect=(mx + mw - 202.0, my + 10.0, 66.0, 26.0),
            layer=10,
        )
        nb.button(
            "btn_cb_view_map",
            "◌ 2D Map",
            accent=C.from_hex(0x7C3AED if self._cb_view_mode == "map" else 0x334155),
            rect=(mx + mw - 130.0, my + 10.0, 82.0, 26.0),
            layer=10,
        )
        nb.button("btn_cb_close", "✕", accent=C.from_hex(0x475569), rect=(mx + mw - 42.0, my + 10.0, 28.0, 26.0), layer=10)

        # Search input + Random picker + Origin selector
        sy = my + 46.0
        has_q = bool(self._cb_search)
        search_w = max(140.0, mw - (306.0 if has_q else 274.0))
        nb.text_input(
            "cb_search_in",
            "",
            value=self._cb_search,
            placeholder="Search name, tag, author, preset (e.g. metal bell, titanic, tape)…",
            rect=(mx + 16.0, sy, search_w, 28.0),
            layer=10,
        )
        if has_q:
            nb.button("btn_cb_clear_q", "×", accent=C.from_hex(0x475569), rect=(mx + mw - 284.0, sy, 26.0, 28.0), layer=10)
        nb.button("btn_cb_random", "✦ Rnd", accent=C.from_hex(0xD97706), rect=(mx + mw - 252.0, sy, 68.0, 28.0), layer=10)
        org_opts = [("all", "All Origins"), ("builtin", "Built-in"), ("user", "User"), ("project", "Project")]
        nb.dropdown("cb_origin_sel", "", org_opts, value=self._cb_origin, rect=(mx + mw - 178.0, sy, 162.0, 28.0), layer=10)

        # Filter pill bar: All | ★ Fav | ◷ Recent | Family pills…
        py = sy + 36.0
        px = mx + 16.0
        pills: list[tuple[str, str, bool, int]] = [
            ("btn_cb_pill_all", "All", (self._cb_family == "all" and not self._cb_fav_only and not self._cb_recent_only and not self._cb_similar_to), 0x0284C7),
            ("btn_cb_pill_fav", f"★ Fav ({len(favs)})", self._cb_fav_only, 0xD97706),
            ("btn_cb_pill_rec", "◷ Recent", self._cb_recent_only, 0x0F766E),
        ]
        fams = FX_FAMILIES if self._cb_kind == "fx" else SYNTH_FAMILIES
        for fam in fams:
            pills.append((f"btn_cb_fam_{fam}", FAMILY_LABELS.get(fam, fam.title()), self._cb_family == fam, FAMILY_COLORS.get(fam, 0x64748B)))
        for wid, lbl, active, col_hex in pills:
            pw = max(44.0, len(lbl) * 7.2 + 16.0)
            if px + pw > mx + mw - 16.0:
                break
            nb.button(wid, lbl, accent=C.from_hex(col_hex if active else 0x1E293B), rect=(px, py, pw, 22.0), layer=10)
            px += pw + 5.0

        # Active similarity banner (if set)
        content_y = py + 30.0
        if self._cb_similar_to:
            ov.rounded_rect(
                mx + 16.0, content_y, mw - 32.0, 24.0, corner_radius=5,
                fill=C.from_hex(0x1E1B4B), border_width=1.0, border_color=C.from_hex(0x818CF8),
            )
            ov.text(
                mx + 26.0, content_y + 6.0,
                f"≈ Sorted by Timbre Similarity to: {self._cb_similar_to}",
                font_size=10.5, mono=True, color=C.from_hex(0xC7D2FE),
            )
            nb.button("btn_cb_clear_sim", "Clear ≈", accent=C.from_hex(0x4F46E5), rect=(mx + mw - 92.0, content_y + 2.0, 72.0, 20.0), layer=10)
            content_y += 30.0

        footer_h = 84.0
        content_h = max(180.0, (my + mh - footer_h) - content_y - 8.0)

        # ── Main Content: List View OR 2D Timbre Map ─────────────────────
        self._cb_map_dots.clear()
        if self._cb_view_mode == "map":
            self._render_cb_timbre_map(ov, sc, C, mx + 16.0, content_y, mw - 32.0, content_h, visible, sel, favs, store)
        else:
            self._render_cb_list(ov, sc, C, mx + 16.0, content_y, mw - 32.0, content_h, visible, sel, favs)

        # ── Footer: Selected Cartridge Detail + Primary Actions ──────────
        fy = my + mh - footer_h
        ov.rounded_rect(
            mx + 16.0, fy, mw - 32.0, footer_h - 12.0, corner_radius=8,
            fill=C.from_hex(0x0F172A), border_width=1.0, border_color=C.from_hex(0x334155),
        )
        if sel is not None:
            fp = sel.effective_fingerprint(store.get_fingerprint(sel.wasm_sha256))
            fp_tag = "audio-fp" if fp.measured else "meta-fp"
            ov.text(
                mx + 26.0, fy + 8.0,
                self._trunc(f"{sel.name}  ·  {FAMILY_LABELS.get(sel.family, sel.family)}  ·  {sel.origin}  ·  by {sel.author}", mw - 340.0, 11.5),
                font_size=11.5, bold=True, color=C.from_hex(0xF8FAFC),
            )
            desc_line = (
                f"Tip: {sel.playing_tips}"
                if getattr(sel, "playing_tips", "")
                else (sel.description or (f"Tags: {', '.join(sel.tags[:8])}" if sel.tags else sel.id))
            )
            ov.text(
                mx + 26.0, fy + 27.0,
                self._trunc(desc_line, mw - 340.0, 10.5),
                font_size=10.5, color=C.from_hex(0xFCD34D if getattr(sel, "playing_tips", "") else 0x94A3B8),
            )
            ov.text(
                mx + 26.0, fy + 46.0,
                f"Bright {int(fp.brightness*100)}% · Attack {int(fp.attack*100)}% · Noise {int(fp.noisiness*100)}% ({fp_tag}) · {sel.knob_count} knobs · {sel.preset_count} presets",
                font_size=9.5, mono=True, color=C.from_hex(0x64748B),
            )
            bx = mx + mw - 318.0
            nb.button("btn_cb_audition", "▶ Play", accent=C.from_hex(0x0F766E), rect=(bx, fy + 10.0, 68.0, 26.0), layer=10)
            nb.button("btn_cb_similar", "≈ Similar", accent=C.from_hex(0x4F46E5), rect=(bx + 74.0, fy + 10.0, 78.0, 26.0), layer=10)
            nb.button("btn_cb_index_fp", "⚙ Index", accent=C.from_hex(0x334155), rect=(bx + 158.0, fy + 10.0, 64.0, 26.0), layer=10)
            nb.button("btn_cb_apply", "✓ Use", accent=C.from_hex(0x16A34A), rect=(bx + 228.0, fy + 10.0, 68.0, 26.0), layer=10)
            hint_col = 0x7DD3FC
            if midi_live:
                conn = self.midi.connected_port
                pv_spec = self._build_preview_fx_spec(include_pan_in_sig=True)
                _, w_c, w_t = self._wasm_audition.status_for_voice(
                    {"engine_id": "wasm_synth", "model_ref": str(sel.cartridge_dir), "default_params": {}},
                    fx_spec=pv_spec,
                )
                self._cb_last_warm_pair = (w_c, w_t)
                rdy_s = "ready" if (w_t > 0 and w_c >= w_t) else f"warming {w_c}/{w_t}"
                if self._cb_last_midi_note:
                    hint = f"▦ MIDI {self._cb_last_midi_note} · {rdy_s}"
                    hint_col = 0x34D399
                elif conn is not None:
                    hint = f"▦ MIDI: {conn.name} · {rdy_s}"
                    hint_col = 0x34D399 if (w_t > 0 and w_c >= w_t) else 0x38BDF8
                else:
                    hint = f"▦ MIDI ON · no port · {rdy_s}"
                    hint_col = 0xFBBF24
            else:
                hint = self._cb_status or "↑/↓ or MIDI PB select · Enter use · Ctrl+Space play"
            ov.text(bx, fy + 45.0, self._trunc(hint, 296.0, 9.5, mono=True), font_size=9.5, mono=True, color=C.from_hex(hint_col))
        else:
            ov.text(mx + 26.0, fy + 26.0, "No cartridges match the current filters.", font_size=11.0, color=C.from_hex(0x94A3B8))

        ctx.patch_overlay("modal_popover", ov.commands, z_layer=10)

    def _render_cb_list(
        self,
        ov: Any,
        sc: Any,
        C: Any,
        lx: float,
        ly: float,
        lw: float,
        lh: float,
        visible: list[CartridgeIndexEntry],
        sel: CartridgeIndexEntry | None,
        favs: set[str],
    ) -> None:
        ov.rounded_rect(
            lx, ly, lw, lh, corner_radius=8,
            fill=C.from_hex(0x070D19), border_width=1.0, border_color=C.from_hex(0x1E293B),
        )
        sc.hit_region("cb_list_scroll", lx, ly, lw, lh, layer=10, capture_drag=False, capture_wheel=True)

        max_scroll = max(0, len(visible) - _CB_VISIBLE_ROWS)
        self._cb_scroll = max(0, min(self._cb_scroll, max_scroll))
        row_h = max(36.0, (lh - 12.0) / _CB_VISIBLE_ROWS)
        slice_rows = visible[self._cb_scroll : self._cb_scroll + _CB_VISIBLE_ROWS]

        for idx, ent in enumerate(slice_rows):
            ry = ly + 6.0 + idx * row_h
            is_sel = sel is not None and ent.id == sel.id
            is_fav = ent.id in favs
            fam_col = FAMILY_COLORS.get(ent.family, 0x64748B)
            ov.rounded_rect(
                lx + 6.0, ry, lw - 18.0, row_h - 4.0, corner_radius=6,
                fill=C.from_hex(0x172554 if is_sel else (0x0D1628 if idx % 2 == 0 else 0x0B1322)),
                border_width=1.2 if is_sel else 0.7,
                border_color=C.from_hex(0x38BDF8 if is_sel else 0x1E293B),
            )
            # Clickable main row (same layer=10, registered AFTER cb_body/cb_list_scroll -> wins in rev order!)
            sc.hit_region(f"cb_row:{ent.id}", lx + 34.0, ry, lw - 144.0, row_h - 4.0, layer=10, capture_drag=False, cursor="pointer")

            # ★ Favorite toggle hit region (layer=10, registered after cb_row)
            ov.text(
                lx + 14.0, ry + row_h * 0.28,
                "★" if is_fav else "☆",
                font_size=13.0,
                color=C.from_hex(0xFBBF24 if is_fav else 0x475569),
            )
            sc.hit_region(f"cb_fav:{ent.id}", lx + 8.0, ry, 24.0, row_h - 4.0, layer=10, capture_drag=False, cursor="pointer")

            # Family color pip + Name
            ov.rounded_rect(lx + 38.0, ry + row_h * 0.44 - 4.0, 8.0, 8.0, corner_radius=4.0, fill=C.from_hex(fam_col))
            ov.text(
                lx + 52.0, ry + 5.0,
                self._trunc(ent.name, lw * 0.48, 11.5),
                font_size=11.5, bold=is_sel, color=C.from_hex(0xF8FAFC if is_sel else 0xE2E8F0),
            )
            # Tags & metadata sub-line
            tag_str = "  ".join(f"#{t}" for t in ent.tags[:5]) if ent.tags else ent.id
            ov.text(
                lx + 52.0, ry + 21.0,
                self._trunc(f"{FAMILY_LABELS.get(ent.family, ent.family)} · {tag_str}", lw - 210.0, 9.5, mono=True),
                font_size=9.5, mono=True, color=C.from_hex(0x64748B),
            )

            # Right quick-action pills: preset badge + ▶ Play + ≈ Similar (layer=10)
            rx = lx + lw - 108.0
            if ent.preset_count:
                ov.text(rx - 44.0, ry + row_h * 0.30, f"{ent.preset_count}p", font_size=9.5, mono=True, color=C.from_hex(0x94A3B8))
            ov.rounded_rect(rx, ry + 6.0, 40.0, row_h - 16.0, corner_radius=4, fill=C.from_hex(0x0F766E))
            ov.text(rx + 14.0, ry + row_h * 0.28, "▶", font_size=10.5, color=C.from_hex(0xF8FAFC))
            sc.hit_region(f"cb_play:{ent.id}", rx, ry + 4.0, 40.0, row_h - 12.0, layer=10, capture_drag=False, cursor="pointer")

            ov.rounded_rect(rx + 46.0, ry + 6.0, 40.0, row_h - 16.0, corner_radius=4, fill=C.from_hex(0x312E81 if self._cb_similar_to != ent.id else 0x6366F1))
            ov.text(rx + 60.0, ry + row_h * 0.28, "≈", font_size=11.5, color=C.from_hex(0xE0E7FF))
            sc.hit_region(f"cb_sim:{ent.id}", rx + 46.0, ry + 4.0, 40.0, row_h - 12.0, layer=10, capture_drag=False, cursor="pointer")

        # Draggable & clickable vertical scrollbar when list > visible rows (`BUG-099`)
        if len(visible) > _CB_VISIBLE_ROWS:
            self._draw_list_vscroll(
                ov, sc, "cb_vscroll",
                track_x=lx + lw - 10.5, track_y=ly + 6.0, track_w=5.5, track_h=lh - 12.0,
                hit_x=lx + lw - 16.0, hit_w=14.0,
                scroll_idx=self._cb_scroll, vis_count=_CB_VISIBLE_ROWS, total_count=len(visible),
                max_scroll=max_scroll, layer=10, track_fill=0x1E293B,
            )

    def _render_cb_timbre_map(
        self,
        ov: Any,
        sc: Any,
        C: Any,
        mx: float,
        my: float,
        mw: float,
        mh: float,
        visible: list[CartridgeIndexEntry],
        sel: CartridgeIndexEntry | None,
        favs: set[str],
        store: CartridgeLibraryStore,
    ) -> None:
        """Interactive 2D Timbre Map plotting `(X = Brightness, Y = Attack Sharpness)` color-coded by family."""
        ov.rounded_rect(
            mx, my, mw, mh, corner_radius=8,
            fill=C.from_hex(0x060B16), border_width=1.0, border_color=C.from_hex(0x334155),
        )
        pad_l, pad_r, pad_t, pad_b = 58.0, 26.0, 26.0, 32.0
        px0, py0 = mx + pad_l, my + pad_t
        pw, ph = max(80.0, mw - pad_l - pad_r), max(80.0, mh - pad_t - pad_b)

        # Subtle quadrant grid
        for frac in (0.25, 0.50, 0.75):
            gx = px0 + frac * pw
            gy = py0 + frac * ph
            col = C.from_hex(0x1E293B if frac == 0.50 else 0x111C30)
            ov.rect(gx, py0, 1.0, ph, fill=col)
            ov.rect(px0, gy, pw, 1.0, fill=col)

        # Axis labels
        ov.text(px0, my + 8.0, "↑ Percussive / Sharp Attack", font_size=9.5, mono=True, color=C.from_hex(0x64748B))
        ov.text(px0, my + mh - 18.0, "↓ Slow Swell / Bowed", font_size=9.5, mono=True, color=C.from_hex(0x64748B))
        ov.text(px0 + pw * 0.36, my + mh - 18.0, "Dark ← Brightness → Bright", font_size=9.5, mono=True, color=C.from_hex(0x94A3B8))

        sc.hit_region("cb_timbre_map", mx, my, mw, mh, layer=10, capture_drag=False, cursor="pointer")

        # Plot every visible cartridge dot
        for ent in visible:
            fp = ent.effective_fingerprint(store.get_fingerprint(ent.wasm_sha256))
            dx = px0 + max(0.04, min(0.95, fp.brightness)) * pw
            dy = py0 + (1.0 - max(0.05, min(0.94, fp.attack))) * ph
            r = 6.0 + 4.0 * fp.noisiness
            is_sel = sel is not None and ent.id == sel.id
            is_fav = ent.id in favs
            col = C.from_hex(FAMILY_COLORS.get(ent.family, 0x38BDF8))
            if is_fav:
                rf = r + 4.0
                ov.rounded_rect(dx - rf, dy - rf, 2.0 * rf, 2.0 * rf, corner_radius=rf, fill=C(250, 191, 36, 68))
            if is_sel:
                rs = r + 5.0
                ov.rounded_rect(dx - rs, dy - rs, 2.0 * rs, 2.0 * rs, corner_radius=rs, fill=C(56, 189, 248, 82), border_width=1.6, border_color=C.from_hex(0xF8FAFC))
            ov.rounded_rect(dx - r, dy - r, 2.0 * r, 2.0 * r, corner_radius=r, fill=col)
            # Crisp short label beside dot (always for selected, or when <= 36 visible)
            if is_sel or len(visible) <= 36:
                short_nm = ent.name.replace("Gestate ", "")[:18]
                lbl_x = min(px0 + pw - 96.0, dx + r + 4.0)
                ov.text(
                    lbl_x, dy - 6.0, short_nm,
                    font_size=9.5 if is_sel else 8.5,
                    bold=is_sel,
                    color=C.from_hex(0xF8FAFC if is_sel else 0x94A3B8),
                )
            self._cb_map_dots.append((ent.id, dx, dy, r))

    def _wire_cartridge_browser_handlers(self, nb: Any) -> None:
        @nb.on_click("btn_voice_wasm_browse")
        def _on_open_synth_browser(ctx: Any) -> None:
            self.open_cartridge_browser("synth", ctx=ctx)

        @nb.on_click("btn_voice_wasm_rnd")
        def _on_voice_wasm_rnd(ctx: Any) -> None:
            v = self._active_voice()
            if v is None or not v.is_editable:
                return
            res = self.run_command(format_command("voice.random", v.id), ctx=ctx)
            if res.ok:
                cid_r = str(res.data.get("cartridge_id") or "")
                if cid_r:
                    self._audition_cartridge_id(cid_r, ctx=ctx)

        @nb.on_click("btn_new_random_voice")
        def _on_new_random_voice(ctx: Any) -> None:
            res = self.run_command(format_command("voice.random", create="true"), ctx=ctx)
            if res.ok and res.data.get("node"):
                nid_r = str(res.data["node"]["id"])
                self.run_command(format_command("view.focus", nid_r, open_editor=True), ctx=ctx, toast=False)
                cid_r = str(res.data.get("cartridge_id") or "")
                if cid_r:
                    self._audition_cartridge_id(cid_r, ctx=ctx)

        @nb.on_click("btn_cb_random")
        def _on_cb_random(ctx: Any) -> None:
            self._cb_pick_random(ctx=ctx)

        @nb.on_click("btn_fx_browse_wasm")
        def _on_open_fx_browser(ctx: Any) -> None:
            self.open_cartridge_browser("fx", target_fx_index=None, ctx=ctx)

        @nb.on_click("btn_cb_close")
        def _on_cb_close(ctx: Any) -> None:
            self._cb_close_browser()

        @nb.on_click("btn_cb_midi_play")
        def _on_cb_midi_play(ctx: Any) -> None:
            self._cb_toggle_midi_play(ctx=ctx)

        @nb.on_click("btn_cb_view_list")
        def _on_cb_list(ctx: Any) -> None:
            self._cb_view_mode = "list"

        @nb.on_click("btn_cb_view_map")
        def _on_cb_map(ctx: Any) -> None:
            self._cb_view_mode = "map"

        @nb.on_click("btn_cb_aud_src")
        def _on_cb_aud_src(ctx: Any) -> None:
            self._cb_audition_source = "phrase" if self._cb_audition_source == "note" else "note"
            self._cb_status = f"Audition source: {'Active Phrase' if self._cb_audition_source == 'phrase' else 'Quick Test Note'}"

        @nb.on_change("cb_search_in")
        def _on_cb_search(ctx: Any, ev: dict[str, Any]) -> None:
            self._cb_search = str(ev.get("value", ctx.value("cb_search_in")) or "")
            self._cb_scroll = 0
            if ev.get("submitted"):
                vis = self._cb_filtered_entries()
                sel = self._cb_selected_entry(vis)
                if sel is not None:
                    self._cb_apply_entry(sel, ctx=ctx)

        @nb.on_click("btn_cb_clear_q")
        def _on_cb_clear_q(ctx: Any) -> None:
            self._cb_search = ""
            self._cb_scroll = 0

        @nb.on_change("cb_origin_sel")
        def _on_cb_origin(ctx: Any) -> None:
            self._cb_origin = str(ctx.value("cb_origin_sel") or "all")
            self._cb_scroll = 0

        @nb.on_click("btn_cb_pill_all")
        def _on_cb_all(ctx: Any) -> None:
            self._cb_family = "all"
            self._cb_fav_only = False
            self._cb_recent_only = False
            self._cb_similar_to = ""
            self._cb_scroll = 0

        @nb.on_click("btn_cb_pill_fav")
        def _on_cb_fav_pill(ctx: Any) -> None:
            self._cb_fav_only = not self._cb_fav_only
            if self._cb_fav_only:
                self._cb_recent_only = False
            self._cb_scroll = 0

        @nb.on_click("btn_cb_pill_rec")
        def _on_cb_rec_pill(ctx: Any) -> None:
            self._cb_recent_only = not self._cb_recent_only
            if self._cb_recent_only:
                self._cb_fav_only = False
            self._cb_scroll = 0

        @nb.on_click("btn_cb_clear_sim")
        def _on_cb_clear_sim(ctx: Any) -> None:
            self._cb_similar_to = ""
            self._cb_scroll = 0

        # Family filter pills (using 1-arg closures per Trap T01!)
        for fam in tuple(dict.fromkeys((*SYNTH_FAMILIES, *FX_FAMILIES))):
            def _make_fam_cb(f_name: str):
                def _cb(ctx: Any) -> None:
                    self._cb_family = "all" if self._cb_family == f_name else f_name
                    self._cb_scroll = 0
                return _cb
            nb.on_click(f"btn_cb_fam_{fam}")(_make_fam_cb(fam))

        @nb.on_click("btn_cb_audition")
        def _on_cb_audition(ctx: Any) -> None:
            vis = self._cb_filtered_entries()
            sel = self._cb_selected_entry(vis)
            if sel is not None:
                self._cb_audition_entry(sel, ctx=ctx)

        @nb.on_click("btn_cb_similar")
        def _on_cb_similar(ctx: Any) -> None:
            vis = self._cb_filtered_entries()
            sel = self._cb_selected_entry(vis)
            if sel is not None:
                self._cb_similar_to = "" if self._cb_similar_to == sel.id else sel.id
                self._cb_scroll = 0

        @nb.on_click("btn_cb_index_fp")
        def _on_cb_index_fp(ctx: Any) -> None:
            vis = self._cb_filtered_entries()
            sel = self._cb_selected_entry(vis)
            if sel is not None:
                try:
                    eng, owned = self._cb_warm_wasm_engine()
                    try:
                        fp = index_cartridge_fingerprint(sel, library_store=self._cb_store(), wasm_engine=eng)
                    finally:
                        if owned:
                            eng.close()
                    self._cb_status = f"Indexed {sel.name}: B={int(fp.brightness*100)}% A={int(fp.attack*100)}%"
                except Exception as exc:
                    self._cb_status = f"Index failed: {exc}"

        @nb.on_click("btn_cb_apply")
        def _on_cb_apply(ctx: Any) -> None:
            vis = self._cb_filtered_entries()
            sel = self._cb_selected_entry(vis)
            if sel is not None:
                self._cb_apply_entry(sel, ctx=ctx)
