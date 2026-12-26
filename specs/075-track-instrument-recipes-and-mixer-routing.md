# SPEC-075: Track Instrument Recipe Templates & Frictionless Revolver Mixer Routing

> Status: **Active (`WRK-077`)**
> Seam: `core/kinds.py`, `core/instrument_recipes.py`, `ui/cmd/track_recipes.py`, `ui/cmd/track_mixer.py`, `ui/gesso/track_recipes.py`, `ui/gesso/track_mixer.py`, `ui/gesso/editors_extra.py`

## 1. Problem Statement

Today, wiring a new instrument into a `track` + `mix_board` requires 4–5 manual steps:
1. Click `+ Lane` in Track Editor → creates a hardcoded `Lane N` with `default_channel="piano"` regardless of the Revolver's active `voice` or `mix_board`.
2. Click the lane and manually hand-type both its label and raw channel key string in `tr_lane_ch_in`.
3. Switch to Mixer (`⊞`), create a `mix_channel`, manually type the exact same `channel_key`, pick an FX preset, and wire sends.
4. Return to Track and ensure new phrases pick the intended Voice.

Composers want:
- **Zero-friction Revolver wiring**: 1-click creation of a matching `mix_channel` (on the Revolver's active `mix_board`, with sensible FX/gain/pan/sends) + `track` lane bound to both that channel and the Revolver's active `voice` — without generating unwanted empty phrases.
- **Reusable Instrument & Routing Recipes**: built-in routing presets for the Revolver Voice, curated full-stack templates (`Voice + Channel + FX + Lane`), and user-saved custom recipes (`★ Save Recipe`) that persist across projects.
- **Full naming freedom**: users can always edit both the lane/channel display name and channel key before creating (and rename lanes/channels afterward).
- **Zero UI bloat**: replace existing slots cleanly rather than adding permanent toolbar clutter.

## 2. Core Data Model & Pure Stdlib Recipes (`core/`)

### 2.1 Optional `default_voice_id` on `track.lanes[]` (`core/kinds.py`)
- `track.lanes[i]` accepts an optional `default_voice_id: str` field.
- **Canonical / Hash Invariant**: When absent or empty `""`, `default_voice_id` is **omitted** from the normalized dict (`0` hash drift on all `v1` golden fixtures).
- **Structural Lineage**: `extract_structural_refs("track", ...)` includes non-empty `lane.default_voice_id`, and `rewrite_structural_refs("track", ...)` rewrites it on node replace/remap.
- **`track.new_phrase` priority**: When `voice=` is omitted in `track.new_phrase`, resolve `lane.default_voice_id` (if still a valid `voice` node in graph) BEFORE falling back to clip-history or fuzzy name matching.

### 2.2 Pure Stdlib Recipe Registry (`core/instrument_recipes.py`, `G06` clean)
- `slugify_channel_key(name: str, fallback: str = "inst") -> str`: ASCII-folds common Finnish/Latin diacritics (`ä->a`, `ö->o`, `å->a`), lowercases, collapses non-alphanumeric runs to `_`, strips leading/trailing `_`.
- `allocate_unique_channel_key(base_key: str, existing_keys: Iterable[str]) -> str`: returns `base_key` if unused, else `<base_key>_2`, `<base_key>_3`, …
- **Routing Recipes (`ROUTING_RECIPES`)** — applied to any existing Revolver `voice`:
  - `auto` (*Auto Role* — infers best routing recipe from the Voice's `role`, `engine_id`, `model_ref`, and name)
  - `vocal` (*Vocal · HPF+EQ+Comp+Room* — `fx_preset="finnish_vocal"`, `gain_db=0`, `room_send_db=-14`)
  - `warm_keys` (*Warm Keys · EQ+Drive+Room* — `fx_preset="warm_piano"`, `gain_db=-2`, `room_send_db=-16`)
  - `tight_bass` (*Tight Bass · HPF 32+Comp* — `fx_preset="bass"`, `gain_db=-1`, `room_send_db=None`)
  - `lead_space` (*Lead / Solo · EQ+Comp+Room+Delay* — `fx_preset="finnish_vocal"`, `gain_db=-1.5`, `room_send_db=-12`, `delay_send_db=-18`)
  - `heavy_action` (*Heavy / Brass · Punch+Room* — `fx_preset="warm_piano"`, `gain_db=-3`, `room_send_db=-16`)
  - `dry` (*Dry / Clean* — `fx_preset=""`, `gain_db=0`, `room_send_db=None`)
- **Full-Stack Built-In Instrument Recipes (`INSTRUMENT_RECIPES`)** — create a new `voice` + `mix_channel` + `track` lane:
  - `intimate_piano`, `warm_rhodes`, `finnish_vocal`, `cathedral_choir`, `deep_bass`, `neural_drums`, `solo_violin`, `war_brass`, `cyber_reese`, `djent_guitar`, `fast_spiccato`.
- **User Custom Recipes Store**:
  - Stored as clean JSON at `Path(os.environ["SUPER_STUDIO_RECIPES_PATH"])` if set, else `~/.super-studio/instrument_recipes.json`.
  - Schema (`schema: "super-studio-instrument-recipes/v1"`): `id`, `name`, `category` (`"custom"`), `voice_spec` (optional `{role, engine_id, model_ref, default_params, reference_audio_path}`), `channel_key_base`, `gain_db`, `pan`, `fx_preset`, `fx_modules` (exact copied module list!), `room_send_db`, `delay_send_db`.
- **Auto Send Detection**:
  - `find_board_send_targets(graph, board_id) -> dict[str, str]` inspects channels on `board_id` and locates `"room"` (channel key/name containing `room`/`reverb`/`hall` or FX chain with `room` module at `wet >= 0.7`) and `"delay"` (`delay`/`echo` or `delay` module at `wet >= 0.7`).

## 3. CommandBus Contract (`ui/cmd/track_recipes.py`)

All mutations execute in a **single atomic Undo step** (collapsing the underlying node creations/updates via `graph._undo_stack` snapshot + single `_save()`).

1. **`track.add_instrument <track_id> [board=<bid>] [voice=<vid>] [recipe=<id>] [name=<str>] [channel=<key>] [room_send=true|false] [delay_send=true|false] [reuse_channel=true|false]`**
   - Resolves target `track` (must be editable) and target `mix_board` (`board=` else `#project.master` / first editable `mix_board`).
   - Mode A — **Revolver Voice mode** (`recipe` is a routing recipe id such as `auto`/`vocal`/`warm_keys`/… or omitted, with `voice=<vid>` or first voice): reuses the specified `voice` node.
   - Mode B — **Full-Stack Recipe mode** (`recipe` is a built-in full-stack or custom user recipe with `voice_spec`): creates a new `voice` node from `voice_spec` (using `name=` if provided).
   - Display name: explicit `name=` > Voice display name > recipe display name.
   - Channel key: explicit `channel=` (slugified) > unique slug allocated from display name.
   - If `reuse_channel=true` and a `mix_channel` with that `channel_key` already exists on `board`, reuses it; otherwise creates a new `mix_channel` on `board` with the recipe's `gain_db`, `pan`, `fx_modules`/`fx_preset`, and optional `room`/`delay` sends (only when the board has a matching send target!).
   - Appends a new lane `{lane_id, label: display_name, default_channel: ch_key, default_voice_id: vid}` to `track.lanes[]`.
   - Returns `{track_id, board_id, lane_id, channel_id, channel_key, voice_id, recipe_id, created_voice, created_channel}`.

2. **`track.route_lane <track_id> lane_id=<lid> [channel=<key>] [board=<bid>] [create_channel=true|false] [recipe=<id>] [voice=<vid>] [update_clips=true|false]`**
   - Routes an existing lane (and optionally its clips matching the previous `default_channel`, default `true`) to `channel=<key>`.
   - When `create_channel=true` and no channel with `channel=<key>` (or slug of the lane label if `channel=` omitted) exists on `board`, creates the `mix_channel` on `board` (with inferred or explicit routing recipe FX/sends) and binds the lane to it in 1 atomic Undo step!
   - Optional `voice=<vid>` updates `lane.default_voice_id`.

3. **`recipe.list`** — returns built-in routing recipes, built-in instrument recipes, and custom user recipes.
4. **`recipe.save <track_id> lane_id=<lid> name=<str> [board=<bid>] [voice=<vid>]`** — snapshots a lane's Voice + Mixer channel gain/pan/FX modules/sends into the user recipe JSON store.
5. **`recipe.delete <recipe_id>`** — deletes a custom user recipe (fails closed on built-in recipes).

## 4. Uncluttered Gesso UI (`ui/gesso/track_recipes.py`)

- **Track Editor Top Bar**: Replaces the single 60 px `+ Lane` slot with **`+ Inst`** (`btn_tr_add_inst`) — **0 additional top-bar buttons**.
- **`+ Add Instrument` Compact Modal Popover (`z_layer=10`)**:
  - Header shows live Revolver targets (`◈ Voice` · `⊞ Mixer`) + close `×`.
  - Editable **`Name`** & **`Ch key`** text inputs (pre-populated from active Voice/Recipe, always freely editable by user!).
  - Segmented tab: **`Revolver Voice`** | **`Recipes`**.
  - On **`Revolver Voice`**: compact routing-recipe chip row (`Auto`, `Vocal`, `Keys`, `Bass`, `Lead`, `Heavy`, `Dry`), `Room Send` toggle (when board has a Room bus), primary **`+ Add Lane & Channel`** CTA, and subtle **`+ Lane Only`** link.
  - On **`Recipes`**: compact list of built-in + saved `★` recipes (clicking applies immediately using custom `Name`/`Ch key` if typed, or recipe defaults; `×` deletes custom recipes).
- **Track Editor Bottom Selected-Lane Bar** (same compact footprint):
  - Keeps `Lane [tr_lane_label_in]` for instant renaming.
  - Replaces raw `Ch [tr_lane_ch_in]` text box with **`Ch [tr_lane_ch_sel]`** dropdown listing all Revolver Mixer channels + `master` (marking missing channels as `<key> (missing)`).
  - Adds ONE contextual button next to the dropdown: **`+ Ch`** (creates the missing channel on Revolver Mixer in 1 click) OR **`⊞`** (jumps straight to that channel in the Mixer when already routed).
  - Adds **`★`** compact save-recipe action on the lane right-click / popover (no permanent bottom-bar sprawl).
- **Voice Editor**: ONE subtle **`→ Track`** button in the Voice profile header (when an editable Track exists), opening the `+ Inst` popover pre-targeted at that Voice.

## 5. Worked Examples (`POS` / `NEG`)

### `POS-01`: 1-Click Revolver Voice → Channel + Lane with Custom Name
- Given editable `track_song`, `mix_master` (containing `ch_room` send bus), and active Revolver `voice_rhodes` (`gestate_epiano_v1`, `"Särö-Rhodes"`).
- Run `track.add_instrument track_song board=mix_master voice=voice_rhodes recipe=auto name="Särö-Rhodes"`.
- **Result:**
  - Creates `mix_channel` (`name="Särö-Rhodes"`, `channel_key="saro_rhodes"`, `warm_piano` FX, Room send `-16 dB`) attached to `mix_master.channel_ids`.
  - Appends lane `{label: "Särö-Rhodes", default_channel: "saro_rhodes", default_voice_id: "voice_rhodes"}` to `track_song.lanes`.
  - Does NOT create an empty `phrase`.
  - Subsequent `track.new_phrase track_song lane=<new_lid>` automatically attaches `voice_node_id="voice_rhodes"`.
  - Single `Undo` cleanly reverts BOTH the new `mix_channel` (and its gain/pan/fx/send nodes), `mix_master.channel_ids`, AND the new `track_song` lane!

### `POS-02`: Route Existing Unrouted Lane via 1-Click `+ Ch`
- Given lane `lane_pad` on `track_song` with `default_channel="synth_pad"` where `mix_master` has no `synth_pad` channel yet.
- Run `track.route_lane track_song lane_id=lane_pad channel=synth_pad board=mix_master create_channel=true`.
- **Result:** Creates `mix_channel` (`channel_key="synth_pad"`) on `mix_master` and keeps `lane_pad` routed to `synth_pad` in 1 Undo step.

### `POS-03`: Save Custom Recipe & Reuse Across Projects
- Run `recipe.save track_song lane_id=<lid> name="Oma Leslie-Rhodes" board=mix_master`.
- Written cleanly to `SUPER_STUDIO_RECIPES_PATH` with exact FX modules (e.g., `gestate_leslie_rotary_v1`, `drive`), gain/pan, sends, and Voice spec.
- In a fresh project, `track.add_instrument track_song recipe=custom_oma_leslie_rhodes name="Kertosäe-Rhodes"` creates the cloned Voice, exact Mixer Channel + FX, and Track Lane in 1 Undo step.

### `NEG-01`: Derived/Immutable Track or Unknown Recipe Fails Closed
- `track.add_instrument <derived_track_id>` raises `ImmutableNodeError` with zero partial nodes created.
- `track.add_instrument track_song recipe=does_not_exist` raises `ValueError` with zero graph mutations.
- `recipe.delete warm_rhodes` (built-in) raises `ValueError`.

### `NEG-02`: Zero `v1` Golden-Fixture Hash Drift
- Lanes without `default_voice_id` normalize identically to pre-`SPEC-075` payloads (key omitted), keeping all existing `tests/test_compat_v1.py` golden hashes bit-for-bit identical.
