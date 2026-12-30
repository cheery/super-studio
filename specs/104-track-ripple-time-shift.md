# SPEC-104: Track Ripple Time Insert & Reverse Pull with Selectable Step

- **Work item:** `WRK-119`
- **Status:** Active
- **Layer seam:** `core/arrange.py` (`shift_track_payload_beats`), `ui/cmd/track_mixer.py` (`track.insert_bars` / `track.shift_time`), `ui/gesso/track_mixer.py` & `ui/gesso/handlers_mix.py` (`tr_shift_step_sel`, `btn_tr_pull_cur`, `btn_tr_ins_cur`)

## Problem & Goal

Previously Track Editor exposed only hardcoded `+4b Intro` and `+4b @Cur` buttons that shifted clips right by 4 whole bars with no reverse pull action. Musicians arranging dramatic pauses (`1–2 beats`), phrasing pickups (`1–2 bars`), or full sections (`4–8 bars`) need to choose the ripple step size directly on the toolbar and both **insert space (`+ →`)** and **close gaps (`← −`)** cleanly at the cursor in 1 atomic Undo step.

## Contract

1. **Pure Core (`core/arrange.py::shift_track_payload_beats`, `G06` clean):**
   - `shift_track_payload_beats(payload, *, at_beat: float = 0.0, delta_beats: float = 4.0) -> dict[str, Any]`
   - **Positive shift (`delta_beats > 0`):**
     - Shifts every clip, automation, and marker with `start >= at_beat - 1e-6` right by `delta_beats`.
     - If `delta_beats` is a whole multiple of the bar duration at `at_beat`, shifts `meter_changes` at or after the corresponding bar by `delta_bars`.
     - Expands `length_bars` cleanly to cover the shifted extent (at least `old_bars + ceil(delta_beats / bpb)` when positive).
   - **Negative shift / reverse pull (`delta_beats < 0`, `pull = abs(delta_beats)`):**
     - Supports BOTH intuitive cursor placements safely (fail-closed, never overlapping or pushing below beat `0`):
       - **Mode A (Cursor at start of an empty gap `[at_beat, at_beat + pull)`):** If no clip/automation/marker starts inside `[at_beat, at_beat + pull)` and at least one item starts at `>= at_beat + pull`, pulls every item with `start >= at_beat + pull - 1e-6` left by `pull`.
       - **Mode B (Cursor at the first item after an empty gap `[at_beat - pull, at_beat)`):** Otherwise, if `at_beat - pull >= -1e-6` and no item starts inside `[at_beat - pull, at_beat)`, pulls every item with `start >= at_beat - 1e-6` left by `pull`.
       - **Fail-closed:** Otherwise raises `ValueError` explaining the blocking item/boundary with zero mutation.
     - Shrinks `length_bars` when whole bars are removed (never shrinking below `1` or below the rightmost item's bar).
2. **CommandBus (`ui/cmd/track_mixer.py`):**
   - `track.insert_bars <track_id> <delta_bars> [at_bar=1]` remains 100% backward-compatible.
   - `track.shift_time <track_id> beats=<delta_beats> [at_beat=0]` (and `track.insert_bars <track_id> beats=<delta_beats> [at_beat=0]`) invokes `shift_track_payload_beats()` atomically in 1 Undo step; fails closed on derived/immutable tracks or blocked reverse pulls.
3. **Track Toolbar UI (`ui/gesso/track_mixer.py`, `ui/gesso/handlers_mix.py`, `ui/gesso_app.py`):**
   - State `self._tr_shift_step: str = "4bar"` with options:
     - `"1bt"` (`1 bt`), `"2bt"` (`2 bt`), `"1bar"` (`1 Bar`), `"2bar"` (`2 Bar`), `"4bar"` (`4 Bar`), `"8bar"` (`8 Bar`).
   - Compact trio placed directly on the Track toolbar (zero overlap at `1280×720` and `1024×720`):
     - `tr_shift_step_sel` dropdown
     - `btn_tr_pull_cur` (`← −`, pulls left by selected step at `_tr_cursor_beat`)
     - `btn_tr_ins_cur` (`+ →` / `+@B<N>`, inserts space by selected step at `_tr_cursor_beat`, keeping existing widget ID & `4bar` default)

## Worked Examples

- **POS-01 (2-beat comedic pause insert & reverse pull):** On a 4/4 track with clips at beat `0` and beat `16`, `track.shift_time track_song beats=2 at_beat=16` shifts beat `16 -> 18` (leaving beat `0` untouched). Calling `track.shift_time track_song beats=-2 at_beat=16` (Mode A: cursor at gap start) OR `beats=-2 at_beat=18` (Mode B: cursor on shifted clip) pulls beat `18 -> 16` cleanly!
- **POS-02 (Multi-bar shift with automations & markers):** Inserting `+2` bars (`+8` beats) at `at_beat=8` shifts clips, automations, markers, and meter changes at `>= 8` right by `8` beats; pulling `-8` beats reverses it identically; 1-step `undo` restores prior state.
- **NEG-01 (Collision / beat-0 guard):** Pulling `-8` beats at `at_beat=4` (would go negative) or pulling across a populated span with clips inside both `[at_beat, at_beat + pull)` and `[at_beat - pull, at_beat)` fails closed with `ok=False` and zero graph mutation.
