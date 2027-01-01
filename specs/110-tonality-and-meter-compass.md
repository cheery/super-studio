# SPEC-110: Live Tonality & Meter Compass (`core/tonality_compass.py` & Gesso `◎ Key` Assistant)

- **Work item:** `WRK-134`
- **Owner seam:** Pure-stdlib `core/tonality_compass.py` (`G06` clean) + Gesso UI `ui/gesso/tonality_compass.py` (`GessoTonalityCompassMixin`, launched beside `⇄ CP` in Phrase Editor).
- **Goal:** Give composers an optional, non-blocking live diagnostic assistant (launched exactly like `⇄ CP`) that explains *why* a melody's tonality or meter feels different from what was intended, detects intentional chromatic/atonal writing (with a dedicated `Atonal / 12-Tone` lens), and links in 1 click to `#key` adoption or `⇄ Re-Key`.

---

## 1. Pure-Stdlib Contract (`core/tonality_compass.py`)

### Entry Point
```python
analyze_tonality_and_meter(
    notes: Sequence[Mapping[str, Any]],
    *,
    target_key: str = "C major",
    time_sig: str = "4/4",
    length_bars: float | None = None,
) -> CompassReport
```

### Tonality Gravity Model
- Evaluates all `12 × 7` diatonic key/mode hypotheses (`REKEY_ROOTS` × `REKEY_MODES`: `major`, `minor`, `dorian`, `phrygian`, `lydian`, `mixolydian`, `locrian`).
- Each note contributes pitch-class weight:
  - `w = dur_weight * vel_weight * metric_weight * structural_weight`
  - Downbeats (`beat % bpb ≈ 0`) receive `1.45×`; opening note receives `1.35×`; final note (or lowest/longest cadential note in final bar) receives `1.85×`.
- For each candidate `(root_pc, mode)`:
  - `in_scale_ratio` = fraction of weighted energy inside the 7-note scale.
  - `tonic_anchor` = weighted share on scale degree `1` (`root_pc`) + `0.55 *` degree `5` (`(root_pc + 7) % 12`) + cadence/opening bonus when first or final note lands on `root_pc` (or degree `5`).
  - `score` combines `in_scale_ratio` (`0.60`), `tonic_anchor` (`0.28`), and mode-characteristic degree presence (`0.12`, e.g. `b3` for minor, `#4` for lydian, `b2` for phrygian, `6` for dorian, `b7` for mixolydian, `b5` for locrian).
- Classification (`tonal_status`):
  - `"empty"`: `< 2` notes.
  - `"atonal"`: `distinct_pcs >= 9` AND (`best_in_scale_ratio < 0.78` OR `normalized_entropy >= 0.90` OR `tonic_dominance < 0.16`).
  - `"on_key"`: `target_in_scale_ratio >= 0.85` AND (`detected_key == target_key` OR `target_score >= best_score - 0.045`).
  - `"relative_drift"`: `target_in_scale_ratio >= 0.85` (same/near-same scale pitch collection!) YET `detected_key != target_key` with clear gravity margin (`best_score - target_score > 0.045`) — e.g. targeting `D minor` while cadencing/accenting on `F major`!
  - `"key_drift"`: `target_in_scale_ratio < 0.85` and not `"atonal"` — melody uses substantial out-of-scale accidentals and pulls toward `detected_key`.
- Per-note classification (`note_roles: tuple[str, ...]` aligned 1:1 to input `notes`):
  - `"tonic"`, `"dominant"`, `"in_scale"`, `"out_of_scale"` (relative to `target_key`).
- Per-bar summary (`bars: tuple[BarCompass, ...]`):
  - `bar_index` (1-based), `note_count`, `in_scale_pct`, `out_of_scale_count`, `bar_key`, `is_tonal_drift`, `is_meter_drift`.
- 12-tone coverage (`pitch_class_counts: tuple[int, ...]` length 12, `distinct_pcs: int`, `unused_pcs: tuple[int, ...]`, `entropy: float`).

### Meter & Grouping Gravity Model
- Compares onset/duration/velocity accents against the declared `time_sig` (`bpb = beats_per_bar(time_sig)`):
  - **`6/8` (`bpb = 3.0`):** compares `3+3` (`0.0, 1.5`) vs. `3/4` (`0.0, 1.0, 2.0`). If `3/4` ratio exceeds `3+3` by clear margin, flags `meter_status = "drifting"` (`felt_meter = "3/4 (2+2+2)"`).
  - **`3/4` (`bpb = 3.0`):** checks beat-0 downbeat strength and `3`-beat periodicity vs. `4/4` (`4`-beat periodicity) and `6/8` (`1.5`-beat syncopation).
  - **`5/4` (`bpb = 5.0`):** distinguishes `3+2` (`0.0, 3.0`) vs `2+3` (`0.0, 2.0`) vs competing `4/4` (`4`-beat periodicity across bars!).
  - **`7/8` (`bpb = 3.5`):** distinguishes `2+2+3` (`0.0, 1.0, 2.0`), `3+2+2` (`0.0, 1.5, 2.5`), `2+3+2` (`0.0, 1.0, 2.5`) vs competing `4/4`.
  - **`9/8` (`bpb = 4.5`):** distinguishes `3+3+3` (`0.0, 1.5, 3.0`) vs `2+2+2+3` (`0.0, 1.0, 2.0, 3.0`).
  - **`4/4` (`bpb = 4.0`):** checks downbeat/backbeat (`0.0, 2.0` + `1.0, 3.0`) vs `3/4` periodicity.
