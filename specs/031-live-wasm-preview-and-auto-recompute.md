# SPEC-031: Live WASM Cartridge Preview, Audition & Auto-Recompute (`WRK-036`)

**Status:** Verified (shipped)

> Shared seam across `engine/wasm_synth_engine.py` (`skip_eval=True` low-latency preview mode) and `ui/gesso_app.py` (live WASM Piano Roll / Step Sequencer playback, Voice Editor `♪ Audition` & `⚡ Live` debounced auto-recompute for stale WASM takes).

## Motivation

Gestate WASM cartridges (`models/wasm/*`) synthesize stereo 48 kHz physical-modeling instruments in ~35–80 ms on CPU with zero GPU usage. Previously, tweaking a WASM cartridge knob only marked downstream takes `STALE` without updating audio, Piano Roll preview always played the built-in 3-harmonic synth even when a WASM cartridge was chambered, and Voice Editor had no instant `♪ Audition` button to hear knob tweaks.

## Invariants

1. **Low-Latency Preview Flag (`skip_eval`)**: When `request.params.get("skip_eval")` is truthy, `WasmSynthEngine.render()` skips offline `measure_pitch_fidelity` / `measure_chroma_fidelity` evaluation while preserving identical audio synthesis, reducing warm render time from ~260 ms to ~35–60 ms.
2. **Chambered WASM Live Phrase Preview (`play_mode == "melody"`)**:
   - When the active chambered Voice (`selection_by_kind["voice"]`) has `engine_id == "wasm_synth"` and resolves to a valid cartridge, `_sync_audio_for_melody()` renders the active phrase directly through `WasmSynthEngine` (`skip_eval=True`) with the voice's current knobs, `gesture_style`, `intensity`, `expression_strength`, and Note Shells, publishing it seamlessly to `LiveAudioEngine` (preserving playhead position on live edits and knob tweaks).
   - `_active_melody_live_sig()` includes `(voice.id, voice.content_hash)` whenever the chambered voice is `wasm_synth`, so turning a WASM knob while looping a Phrase immediately hot-swaps the audio.
   - Non-WASM voices (`acestep`, `finnish_svs`, `stem_synth`, `guide_synth`) keep the existing zero-latency `AuditionSynthSlot` / `render_notes_to_guide` path unchanged.
   - Clicking `⚡ Guide` (`btn_preview_guide`) while a `wasm_synth` voice is chambered renders synchronously through `wasm_synth` (instead of overriding to `guide_synth`), while non-WASM voices keep `guide_synth`.
3. **Instant `♪ Audition` in Voice Editor**:
   - Clicking `♪ Audition` on a `wasm_synth` voice renders a short deterministic test motif (`C4–E4–G4–C5` melodic arpeggio for pitched cartridges, or a 1-bar kick/snare/hat/crash groove using `cart.drum_map` for drum cartridges) via `WasmSynthEngine` (`skip_eval=True`) and plays it immediately in `LiveAudioEngine` without mutating the DAG.
4. **Debounced `⚡ Live` Auto-Recompute (WASM-Only Safety)**:
   - Voice Editor exposes a `⚡ Live` toggle (`wasm_live_auto_recompute`, default `True`).
   - Editing any knob, style, intensity, expression, reset, or cartridge on a `wasm_synth` voice schedules a 180 ms debounced recompute (`flush_wasm_live_recompute()`).
   - On flush, only **active/in-use or currently selected stale `realization` nodes whose derivation command is `audio.render.wasm_synth`** downstream of that voice are enqueued on the background render queue — heavy GPU takes (`acestep`, `finnish_svs`, `stem_synth`) are NEVER auto-enqueued.
   - When background recompute completes, `BUG-036` live sync automatically hot-swaps the updated audio into active Track or Take playback.

## Worked Examples

### POS-1: Live WASM Piano Roll playback follows note edits & knob tweaks
- User chambers `voice_marimba` (`engine_id="wasm_synth"`, `model_ref="gestate_marimba_v1"`) and starts Phrase playback (`play_mode="melody"`).
- `LiveAudioEngine` receives real `gestate_marimba_v1` stereo PCM (channel `"melody_wasm"`).
- User runs `voice.update voice_marimba knob.brightness=0.95` while playing → `_active_melody_live_sig()` changes → audio hot-swaps live while preserving playhead position.

### POS-2: `⚡ Live` auto-recomputes Track-placed WASM takes when knobs move
- Track contains a clip backed by a `wasm_synth` realization from `voice_bells`.
- User tweaks `knob.decay=0.8` on `voice_bells` with `wasm_live_auto_recompute=True` → flush enqueues that stale realization → background worker recomputes it and updates Track playback live.

### NEG-1: `⚡ Live` OFF or non-WASM voices never auto-recompute
- With `wasm_live_auto_recompute=False`, tweaking a WASM knob marks downstream takes `STALE` without enqueuing any background render.
- Editing an `acestep` or `finnish_svs` voice NEVER triggers WASM live auto-recompute.
