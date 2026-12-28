"""Tests for Portable WASM Gesture-Controlled Synth Cartridges (`WRK-014` / `SPEC-013`)."""
from __future__ import annotations

import json
from pathlib import Path
import struct
import zipfile

import numpy as np
import pytest

from core import ProvenanceGraph
from engine.gesture_schema import GESTURE_CHANNEL_NAMES, GestureStream, ScoreNote
from engine.runner import StudioRunner
from engine.store import AudioBlobStore
from engine.wasm_cartridge import (
    CARTRIDGE_FORMAT_VERSION,
    GestureCompatibilityError,
    UnsafeWasmImportError,
    WasmCartridgeError,
    bind_gesture_slots,
    discover_cartridges,
    import_sswasm_archive,
    load_cartridge,
    parse_wasm_imports,
    validate_wasm_imports,
)
from engine.wasm_synth_engine import WasmSynthEngine
from ui.gesso_app import GessoStudioApp, _import_gesso
from ui.server import StudioApp

REPO_ROOT = Path(__file__).resolve().parent.parent
WASM_LIB_DIR = REPO_ROOT / "models" / "wasm"


def _build_minimal_wasm_with_import(mod: str, name: str) -> bytes:
    """Construct a valid minimal WASM binary declaring a single function import `(mod, name)`."""
    def leb(n: int) -> bytes:
        out = bytearray()
        while True:
            b = n & 0x7F
            n >>= 7
            if n:
                out.append(b | 0x80)
            else:
                out.append(b)
                return bytes(out)

    # Type section (id=1): 1 func type () -> ()
    type_sec = b"\x01" + leb(4) + b"\x01\x60\x00\x00"
    # Import section (id=2): 1 func import (mod, name, desc=0, type_idx=0)
    mb = mod.encode("utf-8")
    nb = name.encode("utf-8")
    imp_body = b"\x01" + leb(len(mb)) + mb + leb(len(nb)) + nb + b"\x00\x00"
    imp_sec = b"\x02" + leb(len(imp_body)) + imp_body
    return b"\x00asm\x01\x00\x00\x00" + type_sec + imp_sec


def test_security_rejects_disallowed_wasm_import_and_path_traversal(tmp_path: Path) -> None:
    """SPEC-013 Example 2 (NEG): Reject `env.fetch_url` before WASM instantiation & block zip traversal."""
    bad_wasm = _build_minimal_wasm_with_import("env", "fetch_url")
    assert parse_wasm_imports(bad_wasm) == [("env", "fetch_url")]
    with pytest.raises(UnsafeWasmImportError, match="fetch_url"):
        validate_wasm_imports(bad_wasm)

    ok_wasm = _build_minimal_wasm_with_import("env", "sin")
    assert validate_wasm_imports(ok_wasm, ["sin"]) == ("sin",)

    # Reject disallowed import declared in manifest even if binary is clean
    with pytest.raises(UnsafeWasmImportError, match="fetch_url"):
        validate_wasm_imports(ok_wasm, ["sin", "fetch_url"])

    # Reject path-traversal zip archive
    evil_zip = tmp_path / "evil.sswasm.zip"
    with zipfile.ZipFile(evil_zip, "w") as zf:
        zf.writestr("../escape.txt", "boom")
    with pytest.raises(WasmCartridgeError, match="Unsafe archive member"):
        import_sswasm_archive(evil_zip, dest_root=tmp_path / "installed")


