# Spec 006: Unified Named/Unnamed Nodes, Lead-In/Tail AudioClips, FX Render & Recursive MixBoard
- **Status:** approved (`WRK-009` — Phase 1: `core/` + `engine/`, Phase 2: `ui/`)

## Problem & Scope

As Super Studio evolved toward fine-grained parameter nodes (`Decimal` for `volume`, `pan`, `send_level`, `seed`, `bpm`; `fx_chain` for modular FX) and full mixing (submixes, arbitrary sends, reverb tails, pickup drum fills), four principles unified the entire architecture:
1. **`name` is documentation & visibility/sharing scope — NEVER the node's ID:**
   - `node.id` is the permanent immutable identifier.
   - `node.name == ""` → **unnamed (private)** node: participates in hashing, `stale` propagation, and Undo/Redo, stays hidden from shared pickers and default graph views, and is automatically garbage-collected when its last owner is deleted.
   - `node.name != ""` (*"Mikä tämä on?"*) → **named (shared)** node: visible, searchable, shareable across any channel/track/render, and protected from auto-GC. Renaming never breaks any reference.
2. **AudioClips carry musical anchor + `lead_in_sec` ("etuhäntä") + `tail_sec` ("häntä"):**
   - Pickup drum fills / breaths live *before* beat 0 (`lead_in_sec`), while reverb/sustain decay rings naturally *after* the musical body (`tail_sec`).
   - Placing two clips back-to-back aligns their musical downbeats (`beat 0`) while letting lead-ins overlap smoothly into the prior bar and tails decay naturally over the next clip!
3. **Editable elements are live Commands/Recipes producing immutable nodes:**
   - `track` (command `track.arrange`) → produces an `AudioClip` (`realization`) with computed `lead_in_sec` and `tail_sec`.
   - `fx_chain` applied via `fx.apply` → produces a processed `AudioClip` preserving `lead_in_sec` and extending `tail_sec` to keep reverb/delay decay intact.
   - `mix_channel` & `mix_board` (commands `mix.channel` / `mix.board`) → recursive channel architecture where **every `mix_board` IS ALSO a Channel** (enabling arbitrary submixes like `Vocals Board → Master Board`), and **every Send targets any Channel node** with unlimited dynamic Send slots (cycle-checked via `CycleError`)!
4. **Structural references participate in cycle checks & transitive `stale`:**
   - Editable nodes (`track`, `mix_channel`, `mix_board`, etc.) expose referenced node IDs (`structural_refs`) so `CycleError` prevents `Board A → Board B → Board A` or `Send A → B → A`, and mutating a private or shared `Decimal` (`gain_db`, `pan`, `seed`) or `fx_chain` immediately propagates `stale` to every downstream bounced `AudioClip`.

## Contracts & Invariants

- **UNI-1 (Named vs. Unnamed Scope & Safe GC):**
  - `Node.name` (default `""`) determines `node.is_named`. `graph.rename_node(node_id, new_name)` is undoable and never changes `node.id` or `content_hash` (so documenting a node never causes false `stale`!).
  - Clearing `name` back to `""` on a node referenced by `> 1` owners raises `NodeInUseError` (preventing hiding a shared node silently).
  - `graph.named_nodes(kind=...)` returns only shareable named nodes (`is_named == True`).
  - `graph.delete_node(node_id, cascade=...)` automatically garbage-collects any **unnamed** (`is_named == False`) private nodes that become unreferenced as a result of the deletion, while preserving all **named** nodes!
- **UNI-2 (AudioClip Lead-In & Tail Geometry):**
  - `realization` payload carries `lead_in_sec` (default `"0"`), `core_duration_sec` (optional, defaults to `duration_sec - lead_in_sec - tail_sec`), and `tail_sec` (default `"0"`), with `lead_in_sec >= 0`, `tail_sec >= 0`, and `lead_in_sec + tail_sec <= duration_sec`.
  - In `track.arrange` (`bounce_track`), placing a clip at `start_beat` aligns the clip's musical downbeat (`lead_in_sec` inside the clip WAV) to `start_beat * sec_per_beat`. If a clip's `lead_in_sec` extends earlier than beat 0, the bounced track automatically gets `track_lead_in_sec = max(0, max(lead_in_sec - start_sec))` so zero pickup audio is ever truncated!
  - In `fx.apply`, wet `room` / `delay` modules automatically pad the buffer and record the resulting `tail_sec` on the derived `realization` so reverb/delay tails are never cut off!
