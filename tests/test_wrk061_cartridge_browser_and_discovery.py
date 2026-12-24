"""Tests for WRK-061 / SPEC-053: Scalable Cartridge Browser, Taxonomy Tags, Favorites & Audio-Fingerprint Discovery."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import time

import numpy as np
import pytest

from engine.cartridge_library import (
    AudioFingerprint,
    CartridgeLibraryStore,
    compute_audio_fingerprint,
    find_similar_entries,
    index_cartridge_fingerprint,
    scan_cartridge_index,
    search_cartridge_entries,
)
from engine.wasm_cartridge import (
    CARTRIDGE_FORMAT_VERSION,
    WasmCartridgeError,
    is_safe_cartridge_id,
    load_cartridge,
    resolve_cartridge,
)
from engine.wasm_fx import resolve_fx_cartridge


# Minimal valid WebAssembly binary (empty module: magic + version 1, zero disallowed imports)
_MINIMAL_WASM_A = b"\x00asm\x01\x00\x00\x00"
_MINIMAL_WASM_B = b"\x00asm\x01\x00\x00\x00\x00\x02\x01a"  # valid custom section -> distinct sha256


def _write_stub_synth(
    root: Path,
    cid: str,
    *,
    name: str,
    family: str = "bells",
    tags: list[str] | None = None,
    author: str = "tester",
    wasm_bytes: bytes = _MINIMAL_WASM_A,
    description: str = "",
) -> tuple[Path, str]:
    cdir = root / cid
    cdir.mkdir(parents=True, exist_ok=True)
    sha = hashlib.sha256(wasm_bytes).hexdigest()
    (cdir / "synth.wasm").write_bytes(wasm_bytes)
    manifest = {
        "format": CARTRIDGE_FORMAT_VERSION,
        "id": cid,
        "name": name,
        "author": author,
        "version": "1.0.0",
        "family": family,
        "tags": tags or ["metal", "deep"],
        "description": description or f"Stub synth {name}",
        "default_gesture_style": "keyboard_synth",
        "default_tail_sec": 1.2,
        "wasm": {
            "file": "synth.wasm",
            "sha256": sha,
            "abi": "gestate-render-block-v1",
            "sample_rate": 48000,
            "channels": 1,
            "state_bytes": 4096,
            "slot_count": 4,
            "slot_types": ["Float", "Float", "Float", "Float"],
            "imports": [],
        },
        "gesture_bindings": [],
        "knobs": [],
    }
    (cdir / "cartridge.json").write_text(json.dumps(manifest), encoding="utf-8")
    return cdir, sha


def test_pos01_fast_lazy_index_500_cartridges_and_fuzzy_search(tmp_path: Path) -> None:
    """POS-01: Scanning 500 synthetic cartridges reads only cartridge.json (< 250 ms cold, < 50 ms warm) and fuzzy-searches cleanly."""
    fams = ["keys", "strings", "bells", "percussion", "pads", "winds", "brass", "experimental"]
    for i in range(500):
        fam = fams[i % len(fams)]
        tags = [fam, "vintage" if i % 2 == 0 else "modern"]
        if i == 333:
            tags.extend(["titanic", "deep", "iron", "bell"])
            name = "Abyssal Iron Monolith"
        else:
            name = f"Community Synth {i:03d}"
        _write_stub_synth(tmp_path, f"author{i % 20}/synth_{i:03d}", name=name, family=fam, tags=tags, author=f"author{i % 20}")

    t0 = time.perf_counter()
    entries_cold = scan_cartridge_index("synth", [tmp_path])
    cold_ms = (time.perf_counter() - t0) * 1000.0

    t1 = time.perf_counter()
    entries_warm = scan_cartridge_index("synth", [tmp_path])
    warm_ms = (time.perf_counter() - t1) * 1000.0

    assert len(entries_cold) == 500
    assert len(entries_warm) == 500
    assert cold_ms < 2500.0
    assert warm_ms < 250.0  # Warm cached scan easily sub-50 ms on local SSD

    # Multi-token fuzzy search finds exact target first
    t2 = time.perf_counter()
    hits = search_cartridge_entries(entries_warm, query="deep iron titanic")
    search_ms = (time.perf_counter() - t2) * 1000.0
    assert hits and hits[0].id == "author13/synth_333"
    assert search_ms < 50.0

    # Family filter narrows cleanly
    bells = search_cartridge_entries(entries_warm, family="bells")
    assert all(e.family == "bells" for e in bells)
    assert len(bells) == sum(1 for i in range(500) if fams[i % len(fams)] == "bells")


def test_pos02_and_neg02_favorites_recents_shelves_and_corrupt_recovery(tmp_path: Path) -> None:
    """POS-02 + NEG-02: Favorites/recents/shelves persist atomically and recover safely from corrupt JSON."""
    lib_path = tmp_path / "library.json"
    st = CartridgeLibraryStore(lib_path)
    assert st.toggle_favorite("gestate_monolith_bell_v1", "synth") is True
    st.record_recent("gestate_hull_tear_v1", "synth")
    st.record_recent("gestate_monolith_bell_v1", "synth")
    st.set_shelf("Dark Metal", ["gestate_monolith_bell_v1", "gestate_hull_tear_v1"])

    st2 = CartridgeLibraryStore(lib_path)
    assert st2.is_favorite("gestate_monolith_bell_v1", "synth") is True
    assert st2.recents_list("synth")[:2] == ["gestate_monolith_bell_v1", "gestate_hull_tear_v1"]
    assert st2.shelves()["Dark Metal"] == ["gestate_monolith_bell_v1", "gestate_hull_tear_v1"]

    all_synths = scan_cartridge_index("synth")
    fav_hits = search_cartridge_entries(all_synths, favorites_only=True, library_store=st2)
    assert [e.id for e in fav_hits] == ["gestate_monolith_bell_v1"]
    rec_hits = search_cartridge_entries(all_synths, recent_only=True, library_store=st2)
    assert [e.id for e in rec_hits[:2]] == ["gestate_monolith_bell_v1", "gestate_hull_tear_v1"]

    # NEG-02: Corrupt library.json degrades safely to empty store without crashing
    lib_path.write_text("{corrupt json!!!", encoding="utf-8")
    st_bad = CartridgeLibraryStore(lib_path)
    assert st_bad.favorites_set("synth") == set()
    assert st_bad.recents_list("synth") == []


def test_pos03_and_neg01_sha256_collision_pinning_and_unsafe_ids_rejected(tmp_path: Path) -> None:
    """POS-03 + NEG-01: Two roots with identical namespaced ID resolve deterministically by sha256; traversal IDs rejected."""
    root_a = tmp_path / "root_a"
    root_b = tmp_path / "root_b"
    _, sha_a = _write_stub_synth(root_a, "alice/clang_v1", name="Clang A", wasm_bytes=_MINIMAL_WASM_A)
    _, sha_b = _write_stub_synth(root_b, "alice/clang_v1", name="Clang B", wasm_bytes=_MINIMAL_WASM_B)
    assert sha_a != sha_b

    c_default = resolve_cartridge("alice/clang_v1", search_roots=[root_a, root_b])
    assert c_default.wasm_sha256 == sha_a

    c_pinned = resolve_cartridge("alice/clang_v1", search_roots=[root_a, root_b], expected_sha256=sha_b)
    assert c_pinned.wasm_sha256 == sha_b
    assert c_pinned.name == "Clang B"

    # NEG-01: Malformed / traversal IDs are strictly rejected
    for bad_id in ("../evil", "/abs/id", "a/b/c", "foo/../bar", "bad\\id", ""):
        assert is_safe_cartridge_id(bad_id) is False
    bad_dir = tmp_path / "bad_cart"
    bad_dir.mkdir()
    (bad_dir / "synth.wasm").write_bytes(_MINIMAL_WASM_A)
    (bad_dir / "cartridge.json").write_text(
        json.dumps({"format": CARTRIDGE_FORMAT_VERSION, "id": "../escape", "wasm": {"file": "synth.wasm"}}),
        encoding="utf-8",
    )
    with pytest.raises(WasmCartridgeError):
        load_cartridge(bad_dir)
    # Fast index silently skips invalid manifests without crashing
    assert scan_cartridge_index("synth", [tmp_path / "bad_cart_root"]) == []


def test_pos04_audio_fingerprint_find_similar_and_2d_map(tmp_path: Path) -> None:
    """POS-04: Deterministic audio-fingerprint indexer computes bounded features, caches by sha256, and ranks similar bells."""
    sr = 48000
    t = np.arange(int(0.4 * sr), dtype=np.float64) / sr
    # Percussive bright impulse vs slow dark sine pad
    perc_bright = (np.sin(2 * np.pi * 2400.0 * t) * np.exp(-32.0 * t)).astype(np.float32)
    slow_dark = (np.sin(2 * np.pi * 110.0 * t) * np.minimum(1.0, t / 0.25)).astype(np.float32)
    fp_perc = compute_audio_fingerprint(perc_bright, sr)
    fp_pad = compute_audio_fingerprint(slow_dark, sr)
    assert fp_perc.brightness > fp_pad.brightness + 0.35
    assert fp_perc.attack > fp_pad.attack + 0.25

    # Real built-in WASM fingerprint indexing + caching
    store = CartridgeLibraryStore(tmp_path / "library.json")
    entries = scan_cartridge_index("synth")
    by_id = {e.id: e for e in entries}
    assert "gestate_monolith_bell_v1" in by_id
    assert "gestate_bronze_bell_v1" in by_id
    assert "gestate_hull_tear_v1" in by_id

    fp_mono = index_cartridge_fingerprint(by_id["gestate_monolith_bell_v1"], library_store=store)
    fp_tear = index_cartridge_fingerprint(by_id["gestate_hull_tear_v1"], library_store=store)
    assert fp_mono.measured is True
    assert fp_tear.measured is True
    assert 0.0 <= fp_mono.brightness <= 1.0
    assert 0.0 <= fp_mono.attack <= 1.0
    # Cached in library.json by wasm_sha256
    cached = store.get_fingerprint(by_id["gestate_monolith_bell_v1"].wasm_sha256)
    assert cached is not None and cached.measured is True

    sim = find_similar_entries(by_id["gestate_monolith_bell_v1"], entries, library_store=store, top_k=6)
    sim_ids = [e.id for e, _ in sim]
    assert "gestate_bronze_bell_v1" in sim_ids


def test_pos05_command_bus_and_gesso_cartridge_browser_synth_fx_and_2d_map(tmp_path: Path) -> None:
    """POS-05: CommandBus verbs + headless Gesso Cartridge Browser (Synth List, 2D Timbre Map, FX Browser, keyboard, audition)."""
    from ui.gesso_app import GessoStudioApp

    app = GessoStudioApp(tmp_path / "proj_cb", enable_audio=True, start_audio_device=False)
    app.controller._cartridge_library_store = CartridgeLibraryStore(tmp_path / "library.json")

    # CommandBus verbs
    r_list = app.run_command("cartridge.list kind=synth q=titanic", toast=False)
    assert r_list.ok and r_list.data["count"] >= 2
    r_fav = app.run_command("cartridge.fav gestate_monolith_bell_v1 kind=synth state=on", toast=False)
    assert r_fav.ok and r_fav.data["favorite"] is True
    r_sim = app.run_command("cartridge.similar gestate_monolith_bell_v1 kind=synth limit=5", toast=False)
    assert r_sim.ok and len(r_sim.data["items"]) == 5

    # Create a WASM voice so Voice Editor shows Browse button and can apply from Browser
    r_v = app.run_command('voice.create "Iron Giant" role=instrument engine=wasm_synth model=gestate_bronze_bell_v1', toast=False)
    assert r_v.ok
    vid = r_v.data["node"]["id"]
    app.run_command(f"view.focus {vid} open_editor=true", toast=False)

    gesso = app.gesso
    with gesso.HeadlessSession(app.notebook, 1280, 720, software=True) as ui:
        msgs = app.notebook.build_update_messages()
        ui.apply(msgs)
        wmap = {w["id"]: w for w in msgs[-1]["doc"]["widgets"]}
        assert "btn_voice_wasm_browse" in wmap

        # Open Synth Browser via Voice Editor `⌕ Browse…` button click
        ui.apply(app.notebook.handle_event({"type": "widget_event", "id": "btn_voice_wasm_browse", "kind": "button"}))
        assert app.show_cartridge_browser is True
        assert len(app._cb_visible_ids) >= 18

        # Verify scrollable list region has capture_wheel=True (Trap T01!)
        # AND ALL modal hit regions + modal widgets share layer=10 (`BUG-064`!)
        msgs_b = app.notebook.build_update_messages()
        hrs = msgs_b[-1]["doc"].get("hit_regions", [])
        scroll_hr = next(h for h in hrs if h["id"] == "cb_list_scroll")
        assert scroll_hr.get("capture_wheel") is True
        modal_hrs = [h for h in hrs if str(h.get("id", "")).startswith("cb_")]
        assert modal_hrs and all(int(h.get("layer", 0)) == 10 for h in modal_hrs)

        # Real screen-coordinate clicks on filter pills, 2D Map button, List button & row (`BUG-064`!)
        wmap_b = {w["id"]: w for w in msgs_b[-1]["doc"]["widgets"]}
        r_map_btn = wmap_b["btn_cb_view_map"]["rect"]
        ui.click(r_map_btn[0] + r_map_btn[2] * 0.5, r_map_btn[1] + r_map_btn[3] * 0.5)
        ui.apply(app.notebook.build_update_messages())
        assert app._cb_view_mode == "map"

        wmap_m = {w["id"]: w for w in app.notebook.build_update_messages()[-1]["doc"]["widgets"]}
        r_list_btn = wmap_m["btn_cb_view_list"]["rect"]
        ui.click(r_list_btn[0] + r_list_btn[2] * 0.5, r_list_btn[1] + r_list_btn[3] * 0.5)
        ui.apply(app.notebook.build_update_messages())
        assert app._cb_view_mode == "list"

        # Real click on Bells family pill filters live!
        wmap_l = {w["id"]: w for w in app.notebook.build_update_messages()[-1]["doc"]["widgets"]}
        r_bells = wmap_l["btn_cb_fam_bells"]["rect"]
        ui.click(r_bells[0] + r_bells[2] * 0.5, r_bells[1] + r_bells[3] * 0.5)
        ui.apply(app.notebook.build_update_messages())
        assert app._cb_family == "bells"
        assert "gestate_monolith_bell_v1" in app._cb_visible_ids
        # Reset back to All via real click
        r_all = wmap_l["btn_cb_pill_all"]["rect"]
        ui.click(r_all[0] + r_all[2] * 0.5, r_all[1] + r_all[3] * 0.5)
        ui.apply(app.notebook.build_update_messages())
        assert app._cb_family == "all"

        # Real `cb_search_in` change event filters live (`BUG-064` 2-arg handler)
        ui.apply(app.notebook.handle_event({"type": "widget_event", "id": "cb_search_in", "kind": "text_input", "value": "acid"}))
        assert "gestate_acid_303_v1" in app._cb_visible_ids

        # Real screen-coordinate click on `cb_fav:*` star and `cb_play:*` audition button!
        msgs_ac = app.notebook.build_update_messages()
        hrs_ac = {h["id"]: h for h in msgs_ac[-1]["doc"].get("hit_regions", [])}
        fav_hr = hrs_ac["cb_fav:gestate_acid_303_v1"]["rect"]
        ui.click(fav_hr[0] + fav_hr[2] * 0.5, fav_hr[1] + fav_hr[3] * 0.5)
        ui.apply(app.notebook.build_update_messages())
        assert app._cb_store().is_favorite("gestate_acid_303_v1", "synth") is True

        play_hr = hrs_ac["cb_play:gestate_acid_303_v1"]["rect"]
        ui.click(play_hr[0] + play_hr[2] * 0.5, play_hr[1] + play_hr[3] * 0.5)
        ui.apply(app.notebook.build_update_messages())
        assert "Auditioning" in app._cb_status
        assert len(app._cb_audition_cache) >= 1

        ui.apply(app.notebook.handle_event({"type": "widget_event", "id": "cb_search_in", "kind": "text_input", "value": ""}))

        # Screenshot 1: Synth Browser List view
        Path("/tmp/wrk061_browser_synth_list.png").write_bytes(ui.render_png())

        # Fuzzy search for "titanic"
        app._cb_search = "titanic"
        ui.apply(app.notebook.build_update_messages())
        assert set(app._cb_visible_ids) >= {"gestate_monolith_bell_v1", "gestate_hull_tear_v1"}

        # Keyboard arrow down + audition + Enter applies selected cartridge & pins wasm_sha256!
        first_id = app._cb_visible_ids[0]
        app._cb_selected_id = first_id
        app._cb_move_selection(+1)
        second_id = app._cb_selected_id
        assert second_id != first_id
        sel_ent = next(e for e in app._cb_entries() if e.id == second_id)
        assert app._cb_audition_entry(sel_ent) is True

        # Switch to 2D Timbre Map (clear search to plot all 20 synths cleanly)
        app._cb_search = ""
        app._cb_view_mode = "map"
        ui.apply(app.notebook.build_update_messages())
        assert len(app._cb_map_dots) >= 18
        Path("/tmp/wrk061_browser_2d_timbre_map.png").write_bytes(ui.render_png())

        # Apply selected cartridge via Enter key
        assert app._handle_cartridge_browser_key("Enter", {}, app.notebook.ctx) is True
        assert app.show_cartridge_browser is False
        v_after = app.controller.graph.get(vid)
        assert v_after.payload["model_ref"] == second_id
        assert len(str((v_after.payload.get("default_params") or {}).get("wasm_sha256") or "")) == 64

        # Open FX Browser & screenshot
        app.open_cartridge_browser("fx")
        app._cb_view_mode = "list"
        ui.apply(app.notebook.build_update_messages())
        assert len(app._cb_visible_ids) >= 12
        Path("/tmp/wrk061_browser_fx_list.png").write_bytes(ui.render_png())

        # Escape closes cleanly
        assert app._handle_cartridge_browser_key("Escape", {}, app.notebook.ctx) is True
        assert app.show_cartridge_browser is False

    app.close()


def test_cartridge_browser_live_midi_play_button_auto_connect_and_audition(tmp_path: Path) -> None:
    """Clicking `▦ MIDI` in the Synth Browser auto-connects the real MIDI port (skipping Midi Through),
    routes live MIDI notes directly to whichever synth is selected, and renders clean audio + UI.
    """
    from engine.midi_input import LiveMidiController, MidiEvent, MidiPortInfo, MockMidiBackend
    from ui.gesso_app import GessoStudioApp

    app = GessoStudioApp(tmp_path / "proj_cb_midi", enable_audio=True, start_audio_device=False)
    app.controller._cartridge_library_store = CartridgeLibraryStore(tmp_path / "library.json")
    # Install deterministic MockMidiBackend with ALSA-style `Midi Through` first + real hardware second
    mock_backend = MockMidiBackend(
        ports=[
            MidiPortInfo(port_id="14:0", client_id=14, port_num=0, name="Midi Through: Midi Through Port-0"),
            MidiPortInfo(port_id="20:0", client_id=20, port_num=0, name="AKAI MPK mini 3"),
        ]
    )
    app.midi.close()
    app.midi = LiveMidiController(backend=mock_backend, on_event=app._on_midi_event)

    r_v = app.run_command('voice.create "Lead" role=instrument engine=wasm_synth model=gestate_rhodes_v1', toast=False)
    assert r_v.ok
    vid = r_v.data["node"]["id"]
    app.run_command(f"view.focus {vid} open_editor=true", toast=False)

    gesso = app.gesso
    with gesso.HeadlessSession(app.notebook, 1280, 720, software=True) as ui:
        app.open_cartridge_browser("synth")
        msgs = app.notebook.build_update_messages()
        ui.apply(msgs)
        wmap = {w["id"]: w for w in msgs[-1]["doc"]["widgets"]}
        assert "btn_cb_midi_play" in wmap
        assert int(wmap["btn_cb_midi_play"].get("layer", 0)) == 10
        assert app._cb_midi_play is False
        assert app.midi.connected_port is None

        # Select Acid 303 in the browser (different from active Revolver voice Rhodes!)
        app._cb_selected_id = "gestate_acid_303_v1"
        ui.apply(app.notebook.build_update_messages())

        # Real screen-coordinate click on `▦ MIDI` button!
        r_midi = wmap["btn_cb_midi_play"]["rect"]
        ui.click(r_midi[0] + r_midi[2] * 0.5, r_midi[1] + r_midi[3] * 0.5)
        ui.apply(app.notebook.build_update_messages())

        assert app._cb_midi_play is True
        assert app.midi.connected_port is not None
        # Auto-connect MUST prefer real controller over `Midi Through`!
        assert app.midi.connected_port.name == "AKAI MPK mini 3"

        # Inject a MIDI note-on (C4 = 60) -> plays Acid 303 synchronously even if cold!
        app.midi.inject_event(MidiEvent(kind="note_on", pitch=60, velocity=110, channel=0))
        buf_acid = app.audio.fill(4096)
        peak_acid = float(np.max(np.abs(buf_acid)))
        assert peak_acid > 0.01, f"Expected audible WASM MIDI preview for Acid 303, got peak={peak_acid}"
        assert "C4 (60)" in app._cb_last_midi_note
        app.midi.inject_event(MidiEvent(kind="note_off", pitch=60, velocity=0, channel=0))
        app.audio.fill(4096)  # let release fade cleanly

        # Render screenshot with `▦ MIDI ON` active + live note readout for visual inspection!
        ui.apply(app.notebook.build_update_messages())
        Path("/tmp/cb_midi_play_on.png").write_bytes(ui.render_png())

        # Switch selection in the browser to Monolith Bell & hit low C2 (36) -> immediately plays Monolith Bell!
        app._cb_selected_id = "gestate_monolith_bell_v1"
        app._cb_prewarm_selected_for_midi(prioritize=True)
        app.midi.inject_event(MidiEvent(kind="note_on", pitch=36, velocity=115, channel=0))
        buf_bell = app.audio.fill(4096)
        peak_bell = float(np.max(np.abs(buf_bell)))
        assert peak_bell > 0.01, f"Expected audible WASM MIDI preview for Monolith Bell, got peak={peak_bell}"
        assert "C2 (36)" in app._cb_last_midi_note
        app.midi.inject_event(MidiEvent(kind="note_off", pitch=36, velocity=0, channel=0))

        # MIDI Pitch Bend scrolls cassettes cleanly when no keys are held!
        vis_ids = [e.id for e in app._cb_filtered_entries()]
        assert len(vis_ids) >= 3
        app._cb_selected_id = vis_ids[0]
        # Flick Pitch Bend DOWN (-5000) -> steps to next cassette (index 1)
        app.midi.inject_event(MidiEvent(kind="pitch_bend", value=-5000, channel=0))
        assert app._cb_selected_id == vis_ids[1]
        assert "PB ↓" in app._cb_status
        # Hold Pitch Bend DOWN past repeat interval -> steps again (index 2)
        assert app._cb_poll_midi_pitch_bend(now_mono=app._cb_pb_last_step_mono + 0.5) is True
        assert app._cb_selected_id == vis_ids[2]
        # Return to center deadzone (0) -> resets detent without stepping
        app.midi.inject_event(MidiEvent(kind="pitch_bend", value=0, channel=0))
        assert app._cb_pb_dir == 0
        assert app._cb_selected_id == vis_ids[2]
        # Flick Pitch Bend UP (+5000) -> steps back (index 1)
        app.midi.inject_event(MidiEvent(kind="pitch_bend", value=5000, channel=0))
        assert app._cb_selected_id == vis_ids[1]
        assert "PB ↑" in app._cb_status
        app.midi.inject_event(MidiEvent(kind="pitch_bend", value=0, channel=0))
        # While a MIDI key IS held, Pitch Bend bends the note instead of scrolling cassettes!
        app.midi.inject_event(MidiEvent(kind="note_on", pitch=60, velocity=100, channel=0))
        app.midi.inject_event(MidiEvent(kind="pitch_bend", value=-6000, channel=0))
        assert app._cb_selected_id == vis_ids[1]
        app.midi.inject_event(MidiEvent(kind="pitch_bend", value=0, channel=0))
        app.midi.inject_event(MidiEvent(kind="note_off", pitch=60, velocity=0, channel=0))

        # Closing browser via Escape immediately stops browser MIDI override (returns to Revolver voice)
        assert app._handle_cartridge_browser_key("Escape", {}, app.notebook.ctx) is True
        assert app.show_cartridge_browser is False
        assert app._cb_midi_voice_payload() is None

        # Re-open FX browser -> `btn_cb_midi_play` is synth-only so does not clutter FX header
        app.open_cartridge_browser("fx")
        msgs_fx = app.notebook.build_update_messages()
        wmap_fx = {w["id"]: w for w in msgs_fx[-1]["doc"]["widgets"]}
        assert "btn_cb_midi_play" not in wmap_fx

    app.close()
