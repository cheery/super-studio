# Engineering Journal (`JOURNAL.md`)

> Rolling newest-first handoff log (`<= 10` entries, enforced by `tools/gate.py`). Settled decisions (`DEC-NNN`) include `Why:`, `Rejected:`, and `Reversibility:`. Never duplicate `git log`.

## 2026-12-21 — Session 021: Ship `WRK-022` Studio Ergonomics Across Phrase (`WRK-015`), Track Live Automation & Waveforms, and Mixer Sends / Multi-Knob FX / Master WAV Export (`SPEC-018`)

### Decisions

- **DEC-029**: Evaluate Track `curve` automation nodes directly into Gestate's per-frame C `auto_gain` (relative linear multiplier `10^((curve_db - base_db)/20)`) and `auto_pan` (additive offset `curve_pan - base_pan`) buffers inside `GessoStudioApp._sync_audio_for_track()` using `engine.mixer_dsp.evaluate_automation_samples()`.
  - **Why:** Reuses the exact offline automation evaluator already powering `render(Track, Mixer)` while composing multiplicatively/additively with live `< 10 ms` C fader/pan drags in `studio_audio_slots.c` — so fade-ins and pan sweeps are audible live on `Space` with zero Python in the audio callback.
  - **Rejected:** Re-rendering full mix WAVs on every automation edit or leaving automation silent during live playback.
  - **Reversibility:** High (pure scene-publish wiring in `ui/gesso_app.py`; zero changes to `core/` or `studio_audio_slots.c`).

### Kaizen

- **Learned:** Reading `engine/native/studio_audio_slots.c` lines 302–313 before wiring live automation avoided a double-gain mistake (`auto_gain` multiplies `ch->smooth_gain` and `auto_pan` adds to `ch->smooth_pan`), letting live automation curves and live console faders compose naturally on the very first run.
- **Mistakes & mechanism:** None in this slice — all 4 `SPEC-018` headless tests passed on the first run (`4.47 s`), including real C PCM RMS verification (`late_rms > early_rms * 6.0`), and golden PNGs (`track_ergonomics.png`, `mixer_ergonomics.png`) confirmed zero clipping or overlap across all 4 FX cards and Send bars.
- **Next:** Live Wayland dogfooding of multi-note Phrase editing, live Track automation + waveforms, and Mixer Sends / multi-knob FX / `⬇ Export WAV` on `/tmp/super-studio-gesso-test`!

## 2026-12-21 — Session 020: Ship `WRK-021` GPU Track Arrangement Timeline (`▤ Track`), Mixer Console + Bottom FX Rack (`⊞ Mixer`), Live Multi-Track Gestate Playback & Playhead Guard (`BUG-026`)

### Decisions

- **DEC-028**: Implement the remaining two Revolver chambers — **`▤ Track` Arrangement Timeline** (`_render_track_editor`) and **`⊞ Mixer` Console + Bottom Horizontal FX Rack** (`_render_mixer_editor`, unified across `mix_board`, `mix_channel`, and `fx_chain` focal kinds) — directly inside `ui/gesso_app.py` and `ui/commands.py` (`specs/017-track-timeline-and-mixer-editors.md`), wired to Gestate `LiveAudioEngine` for zero-GIL multi-track playback and `< 10 ms` live fader/pan/mute/solo control writes.
  - **Why:** Completes the full Compose → Voice/Clone → Render → Arrange → Mix & FX workflow natively inside the Revolver-First Gesso UI with zero browser/DOM code, while preserving universal right-click `NodeContextMenu` on clips, automation curves, channels, gain/pan decimal nodes, and FX chains.
  - **Rejected:** Leaving Track/Mixer in the legacy HTML UI or splitting `mix_channel`/`fx_chain` into separate dead-end pages that hide the surrounding console context.
  - **Reversibility:** High (every gesture executes through typed `track.*`/`mixer.*`/`fx.*` `CommandBus` verbs over existing `StudioApp` primitives).

### Kaizen

- **Learned:** Scoping transport and render overlays strictly by `focal.kind` (`BUG-026`: Piano Roll playhead only on `phrase`, Track playhead only on `track`, live VU meters only on Mixer) prevents overlay leakage across Revolver rotations cleanly.
- **Mistakes & mechanism:** Initially wrote `"muted"` instead of canonical `"mute"` (matching `core/kinds.py:_normalize_mix_channel`) in `mixer.toggle_mute` -> caught immediately by the `ProvenanceGraph.load_json()` round-trip assertion in `test_spec017_example_3`, fixed across `ui/commands.py` and `ui/gesso_app.py`, visually verified `track_editor.png` and `mixer_editor.png`, and confirmed `63 passed` + `tools/gate.py` 7/7 green.
- **Next:** Live Wayland dogfooding of the full 5-chamber Revolver DAW (`Phrase` → `Voice` → `Take` → `Track` → `Mixer + FX Rack`) on `/tmp/super-studio-gesso-test`, commit `WRK-021`, then tackle Composer Phrase Ergonomics (`WRK-015`: multi-select, copy/paste, octave transpose, chord palette) or next-gen audio features!

