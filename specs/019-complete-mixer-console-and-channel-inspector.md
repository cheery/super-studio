# Spec 019: Complete Mixer Console & Selected Channel Inspector (`WRK-023`)

- **Work Item:** `WRK-023`
- **Status:** Verified (shipped)
- **Seams:** `ui/commands.py` ↔ `ui/gesso_app.py` ↔ `engine/mixer_dsp.py` ↔ `engine/live_audio.py`
- **Invariants Preserved:** `core/` remains 100% pure Python (`G06-core-boundary`); every parameter change compiles to a `CommandBus` command with atomic Undo/Redo; live Gain/Pan/Mute/Solo changes push `< 10 ms` to Gestate `LiveAudioEngine`; Send additions enforce DAG acyclicity.

---

## 1. Canonical Commands Added (`ui/commands.py`)

- `mixer.set_channel_key <channel_id> <key>` — updates `mix_channel.payload["channel_key"]` (slug-normalized by `core/kinds.py`).
- `mixer.set_lufs <board_id> <lufs>` — updates `mix_board`'s `target_lufs_node_id` (clamped `-24.0..-6.0 LUFS`, rejecting cleanly if derived/immutable).
- `mixer.add_send <channel_id> target=<target_channel_id> [level=0.20] [pre_fader=false]` — creates a private `decimal` `level_node_id` and appends a cycle-safe send entry to `channel.payload["sends"]` (rejecting self-send or cycles cleanly without leaving orphan nodes).
- `mixer.remove_send <channel_id> send_id=<id>` — removes the send entry and deletes its unreferenced private `level_node_id`.
- `mixer.toggle_send_pre <channel_id> send_id=<id>` — flips `pre_fader` (`POST` ↔ `PRE`) on the send entry.
- `fx.move_module <fx_chain_id> idx=<int> dir=-1|1` — reorders FX module `idx` one slot left or right in the signal chain.
- `fx.set_sidechain <fx_chain_id> idx=<int> source=<channel_id|none>` — binds or clears `sidechain_node_id` on a `comp` FX module (rejecting cycles cleanly).

---

## 2. Mixer Console & Inspector Layout (`ui/gesso_app.py`)

### Upper Deck (`deck_h`)
1. **Left (`~65%` width)**: Horizontally scrollable Channel Strips (`132 px` wide) + pinned **Master Bus** strip (`136 px`).
   - Double-clicking any vertical fader resets gain to `0.0 dB`; double-clicking any pan slider resets pan to `0.00` (Center).
2. **Right (`268 px` fixed inspector)**: **Selected Channel Inspector** (tracks `selected_mixer_channel_id`, switching smoothly between any `mix_channel` and `Master Bus`):
   - **Name** (`mix_ch_name` input) + **Delete** (`× Del` for non-master channels).
   - **Routing Key** (`mix_ch_key` input) on channels, or **Target LUFS** (`mix_master_lufs_in` + `−`/`+` steppers) on Master Bus.
   - **Precision Gain (dB)** (`mix_ch_gain_in` + `0dB` reset) & **Precision Pan** (`mix_ch_pan_in` + `C` center reset).
   - **Sends Section** (for channels): lists up to 3 sends with target name, `PRE`/`POST` toggle, draggable level bar (`0.00..1.50`), and `×` remove, plus a target dropdown + `+ Send` button to route to any other channel/bus!

### Lower Deck (`fx_h`, Horizontal All-Parameter FX Rack)
- Exposes **every single parameter** read by `engine/mixer_dsp.py`:
  - `hpf`: `freq_hz`
  - `eq3`: `low_db`, `mid_db`, `high_db`
  - `comp`: `threshold_db`, `ratio`, `attack_ms`, `release_ms` + clickable **`SC:` sidechain cycle button** (`None` → channels)
  - `drive`: `amount`
  - `chorus`: `wet`, `rate_hz`, `depth_ms`
  - `delay`: `wet`, `time_ms`, `feedback`
  - `room`: `wet`, `decay_sec`
  - `limiter`: `ceiling_db`
- Each FX card header includes `←`, `→` reorder buttons, `ON`/`BYP` toggle, and `×` remove button.

---

## 3. Worked Examples (Test Plan)

1. **POS Example 1 (Channel Identity, Key, Precision Gain/Pan, Double-Click Reset & Master LUFS):** Open Mixer, rename `ch_piano` + change `channel_key` via `mixer.set_channel_key`, set exact gain `-3.5 dB` and pan `+0.25`, double-click `ch_piano` fader -> resets to `0.0 dB`, double-click pan -> resets to `0.00`, select Master Bus and adjust Target LUFS `-14 -> -12` via `mixer.set_lufs`. Dump `mixer_complete.png` & `mixer_master_inspector.png`.
2. **POS Example 2 (Multi-Send Routing, Pre/Post & Delete):** Create a second send bus (`Tape Delay`), add a send from `ch_vocal -> Tape Delay` via `mixer.add_send`, toggle `PRE`/`POST` via `mixer.toggle_send_pre`, drag/update level, then remove it via `mixer.remove_send` (confirming private `level_node_id` cleaned up!).
3. **POS Example 3 (All-Param FX Cards, Reordering & Compressor Sidechain):** On `ch_vocal`'s FX Rack, reorder `COMP` before `EQ3` (`fx.move_module`), tweak `attack_ms` & `release_ms` on `COMP`, bind sidechain `ch_piano` (`fx.set_sidechain`), add `CHORUS` and tweak `depth_ms` — all persisted to `studio.json`.
4. **NEG Example 4 (Self-Send & Out-of-Range LUFS Guards):** Self-send `mixer.add_send ch_piano target=ch_piano` rejects cleanly without orphan nodes; `mixer.set_lufs mix_master -99` rejects cleanly.
