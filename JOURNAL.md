# Engineering Journal (`JOURNAL.md`)

> Rolling newest-first handoff log (`<= 10` entries, enforced by `tools/gate.py`). Settled decisions (`DEC-NNN`) include `Why:`, `Rejected:`, and `Reversibility:`. Never duplicate `git log`.

## 2026-12-21 — Session 031: Fix `BUG-032`/`033`/`034`, Ship 6:00 *"Neito Pulassa"* (`tools/generate_neito_pulassa.py`) & Deluxe Remaster of *Ihminen, Kone ja Talvi*

### Decisions

- **DEC-043**: Forward non-empty `GuideNote.shells` from `FinnishSVSEngine.build_worker_job()` (`BUG-032`), keep `voice_designer._load_mono_at_sr()` strictly 1D after stereo resampling (`BUG-033`), latch `evaluate_automation_samples()` at the final automation segment's terminal value past `last_end_beat` (`BUG-034`, standard DAW automation hold preventing fade-out reverb tails from snapping back to `0 dB`), sync `GessoStudioApp` live preview audio via `O(1)` `(node_id, content_hash, bpm)` + Track upstream (`clip_shas`, `curve_hashes`, `board_sig`) fingerprinting, bounded in-memory `_live_pcm_cache`, worker-safe async-commit hot-swap, mid-note pickup in `studio_audio_slots.c`, and monotonic `gestate_host_frames()` slot retirement gating in `engine/live_audio.py` (`BUG-035`/`BUG-036`) so phrase, track, curve, mixer, and take previews immediately follow on-screen edits and switches without restarting transport, and resolve live canonical `node.name or node.label` (never creation-time `payload["name"]`) across `engine/runner.py` and `core/graph.py::_compute_derived_auto_label()` (`BUG-037`) so renamed phrases, voices, and procedural derivatives never leak stale names into renders or downstream auto-labels.
  - **Why:** Fixed three real studio-polish defects surfaced by listening directly to full multi-minute renders: vocal Note Shell slides were dropped before `svs_worker.py`, `sculpt`/`morph` with `pitch_bias != 0` crashed on `44.1 kHz` reference clips, and song-ending `Fade Out` curves popped back up `+11.4 dB` once `beats >= end_beat`.
  - **Rejected:** Leaving tails un-latched (audibly pops reverb tails back up) or hand-extending every fade curve manually past reverb decay.
  - **Reversibility:** High (every fix is surgical with dedicated offline regression tests in `tests/test_note_shells.py`, `tests/test_voice_designer.py`, and `tests/test_track_against_mixer.py`).
- **DEC-044**: Voice *"Neito Pulassa"* (`tools/generate_neito_pulassa.py`, 6:01 / 360 bars @ 240 BPM) using a human-anchored operetta morph (`mode="morph"`, 68% `fi_soprano_clear.flac` + 32% `human_soprano_de.wav`) in the Finnish soprano sweet spot (`E4–D5`, `1.25–3.5` beats/syl), upgrade `gestate_drums_v1` (`models/wasm/gestate_drums_v1/source.ges`) from filtered white-noise cymbals to a 6-oscillator inharmonic TR-808/bronze metallic alloy + noise-modulated chaotic-FM B20 bronze cymbal bank (distinct Crash, Ride, Open/Closed Hat), and upgrade all 8 tracks of *Kaikukone — Ihminen, Kone ja Talvi* (16:41, `-14.2 LUFS`) with Note Shell slides/vibrato/swells, fixed `beat`/`value` outro fade curves, Gestate WASM drums on Blues/Doom/Waltz choruses, `BUG-030` bass gain-staging, and rebuilt 1080p YouTube release assets.
  - **Why:** Controlled 8-way XPU A/B ear-checks proved consonant-free `mode="synth"` references + pitches `> D5` + `250 ms` syllables smeared Finnish consonants (`oct_fold` `0.588` → `0.897+` once fixed); ear-checks on `gestate_drums_v1` also proved pure noise cymbals hissed while narrow modal `resonate` filters sounded too bell-like — chaotic FM + 6-osc inharmonic square ring-mod yields authentic hammered bronze cymbals (`0` non-finite samples).
  - **Rejected:** Keeping `mode="synth"` gritty vowel reference on Finnish vocals, keeping filtered white-noise cymbals on `gestate_drums_v1`, or shipping the album with pre-`BUG-030` bass drop and pre-`BUG-034` fade-out tail pops.
  - **Reversibility:** High (all 9 song generators and `gestate_drums_v1/source.ges` are deterministic and reproducible).
- **DEC-045**: Ship `WRK-030` Physical-Modeling Gestate WASM Cartridge Collection (`models/wasm/`: `gestate_bottleneck_v1` 6.7 KB variable-length `slide` Karplus-Strong waveguide, `gestate_marimba_v1` 18.0 KB morphable Marimba/Xylophone/Glockenspiel modal bar, `gestate_bronze_bell_v1` 20.0 KB beating detuned bronze bell & gamelan, `gestate_membrane_v1` 18.8 KB circular Bessel membrane morphing War Tom ↔ Orchestral Timpani, `gestate_windpipe_v1` 5.9 KB blown `pmSelf` reed/didgeridoo, and `gestate_cymbal_plate_v1` 29.1 KB nonlinear von Kármán dispersive Schroeder `allpass` + prime `damped` B20 bronze cymbal plate).
  - **Why:** Harvested Gestate's real physical-modeling primitives (`slide`, `resonate`, `allpass`, `damped`, `pmSelf`, `wrapFold`) into zero-GPU portable `.wasm`/`.sswasm.zip` instruments discoverable out-of-the-box in Super Studio's Voice Editor, solving static synth cymbal hiss via true nonlinear dispersive bronze plate physics (`0` non-finite samples across all 9 cartridges).
  - **Rejected:** Adding more subtractive saw/noise synths when Gestate already ships full physical-modeling waveguides and modal resonators.
  - **Reversibility:** High (every cartridge is self-contained in `models/wasm/<id>/{source.ges,cartridge.json,synth.wasm}` + `.sswasm.zip`).