## 2026-12-21 — Session 019: Ship `WRK-019` Revolver Selection & Kind Editors (`SPEC-016`), `WRK-020` Revolver-First DAG Outliner & Local Lineage, `BUG-022..025` & Engine→Role Auto-Forcing

### Decisions

- **DEC-026**: Replace fixed "lens tabs" and scattered `selected_*_id` fields with the **Revolver Selection** model (`focal_node_id` + `selection_by_kind: dict[str, str]`, `specs/016-revolver-selection-and-kind-editors.md`), launching directly into Revolver-First editing (`initial_view="editor"`) paired with a collapsible `192 px` scrollable **DAG Outliner Rail** (`☰ DAG` / `Ctrl+B`) and replacing the full-project Canvas wall with a scoped **Local Lineage View** (`☍ Lineage` + `Full Graph` toggle).
  - **Why:** Eliminates multi-tab friction and the unwieldy full-graph canvas wall while giving every Kind Editor implicit cross-kind context (Phrase Editor renders against the chambered Voice; Voice Editor test-renders against the chambered Phrase; Outliner gives instant 1-click navigation + universal right-click menus across every node).
  - **Rejected:** Launching onto an unmanageable full-project node canvas or rebuilding a disconnected 5-tab navigation shell.
  - **Reversibility:** High (backward-compatible `selected_*_id` properties sit over `focal_node_id` + `selection_by_kind`; `Full Graph` toggle restores the whole DAG view in 1 click).
- **DEC-027**: Order the Voice Editor **`Engine → Instrument/Model → Role`** and auto-force `Role` (`forced_role_for_engine` in `ui/commands.py`) whenever the engine/model makes it obvious (`finnish_svs` → `vocal`, `stem_synth` → `instrument`, `acestep` `stage5`/`stage2` → `vocal`/`instrument`; `guide_synth` unlocked), storing Stem Synth instrument selection in `default_params["instrument"]` against `model_ref="stem_synth_v1"`.
  - **Why:** Putting `Role` above `Engine` inverted causality and let users put voices into contradictory states (or write instrument names like `"cello"` into `model_ref`, breaking checkpoint resolution — `BUG-025`).
  - **Rejected:** Keeping free-form `Role` tabs above `Engine` or overloading `model_ref` with Stem Synth instrument classes.
  - **Reversibility:** High (pure UI + command-layer normalization, plus backward-compatible fallback in `engine/stem_engine.py`).

### Kaizen

- **Learned:** (1) Live Wayland dogfooding surfaced real ergonomic gaps invisible in unit tests (`BUG-022` `TextArea` right-click coverage, `BUG-023` non-wheel hit regions blocking wheel-capturing containers in `~/gesso`, `BUG-024` Piano Roll horizontal scroll + scrollbar, `BUG-025` Stem Synth `model_ref` vs `default_params["instrument"]`, and mouse-drag/double/triple-click text selection in Gesso). (2) Always visually inspect golden PNGs for glyph coverage — catching the `🔒` tofu glyph in `voice_editor_stem.png` took 2 seconds and replaced it cleanly with `◆`.
- **Mistakes & mechanism:** Initially wrote Stem Synth instrument names into `voice.payload["model_ref"]` in `ui/gesso_app.py` and `ui/commands.py` instead of `model_ref="stem_synth_v1"` + `default_params["instrument"]` -> fixed in both UI/commands and added legacy fallback in `engine/stem_engine.py`, verified with a real Arc XPU render on a copy of `/tmp/super-studio-gesso-test` (`oct_fold=0.9685` in `6.4 s`) plus `test_bug025_stem_synth_model_ref_and_engine_forces_role` (`59 passed`, `tools/gate.py` 7/7 green).
- **Next:** Dogfood the updated Revolver-First Voice + Piano Roll workflow live, then build the GPU **Track Arrangement Timeline** and **Mixer + FX Rack** directly inside the Revolver Editor dispatch!

## 2026-12-21 — Session 018: Ship `WRK-018` Command-Oriented Canvas-First DAG UI, Universal Right-Click `NodeContextMenu` & `Mutable → Derived` Replacement (`SPEC-015`)

### Decisions

