# SPEC-053: Scalable Cartridge Browser, Taxonomy Tags, Favorites & Audio-Fingerprint Discovery (`WRK-061`)

- **Status:** Verified (shipped 2026-12-24)
- **Card:** `WRK-061`
- **Goal:** Scale Super Studio's Gestate WASM synth & FX library cleanly from 32 built-in cartridges to 500+ community `.sswasm.zip` / `.sswasmfx.zip` cartridges with sub-50 ms metadata indexing, collision-safe `sha256` pinning, fuzzy search, taxonomy filter pills, persisted favorites/recents, keyboard-navigable 1-click audition, and deterministic audio-fingerprint similarity & 2D Timbre Map discovery.

---

## 1. Backward-Compatible Manifest & Collision-Safe Pinning (`Seam A`)

### 1.1 Optional `cartridge.json` Metadata (`super-studio-wasm-cartridge/v1` & `super-studio-wasm-fx/v1`)
All existing manifests remain 100% valid with zero schema version bump:
- `id`: accepts legacy flat IDs (`gestate_bronze_bell_v1`) AND namespaced community IDs (`author/slug`, e.g. `henrituhola/iron_monolith_v1`, validated by `^[A-Za-z0-9][A-Za-z0-9_.\-]{0,31}(/[A-Za-z0-9][A-Za-z0-9_.\-]{0,63})?$`, rejecting `..`, leading `/`, or path escapes).
- `family` (optional `str`): canonical musical family.
  - Synth families: `keys`, `strings`, `winds`, `brass`, `percussion`, `bells`, `pads`, `experimental`
  - FX families: `reverb`, `delay`, `saturation`, `modulation`, `filter`, `experimental` (falls back to `category` when omitted)
- `tags` (optional `list[str]`): free-form lowercase descriptors (e.g. `["metal", "dark", "deep", "bell", "titanic", "cinematic"]`, capped & normalized to lowercase).
- `description` (optional `str`): concise 1-line sound summary shown in the Cartridge Browser.
- `fingerprint` (optional `dict[str, float]`): optional precomputed audio timbre features (`brightness` `0..1`, `attack` `0..1`, `noisiness` `0..1`, `warmth` `0..1`) persisted in the index cache or manifest.

### 1.2 `sha256`-Pinned Resolution (`studio.json` Compatibility)
- When a `voice` (`default_params`) or `fx_chain` (`wasm_fx` module) selects a cartridge via the browser or command bus, optional `wasm_sha256` may be recorded alongside `cartridge_id` / `model_ref` (only on new writes — existing golden `v1` project fixtures remain untouched with zero hash drift).
- `resolve_cartridge(ref, expected_sha256=...)` & `resolve_fx_cartridge(ref, expected_sha256=...)`:
  1. If multiple cartridges across search roots share the same `id` (e.g. community author collision) and `expected_sha256` is provided, select the exact `wasm_sha256` match!
  2. Otherwise fall back to existing precedence (`project/wasm/` → `models/wasm/` → `~/.super-studio/wasm/`).

---

## 2. Fast Lazy Metadata Index & User Library (`engine/cartridge_library.py`, `Seam B`)

### 2.1 Zero-WASM-Read Metadata Scanning (`~10–40 ms` for 500+ Cartridges)
- `CartridgeIndexEntry` dataclass stores: `kind` (`"synth" | "fx"`), `id`, `name`, `family`, `tags`, `author`, `origin` (`"builtin" | "user" | "project"`), `description`, `wasm_sha256`, `wasm_size_bytes`, `polyphony_mode`, `knob_count`, `preset_count`, `preset_labels`, `cartridge_dir`, `manifest_path`, `fingerprint` (`AudioFingerprint | None`).
- `scan_cartridge_index(kind, search_roots)` parses ONLY `cartridge.json` (never reading/hashing `.wasm` binaries or calling `validate_wasm_imports()` during listing!), caching per-directory `(mtime_ns, size)` so 500+ cartridges index in `< 50 ms`.
- Full security validation (`load_cartridge` / `load_fx_cartridge`) runs lazily on selection, audition, or render — security boundary (`ALLOWED_WASM_IMPORTS`) stays 100% intact.

