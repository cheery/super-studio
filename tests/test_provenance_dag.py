"""Offline unit tests for `core/` Provenance-First Extensible DAG (Spec 001).

Graduates every POS-01..POS-06 and NEG-01..NEG-04 worked example from `specs/001-provenance-dag.md`.
"""
from __future__ import annotations

from decimal import Decimal
from pathlib import Path

import pytest

from core import (
    CycleError,
    Derivation,
    EmptyLyricsError,
    ImmutableNodeError,
    InvalidThawError,
    KindSpec,
    MissingNodeError,
    PayloadValidationError,
    ProvenanceGraph,
    ThawOrigin,
    UnknownNodeKindError,
    canonical_decimal_str,
    default_kind_registry,
)


def _sample_phrase(name: str = "piano_motif", *, lyrics_text: str = "", notes: list[dict] | None = None) -> dict:
    return {
        "name": name,
        "length_bars": 8,
        "notes": notes
        if notes is not None
        else [
            {"start_beat": 0, "dur_beats": 1, "pitch": 61, "velocity": 90},
            {"start_beat": 1, "dur_beats": 1, "pitch": 65, "velocity": 92},
            {"start_beat": 2, "dur_beats": 2, "pitch": 68, "velocity": 96},
        ],
        "lyrics_text": lyrics_text,
        "language": "fi",
    }


def _sample_voice(name: str, *, role: str = "instrument", model_ref: str = "stage2_turbo_super") -> dict:
    return {
        "name": name,
        "role": role,
        "caption": "warm felt piano" if role == "instrument" else "clear Finnish female indie vocal",
        "engine_id": "acestep",
        "model_ref": model_ref,
        "default_params": {"steps": 8 if role == "instrument" else 32},
    }


def _sample_realization(sha: str = "a" * 64, *, section_name: str = "Intro") -> dict:
    return {
        "audio_sha256": sha,
        "sample_rate": 48000,
        "duration_sec": Decimal("16.00"),
        "section_name": section_name,
        "metrics": {"oct_fold": Decimal("0.94")},
    }


# ---------------------------------------------------------------------------
# POS-01: Motif Reuse + Transitive Stale Propagation + Primitive Nodes
# ---------------------------------------------------------------------------


def test_pos01_motif_reuse_transitive_stale_and_primitive_decimal_text() -> None:
    g = ProvenanceGraph()

    bpm = g.create_node("decimal", {"value": Decimal("120.00"), "unit": "bpm"}, node_id="bpm")
    assert bpm.as_decimal() == Decimal("120")
    assert canonical_decimal_str(Decimal("-0.0")) == "0"
    assert canonical_decimal_str(Decimal("0.8200")) == "0.82"

    lyrics_txt = g.create_node("text", {"value": "auto on punainen", "language": "fi", "role": "lyrics"})
    assert lyrics_txt.as_text() == "auto on punainen"

    motif = g.create_node("phrase", _sample_phrase("piano_motif"), node_id="piano_motif")
    bass_phrase = g.create_node("phrase", _sample_phrase("bass_line"), node_id="bass_line")
    piano_voice = g.create_node("voice", _sample_voice("felt_piano", role="instrument"), node_id="felt_piano")
    bass_voice = g.create_node("voice", _sample_voice("warm_bass", role="instrument"), node_id="warm_bass")

    r_intro = g.derive(
        "acestep.render",
        inputs={"phrase": motif.id, "voice": piano_voice.id, "bpm": bpm.id},
        kind="realization",
        payload=_sample_realization("1" * 64, section_name="Intro"),
        params={"seed": 42},
        node_id="r_intro",
    )
    r_outro = g.derive(
        "acestep.render",
        inputs={"phrase": motif.id, "voice": piano_voice.id, "bpm": bpm.id},
        kind="realization",
        payload=_sample_realization("2" * 64, section_name="Outro"),
        params={"seed": 99},
        node_id="r_outro",
    )
    r_bass = g.derive(
        "acestep.render",
        inputs={"phrase": bass_phrase.id, "voice": bass_voice.id, "bpm": bpm.id},
        kind="realization",
        payload=_sample_realization("3" * 64, section_name="Intro"),
        params={"seed": 7},
        node_id="r_bass",
    )
    # Transitive downstream derivation depending on r_intro
    r_master = g.derive(
        "mix.render",
        inputs={"stems": [r_intro.id, r_bass.id]},
        kind="realization",
        payload=_sample_realization("4" * 64, section_name="Master"),
        node_id="r_master",
    )

    assert not g.is_stale(r_intro.id)
    assert not g.is_stale(r_outro.id)
    assert not g.is_stale(r_bass.id)
    assert not g.is_stale(r_master.id)

    # Updating Decimal("120.00") -> Decimal("120") has identical canonical content_hash -> zero false staleness!
    old_bpm_hash = bpm.content_hash
    bpm_same = g.update_node(bpm.id, {"value": "120", "unit": "bpm"})
    assert bpm_same.content_hash == old_bpm_hash
    assert g.stale_nodes() == ()

    # Updating non-semantic UI metadata never causes staleness!
    g.set_metadata(motif.id, {"x": 140, "y": 220})
    assert g.stale_nodes() == ()

    # Edit 1 note in piano_motif -> r_intro, r_outro, AND transitive r_master become stale; r_bass stays clean!
    edited_payload = motif.payload_copy()
    edited_payload["notes"][0]["pitch"] = 63
    g.update_node(motif.id, edited_payload)

    assert g.is_stale(r_intro.id) is True
    assert g.is_stale(r_outro.id) is True
    assert g.is_stale(r_master.id) is True
    assert g.is_stale(r_bass.id) is False
    # Historical audio hashes remain untouched
    assert g.get(r_intro.id).payload["audio_sha256"] == "1" * 64


