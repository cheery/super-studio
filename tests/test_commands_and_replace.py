"""Tests for `core/` `replace_node`, live derivations, and `ui/commands.py` (`SPEC-015` Examples 1–3)."""
from __future__ import annotations

from decimal import Decimal
from pathlib import Path

import pytest

from core import CycleError, PayloadValidationError, ProvenanceGraph
from engine.runner import StudioRunner
from engine.store import AudioBlobStore
from ui.commands import CommandBus, format_command, parse_command
from ui.server import StudioApp


def test_spec015_example_1_replace_node_mutable_to_derived_and_stale_propagation(tmp_path: Path) -> None:
    """POS Example 1: Replacing mutable `#project.bpm` with a derived `Decimal` rewires tags + downstream & flips STALE."""
    g = ProvenanceGraph()
    store = AudioBlobStore(tmp_path / "audio")
    runner = StudioRunner(store)

    bpm = g.create_node("decimal", {"value": Decimal("120"), "unit": "bpm"}, node_id="bpm", name="Tempo")
    g.bind_tag("project.bpm", bpm.id)
    phrase = g.create_node(
        "phrase",
        {
            "name": "Motif",
            "length_bars": 2,
            "notes": [{"start_beat": 0, "dur_beats": 1, "pitch": 69, "velocity": 96}],
            "lyrics_text": "",
            "language": "fi",
        },
        node_id="p1",
        name="Motif",
    )
    voice = g.create_node(
        "voice",
        {"name": "Guide", "role": "instrument", "engine_id": "guide_synth", "caption": ""},
        node_id="v1",
        name="Guide",
    )
    # Derive downstream realization depending on `bpm` (pure-Python, zero soundfile dependency)
    real = g.derive(
        "audio.render.guide_synth",
        inputs={"phrase": phrase.id, "voice": voice.id, "bpm": bpm.id},
        kind="realization",
        payload={
            "audio_sha256": "0" * 64,
            "sample_rate": 48000,
            "duration_sec": Decimal("4.0"),
            "section_name": "Motif",
            "metrics": {"engine_id": "guide_synth"},
        },
        output_key="audio",
    )
    real_id = real.id
    assert g.is_stale(real_id) is False

    # Independent base decimal -> live derived half-time BPM (60)
    base_bpm = g.create_node("decimal", {"value": Decimal("120"), "unit": "bpm"}, node_id="base_bpm", name="Base BPM")
    bpm_half = runner.derive_decimal_transform(g, base_bpm.id, op="scale", factor=Decimal("0.5"))
    assert bpm_half.is_derived
    assert bpm_half.as_decimal() == Decimal("60")

    # Replace mutable `bpm` with derived `bpm_half`!
    g.replace_node(bpm.id, bpm_half.id)
    assert g.resolve_tag("project.bpm").id == bpm_half.id
    assert g.resolve_tag("project.bpm").is_derived is True
    assert g.get(real_id).origin.inputs["bpm"] == (bpm_half.id,)  # type: ignore[union-attr]
    # Downstream realization automatically flipped STALE cleanly!
    assert g.is_stale(real_id) is True

    # Editing `base_bpm` (120 -> 140) makes `bpm_half` stale, and `recompute_node` updates it to 70!
    g.update_node(base_bpm.id, {"value": Decimal("140"), "unit": "bpm"})
    assert g.is_stale(bpm_half.id) is True
    rep = runner.recompute_node(g, bpm_half.id)
    assert bpm_half.id in rep.refreshed_ids
    assert g.get(bpm_half.id).as_decimal() == Decimal("70")

    # Undo back to before `replace_node` restores exact pre-replace mutable wiring cleanly!
    assert g.undo() is True  # undo recompute
    assert g.undo() is True  # undo base_bpm update
    assert g.undo() is True  # undo replace_node
    assert g.resolve_tag("project.bpm").id == bpm.id
    assert g.get(real_id).origin.inputs["bpm"] == (bpm.id,)  # type: ignore[union-attr]
    assert g.is_stale(real_id) is False


