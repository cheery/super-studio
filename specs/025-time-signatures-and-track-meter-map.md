# SPEC-025: Phrase Time Signatures & Mid-Track Time-Signature Changes (`meter_changes`)

**Status:** Implemented (`WRK-027`)
**Modules:** `core/kinds.py`, `core/__init__.py`, `engine/protocol.py`, `engine/runner.py`, `ui/commands.py`, `ui/gesso_app.py`

## 1. Problem & Goals

Super Studio currently hardcodes `4.0` quarter-note beats per bar across Phrase Piano Roll, Step Sequencer (`16` steps/bar), melody loop playback, render duration estimation, and Track Arrangement Timeline barlines. Musicians composing in `3/4`, `6/8`, `5/4`, `7/8`, `12/8`, or progressive songs that change meter mid-arrangement cannot express or visualize those meters.

**Goals:**
- Canonical, zero-dependency meter math in `core/kinds.py` with **100% hash parity** for existing `4/4` projects (default `4/4` and empty `meter_changes` are omitted from normalized payloads).
- Phrase-level `time_sig` driving Piano Roll barlines & beat ticks, Step Sequencer adaptive steps/bar (`3/4`→12, `7/8`→14, `5/4`→20, `6/8`→12), loop playback duration, and `RenderRequest.beats_per_bar`.
- Track-level base `time_sig` + mid-track `meter_changes: [{bar, time_sig}]` driving variable-width barlines, `B5 3/4` / `B9 7/8` timeline markers, total beat calculation, and playback loop bounds.

## 2. Canonical Meter Math & Schemas (`core/kinds.py`)

- `TIME_SIG_PRESETS = ("4/4", "3/4", "6/8", "2/4", "5/4", "7/8", "5/8", "9/8", "12/8")`
- `parse_time_signature(raw: str) -> tuple[int, int]`: validates `num in 1..32`, `den in (1, 2, 4, 8, 16)`.
- `beats_per_bar(time_sig: str = "4/4") -> float`: `num * (4.0 / den)` in canonical quarter-note beats.
- `beat_subdivision(time_sig: str = "4/4") -> float`: `4.0 / den` (`1.0` for `/4`, `0.5` for `/8`).
- `steps_per_bar(time_sig: str = "4/4", step_beats: float = 0.25) -> int`: `max(1, int(round(beats_per_bar(time_sig) / step_beats)))`.
- `phrase` payload: optional `"time_sig": str` (omitted when `"4/4"`).
- `track` payload:
  - optional `"time_sig": str` (base meter at bar 1; omitted when `"4/4"`).
  - optional `"meter_changes": [{"bar": int, "time_sig": str}, ...]` (sorted by `bar >= 2`, unique per bar, omitted when empty).
- `compute_track_bar_grid(total_bars: int, base_time_sig: str = "4/4", meter_changes: Sequence[Mapping] = ()) -> list[dict]`:
  - Returns per-bar descriptors `{bar, start_beat, dur_beats, time_sig, is_change, beat_step}` for `bar = 1..total_bars`.
- `track_total_beats_from_grid(total_bars, base_time_sig, meter_changes) -> float`: sum of `dur_beats` across `1..total_bars`.

## 3. Command Contracts (`ui/commands.py`)

- `phrase.set_meter <phrase_id> <num/den>`: validates meter via `parse_time_signature` and updates `phrase.payload["time_sig"]`.
- `track.set_meter <track_id> <num/den> [bar=1]`:
  - `bar == 1`: sets track's base `time_sig`.
  - `bar >= 2`: upserts `{"bar": bar, "time_sig": ts}` in `track.payload["meter_changes"]`.
- `track.remove_meter <track_id> bar=<int>`: removes mid-track meter change at `bar >= 2`.
- `step.clear_row <phrase_id> pitch=36 [bar=0]`: computes bar window `[bar * bpb, (bar + 1) * bpb)` using the phrase's `time_sig`.

## 4. Engine & UI Surfaces

- `RenderRequest.beats_per_bar: float = 4.0` populated from `beats_per_bar(phrase.payload.get("time_sig", "4/4"))` in `StudioRunner`, honored by `GuideSynthEngine` and duration estimation.
- **Phrase Editor**: `phrase_meter_sel` dropdown in header; Piano Roll draws barlines every `bpb` beats (`B1 3/4`, `B2`, ...) and beat lines every `beat_subdivision`; Step Sequencer adapts to `steps_per_bar(ts)` columns (`B1..Bn` paging at `bar_idx * bpb`) and live playhead highlight; melody playback loops at `length_bars * bpb * 60 / bpm`.
- **Track Editor**: `track_meter_sel` (base meter at B1) + mid-track meter change bar input (`tr_meter_bar_in`), meter dropdown (`tr_meter_change_sel`), `+M` (`btn_tr_add_meter`), and `×M` (`btn_tr_rm_meter`) right in the Timeline header; draws variable-width bars from `compute_track_bar_grid(...)` with amber/violet vertical markers and `B5 3/4` / `B9 7/8` pills on every meter-change bar.

## 5. Worked Examples (POS & NEG)

### POS-01: Phrase Meter (`3/4` Waltz & `7/8` Odd Meter) Across Piano Roll, Step Sequencer & Render
1. `phrase.set_meter phrase_piano 3/4` sets `time_sig="3/4"` (`beats_per_bar=3.0`, `steps_per_bar=12`, 4 bars = `12.0` beats).
2. Rendering via `guide_synth` at 120 BPM produces `6.0 s` (`12 beats * 0.5 s/beat`), NOT `8.0 s`.
3. Switching to `7/8` gives `beats_per_bar=3.5`, `steps_per_bar=14`, and clicking step 13 in Bar 2 places a note at `3.5 + 13 * 0.25 = 6.75` beats.

### POS-02: Mid-Track Time-Signature Changes (`4/4` → `3/4` @ B5 → `7/8` @ B9)
1. `track.set_meter track_song 3/4 bar=5` and `track.set_meter track_song 7/8 bar=9` on a 12-bar track.
2. `compute_track_bar_grid(12, "4/4", ...)` places B1..B4 at beats `0, 4, 8, 12`, B5..B8 at `16, 19, 22, 25`, B9..B12 at `28, 31.5, 35, 38.5` (total `42.0` beats).
3. `track.remove_meter track_song bar=5` removes the bar-5 change cleanly; `undo` restores it; `ProvenanceGraph.load_json()` round-trips `meter_changes` identically.

### NEG-01: Invalid Time Signatures & Invalid Bars Reject Cleanly
1. `phrase.set_meter phrase_piano 4/3` (invalid denominator `3`) returns `ok=False`.
2. `track.set_meter track_song 0/4 bar=1` or `track.remove_meter track_song bar=1` returns `ok=False`.