### 2.2 Fuzzy Search, Filtering & Ranking
- `search_cartridge_entries(entries, query="", family="", origin="", favorites_only=False, recent_only=False, similar_to=None, prefs=None)`:
  - Matches query tokens across `name`, `id`, `family`, `tags`, `author`, `description`, and `preset_labels` with deterministic scoring: exact ID/name prefix > substring > tag match > ordered fuzzy subsequence.
  - Supports multi-token queries (e.g. `"deep metal bell"` or `"tape 5s"`).

### 2.3 User Library Persistence (`~/.config/super-studio/library.json`)
- Atomic write (`tmp` + `os.replace`) storing:
  - `favorites`: `{"synth": [...], "fx": [...]}`
  - `recents`: `{"synth": [...], "fx": [...]}` (MRU list, max 24 per kind)
  - `shelves`: `{shelf_name: [id, ...]}`
  - `fingerprints`: `{wasm_sha256: {"brightness": ..., "attack": ..., "noisiness": ..., "warmth": ...}}`
- Configurable `library_path` override for offline unit tests (never mutates real `~/.config/super-studio/library.json` during `pytest`).

### 2.4 Deterministic 0.2 s Audio-Fingerprint Indexer, "Find Similar" & 2D Timbre Map
- `compute_audio_fingerprint(audio, sample_rate) -> AudioFingerprint`: pure NumPy DSP (zero ML dependencies):
  - `brightness` (`0..1`): normalized log-spectral centroid (`80 Hz .. 8000 Hz`)
  - `attack` (`0..1`): attack sharpness from peak-to-early-RMS envelope rise time (`0..200 ms` — `1.0` = crisp percussion/bell transient, `0.0` = slow pad/bow swell)
  - `noisiness` (`0..1`): spectral flatness / zero-crossing texture (`0.0` = pure harmonic tone, `1.0` = noisy/metallic/cymbal/hull-tear texture)
  - `warmth` (`0..1`): low-band (`< 400 Hz`) energy fraction
- `index_cartridge_fingerprint(entry)` renders a deterministic `0.35 s` test stimulus (`C3` for synth, broadband impulse + harmonic tone for FX) via the warm WASM worker, caches the result keyed by `wasm_sha256` in `library.json`, and falls back deterministically to metadata-derived coordinates (`fallback_fingerprint_from_entry`) when not yet audio-indexed so the 2D Timbre Map is ALWAYS immediately populated and usable even on 500 un-rendered cartridges!
- `find_similar_entries(target, entries, top_k=8)` ranks candidates by weighted Euclidean distance in `(brightness, attack, noisiness, warmth)` + gentle family bonus.
- **2D Timbre Map coordinates**: `X = brightness` (Dark ↔ Bright), `Y = attack` (Slow Swell ↔ Crisp Attack), color-coded by `family`, sized/ringed by `noisiness` & favorite star.

---

## 3. CommandBus & Gesso Cartridge Browser (`ui/cmd/cartridge_library.py` & `ui/gesso/cartridge_browser.py`, `Seam C`)

### 3.1 CommandBus Verbs
- `cartridge.list [kind=synth|fx] [q=...] [family=...] [origin=...] [fav=true] [recent=true]`
- `cartridge.fav <cartridge_id> [kind=synth|fx] [state=toggle|on|off]`
- `cartridge.similar <cartridge_id> [kind=synth|fx] [limit=8]`
- `cartridge.index [kind=synth|fx] [id=...]` (compute & cache audio fingerprint(s))

### 3.2 Gesso Cartridge Browser Modal (`ui/gesso/cartridge_browser.py`)
- Triggered cleanly via compact `⌕ Browse…` button in:
  - **Voice Editor** (`engine == "wasm_synth"`) right next to `voice_wasm_cart_sel` (existing dropdown preserved for compact 1-click & test backward compatibility).
  - **Mixer FX Rack** right next to `+ FX` (adding a chosen WASM FX module immediately or swapping an existing `wasm_fx` card).
