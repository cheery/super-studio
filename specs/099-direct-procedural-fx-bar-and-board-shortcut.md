# SPEC-099: Direct Live Procedural FX Strip (`ƒ FX`) in Phrase Editor, `↻ Sync` for Stale Derived Phrases & `phrase.arrange` → `ƒ Lab` Board Shortcut

- **Status:** Active (`WRK-113`)
- **Seams:** `ui/cmd/procedural_lab.py`, `ui/gesso/proc_fx_editor.py`, `ui/gesso/audio.py`, `ui/gesso/phrase_score.py`, `ui/gesso/handlers_editors.py`, `ui/gesso/__init__.py`, `ui/gesso_app.py`

## 1. Problem & Goal

`WRK-112` (`SPEC-098`) enabled direct live editing when clicking `phrase.chords` (`♫ Chd`) or `phrase.euclidean` (`◎ Rhy`) nodes in the DAG. However, clicking any other derived procedural phrase (`phrase.arpeggiate`, `phrase.harmonize`, `phrase.apply_rhythm`, `phrase.transpose`, `phrase.humanize`, `phrase.counterpoint`, `phrase.voicing`, `phrase.repeat`, `phrase.scale_time`, `phrase.invert`, `phrase.slice`, `phrase.retrograde`, `phrase.merge`, `phrase.concat`, `phrase.split_voice`, `phrase.arrange`) still opens a passive read-only Piano Roll with:
1. No live parameter controls to tweak `Arp` pattern/rate/octaves/gate, `Harmonize` degree/layer, `Transpose` semitones, `Counterpoint` style/register/lens, `Apply Rhythm` mode/source, etc. while watching the Piano Roll notes update in real time;
2. No visible `↻ Sync` button when an upstream source phrase was edited and the derived phrase is `STALE`;
3. No 1-click `↖ Source` jump back to the upstream source phrase; and
4. No 1-click `ƒ Open Board →` jump to `ƒ Lab` when viewing a `phrase.arrange` Motif Board node.

This spec adds a compact `34 px` Live Procedural FX Strip directly above the Piano Roll / Steps / Sheet card (spanning full content width `cx..cx+cw`), keeping the live Piano Roll visible underneath so musicians immediately see and hear every parameter change in 1 atomic Undo step.

## 2. Architecture & Contracts

### 2.1 Activation Predicate & Geometry Contract
- Helper `_phrase_has_live_fx_bar(phrase: Node | None) -> bool`:
  - Returns `True` iff `phrase is not None`, `phrase.is_derived`, `phrase.origin is not None`, `origin.command.startswith("phrase.")`, and `origin.command not in ("phrase.chords", "phrase.euclidean")`.
- Single-source-of-truth geometry (`ui/gesso/audio.py::_pr_geometry(vw, vh)`):
  - When `_phrase_has_live_fx_bar(self._active_phrase())` is `True`: `pr_y = 162.0` (reserving `y = 122..156`, height `34 px`, between the Composer Toolbar `y = 84..118` and the Piano Roll + Lyrics Dock `y = 162..vh-84`).
  - Otherwise: `pr_y = 124.0` (100% unchanged for raw phrases, thawed phrases, `phrase.chords`, and `phrase.euclidean`).
  - Because Piano Roll grid, Step Sequencer, Sheet Music, Right Dock, Bottom Take Bar, and all pointer/overlay coordinate mappings read `self._pr_rect` from `_pr_geometry()`, zero hit-testing drift can occur.

### 2.2 Universal Strip Elements + Per-Command Live Controls
- **Left anchor:**
  - Command badge pill (`ƒ ARP`, `ƒ HARM`, `ƒ RHYTHM`, `ƒ TRANSP`, `ƒ HUMAN`, `ƒ CP`, `ƒ VOIC`, `ƒ REPEAT`, `ƒ TIME`, `ƒ INV`, `ƒ SLICE`, `ƒ BOARD`, `ƒ PROC`).
  - Clickable **`↖ <Source>`** button (`btn_pfx_goto_src`) when upstream source phrase exists (`inputs["phrase"]`, `inputs["harmony"]`, or `inputs["phrases"][0]`) -> focuses that upstream phrase in Editor (`view.focus <src_id> open_editor=true`).
- **Right anchor:**
  - When `graph.is_stale(phrase.id)` is `True`: prominent amber **`↻ Sync`** (`btn_pfx_recompute`) executing `node.recompute <phrase_id>`.
  - For `phrase.arrange`: prominent emerald **`ƒ Open Board →`** (`btn_pfx_open_board`) setting `self._lab_board_id = phrase.id` and executing `view.lab`.