def test_named_gesture_binding_optional_fallback_exp_curve_and_required_error(tmp_path: Path) -> None:
    """SPEC-013 §2 & Example 1/2: Forward-compatible named bindings, exp curve, optional default & required error."""
    cdir = tmp_path / "test_cart"
    cdir.mkdir()
    ok_wasm = _build_minimal_wasm_with_import("env", "sin")
    (cdir / "synth.wasm").write_bytes(ok_wasm)
    manifest = {
        "format": CARTRIDGE_FORMAT_VERSION,
        "id": "test_cart",
        "name": "Test Cart",
        "wasm": {
            "file": "synth.wasm",
            "abi": "gestate-render-block-v1",
            "sample_rate": 48000,
            "channels": 1,
            "state_bytes": 64,
            "slot_count": 5,
            "imports": ["sin"],
        },
        "gesture_bindings": [
            {"slot": 0, "source": "derived.f0_hz", "default": 440.0, "min": 20.0, "max": 8000.0},
            {"slot": 1, "source": "gesture.brightness", "default": 0.5, "min": 200.0, "max": 8000.0, "curve": "exp"},
            {"slot": 2, "source": "gesture.bow_position", "default": 0.5, "min": 0.0, "max": 1.0, "optional": True},
        ],
        "knobs": [
            {"slot": 3, "id": "warmth", "label": "Warmth", "default": 0.65, "min": 0.0, "max": 1.0},
        ],
        "polyphony": {"mode": "monophonic", "banks": {}},
    }
    (cdir / "cartridge.json").write_text(json.dumps(manifest), encoding="utf-8")
    cart = load_cartridge(cdir)

    T = 100
    curves = np.zeros((T, 6), dtype=np.float32)
    curves[:, 2] = 0.5  # brightness = 0.5 -> exp(200..8000) = sqrt(200*8000) = 1264.91 Hz
    curves[:, 5] = 1.0
    stream = GestureStream(
        curves=curves,
        nominal_midi=np.full(T, 69.0, dtype=np.float32),  # A4 = 440 Hz
        notes=(ScoreNote(0.0, 1.0, 69, 0.8),),
        style="bowed_strings",
    )

    slots, missing_opt = bind_gesture_slots(cart, stream, knobs={"warmth": 0.8}, duration_sec=1.0, block_frames=64)
    assert missing_opt == ["bow_position"]
    assert abs(float(np.mean(slots[:, 0])) - 440.0) < 0.5
    assert abs(float(np.mean(slots[:, 1])) - (200.0 * (8000.0 / 200.0) ** 0.5)) < 1.0
    assert np.allclose(slots[:, 2], 0.5)
    assert np.allclose(slots[:, 3], 0.8)

    # Providing future v2 channel `bow_position` overrides default seamlessly
    slots_v2, missing_v2 = bind_gesture_slots(
        cart, stream, duration_sec=1.0, block_frames=64,
        extra_channels={"bow_position": np.full(T, 0.9, dtype=np.float64)},
    )
    assert missing_v2 == []
    assert np.allclose(slots_v2[:, 2], 0.9)

    # Required missing channel raises GestureCompatibilityError loudly
    manifest["gesture_bindings"].append(
        {"slot": 4, "source": "gesture.fictional_channel", "default": 0.0, "optional": False}
    )
    (cdir / "cartridge.json").write_text(json.dumps(manifest), encoding="utf-8")
    cart_req = load_cartridge(cdir)
    with pytest.raises(GestureCompatibilityError, match="fictional_channel"):
        bind_gesture_slots(cart_req, stream, duration_sec=1.0, block_frames=64)


