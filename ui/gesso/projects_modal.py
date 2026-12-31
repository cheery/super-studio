"""Project Switcher, New Project Dialog & 1-Click Export Modals (`SPEC-044` / `WRK-051`)."""
from __future__ import annotations

from engine.project_io import default_projects_root, load_ui_prefs, save_ui_prefs
from .shared import *  # noqa: F401,F403

_PROJ_VISIBLE_ROWS = 7
_IMP_VISIBLE_ROWS = 9
_IMP_KIND_TABS: tuple[tuple[str, str, int], ...] = (
    ("all", "All", 0x38BDF8),
    ("phrase", "♪ Phr", 0x10B981),
    ("voice", "◈ Voi", 0xA855F7),
    ("realization", "◎ Take", 0xF59E0B),
    ("fx_chain", "ƒ FX", 0x0EA5E9),
    ("curve", "∿ Crv", 0xEC4899),
)
_IMP_KIND_BADGE: dict[str, tuple[str, int]] = {
    "phrase": ("♪ PHR", 0x10B981),
    "voice": ("◈ VOI", 0xA855F7),
    "realization": ("◎ WAV", 0xF59E0B),
    "fx_chain": ("ƒ FX", 0x0EA5E9),
    "curve": ("∿ CRV", 0xEC4899),
    "text": ("¶ TXT", 0x94A3B8),
}


