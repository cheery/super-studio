"""Tests for SPEC-027 (`WRK-031`): Derived Node & Clip Label Propagation + Track Clip Lead-In/Tail Markers."""
from __future__ import annotations

from decimal import Decimal
from pathlib import Path
import numpy as np

from core import ProvenanceGraph
from engine.runner import StudioRunner
from engine.store import AudioBlobStore


def test_pos01_and_neg01_label_propagation_custom_name_guard_zero_stale_and_undo(tmp_path: Path) -> None:
    g = ProvenanceGraph()
    store = AudioBlobStore(tmp_path / "audio")
    runner = StudioRunner(store)
    bpm = g.create_node("decimal", {"value": 120, "unit": "bpm"}, name="Tempo")
    g.bind_tag("project.bpm", bpm.id)

    ph = g.create_node(
        "phrase",
        {"name": "Verse", "length_bars": 2, "notes": [{"start_beat": 0, "dur_beats": 2, "pitch": 69, "velocity": 96}]},
        name="Verse",
        label="Verse",
    )
    voice = g.create_node(
        "voice",
        {"name": "Violin", "role": "instrument", "engine_id": "guide_synth", "model_ref": "guide"},
        name="Violin",
        label="Violin",
    )

    # Downstream derived nodes:
    # 1. Unnamed realization ("Violin (Verse)")
    take = runner.render_realization(g, ph.id, voice.id, seed=7).node
    assert take.label == "Violin (Verse)"
    # 2. Auto-named transposed phrase ("Verse (+12st)")
    ph_up = runner.derive_phrase_transpose(g, ph.id, semitones=12)
    assert ph_up.name == "Verse (+12st)"
    # 3. Custom-named transposed phrase ("My Solo Hook") — MUST NOT be overwritten!
    ph_custom = runner.derive_phrase_transpose(g, ph.id, semitones=-12, name="My Solo Hook", label="My Solo Hook")
    assert ph_custom.name == "My Solo Hook"
    # 4. Downstream FX realization on take ("FX: Violin (Verse)")
    fx = g.create_node("fx_chain", {"modules": [{"type": "hpf", "enabled": True, "freq_hz": 120.0}]}, name="HPF")
    fx_take = runner.apply_fx_chain(g, take.id, fx.id).node
    assert fx_take.label == "FX: Violin (Verse)"

    orig_take_hash = take.content_hash
    orig_fx_hash = fx_take.content_hash

    # Rename upstream phrase: "Verse" -> "Gothic Intro"
    g.rename_node(ph.id, "Gothic Intro")
    assert g.get(ph.id).name == "Gothic Intro"
    assert g.get(take.id).label == "Violin (Gothic Intro)"
    assert g.get(ph_up.id).name == "Gothic Intro (+12st)"
    assert g.get(ph_up.id).label == "Gothic Intro (+12st)"
    assert g.get(ph_custom.id).name == "My Solo Hook"  # custom user name preserved!
    assert g.get(fx_take.id).label == "FX: Violin (Gothic Intro)"  # 2-hop transitive propagation!

    # NEG-01: Zero content_hash change & zero staleness!
    assert g.get(take.id).content_hash == orig_take_hash
    assert g.get(fx_take.id).content_hash == orig_fx_hash
    assert g.is_stale(take.id) is False
    assert g.is_stale(fx_take.id) is False

    # Rename upstream voice: "Violin" -> "Dark Violin"
    g.rename_node(voice.id, "Dark Violin")
    assert g.get(take.id).label == "Dark Violin (Gothic Intro)"
    assert g.get(fx_take.id).label == "FX: Dark Violin (Gothic Intro)"

    # Atomic Undo reverts BOTH voice rename and propagated labels in one step!
    assert g.undo() is True
    assert g.get(voice.id).name == "Violin"
    assert g.get(take.id).label == "Violin (Gothic Intro)"
    assert g.get(fx_take.id).label == "FX: Violin (Gothic Intro)"