def test_gestate_cartridges_end_to_end_render_and_dag_staleness(tmp_path: Path) -> None:
    """SPEC-013 Example 1 (POS): Render real exported Gestate Violin, Polysaw, Drum Kit & Physical-Modeling Cartridges."""
    carts = {c.id: c for c in discover_cartridges([WASM_LIB_DIR])}
    expected_ids = {
        "gestate_violin_v1",
        "gestate_polysaw_v1",
        "gestate_drums_v1",
        "gestate_bottleneck_v1",
        "gestate_marimba_v1",
        "gestate_bronze_bell_v1",
        "gestate_membrane_v1",
        "gestate_windpipe_v1",
        "gestate_cymbal_plate_v1",
    }
    assert expected_ids.issubset(carts.keys())

    g = ProvenanceGraph()
    g.create_node("decimal", {"value": "120", "unit": "bpm"}, node_id="bpm")
    g.bind_tag("project.bpm", "bpm")
    g.create_node("text", {"value": "C# major", "role": "key"}, node_id="key")
    g.bind_tag("project.key", "key")

    p_mel = g.create_node(
        "phrase",
        {
            "name": "Violin Test",
            "length_bars": 2,
            "notes": [
                {"start_beat": 0, "dur_beats": 2, "pitch": 69, "velocity": 92},
                {"start_beat": 2, "dur_beats": 2, "pitch": 73, "velocity": 96},
                {"start_beat": 4, "dur_beats": 4, "pitch": 76, "velocity": 100},
            ],
        },
        node_id="p_mel",
    )
    p_drums = g.create_node(
        "phrase",
        {
            "name": "Drum Beat",
            "length_bars": 1,
            "notes": [
                {"start_beat": 0, "dur_beats": 0.25, "pitch": 36, "velocity": 115},
                {"start_beat": 1, "dur_beats": 0.25, "pitch": 38, "velocity": 105},
                {"start_beat": 2, "dur_beats": 0.25, "pitch": 36, "velocity": 110},
                {"start_beat": 3, "dur_beats": 0.25, "pitch": 38, "velocity": 108},
                {"start_beat": 0.5, "dur_beats": 0.25, "pitch": 42, "velocity": 80},
                {"start_beat": 1.5, "dur_beats": 0.25, "pitch": 42, "velocity": 80},
            ],
        },
        node_id="p_drums",
    )

    v_violin = g.create_node(
        "voice",
        {
            "name": "Gestate Violin",
            "role": "instrument",
            "engine_id": "wasm_synth",
            "model_ref": "gestate_violin_v1",
            "default_params": {
                "gesture_style": "bowed_strings",
                "use_physics_fallback": True,
                "knobs": {"body_warmth": 0.65, "reverb_mix": 0.22},
            },
        },
        node_id="v_violin",
    )
    v_drums = g.create_node(
        "voice",
        {
            "name": "Gestate Drums",
            "role": "instrument",
            "engine_id": "wasm_synth",
            "model_ref": "gestate_drums_v1",
            "default_params": {"knobs": {"punch": 0.6, "tone": 0.55, "room_mix": 0.18}},
        },
        node_id="v_drums",
    )

    store = AudioBlobStore(tmp_path / "audio")
    eng = WasmSynthEngine(search_roots=[WASM_LIB_DIR], persistent=True)
    runner = StudioRunner(store, engines={"wasm_synth": eng})
    try:
        ex1 = runner.render_realization(g, p_mel.id, v_violin.id, seed=42)
        assert not ex1.cache_hit
        arr_v, sr_v = store.get_audio(ex1.node.payload["audio_sha256"])
        assert sr_v == 48000 and float(np.max(np.abs(arr_v))) > 0.15
        assert ex1.node.payload["metrics"]["wasm_nonfinite_samples"] == 0
        assert ex1.node.payload["metrics"]["missing_optional_channels"] == ["bow_position"]
        if "oct_fold" in ex1.node.payload["metrics"]:
            assert float(ex1.node.payload["metrics"]["oct_fold"]) >= 0.85

        # Idempotent cache hit
        ex2 = runner.render_realization(g, p_mel.id, v_violin.id, seed=42)
        assert ex2.cache_hit and ex2.node.id == ex1.node.id

        # Editing a cartridge knob marks the realization STALE cleanly!
        vp = g.get(v_violin.id).payload_copy()
        vp["default_params"]["knobs"]["body_warmth"] = 0.95
        g.update_node(v_violin.id, payload=vp)
        assert g.is_stale(ex1.node.id)

        # Render polyphonic GM Drum Kit cartridge
        ex_d = runner.render_realization(g, p_drums.id, v_drums.id, seed=7)
        arr_d, _sr = store.get_audio(ex_d.node.payload["audio_sha256"])
        assert float(np.max(np.abs(arr_d))) > 0.2
        assert ex_d.node.payload["metrics"]["wasm_nonfinite_samples"] == 0
        assert ex_d.node.payload["metrics"]["polyphony_mode"] == "voice_bank"

        # Test `.sswasm.zip` import round-trip
        zip_src = WASM_LIB_DIR / "gestate_drums_v1.sswasm.zip"
        if zip_src.is_file():
            imported = import_sswasm_archive(zip_src, dest_root=tmp_path / "imported_wasm")
            assert imported.id == "gestate_drums_v1"
            assert imported.wasm_sha256 == carts["gestate_drums_v1"].wasm_sha256

        # Smoke-render all 6 WRK-030 physical-modeling cartridges (zero non-finite samples, audible output, valid zip!)
        phys_specs = [
            ("gestate_bottleneck_v1", {"gesture_style": "plucked_guitar", "use_physics_fallback": True}, p_mel.id),
            ("gestate_marimba_v1", {"knobs": {"material": 0.15}}, p_mel.id),
            ("gestate_bronze_bell_v1", {"knobs": {"shimmer": 0.6}}, p_mel.id),
            ("gestate_membrane_v1", {"knobs": {"kettle_tune": 0.7}}, p_drums.id),
            ("gestate_windpipe_v1", {"gesture_style": "woodwind", "use_physics_fallback": True}, p_mel.id),
            ("gestate_cymbal_plate_v1", {"knobs": {"turbulence": 0.65}}, p_drums.id),
        ]
        for cid, vparams, pid in phys_specs:
            vc = g.create_node(
                "voice",
                {"name": cid, "role": "instrument", "engine_id": "wasm_synth", "model_ref": cid, "default_params": vparams},
            )
            ex_c = runner.render_realization(g, pid, vc.id, seed=11)
            arr_c, _ = store.get_audio(ex_c.node.payload["audio_sha256"])
            assert ex_c.node.payload["metrics"]["wasm_nonfinite_samples"] == 0
            assert float(np.max(np.abs(arr_c))) > 0.12
            zpath = WASM_LIB_DIR / f"{cid}.sswasm.zip"
            assert zpath.is_file()
            imp_c = import_sswasm_archive(zpath, dest_root=tmp_path / f"imp_{cid}")
            assert imp_c.wasm_sha256 == carts[cid].wasm_sha256
    finally:
        eng.close()


