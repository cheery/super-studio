# SPEC-092: Counterpoint & Voice-Leading Assist Tools (`core/counterpoint.py`, `phrase.counterpoint` & Piano/Track Roll Overlay)

## 1. Goal & Philosophy

Provide musicians composing horizontal, multi-voice counterpoint (from classical species/Bach two-part writing to dark gothic/modal polyphony like *Varjo ilman miekkaa*) with:

1. **Live Two-Voice Interval & Motion Analysis (`core/counterpoint.py`)** comparing an edited voice (`voice_a`) against any reference voice (`voice_b` — automatic Track-Context ghost sibling, visible Track Roll ghost staff, or any chosen `phrase` node).
2. **Two Musical Lenses (`strict` vs. `dark`):**
   - **`strict` (Baroque / Strict):** Celebrates contrary & oblique motion and imperfect consonances (`m3/M3/m6/M6`); flags parallel/direct 5ths & 8ves (`‖5`, `‖8`), unprepared strong-beat dissonances (`m2`, `M7`, `TT`), and voice crossings (`×`).
   - **`dark` (Dark / Modern):** Celebrates contrary/oblique motion AND intentional biting semitone/tritone/major-7th tension (`m2◆`, `TT◆`, `M7◆` as *color/bite* rather than errors!), while still flagging unintentional hollow parallel 5ths/8ves and accidental voice crossings as gentle advisory notes (`~`).
3. **Provenance-Linked Companion-Line Generator (`phrase.counterpoint`)** with 4 distinct contrapuntal idioms:
   - `contrary` — **Contrary Shadow:** moves strictly against the cantus firmus contour (contrary/oblique preference), targeting smooth imperfect consonances (`3rd`/`6th`) in `strict` or dark tension + stepwise resolution in `dark`, avoiding parallel 5ths/8ves and large leaps.
   - `lament` — **Chromatic Lament Bass:** anchors a slow descending *passus duriusculus* (`1 → ♭7/7 → ♭6/6 → 5`, with key/mode awareness and optional turnaround) below the melody, nudging chromatic clash spots cleanly where needed.
   - `halo` — **3rd/6th Halo:** weaves a lyrical companion line primarily in scale-aware `3rds` and `6ths` above or below the melody with oblique breathing and anti-parallel-5th/8ve guards.
   - `suspension` — **4-3 / 7-6 / 9-8 Suspensions:** prepares a consonant tone on the preceding beat, ties/holds it across the next cantus firmus attack to form an expressive suspension (`4-3`, `7-6`, or `9-8` — or `2-3` bass suspension when placed below), and resolves it down by step!

## 2. Core Pure-Stdlib Contract (`core/counterpoint.py`, `G06` clean)

Must import **only** Python stdlib + `core.*` (`G06-core-boundary`).

### Data Structures

- `VALID_CP_LENSES = ("strict", "dark")`
- `VALID_CP_STYLES = ("contrary", "lament", "halo", "suspension")`
- `VALID_CP_REGISTERS = ("auto", "above", "below")`
- `CounterpointSlice` (frozen dataclass):
  - `start_beat: float`
  - `end_beat: float`
  - `pitch_a: int` (edited voice pitch; highest sounding if polyphonic)
  - `pitch_b: int` (reference voice pitch; nearest/primary sounding)
  - `semitones: int` (`abs(pitch_a - pitch_b)`)
  - `interval_class: int` (`semitones % 12`)
  - `interval_label: str` (`"U"`, `"m2"`, `"M2"`, `"m3"`, `"M3"`, `"P4"`, `"TT"`, `"P5"`, `"m6"`, `"M6"`, `"m7"`, `"M7"`, `"8"`, `"m9"`, `"M9"`, `"m10"`, `"M10"`, `"P11"`, `"#11"`, `"P12"`, ...)
  - `interval_short: str` (compact pill text: `"1"`, `"m2"`, `"2"`, `"3"`, `"4"`, `"TT"`, `"5"`, `"6"`, `"7"`, `"8"`, `"9"`, `"10"`, ...)
  - `consonance: str` (`"perfect"` | `"imperfect"` | `"fourth"` | `"dissonant"`)
  - `motion: str` (`"start"` | `"contrary"` | `"oblique"` | `"similar"` | `"parallel"` | `"static"`)
  - `is_crossing: bool` (`(pitch_a - pitch_b)` flips sign relative to the dominant voice ordering)
  - `is_parallel_fifth: bool`
  - `is_parallel_octave: bool`
  - `is_direct_perfect: bool` (hidden 5th/8ve: similar motion into P5/P8 with a leap in upper voice)
  - `is_suspension: bool` (voice held from consonant prior slice into `P4`/`m7`/`M7`/`m9`/`M9`/`M2` and resolving down by `1–2` semitones on next slice)
  - `suspension_tag: str` (`""` | `"4-3"` | `"7-6"` | `"9-8"` | `"2-3"`)
  - `severity: str` (`"good"` | `"neutral"` | `"color"` | `"warn"` | `"alert"`)
  - `note_index_a: int` (index of active note in `voice_a`, or `-1`)
  - `reason: str` (short human-readable explanation)