- **UNI-3 (Modular `fx_chain` Node Kind & Offline DSP):**
  - `fx_chain` payload: `{"modules": [{"type": "hpf|eq3|comp|drive|chorus|delay|room|limiter", "enabled": bool, ...}], "preset": str}`.
  - Pure-NumPy offline DSP (`engine/mixer_dsp.py`) processes every module type deterministically at 48 kHz stereo and reports added tail duration.
- **UNI-4 (Recursive `mix_channel` / `mix_board` + Unlimited Channel-Target Sends):**
  - `mix_channel` supports node-wired `source_node_id` (`realization` | `track` | `mix_channel` | `mix_board`), `gain_node_id` (`decimal`), `pan_node_id` (`decimal`), `fx_chain_node_id` (`fx_chain`), and `sends`: `[{"send_id", "target_channel_id", "level_node_id"}]` (any number of sends targeting any channel/board node!).
  - `mix_board` is a composite channel containing `channel_ids: list[str]`, `gain_node_id` (`decimal`), `pan_node_id` (`decimal`), `target_lufs_node_id` (`decimal`), `fx_chain_node_id` (`fx_chain`), and `sends: list[...]` — so a `mix_board` can be wired as a channel inside another `mix_board` or receive a Send from any channel!
  - Cycle check (`CycleError`) rejects any loop across `Derivation.inputs`, `mix_board.channel_ids`, `mix_channel.source_node_id`, and `sends[].target_channel_id`.
- **UNI-5 (Zero `core/` Coupling Violation):**
  - `core/` remains 100% pure Python stdlib (`G06-core-boundary` green).

## Worked Examples (Graduate Directly into `tests/test_unified_mixer_and_clips.py`)

- **POS-01 (Named vs. Unnamed Scope, Zero-Stale Rename & Private Auto-GC):**
  Create a `mix_channel` with private unnamed `Decimal` `gain_node` (`name=""`) and shared named `fx_chain` (`name="Suomen Laulu FX"`). `g.named_nodes()` contains `"Suomen Laulu FX"` and excludes the unnamed `gain_node`. Renaming `gain_node` to `"Lead Gain"` promotes it to `g.named_nodes()` without marking any downstream bounce stale! Deleting a channel with an unnamed `pan_node` auto-GCs `pan_node`, while keeping named `"Suomen Laulu FX"` intact; `undo()` restores both!
- **POS-02 (AudioClip Lead-In "Etuhäntä" + Tail "Häntä" Through `fx.apply` & `track.arrange`):**
  Render a 1-bar clip -> apply `fx.apply` with enabled `room` (`wet=0.4, decay_sec=1.5`) -> derived `AudioClip` has `tail_sec >= 1.0` and measurable reverb energy in the tail region! Create a pickup clip with `lead_in_sec = 0.5` placed at `beat 0` on a Track -> bounced Track preserves the `0.5 s` pickup (`lead_in_sec == 0.5`) and places the downbeat accurately!
- **POS-03 (Recursive `MixBoard` Submix + Dynamic Channel Send + Transitive Stale):**
  Create `ch_vox1` & `ch_vox2` inside `board_vocals` (`mix_board`), wire `board_vocals` into `board_master` (`mix_board`), and add a dynamic Send from `ch_vox1` → `ch_room` (whose `fx_chain` is wet Room reverb). Bounce `board_master` -> produces a valid 48 kHz stereo Master `AudioClip` containing both vocals and the wet send return! Mutate the unnamed `Decimal` `gain_node` of `ch_vox1` -> `board_master`'s bounced `AudioClip` immediately flips `is_stale == True` -> `recompute_all_stale()` refreshes it cleanly!
- **POS-04 (Node-Wired `seed` Decimal):**
  Create a named `Decimal(77, name="Album Seed")` and pass `seed_node_id` to `render_realization()` -> changing `"Album Seed"` from `77` to `88` marks all renders sharing that seed `is_stale == True`!
- **NEG-01 (Feedback Loop / Submix Cycle Rejected):**
  Attempting to wire `board_A` into `board_B` when `board_B` already routes into `board_A` — or wiring a Send `ch_1 -> ch_2 -> ch_1` — raises `CycleError` and leaves the graph unchanged.
- **NEG-02 (Hiding a Shared Named Node Rejected):**
  Attempting to clear `name=""` on a named `fx_chain` currently referenced by 2 channels raises `NodeInUseError`.

## Blind Spots

- Pure-NumPy offline DSP (`engine/mixer_dsp.py`) uses standard biquad/compressor/Schroeder-comb/delay/limiter algorithms that closely approximate browser WebAudio playback, but exact audible warmth/reverb character still requires human ear-checks on rendered WAVs.
