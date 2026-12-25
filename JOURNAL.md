# Engineering Journal (`JOURNAL.md`)

> Rolling newest-first handoff log (`<= 10` entries, `< 40 KB`, enforced/monitored by `tools/gate.py`). Settled decisions (`DEC-NNN`) live in [DECISIONS.md](DECISIONS.md). Never duplicate `git log`.

## 2026-12-25 — Session 045: Ship `WRK-058` Sampler (`SPEC-064`), `WRK-075` `.ss` CLI (`SPEC-065`), `WRK-073` Clip Trim/Split (`SPEC-066`), Fix `BUG-074` Tail Grids & Ship `WRK-071` Audio-to-MIDI (`SPEC-067`)

- **Decisions:** `DEC-091`, `DEC-092`, `DEC-093`, `DEC-094` (see [DECISIONS.md](DECISIONS.md)).

### Kaizen

- **Learned:** (1) Exact FFT-accelerated YIN CMND (`d(tau) = E0 + E_tau - 2*irfft(conj(Xa)*Xb)`) on 16 kHz mono audio runs in `< 100 ms` CPU on real 6 s singing recordings (`models/voices/henri_vocal.wav`) with ~1.3 cent precision and zero octave spikes after 5-frame voiced median smoothing + same-pitch RMS re-attack segmentation; (2) refining `WRK-058` STFT onset peaks forward inside `[h_i*hop, h_i*hop+win]` sharpened transient alignment to `< 3 ms`; (3) unifying all 3 Track clip trim/fade paths onto `engine/mixer_dsp.py::extract_trimmed_faded_clip_segment()` eliminated `Trap T03` fade divergence (`< 1e-4` live vs offline parity) and extending `core/rhythm_grid.py` with `min_beat` unlocked custom triplet/quintuplet/swing grids across both Front & Back Tails (`BUG-074`).
- **Mistakes & mechanism:** (1) Initial `engine/audio_to_midi.py::_snap_pitch_to_key` unpacked `parse_key_signature` as `(root_pc, scale_pcs)` instead of `(root_pc, mode)` + `SCALE_INTERVALS[mode]` -> caught immediately on first pytest run; (2) initial `BUG-074` ruler span pills used translucent `alpha=75` letting `+Tail` bleed through `÷5` -> caught by PNG inspection (`/tmp/bug074_tails_custom_grid.png`) and fixed with opaque dark-amber fill; (3) `ui/server.py` briefly hit 2,002 L (`L02`) and `WORK.md` crossed 40.3 KB (`L01`) -> caught immediately by `tools/gate.py`, archived 4 older Done cards and tightened imports back to 0 lamps.
- **Next:** `WRK-058`, `WRK-075`, `WRK-073`, `BUG-074`, and `WRK-071` are all complete (`WORK.md` `## Now` open, 0 open bugs, `tools/gate.py` 7/7 + 0 lamps). Next local candidates: `WRK-072` (Elektron Step Sequencer P-Locks & polymetric lanes) or `WRK-074` (Microtonal `.scl`), or Modal GPU `WRK-013` (SVS v3).

## 2026-12-24 — Session 044: Fix `BUG-069`–`BUG-073`, Ship `WRK-069` Score Live Draft (`SPEC-062`) & Ship `WRK-070` Unified Track Composition (`SPEC-063`)

- **Decisions:** `DEC-089`, `DEC-090` (see [DECISIONS.md](DECISIONS.md)).

### Kaizen

