"""Help, Song Info, Compose & Voice Designer modals extracted from `chrome.py` (`WRK-107`)."""
from __future__ import annotations

from .shared import *  # noqa: F401,F403


class GessoChromeModalsMixin:
    def _context_help_content(self) -> tuple[str, list[tuple[str, str]], str]:
        """Return compact `(title, [(shortcut, description), ...], cmd_examples)` for the active context."""
        if self.view_mode == "lab":
            return (
                "ƒ Lab — Focused Piano-Roll Motif Board",
                [
                    ("Left Palette '+'", "Drop any phrase onto the Motif Piano Roll"),
                    ("Drag Horizontal", "Move motif block in time (snapped to grid)"),
                    ("Drag Vertical", "Transpose block (Chromatic default; Dia / Shift = In Key)"),
                    ("Drag Left/Right Edge", "Non-destructively slice / trim a motif block"),
                    ("Alt+Drag / Dup", "Stamp a linked duplicate block onto the board"),
                    ("Dbl-Click block", "Open source phrase in Piano Roll / Score Editor"),
                ],
                "view.lab · phrase.arrange · lab.add_block · lab.split_block",
            )
        if self.view_mode == "canvas":
            return (
                "Lineage Graph (DAG)",
                [
                    ("Drag / Wheel", "Pan canvas · zoom to cursor"),
                    ("Click / Dbl-Click", "Select node · open Kind Editor"),
                    ("Right-Click card", "Node menu (Derive, Thaw, Name, Use)"),
                    ("Full Graph", "Toggle local lineage vs entire project"),
                    ("Ctrl+B / Esc", "Toggle Outliner · return to Editor"),
                    ("Ctrl+Z / Ctrl+Y", "Undo / Redo any DAG change"),
                ],
                "view.lineage · focus phrase_piano · node.thaw <id>",
            )
        focal = self._focal_node()
        kind = focal.kind if focal is not None else "phrase"
        if kind == "phrase":
            if getattr(self, "phrase_view_mode", "piano") == "steps":
                return (
                    "Elektron Step Sequencer (WRK-072)",
                    [
                        ("Click Pad", "Cycle hit: Normal → Accent (▲) → Ghost → Off"),
                        ("Shift+Click Pad", "Select step → edit Prob % & WASM P-Locks below"),
                        ("Row Pill (16)", "Click left pill to set Polymetric lane length (1..64)"),
                        ("Prob % / Slider", "Set hit probability & per-step WASM knob P-Lock"),
                        ("< / > / −8 / +8", "Switch bar page · shift drum/melodic octave"),
                        ("Space / ✦ Render", "Live Elektron preview (Prob+P-Locks) · neural render"),
                    ],
                    "step.set_prob <id> idx=0 prob=0.5 · step.set_plock · step.set_lane_len",
                )
            return (
                "Piano Roll, Lyrics & Automations",
                [
                    ("Click / Drag", "Add note · move · edge drag resize · Right-Click delete"),
                    ("Shift+Drag / Ctrl", "Marquee select · Ctrl+A/C/V/D · Shift/Alt+↑/↓ transpose"),
                    ("Grid & Tails", "Click Grid pill for tuplets/subdivisions (incl. lead-in/tail)"),
                    ("✦ Mel / ♪ Intonoi", "Lyrics -> legato Finnish melody (or selected span) & re-intonate"),
                    ("∿ Auto (+∿)", "Add/remove SVS v3 (vocal.*) or WASM (knob.*) curves"),
                    ("Note Shells", "Select note(s) -> Slide / Vibrato / Tremolo / Accent"),
                    ("▦ MIDI · ✦ Smart", "Live MIDI rec + Smart Rubato/Triplet Score transcriber"),
                    ("Wheel/Shift/Ctrl", "Pitch (0..127) · pan beats · zoom · Space play"),
                ],
                "phrase.add_auto <id> param=vocal.loudness · midi.to_score <id>",
            )
        if kind == "voice":
            v_eng = str(focal.payload.get("engine_id", "")) if focal is not None else ""
            if v_eng == "sampler":
                return (
                    "Sampler & Transient Slicer (sampler_v1)",
                    [
                        ("Drop WAV / Take", "Bind audio or right-click any Take -> ◈ Slice to Sampler"),
                        ("Click Slice Pad", "Audition slice live (<1 ms) & inspect start/end/pitch"),
                        ("Split / Merge", "Split at playhead or merge adjacent transient slices"),
                        ("Rev / Loop / Choke", "Reverse, crossfade-loop, ADSR & hi-hat choke groups"),
                        ("→ Phrase", "Extract detected slice groove directly into a MIDI Phrase"),
                        ("MIDI Keyboard", "Play slices on pads (C2+) or chromatically across keys"),
                    ],
                    "sampler.from_take <take> · sampler.slice <v> · sampler.to_phrase <v>",
                )
            return (
                "Voice, SVS v3, Stem v2 & Microtonal Tuning",
                [
                    ("SVS v3 Presets", "Kuiskaus / Intiimi / Lujaa + Loudness/Effort/Breathiness"),
                    ("Stem Synth v2", "13 Inst + Neural Drums · native MPE · ✦ Band Context"),
                    ("Microtonal (.scl)", "Pick Just Intonation / EDO / Scala or drop a .scl file"),
                    ("◉ Designer", "Synthesize / sculpt / morph zero-shot timbre WAV refs"),
                    ("WASM Knobs & CC", "Drag knobs live · click CC to MIDI-learn hardware knobs"),
                    ("⚡ Guide / ✦ Render", "Audition vs chambered Phrase + Seed"),
                ],
                "voice.update <v> vocal_loudness=0.25 · tuning.set <v> just_5limit",
            )
        if kind == "realization":
            return (
                "Take Inspector & Audio Conversion",
                [
                    ("▶ Play / Waveform", "Audition take & inspect peak/LUFS/pitch metrics"),
                    ("♪ → Phrase", "Audio-to-MIDI pitch & onset tracker (Hum/Mic -> Notes)"),
                    ("Right-Click Take", "◈ Slice to Sampler · ♪ Audio -> Phrase · Thaw / Lineage"),
                    ("⇄ Switch Voice", "Rewire take to another Voice & recompute in 1 Undo"),
                    ("↻ Sync Stale", "Re-render when upstream Phrase, Voice, or BPM changes"),
                ],
                "audio.to_phrase <take> · sampler.from_take <take> · take.set_voice",
            )
        if kind == "curve":
            return (
                "Curve Automation Editor",
                [
                    ("Click / Drag", "Add breakpoint · drag beat & value (snapped to phrase grid)"),
                    ("Right-Click Pt", "Delete breakpoint · Mode toggles Linear / Step"),
                    ("Wheel / Ctrl+Wheel", "Scroll horizontally along curve · zoom in/out (−/Fit/+)"),
                    ("Shadow Notes", "Phrase melody, rhythm & lyrics show behind phrase curves"),
                    ("▲ MAX / ▼ MIN", "Semantic upper/lower limit rails (hard-clamped on 0..1)"),
                    ("← Phrase / Track", "Return directly to the parent Phrase or Track"),
                ],
                "curve.add_point <c> beat=4 value=0.8 · curve.apply_preset <c> fade_in",
            )
        if kind == "score":
            return (
                "Multi-Stave Partituuri (Score)",
                [
                    ("Sheet | Roll", "Switch engraved 5-line notation vs ghost-note Piano Roll"),
                    ("+ Staff / Phrase", "Stack editable or ƒ derived staves · Mod B<n> key change"),
                    ("Click / Drag Note", "Edit canonical notes · Right-Click delete"),
                    ("M / S / ↑ / ↓", "Mute/Solo & reorder staves live"),
                    ("Space / ▶ Score", "Live polyphonic preview · ▶ Trk pre-roll draft inject"),
                    ("✦ → Track", "1-click render staves into Track"),
                ],
                "score.create · score.set_key_change · score.to_track",
            )
        if kind == "track":
            return (
                "Track Arrangement (Timeline | Roll | Sheet)",
                [
                    ("Timeline|Roll|Sheet", "Switch audio clips, multi-lane Roll, or unified Sheet"),
                    ("Edge-Drag Clip", "Non-destructive trim left/right · In:/Out:/↺ Trim fades"),
                    ("Split / Ctrl+D", "Split clip with 10ms micro-crossfade · duplicate · Del"),
                    ("Drafts & ✦ Freeze", "Place unrendered (phrase, voice) drafts -> Freeze neural"),
                    ("Right-Click Clip", "DAG menu (Take, Audio->Phrase, Slice to Sampler, Curve)"),
                    ("Wheel / Ctrl", "Scroll beats · zoom timeline · Space live mix"),
                ],
                "track.trim_clip <tr> <clip> fade_in=0.05 · track.freeze_drafts <tr>",
            )
        if kind in ("mix_board", "mix_channel", "fx_chain"):
            return (
                "Mixer Console & FX Rack",
                [
                    ("Drag Fader/Pan", "Live <10ms gain (-48..+6dB) & pan"),
                    ("Dbl-Click", "Reset fader to 0dB · pan to Ctr"),
                    ("Click Strip", "Inspect Name, Key, Sends & FX Rack"),
                    ("Master Strip", "Edit Target LUFS & Master Bus FX"),
                    ("FX < > ON × SC", "Reorder · bypass · knobs · sidechain"),
                    ("Right-Click dB", "DAG menu on gain, pan, send or FX"),
                    ("⬇ Export WAV", "Export 48kHz stereo master WAV"),
                ],
                "mixer.set_gain ch_piano -3 · export.master",
            )
        return (
            "Node & Value Editor",
            [
                ("Click Revolver", "Rotate Phrase / Voice / Take / Track / Mixer"),
                ("Right-Click Node", "Derive & Replace · Thaw · Rename · ⇄ Use"),
                ("DAG Outliner", "Click to focus · Wheel scroll · Ctrl+B toggle"),
                ("Command Bar (>)", "Type any command + Enter · Log shows .ss"),
                ("Ctrl+Z / Ctrl+Y", "Undo / Redo across the entire DAG"),
            ],
            "bpm 120 · decimal.derive bpm op=scale factor=0.5 replace_id=bpm",
        )

    def _resolve_optional_tag(self, tag: str) -> Node | None:
        try:
            return self.controller.graph.resolve_tag(tag)
        except KeyError:
            return None

    def _get_song_title(self) -> str:
        n = self._resolve_optional_tag("project.title")
        return n.as_text().strip() if (n is not None and n.kind == "text") else ""

    def _get_song_album(self) -> str:
        n = self._resolve_optional_tag("project.album")
        return n.as_text().strip() if (n is not None and n.kind == "text") else ""

    def _get_song_notes(self) -> str:
        n = self._resolve_optional_tag("project.notes")
        return n.as_text() if (n is not None and n.kind == "text") else ""

    def _is_seed_project(self) -> bool:
        n = self._resolve_optional_tag("project.seed")
        return bool(
            n is not None
            and n.kind == "text"
            and n.as_text().strip().lower() in ("1", "true", "yes", "seed")
        )

    def _load_song_info_drafts(self) -> None:
        self._song_title_draft = self._get_song_title()
        self._song_album_draft = self._get_song_album()
        self._song_notes_draft = self._get_song_notes()

    def _flush_song_info_drafts(self, *, ctx: Any = None, toast: bool = False) -> None:
        cur_t = self._get_song_title()
        cur_a = self._get_song_album()
        cur_n = self._get_song_notes()
        new_t = self._song_title_draft.strip()
        new_a = self._song_album_draft.strip()
        new_n = self._song_notes_draft
        toasted = False
        if new_t != cur_t:
            self.run_command(format_command("project.set_title", new_t), ctx=ctx, toast=toast)
            toasted = True
        if new_a != cur_a:
            self.run_command(format_command("project.set_album", new_a), ctx=ctx, toast=(toast and not toasted))
            toasted = True
        if new_n != cur_n:
            self.run_command(format_command("project.set_notes", new_n), ctx=ctx, toast=(toast and not toasted))

    def _render_song_info_modal(self, ctx: Any, vw: float, vh: float) -> None:
        nb = self.notebook
        sc = ctx.screen
        ov = self.gesso.ScreenCanvas()
        C = self.gesso.Color
        mw = min(560.0, vw - 48.0)
        mh = min(492.0, vh - 76.0)
        mx = max(24.0, (vw - mw) * 0.5)
        my = max(46.0, (vh - mh) * 0.42)

        sc.hit_region("song_info_backdrop", 0.0, 0.0, vw, vh, capture_drag=False, layer=10)
        ov.rounded_rect(0.0, 0.0, vw, vh, fill=C(4, 8, 18, 155))
        ov.rounded_rect(
            mx, my, mw, mh, corner_radius=10.0,
            fill=C(11, 17, 32, 252), border_width=1.5, border_color=C.from_hex(0x38BDF8),
        )
        ov.text(
            mx + 14.0, my + 10.0,
            "¶  Song Title, Album & Memories",
            font_size=13.0, bold=True, color=C.from_hex(0x38BDF8),
        )
        nb.button(
            "btn_close_song_info",
            "×",
            accent=C.from_hex(0x475569),
            rect=(mx + mw - 34.0, my + 7.0, 26.0, 24.0),
            layer=10,
        )
        ov.rounded_rect(mx + 10.0, my + 36.0, mw - 20.0, 1.0, fill=C.from_hex(0x1E293B))

        ov.text(mx + 16.0, my + 46.0, "Song Title (#project.title)", font_size=10.0, mono=True, color=C.from_hex(0x94A3B8))
        nb.text_input(
            "song_title_in",
            "",
            value=self._song_title_draft,
            placeholder="Name this song...",
            rect=(mx + 16.0, my + 64.0, mw - 32.0, 30.0),
            layer=10,
        )

        ov.text(mx + 16.0, my + 102.0, "Published Album (#project.album)", font_size=10.0, mono=True, color=C.from_hex(0x94A3B8))
        nb.text_input(
            "song_album_in",
            "",
            value=self._song_album_draft,
            placeholder="Album name(s) if published, or leave blank...",
            rect=(mx + 16.0, my + 120.0, mw - 32.0, 30.0),
            layer=10,
        )

        ov.text(mx + 16.0, my + 158.0, "Memories, Story & Liner Notes (#project.notes)", font_size=10.0, mono=True, color=C.from_hex(0x94A3B8))
        notes_h = max(96.0, mh - 278.0)
        nb.text_area(
            "song_notes_in",
            "",
            value=self._song_notes_draft,
            placeholder="Write memories, stories, recording notes, or thoughts about this song...",
            rect=(mx + 16.0, my + 176.0, mw - 32.0, notes_h),
            layer=10,
        )

        is_seed = self._is_seed_project()
        seed_y = my + 176.0 + notes_h + 10.0
        nb.button(
            "btn_song_info_seed",
            "[✓]  Seed / Source project  (not an album song — excluded from catalog)"
            if is_seed
            else "[ ]  Seed / Source project  (check if template/kit, not an album song)",
            accent=C.from_hex(0x0D9488 if is_seed else 0x1E293B),
            rect=(mx + 16.0, seed_y, mw - 32.0, 28.0),
            layer=10,
        )

        t_node = self._resolve_optional_tag("project.title")
        a_node = self._resolve_optional_tag("project.album")
        n_node = self._resolve_optional_tag("project.notes")
        prov_s = (
            f"DAG: title={t_node.id if t_node else 'new'} · album={a_node.id if a_node else '—'} · notes={n_node.id if n_node else 'new'}"
            + (" · ✦ SEED" if is_seed else "")
        )
        fy = my + mh - 42.0
        ov.text(mx + 16.0, fy + 8.0, self._trunc(prov_s, mw - 248.0, 9.2, mono=True), font_size=9.2, mono=True, color=C.from_hex(0x64748B))
        nb.button(
            "btn_song_notes_open_dag",
            "¶ Open in DAG",
            accent=C.from_hex(0x334155),
            rect=(mx + mw - 224.0, fy, 102.0, 28.0),
            layer=10,
        )
        nb.button(
            "btn_song_info_save",
            "Save & Close",
            accent=C.from_hex(0x16A34A),
            rect=(mx + mw - 116.0, fy, 100.0, 28.0),
            layer=10,
        )
        ctx.patch_overlay("modal_popover", ov.commands, z_layer=10)

    def _render_help_card(self, ctx: Any, vw: float, vh: float) -> None:
        nb = self.notebook
        sc = ctx.screen
        ov = self.gesso.ScreenCanvas()
        C = self.gesso.Color
        hx, hy, hw, hh = self._help_card_rect(vw)
        hw = max(hw, min(512.0, vw - 24.0))
        hx = max(12.0, vw - hw - 12.0)
        title, rows, cmds = self._context_help_content()

        # Modal layer=10 backdrop automatically occludes all lower-layer widgets & hit regions (`SPEC-021`)
        sc.hit_region("help_backdrop", 0.0, 0.0, vw, vh, capture_drag=False, layer=10)

        ov.rounded_rect(
            hx, hy, hw, hh, corner_radius=8,
            fill=C(11, 17, 32, 250), border_width=1.4, border_color=C.from_hex(0x38BDF8),
        )
        ov.text(
            hx + 12.0, hy + 9.0,
            self._trunc(f"?  {title}", hw - 52.0, 12.0, bold=True),
            font_size=12.0, bold=True, color=C.from_hex(0x38BDF8),
        )
        nb.button(
            "btn_close_help",
            "×",
            accent=C.from_hex(0x475569),
            rect=(hx + hw - 32.0, hy + 6.0, 24.0, 22.0),
            layer=10,
        )
        ov.rounded_rect(hx + 8.0, hy + 33.0, hw - 16.0, 1.0, fill=C.from_hex(0x1E293B))

        ry = hy + 42.0
        for key_lbl, desc in rows[:8]:
            ov.text(
                hx + 12.0, ry,
                self._trunc(key_lbl, 128.0, 10.0, mono=True, bold=True),
                font_size=10.0, mono=True, bold=True, color=C.from_hex(0x7DD3FC),
            )
            ov.text(
                hx + 148.0, ry,
                self._trunc(desc, hw - 160.0, 10.0),
                font_size=10.0, color=C.from_hex(0xE2E8F0),
            )
            ry += 24.0

        # Compact CLI examples footer
        fy = hy + hh - 46.0
        ov.rounded_rect(hx + 8.0, fy - 4.0, hw - 16.0, 1.0, fill=C.from_hex(0x1E293B))
        ov.text(hx + 12.0, fy + 2.0, "Command Bar (>):", font_size=9.5, mono=True, bold=True, color=C.from_hex(0x94A3B8))
        ov.text(
            hx + 12.0, fy + 18.0,
            self._trunc(cmds, hw - 24.0, 9.5, mono=True),
            font_size=9.5, mono=True, color=C.from_hex(0xFBBF24),
        )
        ctx.patch_overlay("modal_popover", ov, z_layer=10)

    def _render_compose_modal(self, ctx: Any, vw: float, vh: float) -> None:
        """Compact Composable Procedural Phrase Modal on Gesso native `z_layer=10` (`SPEC-020` / `WRK-016`)."""
        nb = self.notebook
        sc = ctx.screen
        ov = self.gesso.ScreenCanvas()
        C = self.gesso.Color

        cx, _cw = self._content_bounds(vw)
        mw, mh = 516.0, 394.0
        mx = max(12.0, min(vw - mw - 12.0, cx + 64.0))
        my = max(54.0, min(vh - mh - 46.0, 122.0))

        # Modal layer=10 backdrop automatically occludes all lower-layer widgets & hit regions
        sc.hit_region("compose_backdrop", 0.0, 0.0, vw, vh, capture_drag=False, layer=10)

        ov.rounded_rect(
            mx, my, mw, mh, corner_radius=9,
            fill=C(11, 17, 32, 252), border_width=1.4, border_color=C.from_hex(0x38BDF8),
        )
        ov.text(
            mx + 14.0, my + 10.0,
            "ƒ Procedural Phrase Composer (Composable DAG)",
            font_size=12.5, bold=True, color=C.from_hex(0x38BDF8),
        )
        nb.button(
            "btn_close_compose", "×",
            accent=C.from_hex(0x475569),
            rect=(mx + mw - 34.0, my + 7.0, 24.0, 22.0),
            layer=10,
        )
        ov.rounded_rect(mx + 10.0, my + 35.0, mw - 20.0, 1.0, fill=C.from_hex(0x1E293B))

        # --- Section 1: Create Source Phrase ---
        cur_k_gen = self._get_key()
        ov.text(mx + 14.0, my + 42.0, f"1. CREATE SOURCE PHRASE (live DAG · Key: {cur_k_gen})", font_size=9.5, mono=True, bold=True, color=C.from_hex(0x94A3B8))

        # Chords row
        ov.text(mx + 14.0, my + 65.0, "Chords", font_size=10.0, mono=True, color=C.from_hex(0xCBD5E1))
        nb.text_input(
            "compose_chords_in", "",
            value=self._comp_chords,
            placeholder="I | V | vi | IV  or  i | VI | III | VII",
            rect=(mx + 64.0, my + 58.0, 224.0, 26.0),
            layer=10,
        )
        nb.dropdown(
            "compose_voicing_sel", "",
            [("smooth", "Smooth VL"), ("close", "Close"), ("open", "Open"), ("drop2", "Drop2"), ("shell", "Shell"), ("power", "Power"), ("spread", "Spread")],
            value=self._comp_voicing,
            rect=(mx + 294.0, my + 58.0, 108.0, 26.0),
            layer=10,
        )
        nb.button(
            "btn_gen_chords", "✦ Chords",
            accent=C.from_hex(0x38BDF8),
            rect=(mx + 408.0, my + 58.0, 94.0, 26.0),
            layer=10,
        )

        # Euclidean row
        ov.text(mx + 14.0, my + 98.0, "Euclid", font_size=10.0, mono=True, color=C.from_hex(0xCBD5E1))
        ov.text(mx + 66.0, my + 98.0, "k", font_size=10.0, mono=True, color=C.from_hex(0x7DD3FC))
        nb.text_input("compose_euc_k", "", value=self._comp_euc_k, placeholder="5", rect=(mx + 78.0, my + 91.0, 42.0, 26.0), layer=10)
        ov.text(mx + 128.0, my + 98.0, "n", font_size=10.0, mono=True, color=C.from_hex(0x7DD3FC))
        nb.text_input("compose_euc_n", "", value=self._comp_euc_n, placeholder="8", rect=(mx + 140.0, my + 91.0, 42.0, 26.0), layer=10)
        ov.text(mx + 190.0, my + 98.0, "rot", font_size=10.0, mono=True, color=C.from_hex(0x7DD3FC))
        nb.text_input("compose_euc_rot", "", value=self._comp_euc_rot, placeholder="0", rect=(mx + 216.0, my + 91.0, 42.0, 26.0), layer=10)
        nb.dropdown(
            "compose_euc_step", "",
            [("0.125", "1/32"), ("0.25", "1/16"), ("0.5", "1/8"), ("1.0", "1/4")],
            value=self._comp_euc_step,
            rect=(mx + 266.0, my + 91.0, 136.0, 26.0),
            layer=10,
        )
        nb.button(
            "btn_gen_euclid", "✦ Rhythm",
            accent=C.from_hex(0xA855F7),
            rect=(mx + 408.0, my + 91.0, 94.0, 26.0),
            layer=10,
        )

        # Motif Board row (`SPEC-101` / `WRK-115`)
        ov.text(mx + 14.0, my + 131.0, "Board", font_size=10.0, mono=True, color=C.from_hex(0xCBD5E1))
        ov.text(
            mx + 64.0, my + 131.0,
            "Multi-block Board + stacked FX (follow_chords, arp)",
            font_size=9.3, mono=True, color=C.from_hex(0x94A3B8),
        )
        nb.button(
            "btn_gen_board", "✦ Board",
            accent=C.from_hex(0x059669),
            rect=(mx + 408.0, my + 124.0, 94.0, 26.0),
            layer=10,
        )

        ov.rounded_rect(mx + 10.0, my + 160.0, mw - 20.0, 1.0, fill=C.from_hex(0x1E293B))

        # --- Section 2: Transform Active Phrase ---
        active = self._active_phrase()
        act_name = self._trunc(_display_name(active) if active else "(none)", 230.0, 9.5, mono=True, bold=True)
        ov.text(mx + 14.0, my + 168.0, f"2. TRANSFORM ACTIVE PHRASE: {act_name}", font_size=9.5, mono=True, bold=True, color=C.from_hex(0x94A3B8))

        # Arpeggiate row
        ov.text(mx + 14.0, my + 192.0, "Arp", font_size=10.0, mono=True, color=C.from_hex(0xCBD5E1))
        nb.dropdown(
            "compose_arp_pat", "",
            [("up", "Up"), ("down", "Down"), ("updown", "Up-Down"), ("downup", "Down-Up"), ("chord", "Chord"), ("random", "Random")],
            value=self._comp_arp_pat,
            rect=(mx + 64.0, my + 185.0, 128.0, 26.0),
            layer=10,
        )
        nb.dropdown(
            "compose_arp_rate", "",
            [("0.125", "1/32"), ("0.25", "1/16"), ("0.5", "1/8"), ("1.0", "1/4")],
            value=self._comp_arp_rate,
            rect=(mx + 198.0, my + 185.0, 92.0, 26.0),
            layer=10,
        )
        nb.dropdown(
            "compose_arp_oct", "",
            [("1", "1 oct"), ("2", "2 oct"), ("3", "3 oct")],
            value=self._comp_arp_oct,
            rect=(mx + 296.0, my + 185.0, 96.0, 26.0),
            layer=10,
        )
        nb.button(
            "btn_do_arp", "Arpeggiate",
            accent=C.from_hex(0x0EA5E9),
            rect=(mx + 398.0, my + 185.0, 104.0, 26.0),
            layer=10,
        )

        # Harmonize / Humanize / Repeat row
        nb.dropdown(
            "compose_harm_deg", "",
            [("3", "+3rd"), ("-3", "-3rd"), ("5", "+5th"), ("6", "+6th"), ("-6", "-6th")],
            value=self._comp_harm_deg,
            rect=(mx + 14.0, my + 219.0, 86.0, 26.0),
            layer=10,
        )
        nb.button("btn_do_harm_layer", "Harm (1 Phrase)", accent=C.from_hex(0x22C55E), rect=(mx + 106.0, my + 219.0, 124.0, 26.0), layer=10)
        nb.button("btn_do_harm_only", "Harm Voice", accent=C.from_hex(0x0D9488), rect=(mx + 236.0, my + 219.0, 94.0, 26.0), layer=10)
        nb.button("btn_do_humanize", "Humanize", accent=C.from_hex(0xF59E0B), rect=(mx + 336.0, my + 219.0, 96.0, 26.0), layer=10)
        nb.button("btn_do_repeat", "×2", accent=C.from_hex(0x6366F1), rect=(mx + 438.0, my + 219.0, 64.0, 26.0), layer=10)

        ov.rounded_rect(mx + 10.0, my + 255.0, mw - 20.0, 1.0, fill=C.from_hex(0x1E293B))

        # --- Section 3: Compose 2 Phrases Into One ---
        ov.text(mx + 14.0, my + 263.0, "3. COMPOSE INTO ONE PHRASE (active + second phrase)", font_size=9.5, mono=True, bold=True, color=C.from_hex(0x94A3B8))

        phrases = self._phrases()
        partner_opts = [(p.id, self._trunc(_display_name(p), 210.0, 10.5)) for p in phrases]
        if partner_opts:
            if not self._comp_partner_id or not any(k == self._comp_partner_id for k, _ in partner_opts):
                # Default to a different phrase from active when possible
                other = next((p.id for p in phrases if active is None or p.id != active.id), phrases[0].id)
                self._comp_partner_id = other

        ov.text(mx + 14.0, my + 287.0, "With", font_size=10.0, mono=True, color=C.from_hex(0xCBD5E1))
        nb.dropdown(
            "compose_partner_sel", "",
            partner_opts or [("", "(none)")],
            value=self._comp_partner_id,
            rect=(mx + 56.0, my + 280.0, 276.0, 26.0),
            layer=10,
        )
        nb.dropdown(
            "compose_rhythm_mode", "",
            [("chord", "Mode: Chord"), ("arp_up", "Mode: Arp Up"), ("arp_down", "Mode: Arp Dn"), ("bass", "Mode: Bass"), ("bass_oct", "Mode: Bass-8")],
            value=self._comp_rhythm_mode,
            rect=(mx + 338.0, my + 280.0, 164.0, 26.0),
            layer=10,
        )

        nb.button("btn_do_merge", "⊕ Merge into 1 Phrase", accent=C.from_hex(0x22C55E), rect=(mx + 14.0, my + 314.0, 184.0, 28.0), layer=10)
        nb.button("btn_do_apply_rhythm", "⚡ Apply Rhythm", accent=C.from_hex(0x38BDF8), rect=(mx + 204.0, my + 314.0, 154.0, 28.0), layer=10)
        nb.button("btn_do_concat", "→ Concat", accent=C.from_hex(0x818CF8), rect=(mx + 364.0, my + 314.0, 138.0, 28.0), layer=10)

        ov.rounded_rect(mx + 10.0, my + 352.0, mw - 20.0, 1.0, fill=C.from_hex(0x1E293B))
        ov.text(
            mx + 14.0, my + 362.0,
            "All outputs are live DAG phrases · edit live in Editor or click ☀ Thaw.",
            font_size=9.5, mono=True, color=C.from_hex(0x94A3B8),
        )
        ctx.patch_overlay("modal_popover", ov, z_layer=10)

    def _render_voice_designer_modal(self, ctx: Any, vw: float, vh: float) -> None:
        """Parametric Voice Sample Synthesizer & Timbre Designer on native `z_layer=10` (`SPEC-021` / `WRK-024`)."""
        nb = self.notebook
        sc = ctx.screen
        ov = self.gesso.ScreenCanvas()
        C = self.gesso.Color

        cx, _cw = self._content_bounds(vw)
        mw, mh = 548.0, 444.0
        mx = max(12.0, min(vw - mw - 12.0, cx + 48.0))
        my = max(52.0, min(vh - mh - 46.0, 120.0))

        sc.hit_region("vd_backdrop", 0.0, 0.0, vw, vh, capture_drag=False, layer=10)

        ov.rounded_rect(
            mx, my, mw, mh, corner_radius=9,
            fill=C(11, 17, 32, 252), border_width=1.4, border_color=C.from_hex(0xA855F7),
        )
        ov.text(
            mx + 14.0, my + 10.0,
            "◉ Voice Sample Synthesizer & Timbre Designer",
            font_size=12.5, bold=True, color=C.from_hex(0xC084FC),
        )
        nb.button(
            "btn_close_voice_designer", "×",
            accent=C.from_hex(0x475569),
            rect=(mx + mw - 34.0, my + 7.0, 24.0, 22.0),
            layer=10,
        )
        ov.rounded_rect(mx + 10.0, my + 35.0, mw - 20.0, 1.0, fill=C.from_hex(0x1E293B))

        # 1. Synthesis Mode Tabs
        nb.segmented_tabs(
            "vd_mode_tabs",
            [("synth", "Synth (Invent New)"), ("sculpt", "Sculpt (1 Ref)"), ("morph", "Morph (A ↔ B)")],
            value=self._vd_mode,
            rect=(mx + 14.0, my + 43.0, mw - 28.0, 28.0),
            layer=10,
        )

        # 2. One-click Character Presets
        preset_specs = [
            ("neutral", "Neutral"),
            ("ethereal", "Ethereal"),
            ("smoky", "Smoky"),
            ("basso", "Basso"),
            ("crisp_pop", "Crisp Pop"),
            ("androgynous", "Androg."),
            ("gritty_rock", "Gritty"),
        ]
        px_b = mx + 14.0
        pw_b = (mw - 28.0 - 6.0 * (len(preset_specs) - 1)) / len(preset_specs)
        for pk, plbl in preset_specs:
            nb.button(f"btn_vd_preset_{pk}", plbl, accent=C.from_hex(0x334155), rect=(px_b, my + 79.0, pw_b, 24.0), layer=10)
            px_b += pw_b + 6.0

        # 3. Source Reference Pickers (for `sculpt` and `morph`; scrollable Dropdowns!)
        y_cur = my + 111.0
        lib = list_voice_library()
        lib_opts = [(p, self._trunc(lbl, 196.0, 10.0)) for p, lbl in lib] or [("", "(no clips in models/voices)")]
        if lib and not any(p == self._vd_source_a for p, _ in lib_opts):
            self._vd_source_a = lib[0][0]
        if lib and not any(p == self._vd_source_b for p, _ in lib_opts):
            self._vd_source_b = lib[min(1, len(lib) - 1)][0]

        if self._vd_mode == "synth":
            ov.rounded_rect(mx + 14.0, y_cur, mw - 28.0, 32.0, corner_radius=6, fill=C.from_hex(0x0D1526), border_width=1.0, border_color=C.from_hex(0x1E293B))
            ov.text(
                mx + 24.0, y_cur + 9.0,
                "Pure Glottal + 5-Formant Finnish Vowel Synth (a·e·i·o·u·ä·ö) — 0 recordings needed",
                font_size=10.0, mono=True, color=C.from_hex(0x7DD3FC),
            )
            y_cur += 40.0
        else:
            half_w = (mw - 36.0) * 0.5
            nb.dropdown("vd_source_a", "Ref A", lib_opts, value=self._vd_source_a, rect=(mx + 14.0, y_cur, half_w if self._vd_mode == "morph" else (mw - 28.0), 28.0), layer=10)
            if self._vd_mode == "morph":
                nb.dropdown("vd_source_b", "Ref B", lib_opts, value=self._vd_source_b, rect=(mx + 22.0 + half_w, y_cur, half_w, 28.0), layer=10)
            y_cur += 36.0

        ov.rounded_rect(mx + 10.0, y_cur, mw - 20.0, 1.0, fill=C.from_hex(0x1E293B))
        y_cur += 8.0

        # 4. Two-Column Precision Timbre Sliders (all `layer=10`)
        col_w = (mw - 40.0) * 0.5
        col_l = mx + 14.0
        col_r = mx + 26.0 + col_w
        sl_h = 46.0
        nb.slider("vd_formant", "Formant Shift (st)", -6.0, 6.0, value=self._vd_formant, step=0.1, rect=(col_l, y_cur, col_w, sl_h), layer=10)
        nb.slider("vd_grit", "Grit / Rasp", 0.0, 1.0, value=self._vd_grit, step=0.02, rect=(col_r, y_cur, col_w, sl_h), layer=10)
        y_cur += sl_h + 6.0

        nb.slider("vd_pitch", "Pitch Bias (st)", -12.0, 12.0, value=self._vd_pitch, step=0.5, rect=(col_l, y_cur, col_w, sl_h), layer=10)
        nb.slider("vd_bright", "Brightness / Presence", -1.0, 1.0, value=self._vd_bright, step=0.05, rect=(col_r, y_cur, col_w, sl_h), layer=10)
        y_cur += sl_h + 6.0

        nb.slider("vd_breath", "Breathiness", 0.0, 1.0, value=self._vd_breath, step=0.02, rect=(col_l, y_cur, col_w, sl_h), layer=10)
        nb.slider("vd_warmth", "Chest Warmth", -1.0, 1.0, value=self._vd_warmth, step=0.05, rect=(col_r, y_cur, col_w, sl_h), layer=10)
        y_cur += sl_h + 6.0

        if self._vd_mode == "morph":
            nb.slider("vd_morph", "Morph Blend (A ↔ B)", 0.0, 1.0, value=self._vd_morph, step=0.02, rect=(col_l, y_cur, col_w, sl_h), layer=10)
        else:
            nb.slider("vd_vib", "Vibrato Depth (cents)", 0.0, 50.0, value=self._vd_vib, step=1.0, rect=(col_l, y_cur, col_w, sl_h), layer=10)
        nb.slider("vd_nasal", "Nasality", -1.0, 1.0, value=self._vd_nasal, step=0.05, rect=(col_r, y_cur, col_w, sl_h), layer=10)
        y_cur += sl_h + 10.0

        ov.rounded_rect(mx + 10.0, y_cur, mw - 20.0, 1.0, fill=C.from_hex(0x1E293B))
        y_cur += 10.0

        # 5. Synthesize & Bind + Audition Actions
        nb.button("btn_vd_synth", "✦ Synthesize & Bind to Voice", accent=C.from_hex(0x22C55E), rect=(mx + 14.0, y_cur, 268.0, 30.0), layer=10)
        nb.button("btn_vd_audition", "▶ Audition Ref", accent=C.from_hex(0x38BDF8), rect=(mx + 290.0, y_cur, 134.0, 30.0), layer=10)
        nb.button("btn_close_voice_designer_ok", "Done", accent=C.from_hex(0x475569), rect=(mx + 432.0, y_cur, 102.0, 30.0), layer=10)

        voice = self._active_voice()
        vname = _display_name(voice) if voice else "(no voice)"
        footer = self._vd_last_info or f"Target Voice: {vname} · 48 kHz dry -1 dBFS WAV stored in DAG"
        ov.text(mx + 14.0, my + mh - 20.0, self._trunc(footer, mw - 28.0, 9.5, mono=True), font_size=9.5, mono=True, color=C.from_hex(0x94A3B8))
        ctx.patch_overlay("modal_popover", ov, z_layer=10)

    def _render_command_bar(self, ctx: Any, vw: float, vh: float) -> None:
        if self.zen_mode:
            self._render_zen_transport_bar(ctx, vw, vh)
            return
        nb = self.notebook
        sc = ctx.screen
        C = self.gesso.Color

        # Optional Transcript Drawer above Command Bar
        if self.show_transcript:
            dw = min(560.0, vw - 24.0)
            dh = 204.0
            dx = vw - dw - 12.0
            dy = vh - dh - 44.0
            sc.rounded_rect(
                dx, dy, dw, dh, corner_radius=8,
                fill=C(11, 17, 32, 246), border_width=1.2, border_color=C.from_hex(0x38BDF8),
            )
            sc.text(
                dx + 12, dy + 8,
                f"Command Transcript (.ss) · {len(self.bus.transcript)} entries",
                font_size=11.5, bold=True, color=C.from_hex(0x38BDF8),
            )
            recent = self.bus.transcript[-7:]
            ty = dy + 32.0
            if not recent:
                sc.text(dx + 12, ty, "No commands executed yet.", font_size=10.5, mono=True, color=C.from_hex(0x64748B))
            for entry in recent:
                tag_col = C.from_hex(0x22C55E if entry.ok else 0xEF4444)
                prefix = "OK " if entry.ok else "ERR"
                sc.text(dx + 12, ty, f"#{entry.seq:02d} {prefix}", font_size=10.0, mono=True, bold=True, color=tag_col)
                sc.text(
                    dx + 68, ty,
                    entry.line[:68],
                    font_size=10.0, mono=True, color=C.from_hex(0xE2E8F0), max_width=dw - 80,
                )
                ty += 22.0

        # Bottom Command Bar strip (leaves clean clearance for bottom-right MINIMAP on Canvas view)
        by = vh - 38.0
        right_pad = 244.0 if self.view_mode == "canvas" else 12.0
        bar_w = max(360.0, vw - 6.0 - right_pad)
        sc.rounded_rect(
            6, by - 2, bar_w, 34, corner_radius=7,
            fill=C.from_hex(0x0F172A), border_width=1.0, border_color=C.from_hex(0x1E293B),
        )
        sc.text(14, by + 7, ">", font_size=12.5, mono=True, bold=True, color=C.from_hex(0x38BDF8))
        bar_right = 6.0 + bar_w
        log_w = 104.0
        run_w = 54.0
        log_rect = (bar_right - log_w - 6.0, by + 1.0, log_w, 28.0)
        run_rect = (log_rect[0] - run_w - 6.0, by + 1.0, run_w, 28.0)
        cmd_rect = (30.0, by + 1.0, max(160.0, run_rect[0] - 36.0), 28.0)
        nb.text_input(
            "cmd_bar",
            "",
            value=self._cmd_input,
            placeholder="Type command (e.g. bpm 128 · phrase.transpose phrase_piano semitones=-12 · undo) + Enter",
            rect=cmd_rect,
        )
        nb.button("btn_cmd_run", "Run", accent=C.from_hex(0x0284C7), rect=run_rect)
        lbl = "Hide Log" if self.show_transcript else f"Log ({len(self.bus.transcript)})"
        nb.button("btn_toggle_log", lbl, accent=C.from_hex(0x475569), rect=log_rect)

