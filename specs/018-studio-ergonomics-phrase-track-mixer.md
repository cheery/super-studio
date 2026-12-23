# Spec 018: Studio Ergonomics Across Phrase, Track & Mixer (`WRK-022`)

- **Work Item:** `WRK-022`
- **Status:** Verified (shipped)
- **Seams:** `ui/commands.py` ↔ `ui/gesso_app.py` ↔ `engine/mixer_dsp.py` ↔ `engine/live_audio.py` ↔ `engine/audio_io.py`
- **Invariants Preserved:** `core/` remains 100% pure Python (`G06-core-boundary`); every edit compiles to a canonical `CommandBus` command with atomic Undo/Redo; live audio stays zero-GIL in C (`host.c`).

---

## 1. Pillar 1 — Phrase Composing Ergonomics (`♪ Phrase`)

### Commands (`ui/commands.py`)
- `phrase.set_bars <phrase_id> <bars>` — updates `length_bars` (clamped `1..64`).
- `note.move_many <phrase_id> indices=0,1,2 dbeat=<float> dpitch=<int>` — moves a group of notes atomically in 1 Undo step (clamping `start_beat >= 0`, `0 <= pitch <= 127`).
- `note.delete_many <phrase_id> indices=0,1,2` — deletes multiple notes atomically in 1 Undo step.
- `note.transpose <phrase_id> semitones=<int> [indices=0,1,2]` — transposes selected notes (or all notes when `indices` omitted) in place on an editable phrase (`0..127`).
- `note.paste <phrase_id> notes_json=<json> [offset_beat=0]` — appends pasted/duplicated notes atomically in 1 Undo step and returns their new indices.

### UI Interactions (`ui/gesso_app.py`)
- `Shift + Left-Click` on a note toggles it in `selected_note_indices: set[int]`.
- `Shift + Left-Drag` on empty Piano Roll grid draws a marquee selection box selecting all intersecting notes.
- `Ctrl + A` selects all notes; `Ctrl + C` copies selected notes; `Ctrl + V` pastes after selection; `Ctrl + D` duplicates selected notes immediately after their span.
- Dragging any selected note moves the entire selection group together (`note.move_many`).
- `Shift + Up/Down` transposes selected (or all) notes `±12` semitones; `Alt + Up/Down` transposes `±1` semitone; Piano Roll header also offers compact `-8va`, `+8va`, and `−`/`+` bar-length controls.

---

## 2. Pillar 2 — Track Arrangement & Live Automation (`▤ Track`)

### Commands (`ui/commands.py`)
- `track.set_bars <track_id> <bars>` — updates `length_bars` (clamped `1..128`).
- `track.delete_auto <track_id> auto_id=<id>` — removes an automation block from `track.payload["automations"]` (and deletes its private unnamed orphan `curve` node if unreferenced).

### Live Gestate Automation & Waveforms (`ui/gesso_app.py`)
- `_sync_audio_for_track()` evaluates every automation `curve` on the active track via `engine.mixer_dsp.evaluate_automation_samples()` into per-frame float32 `auto_gain` (linear multiplier from dB) and `auto_pan` arrays passed directly into `LiveAudioEngine.publish_scene(channels=...)`.
- Clips render cached 48-bin peak waveform silhouettes inside each clip block (computed once per `audio_sha256`).
- Clicking an automation block selects it (`_tr_selected_auto_id`), drawing a true sloped `v0 → v1` ramp indicator; `Delete`/`Backspace` deletes the selected clip OR selected automation block; `Ctrl + D` duplicates the selected clip immediately after its end beat.
- Timeline header provides `−`/`+` bar-length buttons alongside `−`/`+` zoom buttons.

---

## 3. Pillar 3 — Mixer Sends, Multi-Knob FX Rack & Master Export (`⊞ Mixer`)

### Commands (`ui/commands.py`)
- `mixer.set_send <channel_id> send_id=<id> level=<float>` — updates the send's upstream `level_node_id` (clamped `0.0..1.5`, rejecting cleanly if derived/immutable).
- `fx.add_module <fx_chain_id> type=<hpf|eq3|comp|drive|chorus|delay|room|limiter>` — appends a module with sensible studio defaults to an editable `fx_chain`.
- `fx.remove_module <fx_chain_id> idx=<int>` — removes module `idx` from an editable `fx_chain`.
- `export.master [path=<wav_path>] [track=<tid>] [mixer=<bid>]` — renders/reuses the active Track × Master MixBoard (or active realization fallback), measures peak dBFS & integrated RMS dB, writes a 48 kHz stereo PCM `.wav` to `path` (default `<project_dir>/exports/<project>_master.wav`), and returns `{path, duration_sec, peak_dbfs, rms_db}`.

### UI Interactions (`ui/gesso_app.py`)
- Channel strips display draggable Send level mini-bars (`send:<ch_id>:<send_id>`) below `M`/`S` (right-click opens `NodeContextMenu` on `level_node_id`).
- Bottom Horizontal FX Rack renders **multi-knob rows** per module (`EQ3`: low/mid/high dB; `Comp`: threshold/ratio; `Room`: wet/decay; `Delay`: wet/time/feedback; `HPF`: freq; `Drive`: amount/tone; `Chorus`: wet/rate; `Limiter`: ceiling), plus `+ FX` adder (`fx_add_sel` + `+ Add`) and per-module `×` remove button.
- Mixer toolbar includes `⬇ Export` button triggering `export.master` and displaying the exported filename + peak/RMS readout.

---

## 4. Worked Examples (Test Plan)

1. **POS Example 1 (Phrase Multi-Select, Group Drag, Copy/Paste/Duplicate, Transpose & Bars):** Create a 2-note phrase, `Ctrl+A` selects both, `Shift+Up` transposes both `+12st`, `Ctrl+D` duplicates them (`2 -> 4` notes), `phrase.set_bars` updates `4 -> 8` bars, `Shift+Drag` marquee selects a subset, and `Delete` removes them in 1 Undo step (`Ctrl+Z` restores all deleted notes at once!).
2. **POS Example 2 (Track Live Automation in Gestate, Waveforms, Clip Duplicate & Auto Delete):** Place a piano guide take on `track_song`, add a `-48 dB -> 0 dB` fade-in automation curve on `piano`, start `transport.play track` -> early frames (`0..0.15s`) have significantly lower RMS than later frames (`1.0..1.5s`) proving live zero-GIL Gestate automation! Duplicate clip via `Ctrl+D` (`1 -> 2` clips), delete automation via `track.delete_auto`, resize track `8 -> 12` bars.
3. **POS Example 3 (Mixer Send Drag, Multi-Knob FX Add/Edit/Remove & Master WAV Export):** Open Mixer, drag `ch_piano` Send slider (`s_room`) -> `level_node_id` updates cleanly; add a `room` module to `ch_vocal`'s FX Rack (`fx.add_module`), tweak `wet` & `decay_sec` (`fx.set_param`), remove it (`fx.remove_module`); run `export.master` -> writes a valid non-silent 48 kHz stereo `.wav` on disk with `peak_dbfs` & `rms_db` metrics!
4. **NEG Example 4 (Bounds & Immutable Guards):** `phrase.set_bars` rejects `0` or `999`; `fx.add_module` rejects unknown type `"kazoo"`; `mixer.set_send` rejects when `level_node_id` is derived/immutable.