- **Learned:** (1) Pure-stdlib AST undefined-name checks quickly isolated `ui/gesso/audio.py:1536` (`BUG-070`), and reproducing live on `luonnos_2026-12-24_01` caught companion `_live_fx_cache` NumPy truthiness crashes; (2) `StudioRunner.find_unused_take_ids()` verifying both `compute_in_use_ids()` and zero `owner_ids` makes DAG `×N` prune safe for `score.to_track` sub-tracks (`BUG-072`); (3) unifying multi-instrument composition directly onto `Track` (`core/track_context.py` + `draft_phrase` clips + `ui/gesso/track_compose.py` `Timeline | Roll | Sheet` + Phrase Revolver Track-Context ghosts + score-free `import.midi` + 1-click Outliner `◉`/`✦` pick-or-render & `◈` in-place voice chambering) eliminates the 5-hop `Score` detour cleanly while keeping legacy `score` projects 100% readable and all `ui/gesso/*.py` modules under the 2,000-line `L02` budget.
- **Mistakes & mechanism:** (1) Initial `WRK-069` `_resolve_score_draft_plan()` targeted the Score's own sub-track at beat 0 instead of `Main Arrangement` (`_preferred_score_context_track()`), and initial `PRE-ROLL` badge overlapped the top staff card -> caught by tests & PNG inspection; (2) initial `ui/gesso/track_compose.py` called `draw_staff_system` / `st.staff_key` instead of `draw_engraved_staff` / `st.staff_id`, and the Track Roll footer hint sat right above the horizontal scrollbar -> caught immediately by `pytest` + headless PNG visual inspection; (3) `project_track_staves()` initially inherited alphabetical channel sorting from `extract_track_phrase_events()` instead of ranking by the root Track's `lanes` list (`BUG-073`) -> caught live by Henri on `luonnos_2026-12-24_01`, fixed with canonical lane ranking + visible-window Roll pitch auto-framing.
- **Next:** Queue open (`WORK.md` `## Now` empty, 0 open bugs, `tools/gate.py` 7/7 + 0 lamps). Ready for Henri's next songwriting session or `WRK-058` (Sampler & Transient Slicer).

## 2026-12-24 — Session 043: Fix `BUG-068` (`konehuone_heraa` 152 s → 1 s Play) & Ship `WRK-068` Choir Instruments (`gestate_choir_v1` WASM + Finnish SVS Multi-Singer Choir, `SPEC-061`)

- **Decisions:** `DEC-088` (see [DECISIONS.md](DECISIONS.md)); also committed & pushed `BUG-068` (`d223b28`).

### Kaizen

- **Learned:** (1) Ear-checking `gestate_choir_v1` v1 WAV immediately caught a catastrophic DSP bug that flat numerical checks missed: in Gestate, `pmSelf` depth is in *turns* (`2π` radians), so `0.48` turns (`3.01 rad`) crossed the `1/(2π) ≈ 0.159` turns chaos threshold into jet-engine hiss, AND `bandpassSvf` needs `res=0.86..0.90` (not `0.58`) for sharp vocal formants — fixing both turned v2 into unmistakably clear `Mmm → Ooh → Oh → Aah → Eeh` (`820 → 2032 Hz`) cathedral vocals; (2) sequential single-worker multi-singer SVS blending (`plan_choir_singers()` with distinct `models/voices/` timbres, zero-mean `±5..10c` pitch drift, `±14..22 ms` non-overlapping note jitter, staggered vibrato, and symmetric stereo pan) rendered `"Yö on hiljainen, tähdet loistaa"` in 4-singer SATB stereo (`97.8%` `oct_fold`, `side/mid=0.43`) cleanly on the single Intel Arc XPU with zero metallic flanging.
- **Mistakes & mechanism:** (1) Initial `gestate_choir_v1` v1 used `pmSelf fCur 0.48` and `res=0.58` without checking `/home/henri/gestate/gestate/synth.ges` first -> caught immediately by Rule #4 ear-check (`read_file` on WAV), fixed cleanly in v2; (2) initial `test_wrk068_choir_wasm_and_svs.py` called `load_cartridge(zip_path)` instead of `import_sswasm_archive()` -> caught by first pytest run and updated to test real zip import end-to-end.
- **Next:** Queue open (`WORK.md` `## Now` empty, 0 open bugs, `tools/gate.py` 7/7 + 0 lamps). Both `gestate_choir_v1` (polyphonic vowel-morphing cathedral choir) and Finnish SVS Choir Ensemble (`2–6` singers, `Mixed SATB / Female SA / Male TB / Same`) are ready for Henri to compose with!

## 2026-12-24 — Session 042: Fix `BUG-066`/`067` & Ship `WRK-066` Score Piano-Roll Ghost Notes (`SPEC-059`) + `WRK-067` Bar-Scoped Key Modulations (`SPEC-060`)