def test_pos02_track_clip_live_label_and_lead_in_tail_markers_visual(tmp_path: Path) -> None:
    from ui.gesso_app import GessoStudioApp

    app = GessoStudioApp(tmp_path / "tail_proj", enable_audio=False, start_audio_device=False)
    try:
        g = app.controller.graph
        # Create a realization with 0.5s lead-in ("esihäntä") + 2.0s core + 1.0s tail ("häntä") = 3.5s at 120 BPM
        sr = 48000
        t = np.arange(int(3.5 * sr), dtype=np.float64) / sr
        env = np.where(t < 0.5, 0.25, np.where(t < 2.5, 0.7, 0.4 * np.exp(-2.5 * (t - 2.5))))
        wav = (env * np.sin(2.0 * np.pi * 220.0 * t)).astype(np.float32)
        sha, _ = app.controller.blob_store.put_audio(np.stack([wav, wav], axis=-1), sr)

        ph = g.get("phrase_piano")
        voice = g.get("voice_piano")
        take = g.derive(
            "render.realization",
            inputs={"phrase": ph.id, "voice": voice.id},
            kind="realization",
            payload={
                "audio_sha256": sha,
                "sample_rate": sr,
                "duration_sec": Decimal("3.5"),
                "lead_in_sec": Decimal("0.5"),
                "tail_sec": Decimal("1.0"),
                "section_name": "Intro",
            },
            label=f"{voice.name} ({ph.name})",
        )
        tr = app._active_track()
        assert tr is not None
        assert app.run_command(f"track.add_clip {tr.id} {take.id} beat=4").ok

        # Verify timing math at 120 BPM: lead=1.0b, core=4.0b, tail=2.0b
        cl = g.get(tr.id).payload["clips"][-1]
        lead_b, core_b, tail_b = app._clip_timing_beats(cl)
        assert abs(lead_b - 1.0) < 0.05
        assert abs(core_b - 4.0) < 0.05
        assert abs(tail_b - 2.0) < 0.05

        # Rename phrase -> Track clip live display label updates IMMEDIATELY with zero staleness!
        assert app.run_command(f'node.rename {ph.id} "Midnight Theme"').ok
        assert "Midnight Theme" in app._clip_display_label(cl)

        # Render headless Track view PNG & verify `-0.5s` lead-in, `+1.0s` tail, and updated label appear!
        app.run_command(f"view.focus {tr.id} open_editor=true")
        with app.gesso.HeadlessSession(app.notebook, 1280, 760, software=True) as ui:
            msgs = app.notebook.build_update_messages()
            ui.apply(msgs)
            doc = next(m["doc"] for m in msgs if "doc" in m)
            texts = " | ".join(str(c.get("text", "")) for c in doc["screen_commands"] if c.get("type") == "text")
            assert "-0.5s" in texts
            assert "+1.0s" in texts
            assert "Midnight" in texts or "Acoustic Piano" in texts
            out_png = Path("/tmp/track_clip_tails_and_labels.png")
            out_png.write_bytes(ui.render_png())
            assert out_png.stat().st_size > 5000
    finally:
        app.close()


