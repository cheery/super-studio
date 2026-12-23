# Engineering Journal (`JOURNAL.md`)

> Rolling newest-first handoff log (`<= 10` entries, `< 40 KB`, enforced/monitored by `tools/gate.py`). Settled decisions (`DEC-NNN`) live in [DECISIONS.md](DECISIONS.md). Never duplicate `git log`.

## 2026-12-23 — Session 035: Fix `BUG-057`/`058`/`059` + Ship `WRK-050` Finnish SVS Prosody & Word-Boundary Clarity (`SPEC-048`)

- **Decisions:** `DEC-075` (see [DECISIONS.md](DECISIONS.md)).

### Kaizen

- **Learned:** (1) Literally ear-checking `finnish_svs_v2` A/B renders immediately caught a subtle acoustic trap that unit tests could never see: a `32 ms` `<sil>` gap between two vowels (`ja | es`) mimics an unvoiced stop closure (`t`) to the flow-matching model (`ja-t-esteet`), whereas `75–90 ms` (`6–8` frames) synthesizes a clean, natural glottal/breath reset (`-23.0 -> -38.5 dB`) with zero phantom consonants and eliminates `"kun aamu"` → `"ku-naa-mu"` smearing; (2) checking `engine/training/alignment.py` before coding revealed geminates (`tulli`, `kissa`) put `lː`/`sː` in syllable 0's coda leaving syllable 1 onsetless (`["i"]`), so gating glottal resets strictly on `is_word_start or has_apostrophe_hiatus` kept every mid-word geminate seamless; (3) checking `engine/svs_worker.py` showed `expression_mode="flow"` forces `humanize=0.0`, so `word_boundary_clarity` had to run independently of `humanize`.
- **Mistakes & mechanism:** (1) Initial `BUG-058` helper imports were added to `ui/gesso/shared.py` without appending them to `__all__` (caught immediately by `tests/test_phrase_lab.py`) -> added to `__all__` cleanly; (2) initial `WRK-050` glottal gap was `32 ms`, which ear-check revealed sounded like a brief `t` -> ran a `0/55/75/95 ms` real SVS 2.0 sweep, calibrated `68–105 ms` thresholds with a hard `>= 60 ms` floor, and locked in `tests/test_wrk050_finnish_prosody_and_word_boundaries.py`.
- **Next:** Ready to finish `/home/henri/super-studio-projects/avaruuden_tutkimus/` with Henri (while he writes lyrics!) and then pull `WRK-029` (Live MIDI input) or `WRK-054` (Live audio/mic recording).

## 2026-12-23 — Session 034: Ship `docs/learning/` + `WRK-051` Project Switcher/Export, `WRK-052` C Monitor A/B, `WRK-053` Zen Mode & `WRK-055` Zero-Dep MIDI/MusicXML/PDF

- **Decisions:** `DEC-071`, `DEC-072`, `DEC-073`, `DEC-074` (see [DECISIONS.md](DECISIONS.md)).

### Kaizen

- **Learned:** (1) Keeping new UI features in dedicated mixins (`ui/gesso/projects_modal.py`, `ui/gesso/zen_transport.py`) and pure stdlib modules (`core/interchange.py`, `engine/project_io.py`) after Session 033's modularization let four full roadmap cards ship cleanly with zero `L02-vertical-file-size` lamps; (2) rendering real `pdftoppm` PNGs of our zero-dep PDF exporter immediately caught tight 4-flat header spacing and touching adjacent syllables (`"nemars"` → `"nen  mars"`).
- **Mistakes & mechanism:** (1) Initial `WRK-051` Topbar layout shifted `?` away from `vw - 210` (caught by `tests/test_mixer_complete.py::test_in_context_help_popover_adapts_by_view_and_stays_compact`) → restored canonical `?`/`Undo`/`Redo` anchors with responsive `◫`/`⬇`/`¶` sizing across `1219 px`–`1440+ px`; (2) `WRK-053` `track.resync` initially called `cascade_stale_procedural_phrases(g)` without `root_id` (caught immediately by `tests/test_wrk053_zen_mode_and_resync.py`) → switched to direct derived-phrase stale refresh before take recompute; (3) `L01-cold-start-size` caught `DECISIONS.md` crossing `40.8 KB` → archived `DEC-050..059` verbatim to `docs/archive/DECISIONS-2026-12-early.md`.
- **Next:** Ready to pull `WRK-050` (Finnish SVS word-boundary & quantity clarity), `WRK-029` (Live MIDI controller input), or `WRK-054` (Live mic/audio recording).