- **DEC-024**: Add atomic **`ProvenanceGraph.replace_node(old_id, new_id, *, delete_old=False, exclude_ids=())`** in `core/graph.py` (paired with `rewrite_structural_refs` in `core/kinds.py` and pure-Python `decimal.transform` / `phrase.transpose` live derivations in `engine/runner.py`) as the exact inverse of `thaw()`.
  - **Why:** Users start by typing a concrete number (`120` BPM) or drawing a melody, and later want to upgrade that node in place to a live formula (`× 0.5`, `+ 10`, `phrase.transpose -12`) without manually rewiring downstream tags, clips, or derivations. Preserving recorded `recipe_hash` on rewritten downstream `Derivation`s makes transitive staleness fire automatically, while pre-commit 3-color DFS rejects cycles (`CycleError`) with zero partial mutation (`exclude_ids=(derived.id,)` enables acyclic `old -> derived -> downstream` self-wrapping for "Derive & Replace").
  - **Rejected:** Mutating a source node's `origin` in place (breaks node-ID immutability and confuses Undo/history) or forcing users to rebind tags and downstream inputs manually after deriving.
  - **Reversibility:** High (`replace_node` is a single undoable DAG primitive and purely additive).
- **DEC-025**: Route every Gesso studio UI gesture through a single typed 1-line command bus (**`ui/commands.py`**, `.ss` transcript export & deterministic replay) and replace the separate `"5 · Provenance Graph"` tab with a **Canvas-First DAG home** + **Focused Editor with Provenance Breadcrumb Bar** + **Universal Right-Click `NodeContextMenu`** (`ui/gesso_app.py`).
  - **Why:** Treating the live DAG canvas as home (and keeping clickable/right-clickable upstream→active→downstream breadcrumb chips + right-click `NodeContextMenu` on `#bpm`, `#key`, Phrase, Voice, Lyrics, Take, and Canvas cards) makes provenance a first-class creative tool instead of a hidden debug screen, while compiling every gesture into a parseable 1-line command gives users a live Command Bar, transparent `.ss` GUI transcripts, and replayable regression tests.
  - **Rejected:** Keeping provenance isolated in a 5th tab or wiring UI buttons directly to ad-hoc controller calls without a unified command log.
  - **Reversibility:** High (every view action is a thin `CommandBus` verb; `initial_view="editor"` or mode switcher still enters the focused editor in one click).

### Kaizen

- **Learned:** (1) Checking `gesso/crates/gesso-window/src/notebook.rs` before implementing right-click menus immediately clarified Gesso v3's exact z-order & hit-testing (`Left` hits widgets first, `Right` falls through to `hit_regions` cleanly, and rendering context-menu items as real `nb.button`s with occlusion skipping for underlying widgets + a catch-all `ctx_backdrop` hit region gives native hover highlights and zero bleed-through with zero Rust changes). (2) Visual inspection of the 3 headless golden PNGs (`canvas_home.png`, `node_context_menu.png`, `focused_composer.png`) immediately caught 3 real layout defects that assertions missed: `MINIMAP` overlapping the Canvas bottom Command Bar's `Run`/`Log` buttons, multi-subcolumn Canvas cards overlapping adjacent depth columns, and long derived phrase names wrapping inside the 28px dropdown.
- **Mistakes & mechanism:** First `canvas_home.png` placed `col * 370 + sub_col * 330` (causing `col=0, sub_col=1` to collide with `col=1`) and ran the bottom Command Bar across the full viewport width right under Gesso's bottom-right `MINIMAP` -> fixed both via cumulative column width offsets and `right_pad = 244.0` on Canvas view, truncated dropdown display labels cleanly, re-ran `46 passed in 3.76s`, and re-inspected all 3 golden PNGs to confirm zero overlap/clipping (`tools/gate.py` 7/7 green).
- **Next:** Henri live-tests `python3 -m ui --gesso --project /tmp/super-studio-gesso-test` on Wayland to evaluate Canvas-First + Universal Right-Click `NodeContextMenu` + Command Bar + smooth Piano Roll scroll/zoom feel before porting Voices, Tracks & Automation, and Mixer + FX Rack.

## 2026-12-21 — Session 017: Ship Gesso `SPEC-020` (Phase 0 Protocol v3 + `HeadlessSession`), Gestate Zero-GIL Audio (`WRK-017-p1`) & Gesso Studio Phase 2 Vertical Slice (`WRK-017-p2`)

### Decisions

