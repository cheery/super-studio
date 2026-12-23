# SPEC-049: Live MIDI Controller Input & Recording (`WRK-029`)

- **Status:** Verified (shipped 2026-12-23)
- **Card:** `WRK-029`
- **Shared seam:** `engine/midi_input.py` ↔ `engine/native/studio_audio_slots.c` / `engine/live_audio.py` ↔ `ui/cmd/live_io.py` ↔ `ui/gesso/midi_mic.py`

## Problem

Entering expressive melodies, chords, and drum grooves solely by mouse click in the Piano Roll is slower than playing a physical MIDI keyboard or pad controller. Super Studio needs a zero-new-dependency Linux ALSA Sequencer MIDI input backend that:
1. Auto-discovers connected hardware & virtual ALSA MIDI ports via `libasound.so.2` (`ctypes`, zero third-party pip packages).
2. Auditions every pressed key immediately (`< 10 ms`) through the zero-GIL C `AuditionSynthSlot` with real Note-On sustain and Note-Off release.
3. Records polyphonic MIDI performances (including CC 64 sustain pedal and optional beat quantization) into canonical `phrase` nodes with single-step atomic Undo/Redo.

## Contract

### 1. Sustained Note-On / Note-Off in C Audio Engine (`engine/native/studio_audio_slots.c` & `engine/live_audio.py`)
- Reuse existing `studio_audition_cmd` ABI with zero struct layout change:
  - `dur_sec > 0.0f`: existing fixed-duration one-shot audition (100% backwards-compatible).
  - `dur_sec < 0.0f`: sustained Note-On (held with 15 s safety cap until matching Note-Off).
  - `dur_sec == 0.0f`: Note-Off releasing any active free-running voice whose `freq_hz` matches within `0.5 Hz` (80 ms click-free release ramp).
- `LiveAudioEngine.audition_note_on(pitch, velocity=0.85)` and `LiveAudioEngine.audition_note_off(pitch)`.

### 2. Zero-Dependency ALSA MIDI Listener & Recorder (`engine/midi_input.py`)
- `MidiPortInfo(port_id, client_id, port_num, name)` and `MidiEvent(kind, pitch, velocity, channel, cc, value, timestamp_sec)`.
- `AlsaSeqMidiBackend`: uses `ctypes.CDLL("libasound.so.2")` (`snd_seq_open`, `snd_seq_query_next_client/port`, `snd_seq_create_simple_port`, `snd_seq_connect_from`, `snd_seq_poll_descriptors`, `snd_seq_event_input`) with exact verified Linux ABI offsets; fails gracefully to empty port list on non-ALSA environments.
- `MidiRecordingSession`:
  - Tracks active pressed notes (`pitch -> (start_beat, velocity)`), treats `note_on(vel=0)` as `note_off`, and honors **CC 64 Sustain Pedal** (`value >= 64` defers releases until pedal lifts `< 64`).
  - Optional quantization (`quantize_beats: float | None`): snaps `start_beat` to grid and preserves readable durations (`>= max(0.0625, quantize_beats or 0.125)`).
  - `finish(end_beat, existing_notes, mode="overdub"|"replace")` returns canonical sorted `phrase` note dicts plus updated `length_bars` (auto-expanding bar length cleanly if notes extend past the phrase end).
- `LiveMidiController`: manages background reader thread (50 ms poll timeout for fast `< 60 ms` shutdown), `list_ports()`, `connect(port_id)`, `disconnect()`, and deterministic `inject_event(MidiEvent)` for offline testing.

### 3. CommandBus Verbs (`ui/cmd/live_io.py`)
- `midi.ports` — list discovered ALSA MIDI input ports.
- `midi.connect <port_id|auto|off>` — connect/disconnect live MIDI input.
- `midi.rec_start [phrase=<id>] [quantize=off|snap|<beats>] [mode=overdub|replace]` — arm & begin live MIDI capture on an editable `phrase` (auto-starting transport playback if stopped).
- `midi.rec_stop` — stop recording and commit captured notes into the canonical `phrase` in **1 atomic Undo step**.
- `midi.note_on <pitch> [vel=100]` / `midi.note_off <pitch>` — deterministic MIDI event injection (auditions immediately and feeds active recording session).

### 4. Unobtrusive Phrase Editor UI (`ui/gesso/midi_mic.py`)
- Compact `▦ MIDI` pill on the right side of the Phrase Editor Take Bar (glowing emerald when connected, crimson `● MIDI` while recording; zero Topbar bloat, zero tofu emoji).
- Clicking `▦ MIDI` toggles a clean floating Live MIDI Strip popover above the Take Bar with Port picker, `↻` rescan, Quantize selector (`Raw`, `Snap`, `1/16`, `1/8`, `1/4`), Mode (`Overdub` / `Replace`), `● Rec MIDI` / `■ Stop`, and live held-notes readout (`C4 E4 G4`).

## Worked Examples

### POS-01: Polyphonic Chord + Sustain Pedal Recording with Snap Quantization & Atomic Undo
- **Input:** `midi.rec_start quantize=0.25 mode=overdub`; inject C-major triad (`60, 64, 67`) near beat `0.03` with CC 64 down (`127`), release keys at beat `0.50`, release CC 64 (`0`) at beat `1.98`, then `midi.rec_stop`.
- **Expected:** All 3 notes commit into the canonical `phrase` at `start_beat=0.0`, `dur_beats=2.0` in **1 single Undo step**; `history.undo` removes all 3 notes cleanly and `history.redo` restores them.

### POS-02: Sustained C Audio Engine Note-On / Note-Off
- **Input:** Call `eng.audition_note_on(69, velocity=0.85)`, render `0.35 s` (`fill`), verify active RMS `> 0.02`; call `eng.audition_note_off(69)`, render `0.25 s`, verify smooth release to near silence (`RMS < 1e-3`).

### POS-03: Replace Mode & Auto Bar Expansion
- **Input:** Record notes extending to beat `18.5` on a 4-bar (`16`-beat) phrase with `mode=replace`.
- **Expected:** Prior notes replaced, `length_bars` automatically expanded to `>= 5.0` (or `6.0`), zero notes truncated.

### NEG-01: Derived Phrase Guard & Disconnected Port Safety
- **Input:** `midi.rec_start` targeting a derived immutable `phrase`, or `midi.connect nonexistent:99`.
- **Expected:** Fails closed with clear actionable error (`Thaw` or pick an editable phrase; unknown MIDI port); zero graph corruption.

### NEG-02: Empty Recording Commit
- **Input:** `midi.rec_start` followed immediately by `midi.rec_stop` with zero notes played.
- **Expected:** Clean no-op (zero spurious Undo step pushed, existing phrase notes untouched).