- Also detects **flat velocity / uniform pulse** (`meter_status = "ambiguous"` when notes have zero accent contrast across >= 8 uniform notes in an odd/compound meter, matching Guide 12 Trap #1!).

---

## 2. Worked `POS` / `NEG` Examples

### `POS-1`: On-Key `D minor` Melody
- **Input:** `D4(1.0) -> F4(0.5) -> A4(1.0) -> G4(0.5) -> F4(0.5) -> E4(0.5) -> D4(2.0)`, `target_key="D minor"`, `time_sig="4/4"`.
- **Expected:** `tonal_status == "on_key"`, `detected_key == "D minor"`, `target_in_scale_pct == 100.0`, `out_of_scale_count == 0`, `meter_status == "locked"`.

### `POS-2`: Relative Major Drift (`D minor` Target, Actually Sounds Like `F major`)
- **Input:** `F4(1.5, v=110) -> A4(0.5) -> C5(1.0, v=106) -> Bb4(0.5) -> A4(0.5) -> G4(1.0) -> F4(3.0, v=112)`, `target_key="D minor"`, `time_sig="4/4"`.
- **Expected:** `target_in_scale_pct == 100.0` (every note is in D minor's 7 notes!), YET `tonal_status == "relative_drift"`, `detected_key == "F major"`, reason mentions `F` gravity on downbeats/cadence.

### `POS-3`: Chromatic / 12-Tone Atonal Row
- **Input:** All 12 pitch classes (`C4, F#4, D#4, A4, G4, C#4, B4, F4, D4, G#4, E4, A#4`) equal durations & velocities, `target_key="C major"`.
- **Expected:** `tonal_status == "atonal"`, `distinct_pcs == 12`, `unused_pcs == ()`, `entropy >= 0.95`.

### `POS-4`: `6/8` Meter Drifting Into `3/4` (`2+2+2`)
- **Input:** 4 bars in `time_sig="6/8"` (`bpb=3.0`) where strong accented notes (`v=112`, `dur=1.0`) hit on beats `0.0, 1.0, 2.0` of every bar (zero accents on `1.5`).
- **Expected:** `meter_status == "drifting"`, `"3/4"` in `felt_meter`.

### `NEG-1`: Single-Note / Empty Phrase
- **Input:** `[]` or 1 note.
- **Expected:** Never divides by zero; returns `tonal_status == "empty"`, `meter_status == "empty"`, empty drift lists.

### `NEG-2`: `5/4` Phrase With `3+2` Accents Must NOT False-Alarm as `4/4`
- **Input:** 4 bars in `time_sig="5/4"` with strong chords/accents on beat `0.0` (`dur=3.0, v=110`) and beat `3.0` (`dur=2.0, v=100`).
- **Expected:** `meter_status == "locked"`, `"3+2"` in `detected_grouping`.

---

## 3. Gesso UI Contract (`ui/gesso/tonality_compass.py`)

- **Trigger button:** `btn_pr_compass_toggle` (`◎ Key` / `◎ Atn`, `56 px`) in Phrase Editor Bottom Take Bar right beside `⇄ CP` (`btn_pr_cp_toggle`).
- **Persistence:** `phrase.metadata` keys `compass_enabled` (`True` or omitted), `compass_lens` (`"tonal"` | `"atonal"`, omitted when default), `compass_target_key` (omitted when using `#key`). Zero `v1` hash drift when off!
- **Popover (`layer=10`, `mw=524, mh=456`, zero overlap at `1280×760` & `1024×720`):**
  1. Segmented lens selector (`Overlay Off | Tonal Lens | Atonal / 12-Tone`) + Target Key (`#key` / Root / Mode).
  2. Live **Tonality Gravity** card (Target vs. Detected, confidence %, reason, bar-drift summary, 12-tone coverage row `C..B` showing used vs. missing pitch classes).
  3. Live **Meter & Grouping** card (Declared vs. Felt grouping, status badge, concrete tip).
  4. Action footer: `✓ Set #key → <Detected>` (when tonal & differs from `#key`), `⇄ Open Re-Key…` (opens `GessoRekeyModalMixin` prefilled!), and `Done`.
- **Piano Roll Overlay:** When `compass_overlay_enabled`:
  - `Tonal` lens highlights `"out_of_scale"` notes with a crisp amber/rose outline + small `≠` corner dot, and marks tonal/meter drift bars subtly at the top of the Piano Roll grid.
  - `Atonal` lens subtly marks repeated pitch classes vs. fresh pitch classes and displays `12-Tone: N/12` in the HUD pill.
  - HUD pill sits cleanly at top-right (or stacked cleanly beneath the `⇄ CP` HUD pill when both overlays are enabled simultaneously — zero overlap!).
- **Glyph safety (`T02`):** Strictly ASCII + verified DejaVuSans geometric symbols (`◎`, `⇄`, `✓`, `×`, `≠`, `·`, `→`) — zero emoji / tofu boxes!
