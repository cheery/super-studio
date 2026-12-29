# SPEC-047 — Zero-Dependency Standard MIDI (`.mid`), MusicXML & Vector PDF Interchange (`WRK-055`)

- **Status:** Verified (shipped)
- **Work Card:** `WRK-055`
- **Owner Seams:** `core/interchange.py`, `core/__init__.py`, `ui/commands.py`, `ui/gesso/handlers_mix.py`, `ui/gesso/projects_modal.py`, `ui/gesso_app.py`

## 1. Problem & Goal

Collaborating with other musicians, printing clean sheet music from `score` Partituuri or `phrase` nodes, or bringing existing `.mid` sketches (e.g., from Reaper or other DAWs) into Super Studio requires standard interchange formats — with **zero new external dependencies** (`G06-core-boundary` pure stdlib in `core/`) and **zero toolbar clutter** in daily composing.

## 2. Contracts & Invariants

### 2.1 Pure Stdlib Interchange Module (`core/interchange.py`, `G06` clean)
- **Zero external imports** (stdlib `dataclasses`, `decimal`, `math`, `pathlib`, `re`, `struct`, `typing`, `xml.etree.ElementTree` + `core.notation` / `core.kinds` only).
- **Standard MIDI File (`.mid`, SMF Format 0 & Format 1):**
  - `parse_midi_bytes(data: bytes) -> MidiDocument` & `read_midi_file(path) -> MidiDocument`:
    - Validates `MThd` header (`format` 0/1/2, positive tick `division`), rejects malformed headers or SMPTE negative division cleanly (`ValueError`).
    - Decodes VLQ deltas, running status, Note On/Off (`0x8n`/`0x9n`), Tempo (`0xFF 0x51`), Time Signature (`0xFF 0x58`), Key Signature (`0xFF 0x59`), Track Name (`0xFF 0x03`), and Lyrics (`0xFF 0x05`).
    - Splits Format 0 multi-channel files by MIDI channel when >1 channel has notes; attaches `0xFF 0x05` lyrics syllables to matching note onsets.
  - `write_midi_bytes(tracks, *, bpm=120.0, time_sig="4/4", tpqn=480) -> bytes` & `write_midi_file(...)`:
    - Writes standards-compliant SMF Format 1 with Tempo/TimeSig meta events, Track Name, Note On/Off, Lyrics meta events, and `End of Track`.
    - Round-trip invariant: `parse_midi_bytes(write_midi_bytes(tracks))` preserves every note's pitch, velocity, `start_beat` (`±0.005`), `dur_beats` (`±0.005`), and syllable!
- **MusicXML 4.0 Partwise (`.musicxml`):**
  - `export_musicxml(staves, *, title="", bpm=120.0, key="C major", time_sig="4/4") -> str`:
    - Uses `core/notation.py::engrave_phrase()` per staff (`divisions=240`, exact integer durations for 16ths, triplets, and quintuplets).
    - Emits valid XML parseable by `xml.etree.ElementTree.fromstring()` with `<score-partwise version="4.0">`, `<work-title>`, `<part-list>`, `<key><fifths>`, `<time>`, `<clef>`, `<sound tempo>`, `<note>` (`<chord/>`, `<pitch>`, `<duration>`, `<type>`, `<dot/>`, `<tie>`, `<accidental>`, `<lyric>`), and `<rest/>`.
- **Vector Sheet Music PDF (`.pdf`, PDF 1.4, A4 `595×842 pt`):**
  - `export_sheet_pdf(staves, *, title="", bpm=120.0, key="C major", time_sig="4/4") -> bytes`:
    - Pure stdlib PDF 1.4 document (`%PDF-1.4`, valid `xref` offsets, `trailer`, `%%EOF`) using built-in Type1 `Helvetica`/`Helvetica-Bold` fonts and vector path commands (`m/l/c/f/S`).
    - Auto-paginates 4 measures per system across A4 portrait pages with title/key/BPM/meter header, 5-line staves, barlines, vector clefs, key/time signatures, tilted oval/hollow/whole/`x` noteheads, ledger lines, stems, beams, accidentals, ties, tuplet brackets, rests, and lyrics syllables.