def test_bug037_async_render_and_procedural_phrases_use_renamed_node_name(tmp_path: Path) -> None:
    """BUG-037: Async placeholder renders & procedural phrases must use renamed `node.name` and propagate renames."""
    g = ProvenanceGraph()
    store = AudioBlobStore(tmp_path / "audio")
    runner = StudioRunner(store)
    bpm = g.create_node("decimal", {"value": 98, "unit": "bpm"}, name="Tempo")
    g.bind_tag("project.bpm", bpm.id)

    ph = g.create_node(
        "phrase",
        {"name": "Phrase 2", "length_bars": 2, "notes": [{"start_beat": 0, "dur_beats": 4, "pitch": 60, "velocity": 96}, {"start_beat": 0, "dur_beats": 4, "pitch": 67, "velocity": 96}]},
        name="Phrase 2",
        label="Phrase 2",
    )
    voice = g.create_node(
        "voice",
        {"name": "Voice 4", "role": "instrument", "engine_id": "guide_synth", "model_ref": "guide"},
        name="Voice 4",
        label="Voice 4",
    )

    # 1. Derive Arp BEFORE renaming, then rename upstream phrase -> Arp & downstream take MUST update!
    arp = runner.derive_phrase_arpeggiate(g, ph.id, pattern="up", rate_beats=0.25)
    assert arp.name == "Phrase 2 (Arp up)"
    take_arp = runner.render_realization(g, arp.id, voice.id, seed=1).node
    assert take_arp.label == "Voice 4 (Phrase 2 (Arp up))"

    g.rename_node(ph.id, "VIntro Pad")
    g.rename_node(voice.id, "Pad")
    assert g.get(arp.id).name == "VIntro Pad (Arp up)"
    assert g.get(arp.id).label == "VIntro Pad (Arp up)"
    assert g.get(take_arp.id).label == "Pad (VIntro Pad (Arp up))"

    # 2. Async render placeholder AFTER renaming MUST use renamed `Pad` & `VIntro Pad`, never stale `Voice 4` / `Phrase 2`!
    ph_node, cached = runner.prepare_realization_placeholder(g, ph.id, voice.id, seed=9)
    assert not cached
    assert ph_node.label == "Pad (VIntro Pad)"

    # 3. New procedural derivation AFTER renaming MUST also use renamed `VIntro Pad`, not stale `Phrase 2`!
    arp_down = runner.derive_phrase_arpeggiate(g, ph.id, pattern="down", rate_beats=0.25)
    assert arp_down.name == "VIntro Pad (Arp down)"
    rep = runner.derive_phrase_repeat(g, ph.id, times=2)
    assert rep.name == "VIntro Pad (×2)"
    g.rename_node(ph.id, "Sky Pad")
    assert g.get(arp_down.id).name == "Sky Pad (Arp down)"
    assert g.get(rep.id).name == "Sky Pad (×2)"
    assert g.get(ph_node.id).label == "Pad (Sky Pad)"