def test_gesso_voice_editor_wasm_cartridge_picker_knobs_and_screenshot(tmp_path: Path) -> None:
    """Verify Gesso Voice Editor renders WASM Cartridge picker, dynamic knobs, and updates Voice DAG."""
    gesso = _import_gesso()
    with GessoStudioApp(tmp_path / "proj", enable_audio=False) as app:
        res = app.run_command('voice.create name="WASM Violin" engine=wasm_synth model=gestate_violin_v1')
        assert res.ok
        vid = str(res.data["node"]["id"])
        assert app.run_command(f"focus {vid} open_editor=true").ok

        with gesso.HeadlessSession(app.notebook, 1280, 780, software=True) as ui:
            ui.apply(app.notebook.build_update_messages())

            # Verify cartridge picker, gesture controls & dynamic knob sliders exist
            st = ui.inspect()
            widget_ids = set(st.get("widgets", {}).keys())
            assert "voice_wasm_cart_sel" in widget_ids
            assert "voice_wasm_style_sel" in widget_ids
            assert "voice_wasm_knob_0" in widget_ids
            assert "voice_wasm_knob_1" in widget_ids

            # Update knob via CommandBus and confirm persistence
            r2 = app.run_command(f"voice.update {vid} knob.body_warmth=0.88 gesture_style=woodwind")
            assert r2.ok
            v_node = app.controller.graph.get(vid)
            assert v_node.payload["role"] == "instrument"
            assert v_node.payload["default_params"]["knobs"]["body_warmth"] == 0.88
            assert v_node.payload["default_params"]["gesture_style"] == "woodwind"

            ui.apply(app.notebook.build_update_messages())
            snap_dir = Path("/tmp/super-studio-wasm-ui")
            snap_dir.mkdir(parents=True, exist_ok=True)
            (snap_dir / "wasm_voice_editor.png").write_bytes(ui.render_png())

            # Also switch to polyphonic drum kit cartridge and verify drum map display
            assert app.run_command(f"voice.update {vid} model=gestate_drums_v1").ok
            ui.apply(app.notebook.build_update_messages())
            (snap_dir / "wasm_drumkit_editor.png").write_bytes(ui.render_png())


