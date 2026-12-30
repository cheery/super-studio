# SPEC-105: Non-ABA Song Form Blueprints (`⊞ Form`), Live Form Detector & Guide 20

- **Work item:** `WRK-120`
- **Status:** Active
- **Layer seam:** `core/song_forms.py` (`G06` pure stdlib), `ui/cmd/track_mixer.py` (`track.apply_form`, `track.analyze_form`), `ui/gesso/song_form_modal.py` (`GessoSongFormMixin`), `tools/studio_info.py`, `docs/learning/20-kappaleen-muotorakenteet-aba-n-ulkopuolella.md`

## Problem & Goal

Without macro-level structural scaffolding, blank multi-lane timelines naturally gravitate toward `ABA` / `ABAB` pop/ternary loops. Super Studio's Provenance DAG already tracks phrase derivation roots, per-bar active voice density, and harmonic pitch-class distributions — enabling both:
1. **Non-ABA Blueprint Scaffolds (`⊞ Form` / `track.apply_form`)** that drop color-coded Track Markers with texture/energy cues and total bar length cleanly onto any editable Track in 1 atomic Undo step (zero clip loss).
2. **Live Form Recognition (`analyze_track_form` / `track.analyze_form`)** that reads the active Track's clips, phrase lineage, voice density arc, and harmony windows to report the emerging section sequence (`A – B – A`, `A → B → C → D`, `I → II → III → IV → Ash`, etc.) and gently flags when a track is becoming a familiar `ABA`/`ABAB` pattern with concrete structural twist suggestions.

## Contract

1. **9 Non-ABA Blueprints (`core/song_forms.py::SONG_FORM_BLUEPRINTS`):**
   - `through_composed` (*Matka / Through-Composed*, `A → B → C → D`)
   - `variations` (*Teema & muunnelmat*, `A → A¹ → A² → A³ → A⁴`)
   - `arch` (*Kaari / Bartók Arch*, `A – B – C – B' – A'`)
   - `crescendo` (*Bolero / Post-Rock Kasvu*, `I → II → III → IV → Huippu → Tuhka`)
   - `reverse_strip` (*Käänteinen riisuminen*, `Huippu → Purku → Varjo → Yksi ääni`)
   - `sonata_collision` (*Sonaatti / Kaksi maailmaa*, `A → B → A×B Törmäys → Kooda`)
   - `passacaglia` (*Passacaglia / Ostinato*, `Pohja + I → II → III → IV → Kaiku`)
   - `rondo` (*Rondo*, `A – B – A – C – A – D`)
   - `collage_suite` (*Kollaasi / Sviitti*, `Huone 1 | 2 | 3 | 1' | Loppu`)
   - Scale presets: `short` (`0.5×`, ~16–24 bars), `medium` (`1.0×`, ~32–48 bars), `epic` (`1.5×`, ~48–72 bars); all marker colors from the standard Track Marker hex palette.
2. **Live Form Detector (`core/song_forms.py::analyze_track_form(graph, track_node)`):**
   - Segments the occupied track span by existing Track Markers (when `>= 3` markers span the clips) or adaptive `4`-bar / `8`-bar windows (auto-sizing to `3..8` macro sections).
   - For each window computes:
     - Active provenance root phrase set (`root_phrase_id` walking `origin.inputs["phrase"]` up the DAG so derived variations share lineage with their source!),
     - 12-bin pitch-class energy vector (normalized cosine similarity),
     - Active lane/channel count (`density`) and persistent ostinato lane detection.
   - Assigns section letters (`A`, `A'`, `B`, `C`, ...) and classifies into one of:
     - `aba` (`familiar`), `abab` (`familiar`), `single_loop` (`familiar`), `through_composed` (`fresh`), `arch` (`fresh`), `variations` (`fresh`), `crescendo` (`fresh`), `reverse_strip` (`fresh`), `sonata_collision` (`fresh`), `passacaglia` (`fresh`), `rondo` (`fresh`), `collage_suite` (`fresh`), `sketch` (`sketch`, `< 2` sections).
   - Always returns a deterministic `TrackFormReport` dataclass (`sequence`, `form_id`, `form_label`, `familiarity`, `sections`, `density_arc`, `nudge`, `summary`).
3. **CommandBus (`ui/cmd/track_mixer.py`):**
   - `track.apply_form <track_id> <form_id|random> [scale=short|medium|epic] [replace=true|false] [seed=<int>]` — atomic 1-step Undo, preserves all existing clips & automations, fails closed on derived tracks or unknown `form_id`.
   - `track.analyze_form <track_id>` — read-only, returns `report.to_dict()`.
4. **Gesso Track UI (`ui/gesso/song_form_modal.py`):**
   - Compact **`⊞ Form`** button (`btn_tr_song_form`) in Track Card Header (never overlaps `+ Phrase`, `✂`, `Mic`, meter, or zoom at `1280×720` or `1024×720`).
   - `layer=10` modal displaying live `TrackFormReport` card (familiarity badge + section letters + density arc + nudge), `Short | Medium | Epic` scale selector, `✦ Rnd` button, and 3×3 visual blueprint grid with 1-click Apply.

## Worked Examples

- **POS-01 (Apply non-ABA blueprint + 1-step Undo):** `track.apply_form track_song arch scale=medium` places 5 color-coded Track Markers (`A: ...`, `B: ...`, `C: ...`, `B': ...`, `A': ...`), expands `length_bars` to cover them, leaves existing clips untouched, and 1 `undo` restores exact previous markers & length.
- **POS-02 (Detect familiar ABA & nudge):** A track with clips `[Phrase_A @ B1..4, Phrase_B @ B5..8, Phrase_A @ B9..12]` classifies as `form_id="aba"`, `sequence="A – B – A"`, `familiarity="familiar"`, with a concrete non-ABA twist nudge.
- **POS-03 (Detect fresh Through-Composed, Crescendo, Arch, Variations):**
  - Distinct `[A, B, C, D]` -> `through_composed` (`fresh`)
  - Rising density `[1, 2, 3, 5, 1]` -> `crescendo` (`fresh`)
  - Mirror `[A, B, C, B, A]` -> `arch` (`fresh`)
  - Derived variations `[A, transpose(A), invert(A), arp(A)]` -> `variations` (`fresh`)
- **NEG-01 (Fail-closed):** `track.apply_form track_song nonexistent_form` or calling on a derived immutable track returns `ok=False` with zero graph mutation.