## 2026-12-23 — Session 033: 5S Lean Maintenance Audit, `BUG-056` Fail-Closed Gate Fix, `DECISIONS.md` Split & Monolith Modularization

- **Decisions:** `DEC-068`, `DEC-069`, `DEC-070` (see [DECISIONS.md](DECISIONS.md)); also logged commit `3342a2b` (Song Title `#project.title` & Memories `#project.notes` canonical text nodes).

### Kaizen

- **Learned:** Applying `~/lean/LEAN.md` Session 002's 5S hygiene audit directly to `super-studio` caught four silent governance drifts (`G04` checking `0/55` dated bugs, `225 KB` cold-start ledgers, untracked `670 MB` `albums/`, stale Day-1 docs) and surfaced five vertical monoliths led by `ui/gesso_app.py` (`14,924 L`). Mixin + shared-export decomposition split all five below `2,000 L` with zero API churn.
- **Mistakes & mechanism:** `check_bugs_schema()` matched bare `status == "fixed"` and failed open on unrecognized statuses (`BUG-056`) -> upgraded `tools/gate.py` to fail closed via `BUG_STATUS_RE` + 10-mutation `--self-test`, split `DECISIONS.md` (`G05` validated), archived old `Done`/`Fixed` history under `docs/archive/`, added non-blocking `L01`/`L02` advisory lamps, added `albums/` to `.gitignore`, modularized `ui/gesso/`, `ui/cmd/`, `engine/runner_*`, `ui/http_server.py`, and `core/arrange.py`, moved song scripts into `tools/songs/`, and standardized `specs/` status headers.
- **Next:** Factory floor spotless (`0` `L01`/`L02` lamps, `7/7` gates, `242` tests); ready to pull the next roadmap feature card from `WORK.md` (`WRK-029`, `WRK-050`, or `WRK-051`).

## 2026-12-22 — Session 032: Ship `WRK-038` Notation Editor & Partituuri (`SPEC-032`) + `WRK-037` Portable Gestate WASM Audio FX Cartridges (`SPEC-033`)

- **Decisions:** `DEC-050`–`DEC-067` (archived in [DECISIONS.md](DECISIONS.md)).

### Kaizen

- **Learned:** (1) Benchmarking real full-length 10-channel WASM FX projects (`kokeilu3_kaleidoskooppi`, 150 s) caught an x86 IEEE-754 subnormal trap (`27.6 s -> 0.19 s`, `146×` speedup) and a 4,021-hit C `soft_limit` cliff (`0.98 -> 0.753`) that short 2 s test clips never reached; (2) live playback and offline bounce must share identical clip-edge micro-fades (`8 ms` / `25–250 ms`), otherwise offline WAVs sound clean while live editor playback pops on non-zero takes; (3) ear-checking on both full-range monitors and laptop speakers reveals upper-bass masking (`200–400 Hz`) and `2–6 kHz` vocal/shimmer harshness immediately.
- **Mistakes & mechanism:** (1) `soft_limit(x)` used `if (|x| > 0.98) return tanhf(x)` without checking continuity at the threshold (`tanhf(0.98) = 0.753 != 0.98`) -> now pinned by monotonic/max-step ramp test `test_bug055_smooth_soft_limit_zero_cliff_and_live_clip_edge_declick`; (2) `lab_board` omitted `capture_wheel=True` when first drawn -> now asserted across all 4 board hit regions in `test_bug052_lab_board_wheel_and_scrollbar_vertical_horizontal_scroll`.
- **Next:** Working tree clean on `main`; next roadmap candidates in `WORK.md` are `WRK-034` (project format compatibility & self-contained project bundle), `WRK-029` (live MIDI controller input), and `WRK-050` (Finnish SVS word-boundary & quantity clarity).

## 2026-12-21 — Session 031: Fix `BUG-032`/`033`/`034`, Ship 6:00 *"Neito Pulassa"* (`tools/generate_neito_pulassa.py`) & Deluxe Remaster of *Ihminen, Kone ja Talvi*

- **Decisions:** `DEC-043`–`DEC-049` (archived in [DECISIONS-2026-12-early.md](docs/archive/DECISIONS-2026-12-early.md)).

### Kaizen