- **DEC-046**: Ship `WRK-035` Live External Project Sync & Smooth Hot-Reload (`specs/030-live-external-project-sync.md`): `ProvenanceGraph.apply_external_snapshot()` swaps `_nodes`/`_tags`/`_counter` in-place while pushing prior state onto `_undo_stack` (so `Ctrl+Z` can undo external edits), `StudioApp.sync_from_disk_if_changed()` performs `O(1)` lock-free `(mtime_ns, size, ino)` checks + off-lock JSON parsing + `_save_gen` race guard (never clobbering concurrent local saves or crashing on partial writes), and `GessoStudioApp`'s background 30 Hz loop polls every 250 ms, defers during active mouse drags or local renders, preserves focal/viewport state, hot-swaps live Phrase/Track/Take playback without stopping transport, and serializes `_render_studio()`/`push_update()` under `StudioApp._lock`.
  - **Why:** Lets musicians keep Super Studio open (and even listening on loop!) while an AI collaborator or script edits/renders `studio.json` and `audio/` smoothly in real time without restarting or losing UI state.
  - **Rejected:** Replacing `self.controller.graph` blindly (would discard Undo history and invalidate caches unevenly) or polling without drag/race guards (would yank notes mid-drag or clobber concurrent local edits).
  - **Reversibility:** High (`auto_sync_external=True` flag on `GessoStudioApp`, pure additive API across `core/`, `ui/server.py`, `ui/commands.py`, `ui/gesso_app.py`, verified by 6 tests in `tests/test_external_project_sync.py`).
- **DEC-047**: Fix `BUG-038` (30 s Track Play startup freeze on 12-channel `skies_symphonic`) by adding GIL-free native C `studio_biquad_cascade_f64` (with IEEE-754 subnormal flush to avoid 100× x86 FPU traps on silent track regions) and `studio_compressor_env_f64` in `engine/native/studio_audio_slots.c`, fusing adjacent `hpf`+`eq3` passes + parallelizing partitioned overlap-add `float32` reverb blocks in `engine/mixer_dsp.py`, parallelizing WAV loads & per-channel FX chains + caching sends before allocation + keeping Track scenes warm across Stop/Play via C `set_transport_gates()` (`< 1 ms` resume) + launching cold interactive Track Play off-thread with immediate amber `⏳ Loading` button feedback in `ui/gesso_app.py`.
  - **Why:** Cold Track Play on `skies_symphonic` dropped from `29.58 s` → `2.62 s` (`11.3×` faster, plus instant `0 ms` UI response showing `⏳ Loading`), warm Stop→Play dropped from `1,189 ms` → `0.32 ms` (`3,700×` faster), and offline Track/Master WAV bounces inherit the exact same DSP speedup.
  - **Rejected:** Dropping FX parity in live preview (would break WYSIWYG mix fidelity) or leaving synchronous UI-thread preparation.
  - **Reversibility:** High (pure-NumPy/Python fallbacks preserved in `engine/mixer_dsp.py`; headless tests keep deterministic synchronous start; verified by `test_bug038_fast_dsp_warm_track_resume_and_async_loading_play` + 27 mixer/audio tests).
- **DEC-048**: Ship `WRK-036` Live WASM Cartridge Preview, Audition & Auto-Recompute (`specs/031-live-wasm-preview-and-auto-recompute.md`) and fix `BUG-039` (`StudioRunner._merge_recompute_voice_params()` in `engine/runner.py`): chambering any `wasm_synth` Voice now drives Piano Roll / Step Sequencer live `▶ Play` playback AND `⚡ WASM` guide renders straight through that WASM cartridge (`skip_eval=True`, bounded `_wasm_preview_cache`), Voice Editor adds `♪ Audition` (melodic/drum/bass test motifs without mutating the DAG) and `⚡ Live` (default ON, 180 ms debounced auto-recompute of Track-placed/in-use/selected stale `wasm_synth` takes only — never GPU engines), and recomputing stale takes now properly overlays live `voice.payload["default_params"]`.
  - **Why:** Turns Gestate WASM cartridges into tactile, live-playable instruments right inside Piano Roll, Step Sequencer, Voice Editor, and looping Track mixes; testing `WRK-036` also surfaced and fixed `BUG-039` where recompute had silently ignored edited `voice.default_params`.
  - **Rejected:** Auto-recomputing GPU engines (`acestep`/`finnish_svs`) on parameter edits (would block XPU for 15–30s) or keeping Piano Roll hard-locked to the 3-harmonic synth when a WASM cartridge is selected.
  - **Reversibility:** High (`⚡ Live` is 1-click toggleable, non-WASM voices keep the exact `AuditionSynthSlot` path, verified by `tests/test_wasm_live_preview.py` + visual PNG check of `/tmp/wasm_live_voice_editor.png`).