- **DEC-022**: Adopt **Gesso Protocol v3 (`~/gesso/specs/020-interactive-app-surface-and-headless-session.md`) + Gestate's zero-GIL C audio host (`~/gestate/gestate/host.c`)** as the foundation for Super Studio's native, headlessly-testable Studio UI (`specs/014-gesso-studio-ui-and-gestate-audio.md`), keeping `core/` strictly pure Python and combining `StemMixerSlot` (32 stereo channels, smoothed fader/pan/mute/solo, per-frame automation, 40 ms `publish()` crossfade, per-channel & master Peak/RMS/8-band meters) and `AuditionSynthSlot` (16-voice scheduled melody + lock-free SPSC audition ring while paused) into one `host.c`-compatible C slot (`engine/native/studio_audio_slots.c` + `engine/live_audio.py`).
  - **Why:** Eliminates the entire class of HTML/DOM focus & drag bugs (`BUG-003`, `BUG-004`, `BUG-012`, `BUG-013`, `BUG-017`) and JS WebAudio vs. Python DSP drift (`BUG-009`) while unlocking deterministic display-free UI testing (`gesso.HeadlessSession` under `WAYLAND_DISPLAY="" DISPLAY=""`) AND sample-exact audio output testing (`fill()` + `GESTATE_HOST_TAP`) with zero Python/GIL in the audio callback.
  - **Rejected:** Rebuilding a flexbox/DOM engine inside Gesso (violates Gesso's Charter) or rewriting a new Linux audio host from scratch when `~/gestate/gestate/host.c` already provides lock-free crossfading, ALSA + pipe fallback, transport hold-while-sounding, metering, and `GESTATE_HOST_TAP`.
  - **Reversibility:** High (legacy `ui/server.py` + `ui/static/` remain untouched during incremental Phase 2–3 cutover; `engine/live_audio.py` and `ui/gesso_app.py` are purely additive).
- **DEC-023**: Drive `ui/gesso_app.py` (`python3 -m ui --gesso`) directly in-process over `StudioApp` (reusing all canonical `ProvenanceGraph` / `StudioRunner` / BPM / seed-isolation / Undo-Redo logic with zero localhost HTTP marshaling) and ship Phase 2 as a verified 2-lens vertical slice (**Topbar + Lens 1 Composer Piano Roll & Finnish Lyrics + Lens 5 Provenance Graph**).
  - **Why:** Reusing `StudioApp` directly prevents duplicating backend state/validation logic while letting us prove end-to-end `HeadlessSession` UI testing, visual quality, and live Wayland ergonomics on the two richest lenses before porting Lenses 2/3/4.
  - **Rejected:** Rewriting `StudioApp` from scratch for Gesso or porting all 5 lenses in one big-bang PR before verifying real pixel output and mouse feel.
  - **Reversibility:** High (`python3 -m ui` continues serving the legacy web UI while `--gesso` launches the native studio).

### Kaizen

- **Learned:** (1) Compiling `~/gestate/gestate/host.c` + `engine/native/studio_audio_slots.c` with a load-time `sizeof(studio_control_block)` ABI check worked on the first try, and `host.c`'s `advancing=0, playing=1` mode paired with a lock-free SPSC audition ring makes Piano Roll note auditioning work effortlessly while paused. (2) Running `gesso.HeadlessSession` on `ui/gesso_app.py` immediately paid for itself: it caught a real runtime `AttributeError` (`Color.rgba` vs `Color(r,g,b,a)`) in 1.8 seconds without a display, AND visually inspecting the rendered golden PNGs caught 5 visual polish issues (color emoji tofu boxes `🎲`/`🧹`/`🗑`, `✦ Render` button width wrapping, `overflow_warning` badge status match, `Node Inspector` overlapping the bottom-right `MINIMAP`, and card height clipping) that automated assertions alone wouldn't catch.
- **Mistakes & mechanism:** Used `Color.rgba(...)` (Rust API spelling) instead of Python `Color(r, g, b, a)`, color emoji glyphs not present in bundled `DejaVuSans`, and full-height right `Node Inspector` intersecting `MINIMAP` -> fixed all of them, re-ran `tests/test_gesso_studio_headless.py` + `tests/test_live_audio.py` (`8 passed in 3.27s`), re-verified both golden PNGs visually, and confirmed `tools/gate.py` 7/7 green.
- **Next:** Dogfood `python3 -m ui --gesso` interactively on Wayland (check real piano-roll drag/audition feel + ALSA/PipeWire latency), then execute `SPEC-014` Phase 3 (port **Lens 2 Voices + `file_drop`**, **Lens 3 Tracks & Automation**, and **Lens 4 Mixer + FX Rack**).

## 2026-12-20 — Session 016: Ship `WRK-011` (~5.75M Flow-Matching Neural Gesture Controller for `gestate` & Synths), Fix `BUG-016` & `BUG-017`, Voice Upload UI, *Revontulten Kammari* & *Varjojen Katedraali*

### Decisions

- **DEC-021**: Isolate human musical phrasing into a **synth-agnostic 6-channel 100 Hz continuous control schema (`super-studio-gesture/v1`)** (`pitch_dev_cents, amplitude, brightness, noisiness, onset_impulse, voicing` + continuous `f0_hz`, exported to `.gesture.json`, `.csv`, 6-ch `float32` CV `.wav`, `.npz`, and thin Douglas-Peucker `List Envelope` `.ges` adapters) predicted jointly by a **`5.75M` OT-CFM `GestureFlowModel`** (`engine/{gesture_schema,gesture_model,gesture_engine}.py`, `specs/012-neural-gesture-controller.md`).
  - **Why:** Training one compact flow model on ~6,400 real solo performance segments (`URMP` + `GTSinger` + monophonic `Slakh2100`, `step 6k` `best/model.pt`, `val_loss=0.1270`, `vib_std=42.0c vs GT 44.0c`, `amp_rng=0.946 vs GT 0.945`) captures coupled physical performance cues (bow swell + brightness bloom + delayed vibrato + rosin/breath noise) in `238 ms` / 10s on local Arc XPU, transforming simple 10-line `gestate` oscillators (`saw`/`sine` + `bandpassSvf` + `white`) into expressive solo violin, flute, and horn performances without locking the model to any single synth DSL.
  - **Rejected:** Hardcoding a `gestate`-only model output format (limits reuse across DAW CV, MPE, and Super Studio automation curves) or independent per-channel regressors (loses coupled swell↔brightness↔vibrato physics).
  - **Reversibility:** High (`models/gesture_controller_v1.pt` is a standalone 46 MB local checkpoint; all 5 serializers share `GestureStream`).

### Kaizen

- **Learned:** (1) Ear-checking real user voice recordings revealed three huge acoustic wins: peak-normalizing quiet mic refs to `-1 dBFS` (`BUG-016`), carving `180 Hz` out of backing instruments + adding `5.5 kHz` air (`deep_baritone_vocal` preset) to keep soothing baritone warmth while clarifying Finnish consonants, and dropping a gritty vocal reference (`henri_vocal_gritty.wav`) down into `D2–Bb2` (`73–116 Hz`) so SVS 2.0 naturally produces organic basso-profundo doom vocal fry with crystal-clear Finnish (*Varjojen Katedraali*, built from Henri's own `/tmp/oma-biisi` UI riff!). (2) Pure 100% `Stem Synth v1` instrumental chamber showcase (*Revontulten Kammari*, 7 instruments: `Woodwind 99.1%`, `Violin 99.0%`, `Cello 92.6%`) confirmed studio-grade acoustic intonation and dynamics locally in `< 1.2 GB` VRAM. (3) Vectorizing `extract_physical_gestures` (batched `np.fft.rfft`) + GPU `torchaudio.functional.resample` + `max_segs=5` accelerated Modal gesture caching by >10× (~4 min vs >40 min).
- **Mistakes & mechanism:** First interactive UI composing session (`/tmp/oma-biisi`) immediately caught `BUG-017` (`app.js` read nonexistent `state.serverState?.voice_library` instead of `state.data`, Piano Roll stopped at `C3=48`, and `editingInComposer` skipped `drawPianoRoll()`) -> logged & fixed all three in `BUGS.md`, added 1-click `+ Upload WAV/FLAC` voice library upload in `ui/server.py` + `app.js`, and added `deep_baritone_vocal` & `gritty_baritone_vocal` presets in `engine/mixer_dsp.py` (`108 passed`, `node --check` OK, `tools/gate.py` 7/7 + `--self-test` green).
- **Next:** Ear-check the 3-instrument `step 6k` Gestate showcase (`/tmp/gestate-gesture-6k/`), optionally wire live `GestureController` export into Super Studio's `curve` automation nodes or `gestate` workbench, and plan `WRK-007-full` (cross-element context conditioning + drums) for next month.

## 2026-12-20 — Session 015: Ship `WRK-006` v2 (Human-Singing Fine-Tune + Flow-Matching Expression), Seamless Transitions, `BUG-015` Fix, Voice Library & `WRK-007-light` (58.5M Polyphonic Stem Synth)

### Decisions

- **DEC-019**: Fine-tune `finnish_svs_v2` (78.9M, initialized from `v1 step 35k`) on a stratified mix of `44%` Finnish Stage 5 singing + `31%` real 48 kHz studio singing (`GTSinger`: 1,770 clips across EN/IT/DE/ES, excluding `Paired_Speech_Group` and `Pharyngeal`, with foreign phonemes mapped to `<pad>` and zeroed out via `loss_mask=0`) + `25%` Finnish HQ speech, paired with a **`7.4M` OT-CFM `FlowF0ExpressionPredictor` + `2.0M` beat-locked `FlowDurationPredictor`** (`engine/svs_flow_expression.py`, `specs/010-svs-v2-human-singing-and-flow-expression.md`).
  - **Why:** Real cross-lingual studio singing lowered Finnish validation loss to a new record (`0.1958 → 0.1913` in 28 min / ~$0.93) without polluting Finnish articulation, while OT-CFM F0 expression replaced L1 flat averages with coherent 5–7 Hz vibrato and onset scoops (`97.00%` exact pitch, `10–14c` median error). User ear-check on *Yön Kirkas Kaiku*: **better than 4B ACE-Step XL**.
  - **Rejected:** Expanding `FINNISH_IPA_VOCAB` with foreign phonemes (breaks `v1` weight compatibility) or keeping L1 pitch regression (collapses stochastic vibrato to zero).
  - **Reversibility:** High (`finnish_svs_v2` is now `DEFAULT_SVS_MODEL_REF`, while `v1` and `"learned"`/`"humanize"`/`"strict"` remain selectable).
- **DEC-020**: Ship `WRK-007-light` as a **58.5M polyphonic 88-key MIDI-to-Stem Flow-Matching DiT** (`engine/{stem_planner,stem_model,stem_worker,stem_engine}.py`, `specs/011-lightweight-midi-stem-synth.md`) reusing BigVGAN-v2 44.1 kHz / 128-mel and trained on **24,136** dry MIDI-aligned studio segments (`slakh2100/train` + `urmp`, 12 pitched classes, 25k steps on L40S ≈ ~$1.82, `best_val_loss=0.1163`).
  - **Why:** Fits in `< 1.2 GB` VRAM concurrently alongside `finnish_svs_v2`, delivers expressive unmastered acoustic dynamics (`piano chroma=0.972–0.985`, `acoustic_guitar=0.957`, `bass=0.924`) without 4B pop-compression caricature, and renders long-form stems seamlessly with native `tail_sec` overhangs.
  - **Rejected:** Running 4B ACE-Step for dry solo instruments (`~16 GB` VRAM blocks concurrent SVS under `T06` and bakes in commercial pop-mix compression).
  - **Reversibility:** High (`stem_synth` is a pluggable `AudioEngine` alongside `acestep`, `finnish_svs`, and `guide_synth`).

### Kaizen

- **Learned:** (1) Linear streaming via Modal Python SDK (`modal.Volume.from_name(...).read_file(...)`) downloads 315 MB checkpoints cleanly in **21–28 s** with zero chunk corruption (vs. `modal volume get` stalling 13–15+ min on the last 8 MB). (2) Adding `tail_sec` release overhang + smooth half-cosine fades + section-length 12-bar clips completely eliminated section-boundary chops, and passing `routed_buffers` into `_resolve_sidechain_buffers` unlocked vocal-driven sidechain ducking on decoupled `Track × Mixer` arrangements. (3) Total Modal spend across `WRK-005a/b`, `WRK-006 v1+v2`, and `WRK-007-light` was **~$10.90** out of the $30/mo Starter credit — leaving ~$19 untouched while delivering 100% local Super-Instrument 2.0 songs (*Yön Kirkas Kaiku*, *Ruudun Valossa*, *Keinotekoinen Blues* using Henri's own `henri_vocal.wav` baritone!).
- **Mistakes & mechanism:** Discovered `BUG-015` (`core/kinds.py:_normalize_voice` silently stripped `reference_audio_path` and `StudioRunner._resolve_timbre_ref_path` ignored it) and `BUG-016` (`svs_worker.py` / `stem_worker.py` only attenuated reference clips when `peak > 0.95` instead of peak-normalizing quiet user/studio mic recordings up to the training target `0.89`, muddying zero-shot timbre cloning) -> logged & fixed both in `BUGS.md`, extracted shared `prepare_reference_mono()` in `engine/audio_io.py`, added `test_bug015_*` and `test_bug016_*` (`104 passed`, `tools/gate.py` 7/7 + `--self-test` green), and ear-verified clear re-renders of *Keinotekoinen Blues* and *Ruudun Valossa* on `henri_vocal.wav`.
- **Next:** Ear-check Henri's two personal 100% Super-Instrument 2.0 songs (*Ruudun Valossa* and *Keinotekoinen Blues*), explore a lightweight `gestate` Flow-Expression-to-CV control-signal bridge (`pitch_dev`, `amp_env`, `brightness`, `breathiness`), and plan `WRK-007-full` (cross-element context conditioning + drums) for next month.

## 2026-12-20 — Session 014: Train 40k `finnish_svs_v1` (78.9M) + 612k Pitch-Expression Predictor, Fix `BUG-014`, Ship Local SVS/SVC Engine & 2-Minute Showcase Generator

### Decisions

- **DEC-018**: Ship three selectable expression modes inside `FinnishSVSEngine` (`engine/svs_engine.py`, `engine/svs_worker.py`) — `humanize` (phoneme-class durations, 62/38 diphthongs, onset scoops, organic vibrato in `engine/svs_planner.py`), `learned` (612k-param `SingingExpressionPredictor` in `engine/svs_expression.py` trained on our 1,129 distilled singing clips in 75 s for ~$0.015), and `svc` (zero-shot voice conversion via `source_vocal_path` + `MMS_FA` + `torchfcpe`) — alongside `tools/generate_svs_showcase.py` for reproducible 2-minute A/B projects (`SVS 2.0` vs. `ACE-Step Stage 5`).
  - **Why:** Mid-run ear-checks at 5k/10k/15k/20k revealed that while the 78.9M acoustic model locked dry timbre and `96%+` exact pitch, strict MIDI grids sounded mechanically paced; separating expression from the acoustic DiT lets composers pick rule-based humanization, learned singing bends, or their own hummed SVC phrasing on the exact same model weights with zero retraining.
  - **Rejected:** Retraining the 78.9M acoustic DiT from scratch every time phrasing/rubato rules are tuned (wastes GPU hours and couples musical taste to acoustic weights).
  - **Reversibility:** High (all three modes are runtime `Voice.default_params` options; `models/finnish_svs_v1.pt` and `models/finnish_svs_expr_v1.pt` are independently swappable).

### Kaizen

- **Learned:** Downloading & ear-checking live 5k/10k/15k/20k checkpoints mid-training caught `BUG-014` (post-coda onsets crushed to 12–23 ms in `svs_planner.py` — fixing it instantly slashed step-15k mean CER from `22.1%` → `12.6%` with zero retraining) and confirmed the full 40k run (`1h 49m` on `L40S`, ~$3.63) reached **`mean_cer = 8.12%`** (`kaunis_yö_alto = 4.0%`, `katkarapu_soprano = 8.96%`, `musta_joulu = 11.39%`, held-out GT timing `0%` CER) and **`96.19%` exact pitch** with **`0.8–2.5 s`** render latency. Ear-checks also confirmed `v1`'s clean dry stems vs. 4B ACE-Step, while identifying a slight "spoken" timbre edge because `v1` trained on 83% speech + 17% synthetic singing and 0% real human singing (`GTSinger`).
- **Mistakes & mechanism:** Early `svs_planner.py` onset anticipation fell back to a 15 ms stub whenever a syllable followed a coda consonant (`BUG-014`), and `best/model.pt` inside the live container used the pre-fix planner's CER -> added regression test `test_bug014_coda_followed_by_onset_never_crushes_consonants`, verified `step_035000.pt` vs. `step_040000.pt` with the fixed `learned` planner (`8.65%` vs. `8.12%` CER), and downloaded `step_040000.pt` to `./models/finnish_svs_v1.pt` (`16 passed`, `node --check` OK, `tools/gate.py` 7/7 + `--self-test` green).
- **Next:** Ear-check `step 40,000` FLACs (`./eval_svs_v1_40k_learned/`) and render *"Yön Kirkas Kaiku"* via `tools/generate_svs_showcase.py --render ab --bounce`; optionally run a short `v2` musicality fine-tune (~45 min, ~$1.50) mixing 50% real 48 kHz human singing (`/vol/gtsinger`) + 35% Finnish gold singing + 15% Finnish speech to eliminate the slight spoken edge and close `WRK-006`.

## 2026-12-20 — Session 013: Ship `WRK-005b` Stage 5 Finnish Singing Distillation (1,129 Clips, 3.25 h, 1.44% CER) & Approve/Build `WRK-006` ~78.9M SVS Core

### Decisions

- **DEC-017**: Build `WRK-006` as a unified **~78.9M Conditional Flow-Matching hybrid ConvNeXt+RoPE DiT** (`engine/svs_model.py`, `d_model=512`, `n_layers=14`, SwiGLU, bottlenecked AdaLN-Zero) with built-in zero-shot reference timbre conditioning (global AdaLN vector + 16-token Perceiver cross-attention) targeting frozen pretrained **`nvidia/bigvgan_v2_44khz_128band_512x`** (`86.13 Hz` 128-band Slaney log-mel) and deterministic singing-physics score-to-frame planning (`engine/svs_planner.py`).
  - **Why:** Unifies Finnish SVS and zero-shot SVC into one compact `< 1 GB` VRAM model that renders in `< 3 s` locally on Arc XPU/CPU with zero vocoder training spend, zero custom CUDA kernels, and exact Finnish vowel-length / ambisyllabic geminate control (`specs/009-finnish-flow-matching-svs.md`).
  - **Rejected:** Training two separate 80M+100M diffusion models for SVS and SVC (doubles Modal GPU cost and inference complexity) or training a custom neural vocoder from scratch (unnecessary when BigVGAN-v2 44.1 kHz 128-band is MIT-licensed and singing-grade).
  - **Reversibility:** High (BigVGAN-v2 can optionally be fine-tuned later for ~$3 without changing the SVS DiT, and an optional ~2M pitch/duration variance predictor can layer cleanly on top of `svs_planner.py`).

### Kaizen

- **Learned:** Enforcing strict 1:1 Finnish syllable-to-note melodies (`T04`) + `[Chorus]` (`T01`) + space-insensitive Finnish compound CER in `engine/training/distill.py` raised Stage 5 XL's distillation acceptance rate from `37.5%` on the 8-clip pilot to **`75.27%` (`1,129 / 1,500`, `3.25 h`, `mean_cer=1.44%`, `mean_fcpe_oct_fold=0.8300`, `mean_align_score=0.9169`)** across all 8 personas in **18m 23s wall-clock (~1.41 L40S GPU-hrs ≈ $2.81)**. Combined with `WRK-005a` (`$0.23`), `daw-instrument-vol` now holds **19.58 h** of aligned IPA + 100 Hz F0 Finnish vocals for ~$3.04 total.
- **Mistakes & mechanism:** Two of the 30 distillation shards (`005` and `025`) slowed down (`421–665 s` vs `~140 s` typical) due to uncapped Whisper decoding on a few sustained singing clips -> added `max_new_tokens=160` to `self.whisper(...)` in `engine/training/modal_distill.py` and verified `svs_planner.py` + `svs_model.py` (`78,895,649` params, finite OT-CFM backward + 4-step midpoint CFG sampling + BigVGAN mel extractor).
- **Next:** Build `engine/training/modal_svs_train.py` (data loader over `/vol/aligned/finnish_vocal_hq` + `/vol/aligned/finnish_distill_stage5` + optional `/vol/gtsinger`, BigVGAN-v2 mel caching + OT-CFM training + periodic Whisper CER & FCPE pitch eval on *Musta Joulu* / *Katkarapukonsertto*), run a 5-min Modal smoke test, and launch `WRK-006` SVS training!

## 2026-12-20 — Session 012: Ship `WRK-005a` Finnish Forced Alignment (`MMS_FA`) + 100 Hz F0 (`torchfcpe`) Across All 6,920 Clips

### Decisions

- **DEC-016**: Align `/vol/finnish_vocal_hq` using `torchaudio.pipelines.MMS_FA` (`with_star=False`, `log_softmax`) paired with a pure-Python orthography-to-IPA projection (`engine/training/alignment.py`) and 100 Hz `torchfcpe` F0 + RMS stored in sharded `.npz` bundles (`500` clips/shard) on `daw-instrument-vol:/vol/aligned/finnish_vocal_hq`.
  - **Why:** Finnish orthography is ~1:1 phonemic, so romanized `MMS_FA` character spans project losslessly onto our 55-token canonical Finnish IPA inventory (`engine/finnish.py`) with zero CTC spike-lag, zero Kaldi/MFA dependency fragility, and resolution-independent second-domain timestamps usable by any downstream `WRK-006` SVS mel hop; sharded `.npz` avoids 6,920 tiny FUSE files and makes Modal runs resumable.
  - **Rejected:** Montreal Forced Aligner / Kaldi (heavy conda/C++ build fragility and no native Finnish IPA geminate preservation) or standard ASR Wav2Vec2 CTC without alignment regularization (prone to CTC emission lag).
  - **Reversibility:** High (every raw clip & non-destructive QC report remains in `manifest.jsonl`, and `modal_align.py` is cleanly separated from `WRK-006`).

### Kaizen

- **Learned:** Running a 10-clip Modal smoke test (`--limit 10`, ~$0.01) before the full 6,920-clip batch immediately exposed real CTC spike physics: `MMS_FA` emits crisp 1-frame (20 ms) spikes separated by blanks, so `collapsed_ratio` must be computed *post-expansion* and `max_intra_word_gap_sec=0.28s` / `min_sil_sec=0.08s` prevents spurious `<sil>` splits inside stretched diphthongs (`"ei"`, 141 ms). Sharding across 4× `L4` aligned all **6,920 clips (16.34 h)** in **5m 33s wall-clock (~18.2 GPU-min, ~$0.23)** with **6,915/6,920 (`99.93%`) passing QC** and **`mean_ok_align_score = 0.9425`** across 46 Finnish IPA phonemes.
- **Mistakes & mechanism:** Resampling peak-normalized clips with `torchaudio.functional.resample` produced +0.07–1.0 dB inter-sample overshoot (`~1.008–1.12`), triggering harmless `torchfcpe` `MelModule` warning prints -> added `.clamp(-1.0, 1.0)` after resampling in `engine/training/modal_align.py` and added regression test `test_pos02c_realistic_mms_fa_1frame_ctc_spikes_and_stretched_diphthong` in `tests/test_alignment.py` (`6 passed`, `tools/gate.py` 7/7 + `--self-test` green).
- **Next:** Proceed to `WRK-005b` (optional 500–1,000 clip Stage 5 Finnish singing distillation — on Modal or locally overnight on Intel Arc XPU) and align `/vol/gtsinger` (or jump into `specs/009` for `WRK-006` ~80M Finnish Flow-Matching SVS).
