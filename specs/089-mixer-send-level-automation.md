# SPEC-089: Mixer Send Level Automation (`send.<id>` Dub Throws & Live/Offline Parity)

## Problem

Automating a return bus's `gain_db` (e.g. `studio_room.gain_db`) mutes the reverb/delay tail the moment the curve closes. For classic dub throws and spatial sweeps — e.g., keeping static `drums -> room` at `0.00`, sweeping `drums.pan` left-to-right while throwing `drums -> room` open for 1 bar, and closing the send while the stereo hall tail continues ringing — musicians need sample-exact **Send level automation** (`send.<send_id>` / `send.<target_channel_key>`) with 1:1 parity across offline bounce (`engine/runner_mix.py`) and live Track playback (`ui/gesso/audio.py`).

## Contract

1. **Canonical Automation Param Syntax (Zero `v1` Hash Drift):**
   - Reuses existing `track.automations[]` + `curve` nodes (`unit = "send"` when `param.startswith("send.")`).
   - Canonical param: `send.<send_id>` (case-insensitive, e.g. `send.send_1` or `send.s_room_1`).
   - Ergonomic alias: `send.<target_channel_key>` (e.g. `send.studio_room`, matched whenever no `send.<send_id>` curve is present for that send).
   - Valid evaluated range: clamped strictly to `[0.0, 1.5]` (negative values clamp to `0.0` — never phase-invert a send!).
2. **Static-Zero Throw Activation:**
   - Whenever a send has matching automation segments (`has_send_auto == True`), the send MUST be dispatched even if the static `level` / `level_node_id` is `0.0`.
   - Outside any automation curve's time span, the send level smoothly falls back to `base_lvl` (`default_value=base_lvl`).
3. **1:1 Offline & Live Post-Fader Parity:**
   - Shared helper `engine/mixer_dsp.py::render_send_feed()` computes the exact send feed buffer for both `engine/runner_mix.py` and `ui/gesso/audio.py`:
     - If `pre_fader=True`: feeds `proc_buf * lvl_env`.
     - If `pre_fader=False`: feeds `out_buf * lvl_env`, where `out_buf` applies BOTH static AND automated channel `gain_db` and `pan` (so live playback shoots lateral `pan` sweeps into stereo sends identically to offline bounce!).
   - Live `_live_fx_cache` key includes the active send automation signature and post-fader channel `gain_db`/`pan` automation signatures so editing a send or pan curve invalidates cached return-bus audio immediately.
4. **UI Discovery & Curve Bounds:**
   - Track `+ Auto` dropdown (`ui/gesso/auto_tools.py::_collect_track_auto_targets()`) lists `↗ Send · <Target>` (`param="send.<send_id>"`, `lo=0.0`, `hi=1.0`) for each Send on the active lane's Mixer channel (or root `mix_board` when `channel="master"`).
   - Mixer Inspector Send row (`ui/gesso/track_mixer.py` + `handlers_mix.py`) adds a compact 1-click `∿` button (`btn_send_auto_{si}`) that creates a Track automation block for `send.<send_id>` and focuses the Track.
   - Curve Editor (`ui/gesso/editors_extra.py::_curve_bounds_meta()`) displays `send.*` / `unit == "send"` curves with hard-clamped bounds `[0.0, 1.5]` (`MIN 0.0 (Off)` .. `MAX 1.5 (Throw)`).

## Worked Examples

- **POS-1 (Dub Throw With Ringing Tail):** `drums` has `send_1 -> ch_room` at static `level=0.0`. Automation `drums · send.send_1` ramps `0.0 -> 1.0 -> 0.0` across beats `0..4`. A snare hits at beat `1` and beat `8`. Result: `ch_room` receives the beat-1 snare, its reverb tail continues ringing cleanly across beats `4..7` after the send returns to `0.0`, and the beat-8 snare stays 100% dry on `ch_room`.
- **POS-2 (Lateral Pan Sweep Into Stereo Send):** Post-fader `drums` has `drums.pan` sweeping `-0.9 -> +0.9` across beats `0..8` and `drums · send.send_1` open (`1.0`). Both offline bounce and live playback feed left-dominant energy early and right-dominant energy late into `ch_room`.
- **NEG-1 (Negative Curve Value Clamped Fail-Safe):** A curve point with `value=-0.8` on `send.send_1` clamps strictly to `0.0` (zero inverted-polarity bleed).
- **NEG-2 (Unrelated Channel Isolation):** A `send.send_1` automation on `channel="piano"` never activates or alters `drums`'s `send_1`.
