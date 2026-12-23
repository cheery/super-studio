# SPEC-028: 1-Click Automation Presets & Interactive GPU `curve` Kind Editor (`WRK-028`)

**Status:** Verified (shipped)

> **Status:** Active (`WRK-028`)
> **Seams:** `ui/commands.py` ↔ `ui/gesso_app.py` (over canonical `core` `curve` + `track.automations`)

## 1. Purpose

Replace the single fixed `+ Fade` Track automation action with:
1. **6 One-Click Automation Presets** (matching the beloved HTML-UI automation workflow):
   - `fade_in`: `Fade In` (`gain_db`: `-18 → 0 dB`)
   - `fade_out`: `Fade Out` (`gain_db`: `0 → -18 dB`)
   - `boost`: `Boost` (`gain_db`: `0 → +3 → 0 dB`)
   - `duck`: `Duck / Dip` (`gain_db`: `0 → -6 → 0 dB`)
   - `pan_lr`: `Pan L→R` (`pan`: `-0.8 → +0.8`)
   - `pan_rl`: `Pan R→L` (`pan`: `+0.8 → -0.8`)
2. **Interactive GPU `curve` Kind Editor** (`_render_curve_editor` in `ui/gesso_app.py`):
   - Opens automatically when focusing any `curve` node (from Outliner, Track `Edit Curve` button, or automation block right-click).
   - Displays a crisp coordinate grid, `linear`/`step` polyline curve, draggable breakpoint nodes, click-to-add, right-click-to-delete, `Linear`/`Step` toggle, and 1-click preset buttons.

---

## 2. Typed `CommandBus` Verbs (`ui/commands.py`)

- `track.add_auto_preset <track_id> preset=<id> [lane=...] [beat=0] [dur=4] [channel=...]`
  - Creates a canonical `curve` node populated from `AUTOMATION_PRESETS[preset]` scaled to `dur`, places the automation block on `<track_id>` (targeting the lane's `default_channel` or explicit `channel`), and returns `{"auto_id", "curve_id", ...}`.
- `curve.add_point <curve_id> beat=<f> value=<f> [interp=linear|step]`
- `curve.move_point <curve_id> idx=<i> beat=<f> value=<f>`
- `curve.delete_point <curve_id> idx=<i>` (rejects deleting below 1 point)
- `curve.toggle_interp <curve_id> idx=<i>` (toggles `"linear"` ↔ `"step"`)
- `curve.apply_preset <curve_id> preset=<id> [dur=...]` (replaces points with scaled preset points + unit, undoable)

---

## 3. Worked Examples

- **POS-01 (1-Click Preset Placement):** Running `track.add_auto_preset track_song preset=duck lane=lane_piano beat=4 dur=4` creates a `curve` node with points `(0, 0) → (1, -6) → (3, -6) → (4, 0)` (unit `dB`), places it on `lane_piano` targeting `piano.gain_db`, and renders a visible dip silhouette on the Track Timeline.
- **POS-02 (Interactive Curve Editor Breakpoints):** Focusing a `curve` node renders the GPU breakpoint canvas; clicking empty grid adds a breakpoint (`curve.add_point`), dragging a breakpoint updates its `(beat, value)` (`curve.move_point`), toggling `Step` switches interpolation (`curve.toggle_interp`), right-clicking deletes it (`curve.delete_point`), and Undo restores each edit.
- **NEG-01 (Invalid Preset / Last Point Guard):** Unknown preset ID or attempting to delete the sole remaining breakpoint raises a clean `CommandResult(ok=False)` error without mutating graph state.