# ---------------------------------------------------------------------------
# POS-02: Multi-Output Idempotent Derivation
# ---------------------------------------------------------------------------


def test_pos02_multi_output_idempotent_derivation() -> None:
    g = ProvenanceGraph()
    prompt = g.create_node("text", "haikea ilta-indie pianolla", node_id="prompt")

    out1 = g.derive_many(
        "compose.idea",
        inputs={"prompt": prompt.id},
        outputs={
            "melody": ("phrase", _sample_phrase("ai_melody", lyrics_text="hiljainen huone")),
            "bpm": ("decimal", {"value": "128", "unit": "bpm"}),
            "title": ("text", {"value": "Yö", "language": "fi"}),
        },
        params={"temperature": Decimal("0.7")},
    )
    assert set(out1.keys()) == {"melody", "bpm", "title"}
    assert all(n.is_derived and n.is_immutable for n in out1.values())

    # Siblings share invocation_hash but have distinct output_key & recipe_hash
    inv_hashes = {n.origin.invocation_hash for n in out1.values() if isinstance(n.origin, Derivation)}
    rec_hashes = {n.origin.recipe_hash for n in out1.values() if isinstance(n.origin, Derivation)}
    assert len(inv_hashes) == 1
    assert len(rec_hashes) == 3
    assert {n.id for n in g.sibling_outputs(out1["melody"].id)} == {n.id for n in out1.values()}

    node_count_before = len(g)
    # Idempotent re-call returns exact same nodes and adds zero duplicates or undo steps
    out2 = g.derive_many(
        "compose.idea",
        inputs={"prompt": prompt.id},
        outputs={
            "melody": ("phrase", _sample_phrase("ai_melody", lyrics_text="hiljainen huone")),
            "bpm": ("decimal", {"value": Decimal("128.00"), "unit": "bpm"}),
            "title": ("text", {"value": "Yö", "language": "fi"}),
        },
        params={"temperature": Decimal("0.70")},
    )
    assert len(g) == node_count_before
    assert {k: v.id for k, v in out2.items()} == {k: v.id for k, v in out1.items()}

    # Single-output derive() is also idempotent
    single1 = g.derive("finnish.count", inputs={"title": out1["title"].id}, kind="decimal", payload=1)
    single2 = g.derive("finnish.count", inputs={"title": out1["title"].id}, kind="decimal", payload=1)
    assert single1.id == single2.id


# ---------------------------------------------------------------------------
# POS-03: Immutability + Thaw + Edit + Detach Origin
# ---------------------------------------------------------------------------