- **Decisions:** `DEC-086`, `DEC-087` (see [DECISIONS.md](DECISIONS.md)).

### Kaizen

- **Learned:** (1) Sharing `_sc_shared_measure_x0` / `_sc_shared_measure_w` between Score Sheet engraving and Score Piano Roll (`ui/gesso/score_roll.py`) gave instant horizontal scrollbar, live cyan playhead, and `_follow_playhead_scroll` parity with zero duplicated transport logic; (2) biasing auto-framing slightly toward visible ghost instruments (plus colored 88-key register-radar ticks inside `score_roll_vscroll`) makes multi-octave counterpoint effortless; (3) computing `compute_key_change_regions()` once in pure `core/notation.py` let Sheet engraving, MusicXML/PDF export, Phrase Piano Roll, and Score Roll all follow bar-scoped modulations cleanly with zero `v1` hash drift (`key_changes` omitted when empty); (4) leaving default Score staff `label == ""` instead of freezing initial Voice names eliminated stale swapped staff labels (`BUG-067`) permanently.
- **Mistakes & mechanism:** (1) A multi-occurrence `edit_file` target (`if rid == "score_canvas":`) in `ui/gesso/handlers_input.py` matched both `_on_pointer_down` and `_on_wheel` (mirroring `BUG-066` itself!) -> caught immediately by `test_gesso_phrase_score_view_and_multi_stave_partituuri_ui`; always include enough surrounding context when branch names recur; (2) initially called nonexistent `resolve_instrument_spec` instead of `core.instrument_ranges.resolve_instrument_range` -> caught immediately by the headless PNG render on `luonnos_2026-12-24_01`; (3) one `score.update_staff` edit briefly dropped `if "clef" in kw:` -> caught immediately by reading back the edited block and restored before running tests.
- **Next:** Queue open (`WORK.md` `## Now` empty, 0 open bugs, `tools/gate.py` 7/7 + 0 lamps). Ready for Henri to compose with `Sheet | Roll` ghosts & bar-scoped key modulations on `luonnos_2026-12-24_01`, or pull `WRK-058` (Sampler & Transient Slicer).

## 2026-12-24 — Session 041: Fix `BUG-064`/`065`, Ship `WRK-057` MIDI CC-Learn, `WRK-062` WASM Knob Automation, `WRK-063` Track Tempo Map, `WRK-064` Phrase-Local Automations, `WRK-065` Quick Sketch & Rename, `playing_tips`, `gestate_sword_steel_v1` & Album 5 (*Titaanien Muisti*)

- **Decisions:** `DEC-082`, `DEC-083`, `DEC-084`, `DEC-085` (see [DECISIONS.md](DECISIONS.md)).

### Kaizen

- **Learned:** (1) Rust Gesso's `active_modal_layer()` computes `max(widgets.layer, hit_regions.layer)` (`BUG-064`) — keeping every modal widget AND hit region uniformly at `layer=10` guarantees clicks/inputs/wheel always work; (2) separating `MAX_SYNTH_FRAMES` (10 min) and `MAX_AUDIO_FX_FRAMES` (20 min) fixed > 3 min live Send Play (`BUG-065`); (3) closed-form analytical `TempoMap` integration gave `< 1e-10` round-trip invertibility and 1-sample live/offline parity, and adding `inputs["auto_curves"]` + `extract_structural_refs("phrase")` gave automatic `curve -> phrase -> take` lineage & `STALE` invalidation; (4) ear-checking `gestate_sword_steel_v1` v1 caught overly bell-like fundamental pitch -> removing sine fundamental on high `clash` + using 8+8 dense high-steel blade modes turned v2 into unmistakable Hollywood sword clashes & scabbard draws, and Henri's ear on *Teräksen Laulu* confirmed Erhu needs long `0.5–1.2 b` *huayin* slides (now immortalized as `◆ Playing Tip` in `cartridge.json` & Voice Editor!).
- **Mistakes & mechanism:** (1) `flatten_track()` normalized `:` to `_` dropping `voice:`/`fx:` keys -> fixed to preserve prefixes; (2) `render_automated_wasm_clip_audio()` had `and` instead of `or` in clip-overlap check -> fixed so Track overrides stay range-scoped; (3) `wasm_synth_engine.py` passed unmapped `guide_notes` to `apply_shells_to_gesture_stream()` under a Tempo Map -> fixed to pass tempo-mapped `shell_notes` so Erhu `slide` shells track accelerandos/ritardandos cleanly; (4) PNG visual check on Voice Editor caught Chinese tofu characters in `gestate_erhu_v1` preset names -> replaced with `(Jiangnan)` / `(Erquan)`.
- **Next:** Queue open (`WORK.md` `## Now` empty, 0 open bugs, 0 `L01`/`L02` lamps). Album 5 (*Kaikukone — Titaanien Muisti*, 5 chapters `14:18`, 1080p MP4 + art + FLAC/MP3/M4A) is packaged and ready whenever Henri chooses to release it; next local candidate is `WRK-058` (Sampler & Transient Slicer).

