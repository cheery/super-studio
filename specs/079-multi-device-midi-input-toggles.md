# SPEC-079: Multi-Device ALSA MIDI Input & Per-Device Toggle List (`WRK-081`)

## 1. Goal

Allow simultaneous live MIDI input from multiple controllers (e.g. a Korg keyboard for notes/sustain/pitch bend + a separate MIDI knob controller for CC-Learn & automation), with an interactive per-device ON/OFF toggle checklist directly inside the **`▦ MIDI`** modal.

## 2. Backend Contract (`engine/midi_input.py`)

- **`AlsaSeqMidiBackend` & `MockMidiBackend`:**
  - Track `self._connected_ports: set[tuple[int, int]]`.
  - `connect_port(client_id, port_num)`: subscribes `(client_id, port_num)` onto Super Studio's single ALSA `MIDI In` port without disconnecting existing subscriptions (idempotent).
  - `disconnect_port(client_id, port_num)`: unsubscribes only `(client_id, port_num)`.
  - `connect(client_id, port_num)`: backward-compatible single-port replace (`disconnect()` + `connect_port()`).
  - `disconnect()`: unsubscribes all ports.
- **`LiveMidiController`:**
  - `connected_ports -> tuple[MidiPortInfo, ...]` (all active ports in connection order).
  - `connected_port -> MidiPortInfo | None` (backward-compatible first active port or `None`).
  - `is_port_connected(port_id: str) -> bool`.
  - `connect(port_spec="auto", *, mode="replace") -> MidiPortInfo | None`:
    - `off`/`none`/`disconnect`/`""`: disconnects all ports.
    - `all`: connects all non-`Midi Through` ports (or all ports if only `Midi Through` exists).
    - Comma-separated list (`"20:0,24:0"`): validates every port fail-closed before connecting all of them.
    - Single port with `mode`:
      - `"replace"` (default): disconnects others, connects target.
      - `"add"`: keeps existing ports, adds target.
      - `"remove"`: disconnects only target.
      - `"toggle"`: removes target if already connected, else adds target while keeping others.
  - Maintains a single poll thread whenever `len(connected_ports) >= 1` and stops cleanly at `0`.

## 3. CommandBus Contract (`ui/cmd/live_io.py`)

- **`midi.connect <port_id|name|all|auto|off|p1,p2> [mode=replace|add|remove|toggle]`**
  - Fail-closed `ValueError` on invalid `mode`; fail-closed `RuntimeError` on unknown port ID/name.
  - Returns `{"connected": bool, "port_id": str, "name": str, "ports": [{"port_id", "name"}...], "count": int}`.

## 4. Gesso UI Contract (`ui/gesso/midi_mic.py`, `layer=10`, `<= 2000 L`)

- Inside `_render_midi_modal`:
  - **MIDI Devices** section (`layer=10`):
    - Header: `MIDI Devices (N active)` + `All` (`btn_midi_all`) + `Off` (`btn_midi_off`) + `↻ Scan` (`btn_midi_rescan`) + `▲`/`▼` (`btn_midi_port_prev`/`btn_midi_port_next` when `> 3` ports).
    - Per-device rows (up to 3 visible): `● ON` / `○ OFF` toggle button (`btn_midi_port_0..2`, `layer=10`) + device name & port ID. Clicking toggles that single device ON/OFF without disconnecting any other device.
  - Bottom monitor bar displays all connected devices (`● 2 MIDI: Korg + Knobs`).

## 5. Worked Examples (`POS` / `NEG`)

- **POS-01 (Simultaneous Korg Keyboard + MIDI Knob Bank):** Given mock ports `mock:0` (`Korg microKEY`) and `mock:1` (`MIDI Knobs`), toggling `mock:0` ON and then `mock:1` ON connects both simultaneously (`len(connected_ports) == 2`). Toggling `mock:0` OFF leaves `mock:1` connected (`[mock:1]`).
- **POS-02 (`midi.connect all` Skips `Midi Through`):** Given `14:0 Midi Through`, `20:0 Korg microKEY`, and `24:0 MIDI Knobs`, `midi.connect all` connects `20:0` and `24:0` while leaving `14:0 Midi Through` disconnected.
- **POS-03 (Headless UI Toggle List & `layer=10`):** Clicking `btn_midi_port_0` and `btn_midi_port_1` in `▦ MIDI` toggles both devices to `● ON`, updates header to `MIDI Devices (2 active)`, and keeps all widgets strictly at `layer=10`.
- **NEG-01 (Unknown Port / Bad Mode Fails Closed):** `midi.connect mock:0 mode=bogus` raises `ValueError`; `midi.connect mock:0,nonexistent:99` fails closed without disconnecting already-connected ports.