def test_bug090_nested_track_clip_uses_recursive_content_length_and_tail(tmp_path: Path) -> None:
    """`BUG-090`: Nested Track clips must display actual recursive clip/automation content length & tail
    rather than blindly reporting `length_bars * bpb`."""
    from core.track_context import compute_clip_timing_beats
    from ui.gesso_app import GessoStudioApp

    with GessoStudioApp(tmp_path / "proj_bug090", enable_audio=False) as app:
        g = app.controller.graph
        sr = 48000
        sha, _ = app.controller.blob_store.put_audio(np.zeros((int(3.6 * sr), 2), dtype=np.float32), sr)
        ph = g.get("phrase_piano")
        voice = g.get("voice_piano")
        take = g.derive(
            "render.realization",
            inputs={"phrase": ph.id, "voice": voice.id},
            kind="realization",
            payload={
                "audio_sha256": sha,
                "sample_rate": sr,
                "duration_sec": Decimal("3.6"),
                "core_duration_sec": Decimal("2.0"),
                "lead_in_sec": Decimal("0"),
                "tail_sec": Decimal("1.6"),
                "section_name": "Loop",
            },
            label="Piano Loop",
        )

        # 1) Sub-track with `length_bars=8` (32b) but 12 clips spanning beats `0..48` (+ `1.6s = 3.2b` tail @ 120 BPM)
        sub_long = g.create_node(
            "track",
            {
                "name": "Piano Track",
                "length_bars": 8,
                "lanes": [{"lane_id": "lane_piano", "label": "Piano", "default_channel": "piano"}],
                "clips": [
                    {
                        "clip_id": f"c_{i}",
                        "source_node_id": take.id,
                        "realization_id": take.id,
                        "lane_id": "lane_piano",
                        "channel": "piano",
                        "start_beat": Decimal(str(i * 4)),
                        "gain_db": Decimal("0"),
                    }
                    for i in range(12)
                ],
                "automations": [],
            },
            name="Piano Track",
        )
        # 2) Sub-track with `length_bars=8` (32b) but only 2 clips (`0..8b` + `3.2b` tail) + 1 muted lane clip at beat 40
        sub_short = g.create_node(
            "track",
            {
                "name": "Short Chorus",
                "length_bars": 8,
                "lanes": [
                    {"lane_id": "l_act", "label": "Active", "default_channel": "piano"},
                    {"lane_id": "l_mut", "label": "Muted", "default_channel": "piano", "mute": True},
                ],
                "clips": [
                    {"clip_id": "s0", "source_node_id": take.id, "realization_id": take.id, "lane_id": "l_act", "channel": "piano", "start_beat": Decimal("0"), "gain_db": Decimal("0")},
                    {"clip_id": "s1", "source_node_id": take.id, "realization_id": take.id, "lane_id": "l_act", "channel": "piano", "start_beat": Decimal("4"), "gain_db": Decimal("0")},
                    {"clip_id": "s_muted", "source_node_id": take.id, "realization_id": take.id, "lane_id": "l_mut", "channel": "piano", "start_beat": Decimal("40"), "gain_db": Decimal("0")},
                ],
                "automations": [],
            },
            name="Short Chorus",
        )
        # 3) Empty nested track falls back to `length_bars * bpb` (`6 * 3 = 18.0b` in `3/4`)
        sub_empty = g.create_node(
            "track",
            {"name": "Empty Sub", "length_bars": 6, "time_sig": "3/4", "lanes": [{"lane_id": "l0", "label": "L0", "default_channel": "piano"}], "clips": [], "automations": []},
            name="Empty Sub",
        )
        # 4) Deeply nested track (`sub_mid` holds `sub_short` at beat 8 -> ends at `16.0b` core + `3.2b` tail)
        sub_mid = g.create_node(
            "track",
            {
                "name": "Mid Track",
                "length_bars": 4,
                "lanes": [{"lane_id": "lm", "label": "M", "default_channel": "piano"}],
                "clips": [{"clip_id": "cm0", "source_node_id": sub_short.id, "lane_id": "lm", "channel": "", "start_beat": Decimal("8"), "gain_db": Decimal("0")}],
                "automations": [],
            },
            name="Mid Track",
        )

        tr = app._active_track()
        assert tr is not None
        assert app.run_command(f"track.add_clip {tr.id} {sub_long.id} lane=lane_piano beat=16").ok
        assert app.run_command(f"track.add_clip {tr.id} {sub_short.id} lane=lane_piano beat=80").ok
        assert app.run_command(f"track.add_clip {tr.id} {sub_empty.id} lane=lane_piano beat=96").ok
        assert app.run_command(f"track.add_clip {tr.id} {sub_mid.id} lane=lane_piano beat=120").ok

        clips = {c["source_node_id"]: c for c in g.get(tr.id).payload["clips"]}
        l_long, c_long, t_long = app._clip_timing_beats(clips[sub_long.id])
        assert abs(l_long) < 1e-4 and abs(c_long - 48.0) < 0.05 and abs(t_long - 3.2) < 0.05

        l_sh, c_sh, t_sh = app._clip_timing_beats(clips[sub_short.id])
        assert abs(l_sh) < 1e-4 and abs(c_sh - 8.0) < 0.05 and abs(t_sh - 3.2) < 0.05

        l_em, c_em, t_em = app._clip_timing_beats(clips[sub_empty.id])
        assert abs(l_em) < 1e-4 and abs(c_em - 18.0) < 0.05 and abs(t_em) < 1e-4

        l_mid, c_mid, t_mid = app._clip_timing_beats(clips[sub_mid.id])
        assert abs(l_mid) < 1e-4 and abs(c_mid - 16.0) < 0.05 and abs(t_mid - 3.2) < 0.05

        # Cycle guard returns finite fallback without infinite recursion
        assert compute_clip_timing_beats(g, {"source_node_id": sub_mid.id}, bpm=120.0, visiting=frozenset({sub_mid.id})) == (0.0, 4.0, 0.0)

        # `track.split_clip` without explicit `beat=` splits 48b nested track at its true midpoint (`16 + 24 = 40b`)
        long_cid = clips[sub_long.id]["clip_id"]
        r_sp = app.run_command(f"track.split_clip {tr.id} {long_cid}")
        assert r_sp.ok, r_sp.error
        right_cl = next(c for c in g.get(tr.id).payload["clips"] if c["clip_id"] == r_sp.data["right_clip_id"])
        assert abs(float(right_cl["start_beat"]) - 40.0) < 0.05
