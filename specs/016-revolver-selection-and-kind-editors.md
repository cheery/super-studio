# Spec 016: Revolver Selection Model & Kind-Driven Studio Editors (`WRK-019`)

**Status:** Verified (shipped)

> **Status:** Verified (`2026-12-21`).
> **Depends on:** [specs/014-gesso-studio-ui-and-gestate-audio.md](014-gesso-studio-ui-and-gestate-audio.md), [specs/015-command-oriented-canvas-dag-ui.md](015-command-oriented-canvas-dag-ui.md).

---

## 1. Problem & Architecture: The "Revolver" Selection Model

Even after dropping the separate `"5 · Provenance Graph"` tab in `SPEC-015`, the UI still hard-wired `view_mode == "editor"` exclusively to `phrase` nodes and kept scattered ad-hoc selection fields (`selected_phrase_id`, `selected_voice_id`, `selected_realization_id`, `selected_entity_id`).

Replacing scattered selections and fixed "lens tabs" with a **Revolver Selection** model streamlines both interaction and architecture:

1. **Per-Kind Chambers (`selection_by_kind: dict[str, str]`)**:
   - Every node kind (`phrase`, `voice`, `realization`, `track`, `mix_board`, `mix_channel`, `fx_chain`, `decimal`, `text`, `curve`) remembers its own last-selected node ID.
   - Selecting ANY node `n` atomically chambers it (`selection_by_kind[n.kind] = n.id`) and sets the single **Focal Selection** (`focal_node_id = n.id`).
   - Tagged/role parameters (`#project.bpm`, `#project.key`, Render `seed` slot) remain semantically scoped so focusing `#bpm` never clobbers the Render Bar's active `seed` node.
   - Implicit cross-kind context works automatically:
     - **Phrase Editor** renders using the chambered `selection_by_kind["voice"]` + Render `seed`.
     - **Voice Editor** test-renders using the chambered `selection_by_kind["phrase"]` + Render `seed`.
     - **Track Editor** (next phase) renders against the chambered `selection_by_kind["mix_board"]`.
2. **One Focal Selection (`focal_node_id`) Determines Which Editor Is Open**:
   - On **Canvas**, `focal_node_id` is the glowing `★ SELECTED` card; double-clicking **any** card (or clicking **`Editor`** / pressing `Enter`) opens the editor for `focal_node.kind`.
   - Clicking any chamber chip in the **Revolver Bar** (`Phrase` · `Voice` · `Take` · `Track` · `Mixer`) rotates `focal_node_id` to `selection_by_kind[kind]` and opens that kind's editor immediately!
   - Right-clicking any Revolver chamber chip opens the universal `NodeContextMenu` on that chambered node.

---

## 2. Kind-Driven Editors

| Focal Node `kind` | Editor Surface | Key Capabilities |
|---|---|---|
| `phrase` | **Phrase & Lyrics Editor** | GPU Piano Roll (`C2..E6`, smooth scroll, `−`/`+` zoom), Finnish Lyrics `TextArea` + live syllable/IPA guard, Render Bar with Ship-Anchor (`⚡ Guide` / `✦ Render` against chambered `voice`). |
| `voice` | **Voice & Instrument Editor** | Voice dropdown + `+ Voice`, `Role` (`vocal`/`instrument`), `Engine` (`acestep`/`finnish_svs`/`stem_synth`/`guide_synth`), `Model / Instrument` dropdown/input, live `Caption` `TextArea` (updates upstream `caption_node_id` if present), `Reference Audio` path + **Gesso `file_drop` WAV/FLAC drag-and-drop**, and `⚡ Test Guide` / `✦ Test Render` directly against the chambered `phrase`! |
| `realization` | **Take / Realization Editor** | Full provenance recipe readout (`phrase`, `voice`, `bpm`, `key`, `seed`, `engine`, `duration`, `STALE` status), `▶ Play Take` / `■ Stop`, `↻ Recompute` (if stale), 1-click `Focus Phrase` / `Focus Voice`, `× Delete Take`. |
| `decimal` / `text` | **Value & Formula Editor** | Live value/text editor (if mutable) or derivation formula readout (`decimal.transform`, `finnish.detect_key`, etc.), quick `× 0.5` / `× 2` / `+ 10` / `- 10` Derive & Replace buttons (`decimal`), `Thaw Copy` / `↻ Recompute` / `Detach`, plus clickable Upstream/Downstream chips. |
| `track` / `mix_board` / `mix_channel` / `fx_chain` / `curve` | **Node Summary Editor** | Clean provenance + structural children summary & quick actions (foundation for upcoming Timeline & Mixer editors). |