- **DEC-049**: Ship `gestate_triangle_v1` (35.4 KB 4-voice physical-modeling concert steel triangle with GM open/muted/half-mute/apex articulations), switch new-project starter defaults in `ui/server.py` (`build_starter_graph`, `command_create_voice`) and `ui/gesso_app.py` Engine dropdown order from legacy 4B ACE-Step to `stem_synth` (`Grand Piano`) + `finnish_svs` (`SVS 2.0`), and fix `BUG-040`/`041`/`042` (zero-torch gesture physics fallback for monophonic WASM cartridges, 180 ms off-thread debounced live WASM melody swaps + crossfade guard + `-6 dB` preview gain + 8 ms loop taper, and `< 0.002 ms/pixel` in-memory coalesced WASM slider dragging with 1 atomic Undo step).
  - **Why:** Makes new projects immediately playable on fast modern engines without 4B GPU overhead, brings the WASM cartridge collection to 10 instruments (including an ear-verified steel triangle!), and makes WASM knob tweaking buttery smooth and click-free.
  - **Rejected:** Removing ACE-Step completely (kept available as Legacy 4B option in Engine dropdown) or running synchronous `fsync()`/`get_state()` on 60 Hz slider motion events.
  - **Reversibility:** High (every change is modular and covered by `tests/test_wasm_live_preview.py` + `tests/test_engine_bridge.py`).

### Kaizen

- **Learned:** Real human-reference `mode="morph"`/`mode="sculpt"` preserves `ZeroShotTimbreEncoder`'s consonant articulation manifold far better than pure vowel-sweep `mode="synth"`, and DAW-style terminal automation latching (`beats >= last_end_beat`) is essential whenever clip/reverb tails extend past the last arranged bar.
- **Mistakes & mechanism:** (1) Initial `test2` extension copied the original `mode="synth"` reference and `B4–G5` range without dry-stem ear-checking -> isolated via 8-way XPU A/B and fixed along with `BUG-032`; (2) five earlier winter-album scripts used `x`/`y` instead of `beat`/`value` on `curve_outro`, and `evaluate_automation_samples()` snapped back to `0 dB` after `end_beat` -> both caught by Henri's ear-check & RMS tail inspection and permanently fixed via `BUG-034` + regression test.
- **Next:** Commit starter engine defaults + `BUG-040`/`041`/`042` + `WRK-037` (Gestate WASM FX Cartridges) whenever Henri wants; future sessions can pull `WRK-037` (Gestate WASM FX Cartridges) or `WRK-034` (Project Format Compatibility & Self-Contained Bundle).

## 2026-12-21 — Session 030: Ship `WRK-031` Label Propagation & Clip Tails (`SPEC-027`), `WRK-028` Automation Presets & GPU Curve Editor (`SPEC-028`), and `WRK-033` Track Multi-Select, Copy/Paste & Cross-Lane Auto Drag (`SPEC-029`)

### Decisions

- **DEC-041**: Propagate upstream `rename_node()` changes topologically to unnamed & auto-named derived nodes inside `core/graph.py` (without changing `content_hash` or triggering staleness, preserving explicit custom user names in 1 atomic Undo step) and resolve live Track clip display labels + distinct translucent `lead_in_sec` (`-X.Xs` + cyan downbeat bar) and `tail_sec` (`+X.Xs` + amber core-end bar) regions in `ui/gesso_app.py` (`specs/027-label-propagation-and-clip-tails.md`).
  - **Why:** Keeps derived takes, transposed phrases, FX clips, and placed Track clips immediately in sync with upstream renames while preserving zero false staleness, and makes pickup/reverb tails visually explicit on the arrangement grid.
  - **Rejected:** Mutating `track.payload["clips"][i]["label"]` on every upstream phrase rename (would falsely mark arranged mixes stale) or hiding tails inside one uniform clip box.
  - **Reversibility:** High (zero schema break; `lead_in_sec`/`tail_sec` already canonical on `realization`).
- **DEC-042**: Ship 6 one-click `AUTOMATION_PRESETS` (`Fade In`, `Fade Out`, `Boost`, `Duck / Dip`, `Pan L→R`, `Pan R→L`) + a dedicated interactive GPU `curve` Kind Editor (`specs/028-automation-presets-and-curve-editor.md`), paired with Track multi-select (`Shift+Click`, `Shift+Drag` marquee, `Ctrl+A`), group drag, `Copy`/`Paste`/`Dup` (cloning independent `curve` nodes and auto-advancing past automation overlaps), and cross-lane automation dragging (`specs/029-track-multiselect-copy-paste-and-auto-drag.md`).
  - **Why:** Combines the instant 1-click musical ergonomics of the legacy HTML presets with full interactive breakpoint precision and multi-clip/multi-automation arranging.
  - **Rejected:** Keeping automation locked to a single `-12→0 dB` fade or sharing one `curve` node across pasted automation blocks (which would cause edits on one copy to unexpectedly alter the original).
  - **Reversibility:** High (pure `CommandBus` + UI layer over canonical `curve` and `track` nodes).

### Kaizen