### 2.2 Unobtrusive Surfaces (`CommandBus`, Drag-and-Drop, Context Menus & Export Modal)
- **CommandBus Verbs (`ui/commands.py`):**
  - `import.midi <path> [create_track=auto|true|false] [create_score=false|true] [set_bpm=auto|true|false]`
    - Creates canonical `phrase` node(s) in the DAG with 1-step Undo support; applies `#project.bpm` automatically when the MIDI carries an explicit `0xFF 0x51` tempo meta event (unless `set_bpm=false`) and creates a Track `master · bpm` step Tempo Map when the MIDI contains multiple tempo changes. Focuses the imported `track`, `score`, or `phrase`.
  - `export.midi <node_id> [path=<out.mid>]` — supports `phrase`, `score`, and `track` nodes.
  - `export.musicxml <node_id> [path=<out.musicxml>]` — supports `phrase` and `score` nodes.
  - `export.pdf <node_id> [path=<out.pdf>]` — supports `phrase` and `score` nodes.
- **Drag-and-Drop (`ui/gesso/handlers_mix.py::_on_file_drop`):**
  - Dropping a `.mid` or `.midi` file anywhere onto the window invokes `import.midi <path>` cleanly.
- **Right-Click Context Menu (`ui/gesso_app.py::_build_context_menu_items`):**
  - `phrase` & `score`: `⬇ Export MIDI (.mid)`, `⬇ Export MusicXML`, `⬇ Export Sheet PDF`.
  - `track`: `⬇ Export MIDI (.mid)`.
- **Export Modal (`ui/gesso/projects_modal.py`):**
  - Slim notation/MIDI quick-export row (`⬇ MIDI (.mid)`, `⬇ MusicXML`, `⬇ Sheet PDF`) below the 2×2 audio export cards.

## 3. Worked Examples (`POS` / `NEG`)

### POS-01: Multi-Track SMF `.mid` Round-Trip With Lyrics & Tempo
- Export a 2-staff `score` (melody with Finnish syllables + bass) via `export.midi`, re-import via `import.midi`, and verify both tracks round-trip with identical note counts, pitches, timings (`<= 0.01` beat), velocities, and lyrics syllables, plus an auto-created `score` node.

### POS-02: MusicXML 4.0 Export Validates Structure, Key Fifths, Chords & Lyrics
- Exporting a `score` (or `phrase`) in `Ab major` (`fifths = -4`) via `export.musicxml` produces well-formed XML with `<fifths>-4</fifths>`, `<beats>4</beats>`, `<chord/>` on simultaneous notes, and `<lyric><text>` on syllables.

### POS-03: Vector PDF Export Produces Valid Multi-Staff A4 PDF
- Exporting a multi-stave `score` via `export.pdf` produces valid PDF 1.4 bytes (`%PDF-1.4` .. `%%EOF`, non-empty content stream, valid `xref`) that renders cleanly via `pdftoppm` when available.

### POS-04: Drag-and-Drop `.mid` & Right-Click Context Menu Export in Headless Gesso
- Sending a `file_drop` event with a `.mid` file imports canonical `phrase` node(s) and focuses them; right-clicking a `score` or `phrase` exposes `Export MIDI`, `Export MusicXML`, and `Export Sheet PDF`.

### NEG-01: Corrupt MIDI Header, Missing File, or Unsupported Node Kind Fails Closed
- Passing random non-MIDI bytes to `parse_midi_bytes` or `import.midi` raises `ValueError` without mutating the DAG; running `export.musicxml voice_piano` or `export.pdf track_song` returns `ok=False` with a clear error message.
