# SPEC-097: Multi-Voice Polyphonic Counterpoint Analysis (`2–6` Voices, All-Pairs Piano Roll & Track Roll)

- **Status:** Draft (`WRK-108`)
- **Owner:** `core/counterpoint.py`, `ui/cmd/variations.py`, `ui/gesso/counterpoint.py`
- **Invariants:** Pure-stdlib `core/counterpoint.py` (`G06` clean), 100% backward compatible with 2-voice `analyze_two_voice_counterpoint()`, zero `v1` schema hash drift, crisp non-overlapping overlay pills even on dense 4-voice fugues/chorales, zero tofu glyphs (`T02`).

## 1. Problem & Goal

`WRK-101` introduced two-voice counterpoint analysis (`analyze_two_voice_counterpoint`), which in `Self` mode forced `separate_voices(..., max_voices=2)` (`Upper vs Bass`) and in Track Roll only compared the active staff against the first visible sibling. In 3–4+ voice polyphony (fugues, chorales, chamber trios/quartets), inner-voice parallel 5ths/8ves (`V1–V2`, `V2–V3`), inner voice crossings, inner suspensions, and `Dark`-lens color bites went completely unseen.

`WRK-108` generalizes counterpoint analysis to **`N` simultaneous voices (`2..6`)** across both single-phrase polyphony (`Self · All Voices`) and multi-instrument Track Roll arrangements.

## 2. Pure-Stdlib Multi-Voice Engine (`core/counterpoint.py`)

### 2.1 Outer vs. Inner Pair Weighting
`analyze_two_voice_counterpoint(..., outer_pair: bool = True)`:
- Default `outer_pair=True` preserves 100% exact existing 2-voice behavior.
- When `outer_pair=False` (an inner pair in a 3+ voice texture):
  - Parallel 5ths (`‖5`), parallel 8ves (`‖8`), voice crossings (`×`), suspensions (`4-3`/`7-6`/`9-8`/`2-3`), and `Dark`-lens bites (`m2`/`TT`/`M7`) are still flagged identically.
  - Direct/hidden 5ths and 8ves (`is_direct_perfect`) are NOT downgraded to `warn` on inner pairs (matching classical 3–4 voice counterpoint practice where direct perfects are restricted primarily between outer voices).

### 2.2 Multi-Voice All-Pairs Analyzer
```python
@dataclass(frozen=True)
class VoicePairReport:
    voice_a_idx: int
    voice_b_idx: int
    voice_a_label: str
    voice_b_label: str
    is_outer: bool
    report: CounterpointReport

@dataclass(frozen=True)
class MultiVoiceCounterpointReport:
    lens: str
    voice_labels: tuple[str, ...]
    pairs: tuple[VoicePairReport, ...]
    contrary_count: int
    oblique_count: int
    similar_count: int
    parallel_count: int
    parallel_fifth_count: int
    parallel_octave_count: int
    crossing_count: int
    suspension_count: int
    bite_count: int
    alert_count: int
    warn_count: int
    independence_pct: float
    summary: str
```

`analyze_multi_voice_counterpoint(voices, *, lens="strict", beats_per_bar=4.0, time_window=None)`:
- Accepts `voices: Sequence[tuple[str, Sequence[Mapping[str, Any]]]]` (up to 6 non-empty voices, ordered highest-to-lowest mean pitch when labels are auto-assigned or preserving caller order while identifying the true highest & lowest voice indices for `is_outer`).
- Analyzes all `N*(N-1)/2` pairs `(i, j)` with `i < j`.
- Computes combined totals and weighted `independence_pct` across all pairs.
- Provides `select_display_slices(pair_key: str = "all")`:
  - `pair_key == "i-j"` returns every slice of that specific pair.
  - `pair_key == "all"` on 2 voices returns every slice of `(0, 1)`.
  - `pair_key == "all"` on `>= 3` voices returns all priority events (`alert`, `warn`, `crossing`, `suspension`, `color` bite) from EVERY pair plus outer-pair motion slices so both inner-voice faults and outer-voice motion stay clearly visible without cluttering the grid.

## 3. CommandBus & Gesso UI (`ui/cmd/variations.py`, `ui/gesso/counterpoint.py`)

- **`counterpoint.analyze <phrase_id> [ref=<phrase_id>|self] [lens=strict|dark] [max_voices=6]`**:
  - When analyzing a polyphonic phrase against `self` (or auto-polyphonic), separates up to `max_voices` layers (`separate_voices`) and runs `analyze_multi_voice_counterpoint`, returning `voice_count`, `pair_count`, `pairs[]`, and `summary`.
- **Piano Roll (`Self · All Voices`):**
  - Uses `separate_voices(..., max_voices=self._cp_split_max_voices)` (default `6`, honoring the `Max 2 | Max 3 | Max 4 | Auto (≤6)` selector in `⇄ CP`) so 3-voice and 4-voice phrases analyze ALL pairs live on every note move/add/delete!
  - Draws subtle voice-color corner badges (`V1` sky, `V2` emerald, `V3` amber, `V4` rose) when `>= 3` voices are active in `Self` mode.
  - Renders 2D collision-avoiding interval connectors & pills prioritized by severity (`alert > warn > suspension > color > good/neutral`) directly between the exact `(pitch_a, pitch_b)` notes of the pair that triggered them.
- **Track Roll (All Visible Staves):**
  - Collects up to 6 visible non-hidden staves and analyzes ALL pairs simultaneously (not just 2 staves), rendering the multi-voice HUD (`3 staves · 3 pairs · ...`) and exact inter-staff connectors.
- **`⇄ CP` Assistant Popover:**
  - Displays multi-voice summary + compact per-pair breakdown (`V1–V2: OK · V1–V3: 1 ‖5! · V2–V3: 1 susp`) + `Pair` selector (`All Pairs` or any individual `Vi–Vj` pair).

## 4. Worked Examples

### POS-01: 3-Voice Phrase With Hidden Inner-Voice Parallel 5th (`V2–V3`)
- Input: 3-voice phrase (`V1` Soprano moving in contrary motion `E5 → D5`, `V2` Alto `G4 → A4`, `V3` Bass `C4 → D4`).
- Old 2-voice (`Upper vs Bass`): `V1` (`E5→D5`) vs `V3` (`C4→D4`) looks clean (`0` parallel 5ths — completely misses the inner `V2–V3` parallel 5th `C4–G4 → D4–A4`!).
- New `analyze_multi_voice_counterpoint` (`3 voices`, `3 pairs`):
  - `V1–V3` (outer): `contrary`, `0 ‖5`.
  - `V2–V3` (inner): catches **`parallel_fifth_count == 1`** (`G4/C4 → A4/D4`)!
  - Total report: `voice_count == 3`, `pair_count == 3`, `parallel_fifth_count == 1`, `alert_count >= 1`.

### POS-02: 4-Voice Chorale & Outer-Only Direct-5th Tolerance
- Input: 4-voice chorale (`V1` Sop, `V2` Alto, `V3` Ten, `V4` Bass) with a direct 5th strictly inside inner pair `V2–V3`.
- Result: `pair_count == 6`, inner pair `V2–V3` has `is_outer == False` and does NOT emit a `direct_perfect` warning, while any genuine `‖5`/`‖8` or crossing in `V2–V3` IS caught.

### NEG-01: Single-Voice or Empty Input
- Input: `< 2` non-empty voices -> returns clean empty `MultiVoiceCounterpointReport` (`pairs=()`, `independence_pct=0.0`, no crash/NaN).
- Invalid `lens` -> fails closed with `ValueError`.