## 2026-12-24 — Session 040: Ship `gestate_monolith_bell_v1` + Stereo `gestate_hull_tear_v1`, Compose *"Rautajättiläinen"* & Ship `WRK-061` Scalable Cartridge Browser & 2D Timbre Map (`SPEC-053`)

- **Decisions:** `DEC-081` (see [DECISIONS.md](DECISIONS.md)).

### Kaizen

- **Learned:** (1) Gestate's `wrapFold(x)` folds only once around `±1.0` (`sign(x)*2 - x`) and grows unboundedly for `|x| > 2`, causing sharp crackling on loud polyphonic chords (`gestate_monolith_bell_v1`) — replacing it with bounded `C∞` `sin(2.2 * softClip(x * d))` + fast `2 ms` polyphonic compression eliminated all `2,226` clipped samples while keeping the glacial iron shimmer; (2) Gesso modals MUST draw onto a separate `ScreenCanvas` patched via `ctx.patch_overlay("modal_popover", ov.commands, z_layer=10)` with `layer=10` on modal widgets, otherwise underlying editor sliders/dropdowns bleed over the modal; (3) visually inspecting rendered PNGs immediately caught `⌕` (`U+2315`) tofu boxes (replaced with verified crisp `◈`).
- **Mistakes & mechanism:** (1) Initial `gestate_monolith_bell_v1` & `gestate_hull_tear_v1` drove high-Q `resonate` outputs too hot into `brickwall 0.92`, and `cartridge_browser.py` initially called `sc.circle`/`sc.line` + float `C(0.02,...)` + `controller.get_bpm()` instead of Gesso's `rounded_rect`/`rect`, integer `0..255` `C(...)`, and `self._get_bpm()` -> every defect caught immediately by ear-checking WAV renders, headless tests, and PNG inspection; (2) all 32 built-in cartridges now carry rich `family`/`tags`/`description` metadata, and `WRK-061` verified cleanly (`5/5` new tests, `5/5` golden compat tests, `294` full-suite passes, `tools/gate.py` 7/7 + 0 lamps).
- **Next:** Queue open (`WORK.md` `## Now` empty; next candidates `WRK-013`, `WRK-012`, `WRK-057`, `WRK-058`). Ready to commit recent sessions or explore *Rautajättiläinen* & the new `◈ Browse…` / `2D Timbre Map` in Super Studio!

## 2026-12-23 — Session 039: Ship 8 New Gestate WASM Cartridges (`Erhu v6`, `Theremin`, `Stepper Motor`, `Robot Voice FX`, `Waterdrop`, `Posterize`, `8-Bit Crush`), `1/32` ARP Rate, `WRK-061` Roadmap Card & Two Full YouTube Albums (*Pyörivä nauha* + *Aikaportti*)

- **Decisions:** Added `WRK-061` (Scalable Cartridge Browser, Taxonomy & 0.2 s Audio-Fingerprint Discovery) to `WORK.md` `## Next`.

### Kaizen