- **Center live controls** (every change commits immediately via `phrase.edit_derivation <pid> ...`, strictly 1-step Undo + downstream cascade + live audio sync):
  - `phrase.arpeggiate`: `Pattern` (`up|down|updown|downup|random|chord`), `Rate` (`0.25|0.3333|0.5|1|2`), `Oct` (`1|2|3`), `Gate` (`0.5|0.75|0.85|1`), `✦ Seed` (when `random` or on wide width).
  - `phrase.harmonize`: `Degree` (`-8|-6|-3|3|5|6|8`), `Layer` toggle (`+ Src` / `Voice Only`, `include_source`).
  - `phrase.apply_rhythm`: `Rhythm` source dropdown (`rhythm=<pid>`), `Mode` (`chord|arp_up|arp_down|arp_updown|bass|top`), `Oct` (`1|2|3`), `Gate` (`0.5|0.75|0.9|1`).
  - `phrase.transpose`: `−12`, `−1`, live `±N st` readout, `+1`, `+12`.
  - `phrase.humanize`: `Timing` (`0.01|0.02|0.04|0.06|0.08`), `Vel ±` (`0|6|10|16|24`), `✦ Seed`.
  - `phrase.counterpoint`: `Style` (`contrary|lament|halo|suspension`), `Reg` (`auto|above|below`), `Lens` (`strict|dark`), `✦ Seed`.
  - `phrase.voicing`: `Shape` (`keep|close|open|drop2|shell|spread|power`), `Bass` (`-1|0|+1`), `Top` (`-1|0|+1`).
  - `phrase.repeat`: `Times` (`2|3|4|6|8`).
  - `phrase.scale_time`: `Factor` (`0.25|0.5|0.75|1.5|2|4`).
  - `phrase.invert`: `Diatonic` / `Chromatic` toggle (`diatonic`).
  - `phrase.slice`: `Start −/+` and `End −/+` bar steppers.
  - `phrase.arrange`: block count & span summary beside `ƒ Open Board →`.
  - Other derived phrases (`retrograde`, `merge`, `concat`, `split_voice`): command summary + `↖ Source` + `↻ Sync` (when stale).
- `ui/cmd/procedural_lab.py::phrase.edit_derivation`: add `"bass_oct", "top_oct"` to integer-parsed params so `phrase.voicing` live edits work cleanly via CommandBus.

### 2.3 Responsive Width Safety (`1280×720` & `1024×720`)
- All middle controls compute remaining width strictly between the left anchor (`↖ Source`) and right anchor (`↻ Sync` / `ƒ Open Board →`), compacting labels/widths when `cw < 1020 px` and never overlapping adjacent widgets.
- Clicking `☀ Thaw` converts the derived phrase to editable (`_phrase_has_live_fx_bar` becomes `False`), immediately collapsing the FX strip and restoring `pr_y = 124.0`.

## 3. Worked Examples (`POS` / `NEG`)

### `POS-01`: Live `phrase.arpeggiate` Editing + `STALE` `↻ Sync` + 1-Step Undo + `↖ Source`
1. Create raw chord phrase `P_src` (1 bar, Dm triad) and derive `P_arp` via `phrase.arpeggiate P_src pattern=up rate=0.25 octaves=1`.
2. Focus `P_arp` in Editor -> `_phrase_has_live_fx_bar(P_arp)` is `True`, `pr_y == 162.0`, and `pfx_arp_pat` / `pfx_arp_rate` / `pfx_arp_oct` / `pfx_arp_gate` / `btn_pfx_goto_src` render cleanly with zero overlap.
3. Change `pfx_arp_pat` to `"downup"` and `pfx_arp_oct` to `"2"` -> `P_arp` updates in-place (notes immediately expand to 2 octaves in `downup` order), and 1 `Undo` restores the exact previous `downup` / 1-octave state!
4. Edit `P_src` (`note.add`) so `P_arp` becomes `STALE` -> `btn_pfx_recompute` appears on the strip -> clicking `btn_pfx_recompute` recomputes `P_arp` in place and clears `STALE`.
5. Click `btn_pfx_goto_src` -> focuses `P_src`, strip hides, `pr_y == 124.0`.

### `POS-02`: `phrase.transpose`, `phrase.harmonize`, `phrase.voicing` & `phrase.arrange` `ƒ Open Board →`
1. Derive `P_tr` (`phrase.transpose`), click `btn_pfx_tr_inc` (`+1`) & `btn_pfx_tr_oct_up` (`+12`) -> pitches shift live in place in 1-step Undo each.
2. Derive `P_vo` (`phrase.voicing`), change `pfx_voic_shape` to `"open"` and `pfx_voic_bass` to `"-1"` -> voicing updates live.
3. Create `P_bd` (`phrase.arrange`), focus it in Editor -> `btn_pfx_open_board` (`ƒ Open Board →`) renders -> clicking it switches to `view_mode == "lab"` with `_lab_board_id == P_bd`.

### `NEG-01`: Raw, Thawed, `phrase.chords`, and `phrase.euclidean` Never Show the FX Strip
1. On a raw phrase, `phrase.chords`, or `phrase.euclidean`, `_phrase_has_live_fx_bar` is `False`, `pr_y == 124.0`, and no `pfx_*` widgets render.
2. Clicking `☀ Thaw` on `P_arp` immediately hides the FX strip and restores `pr_y == 124.0`.