- `CounterpointReport` (frozen dataclass):
  - `lens: str`
  - `slices: tuple[CounterpointSlice, ...]`
  - `contrary_count: int`
  - `oblique_count: int`
  - `similar_count: int`
  - `parallel_count: int`
  - `parallel_fifth_count: int`
  - `parallel_octave_count: int`
  - `crossing_count: int`
  - `suspension_count: int`
  - `bite_count: int` (intentional dark semitone/tritone/M7 tensions)
  - `independence_pct: float` (`(contrary + oblique) / max(1, moving_transitions) * 100.0`)
  - `summary: str`

### Core Functions

- `analyze_two_voice_counterpoint(notes_a, notes_b, *, lens="strict", beats_per_bar=4.0, time_window=None) -> CounterpointReport`
  - Sweeps exact event boundaries `(start_beat, end_beat)` where both `notes_a` and `notes_b` sound simultaneously (ignoring micro-slivers `< 0.03` beats).
  - Detects exact contrary / oblique / similar / parallel / static motion across consecutive active slices.
  - Detects parallel 5ths (`P5 -> P5` with pitch change), parallel octaves/unisons (`P8/U -> P8/U` with pitch change), voice crossings (compared against dominant ordering `mean(pitch_a - pitch_b)`), and prepared+resolved suspensions (`4-3`, `7-6`, `9-8`, `2-3`).
  - Applies `lens`:
    - In `strict`: `contrary`/`oblique` + imperfect consonance / resolved suspension = `"good"`; parallel 5th/8ve or unprepared strong-beat `m2`/`M7`/`TT` = `"alert"`; crossing or direct 5th/8ve = `"warn"`.
    - In `dark`: `contrary`/`oblique` = `"good"`; `m2`/`M7`/`TT` = `"color"` (celebrated dark bite, counted in `bite_count`, NEVER `"alert"`); parallel 5th/8ve & crossings = gentle `"warn"` (never blocking).
- `generate_counterpoint_phrase(source_payload, *, style="contrary", register="auto", lens="strict", key="C major", seed=0, name=None) -> dict[str, Any]`
  - Pure deterministic generator returning a valid `phrase` payload preserving `time_sig`, `length_bars`, and `key_changes` (omitting empty optional fields for zero `v1` hash drift).
  - Uses bar-scoped `resolve_key_at_bar()` so generated companion lines follow modulations cleanly!
  - Enforces register bounds (`28..96`), smooth stepwise voice leading, anti-parallel-5th/8ve scoring, and distinct musical behavior for all 4 styles (`contrary`, `lament`, `halo`, `suspension`).

## 3. Live Provenance DAG & CommandBus Contract

- **`phrase.counterpoint <phrase_id> [style=contrary|lament|halo|suspension] [register=auto|above|below] [lens=strict|dark] [key=<str>] [seed=0] [derived=true|false]`**
  - Fail-closed if `<phrase_id>` is not a `phrase`, has `0` notes, or any enum argument is invalid.
  - Default `derived=true`: derives a live provenance-linked `phrase` via `graph.derive("phrase.counterpoint", inputs={"phrase": pid, "key": key_id}, params=...)` in **1 atomic Undo step** (just like `phrase.split_voices` and `phrase.harmonize`). Editing the source phrase marks the companion line stale (`↻`), `node.recompute` regenerates it cleanly, and `node.thaw` detaches it into a standalone editable phrase.
  - `derived=false`: creates an immediately editable standalone copy in 1 Undo step.
  - Returns `data={"action": "phrase_counterpoint", "source_phrase_id": pid, "phrase_id": new_id, "style": style, "register": register, "lens": lens, "derived": derived, "note_count": N, "report_summary": ...}`.
- **`counterpoint.analyze <phrase_a> <phrase_b> [lens=strict|dark]`**
  - Read-only analysis verb (`mutated=False`) returning full `CounterpointReport` counts + slice list.
- **`view.counterpoint [on|off|toggle] [lens=strict|dark] [ref=<phrase_id|auto>]`**
  - Toggles/configures the live Gesso Piano Roll & Track Roll Counterpoint Overlay (`mutated=False`).

## 4. Gesso UI Contract (`ui/gesso/counterpoint.py`)