class GessoProjectsModalMixin:
    def _init_projects_modal_state(self) -> None:
        self.show_projects_modal: bool = False
        self.show_export_modal: bool = False
        self._proj_catalog: list[dict[str, Any]] = []
        self._proj_visible_paths: list[str] = []
        self._proj_search: str = ""
        self._proj_fav_only: bool = False
        self._proj_seed_mode: str = "all"  # "all" | "songs" | "seeds"
        self._proj_favorites: set[str] = {
            str(p) for p in (load_ui_prefs().get("favorite_projects") or []) if isinstance(p, str) and p.strip()
        }
        self._proj_scroll: int = 0
        self._proj_scroll_accum: float = 0.0
        self._proj_new_name: str = ""
        self._proj_new_bpm: str = "120"
        self._proj_new_key: str = "C major"
        self._proj_rename_buf: str = ""
        self._proj_modal_err: str = ""
        self._proj_import_src_path: str = ""
        self._proj_import_src_name: str = ""
        self._proj_import_src_meta: str = ""
        self._proj_import_assets: list[dict[str, Any]] = []
        self._proj_imp_visible_ids: list[str] = []
        self._proj_imp_kind: str = "all"
        self._proj_imp_search: str = ""
        self._proj_imp_scroll: int = 0
        self._proj_imp_status: str = ""
        self._proj_imp_playing_id: str = ""
        self._proj_imp_confirm_dup_id: str = ""
        self._proj_imp_preview_cache: dict[tuple[str, str], dict[str, Any]] = {}
        self._export_modal_status: str = ""
        self._export_modal_err: str = ""
        self._export_busy_label: str = ""
        self._export_busy_btn: str = ""
        self._export_modal_status_rect: tuple[float, float, float, float] | None = None
        self._force_async_export: bool = False
        self._export_track_id: str = ""
        self._export_mixer_id: str = ""
        self._export_filename_buf: str = ""
        self._export_filename_dirty: bool = False

    def _refresh_projects_catalog(self) -> None:
        try:
            self._proj_catalog = self.controller.list_available_projects()
        except Exception:
            self._proj_catalog = []

    def _guard_project_switch(self) -> None:
        if self.recorder.is_recording or self.recorder.is_exporting:
            raise RuntimeError("Stop or finish the active video recording before switching projects.")
        if self.render_busy:
            raise RuntimeError("Wait for the active background render to finish before switching projects.")
        if self.show_song_info:
            self._flush_song_info_drafts(toast=False)

    def _hook_project_switched(self, info: dict[str, Any] | None = None) -> None:
        """Reset live audio, caches, selections, and transient UI state after hot-swapping projects."""
        try:
            self.stop_playback()
        except Exception:
            self.is_playing = False
            self._play_loading = False

        # Clear all per-project audio/render/UI caches
        self._live_melody_sig = None
        self._live_track_sig = None
        self._warm_track_sig = None
        self._warm_score_sig = None
        self._warm_melody_sig = None
        self._live_realization_sig = None
        self._live_score_sig = None
        self._live_pcm_cache.clear()
        self._live_fx_cache.clear()
        self._wasm_preview_cache.clear()
        self._waveform_cache.clear()
        self._wasm_cart_cache = None
        self._wasm_cart_cache_ts = 0.0
        self._wasm_fx_cart_cache = None
        self._wasm_fx_cart_cache_ts = 0.0
        self._wasm_live_dirty_voice_id = None
        self._wasm_pending_kwargs.clear()
        self._fx_pending_edits.clear()
        self._anchor_cache_key = None
        self._hygiene_cache_ver = -1
        self._last_render_error = None
        self._last_export_summary = ""
        self._export_modal_status = ""
        self._export_modal_err = ""

        # Reset selections, scrolls, loops, and modals cleanly for the newly loaded project
        self.focal_node_id = None
        self.selection_by_kind.clear()
        self.selected_seed_node_id = None
        self.selected_note_indices.clear()
        self._tr_selected_clip_ids.clear()
        self._tr_selected_auto_ids.clear()
        self._tr_selected_lane_id = None
        self._tr_selected_marker_beat = None
        self._tr_loop_range = None
        self._tr_loop_enabled = False
        self._tr_loop_max_frames = 0
        self._pinned_track_id = None
        self._tr_derived_lane_ms.clear()
        self._tr_left_beat = 0.0
        self._tr_scroll_y = 0.0
        self.pr_left_beat = 0.0
        self.sc_left_beat = 0.0
        self.sc_scroll_y = 0.0
        self._outliner_scroll = 0
        self.selected_mixer_channel_id = None
        self._mixer_strip_scroll = 0
        self._fx_active_chain_id = None
        self._fx_rack_scroll = 0
        self._context_menu = None
        self.show_projects_modal = False
        self._proj_import_src_path = ""
        self._proj_import_assets = []
        self._proj_imp_status = ""
        self._proj_imp_playing_id = ""
        self._proj_imp_confirm_dup_id = ""
        self._proj_imp_preview_cache.clear()
        self.show_export_modal = False
        self.show_cartridge_browser = False
        self._cb_entries_cache.clear()
        self.show_song_info = False
        self.show_compose = False
        self.show_voice_designer = False
        self.show_help = False
        self.pr_mask_phrase_id = None
        self._val_edit_node_id = None
        self._voice_ref_node_id = None
        self._last_drum_framed_voice_id = None
        self.render_status = "Idle"
        self.status_message = "Loaded"
        self._ensure_selections()
        self._load_song_info_drafts()
        self._refresh_projects_catalog()

    def _toggle_project_favorite(self, proj_path: str) -> bool:
        key = str(Path(proj_path).expanduser().resolve())
        if key in self._proj_favorites:
            self._proj_favorites.remove(key)
            fav = False
        else:
            self._proj_favorites.add(key)
            fav = True
        save_ui_prefs({"favorite_projects": sorted(self._proj_favorites)})
        return fav

    def _filtered_projects(self) -> list[dict[str, Any]]:
        q = self._proj_search.strip().lower()
        out: list[dict[str, Any]] = []
        for p in self._proj_catalog:
            pkey = str(Path(str(p.get("path", ""))).expanduser().resolve()) if p.get("path") else ""
            is_fav = pkey in self._proj_favorites
            is_seed = bool(p.get("is_seed"))
            if self._proj_fav_only and not is_fav:
                continue
            if self._proj_seed_mode == "songs" and is_seed:
                continue
            if self._proj_seed_mode == "seeds" and not is_seed:
                continue
            if q and not (
                q in str(p.get("display_name", "")).lower()
                or q in str(p.get("dir_name", "")).lower()
                or q in str(p.get("key", "")).lower()
                or q in str(p.get("album", "")).lower()
            ):
                continue
            out.append({**p, "is_favorite": is_fav})
        # Keep current project first, then starred favorites pinned to the top, preserving recency within each group
        out.sort(key=lambda it: (0 if it.get("is_current") else 1, 0 if it.get("is_favorite") else 1))
        return out

    def _render_projects_modal(self, ctx: Any, vw: float, vh: float) -> None:
        nb = self.notebook
        sc = ctx.screen
        ov = self.gesso.ScreenCanvas()
        C = self.gesso.Color

        mw = min(656.0, vw - 48.0)
        mh = min(532.0, vh - 80.0)
        mx = max(24.0, (vw - mw) * 0.5)
        my = max(46.0, (vh - mh) * 0.44)

        sc.hit_region("projects_backdrop", 0.0, 0.0, vw, vh, capture_drag=False, layer=10)
        ov.rounded_rect(0.0, 0.0, vw, vh, fill=C(4, 8, 18, 165))
        ov.rounded_rect(
            mx, my, mw, mh, corner_radius=10.0,
            fill=C(11, 17, 32, 252), border_width=1.5, border_color=C.from_hex(0x38BDF8),
        )
        ov.text(
            mx + 14.0, my + 10.0,
            "◫  Projects — Quick Sketch, Rename or Switch",
            font_size=13.0, bold=True, color=C.from_hex(0x38BDF8),
        )
        nb.button(
            "btn_close_projects",
            "×",
            accent=C.from_hex(0x475569),
            rect=(mx + mw - 34.0, my + 7.0, 26.0, 24.0),
            layer=10,
        )
        ov.rounded_rect(mx + 10.0, my + 36.0, mw - 20.0, 1.0, fill=C.from_hex(0x1E293B))

        if self._proj_import_src_path:
            self._render_project_import_crate(ctx, ov, mx=mx, my=my, mw=mw, mh=mh)
            return

        # Active folder readout + inline 1-click Rename (`SPEC-058` / `WRK-065`)
        cur_lbl = self._trunc(f"Current: {self.controller.project_dir.name}", 210.0, 10.0, mono=True)
        ov.text(mx + 14.0, my + 48.0, cur_lbl, font_size=10.0, mono=True, bold=True, color=C.from_hex(0x7DD3FC))
        ren_in_x = mx + 228.0
        ren_in_w = max(140.0, mw - 322.0)
        nb.text_input(
            "proj_rename_in",
            "",
            value=self._proj_rename_buf,
            placeholder="New name for current project...",
            rect=(ren_in_x, my + 42.0, ren_in_w, 26.0),
            layer=10,
        )
        nb.button(
            "btn_proj_rename",
            "✎ Rename",
            accent=C.from_hex(0x0284C7),
            rect=(ren_in_x + ren_in_w + 6.0, my + 42.0, 74.0, 26.0),
            layer=10,
        )

        # Search filter + Clear + ★ Favorites + All/Songs/Seeds Filter + Refresh + Sketch (`SPEC-058` / `WRK-090`)
        has_q = bool(self._proj_search.strip())
        srch_w = mw - (334.0 if has_q else 308.0)
        nb.text_input(
            "proj_search_in",
            "",
            value=self._proj_search,
            placeholder="Filter by title, album, folder, or key...",
            rect=(mx + 14.0, my + 74.0, max(120.0, srch_w), 26.0),
            layer=10,
        )
        if has_q:
            nb.button(
                "btn_proj_search_clr",
                "×",
                accent=C.from_hex(0x475569),
                rect=(mx + mw - 314.0, my + 74.0, 22.0, 26.0),
                layer=10,
            )
        nb.button(
            "btn_proj_fav_only",
            "★",
            accent=C.from_hex(0xD97706 if self._proj_fav_only else 0x334155),
            rect=(mx + mw - 288.0, my + 74.0, 30.0, 26.0),
            layer=10,
        )
        _sm_lbl, _sm_acc = {
            "all": ("All", 0x334155),
            "songs": ("♪ Songs", 0x0284C7),
            "seeds": ("✦ Seeds", 0x0D9488),
        }.get(self._proj_seed_mode, ("All", 0x334155))
        nb.button(
            "btn_proj_seed_mode",
            _sm_lbl,
            accent=C.from_hex(_sm_acc),
            rect=(mx + mw - 252.0, my + 74.0, 66.0, 26.0),
            layer=10,
        )
        nb.button(
            "btn_proj_refresh",
            "↻ Refresh",
            accent=C.from_hex(0x334155),
            rect=(mx + mw - 180.0, my + 74.0, 76.0, 26.0),
            layer=10,
        )
        nb.button(
            "btn_proj_sketch",
            "✦ Sketch",
            accent=C.from_hex(0x0D9488),
            rect=(mx + mw - 98.0, my + 74.0, 84.0, 26.0),
            layer=10,
        )

        # Scrollable project list
        items = self._filtered_projects()
        list_y = my + 108.0
        row_h = 34.0
        vis_rows = min(_PROJ_VISIBLE_ROWS, max(3, int((mh - 248.0) // row_h)))
        list_h = vis_rows * row_h + 4.0
        max_scroll = max(0, len(items) - vis_rows)
        self._proj_scroll = max(0, min(self._proj_scroll, max_scroll))

        ov.rounded_rect(
            mx + 14.0, list_y, mw - 28.0, list_h, corner_radius=6.0,
            fill=C.from_hex(0x090F1E), border_width=1.0, border_color=C.from_hex(0x1E293B),
        )
        sc.hit_region("projects_list_scroll", mx + 14.0, list_y, mw - 28.0, list_h, capture_drag=False, capture_wheel=True, layer=10)

        self._proj_visible_paths = []
        if not items:
            empty_msg = f"No matching projects in {default_projects_root()}"
            ov.text(mx + 26.0, list_y + 14.0, self._trunc(empty_msg, mw - 56.0, 10.5, mono=True), font_size=10.5, mono=True, color=C.from_hex(0x64748B))
        else:
            ry = list_y + 3.0
            for slot_idx, it in enumerate(items[self._proj_scroll : self._proj_scroll + vis_rows]):
                is_cur = bool(it.get("is_current"))
                self._proj_visible_paths.append(str(it["path"]))
                row_fill = 0x132642 if is_cur else 0x0F172A
                row_bdr = 0x38BDF8 if is_cur else 0x1E293B
                ov.rounded_rect(
                    mx + 18.0, ry, mw - (42.0 if max_scroll > 0 else 36.0), row_h - 4.0, corner_radius=5.0,
                    fill=C.from_hex(row_fill), border_width=1.0, border_color=C.from_hex(row_bdr),
                )
                name_s = str(it.get("display_name") or it.get("dir_name") or "")
                folder_s = str(it.get("dir_name") or "")
                title_part = f"{name_s}  ({folder_s})" if name_s != folder_s else folder_s
                album_s = str(it.get("album") or "").strip()
                meta_part = f"{it.get('bpm', '120')} BPM · {it.get('key') or '—'} · {it.get('clip_count', 0)} clips"
                if album_s:
                    meta_part = f"{meta_part} · ◈ {album_s}"
                is_fav = bool(it.get("is_favorite"))
                is_seed = bool(it.get("is_seed"))
                txt_max_w = mw - (286.0 if is_seed else 230.0)
                ov.text(
                    mx + 26.0, ry + 3.0,
                    self._trunc(title_part, txt_max_w, 10.5, bold=True),
                    font_size=10.5, bold=True, color=C.from_hex(0xF8FAFC if is_cur else 0xE2E8F0),
                )
                ov.text(
                    mx + 26.0, ry + 17.0,
                    self._trunc(meta_part, txt_max_w, 9.0, mono=True),
                    font_size=9.0, mono=True, color=C.from_hex(0x7DD3FC if is_cur else 0x94A3B8),
                )
                if is_seed:
                    ov.rounded_rect(mx + mw - 242.0, ry + 6.0, 50.0, 18.0, corner_radius=4.0, fill=C.from_hex(0x0F766E))
                    ov.text(mx + mw - 237.0, ry + 9.5, "✦SEED", font_size=8.2, mono=True, bold=True, color=C.from_hex(0xCCFBF1))
                nb.button(
                    f"btn_proj_fav_{slot_idx}",
                    "★" if is_fav else "☆",
                    accent=C.from_hex(0xD97706 if is_fav else 0x1E293B),
                    rect=(mx + mw - 188.0, ry + 3.0, 26.0, 24.0),
                    layer=10,
                )
                if is_cur:
                    ov.rounded_rect(mx + mw - 158.0, ry + 5.0, 132.0, 20.0, corner_radius=4.0, fill=C.from_hex(0x0284C7))
                    ov.text(mx + mw - 116.0, ry + 9.0, "ACTIVE", font_size=9.0, mono=True, bold=True, color=C.from_hex(0xF8FAFC))
                else:
                    nb.button(
                        f"btn_proj_pull_{slot_idx}",
                        "↓ Pull",
                        accent=C.from_hex(0x7C3AED),
                        rect=(mx + mw - 158.0, ry + 3.0, 60.0, 24.0),
                        layer=10,
                    )
                    nb.button(
                        f"btn_proj_open_{slot_idx}",
                        "Open",
                        accent=C.from_hex(0x16A34A),
                        rect=(mx + mw - 94.0, ry + 3.0, 68.0, 24.0),
                        layer=10,
                    )
                ry += row_h

        if max_scroll > 0:
            self._draw_list_vscroll(
                ov, sc, "proj_vscroll",
                track_x=mx + mw - 21.5, track_y=list_y + 4.0, track_w=5.5, track_h=list_h - 8.0,
                hit_x=mx + mw - 25.0, hit_w=11.0,
                scroll_idx=self._proj_scroll, vis_count=vis_rows, total_count=len(items),
                max_scroll=max_scroll, layer=10, track_fill=0x1E293B,
            )

        # New Project Creator Footer
        new_y = list_y + list_h + 12.0
        ov.rounded_rect(mx + 14.0, new_y - 6.0, mw - 28.0, 1.0, fill=C.from_hex(0x1E293B))
        ov.text(
            mx + 14.0, new_y,
            f"✦  New Project (created in {default_projects_root().name}/)",
            font_size=10.5, bold=True, color=C.from_hex(0x4ADE80),
        )
        form_y = new_y + 20.0
        name_w = max(180.0, mw - 296.0)
        nb.text_input(
            "proj_new_name_in",
            "",
            value=self._proj_new_name,
            placeholder="Song name (e.g. Kesäinen Valssi)...",
            rect=(mx + 14.0, form_y, name_w, 28.0),
            layer=10,
        )
        bpm_x = mx + 20.0 + name_w
        nb.text_input(
            "proj_new_bpm_in",
            "",
            value=self._proj_new_bpm,
            placeholder="120",
            rect=(bpm_x, form_y, 56.0, 28.0),
            layer=10,
        )
        key_x = bpm_x + 62.0
        key_opts = [(k, lbl) for k, lbl in SCORE_KEY_OPTIONS if k]
        nb.dropdown(
            "proj_new_key_sel",
            "",
            key_opts,
            value=self._proj_new_key or "C major",
            rect=(key_x, form_y, 92.0, 28.0),
            layer=10,
        )
        nb.button(
            "btn_proj_create",
            "✦ Create",
            accent=C.from_hex(0x22C55E),
            rect=(key_x + 98.0, form_y, 102.0, 28.0),
            layer=10,
        )

        # Bottom status / error line
        status_y = my + mh - 24.0
        if self._proj_modal_err:
            ov.text(mx + 14.0, status_y, self._trunc(self._proj_modal_err, mw - 28.0, 9.5, mono=True), font_size=9.5, mono=True, color=C.from_hex(0xF87171))
        else:
            cnt_s = f"{len(items)} project(s) · Wheel to scroll · Hot-swap keeps GPU engines warm"
            ov.text(mx + 14.0, status_y, self._trunc(cnt_s, mw - 28.0, 9.5, mono=True), font_size=9.5, mono=True, color=C.from_hex(0x64748B))
        ctx.patch_overlay("modal_popover", ov.commands, z_layer=10)

    def _open_project_import_crate(self, proj_path: str) -> None:
        from engine.project_import import list_project_assets
        self._stop_import_crate_preview()
        try:
            info = list_project_assets(proj_path)
            self._proj_import_src_path = str(info["source_dir"])
            self._proj_import_src_name = f"{info['project_name']} ({info['project']})" if info["project_name"] != info["project"] else str(info["project"])
            _sb = str(info.get("bpm") or "").strip()
            _sk = str(info.get("key") or "").strip()
            self._proj_import_src_meta = " · ".join(x for x in (f"{_sb} BPM" if _sb else "", _sk) if x)
            self._proj_import_assets = list(info["assets"])
            self._proj_imp_kind = "all"
            self._proj_imp_search = ""
            self._proj_imp_scroll = 0
            self._proj_imp_status = ""
            self._proj_imp_confirm_dup_id = ""
            self._proj_modal_err = ""
        except Exception as exc:
            self._proj_modal_err = f"Cannot inspect project: {exc}"

    def _imported_source_node_counts(self, src_project_slug: str) -> dict[str, int]:
        """Return `{source_node_id: count}` of assets from `src_project_slug` already in active graph."""
        counts: dict[str, int] = {}
        if not src_project_slug:
            return counts
        for n in self.controller.graph.nodes():
            im = n.metadata.get("imported_from") if isinstance(n.metadata, dict) else None
            if isinstance(im, dict) and str(im.get("project") or "") == src_project_slug:
                sid = str(im.get("node_id") or "").strip()
                if sid:
                    counts[sid] = counts.get(sid, 0) + 1
        return counts

    def _stop_import_crate_preview(self) -> None:
        was_playing = bool(self._proj_imp_playing_id)
        self._proj_imp_playing_id = ""
        if was_playing and self.is_playing:
            try:
                self.stop_playback()
            except Exception:
                self.is_playing = False

    def _toggle_import_crate_preview(self, node_id: str) -> bool:
        """Play or stop a read-only audition preview of an asset inside the Cross-Project Crate (`SPEC-083`)."""
        from engine.project_import import render_import_asset_preview

        if self._proj_imp_playing_id == node_id and self.is_playing:
            self._stop_import_crate_preview()
            self._proj_imp_status = "■ Preview stopped"
            return False
        if not self._proj_import_src_path:
            return False
        self._proj_modal_err = ""
        sr = int(self.audio.sample_rate) if self.audio is not None else 48000
        ckey = (self._proj_import_src_path, node_id)
        res = self._proj_imp_preview_cache.get(ckey)
        if res is None:
            try:
                wasm_eng = self.controller.runner._engines.get("wasm_synth")
                res = render_import_asset_preview(
                    self._proj_import_src_path,
                    node_id,
                    sample_rate=sr,
                    max_sec=10.0,
                    wasm_engine=wasm_eng,
                )
            except Exception as exc:
                self._proj_modal_err = f"Preview failed: {exc}"
                return False
            if len(self._proj_imp_preview_cache) >= 12:
                self._proj_imp_preview_cache.pop(next(iter(self._proj_imp_preview_cache)))
            self._proj_imp_preview_cache[ckey] = res

        pcm = res["audio"]
        if self.audio is not None and pcm is not None and len(pcm) > 0:
            self._warm_track_sig = None
            self._warm_score_sig = None
            self._warm_melody_sig = None
            pub_len = self._publish_preview_audio(pcm, fallback_key="crate_preview", trim_db=-3.0, start_frame=0)
            self.audio.set_transport_gates(mix_enabled=True, notes_enabled=False)
            self.audio.set_loop(0, max(1, pub_len))
            self.audio.seek(0)
            self.audio.advancing = True
            self.audio.playing = True
        self.play_mode = "realization"
        self.is_playing = True
        self._proj_imp_playing_id = node_id
        self._proj_imp_status = f"▶ Playing: {res['label']}"
        self._sync_shell_policy()
        return True

    def _filtered_import_assets(self) -> list[dict[str, Any]]:
        q = self._proj_imp_search.strip().lower()
        kf = self._proj_imp_kind
        out: list[dict[str, Any]] = []
        for it in self._proj_import_assets:
            if kf != "all" and it.get("kind") != kf:
                continue
            if q and not (q in str(it.get("name", "")).lower() or q in str(it.get("summary", "")).lower() or q in str(it.get("id", "")).lower()):
                continue
            out.append(it)
        return out

    def _render_project_import_crate(self, ctx: Any, ov: Any, *, mx: float, my: float, mw: float, mh: float) -> None:
        """Render the Cross-Project Asset Crate inside the `Projects` modal (`SPEC-083` / `WRK-090`)."""
        nb = self.notebook
        sc = ctx.screen
        C = self.gesso.Color

        nb.button("btn_proj_imp_back", "← Projects", accent=C.from_hex(0x334155), rect=(mx + 14.0, my + 43.0, 86.0, 26.0), layer=10)
        _hdr_meta = f"  ({self._proj_import_src_meta})" if self._proj_import_src_meta else ""
        ov.text(
            mx + 108.0, my + 48.0,
            self._trunc(f"↓ Pull into {self.controller.project_dir.name}  ←  {self._proj_import_src_name}{_hdr_meta}", mw - 126.0, 10.4, bold=True),
            font_size=10.4, bold=True, color=C.from_hex(0xDDD6FE),
        )

        # Kind filter tabs + search
        ty = my + 76.0
        tx = mx + 14.0
        for tk, tlbl, tcol in _IMP_KIND_TABS:
            tw = 54.0 if tk != "all" else 42.0
            is_act = self._proj_imp_kind == tk
            nb.button(f"btn_proj_imp_kind_{tk}", tlbl, accent=C.from_hex(tcol if is_act else 0x1E293B), rect=(tx, ty, tw, 24.0), layer=10)
            tx += tw + 4.0
        srch_w = max(110.0, (mx + mw - 14.0) - tx - 4.0)
        nb.text_input(
            "proj_imp_search_in", "",
            value=self._proj_imp_search,
            placeholder="Filter assets...",
            rect=(tx + 4.0, ty, srch_w, 24.0),
            layer=10,
        )

        # Scrollable asset list
        items = self._filtered_import_assets()
        list_y = ty + 32.0
        row_h = 36.0
        vis_rows = min(_IMP_VISIBLE_ROWS, max(4, int((mh - 146.0) // row_h)))
        list_h = vis_rows * row_h + 6.0
        max_sc = max(0, len(items) - vis_rows)
        self._proj_imp_scroll = max(0, min(self._proj_imp_scroll, max_sc))

        ov.rounded_rect(
            mx + 14.0, list_y, mw - 28.0, list_h, corner_radius=6.0,
            fill=C.from_hex(0x090F1E), border_width=1.0, border_color=C.from_hex(0x1E293B),
        )
        sc.hit_region("projects_list_scroll", mx + 14.0, list_y, mw - 28.0, list_h, capture_drag=False, capture_wheel=True, layer=10)

        self._proj_imp_visible_ids = []
        if self._proj_imp_playing_id and not self.is_playing:
            self._proj_imp_playing_id = ""
        src_slug = Path(self._proj_import_src_path).name if self._proj_import_src_path else ""
        pulled_counts = self._imported_source_node_counts(src_slug)
        pulled_in_view = sum(1 for it in items if pulled_counts.get(str(it["id"]), 0) > 0)
        if not items:
            ov.text(mx + 26.0, list_y + 16.0, "No matching importable assets in this project.", font_size=10.5, mono=True, color=C.from_hex(0x64748B))
        else:
            from engine.project_import import AUDIBLE_IMPORT_KINDS

            ry = list_y + 3.0
            for slot_i, it in enumerate(items[self._proj_imp_scroll : self._proj_imp_scroll + vis_rows]):
                nid = str(it["id"])
                self._proj_imp_visible_ids.append(nid)
                can_play = str(it.get("kind") or "") in AUDIBLE_IMPORT_KINDS
                is_playing_row = can_play and self._proj_imp_playing_id == nid and self.is_playing
                pulled_n = pulled_counts.get(nid, 0)
                is_confirm_dup = pulled_n > 0 and self._proj_imp_confirm_dup_id == nid
                row_fill = 0x12263A if is_playing_row else (0x0D1E21 if pulled_n > 0 else 0x0F172A)
                row_bdr = 0x38BDF8 if is_playing_row else (0x0F766E if pulled_n > 0 else 0x1E293B)
                ov.rounded_rect(
                    mx + 18.0, ry, mw - (42.0 if max_sc > 0 else 36.0), row_h - 4.0, corner_radius=5.0,
                    fill=C.from_hex(row_fill),
                    border_width=1.2 if (is_playing_row or pulled_n > 0) else 0.9,
                    border_color=C.from_hex(row_bdr),
                )
                blbl, bcol = _IMP_KIND_BADGE.get(str(it["kind"]), (str(it["kind"]).upper()[:5], 0x94A3B8))
                ov.rounded_rect(mx + 24.0, ry + 6.0, 50.0, 19.0, corner_radius=3.5, fill=C.from_hex(0x162238), border_width=0.8, border_color=C.from_hex(bcol))
                ov.text(mx + 29.0, ry + 10.0, blbl, font_size=8.2, mono=True, bold=True, color=C.from_hex(bcol))
                txt_w = mw - (218.0 if can_play else 186.0)
                name_prefix = "✓ " if pulled_n > 0 else ""
                ov.text(
                    mx + 82.0, ry + 4.0,
                    self._trunc(f"{name_prefix}{it['name']}", txt_w, 10.4, bold=True),
                    font_size=10.4, bold=True,
                    color=C.from_hex(0xF8FAFC if is_playing_row else (0x99F6E4 if pulled_n > 0 else 0xF1F5F9)),
                )
                ov.text(
                    mx + 82.0, ry + 18.0,
                    self._trunc(f"{it['summary']}  ·  {nid}", txt_w, 8.8, mono=True),
                    font_size=8.8, mono=True, color=C.from_hex(0x7DD3FC if is_playing_row else 0x94A3B8),
                )
                if can_play:
                    nb.button(
                        f"btn_proj_imp_play_{slot_i}",
                        "■" if is_playing_row else "▶",
                        accent=C.from_hex(0xF59E0B if is_playing_row else 0x0284C7),
                        rect=(mx + mw - 126.0, ry + 4.0, 28.0, 24.0),
                        layer=10,
                    )
                if is_confirm_dup:
                    p_lbl, p_acc = "+ Again?", 0xD97706
                elif pulled_n > 0:
                    p_lbl = f"✓ ×{pulled_n}" if pulled_n > 1 else "✓ Pulled"
                    p_acc = 0x334155
                else:
                    p_lbl, p_acc = "+ Pull", 0x10B981
                nb.button(
                    f"btn_proj_imp_pull_{slot_i}",
                    p_lbl,
                    accent=C.from_hex(p_acc),
                    rect=(mx + mw - 94.0, ry + 4.0, 68.0, 24.0),
                    layer=10,
                )
                ry += row_h

        if max_sc > 0:
            self._draw_list_vscroll(
                ov, sc, "proj_vscroll",
                track_x=mx + mw - 21.5, track_y=list_y + 4.0, track_w=5.5, track_h=list_h - 8.0,
                hit_x=mx + mw - 25.0, hit_w=11.0,
                scroll_idx=self._proj_imp_scroll, vis_count=vis_rows, total_count=len(items),
                max_scroll=max_sc, layer=10, track_fill=0x1E293B,
            )

        # Footer status line
        status_y = my + mh - 24.0
        if self._proj_modal_err:
            ov.text(mx + 14.0, status_y, self._trunc(self._proj_modal_err, mw - 28.0, 9.5, mono=True), font_size=9.5, mono=True, color=C.from_hex(0xF87171))
        elif self._proj_imp_status:
            ov.text(mx + 14.0, status_y, self._trunc(self._proj_imp_status, mw - 28.0, 9.6, mono=True, bold=True), font_size=9.6, mono=True, bold=True, color=C.from_hex(0x34D399))
        else:
            in_part = f" ({pulled_in_view} already in project)" if pulled_in_view else ""
            cnt_s = f"{len(items)} asset(s){in_part} · ▶ Preview · Copies files & stamps ↖ origin · 1-step Undo"
            ov.text(mx + 14.0, status_y, self._trunc(cnt_s, mw - 28.0, 9.4, mono=True), font_size=9.4, mono=True, color=C.from_hex(0x64748B))
        ctx.patch_overlay("modal_popover", ov.commands, z_layer=10)

    def _sync_export_modal_selection(self, *, reset_name: bool = False) -> tuple[Node | None, Node | None, str]:
        """Ensure Export Modal Track/Mixer/Filename selections stay valid against the live graph."""
        from core.export_targets import resolve_default_export_stem, slugify_export_name

        g = self.controller.graph
        tracks = g.nodes(kind="track")
        boards = self._mix_boards()
        if not self._export_track_id or self._export_track_id not in g or g.get(self._export_track_id).kind != "track":
            tr0 = self._active_track() or (tracks[0] if tracks else None)
            self._export_track_id = tr0.id if tr0 is not None else ""
        if not self._export_mixer_id or self._export_mixer_id not in g or g.get(self._export_mixer_id).kind != "mix_board":
            bd0 = self._active_mix_board() or (boards[0] if boards else None)
            self._export_mixer_id = bd0.id if bd0 is not None else ""
        tr = g.get(self._export_track_id) if (self._export_track_id and self._export_track_id in g) else None
        bd = g.get(self._export_mixer_id) if (self._export_mixer_id and self._export_mixer_id in g) else None
        proj_slug = slugify_export_name(self._get_song_title() or self.controller.project_dir.name)
        auto_stem = resolve_default_export_stem(
            g, proj_slug, track_id=tr.id if tr else None, mixer_id=bd.id if bd else None
        )
        if reset_name or not self._export_filename_dirty or not self._export_filename_buf.strip():
            self._export_filename_buf = auto_stem
            self._export_filename_dirty = False
        return tr, bd, auto_stem

    def _render_export_modal(self, ctx: Any, vw: float, vh: float) -> None:
        from core.export_targets import discover_project_export_variants, load_pinned_export_targets, slugify_export_name

        nb = self.notebook
        sc = ctx.screen
        ov = self.gesso.ScreenCanvas()
        C = self.gesso.Color
        g = self.controller.graph

        mw = min(612.0, vw - 48.0)
        mh = min(496.0, vh - 68.0)
        mx = max(24.0, (vw - mw) * 0.5)
        my = max(36.0, (vh - mh) * 0.44)

        sc.hit_region("export_backdrop", 0.0, 0.0, vw, vh, capture_drag=False, layer=10)
        ov.rounded_rect(0.0, 0.0, vw, vh, fill=C(4, 8, 18, 165))
        ov.rounded_rect(
            mx, my, mw, mh, corner_radius=10.0,
            fill=C(11, 17, 32, 252), border_width=1.5, border_color=C.from_hex(0x22C55E),
        )
        ov.text(
            mx + 14.0, my + 10.0,
            "⬇  Export Project · Multi-Version",
            font_size=13.0, bold=True, color=C.from_hex(0x4ADE80),
        )
        nb.button(
            "btn_close_export",
            "×",
            accent=C.from_hex(0x475569),
            rect=(mx + mw - 34.0, my + 7.0, 26.0, 24.0),
            layer=10,
        )
        ov.rounded_rect(mx + 10.0, my + 36.0, mw - 20.0, 1.0, fill=C.from_hex(0x1E293B))

        tr, bd, _auto_stem = self._sync_export_modal_selection()
        title = self._get_song_title() or self.controller.project_dir.name
        proj_slug = slugify_export_name(title or self.controller.project_dir.name)
        info_1 = f"Project: {title}  ({self.controller.project_dir.name}/exports/ · {self._get_bpm():.0f} BPM)"
        ov.text(mx + 16.0, my + 44.0, self._trunc(info_1, mw - 32.0, 10.2, bold=True), font_size=10.2, bold=True, color=C.from_hex(0xF8FAFC))

        # Row 1: Track + Mixer variant selectors (`SPEC-076`)
        sel_y = my + 66.0
        sel_w = (mw - 42.0) * 0.5
        tr_opts = [(t.id, _display_name(t)[:26]) for t in g.nodes(kind="track")] or [("", "— No Track —")]
        bd_opts = [(b.id, _display_name(b)[:26]) for b in self._mix_boards()] or [("", "— No Mixer —")]
        nb.dropdown("exp_track_sel", "Track", tr_opts, value=(tr.id if tr else ""), rect=(mx + 16.0, sel_y, sel_w, 26.0), layer=10)
        nb.dropdown("exp_mixer_sel", "Mixer", bd_opts, value=(bd.id if bd else ""), rect=(mx + 26.0 + sel_w, sel_y, sel_w, 26.0), layer=10)

        # Row 2: Output filename stem + Pin Variant button
        fn_y = sel_y + 32.0
        ov.text(mx + 16.0, fn_y + 6.0, "File:", font_size=10.0, bold=True, color=C.from_hex(0x94A3B8))
        pin_w = 96.0
        in_x = mx + 52.0
        in_w = mw - 52.0 - pin_w - 24.0
        nb.text_input(
            "exp_filename_in",
            "",
            value=self._export_filename_buf,
            placeholder="export_filename",
            rect=(in_x, fn_y, in_w, 26.0),
            layer=10,
        )
        nb.button("btn_exp_pin_target", "+ Pin Variant", accent=C.from_hex(0x0F766E), rect=(in_x + in_w + 8.0, fn_y, pin_w, 26.0), layer=10)

        # Row 3: Multi-version Variants & Batch Export bar (`SPEC-076`)
        var_y = fn_y + 34.0
        variants = discover_project_export_variants(g, proj_slug)
        pinned = load_pinned_export_targets(g)
        n_var = len(variants)
        busy_btn = self._export_busy_btn
        busy_lbl = self._export_busy_label

        ov.rounded_rect(
            mx + 16.0, var_y, mw - 32.0, 56.0, corner_radius=7.0,
            fill=C.from_hex(0x0A1426), border_width=1.0, border_color=C.from_hex(0x1E3A5F),
        )
        v_mode_tag = "Pinned" if pinned else "Auto"
        v_names = ", ".join(v.stem for v in variants[:4]) + (f" +{n_var - 4}" if n_var > 4 else "")
        v_hdr = f"{n_var} Version(s) [{v_mode_tag}]: {v_names}"
        ov.text(mx + 24.0, var_y + 6.0, self._trunc(v_hdr, mw - 48.0, 9.4, mono=True), font_size=9.4, mono=True, color=C.from_hex(0x7DD3FC))

        clr_w = 88.0 if pinned else 0.0
        gap_b = 8.0
        batch_w = (mw - 48.0 - (clr_w + gap_b if pinned else 0.0) - gap_b) * 0.5
        bx_all = mx + 24.0
        by_all = var_y + 24.0
        for b_id, b_txt, b_col, b_x in (
            ("btn_exp_all_wav", f"⬇ Export All ({n_var} WAV)", 0x15803D, bx_all),
            ("btn_exp_all_mp3", f"⬇ Export All ({n_var} MP3)", 0x0369A1, bx_all + batch_w + gap_b),
        ):
            is_b = bool(busy_lbl and busy_btn == b_id)
            nb.button(
                b_id,
                "↻ Exporting All..." if is_b else b_txt,
                accent=C.from_hex(0xF59E0B if is_b else (0x334155 if busy_lbl else b_col)),
                rect=(b_x, by_all, batch_w, 25.0),
                layer=10,
            )
        if pinned:
            nb.button(
                "btn_exp_clear_pins",
                "× Clear Pins",
                accent=C.from_hex(0x475569),
                rect=(bx_all + 2.0 * batch_w + 2.0 * gap_b, by_all, clr_w, 25.0),
                layer=10,
            )

        # 2×2 clean single-export action cards
        col_w = (mw - 42.0) * 0.5
        col_l = mx + 16.0
        col_r = col_l + col_w + 10.0
        row1_y = var_y + 64.0
        row2_y = row1_y + 72.0

        cards = [
            ("btn_exp_wav", "⬇  Master WAV (48 kHz)", "Lossless 48 kHz stereo bounce of selected version", 0x16A34A, col_l, row1_y),
            ("btn_exp_mp3", "⬇  MP3 320 kbps", "High-quality stereo MP3 of selected version", 0x0284C7, col_r, row1_y),
            ("btn_exp_stems", "⬇  Stems Folder (WAV)", "Sample-aligned per-channel FX stems", 0x7C3AED, col_l, row2_y),
            ("btn_exp_zip", "⊞  Portable .zip Bundle", "Self-contained DAG + audio + WASM", 0xD97706, col_r, row2_y),
        ]
        for bid, blbl, bdesc, bcol, bx, by in cards:
            is_this_busy = bool(busy_lbl and busy_btn == bid)
            ov.rounded_rect(
                bx, by, col_w, 64.0, corner_radius=7.0,
                fill=C.from_hex(0x1E1535 if is_this_busy else 0x0F172A),
                border_width=1.2 if is_this_busy else 1.0,
                border_color=C.from_hex(0xA855F7 if is_this_busy else 0x1E293B),
            )
            btn_txt = "↻ Processing..." if is_this_busy else blbl
            btn_acc = 0xF59E0B if is_this_busy else (0x334155 if busy_lbl else bcol)
            nb.button(bid, btn_txt, accent=C.from_hex(btn_acc), rect=(bx + 8.0, by + 8.0, col_w - 16.0, 28.0), layer=10)
            ov.text(bx + 10.0, by + 42.0, self._trunc(bdesc, col_w - 20.0, 9.0), font_size=9.0, color=C.from_hex(0x94A3B8))

        # Slim Score / Phrase Interchange row (MIDI / MusicXML / Sheet PDF) (`WRK-055`)
        not_y = row2_y + 70.0
        not_w = (mw - 48.0) / 3.0
        for _nbid, _nlbl, _nacc, _nx in (
            ("btn_exp_midi", "⬇ MIDI (.mid)", 0x0F766E, mx + 16.0),
            ("btn_exp_musicxml", "⬇ MusicXML", 0x1D4ED8, mx + 24.0 + not_w),
            ("btn_exp_pdf", "⬇ Sheet PDF", 0x6D28D9, mx + 32.0 + not_w * 2.0),
        ):
            _is_nb = bool(busy_lbl and busy_btn == _nbid)
            nb.button(
                _nbid,
                "↻ Busy..." if _is_nb else _nlbl,
                accent=C.from_hex(0xF59E0B if _is_nb else (0x334155 if busy_lbl else _nacc)),
                rect=(_nx, not_y, not_w, 26.0),
                layer=10,
            )

        # Status / result / live-processing banner at bottom (`BUG-086`)
        stat_y = not_y + 34.0
        self._export_modal_status_rect = (mx + 16.0, stat_y, mw - 32.0, 44.0)
        ov.rounded_rect(
            mx + 16.0, stat_y, mw - 32.0, 44.0, corner_radius=6.0,
            fill=C.from_hex(0x1E1535 if busy_lbl else 0x090F1E),
            border_width=1.2 if busy_lbl else 1.0,
            border_color=C.from_hex(
                0xA855F7 if busy_lbl else (0xEF4444 if self._export_modal_err else (0x22C55E if self._export_modal_status else 0x1E293B))
            ),
        )
        if not busy_lbl:
            if self._export_modal_err:
                ov.text(mx + 24.0, stat_y + 14.0, self._trunc(self._export_modal_err, mw - 48.0, 9.8, mono=True), font_size=9.8, mono=True, color=C.from_hex(0xF87171))
            elif self._export_modal_status:
                ov.text(mx + 24.0, stat_y + 14.0, self._trunc(self._export_modal_status, mw - 48.0, 9.8, mono=True), font_size=9.8, mono=True, color=C.from_hex(0x4ADE80))
            else:
                ov.text(mx + 24.0, stat_y + 14.0, self._trunc(f"Ready: exports/{self._export_filename_buf or 'master'}.wav  (or Export All)", mw - 48.0, 9.6, mono=True), font_size=9.6, mono=True, color=C.from_hex(0x64748B))

        nb.button(
            "btn_export_done",
            "Done",
            accent=C.from_hex(0x475569),
            rect=(mx + mw - 88.0, my + mh - 36.0, 72.0, 26.0),
            layer=10,
        )
        ctx.patch_overlay("modal_popover", ov.commands, z_layer=10)
        if busy_lbl:
            ctx.patch_overlay("live_export_modal", self._build_export_modal_progress_overlay().commands, z_layer=11)
        else:
            ctx.patch_overlay("live_export_modal", [], z_layer=11)

    def _build_export_modal_progress_overlay(self, now: float | None = None) -> Any:
        """Animated processing bar drawn inside the open Export Modal (`BUG-086`, `z_layer=11`)."""
        ov = self.gesso.ScreenCanvas()
        if not (self.show_export_modal and self._export_busy_label and self._export_modal_status_rect):
            return ov
        C = self.gesso.Color
        sx, sy, sw, sh = self._export_modal_status_rect
        t = time.monotonic() if now is None else float(now)
        elapsed = max(0.0, t - self._render_started_at)
        phase = (elapsed * 0.6) % 1.0
        msg = self._trunc(f"Processing {self._export_busy_label}... {elapsed:.1f}s", sw - 20.0, 10.0, mono=True)
        ov.text(sx + 10.0, sy + 9.0, msg, font_size=10.0, mono=True, bold=True, color=C.from_hex(0xE9D5FF))
        track_x = sx + 10.0
        track_w = max(80.0, sw - 20.0)
        track_y = sy + sh - 12.0
        ov.rounded_rect(track_x, track_y, track_w, 5.0, corner_radius=2.5, fill=C.from_hex(0x0F172A))
        bar_w = max(56.0, track_w * 0.30)
        bar_x = track_x + (track_w - bar_w) * (0.5 - 0.5 * math.cos(phase * 2.0 * math.pi))
        ov.rounded_rect(bar_x, track_y, bar_w, 5.0, corner_radius=2.5, fill=C.from_hex(0x38BDF8))
        return ov

    def _run_bounce_or_export_job(
        self,
        cmd: str,
        *,
        label: str,
        btn_id: str,
        ctx: Any,
        is_modal: bool = False,
        tag: str = "EXPORT",
    ) -> None:
        """Run Bounce/Export off the UI thread with live processing feedback in desktop mode (`BUG-086`)."""
        if self.render_busy:
            msg = f"Already processing ({self._render_job_desc or 'render'}) — wait for it to finish."
            if is_modal:
                self._export_modal_err = msg
            if ctx is not None:
                ctx.toast(msg)
            return
        use_async = bool(self._force_async_export or self._meter_thread is not None)
        if not use_async:
            if is_modal:
                self._export_modal_err = ""
            res = self.run_command(cmd, ctx=ctx)
            if res.ok:
                self._last_export_summary = res.summary
                if is_modal:
                    self._export_modal_status = res.summary
            elif is_modal:
                self._export_modal_err = res.error or res.summary
            return

        with self._q_lock:
            self._render_busy_override = True
            self._q_idle_ev.clear()
        self._export_busy_label = label
        self._export_busy_btn = btn_id
        self._render_started_at = time.monotonic()
        self._render_job_desc = f"{tag}:{label}"
        self.render_status = f"Processing {label}..."
        self.status_message = f"Processing {label}..."
        if is_modal:
            self._export_modal_err = ""
            self._export_modal_status = f"Processing {label}..."
        self._sync_shell_policy()
        if ctx is not None:
            ctx.patch_overlay("live_render", self._build_render_overlay().commands, z_layer=5)
            if is_modal and self.show_export_modal:
                ctx.patch_overlay("live_export_modal", self._build_export_modal_progress_overlay().commands, z_layer=11)
        self._render_queue.put({
            "kind": "export_job",
            "cmd": cmd,
            "label": label,
            "is_modal": is_modal,
        })

    def _execute_export_job(self, job: dict[str, Any]) -> None:
        """Execute a queued Bounce/Export command on the background worker and push UI updates (`BUG-086`)."""
        cmd = str(job.get("cmd") or "")
        label = str(job.get("label") or "Export")
        is_modal = bool(job.get("is_modal", False))
        try:
            self.notebook.push_overlay("live_render", self._build_render_overlay().commands, z_layer=5)
            if self.show_export_modal:
                self.notebook.push_overlay("live_export_modal", self._build_export_modal_progress_overlay().commands, z_layer=11)
            res = self.run_command(cmd, ctx=None, toast=False, from_worker=True)
            if res.ok:
                self._last_export_summary = res.summary
                if is_modal:
                    self._export_modal_status = res.summary
                    self._export_modal_err = ""
                self.render_status = "Ready"
                self.notebook.push_toast(res.summary)
            else:
                err = res.error or res.summary or f"{label} failed"
                if is_modal:
                    self._export_modal_err = err
                    self._export_modal_status = ""
                self.render_status = f"Error: {str(err)[:48]}"
                self.notebook.push_toast(f"Error: {err}")
        except Exception as exc:
            err = f"{label} failed: {exc}"
            if is_modal:
                self._export_modal_err = err
                self._export_modal_status = ""
            self.render_status = f"Error: {str(exc)[:48]}"
            self.notebook.push_toast(err)
        finally:
            self._export_busy_label = ""
            self._export_busy_btn = ""
            with self._q_lock:
                self._render_busy_override = False
                still_busy = self._rendering_node_id is not None or bool(self._queued_node_ids)
                if not still_busy:
                    self._q_idle_ev.set()
            self._sync_shell_policy()
            self.notebook.push_overlay("live_export_modal", [], z_layer=11)
            if not still_busy:
                self.notebook.push_overlay("live_render", [], z_layer=5)
            else:
                self.notebook.push_overlay("live_render", self._build_render_overlay().commands, z_layer=5)
            self._push_notebook_update()

    def _wire_projects_modal_handlers(self, nb: Any) -> None:
        @nb.on_click("btn_open_projects")
        def _on_open_projects(_ctx: Any) -> None:
            self._context_menu = None
            self.show_compose = False
            self.show_voice_designer = False
            self.show_song_info = False
            self.show_help = False
            self.show_export_modal = False
            self.show_projects_modal = not self.show_projects_modal
            if self.show_projects_modal:
                self._proj_modal_err = ""
                t_n = self.controller.graph.get_tag_node("project.title")
                self._proj_rename_buf = (
                    t_n.as_text().strip()
                    if (t_n is not None and t_n.kind == "text" and t_n.as_text().strip())
                    else self.controller.project_dir.name
                )
                self._refresh_projects_catalog()

        @nb.on_click("btn_close_projects")
        def _on_close_projects(_ctx: Any) -> None:
            self._stop_import_crate_preview()
            self.show_projects_modal = False
            self._proj_import_src_path = ""
            self._proj_import_assets = []
            self._proj_imp_status = ""

        @nb.on_click("btn_proj_refresh")
        def _on_proj_refresh(_ctx: Any) -> None:
            self._proj_modal_err = ""
            self._refresh_projects_catalog()

        @nb.on_change("proj_search_in")
        def _on_proj_search(_ctx: Any, ev: dict[str, Any]) -> None:
            self._proj_search = str(ev.get("value", ""))
            self._proj_scroll = 0

        @nb.on_click("btn_proj_search_clr")
        def _on_proj_search_clr(_ctx: Any) -> None:
            self._proj_search = ""
            self._proj_scroll = 0

        @nb.on_click("btn_proj_fav_only")
        def _on_proj_fav_only(_ctx: Any) -> None:
            self._proj_fav_only = not self._proj_fav_only
            self._proj_scroll = 0

        @nb.on_click("btn_proj_seed_mode")
        def _on_proj_seed_mode(_ctx: Any) -> None:
            _nxt = {"all": "songs", "songs": "seeds", "seeds": "all"}
            self._proj_seed_mode = _nxt.get(self._proj_seed_mode, "all")
            self._proj_scroll = 0

        @nb.on_change("proj_new_name_in")
        def _on_proj_new_name(ctx: Any, ev: dict[str, Any]) -> None:
            self._proj_new_name = str(ev.get("value", ""))
            if ev.get("submitted") and self._proj_new_name.strip():
                _do_create_project(ctx)

        @nb.on_change("proj_new_bpm_in")
        def _on_proj_new_bpm(_ctx: Any, ev: dict[str, Any]) -> None:
            self._proj_new_bpm = str(ev.get("value", ""))

        @nb.on_change("proj_new_key_sel")
        def _on_proj_new_key(ctx: Any) -> None:
            self._proj_new_key = str(ctx.value("proj_new_key_sel"))

        def _do_create_project(ctx: Any) -> None:
            name = self._proj_new_name.strip()
            if not name:
                self._proj_modal_err = "Enter a name for the new project."
                return
            self._proj_modal_err = ""
            bpm_s = self._proj_new_bpm.strip() or "120"
            key_s = self._proj_new_key.strip() or "C major"
            res = self.run_command(
                format_command("project.new", name, bpm=bpm_s, key=key_s),
                ctx=ctx,
            )
            if res.ok:
                self._proj_new_name = ""
                self._proj_modal_err = ""
                self.show_projects_modal = False
            else:
                self._proj_modal_err = res.error or res.summary

        @nb.on_click("btn_proj_create")
        def _on_proj_create(ctx: Any) -> None:
            _do_create_project(ctx)

        @nb.on_click("btn_proj_sketch")
        def _on_proj_sketch(ctx: Any) -> None:
            self._proj_modal_err = ""
            bpm_s = self._proj_new_bpm.strip() or "120"
            key_s = self._proj_new_key.strip() or "C major"
            res = self.run_command(
                format_command("project.sketch", bpm=bpm_s, key=key_s),
                ctx=ctx,
            )
            if res.ok:
                self.show_projects_modal = False
            else:
                self._proj_modal_err = res.error or res.summary

        def _do_rename_project(ctx: Any) -> None:
            new_name = self._proj_rename_buf.strip()
            if not new_name:
                self._proj_modal_err = "Enter a new name to rename the current project."
                return
            self._proj_modal_err = ""
            old_key = str(self.controller.project_dir.expanduser().resolve())
            res = self.run_command(format_command("project.rename", new_name), ctx=ctx)
            if res.ok:
                new_key = str(self.controller.project_dir.expanduser().resolve())
                if old_key in self._proj_favorites:
                    self._proj_favorites.discard(old_key)
                    self._proj_favorites.add(new_key)
                    save_ui_prefs({"favorite_projects": sorted(self._proj_favorites)})
                self._proj_modal_err = ""
                self.show_projects_modal = False
            else:
                self._proj_modal_err = res.error or res.summary

        @nb.on_change("proj_rename_in")
        def _on_proj_rename_in(ctx: Any, ev: dict[str, Any]) -> None:
            self._proj_rename_buf = str(ev.get("value", ""))
            if ev.get("submitted") and self._proj_rename_buf.strip():
                _do_rename_project(ctx)

        @nb.on_click("btn_proj_rename")
        def _on_proj_rename(ctx: Any) -> None:
            _do_rename_project(ctx)

        # Per-row Open buttons using 1-arg closure factory (Trap T01!)
        def _make_open_proj_handler(slot_idx: int) -> Any:
            def _h(ctx: Any) -> None:
                if 0 <= slot_idx < len(self._proj_visible_paths):
                    target = self._proj_visible_paths[slot_idx]
                    self._proj_modal_err = ""
                    res = self.run_command(format_command("project.open", target), ctx=ctx)
                    if not res.ok:
                        self._proj_modal_err = res.error or res.summary
            return _h

        def _make_fav_proj_handler(slot_idx: int) -> Any:
            def _hf(_ctx: Any) -> None:
                if 0 <= slot_idx < len(self._proj_visible_paths):
                    self._toggle_project_favorite(self._proj_visible_paths[slot_idx])
            return _hf

        def _make_pull_proj_handler(slot_idx: int) -> Any:
            def _hp(_ctx: Any) -> None:
                if 0 <= slot_idx < len(self._proj_visible_paths):
                    self._open_project_import_crate(self._proj_visible_paths[slot_idx])
            return _hp

        for _pi in range(_PROJ_VISIBLE_ROWS):
            nb.on_click(f"btn_proj_open_{_pi}")(_make_open_proj_handler(_pi))
            nb.on_click(f"btn_proj_fav_{_pi}")(_make_fav_proj_handler(_pi))
            nb.on_click(f"btn_proj_pull_{_pi}")(_make_pull_proj_handler(_pi))

        @nb.on_click("btn_proj_imp_back")
        def _on_proj_imp_back(_ctx: Any) -> None:
            self._stop_import_crate_preview()
            self._proj_import_src_path = ""
            self._proj_import_assets = []
            self._proj_imp_status = ""
            self._proj_modal_err = ""

        @nb.on_change("proj_imp_search_in")
        def _on_proj_imp_search(ctx: Any) -> None:
            self._proj_imp_search = str(ctx.value("proj_imp_search_in") or "")
            self._proj_imp_scroll = 0

        for _tk, _tlbl, _tcol in _IMP_KIND_TABS:
            def _make_imp_kind_h(k: str) -> Any:
                def _hk(_ctx: Any) -> None:
                    self._proj_imp_kind = k
                    self._proj_imp_scroll = 0
                return _hk
            nb.on_click(f"btn_proj_imp_kind_{_tk}")(_make_imp_kind_h(_tk))

        def _make_imp_play_asset_h(slot_idx: int) -> Any:
            def _hplay(_ctx: Any) -> None:
                if 0 <= slot_idx < len(self._proj_imp_visible_ids) and self._proj_import_src_path:
                    self._toggle_import_crate_preview(self._proj_imp_visible_ids[slot_idx])
            return _hplay

        def _make_imp_pull_asset_h(slot_idx: int) -> Any:
            def _ha(ctx: Any) -> None:
                if 0 <= slot_idx < len(self._proj_imp_visible_ids) and self._proj_import_src_path:
                    nid = self._proj_imp_visible_ids[slot_idx]
                    src_slug = Path(self._proj_import_src_path).name
                    already_n = self._imported_source_node_counts(src_slug).get(nid, 0)
                    if already_n > 0 and self._proj_imp_confirm_dup_id != nid:
                        self._proj_imp_confirm_dup_id = nid
                        self._proj_modal_err = ""
                        self._proj_imp_status = f"Already in project (×{already_n}) — click '+ Again?' to pull another copy."
                        return
                    self._proj_imp_confirm_dup_id = ""
                    self._proj_modal_err = ""
                    res = self.run_command(format_command("project.import", self._proj_import_src_path, nid), ctx=ctx, toast=True)
                    if res.ok:
                        self._proj_imp_status = f"✓ {res.summary}"
                    else:
                        self._proj_modal_err = res.error or res.summary
            return _ha

        for _ii in range(_IMP_VISIBLE_ROWS):
            nb.on_click(f"btn_proj_imp_play_{_ii}")(_make_imp_play_asset_h(_ii))
            nb.on_click(f"btn_proj_imp_pull_{_ii}")(_make_imp_pull_asset_h(_ii))

        # Export Modal handlers
        @nb.on_click("btn_open_export")
        def _on_open_export(_ctx: Any) -> None:
            self._context_menu = None
            self.show_compose = False
            self.show_voice_designer = False
            self.show_song_info = False
            self.show_help = False
            self.show_projects_modal = False
            self._proj_import_src_path = ""
            self.show_export_modal = not self.show_export_modal
            if self.show_export_modal:
                self._export_modal_err = ""
                tr0 = self._active_track()
                bd0 = self._active_mix_board()
                self._export_track_id = tr0.id if tr0 is not None else ""
                self._export_mixer_id = bd0.id if bd0 is not None else ""
                self._export_filename_dirty = False
                self._sync_export_modal_selection(reset_name=True)

        def _on_close_export(ctx: Any) -> None:
            self.show_export_modal = False
            ctx.patch_overlay("live_export_modal", [], z_layer=11)

        nb.on_click("btn_close_export")(_on_close_export)
        nb.on_click("btn_export_done")(_on_close_export)

        @nb.on_change("exp_track_sel")
        def _on_exp_track_sel(ctx: Any) -> None:
            self._export_track_id = str(ctx.value("exp_track_sel") or "").strip()
            self._export_filename_dirty = False
            self._sync_export_modal_selection(reset_name=True)

        @nb.on_change("exp_mixer_sel")
        def _on_exp_mixer_sel(ctx: Any) -> None:
            self._export_mixer_id = str(ctx.value("exp_mixer_sel") or "").strip()
            self._export_filename_dirty = False
            self._sync_export_modal_selection(reset_name=True)

        @nb.on_change("exp_filename_in")
        def _on_exp_filename_in(ctx: Any) -> None:
            self._export_filename_buf = str(ctx.value("exp_filename_in") or "").strip()
            self._export_filename_dirty = bool(self._export_filename_buf)

        @nb.on_click("btn_exp_pin_target")
        def _on_exp_pin_target(ctx: Any) -> None:
            tr, bd, _auto = self._sync_export_modal_selection()
            fname = self._export_filename_buf.strip() or None
            cmd = format_command(
                "export.target_add",
                name=fname,
                track=tr.id if tr else None,
                mixer=bd.id if bd else None,
                mode="wav",
            )
            res = self.run_command(cmd, ctx=ctx, toast=True)
            if res.ok:
                self._export_modal_status = res.summary
                self._export_modal_err = ""
            else:
                self._export_modal_err = res.error or "Failed to pin export target"

        @nb.on_click("btn_exp_clear_pins")
        def _on_exp_clear_pins(ctx: Any) -> None:
            from core.export_targets import EXPORT_TARGETS_TAG, load_pinned_export_targets

            g_c = self.controller.graph
            if load_pinned_export_targets(g_c):
                self.controller.command_set_project_text(
                    EXPORT_TARGETS_TAG,
                    "[]",
                    role="notes",
                    default_name="Export Targets",
                    language="",
                )
                self._export_modal_status = "Cleared pinned targets (using Auto-discovery)"
                self._export_modal_err = ""

        def _make_export_handler(exp_mode: str, exp_label: str, exp_btn_id: str) -> Any:
            def _h(ctx: Any) -> None:
                tr, bd, _auto = self._sync_export_modal_selection()
                custom_nm = self._export_filename_buf.strip() if self._export_filename_dirty else None
                cmd = format_command(
                    "project.export",
                    mode=exp_mode,
                    track=tr.id if tr else None,
                    mixer=bd.id if bd else None,
                    name=custom_nm if exp_mode != "zip" else None,
                )
                self._run_bounce_or_export_job(
                    cmd, label=exp_label, btn_id=exp_btn_id, ctx=ctx, is_modal=True, tag="EXPORT"
                )
            return _h

        def _make_export_all_handler(exp_mode: str, exp_label: str, exp_btn_id: str) -> Any:
            def _h(ctx: Any) -> None:
                cmd = format_command("project.export_all", mode=exp_mode)
                self._run_bounce_or_export_job(
                    cmd, label=exp_label, btn_id=exp_btn_id, ctx=ctx, is_modal=True, tag="EXPORT"
                )
            return _h

        for _bid, _mode, _elbl in (
            ("btn_exp_wav", "wav", "Master WAV"),
            ("btn_exp_mp3", "mp3", "MP3 320k"),
            ("btn_exp_stems", "stems", "Stems WAV"),
            ("btn_exp_zip", "zip", "Bundle .zip"),
        ):
            nb.on_click(_bid)(_make_export_handler(_mode, _elbl, _bid))

        nb.on_click("btn_exp_all_wav")(_make_export_all_handler("wav", "All WAV Variants", "btn_exp_all_wav"))
        nb.on_click("btn_exp_all_mp3")(_make_export_all_handler("mp3", "All MP3 Variants", "btn_exp_all_mp3"))

        def _make_notation_export_handler(verb: str, exp_label: str, exp_btn_id: str) -> Any:
            def _h(ctx: Any) -> None:
                focal = self._focal_node()
                tr_active = self._active_track()
                tr_has_clips = bool(tr_active is not None and (tr_active.payload.get("clips") or ()))
                target = (
                    focal
                    if (focal is not None and focal.kind in ("track", "phrase", "score"))
                    else ((tr_active if tr_has_clips else None) or self._active_phrase() or self._active_score())
                )
                if target is None:
                    self._export_modal_err = "No Track or Phrase available to export."
                    return
                cmd = format_command(verb, target.id)
                self._run_bounce_or_export_job(
                    cmd, label=exp_label, btn_id=exp_btn_id, ctx=ctx, is_modal=True, tag="EXPORT"
                )
            return _h

        for _bid, _verb, _elbl in (
            ("btn_exp_midi", "export.midi", "MIDI (.mid)"),
            ("btn_exp_musicxml", "export.musicxml", "MusicXML"),
            ("btn_exp_pdf", "export.pdf", "Sheet PDF"),
        ):
            nb.on_click(_bid)(_make_notation_export_handler(_verb, _elbl, _bid))