def test_pos03_immutability_thaw_edit_and_detach_origin() -> None:
    g = ProvenanceGraph()
    prompt = g.create_node("text", "barokki-katkarapu", node_id="prompt")
    derived_melody = g.derive(
        "compose.melody",
        inputs={"prompt": prompt.id},
        kind="phrase",
        payload=_sample_phrase("generated_melody", lyrics_text="katkarapu ui"),
        label="AI Melody",
    )

    # Derived node cannot be mutated directly
    with pytest.raises(ImmutableNodeError):
        g.update_node(derived_melody.id, _sample_phrase("hacked"))

    # Thaw creates an editable copy with a detachable ThawOrigin
    editable = g.thaw(derived_melody.id)
    assert editable.id != derived_melody.id
    assert editable.is_editable is True
    assert editable.is_thawed is True
    assert isinstance(editable.origin, ThawOrigin)
    assert editable.origin.source_node_id == derived_melody.id
    assert editable.origin.source_content_hash == derived_melody.content_hash
    assert g.is_thaw_source_changed(editable.id) is False

    # Edit thawed copy freely while original derived node stays untouched
    p = editable.payload_copy()
    p["notes"][0]["pitch"] = 72
    edited = g.update_node(editable.id, p)
    assert edited.payload["notes"][0]["pitch"] == 72
    assert g.get(derived_melody.id).payload["notes"][0]["pitch"] == 61
    assert isinstance(edited.origin, ThawOrigin)

    # Editing upstream prompt makes derived_melody stale -> informational thaw source hint flips True
    g.update_node(prompt.id, "barokki-katkarapu v2")
    assert g.is_stale(derived_melody.id) is True
    assert g.is_thaw_source_changed(editable.id) is True

    # Detach ThawOrigin -> becomes standalone source node (origin=None), undoable!
    detached = g.detach_thaw_origin(editable.id)
    assert detached.origin is None
    assert detached.is_thawed is False
    assert detached.is_editable is True

    assert g.undo() is True
    assert isinstance(g.get(editable.id).origin, ThawOrigin)


# ---------------------------------------------------------------------------
# POS-04: 1-Click Model Upgrade / Fork
# ---------------------------------------------------------------------------


def test_pos04_one_click_model_upgrade_fork() -> None:
    g = ProvenanceGraph()
    song = g.create_node(
        "song_map",
        {"bpm": 120, "key": "C# major", "sections": [{"name": "Chorus", "start_bar": 0, "end_bar": 8, "chords": ["C#"]}]},
        node_id="song",
    )
    phrase = g.create_node("phrase", _sample_phrase("chorus_vox", lyrics_text="hiljainen huone"), node_id="phrase")
    v_stage5 = g.create_node(
        "voice", _sample_voice("fi_stage5", role="vocal", model_ref="stage5_fi_vocal_xl"), node_id="v_s5"
    )
    v_svs2 = g.create_node(
        "voice", _sample_voice("fi_svs2", role="vocal", model_ref="fi_svs_80m_v1"), node_id="v_svs2"
    )

    r_stage5 = g.derive(
        "vocal.render",
        inputs={"song_map": song.id, "phrase": phrase.id, "voice": v_stage5.id},
        kind="realization",
        payload=_sample_realization("a" * 64, section_name="Chorus"),
        params={"seed": 11},
        node_id="r_chorus_s5",
    )
    r_svs2 = g.fork_derivation(
        r_stage5.id,
        payload=_sample_realization("b" * 64, section_name="Chorus"),
        input_overrides={"voice": v_svs2.id},
        node_id="r_chorus_svs2",
    )

    assert r_svs2.id != r_stage5.id
    assert isinstance(r_svs2.origin, Derivation)
    assert r_svs2.origin.inputs["phrase"] == (phrase.id,)
    assert r_svs2.origin.inputs["voice"] == (v_svs2.id,)
    # Original take preserved intact for A/B comparison
    assert g.get(r_stage5.id).payload["audio_sha256"] == "a" * 64
    assert g.get(r_svs2.id).payload["audio_sha256"] == "b" * 64


# ---------------------------------------------------------------------------
# POS-05: Undo/Redo + Atomic JSON Persistence + Recompute Stale
# ---------------------------------------------------------------------------