- **Learned:** Real human-reference `mode="morph"`/`mode="sculpt"` preserves `ZeroShotTimbreEncoder`'s consonant articulation manifold far better than pure vowel-sweep `mode="synth"`, and DAW-style terminal automation latching (`beats >= last_end_beat`) is essential whenever clip/reverb tails extend past the last arranged bar.
- **Mistakes & mechanism:** (1) Initial `test2` extension copied the original `mode="synth"` reference and `B4–G5` range without dry-stem ear-checking -> isolated via 8-way XPU A/B and fixed along with `BUG-032`; (2) five earlier winter-album scripts used `x`/`y` instead of `beat`/`value` on `curve_outro`, and `evaluate_automation_samples()` snapped back to `0 dB` after `end_beat` -> both caught by Henri's ear-check & RMS tail inspection and permanently fixed via `BUG-034` + regression test.
- **Next:** Commit starter engine defaults + `BUG-040`/`041`/`042` + `WRK-037` (Gestate WASM FX Cartridges) whenever Henri wants; future sessions can pull `WRK-037` (Gestate WASM FX Cartridges) or `WRK-034` (Project Format Compatibility & Self-Contained Bundle).

## 2026-12-21 — Session 030: Ship `WRK-031` Label Propagation & Clip Tails (`SPEC-027`), `WRK-028` Automation Presets & GPU Curve Editor (`SPEC-028`), and `WRK-033` Track Multi-Select, Copy/Paste & Cross-Lane Auto Drag (`SPEC-029`)

- **Decisions:** `DEC-041`–`DEC-042` (archived in [DECISIONS-2026-12-early.md](docs/archive/DECISIONS-2026-12-early.md)).

### Kaizen

- **Learned:** (1) Checking `audio.render.*` vs `render.*` command prefixes in `core/graph.py` immediately caught that `StudioRunner` names audio renders `audio.render.<engine_id>`. (2) Auto-advancing `offset_beat` past conflicting same-`(channel, param)` automations on `Ctrl+D`/`Ctrl+V` prevents frustrating `OverlappingAutomationError` failures during rapid multi-item arranging while preserving strict overlap validation on explicit `track.move_auto`.
- **Mistakes & mechanism:** Visual PNG inspection of `/tmp/curve_editor_spec028.png` caught slightly clipped preset button labels at `56 px` (`Fade Ou`, `Duck / D`) -> widened preset buttons to `68 px` with crisp short labels and re-verified zero clipping across both `/tmp/curve_editor_spec028.png` and `/tmp/track_spec029_multiselect.png`; full `pytest -q tests` (`172 passed, 9 skipped`) + `tools/gate.py` 7/7 green.
- **Next:** Ready to commit `WRK-031` + `WRK-028` + `WRK-033`, or pull `WRK-029` (Live MIDI Controller Input) / `WRK-030` (Expanded Gestate WASM Cartridge Library) next!

## 2026-12-21 — Session 029: Ship `WRK-032` Composable Stackable Note Shells ("Nuottikuoret") & Lead-In/Tail-Out Note Slides (`SPEC-026`)

- **Decisions:** `DEC-040` (archived in [DECISIONS-2026-12-early.md](docs/archive/DECISIONS-2026-12-early.md)).

### Kaizen

- **Learned:** Applying `slide` directly to `GestureStream.nominal_midi` (outside the `±200c` `pitch_dev_cents` clamp) unlocks full multi-semitone / octave glides in Gestate WASM cartridges (`gestate_violin_v1` glided `364.7 Hz → 435.0 Hz → 342.9 Hz` in `67.8 ms`!) while keeping `vibrato` cleanly in `pitch_dev_cents`.
- **Mistakes & mechanism:** Caught a missing `Sequence` typing import in `engine/wasm_synth_engine.py` and verified `ScreenCanvas.polyline` + `polygon` signatures via `inspect.signature` before emitting curves/diamonds -> zero runtime errors on first render, visually verified `/tmp/note_shells_piano_roll.png` clean with zero overlap, full suite `167 passed, 9 skipped`, and `tools/gate.py` 7/7 green.
- **Next:** Ready to commit `WRK-032` and try gothic violin slides in `test2` (or pull `WRK-031` Derived Label Propagation & Track Clip Lead-In/Tail Markers next!).

## 2026-12-21 — Session 028: Ship `WRK-026` Track Lane & Mixer Channel Reordering (`SPEC-024`) and `WRK-027` Phrase Time Signatures & Mid-Track Meter Changes (`SPEC-025`)