def test_polyphonic_midi_playable_epiano_and_stereopad_cartridges(tmp_path: Path) -> None:
    """Verify Gestate Electric Piano & Lush Stereo Pad cartridges render cleanly & sustain in live MIDI preview."""
    from engine.wasm_audition import WasmLiveAuditionCache

    carts = {c.id: c for c in discover_cartridges()}
    for cid, expected_ch in (("gestate_epiano_v1", 1), ("gestate_stereopad_v1", 2)):
        assert cid in carts, f"Missing cartridge {cid}"
        c = carts[cid]
        assert c.channels == expected_ch
        assert c.polyphony_mode == "voice_bank"
        assert len(c.knobs) == 4
        assert len(c.presets) == 5
        zpath = WASM_LIB_DIR / f"{cid}.sswasm.zip"
        assert zpath.is_file()
        imported = import_sswasm_archive(zpath, dest_root=tmp_path / f"imp_{cid}")
        assert imported.wasm_sha256 == c.wasm_sha256

    g = ProvenanceGraph()
    store = AudioBlobStore(tmp_path / "blobs")
    eng = WasmSynthEngine(persistent=True)
    cache = WasmLiveAuditionCache()
    try:
        runner = StudioRunner(store, engines={"wasm_synth": eng})
        g.create_node("song_map", {"bpm": 90.0, "key": "F major", "time_sig": "4/4"})
        chord_notes = [
            {"start_beat": 0.0, "dur_beats": 3.5, "pitch": p, "velocity": 92}
            for p in (53, 57, 60, 64, 69)
        ]
        ph = g.create_node("phrase", {"name": "Fmaj9 Chord", "length_bars": 1.0, "notes": chord_notes})

        for cid in ("gestate_epiano_v1", "gestate_stereopad_v1"):
            v = g.create_node(
                "voice",
                {"name": cid, "role": "instrument", "engine_id": "wasm_synth", "model_ref": cid, "default_params": {}},
            )
            ex = runner.render_realization(g, ph.id, v.id, seed=42)
            arr, _sr = store.get_audio(ex.node.payload["audio_sha256"])
            assert ex.node.payload["metrics"]["wasm_nonfinite_samples"] == 0
            peak = float(np.max(np.abs(arr)))
            assert 0.15 < peak < 0.96, f"{cid} chord peak out of clean range: {peak}"

            got = cache.get_note_sample(
                {"engine_id": "wasm_synth", "model_ref": cid, "params": {"knobs": dict(carts[cid].presets[0].knobs)}},
                60,
                sync_if_missing=True,
            )
            assert got is not None
            pcm, is_perc = got
            assert not is_perc
            assert pcm.shape[0] >= int(1.5 * 48000)
            assert 0.15 < float(np.max(np.abs(pcm))) < 0.95
    finally:
        cache.close()
        eng.close()


def test_ocarina_and_guiro_cartridges_load_route_and_render(tmp_path: Path) -> None:
    """Verify Gestate Ceramic Ocarina & Güiro/Comb Scraper cartridges load, route, zip-import & render cleanly."""
    from core.instrument_recipes import infer_routing_recipe_for_voice
    from engine.cartridge_library import infer_family

    carts = {c.id: c for c in discover_cartridges()}
    for cid, exp_family in (("gestate_ocarina_v1", "winds"), ("gestate_guiro_v1", "percussion")):
        assert cid in carts, f"Missing cartridge {cid}"
        c = carts[cid]
        assert c.channels == 2
        assert c.polyphony_mode == "voice_bank"
        assert len(c.knobs) == 5
        assert len(c.presets) == 4
        assert infer_family("synth", c.id, c.name) == exp_family
        zpath = WASM_LIB_DIR / f"{cid}.sswasm.zip"
        assert zpath.is_file()
        imported = import_sswasm_archive(zpath, dest_root=tmp_path / f"imp_{cid}")
        assert imported.wasm_sha256 == c.wasm_sha256

    assert carts["gestate_guiro_v1"].drum_map.get(73) == "Short Guiro"
    assert carts["gestate_guiro_v1"].drum_map.get(74) == "Long Guiro"
    assert carts["gestate_guiro_v1"].drum_map.get(80) == "Comb Flick"

    g = ProvenanceGraph()
    store = AudioBlobStore(tmp_path / "blobs")
    eng = WasmSynthEngine(persistent=True)
    try:
        runner = StudioRunner(store, engines={"wasm_synth": eng})
        g.create_node("song_map", {"bpm": 108.0, "key": "D dorian", "time_sig": "4/4"})
        v_oca = g.create_node(
            "voice",
            {"name": "Okariina", "role": "instrument", "engine_id": "wasm_synth", "model_ref": "gestate_ocarina_v1", "default_params": {}},
        )
        v_guiro = g.create_node(
            "voice",
            {"name": "Güiro", "role": "instrument", "engine_id": "wasm_synth", "model_ref": "gestate_guiro_v1", "default_params": {}},
        )
        assert infer_routing_recipe_for_voice(v_oca).id == "lead_space"
        assert infer_routing_recipe_for_voice(v_guiro).id == "dry"

        p_empty = g.create_node("phrase", {"name": "Idle", "length_bars": 1.0, "notes": []})
        p_oca = g.create_node(
            "phrase",
            {
                "name": "Ocarina Motif",
                "length_bars": 2.0,
                "notes": [
                    {"start_beat": 0.0, "dur_beats": 1.5, "pitch": 74, "velocity": 92},
                    {"start_beat": 2.0, "dur_beats": 1.8, "pitch": 81, "velocity": 102},
                ],
            },
        )
        p_guiro = g.create_node(
            "phrase",
            {
                "name": "Guiro Groove",
                "length_bars": 2.0,
                "notes": [
                    {"start_beat": 0.0, "dur_beats": 0.8, "pitch": 74, "velocity": 112},
                    {"start_beat": 1.5, "dur_beats": 0.4, "pitch": 73, "velocity": 100},
                    {"start_beat": 2.0, "dur_beats": 0.4, "pitch": 76, "velocity": 108},
                    {"start_beat": 3.0, "dur_beats": 0.5, "pitch": 80, "velocity": 110},
                ],
            },
        )
        for v_node, ph_node in ((v_oca, p_oca), (v_guiro, p_guiro)):
            ex_idle = runner.render_realization(g, p_empty.id, v_node.id, seed=1)
            arr_idle, _ = store.get_audio(ex_idle.node.payload["audio_sha256"])
            assert float(np.sqrt(np.mean(arr_idle**2))) == 0.0

            ex = runner.render_realization(g, ph_node.id, v_node.id, seed=42)
            arr, _ = store.get_audio(ex.node.payload["audio_sha256"])
            assert ex.node.payload["metrics"]["wasm_nonfinite_samples"] == 0
            assert 0.12 < float(np.max(np.abs(arr))) < 0.96
    finally:
        eng.close()