def test_pos05_undo_redo_recompute_and_atomic_json_roundtrip(tmp_path: Path) -> None:
    g = ProvenanceGraph()
    bpm = g.create_node("decimal", {"value": Decimal("124.5"), "unit": "bpm"}, node_id="bpm")
    phrase = g.create_node("phrase", _sample_phrase("lead"), node_id="lead")
    voice = g.create_node("voice", _sample_voice("synth", role="instrument"), node_id="synth")
    render = g.derive(
        "acestep.render",
        inputs={"phrase": phrase.id, "voice": voice.id, "bpm": bpm.id},
        kind="realization",
        payload=_sample_realization("c" * 64),
        node_id="r_lead",
    )
    thawed = g.thaw(render.id, new_node_id="r_lead_copy")

    orig_hash = phrase.content_hash
    p2 = phrase.payload_copy()
    p2["notes"][0]["pitch"] = 66
    g.update_node(phrase.id, p2)
    assert g.is_stale(render.id) is True

    # Undo restores exact hash and clears stale
    assert g.undo() is True
    assert g.get(phrase.id).content_hash == orig_hash
    assert g.is_stale(render.id) is False

    # Redo restores staleness
    assert g.redo() is True
    assert g.is_stale(render.id) is True

    # Atomic JSON save + reload preserves Decimals, Derivations, ThawOrigins, and stale flags identically
    save_path = tmp_path / "project.superstudio.json"
    g.save_json(save_path)
    loaded = ProvenanceGraph.load_json(save_path)

    assert loaded.get("bpm").as_decimal() == Decimal("124.5")
    assert loaded.is_stale("r_lead") is True
    assert isinstance(loaded.get(thawed.id).origin, ThawOrigin)
    assert loaded.get(thawed.id).origin.source_node_id == "r_lead"

    # Recompute stale refreshes recipe_hash and clears staleness; second call is an idempotent no-op
    refreshed = loaded.recompute_stale("r_lead", _sample_realization("d" * 64))
    assert loaded.is_stale("r_lead") is False
    assert refreshed.payload["audio_sha256"] == "d" * 64
    again = loaded.recompute_stale("r_lead", _sample_realization("e" * 64))
    assert again.payload["audio_sha256"] == "d" * 64


# ---------------------------------------------------------------------------
# POS-06: Runtime Extensibility (Custom Node Kind)
# ---------------------------------------------------------------------------


def test_pos06_runtime_custom_node_kind(tmp_path: Path) -> None:
    reg = default_kind_registry()
    reg.register(
        KindSpec(
            name="chord_chart",
            normalizer=lambda d: {"bars": [str(x) for x in d["bars"]]},
            description="Custom bar-by-bar chord chart",
        )
    )
    g = ProvenanceGraph(registry=reg)
    seed_txt = g.create_node("text", "melancholic minor", node_id="mood")
    chart = g.derive(
        "harmony.generate",
        inputs={"mood": seed_txt.id},
        kind="chord_chart",
        payload={"bars": ["C#m", "A", "E", "B"]},
        node_id="chords_1",
    )
    thawed = g.thaw(chart.id, new_node_id="chords_edit")
    g.update_node(thawed.id, {"bars": ["C#m", "A", "E", "G#7"]})

    out = tmp_path / "custom.json"
    g.save_json(out)
    loaded = ProvenanceGraph.load_json(out, registry=reg)
    assert loaded.get("chords_edit").payload["bars"][-1] == "G#7"

    with pytest.raises(UnknownNodeKindError):
        ProvenanceGraph().create_node("chord_chart", {"bars": ["C"]})


# ---------------------------------------------------------------------------
# NEG-01..NEG-04: Cycle, Missing Upstream, Empty Vocal Lyrics, Invalid Mutations
# ---------------------------------------------------------------------------


