# SPEC-103: Dynamic WASM Polyphony Pooling (`Poly` Selector in Voice Editor)

- **Work item:** `WRK-118`
- **Status:** Active
- **Layer seam:** `engine/wasm_cartridge.py` (`partition_notes_for_polyphony_pool`), `engine/wasm_synth_engine.py` (`WasmSynthEngine.render`), `ui/cmd/voice_score.py` (`voice.update polyphony=...`), `ui/gesso/editors_extra.py` & `ui/gesso/handlers_editors.py` (Voice Editor `Poly` selector)

## Problem & Goal

Each compiled Gestate WASM cartridge declares a fixed compile-time voice bank (`voices ... 6` or `8` for `voice_bank` synths, or `1` voice for `monophonic` cartridges). Freehand `∿ Draw` clouds (`◌ Cloud`), rapid mallet glissandos (`~ Arc`), and layered drone strata (`≡ Ribbon`) easily trigger `12–24+` overlapping ringing notes, causing voice stealing and abrupt tail truncation.

Instead of recompiling `.wasm` binaries, `WasmSynthEngine` pools multiple parallel instances of the exact same `synth.wasm` cartridge whenever a voice requests higher polyphony (`12`, `18`, `24`, `32`, or `Auto`), partitioning notes across virtual voice banks with release-tail awareness and summing the stereo outputs with `C¹` soft headroom protection.

## Contract

1. **Canonical Parameter (`voice.default_params["polyphony"]`):**
   - Accepted values via `voice.update <voice_id> polyphony=<val>`:
     - `"native"` (or `"default"`, `"off"`, `""`): removes `"polyphony"` from `default_params` (zero `v1` golden-fixture drift; strictly 1 single WASM instance).
     - `"auto"`: dynamically uses up to `MAX_POOL_INSTANCES = 8` instances (up to `48–64` voices for `voice_bank` or `8` voices for `monophonic`), spawning only the instances actually populated by overlapping notes + tails.
     - Integer in `1..64` (UI presets: `12`, `18`, `24`, `32` for `voice_bank`; `4`, `8`, `12` for `monophonic`): caps instance pool at `max(1, min(8, ceil(target / native_voices)))`.
   - Invalid values (non-integer strings other than `native`/`auto`/`default`/`off`, `< 1`, `> 64`) fail closed with `ValueError`.
2. **Tail-Aware Virtual Voice Partitioner (`engine/wasm_cartridge.py`):**
   - `normalize_polyphony_setting(raw) -> str | int | None`: returns `None` (`native`), `"auto"`, or `int` in `1..64`.
   - `partition_notes_for_polyphony_pool(notes, *, native_voices, polyphony, ring_tail_sec=0.8) -> list[list[ScoreNote]]`:
     - When `polyphony is None`, or `max_instances <= 1`, or `len(notes) <= native_voices`: returns `[list(notes)]` (strictly 1 instance, zero overhead).
     - Otherwise assigns notes chronologically across `max_instances * native_voices` virtual slots:
       1. Lowest `inst_idx` slot whose `ring_until <= t_on` (so sparse phrases never spawn unused instances!).
       2. Otherwise longest-released slot (`held_until <= t_on` with smallest `held_until`).
       3. Otherwise earliest-ending active slot (graceful oldest-note steal).
     - Returns only non-empty per-instance note lists.
3. **Parallel Execution & `C¹` Headroom Sum (`engine/wasm_synth_engine.py`):**
   - When `len(batches) > 1`, dispatches each batch through the warm `_WasmSynthWorkerPool` (`ThreadPoolExecutor`) with identical knobs, knob curves, tuning, and seed, then sums the stereo `float32` buffers.
   - Applies a `C¹`-smooth soft ceiling above `0.88` (asymptotic `0.96`) ONLY if `peak > 0.88`, keeping normal levels bit-exact while preventing dense-cloud digital clipping.
   - Reports `pool_instances: int` and `effective_polyphony: int` in `RenderResult.metrics`.
4. **Voice Editor UI (`ui/gesso/editors_extra.py` & `ui/gesso/handlers_editors.py`):**
   - Displays a crisp `Poly` dropdown (`voice_wasm_poly_sel`) in the top-right header of the WASM Cartridge panel (both `voice_bank` and `monophonic`), showing `Native (6v)` / `12v` / `18v` / `24v` / `32v` / `Auto` (or `Native (1v)` / `4v` / `8v` / `12v` / `Auto` on monophonic cartridges), zero overlap at `1280×720` and `1024×720`.

## Worked Examples

- **POS-01 (`Native` default parity):** A 6-voice xylophone with default `polyphony` (`None`) renders with `pool_instances == 1`, `effective_polyphony == 6`, and `"polyphony"` absent from `voice.default_params`.
- **POS-02 (`24`-voice xylophone cloud):** A dense 18-note xylophone cloud within `0.8 s` with `polyphony=24` partitions across `3` parallel instances (`pool_instances == 3`, `effective_polyphony == 24`), preserving ringing tails without voice stealing and zero clipping (`peak <= 0.96`).
- **POS-03 (`Auto` zero-overhead on sparse melody):** A sparse 3-note melody on `polyphony="auto"` produces only `1` non-empty batch (`pool_instances == 1`), paying zero extra render cost, while a dense 16-note cloud automatically scales to `3` instances.
- **POS-04 (Monophonic cartridge ensemble):** A monophonic cartridge (`native_voices=1`) with `polyphony=4` splits a 4-note chord into `4` parallel monophonic gesture streams and sums them into a clean 4-voice chord.
- **NEG-01 (Invalid polyphony fails closed):** `voice.update voice_0001 polyphony=999` or `polyphony=abc` returns `ok=False` with zero graph mutation.