- **Learned:** (1) Physical-modeling waveguide cues beat raw subtractive approximations by miles — upgrading `gestate_erhu_v1` to v6 with a bow-position Helmholtz comb (`tap 256`) + rosin-excited fractional-delay string waveguide (`slide 1024`) + rosewood `allpass` box eliminated brass-horn timbre completely (`440.00 Hz +0.0 cents`), and modeling NEMA-17 motor frame resonances in `gestate_stepper_v1` immediately sounded like a real singing 3D printer; (2) ear-checking `SVS 2.0 → Chalk Bow → 8-Bit Bitcrush` (`alien_tekno`) and `SVS 2.0 → Vintage Robot Voice FX` (`cyber_city_2099`, `0.000000000` idle silence) unlocked wild sci-fi vocal synthesis directly from existing modular FX; (3) visually verifying rendered MP4 frames (`aikaportti_frame_01.png`, `aikaportti_frame_06.png`) guaranteed zero glyph tofu and exact left-card alignment against custom 16:9 art.
- **Mistakes & mechanism:** (1) `gestate_stepper_v1` initially declared `@style: plucked_keys` (unknown to `GESTURE_STYLES`) -> caught on first audition and fixed to `keyboard_synth`; (2) high-register waterdrops (`MIDI 78–90` + bitcrush) sounded shrill in `alien_tekno` -> ear-checked & dropped an octave with larger `drop_size=0.72` and warm EQ; (3) `gestate_bitcrush_8bit_v1` real knob IDs are `bits/crush/tone/wet` -> always inspect `cartridge.json` knob IDs directly rather than recalling from memory.
- **Next:** Queue open (`WORK.md` `## Now` empty, `WRK-061` top of `## Next`), Albums 3 (*Pyörivä nauha*, 26.12.) and 4 (*Aikaportti*, 31.12.) fully packaged for YouTube, `tools/gate.py` 7/7 green. Ready for a clean commit + `WRK-061` next session!

## 2026-12-23 — Session 038: Ship `WRK-060` Phrase Front & Back Tails ("Etuhäntä & Takahäntä", `SPEC-052`)

- **Decisions:** `DEC-080` (see [DECISIONS.md](DECISIONS.md)).

### Kaizen

- **Learned:** (1) Super Studio's `realization` nodes, Track Timeline (`track_mixer.py`), live audio (`audio.py`), and offline bounce (`runner_mix.py`) already honored `lead_in_sec`, `core_duration_sec`, and `tail_sec`, so shifting `RenderRequest` notes by `+lead_in_beats` inside `engine/runner.py` gave full Track pickup-fill and overhang alignment with zero mixer/track rewrites; (2) visually inspecting `/tmp/wrk060_pr_tails.png` immediately caught `"+Tail"` touching `"+1"` at `26 px/beat` — switching to `"+T"` below `42 px/beat` made both Piano Roll and Track screenshots crisp with zero overlap.
- **Mistakes & mechanism:** (1) An `edit_file` target in `core/kinds.py` matched both `_normalize_phrase` and `_normalize_score`, inserting `lead_in_beats` into `_normalize_score` -> caught immediately by the full `pytest -q tests` run (`NameError`) and removed cleanly; (2) `ui/gesso/audio.py::_snap()` had `max(0.0, ...)` which would have clamped negative pickup clicks back to beat `0` -> caught while auditing negative-beat input paths and updated to `max(min_b, ...)`; (3) `phrase.set_tails` computed `trimmed_cnt` after reassigning `notes` -> caught by `test_wrk060_command_trim_undo_and_negative_errors` and fixed to `len(oob)`.
- **Next:** Queue open (`WORK.md` `## Now` empty, 0 open bugs, 0 `L01`/`L02` lamps, `288 passed, 9 skipped`). Ready for Henri's next songwriting session (try drum pickup fills with `←L 2` / `T 2→`!) or next roadmap card.

## 2026-12-23 — Session 037: Ship Name-Sorted DAG Canvas, `Leslie Rotary` FX + `Concert Tuba` WASM Cartridges & `WRK-059` Anti-Loop Creative Variation Flow (`SPEC-051`)

- **Decisions:** `DEC-079` (see [DECISIONS.md](DECISIONS.md)).

### Kaizen