- Modal layout (`layer=10` backdrop, `Escape` closes, `capture_wheel=True` on list):
  - Header: `◈ Cartridge Browser · Synths (20)` (or `FX (12)`) + `[List | ◌ 2D Map]` view toggle + `✕`.
  - Instant fuzzy search input (`cart_browser_search`) with `×` clear button.
  - Filter pill strip: `All`, `★ Fav`, `◷ Recent`, plus dynamic `family` pills (`Keys`, `Strings`, `Bells`, `Perc`, `Winds`, `Pads`, `Exp` / `Reverb`, `Delay`, `Sat`, `Mod`) and origin pill (`All | Built-in | User | Project`).
  - **List Mode**: scrollable rows showing family color dot, cartridge name, tags, preset count, `★` favorite toggle, `▶` 1-click audition button, `≈` Find Similar pill, and `Use` / double-click apply. Selected row highlighted; keyboard `Up`/`Down` moves selection, `Space` auditions (test motif or active Phrase toggle!), `Enter` selects & applies!
  - **2D Timbre Map Mode**: dark interactive canvas plotting every visible cartridge at `(X=Brightness, Y=Attack)` with axis labels (`Dark ↔ Bright`, `Swell ↔ Percussive`), clickable dots with live hover/selected detail card (`name`, `family`, `tags`, `▶ Audition`, `≈ Similar`, `★ Fav`, `Apply`).
  - Zero tofu glyphs (`T02`): only verified DejaVuSans symbols (`⌕`, `★`, `☆`, `▶`, `≈`, `◈`, `✕`, `◷`, `◌`, `↑`, `↓`).

---

## 4. Worked `POS` / `NEG` Verification Examples

- **POS-01 (500-Cartridge Fast Lazy Index):** Synthesize 500 valid `cartridge.json` + stub `.wasm` directories in `tmp_path`; `scan_cartridge_index("synth", [tmp_path])` completes in `< 150 ms` (target `~10–50 ms`) without reading `.wasm` payloads, and `search_cartridge_entries` returns exact fuzzy matches (`"iron bell"`, `"dark metal"`) in `< 10 ms`.
- **POS-02 (User Favorites, Recents & Shelves Persistence):** Toggling favorites and recording recents persists atomically to `library.json`, reloads cleanly in a new `CartridgeLibraryStore`, and filters accurately via `favorites_only=True` / `recent_only=True`.
- **POS-03 (Collision-Safe `sha256` Pinning & Namespaced IDs):** Two directories in different search roots both declare `id="community/clang_v1"` with distinct `.wasm` binaries (`sha_a != sha_b`); `resolve_cartridge("community/clang_v1", expected_sha256=sha_b)` resolves the exact `sha_b` cartridge deterministically!
- **POS-04 (Audio Fingerprint, Find Similar & 2D Timbre Map):** Computing real 0.35 s fingerprints on `gestate_monolith_bell_v1`, `gestate_hull_tear_v1`, `gestate_bronze_bell_v1`, and `gestate_drums_v1` produces distinct bounded `[0, 1]` `(brightness, attack, noisiness, warmth)` vectors (drums/bells score higher `attack` than `hull_tear` slow swell), caches by `wasm_sha256`, and `find_similar_entries` ranks `gestate_bronze_bell_v1` near `gestate_monolith_bell_v1`.
- **POS-05 (Gesso Cartridge Browser UI — Synth & FX + Keyboard + 2D Map):** Headless Gesso app opens Browser in both Synth (Voice Editor) and FX (Mixer) modes, filters by fuzzy search `"titanic"` / `"tape"`, toggles `★` favorite, navigates with `Down` / `Space` / `Enter`, switches to `2D Map`, renders crisp GPU PNGs with zero exceptions and zero missing-glyph tofu.
- **NEG-01 (Path-Traversal / Malformed Namespaced IDs Rejected):** IDs like `../evil`, `/abs/id`, `a/b/c`, or `foo/../bar` raise `WasmCartridgeError` in `load_cartridge` and are silently skipped by `scan_cartridge_index` without crashing discovery.
- **NEG-02 (Corrupt `library.json` Fails Safe):** Truncated/invalid JSON in `library.json` degrades gracefully to an empty library store without crashing startup or UI rendering.
- **NEG-03 (Zero `v1` Golden Project Drift):** Existing golden project fixtures (`tests/fixtures/projects/v1_*`) load with bit-exact unchanged `content_hash`es.