- **Decisions:** `DEC-037`–`DEC-039` (archived in [DECISIONS-2026-12-early.md](docs/archive/DECISIONS-2026-12-early.md)).

### Kaizen

- **Learned:** (1) Omitting default canonical fields (`pending=False`, `time_sig="4/4"`, empty `meter_changes`) inside `core/kinds.py` normalizers lets new studio capabilities ship with zero content-hash churn across existing projects and tests. (2) Measuring per-FX-module RMS & band tilt directly on real user projects (`test2`) pinpointed both the `+4.7 dB` uncompensated `drive` jump and `-6.7 dB` uncompensated peak-detector compressor loss in minutes.
- **Mistakes & mechanism:** Visual PNG inspection of `track_mid_meter_changes.png` caught inner beat lines drawing over meter header pills (`WRK-027`); in `BUG-030` initial verification, calling `audio.seek(b32)` before the first `fill()` after `publish_scene(..., start_frame=0)` got reset by the pending slot install, caught immediately by checking beats 0..32 vs 32..64 RMS. Verified `pytest -q tests` (`164 passed, 9 skipped`) + `tools/gate.py` 7/7 green.
- **Next:** Ready to commit `WRK-026` + `WRK-027` + `BUG-030` (or pull `WRK-028` Interactive `curve` Editor + HTML-style 1-Click Automation Presets next!).

## 2026-12-21 — Session 027: Ship `WRK-025` Non-Blocking Render & Recompute Queue, Queued/Rendering Node States & Empty Take Placeholders (`SPEC-023`)

- **Decisions:** `DEC-036` (archived in [DECISIONS-2026-12-early.md](docs/archive/DECISIONS-2026-12-early.md)).

### Kaizen

- **Learned:** (1) Auditing `StudioApp._lock` caught the hidden freeze that a simple background thread wouldn't solve: snapshotting immutable `RenderRequest`s (and an isolated `ProvenanceGraph.from_dict(graph.to_dict())` copy for DSP arrangement/mix bounces) makes heavy work 100% lock-free in `< 2 ms` with zero race conditions. (2) Keeping `_sync_render_anchor()` aware of matching `pending=True` placeholders prevents the Phrase Editor's bottom Take Bar from clearing while a freshly queued placeholder is rendering.
- **Mistakes & mechanism:** First visual check of `queued_and_rendering_track.png` caught that `live_render` Topbar overlay wasn't re-emitted inside `_render_studio()` when `render_busy` was True -> added a 2-line patch inside `_render_studio()` + queue status in Canvas Node Inspector and re-verified both PNGs (`RENDERING 0.3s · Acoustic Piano +1q` clean and zero overlap).
- **Next:** Ready to commit `WRK-025` and enjoy lag-free scrolling + non-blocking queued rendering while composing!

## 2026-12-21 — Session 026: Eliminate Track Timeline Scroll Lag (`BUG-029` / Gesso `BUG-003`) — 28× Faster Scroll + Fast PCM24 Peaks + Vertical Lane Scroll

- **Decisions:** `DEC-035` (archived in [DECISIONS-2026-12-early.md](docs/archive/DECISIONS-2026-12-early.md)).

### Kaizen

- **Learned:** Always profile BOTH sides of the IPC boundary (Python frame builder AND Rust `HeadlessSession.apply()`) on real multi-clip projects: Python `build_update_messages()` looked fast (`~4 ms`) once warm, while Rust `parse_json()` was quietly burning `350–390 ms/frame` in an `O(N²)` `from_utf8(&self.bytes[self.pos..])` loop! Also checking real project WAV headers revealed `PCM_24` (`sampwidth=3`, 10 MB files) as the common format, so subsampling raw 3-byte frames before bit-unpacking yielded a 15× cold-scroll speedup.
- **Mistakes & mechanism:** Initially checked `ev.get("local")` in `_on_wheel` for lane-rail vertical scrolling, which is only sent on pointer events while `CanvasEvent::Wheel` sends logical `screen: [x, y]` -> caught immediately by the headless rail-wheel verification run (`tr_scroll_y = 0.0`), switched to `ev.get("screen")[0] < tx + TR_LANE_W`, and locked in `test_bug029_fast_track_scroll_peaks_and_vertical_lanes`.
- **Next:** Ready for smooth 60+ FPS arranging & scrolling on `/home/henri/super-studio-projects/test`!