- **Learned:** (1) Checking `audio.render.*` vs `render.*` command prefixes in `core/graph.py` immediately caught that `StudioRunner` names audio renders `audio.render.<engine_id>`. (2) Auto-advancing `offset_beat` past conflicting same-`(channel, param)` automations on `Ctrl+D`/`Ctrl+V` prevents frustrating `OverlappingAutomationError` failures during rapid multi-item arranging while preserving strict overlap validation on explicit `track.move_auto`.
- **Mistakes & mechanism:** Visual PNG inspection of `/tmp/curve_editor_spec028.png` caught slightly clipped preset button labels at `56 px` (`Fade Ou`, `Duck / D`) -> widened preset buttons to `68 px` with crisp short labels and re-verified zero clipping across both `/tmp/curve_editor_spec028.png` and `/tmp/track_spec029_multiselect.png`; full `pytest -q tests` (`172 passed, 9 skipped`) + `tools/gate.py` 7/7 green.
- **Next:** Ready to commit `WRK-031` + `WRK-028` + `WRK-033`, or pull `WRK-029` (Live MIDI Controller Input) / `WRK-030` (Expanded Gestate WASM Cartridge Library) next!

## 2026-12-21 — Session 029: Ship `WRK-032` Composable Stackable Note Shells ("Nuottikuoret") & Lead-In/Tail-Out Note Slides (`SPEC-026`)

### Decisions

- **DEC-040**: Model expressive per-note modifiers as composable, stackable **Note Shells** (`note.shells` in `core/shells.py`, `specs/026-note-shells-and-slides.md`) partitioned into 5 exclusivity groups (`pitch`: `slide`; `vibrato`: `vibrato`; `mod`: `tremolo`; `level`: `volume`; `dynamics`: `swell` \| `accent` \| `staccato`), keeping empty `shells` omitted for 100% legacy phrase hash parity and revealing Piano Roll `slide_in`/`slide_out` curved polylines + draggable diamond handles **only** on notes wearing `slide`; bridge `slide`/`vibrato`/`tremolo` onto `StemSynthEngine` (`stem_synth_v1`) via a zero-degradation time-preserving phase-vocoder pitch-contour DSP pass (`apply_pitch_contour_dsp` / `apply_note_shells_to_audio` in `engine/mixer_dsp.py`, with automatic 2-pass polyphonic split when a sliding note overlaps a chord), while recording native per-key MPE `pitch_frac` + continuous `f0_hz` into `WRK-007-full`.
  - **Why:** Prevents accidental slide-handle collisions on ordinary Piano Roll notes while unlocking rich stackable articulations (`slide + vibrato + tremolo + volume + 1 dynamics`) across ALL studio engines today (Gestate WASM `nominal_midi`, SVS 2.0 `f0_hz`, Guide Synth + live Piano Roll playback, AND `stem_synth_v1` violins/bass/strings/guitars!) without retraining.
  - **Rejected:** Putting permanent slide handles on every note (accidental drag collisions), leaving `stem_synth_v1` without slides until v2 training, or hardcoding mutually exclusive flat enum strings per note.
  - **Reversibility:** High (additive optional `note["shells"]` list omitted when empty; non-sliding notes bypass pitch DSP bit-untouched; `WRK-007-full` replaces the DSP bridge natively in v2).

### Kaizen

- **Learned:** Applying `slide` directly to `GestureStream.nominal_midi` (outside the `±200c` `pitch_dev_cents` clamp) unlocks full multi-semitone / octave glides in Gestate WASM cartridges (`gestate_violin_v1` glided `364.7 Hz → 435.0 Hz → 342.9 Hz` in `67.8 ms`!) while keeping `vibrato` cleanly in `pitch_dev_cents`.
- **Mistakes & mechanism:** Caught a missing `Sequence` typing import in `engine/wasm_synth_engine.py` and verified `ScreenCanvas.polyline` + `polygon` signatures via `inspect.signature` before emitting curves/diamonds -> zero runtime errors on first render, visually verified `/tmp/note_shells_piano_roll.png` clean with zero overlap, full suite `167 passed, 9 skipped`, and `tools/gate.py` 7/7 green.
- **Next:** Ready to commit `WRK-032` and try gothic violin slides in `test2` (or pull `WRK-031` Derived Label Propagation & Track Clip Lead-In/Tail Markers next!).

## 2026-12-21 — Session 028: Ship `WRK-026` Track Lane & Mixer Channel Reordering (`SPEC-024`) and `WRK-027` Phrase Time Signatures & Mid-Track Meter Changes (`SPEC-025`)

### Decisions

- **DEC-037**: Implement Track lane editing/reordering (`track.{update_lane,move_lane,delete_lane}` with clip channel auto-update & safe `reassign=true` / last-lane guard) and Mixer channel reordering (`mixer.move_channel`) with both explicit inspector buttons (`↑`/`↓`, `<`/`>`, `× Del`) AND direct drag-to-reorder on lane/channel headers (`specs/024-track-lane-and-mixer-reordering.md`).
  - **Why:** Gives immediate 1-click precision and tactile drag ergonomics while enforcing Zero Silent Data Loss (relocating clips/automations to an adjacent surviving lane on delete rather than silently dropping them, with full Undo/Redo).
  - **Rejected:** Silent clip deletion when deleting a lane or forcing users to edit raw `studio.json` to reorder strips.
  - **Reversibility:** High (pure `CommandBus` + UI layer over existing canonical `track.lanes` and `mix_board.channel_ids`).
