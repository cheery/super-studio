# SPEC-074 — Track Clip Grid-Locked Micro-Shift (`offset_beats`)

## Goal
Allow musicians to nudge any Track clip earlier or later by sub-beat increments (e.g. `±0.25` beats = `±1/16`, or fine `±0.0625` beats) **without moving its bar-aligned `start_beat` off the grid**. Dragging, copying, pasting, duplicating, or splitting a clip preserves its `offset_beats` and never snaps it back out of sync.

## Shared Seam Contract

### 1. Canonical Clip Payload (`core/kinds.py`)
- Optional decimal field `offset_beats` on `track.clips[i]`:
  - Validated range: `[-4.0, +4.0]` beats (`PayloadValidationError` outside range).
  - Normalized via `canonical_decimal_str(...)`.
  - **Omitted when `Decimal(offset_beats) == 0`** so existing projects have zero `v1` hash drift.

### 2. Live & Offline Audio Parity (`engine/runner_mix.py`, `ui/gesso/audio.py`, `engine/runner.py`)
- Effective playback beat is `eff_beat = start_beat + offset_beats` (propagated through `flatten_track()`, `_synthesize_track_audio()`, and live C audio sync).
- When `eff_beat < 0` (e.g. clip at beat `0` with `offset_beats = -0.25`), the negative lead is converted cleanly to `start_s = eff_beat * sec_per_beat` (`start_f < 0` trims leading samples cleanly in live playback; `min_audio_start` preserves lead-in in offline mix).

### 3. CommandBus (`ui/cmd/variations.py`)
- `track.trim_clip <track_id> <clip_id>` accepts:
  - `offset=<float|none>` (or `offset_beats=...`): sets absolute `offset_beats` (or clears when `0`/`none`/`clear`).
  - `nudge_offset=<delta_float>`: adds delta to current `offset_beats` (clamped to `[-4.0, +4.0]`, clears if `abs < 1e-4`).
  - `reset=true`: also clears `offset_beats`.

### 4. Track UI (`ui/gesso/variations.py`, `ui/gesso/auto_tools.py`, `ui/gesso/track_mixer.py`)
- Clip rectangle stays visually aligned to `start_beat` on the bar grid.
- When `abs(offset_beats) > 1e-4`, a crisp pill badge (`«0.25b` / `+0.25b»`) draws on the clip header.
- Bottom clip selection bar exposes `«¼` (`btn_tr_offset_dec`), clickable offset pill (`btn_tr_offset_reset`), and `¼»` (`btn_tr_offset_inc`); clip right-click menu exposes `« Shift −¼b` / `» Shift +¼b` (+ reset when non-zero).

## Worked Examples

- **POS-1 (Fix +0.25b late reversed drums):** Clip `clip_4_0094` sits cleanly at `start_beat = "90"` with `offset_beats = "-0.25"`. Moving the clip to beat `108` keeps `start_beat = "108"` and `offset_beats = "-0.25"`; both live playback and offline bounce trigger its downbeat at `107.75` beats.
- **POS-2 (Zero-drift default):** Clip without `offset_beats` or reset via `offset=none` omits `"offset_beats"` from normalized `track` payload.
- **NEG-1 (Out-of-range offset):** `offset_beats = "5.0"` raises `PayloadValidationError` (`must be in [-4, 4]`).
- **NEG-2 (Derived track immutable):** Running `track.trim_clip <derived_track> <cid> nudge_offset=-0.25` raises `ImmutableNodeError`.