def test_neg01_cycle_rejection_leaves_graph_unchanged() -> None:
    g = ProvenanceGraph()
    a = g.create_node("text", "A", node_id="A")
    b = g.derive("step", inputs={"in": a.id}, kind="text", payload="B", node_id="B")

    # Self-loop A -> A rejected
    with pytest.raises(CycleError):
        g.derive("step", inputs={"in": "X"}, kind="text", payload="X", node_id="X")
    assert "X" not in g

    # Multi-hop cycle A -> B -> A rejected without mutating A or B
    with pytest.raises(CycleError):
        g.derive("step", inputs={"in": b.id}, kind="text", payload="A_loop", node_id="A")
    assert g.get("A").as_text() == "A"
    assert g.get("B").as_text() == "B"

    # Deserializing a cyclic JSON graph also raises CycleError
    cyclic_dict = {
        "schema_version": "super-studio-dag-v1",
        "counter": 2,
        "nodes": [
            {
                "id": "n1",
                "kind": "text",
                "payload": {"value": "1", "language": "", "role": ""},
                "content_hash": "x",
                "origin": {
                    "type": "derivation",
                    "command": "c",
                    "inputs": {"prev": ["n2"]},
                    "output_key": "out",
                    "params": {},
                    "recipe_hash": "r1",
                    "invocation_hash": "i1",
                },
            },
            {
                "id": "n2",
                "kind": "text",
                "payload": {"value": "2", "language": "", "role": ""},
                "content_hash": "y",
                "origin": {
                    "type": "derivation",
                    "command": "c",
                    "inputs": {"prev": ["n1"]},
                    "output_key": "out",
                    "params": {},
                    "recipe_hash": "r2",
                    "invocation_hash": "i2",
                },
            },
        ],
    }
    with pytest.raises(CycleError):
        ProvenanceGraph.from_dict(cyclic_dict)


def test_neg02_missing_upstream_reference_rejected() -> None:
    g = ProvenanceGraph()
    with pytest.raises(MissingNodeError):
        g.derive("acestep.render", inputs={"phrase": "does_not_exist"}, kind="realization", payload=_sample_realization())
    assert len(g) == 0


def test_neg03_orphan_vocal_lyrics_rejected_and_text_node_lyrics_accepted() -> None:
    g = ProvenanceGraph()
    empty_phrase = g.create_node("phrase", _sample_phrase("melody_only", lyrics_text=""), node_id="p_empty")
    vocal_voice = g.create_node("voice", _sample_voice("fi_vox", role="vocal"), node_id="v_vox")

    # Vocal realization with empty phrase lyrics and no lyrics Text node -> rejected!
    with pytest.raises(EmptyLyricsError):
        g.derive(
            "acestep.render",
            inputs={"phrase": empty_phrase.id, "voice": vocal_voice.id},
            kind="realization",
            payload=_sample_realization(),
        )

    # Wiring a canonical Text lyrics node satisfies INV-6!
    lyrics_node = g.create_node("text", {"value": "yöhön lentää", "language": "fi", "role": "lyrics"}, node_id="lyr")
    ok_from_text = g.derive(
        "acestep.render",
        inputs={"phrase": empty_phrase.id, "voice": vocal_voice.id, "lyrics": lyrics_node.id},
        kind="realization",
        payload=_sample_realization("f" * 64),
    )
    assert ok_from_text.is_derived is True

    # Syllable-level lyrics on Phrase notes also satisfy INV-6!
    syl_phrase = g.create_node(
        "phrase",
        _sample_phrase(
            "syl_only",
            lyrics_text="",
            notes=[{"start_beat": 0, "dur_beats": 1, "pitch": 61, "velocity": 90, "syllable": "yö"}],
        ),
    )
    ok_from_syl = g.derive(
        "acestep.render",
        inputs={"phrase": syl_phrase.id, "voice": vocal_voice.id},
        kind="realization",
        payload=_sample_realization("e" * 64),
    )
    assert ok_from_syl.is_derived is True


def test_neg04_invalid_mutations_and_validation_errors() -> None:
    g = ProvenanceGraph()
    src = g.create_node("text", "hello", node_id="src")
    der = g.derive("upper", inputs={"in": src.id}, kind="text", payload="HELLO", node_id="der")

    with pytest.raises(ImmutableNodeError):
        g.update_node(der.id, "MODIFIED")
    with pytest.raises(InvalidThawError):
        g.detach_thaw_origin(src.id)
    with pytest.raises(InvalidThawError):
        g.detach_thaw_origin(der.id)
    with pytest.raises(PayloadValidationError):
        g.create_node("decimal", float("nan"))
    with pytest.raises(PayloadValidationError):
        g.create_node("decimal", True)