- **DEC-038**: Represent meters in canonical quarter-note beat space (`beats_per_bar = num * 4 / den`) with optional `time_sig` on `phrase`/`track` (omitted when `"4/4"` for 100% legacy hash parity) and sorted `meter_changes: [{bar, time_sig}]` on `track` evaluated via pure `compute_track_bar_grid()` (`specs/025-time-signatures-and-track-meter-map.md`).
  - **Why:** Keeping quarter-note beats as the universal time axis means clips, notes, automations, and BPM never shift semantics when changing meter, while `phrase` Piano Roll, Step Sequencer (`steps_per_bar`), melody loop playback, `RenderRequest.beats_per_bar`, and variable-width Track barlines (`B1 4/4` → `B5 3/4` → `B9 7/8`) adapt seamlessly with zero breaking schema migration.
  - **Rejected:** Re-indexing beats in bar-relative tuples (breaks clip/note portability across meter changes) or hardcoding 16 steps/bar in Step Sequencer.
  - **Reversibility:** High (additive optional fields, omitted for `4/4` projects).

- **DEC-039**: Gain-stage `engine/mixer_dsp.py` (`_apply_drive` unity-RMS compensation, `_apply_compressor` true RMS block detector + energy-weighted auto-makeup skipped for sidechain ducking, exact NumPy FFT biquad cascade fallback) and run cached per-channel FX chains + Sends inside `ui/gesso_app.py::_sync_audio_for_track()` with live `fx.*` / `mixer.*send*` hot-swap (`BUG-030`).
  - **Why:** Eliminates the `~7.3 dB` bass/low-end drop on WAV export (`warm_piano` drive boosted `+4.7 dB` while peak-detected bass/drum compressors cut `-2.8` to `-6.7 dB` with no makeup), aligns Live Playback (`▶ Play Mix`) tonal balance with `⬇ Export WAV` within `0.2 dB` (WYSIWYG), and cuts offline/live FX rendering time ~3× without requiring `scipy`.
  - **Rejected:** Hardcoding extra bass boost in `FX_ROLE_PRESETS["bass"]` (masks the root gain-staging & live/export divergence bugs) or keeping live playback dry.
  - **Reversibility:** High (explicit `makeup_db` overrides auto-makeup; `scipy.signal.lfilter` remains primary when installed).

### Kaizen

- **Learned:** (1) Omitting default canonical fields (`pending=False`, `time_sig="4/4"`, empty `meter_changes`) inside `core/kinds.py` normalizers lets new studio capabilities ship with zero content-hash churn across existing projects and tests. (2) Measuring per-FX-module RMS & band tilt directly on real user projects (`test2`) pinpointed both the `+4.7 dB` uncompensated `drive` jump and `-6.7 dB` uncompensated peak-detector compressor loss in minutes.
- **Mistakes & mechanism:** Visual PNG inspection of `track_mid_meter_changes.png` caught inner beat lines drawing over meter header pills (`WRK-027`); in `BUG-030` initial verification, calling `audio.seek(b32)` before the first `fill()` after `publish_scene(..., start_frame=0)` got reset by the pending slot install, caught immediately by checking beats 0..32 vs 32..64 RMS. Verified `pytest -q tests` (`164 passed, 9 skipped`) + `tools/gate.py` 7/7 green.
- **Next:** Ready to commit `WRK-026` + `WRK-027` + `BUG-030` (or pull `WRK-028` Interactive `curve` Editor + HTML-style 1-Click Automation Presets next!).

## 2026-12-21 — Session 027: Ship `WRK-025` Non-Blocking Render & Recompute Queue, Queued/Rendering Node States & Empty Take Placeholders (`SPEC-023`)

### Decisions

- **DEC-036**: Implement non-blocking renders & recomputes (`specs/023-nonblocking-render-queue-and-placeholders.md`) via a **3-phase lock-free pipeline (`prepare/snapshot < 2 ms` under lock → `execute` 100% outside `StudioApp._lock` on one serialized FIFO worker (`T06`) → `commit` `< 1 ms` with snapshotted `recipe_hash`/`invocation_hash` and `record_undo=False`)**, backed by canonical `pending=True` empty `realization` placeholders (`audio_sha256=""`, `is_stale() == True` until filled) and unified sky-blue `↻ QUEUED` / violet `◌ RENDERING` styling across Outliner, Track Clips, Revolver/Breadcrumbs, Take Inspector, Phrase Take Bar, Lineage/Canvas, and Topbar (`+Nq`).
  - **Why:** Previously `StudioApp.command_render`/`recompute_node`/`recompute_all_stale`/`command_render_arrangement` held `self._lock` across 5–25 s GPU/DSP work, freezing UI edits; creating an empty placeholder upfront lets musicians see, inspect, and place new takes immediately while stacking multiple renders into the FIFO queue without ever blocking note/DAG edits, and recording pre-compute snapshot hashes preserves exact staleness if an upstream phrase is edited mid-render.
  - **Rejected:** Holding `StudioApp._lock` on a background thread (still freezes UI edits), storing placeholders outside `ProvenanceGraph` (breaks DAG visibility & Track clip placement), or spawning parallel GPU workers (violates Trap `T06`).
  - **Reversibility:** High (synchronous `render.run` / `node.recompute` / `graph.refresh_stale` / `track.render` paths remain unchanged when `async=true` is omitted; `pending` is omitted from completed payloads for bit-identical hashes).