- Dedicated `GessoCounterpointMixin` keeping `gesso_app.py`, `phrase_score.py`, `handlers_input.py`, and `server.py` strictly `<= 2000 L` (`L02` clean).
- **Verified DejaVuSans glyphs ONLY** (`⇄`, `⇅`, `↗`, `↘`, `→`, `‖`, `×`, `◆`, `✦`, zero tofu boxes; NEVER `∥` `U+2225`).
- **Phrase Editor:**
  - Compact **`⇄ CP`** button (`btn_pr_cp_toggle`) in the Bottom Take Bar (teal when active in `strict`, violet when active in `dark`, slate when off).
  - Clicking **`⇄ CP`** opens a sleek `layer=10` **Counterpoint Assistant Popover** (`cp_popover`) right above the button:
    - Overlay Mode: `Off | Baroque | Dark` (`cp_lens_tabs`)
    - Reference Voice: `Auto (Track Ghost)` + project phrases (`cp_ref_sel`)
    - Live Diagnostic Strip (`⇄ Contrary %`, `‖5/8`, `× Cross`, `4-3 Susp` / `◆ Bite`)
    - Generator Row: Style (`Contrary | Lament | Halo | Susp`), Register (`Auto | Above | Below`), **`✦ Generate Line`** (`btn_cp_generate`) — generates the companion line and automatically selects it as the active Reference Voice (and enables the overlay) so the musician immediately sees and hears both voices!
  - When Overlay is ON in **Piano Roll**:
    - If a manual Reference Phrase is chosen (and not already drawn as a Track Ghost), draws its subtle translucent reference voice notes behind the Piano Roll so the musician sees both lines together even before placing them on a Track!
    - Draws clean vertical connector hairlines + crisp interval & motion badges (`3⇄`, `6⇄`, `4-3`, `‖5!`, `m2◆`) between sounding notes, plus a compact non-overlapping top-right HUD pill (`⇄ 78% · ‖0 · ×0`).
- **Track Roll:**
  - Compact **`⇄ CP`** toggle button (`btn_tr_roll_cp`) right beside `+ Draft` in the Track Roll Left Rail.
  - When ON, analyzes the active editable staff against the nearest visible ghost staff, drawing the same clean interval/motion badges + top-right HUD pill directly on the Track Roll grid.
- **DAG Phrase Right-Click Context Menu:**
  - Adds **`⇄ Counterpoint (Contrary)`** shortcut on `phrase` nodes.

## 5. Worked Examples (`POS` / `NEG`)

- **POS-1 (Clean contrary 3rds/6ths in `strict`):** Voice A `E5→D5→C5`, Voice B `C4→D4→E4` (4 beats each). `analyze_two_voice_counterpoint(..., lens="strict")` reports intervals `M10`→`8`→`m6` (`10`, `8`, `6`), `contrary_count == 2`, `parallel_fifth_count == 0`, `parallel_octave_count == 0`, `crossing_count == 0`, `independence_pct == 100.0`.
- **POS-2 (Parallel 5ths & octaves detection):** Voice A `G4→A4→B4`, Voice B `C4→D4→E4`. `strict` reports `parallel_fifth_count == 2`, `severity == "alert"`, `reason` mentioning parallel 5th; `dark` reports `parallel_fifth_count == 2`, `severity == "warn"`.
- **POS-3 (Dark/Modern lens celebrates biting semitones/tritones):** Voice A `E5`, Voice B `F4` (`M7`) followed by `D#5` vs `A4` (`TT`). `strict` marks strong-beat `M7`/`TT` as `"alert"`; `dark` marks them as `"color"` with `bite_count == 2` and `alert_count == 0`.
- **POS-4 (4-3 Suspension detection & generation):** Voice A holds `G4` across Voice B `C4→D4` (`P5` → `P4` suspended) and resolves to `F#4` (`M3` over `D4`). Analyzer tags `is_suspension=True`, `suspension_tag="4-3"`. `generate_counterpoint_phrase(..., style="suspension")` emits real prepared-held-resolved suspensions with `suspension_count >= 1`.
- **POS-5 (Lament Bass & Contrary Shadow generation + Live Provenance):** `phrase.counterpoint p1 style=lament register=below` creates a derived phrase with descending bass motion (`pitch[0] > pitch[-1]`), zero parallel 5ths/8ves against `p1`, and `1`-step Undo cleanly removes it. Editing `p1` marks the derived counterpoint phrase stale, and `node.recompute` updates it cleanly.
- **NEG-1 (Empty phrase / bad style / bad lens):** `phrase.counterpoint` on an empty phrase or with `style=bogus` fails closed (`ok=False`) without mutating the graph or pushing an Undo frame.
- **NEG-2 (Non-overlapping voices):** Two phrases occupying disjoint beat ranges (`0..4` vs `8..12`) return an empty `slices=()` report with zero division-by-zero crashes (`independence_pct == 0.0`).