def test_spec015_example_2_neg_replace_node_rejects_cycles_and_kind_mismatch(tmp_path: Path) -> None:
    """NEG Example 2: `replace_node` rejects self/ancestor cycles (`CycleError`) & kind mismatch (`PayloadValidationError`)."""
    g = ProvenanceGraph()
    store = AudioBlobStore(tmp_path / "audio")
    runner = StudioRunner(store)

    bpm = g.create_node("decimal", {"value": Decimal("120"), "unit": "bpm"}, node_id="bpm", name="Tempo")
    key = g.create_node("text", {"value": "C# major", "language": "", "role": "key"}, node_id="key", name="Key")
    g.bind_tag("project.bpm", bpm.id)
    g.bind_tag("project.key", key.id)

    # Derive `bpm_half` directly from `bpm`
    bpm_half = runner.derive_decimal_transform(g, bpm.id, op="scale", factor=Decimal("0.5"))
    snapshot_before = g.to_dict()

    # Raw `replace_node(bpm, bpm_half)` would rewrite `bpm_half`'s own input to itself -> MUST raise CycleError!
    with pytest.raises(CycleError):
        g.replace_node(bpm.id, bpm_half.id)
    # Graph is 100% unmodified after rejected cycle!
    assert g.to_dict() == snapshot_before

    # Kind mismatch (`decimal` vs `text`) MUST raise PayloadValidationError cleanly!
    with pytest.raises(PayloadValidationError):
        g.replace_node(bpm.id, key.id)
    assert g.to_dict() == snapshot_before


def test_spec015_example_3_command_language_transcript_export_and_deterministic_replay(tmp_path: Path) -> None:
    """POS Example 3: CommandBus executes commands, exports `.ss` transcript, and replays deterministically on fresh project."""
    # Round-trip parser check with multiline Finnish text & spaces
    line = format_command("lyrics.set", "phrase_vocal", "[Chorus]\nTähti kuusen latvassa")
    parsed = parse_command(line)
    assert parsed.verb == "lyrics.set"
    assert parsed.args == ("phrase_vocal", "[Chorus]\nTähti kuusen latvassa")

    app1 = StudioApp(tmp_path / "proj_a")
    bus1 = CommandBus(app1)

    res_create = bus1.execute('phrase.create name="Revontulet" bars=4')
    assert res_create.ok
    pid = str(res_create.data["node"]["id"])

    assert bus1.execute(f"note.add {pid} beat=0 dur=0.5 pitch=69 vel=96").ok
    assert bus1.execute(f"note.add {pid} beat=1 dur=1.0 pitch=73 vel=92").ok
    assert bus1.execute(f"note.resize {pid} idx=0 dur=1.5").ok
    assert bus1.execute(format_command("lyrics.set", pid, "[Chorus]\nRevontulet yössä")).ok
    res_tr = bus1.execute(f"phrase.transpose {pid} semitones=-12 replace_id={pid}")
    assert res_tr.ok
    transposed_id = str(res_tr.data["node"]["id"])
    assert bus1.execute(f"key.detect {transposed_id} bind=true").ok

    # Verify live derived transposition and recompute on source edit
    tr_node = app1.graph.get(transposed_id)
    assert tr_node.is_derived
    assert [int(n["pitch"]) for n in tr_node.payload["notes"]] == [57, 61]
    assert float(tr_node.payload["notes"][0]["dur_beats"]) == pytest.approx(1.5)

    transcript = bus1.export_transcript()
    assert "# Super Studio Command Transcript (.ss)" in transcript
    assert "phrase.create" in transcript
    assert "phrase.transpose" in transcript

    # Replay the exact `.ss` transcript on a brand-new project -> identical DAG state!
    app2 = StudioApp(tmp_path / "proj_b")
    bus2 = CommandBus(app2)
    results = bus2.replay(transcript)
    assert all(r.ok for r in results)

    replayed_tr = app2.graph.get(transposed_id)
    assert replayed_tr.is_derived
    assert [int(n["pitch"]) for n in replayed_tr.payload["notes"]] == [57, 61]
    assert float(replayed_tr.payload["notes"][0]["dur_beats"]) == pytest.approx(1.5)
    assert "Revontulet yössä" in replayed_tr.payload["lyrics_text"]
    assert app2.graph.resolve_tag("project.key").as_text() == app1.graph.resolve_tag("project.key").as_text()