### Kaizen

- **Learned:** (1) Auditing `StudioApp._lock` caught the hidden freeze that a simple background thread wouldn't solve: snapshotting immutable `RenderRequest`s (and an isolated `ProvenanceGraph.from_dict(graph.to_dict())` copy for DSP arrangement/mix bounces) makes heavy work 100% lock-free in `< 2 ms` with zero race conditions. (2) Keeping `_sync_render_anchor()` aware of matching `pending=True` placeholders prevents the Phrase Editor's bottom Take Bar from clearing while a freshly queued placeholder is rendering.
- **Mistakes & mechanism:** First visual check of `queued_and_rendering_track.png` caught that `live_render` Topbar overlay wasn't re-emitted inside `_render_studio()` when `render_busy` was True -> added a 2-line patch inside `_render_studio()` + queue status in Canvas Node Inspector and re-verified both PNGs (`RENDERING 0.3s · Acoustic Piano +1q` clean and zero overlap).
- **Next:** Ready to commit `WRK-025` and enjoy lag-free scrolling + non-blocking queued rendering while composing!

## 2026-12-21 — Session 026: Eliminate Track Timeline Scroll Lag (`BUG-029` / Gesso `BUG-003`) — 28× Faster Scroll + Fast PCM24 Peaks + Vertical Lane Scroll

### Decisions

- **DEC-035**: Eliminate the `~390 ms/frame` Track Timeline scroll lag across both layers: fix `O(N²)` per-character tail UTF-8 validation in `~/gesso/crates/gesso-layout/src/persist.rs::JsonParser::parse_string()` (`Gesso BUG-003`), add subsampled PCM16/PCM24 `read_audio_peaks()` in `engine/audio_io.py`, cache `_sync_render_anchor()` per `(graph.version, phrase, voice, seed)`, viewport-cull Track lanes and waveform bars, and add vertical lane scrolling (`tr_scroll_y`, right-edge `track_vscroll` bar, lane-rail wheel & `Shift+Wheel`) in `ui/gesso_app.py`.
  - **Why:** Profiling `/home/henri/super-studio-projects/test` (`track_kidekierto`: 11 lanes, 28 clips) showed two compounding bottlenecks: Rust `parse_json()` took `86–390 ms` per `130–260 KB` frame (`O(N²)` tail `from_utf8` per string byte), while synchronous 24-bit WAV float32 decoding in `_get_clip_peaks()` caused `65–227 ms` hitch spikes whenever new clips scrolled into view. Fixing both brought worst-case frame latency from **`454.6 ms` → `15.8 ms` (28.8× faster)** and unlocked all 11+ lanes via vertical scrolling.
  - **Rejected:** Removing clip waveforms altogether (hurts arrangement readability) or hiding vertical lane overflow by shrinking lanes unreadable below `54 px`.
  - **Reversibility:** High (pure performance optimizations + additive `tr_scroll_y` state with full horizontal wheel compatibility).

### Kaizen

- **Learned:** Always profile BOTH sides of the IPC boundary (Python frame builder AND Rust `HeadlessSession.apply()`) on real multi-clip projects: Python `build_update_messages()` looked fast (`~4 ms`) once warm, while Rust `parse_json()` was quietly burning `350–390 ms/frame` in an `O(N²)` `from_utf8(&self.bytes[self.pos..])` loop! Also checking real project WAV headers revealed `PCM_24` (`sampwidth=3`, 10 MB files) as the common format, so subsampling raw 3-byte frames before bit-unpacking yielded a 15× cold-scroll speedup.
- **Mistakes & mechanism:** Initially checked `ev.get("local")` in `_on_wheel` for lane-rail vertical scrolling, which is only sent on pointer events while `CanvasEvent::Wheel` sends logical `screen: [x, y]` -> caught immediately by the headless rail-wheel verification run (`tr_scroll_y = 0.0`), switched to `ev.get("screen")[0] < tx + TR_LANE_W`, and locked in `test_bug029_fast_track_scroll_peaks_and_vertical_lanes`.
- **Next:** Ready for smooth 60+ FPS arranging & scrolling on `/home/henri/super-studio-projects/test`!

## 2026-12-21 — Session 025: Ship `WRK-014` Portable Gestate WASM Synth Cartridges (`SPEC-013`) & `WRK-015` Interactive Step Sequencer (`SPEC-022`) + *Kidekierto*

### Decisions

- **DEC-033**: Implement `WRK-014` (`engine/{wasm_cartridge,wasm_synth_engine}.py`, `engine/wasm_worker.mjs`, `ui/static/wasm-worklet.js`, `~/gestate/gestate/cartridge.py`, `tools/export_gestate_cartridge.py`) supporting BOTH monophonic named-gesture cartridges (`derived.f0_hz`, `gesture.*`, optional defaults, linear/exp mapping) and polyphonic Gestate `voice_bank` cartridges (`gateAt`/`offAt`/`key`/`vel` matching `online-worklet.js`), backed by a persistent warm Node.js V8 WebAssembly worker writing universally readable PCM16 stereo WAVs and gated by a pure-Python LEB128 import validator (`ALLOWED_WASM_IMPORTS`).
  - **Why:** Runs bit-identically to Gestate's browser `AudioWorklet` in `< 65 ms` (monophonic) / `< 1.2 s` (8-voice polyphonic drum/synth kits) with zero Python WASM dependencies, unlocks immediate zero-GPU Gestate drum kits (`gestate_drums_v1`, 28.4 KB) & analog polysynths (`gestate_polysaw_v1`, 13.8 KB) alongside gesture-driven Concert Violin (`gestate_violin_v1`, 5.9 KB), and protects hosts against malicious imports or NaN/Inf DSP blowups.
  - **Rejected:** Requiring `wasmtime` installation or restricting cartridges to monophonic synths only (which would block polyphonic `voices` synths and GM drum kits).
  - **Reversibility:** High (`wasm_synth` is an ordinary pluggable `AudioEngine`; `.sswasm.zip` bundles are pure data).