- **Learned:** (1) Visually inspecting `dag_after_kind_az.png` caught that Gesso's `preserve_geometry=True` kept existing DAG cards frozen at old `(x, y)` positions when toggling sort mode — flipping `nb.preserve_geometry = False` for one relayout frame fixed it cleanly while preserving manual drags afterward; (2) ear-checking `gestate_leslie_rotary_v1` immediately caught `lowpassOnePole 0.22` starting static renders from `0 Hz` spin-up -> speeding control smoothing to `3.8 Hz` gave instant authentic Leslie swirl from beat 0; (3) ear-checking `huilun_lumo` and `tuolilla_pyorin` reaffirmed that real human Finnish voice references (`fi_baritone_pop.wav`, `fi_tenor_rock.wav`) avoid `mode="synth"` register flip-flops.
- **Mistakes & mechanism:** Adding `"→ Continue New Phrase"` to Phrase's right-click context menu bumped it from 10 to 11 items, crossing `open_context_menu`'s `len > 10` compact-row threshold (`32 -> 28 px`) and breaking `test_bug021`'s `del_idx * 32.0` click -> caught immediately by the full `pytest -q tests` run and fixed cleanly by raising the compact threshold to `> 11`.
- **Next:** Queue open (`WORK.md` `## Now` empty, 0 open bugs, 0 `L01`/`L02` lamps). Ready for Henri's next songwriting session or Modal GPU / local feature card (`WRK-013`, `WRK-057`, `WRK-058`).

## 2026-12-23 — Session 036: Fix `BUG-060`/`061`, Ship Live Revolver WASM MIDI + `Key: preview` FX Pipeline + `∞ Ring`, 5 New Gestate WASM Cartridges & *Musiikki elää taas* YouTube Album

- **Decisions:** `DEC-078` (see [DECISIONS.md](DECISIONS.md)).

### Kaizen

- **Learned:** (1) Ear-checking newly compiled Gestate `.ges` synths and FX on dense polyphonic chords (`Fmaj7 → Dm9 → Bbmaj7 → C9`) immediately caught `gestate_epiano_v1` pushing slightly hot into `brickwall 0.92` — lowering FM index & polyphonic headroom transformed it into velvety vintage Rhodes warmth; (2) real live MIDI jamming with `Tape Memory 5s` exposed two UX gaps unit tests didn't flag: stopped-transport VU meters stayed dark (`audition_peak` + idle meter polling fixed it) and `note_off` cut off 16-second tape tails (resolved cleanly by the `∞ Ring` toggle + 32-voice C sample bank + smooth `pitch=-1` fade-cut); (3) inspecting `~/gestate/examples/super/tapeloop.ges` revealed that a 5-second `slide (seconds 5.0)` buffer at `0.958` feedback + `±55 ms` slow warp + `reverb 3.5` produces true Basinski-grade decaying memory vs. a short 0.6 s cassette echo.
- **Mistakes & mechanism:** (1) `pw-record` without `--raw` wrote a 44-byte WAV header whose `0xFFFFFFFF` size parsed as IEEE-754 `NaN`, poisoning the live mic meter (`BUG-060`), and `ui/gesso/midi_mic.py` read nonexistent `audio.current_time_sec` instead of `audio.position_sec` (`BUG-061`) -> fixed both with desktop-mode regression tests; (2) `tools/export_gestate_fx.py` had a ternary precedence bug ignoring `# @id:` when compiling non-`source.ges` files -> fixed with explicit parentheses; (3) `L02-vertical-file-size` caught `ui/gesso_app.py` (2,009 L) and `ui/gesso/track_mixer.py` (2,002 L) crossing 2,000 L -> moved `_meter_push_loop` into `ui/gesso/zen_transport.py` and trimmed whitespace, returning to 0 lamps.
- **Next:** All local studio roadmap cards complete (`WORK.md` `## Now` open, 0 open bugs, *Musiikki elää taas* 11-track 1080p YouTube album packaged). Next session can pick either Modal GPU model training (`WRK-013` SVS v3 continuous emotion or `WRK-012` streaming MIDI-to-Score) or a local creative paradigm from `README.md` (`MIDI CC-learn / Mod Wheel / Pitch Bend`, `Sampler & Transient Slicer`, or `Step Parameter Locks`).
