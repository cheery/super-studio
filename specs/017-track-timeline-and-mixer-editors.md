# Spec 017: Revolver Track Arrangement Timeline (`▤ Track`) & Mixer + FX Rack (`⊞ Mixer`)

- **Work Item:** `WRK-021` (also fixes `BUG-026`)
- **Status:** Verified (shipped)
- **Seams:** `ui/commands.py` (`track.*`, `mixer.*`, `fx.*`) ↔ `ui/gesso_app.py` (`_render_track_editor`, `_render_mixer_editor`, `_build_transport_overlay`) ↔ `ui/server.py` (`StudioApp`) ↔ `engine/live_audio.py` (`LiveAudioEngine`)
- **Invariants Preserved:** `core/` remains 100% pure Python (`G06-core-boundary`); every UI gesture executes through `CommandBus` with full Undo/Redo and auto-persistence; universal right-click `NodeContextMenu` works on Track, Clip source, Automation Curve, MixBoard, MixChannel, Gain/Pan Decimal nodes, and FXChain nodes.

---

## 1. Playhead & Overlay Scoping (`BUG-026`)

`_build_transport_overlay` MUST scope its vertical cyan playhead strictly to the active focal editor kind:
- `view_mode == "editor"` and `focal.kind == "phrase"` → draw playhead inside `self._pr_rect` (`grid_x..grid_x + grid_w`, `PR_HEADER_H..PR_HEADER_H + grid_h`).
- `view_mode == "editor"` and `focal.kind == "track"` → draw playhead inside `self._tr_rect` (`grid_x..grid_x + grid_w`, `TR_HEADER_H..TR_HEADER_H + grid_h`).
- All other focal kinds (`voice`, `realization`, `decimal`, `text`, `mix_board`, `mix_channel`, `fx_chain`) → draw NO vertical timeline bar (Topbar peak meter remains visible; Mixer renders per-channel live peak bars when playing).

---

## 2. Canonical CommandBus Surface (`ui/commands.py`)

### 2.1 Track Arrangement Commands
- `track.create [name=<str>] [bars=8]` — creates a `track` node with starter lane(s) and focuses it.
- `track.add_lane <track_id> label=<str> [channel=<key>]` — appends a lane to `track.payload["lanes"]`.
- `track.add_clip <track_id> <source_id> [lane=<lane_id>] [beat=0] [channel=<key>]` — places a `realization` or nested `track` clip onto the timeline (`clip_id` auto-assigned if omitted).
- `track.move_clip <track_id> clip_id=<id> [beat=<float>] [lane=<lane_id>]` — moves a clip horizontally in beats and/or vertically across lanes.
- `track.delete_clip <track_id> clip_id=<id>` — removes a clip from `track.payload["clips"]`.
- `track.add_auto <track_id> channel=<key> param=gain_db|pan beat=<float> dur=<float> [from=-12] [to=0] [lane=<lane_id>]` — delegates to `StudioApp.command_add_automation` (creates a private `curve` node and enforces non-overlapping automation bounds).
- `track.render <track_id> [mixer=<board_id>]` — delegates to `StudioApp.command_render_arrangement` (`render(Track, Mixer) -> Realization`) and selects the resulting mixed take.

### 2.2 Mixer & FX Rack Commands
- `mixer.create_channel <board_id> name=<str> [preset=<str>]` — delegates to `StudioApp.command_create_channel`.
- `mixer.delete_channel <channel_id>` — delegates to `StudioApp.command_delete_channel`.
- `mixer.set_gain <channel_or_board_id> <db>` — updates the node's upstream `gain_node_id` (`decimal`, clamped `-48..+12 dB`) when editable (else `payload["gain_db"]`), and updates `LiveAudioEngine` immediately.
- `mixer.set_pan <channel_id> <pan>` — updates the channel's upstream `pan_node_id` (`decimal`, clamped `-1.0..+1.0`) when editable, and updates `LiveAudioEngine` immediately.
- `mixer.toggle_mute <channel_id>` / `mixer.toggle_solo <channel_id>` — toggles `muted` / `solo` on `mix_channel` and pushes immediately to `LiveAudioEngine`.
- `fx.apply_preset <fx_chain_id> <preset>` — applies `FX_ROLE_PRESETS[preset]` to an editable `fx_chain`.
- `fx.toggle_module <fx_chain_id> idx=<int>` — toggles `enabled` on module `idx`.
- `fx.set_param <fx_chain_id> idx=<int> key=<str> value=<float>` — updates a numeric parameter on module `idx`.
- `mixer.bounce <board_id>` — delegates to `StudioApp.command_bounce_mix`.

---

## 3. UI Layout Contracts (`ui/gesso_app.py`)

