# SPEC-027: Derived Node & Track Clip Label Propagation + Track Clip Lead-In/Tail Markers (`WRK-031`)

**Status:** Verified (shipped)

> **Status:** Active (`WRK-031`)
> **Seams:** `core/graph.py` ↔ `ui/{commands,gesso_app}.py`

## 1. Purpose

1. **Derived Node & Clip Label Propagation:** When a user renames an upstream node (e.g., `Phrase 3 → Intro Violin` or `Voice 4 → Gothic Violin`), downstream derived nodes (takes like `Voice 4 (Phrase 3)`, transposed phrases like `Phrase 3 (+12st)`, bounces, arrangements, FX clips) and Track clips referencing them should immediately reflect the new name **without changing `content_hash` or causing false staleness**, while preserving any explicit user-given custom name.
2. **Track Clip Lead-In ("Esihäntä") & Tail ("Häntä") Visual Markers:** Clips placed on the Track Arrangement Timeline should visibly distinguish:
   - **Lead-in (`lead_in_sec`)**: translucent pickup region extending left of `start_beat` with a crisp vertical downbeat marker at `start_beat`.
   - **Core Musical Body**: solid main clip region from `start_beat` to `start_beat + core_beats`.
   - **Tail (`tail_sec`)**: translucent release/reverb tail extending right of `start_beat + core_beats` with a crisp vertical core-end / tail-start boundary marker and tail readout.

---

## 2. Derived Label Propagation Rules (`LP-1`, `LP-2`)

In `core/graph.py::ProvenanceGraph.rename_node(node_id, new_name)`:
1. Compute `old_display = _node_display_name(existing)`.
2. Snapshot old canonical auto-labels for all downstream derived nodes BEFORE mutating `node_id`.
3. Update `node_id`'s `name = cleaned` and sync `label` when `not existing.label or existing.label == old_display` (zero `content_hash` change!).
4. Walk `self.downstream(node_id)` in topological order. For each derived node `d` with `isinstance(d.origin, Derivation)`:
   - Compute `new_auto = _compute_derived_label(d)` from its `origin.command`, `origin.inputs`, and `origin.params`:
     - `render.realization`: `f"{voice_disp} ({phrase_disp})"`
     - `phrase.transpose`: `f"{src_disp} ({sign}{semi}st)"`
     - `decimal.transform`: `f"{src_disp} ({suffix})"`
     - `arrangement.render`: `f"{track_disp} × {mixer_disp}"`
     - `track.bounce`: `f"Bounce: {track_disp}"`
     - `fx.apply`: `f"FX: {src_disp}"`
     - `mix.bounce`: `f"Mix: {board_disp}"`
     - `phrase.repeat`: `f"{src_disp} ×{times}"`
     - `phrase.arpeggiate` / `phrase.harmonize` / `phrase.humanize`: replace leading old source display name prefix when matched.
   - **Explicit custom name preservation:**
     - If `d.name == ""` (unnamed derived node, e.g., `realization`), update `d.label = new_auto`.
     - If `d.name == old_auto` (auto-generated name at derivation time), update BOTH `d.name = new_auto` and `d.label = new_auto`.
     - If `d.name` is a distinct custom user name (`d.name != old_auto`), **preserve `d.name` untouched**!
   - **Zero staleness & atomic Undo:** All updated `name`/`label` fields live outside `content_hash` and share the single `_push_undo()` snapshot of `rename_node`, so `undo()` restores both the renamed node and every propagated downstream label atomically!
5. **Track Clip Live Label Resolution (`ui/commands.py` + `ui/gesso_app.py`):**
   - `track.add_clip` leaves `clip["label"]` empty unless the user passes an explicit custom `label=...`.
   - `GessoStudioApp._clip_display_label(clip)` resolves live `_display_name(g.get(src_id))` whenever `source_node_id in g` (showing the live propagated name on both new and legacy projects like `test2` with zero staleness!).

---

## 3. Track Clip Lead-In & Tail Geometry (`CT-1`, `CT-2`)

In `ui/gesso_app.py`:
- `_clip_timing_beats(clip) -> tuple[float, float, float]` returns `(lead_in_beats, core_beats, tail_beats)` using the clip's `realization` `duration_sec`, `lead_in_sec`, `tail_sec`, `trim_start_sec`, `trim_end_sec`, and active `bpm`:
  - `eff_lead_sec = max(0.0, lead_in_sec - trim_start_sec)`
  - `eff_total_sec = max(0.05, (trim_end_sec or duration_sec) - trim_start_sec)`
  - `eff_tail_sec = 0.0 if trim_end_sec is not None else min(tail_sec, max(0.0, eff_total_sec - eff_lead_sec - 0.05))`
  - `core_sec = max(0.05, eff_total_sec - eff_lead_sec - eff_tail_sec)`
- In `_render_track_editor()`:
  - **Lead-in region** (`lead_b > 0.02`): translucent cool-teal strip `[cx_start - lead_w, cx_start]` with a crisp vertical bright-cyan downbeat marker at `cx_start` (`▸` / `in`).
  - **Core region**: solid clip body `[cx_start, cx_core_end]` with live label, channel subtitle, and waveform bars mapped across the full clip span `[cx_lead, cx_tail_end]` (full opacity in core, dimmed in lead-in/tail).
  - **Tail region** (`tail_b > 0.02`): translucent faded strip `[cx_core_end, cx_tail_end]` with a crisp vertical amber/sky core-end divider at `cx_core_end` and compact `+X.Xs` tail tag when space permits.

---

## 4. Worked Examples

- **POS-01 (Rename Propagation + Custom Name Preservation + Atomic Undo):** Renaming `phrase_1` (`"Verse"` → `"Gothic Intro"`) immediately updates downstream `realization` (`"Violin (Verse)"` → `"Violin (Gothic Intro)"`), auto-named `phrase.transpose` (`"Verse (+12st)"` → `"Gothic Intro (+12st)"`), AND Track clip display label, leaves a custom-named derived phrase (`"My Hook"`) untouched, keeps `is_stale() == False` on all takes/arrangements, and `graph.undo()` reverts everything in one step.
- **POS-02 (Lead-In & Tail Markers):** A clip placed at `start_beat=4` with `lead_in_sec=0.5`, `duration_sec=3.5`, `tail_sec=1.0` at `120 BPM` (`lead=1.0b, core=4.0b, tail=2.0b`) renders lead-in left of beat 4 (`beat 3..4`), solid core (`beat 4..8`), and translucent tail (`beat 8..10`) with crisp boundary markers at beat 4 and beat 8.
- **NEG-01 (Zero False Staleness):** Renaming an upstream phrase/voice/track referenced by a bounced arrangement never changes `content_hash` or marks any realization stale.