- **DEC-034**: Implement `WRK-015`'s Step Sequencer (`specs/022-step-sequencer-view.md`) as a `Piano | Steps` view toggle inside the Gesso Phrase Editor reading and mutating the **exact same canonical `phrase.payload["notes"]`** via `step.toggle` (Normal → Accent `▲` → Ghost → Off velocity cycling) and `step.clear_row`, auto-selecting GM Drum Kit vs. `#project.key` Diatonic Scale lanes.
  - **Why:** Zero parallel pattern storage, full Undo/Redo & DAG provenance parity with Piano Roll, and immediate 1:1 ergonomics with `gestate_drums_v1` (and future `WRK-007-full` neural drums).
  - **Rejected:** Creating a separate `pattern` node kind that couldn't be rendered or transformed by existing `phrase.*` procedural algebra and Piano Roll tools.
  - **Reversibility:** High (pure UI view + 2 thin `CommandBus` verbs over standard `phrase` notes).

### Kaizen

- **Learned:** (1) Gestate's `audioextract` CSE merges multiple `mkKnob` calls that share the same initial literal (e.g., `mkKnob 0.0`); declaring explicit named `Chan Float` channels (`0.0 ::: mkSig (wait gAmpChan)`) guarantees unique control slots for every gesture & knob parameter. (2) Gestate's `slew` takes a `0..1` per-sample coefficient (not Hz/sec) — our `wasm_nonfinite_samples` safety counter caught the NaN blowup on the very first smoke test! (3) Python's stdlib `wave` module only reads PCM format tag `1` (not IEEE float tag `3`); emitting PCM16 WAV from `wasm_worker.mjs` ensures zero-dependency compatibility even without `soundfile`.
- **Mistakes & mechanism:** (1) `ui/commands.py:_tokenize_raw_kv` initially disallowed `.` in kwarg keys, dropping `knob.body_warmth=0.88` -> caught immediately by `tests/test_wasm_cartridge.py` and fixed in 1 line (`[A-Za-z0-9_.]*`). (2) Visual inspection of `wasm_voice_editor.png` caught duplicate slider value readouts (`nb.slider` draws its own value) -> cleaned up immediately and re-verified on `wasm_voice_editor.png`, `step_sequencer_kit.png`, and `step_sequencer_scale.png`.
- **Next:** Ready to compose beats & melodies with Gestate WASM cartridges + Step Sequencer right now (and pull `WRK-007-full` Neural Drums on Modal next month when budget refreshes!).

## 2026-12-21 — Session 024: Ship `WRK-024` Parametric Voice Sample Synthesizer & Timbre Designer (`SPEC-021`) + `BUG-027`

### Decisions

- **DEC-032**: Implement `WRK-024` as a pure-NumPy vocal-tract synthesizer & spectral sculptor (`engine/voice_designer.py`) supporting three modes — **`synth`** (from-scratch Rosenberg/LF glottal harmonic pulse + 5-formant Finnish vowel sweep), **`sculpt`** (independent cepstral formant warping + pitch-compensated tessitura + envelope-tracked breathiness/grit + spectral EQ), and **`morph`** (dual-voice log-spectral vocal-tract envelope blending without double-pitch echo) — stored as content-addressed `voice.synthesize_ref` DAG `realization` nodes bound to `voice` nodes (`specs/021-parametric-voice-sample-synthesizer.md`).
  - **Why:** Runs in `< 250 ms` offline on CPU with zero `torch`/`scipy` dependency, outputs clean 48 kHz dry `-1 dBFS` (`0.89`) WAVs matching `finnish_svs_v2`'s exact training distribution (`BUG-016`), lets users audition invented voices immediately via Gestate `LiveAudioEngine`, and integrates natively into the DAG with full idempotency and Undo/Redo.
  - **Rejected:** Requiring GPU/PyTorch neural vocoder inference just to tweak formant/breathiness sliders (slow feedback loop) or mutating reference WAV files in place outside the content-addressed `AudioBlobStore` (breaks provenance).
  - **Reversibility:** High (every synthesized reference is an ordinary `realization` node bound via `timbre_ref_node_id`; future neural latent timbre blending can sit cleanly alongside `mode="synth|sculpt|morph"`).

### Kaizen

- **Learned:** Separating log-magnitude STFT frames via real cepstral liftering (`lifter_order=34`) makes `formant_shift`, `pitch_bias`, and dual-voice `morph` completely orthogonal in ~40 lines of pure NumPy with zero muddy double-echo artifacts.
- **Mistakes & mechanism:** (1) `nb.slider(...)` takes `value=` as a keyword-only arg -> caught in 2 s by `tests/test_voice_designer.py`; (2) visual PNG inspection of `voice_designer_modal.png` caught color emoji rendering as a missing-glyph box in DejaVuSans and `"Preset: smoky"` brushing `☰ DAG` in the Topbar -> swapped to bundled glyph `◉` and bounded Topbar status via `self._trunc(..., 48.0)` cleanly.
- **Next:** Commit `WRK-024` and enjoy composing *"Itse tehty"* — ready to fix any real songwriting wrinkles as they appear!