### 3.1 `▤ Track` Kind Editor (`_render_track_editor`)
- **Toolbar (`y=84..118`)**: Track dropdown (`track_sel`), rename input (`track_rename`), `+ Track`, `+ Lane`, Take selector (`track_clip_src_sel`) + `+ Place Clip`, `+ Auto`, `▶ Play Track`, `✦ Render Mix`.
- **Multi-Lane GPU Timeline (`self._tr_rect`)**:
  - Header bar with bar count, clip count, and explicit `−`/`+` zoom buttons (`tr_px_per_beat`).
  - Left lane rail (`TR_LANE_W = 136 px`) displaying lane label + channel badge; clicking selects the active target lane.
  - Horizontally scrollable beat grid (`tr_left_beat`, `Shift+Wheel`/`dx` + bottom `track_hscroll` bar) with bar markers (`B1`, `B2`, ...).
  - Rendered clips with title, duration, and channel accent; left-drag moves clip across beats & lanes (`track.move_clip`); right-click clip opens `NodeContextMenu` on the clip's source node; `Delete`/`Backspace` deletes selected clip.
  - Rendered automation blocks with linear ramp preview; right-click opens `NodeContextMenu` on the `curve` node.
- **Bottom Arrangement Take Bar**: Shows latest mixed realization (`▶ Play Mix` + right-clickable node).

### 3.2 `⊞ Mixer` Kind Editor (`_render_mixer_editor`)
- Opens whenever `focal.kind` is `mix_board`, `mix_channel`, or `fx_chain` (pre-selecting the focused channel/FX chain).
- **Top Toolbar (`y=84..118`)**: Board dropdown, `+ Channel`, `▶ Play Track`, `✦ Render Track Mix`, `✦ Bounce Board`.
- **Upper Console Deck (~58% height)**:
  - Channel strips (`146 px` wide each) for `board.payload["channel_ids"]` plus a pinned **Master Bus** strip on the right.
  - Each strip contains: header (left-click selects for FX Rack; right-click opens `NodeContextMenu`), live stereo VU meter bar, draggable vertical GPU fader (`fader:<id>` HitRegion, `-48..+6 dB`), dB readout (right-clickable on `gain_node_id`), draggable horizontal pan bar (`pan:<id>` HitRegion, `-1..+1`), `M` / `S` toggle buttons, and send level readout.
- **Lower Horizontal FX Rack (~40% height)**:
  - Displays the selected channel's (or Master's) `fx_chain` node (header right-clickable for `NodeContextMenu`), Preset dropdown (`fx_preset_sel`), and horizontal signal-flow module cards (`HPF → EQ3 → Comp → Room / Limiter`).
  - Each module card provides an `ON` / `BYP` toggle button and primary-parameter `−` / `+` steppers.

---

## 4. Worked Examples (Test Plan)

1. **POS Example 1 (`BUG-026` Playhead Guard):** Focus `voice_vocal` (Voice Editor), start playback (`transport.play melody`) -> `_build_transport_overlay()` contains ONLY the Topbar meter and ZERO vertical cyan playhead rect over the Voice Editor; rotate to `phrase_piano` -> playhead draws inside `_pr_rect`; rotate to `track_song` -> playhead draws inside `_tr_rect`.
2. **POS Example 2 (Track Timeline Placement, Drag Move, Automation & Render Mix):** Render a guide take on `phrase_piano`, focus `track_song`, execute `track.add_clip` (and click `+ Place Clip`), drag clip horizontally by +2 beats via `ui.drag` -> `start_beat` persists in `studio.json`, add a fade-in automation curve (`track.add_auto`), start live multi-track playback (`transport.play track` -> non-silent PCM via `LiveAudioEngine`), and run `track.render track_song` -> derives a real mixed `realization` node. Dump `track_editor.png`.
3. **POS Example 3 (Mixer Fader/Pan Drag, Mute/Solo & Horizontal FX Rack):** Rotate Revolver to `⊞ Mixer` (`mix_master`), drag `ch_piano` vertical GPU fader down (`ui.drag`) -> upstream `gain_node_id` decimal decreases and `LiveAudioEngine` channel gain updates live; click `M` mute button -> `muted=True`; click `ch_vocal` strip -> bottom FX Rack switches to `Suomen Laulu FX`; toggle module 0 bypass and apply `warm_piano` preset -> persists to `studio.json`. Dump `mixer_editor.png`.
4. **NEG Example 4 (Overlapping Automation & Immutable/Invalid Guards):** Adding an overlapping automation block on the same `(channel, param)` raises/returns `ok=False` cleanly without leaving an orphan `curve` node; dragging fader on a derived/immutable gain node rejects cleanly without crashing UI.