---

## 3. Command Extensions (`ui/commands.py`)

| Command | Behavior |
|---|---|
| `focus <node_id>` | Alias of `view.focus <node_id>`: chambers node under `selection_by_kind[kind]` and sets `focal_node_id`. |
| `focus.kind <kind> [open_editor=true]` | Rotates the Revolver to `selection_by_kind[kind]` (selecting the first node of `<kind>` if empty) and opens its Kind Editor when `open_editor=true`. |
| `voice.create name="<name>" role=vocal\|instrument engine=finnish_svs\|acestep\|stem_synth\|guide_synth [model="..."] [caption="..."]` | Creates a new `voice` node (with private `text` caption node) and chambers/focuses it. |
| `voice.update <voice_id> [role=...] [engine=...] [model=...] [ref="..."]` | Updates editable fields on a `voice` node (auto-persisted + undoable). |
| `voice.set_caption <voice_id> "<text>"` | Updates the voice's upstream `caption_node_id` (if editable) or inline `caption` payload. |

---

## 4. Worked Examples (POS & NEG — Mandatory Headless Verification)

### Example 1 (POS): Revolver Cylinder Rotation Preserves Every Chamber
- Start on Canvas with `phrase_piano` and `voice_piano` chambered.
- Focus `phrase_vocal` (`focus phrase_vocal open_editor=true`) → `focal_node_id == "phrase_vocal"`, `selection_by_kind["phrase"] == "phrase_vocal"`, Phrase Editor opens.
- Rotate revolver to `voice` (`focus.kind voice` or click `Voice` Revolver chip) → `focal_node_id == "voice_piano"`, Voice Editor opens, while `selection_by_kind["phrase"]` remains `"phrase_vocal"`.
- Rotate back to `phrase` (`focus.kind phrase` or click `Phrase` Revolver chip) → returns straight to `phrase_vocal` in Phrase Editor!

### Example 2 (POS): Voice & Instrument Editor + `file_drop` Reference Audio + Test Render Against Chambered Phrase
- Open Voice Editor (`focus voice_vocal open_editor=true`), edit `Caption` `TextArea` → persists to upstream `caption_node_id` in `studio.json`.
- Drop a `.wav` file via `ui.file_drop([str(ref_wav)], ...)` → `voice.update` records `reference_audio_path` cleanly on `voice_vocal`!
- Click `⚡ Test Guide` inside Voice Editor → renders `voice_vocal` against the chambered `phrase` (`phrase_vocal`) and produces a valid `Realization` node, capturing `voice_editor.png`.

### Example 3 (POS): Decimal / Realization Focal Editors & Double-Click Any Canvas Card
- Focus `#bpm` (`focus bpm open_editor=true`) → opens **Value & Formula Editor** (`value_editor.png`), click `× 0.5 (Derive & Replace)` → `#project.bpm` becomes derived `60` BPM and focal node follows the replacement!
- Focus a `Realization` node (`focus <real_id> open_editor=true`) → opens **Take Editor** showing provenance & `▶ Play Take`!

### Example 4 (NEG): `focus.kind` on Empty Kind & Deleting Focal Node
- Executing `focus.kind curve` when zero `curve` nodes exist returns `CommandResult(ok=False)` cleanly without crashing or corrupting current focus.
- Deleting the currently focal `voice` node cleanly rotates `selection_by_kind["voice"]` to another remaining voice (or clears the chamber and returns to Canvas if none remain).

---

## 5. Blind Spots

- **Full Track Timeline & Mixer/FX Rack editors**: `track` / `mix_board` / `fx_chain` currently render clean Revolver summary/action editors; full GPU multi-lane timeline dragging and channel-strip faders/FX rack will plug directly into the exact same Revolver editor dispatch in the next card.