## 2026-12-21 — Session 023: Ship Gesso `WRK-023` Native Modal Layering & `WRK-016` Composable Procedural Phrase Algebra (`SPEC-020`)

### Decisions

- **DEC-031**: Implement procedural songwriting tools as a pure zero-dep **Composable Phrase Algebra** (`core/procedural.py` + `StudioRunner` derivations + `CommandBus` verbs + Gesso `ƒ Gen` modal on native `z_layer=10` / `layer=10`) where sources (`phrase.chords`, `phrase.euclidean`) and combinators (`phrase.arpeggiate`, `phrase.apply_rhythm`, `phrase.merge`, `phrase.concat`, `phrase.harmonize`, `phrase.humanize`, `phrase.repeat`) all speak canonical `phrase` nodes with live upstream `text`/`decimal` reactivity and 1-click `Thaw`.
  - **Why:** Composing multiple procedural and handmade parts into ONE single polyphonic `phrase` (`phrase.merge`) matches how real polyphonic instruments (e.g. Stem Synth Piano) render, keeps `core/` 100% pure and offline-testable (`G06-core-boundary`), and lets upstream chord/rhythm parameter edits cascade via `↻ Recompute` while `Thaw` preserves full handmade freedom for *"Itse tehty"*.
  - **Rejected:** Monolithic black-box generator dialogs that dump static notes without DAG provenance or separate bespoke node kinds per generator that cannot compose with hand-drawn Piano Roll phrases.
  - **Reversibility:** High (every procedural output is an ordinary canonical `phrase` node; `Thaw` detaches into standard editable notes anytime).

### Kaizen

- **Learned:** Shipping native `layer`/`z_layer` modal layering and `gesso.truncate_text` in `~/gesso` (`WRK-023`) paid off immediately: we deleted 118 manual `_widget_occluded` / `_context_menu is None` workarounds in `ui/gesso_app.py` and built the entire `ƒ Gen` modal cleanly on `z_layer=10` with zero bleed-through or cut-out holes.
- **Mistakes & mechanism:** Tightening `phrase_sel` width from `160` to `144` to fit `ƒ Gen` on the toolbar shifted `phrase_rename` 16 px left, failing a hardcoded drag coordinate in `tests/test_revolver_and_editors.py` (`AlGamma` instead of `Gamma`) -> switched the test to read `phrase_rename`'s live widget rect dynamically so toolbar refinements never cause brittle pixel failures; verified all 77 tests + `tools/gate.py` 7/7 green + visual inspection of `compose_modal.png` & `composed_piano_phrase.png`.
- **Next:** Dogfood the full studio workflow (including `ƒ Gen` composable phrases) while writing *"Itse tehty"*, or pull `WRK-024` (Parametric Voice Sample Synthesizer & Timbre Designer) next!

## 2026-12-21 — Session 022: Ship `WRK-023` Complete Mixer Console — Selected Channel / Master Inspector, Full Sends & All-Parameter Reorderable FX Rack (`SPEC-019`)

### Decisions

- **DEC-030**: Pair the vertical Console Strips + pinned Master Bus with a dedicated `272 px` **Selected Channel / Master Bus Inspector** on the right of the Mixer deck (`specs/019-complete-mixer-console-and-channel-inspector.md`) and expand the bottom Horizontal FX Rack to expose every DSP parameter in `engine/mixer_dsp.py` (including `COMP` `attack_ms`/`release_ms`/`sidechain_node_id`, `CHORUS` `depth_ms`, and `<`/`>` module reordering).
  - **Why:** Keeps vertical channel strips spacious and tactile (fader + VU + dB + pan + M/S + primary send + double-click reset) while exposing 100% of every channel's properties (Name, Routing Key, exact dB/Pan, Master Target LUFS, multi-send `+ Send`/`PRE`/`PST`/`×`, Channel Delete) cleanly in one place.
  - **Rejected:** Cramming 12+ text inputs and send rows into narrow `130 px` strips or hiding Routing Key / LUFS / Send creation behind raw CLI commands.
  - **Reversibility:** High (all inspector controls emit canonical `mixer.*` / `fx.*` `CommandBus` commands).

### Kaizen

- **Learned:** Auditing `core/kinds.py` + `engine/mixer_dsp.py` field-by-field before designing the Mixer polish surfaced every single hidden parameter (`channel_key`, `target_lufs`, `pre_fader`, `attack_ms`, `release_ms`, `sidechain_node_id`, `depth_ms`) so nothing was missed.
- **Mistakes & mechanism:** Initial `18 px` wide `←`/`→` FX reorder buttons clipped slightly inside Gesso's button padding -> caught immediately by visual PNG inspection of `mixer_complete.png`, widened to `22 px` with crisp ASCII `<`/`>`, re-verified `72 passed` + `tools/gate.py` 7/7 green.
- **Next:** Live Wayland mixing test on `/tmp/super-studio-gesso-test` and commit `WRK-023` when ready!