def test_whoosh_cartridge_loads_routes_and_renders(tmp_path: Path) -> None:
    """Verify Gestate Hyperspace Whoosh & Cyber Swell loads, routes, zip-imports & renders cleanly."""
    from core.instrument_recipes import infer_routing_recipe_for_voice
    from engine.cartridge_library import infer_family

    carts = {c.id: c for c in discover_cartridges()}
    assert "gestate_whoosh_v1" in carts
    c = carts["gestate_whoosh_v1"]
    assert c.channels == 2
    assert c.polyphony_mode == "voice_bank"
    assert len(c.knobs) == 5
    assert len(c.presets) == 5
    assert infer_family("synth", c.id, c.name) == "experimental"
    zpath = WASM_LIB_DIR / "gestate_whoosh_v1.sswasm.zip"
    assert zpath.is_file()
    imported = import_sswasm_archive(zpath, dest_root=tmp_path / "imp_whoosh")
    assert imported.wasm_sha256 == c.wasm_sha256

    g = ProvenanceGraph()
    store = AudioBlobStore(tmp_path / "blobs")
    eng = WasmSynthEngine(persistent=True)
    try:
        runner = StudioRunner(store, engines={"wasm_synth": eng})
        g.create_node("song_map", {"bpm": 125.0, "key": "C minor", "time_sig": "4/4"})
        v_wh = g.create_node(
            "voice",
            {"name": "Hyperspace Whoosh", "role": "instrument", "engine_id": "wasm_synth", "model_ref": "gestate_whoosh_v1", "default_params": {}},
        )
        assert infer_routing_recipe_for_voice(v_wh).id == "heavy_action"

        p_empty = g.create_node("phrase", {"name": "Idle", "length_bars": 1.0, "notes": []})
        ex_idle = runner.render_realization(g, p_empty.id, v_wh.id, seed=1)
        arr_idle, _ = store.get_audio(ex_idle.node.payload["audio_sha256"])
        assert float(np.sqrt(np.mean(arr_idle**2))) == 0.0

        p_wh = g.create_node(
            "phrase",
            {
                "name": "Whoosh Flyby",
                "length_bars": 2.0,
                "notes": [{"start_beat": 0.0, "dur_beats": 3.0, "pitch": 48, "velocity": 118}],
            },
        )
        ex = runner.render_realization(g, p_wh.id, v_wh.id, seed=42)
        arr, _ = store.get_audio(ex.node.payload["audio_sha256"])
        assert ex.node.payload["metrics"]["wasm_nonfinite_samples"] == 0
        assert 0.25 < float(np.max(np.abs(arr))) < 0.96
    finally:
        eng.close()
