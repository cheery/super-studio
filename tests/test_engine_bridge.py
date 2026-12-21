"""Offline unit tests for Named DAG Tags, AudioEngine protocol, AceStepEngine & StudioRunner (Spec 003)."""
from __future__ import annotations

import json
import shutil
from decimal import Decimal
from pathlib import Path

import pytest

from core import EmptyLyricsError, MissingNodeError, ProvenanceGraph
from engine.acestep_bridge import AceStepEngine
from engine.protocol import GuideSynthEngine, RenderRequest, RenderResult
from engine.runner import StudioRunner
from engine.store import AudioBlobStore


def _make_fake_lora_pack(pack_dir: Path) -> None:
    s5 = pack_dir / "stage5_fi_vocal_xl"
    (s5 / "lyric_encoder_lora").mkdir(parents=True)
    (s5 / "adapter_config.json").write_text(json.dumps({"base_model_name_or_path": "acestep-v15-xl-base"}), encoding="utf-8")
    (s5 / "lyric_encoder_lora" / "adapter_config.json").write_text(json.dumps({"peft_type": "LORA"}), encoding="utf-8")

    xl_inst = pack_dir / "stage2_xl_super"
    xl_inst.mkdir(parents=True)
    (xl_inst / "adapter_config.json").write_text(json.dumps({"base_model_name_or_path": "acestep-v15-xl-base"}), encoding="utf-8")

    turbo = pack_dir / "stage2_turbo_super"
    turbo.mkdir(parents=True)
    (turbo / "adapter_config.json").write_text(json.dumps({"base_model_name_or_path": "acestep-v15-turbo"}), encoding="utf-8")

    reg = {
        "schema_version": "super-studio-loras-v1",
        "license": "cc-by-nc-sa-4.0",
        "adapters": {
            "stage5_fi_vocal_xl": {
                "role": "vocal",
                "base_model": "acestep-v15-xl-base",
                "languages": ["fi", "en"],
                "has_lyric_encoder_lora": True,
                "recommended_params": {
                    "steps": 32,
                    "guidance_scale": 2.6,
                    "decoder_scale": 0.82,
                    "lyric_lora_scale": 1.0,
                    "default_tag": "[Chorus]",
                    "spoken_decoder_scale": 0.70,
                    "spoken_guidance_scale": 2.4,
                    "use_adg": True,
                    "shift": 3.0,
                },
            },
            "stage2_xl_super": {
                "role": "instrument",
                "base_model": "acestep-v15-xl-base",
                "languages": [],
                "has_lyric_encoder_lora": False,
                "recommended_params": {
                    "steps": 24,
                    "guidance_scale": 2.0,
                    "decoder_scale": 1.0,
                    "use_adg": True,
                    "shift": 3.0,
                },
            },
            "stage2_turbo_super": {
                "role": "instrument",
                "base_model": "acestep-v15-turbo",
                "languages": [],
                "has_lyric_encoder_lora": False,
                "recommended_params": {
                    "steps": 8,
                    "guidance_scale": 1.0,
                    "decoder_scale": 1.0,
                    "use_adg": False,
                    "shift": 3.0,
                },
            },
        },
    }
    (pack_dir / "registry.json").write_text(json.dumps(reg), encoding="utf-8")


# ---------------------------------------------------------------------------
# POS-01: Named DAG Tags + Derived Key Binding + Undo + JSON Persistence
# ---------------------------------------------------------------------------


def test_pos01_named_dag_tags_derived_key_undo_and_json(tmp_path: Path) -> None:
    g = ProvenanceGraph()
    store = AudioBlobStore(tmp_path / "audio")
    runner = StudioRunner(store)

    bpm1 = g.create_node("decimal", {"value": Decimal("120"), "unit": "bpm"}, node_id="bpm_120")
    bpm2 = g.create_node("decimal", {"value": Decimal("128"), "unit": "bpm"}, node_id="bpm_128")
    g.bind_tag("project.bpm", bpm1.id)
    assert g.resolve_tag("project.bpm").as_decimal() == Decimal("120")
    assert g.tags_for_node(bpm1.id) == ("project.bpm",)

    # C# major melody -> detect_and_derive_key binds immutable `text` node to `project.key`
    phrase = g.create_node(
        "phrase",
        {
            "name": "piano_motif",
            "length_bars": 2,
            "notes": [
                {"start_beat": 0, "dur_beats": 1, "pitch": 68, "velocity": 96},
                {"start_beat": 1, "dur_beats": 1, "pitch": 66, "velocity": 96},
                {"start_beat": 2, "dur_beats": 1, "pitch": 65, "velocity": 96},
                {"start_beat": 3, "dur_beats": 1, "pitch": 61, "velocity": 96},
                {"start_beat": 4, "dur_beats": 1, "pitch": 63, "velocity": 96},
                {"start_beat": 5, "dur_beats": 1, "pitch": 65, "velocity": 96},
                {"start_beat": 6, "dur_beats": 1, "pitch": 60, "velocity": 96},
                {"start_beat": 7, "dur_beats": 1, "pitch": 61, "velocity": 96},
            ],
            "lyrics_text": "",
            "language": "fi",
        },
        node_id="piano_motif",
    )
    derived = runner.detect_and_derive_key(g, phrase.id, bind_project_key=True)
    assert derived["key"].is_derived is True
    assert g.resolve_tag("project.key").as_text() == "C# major"
    assert derived["in_scale_ratio"].as_decimal() == Decimal("1")

    # Rebind + Undo restores previous tag target cleanly
    g.bind_tag("project.bpm", bpm2.id)
    assert g.resolve_tag("project.bpm").id == bpm2.id
    assert g.undo() is True
    assert g.resolve_tag("project.bpm").id == bpm1.id

    # JSON round-trip preserves tags
    save_path = tmp_path / "tagged.json"
    g.save_json(save_path)
    loaded = ProvenanceGraph.load_json(save_path)
    assert loaded.list_tags() == {"project.bpm": "bpm_120", "project.key": derived["key"].id}
    assert loaded.resolve_tag("project.key").as_text() == "C# major"


# ---------------------------------------------------------------------------
# POS-02: DAG-Driven Offline Render + Pre-GPU Idempotent Cache Hit + Stale Propagation
# ---------------------------------------------------------------------------


class _CountingGuideEngine(GuideSynthEngine):
    engine_id = "counting_guide"

    def __init__(self) -> None:
        self.calls: int = 0

    def render(self, request: RenderRequest) -> RenderResult:
        self.calls += 1
        return super().render(request)


def test_pos02_runner_render_idempotent_cache_hit_and_bpm_tag_staleness(tmp_path: Path) -> None:
    g = ProvenanceGraph()
    store = AudioBlobStore(tmp_path / "audio")
    engine = _CountingGuideEngine()
    runner = StudioRunner(store, engines={engine.engine_id: engine})

    bpm = g.create_node("decimal", {"value": 120, "unit": "bpm"}, node_id="bpm")
    key = g.create_node("text", {"value": "C# major", "role": "key"}, node_id="key")
    g.bind_tag("project.bpm", bpm.id)
    g.bind_tag("project.key", key.id)

    phrase = g.create_node(
        "phrase",
        {
            "name": "melody",
            "length_bars": 1,
            "notes": [
                {"start_beat": 0, "dur_beats": 1, "pitch": 61, "velocity": 96},
                {"start_beat": 1, "dur_beats": 1, "pitch": 65, "velocity": 96},
                {"start_beat": 2, "dur_beats": 2, "pitch": 68, "velocity": 96},
            ],
            "lyrics_text": "",
            "language": "fi",
        },
        node_id="p1",
    )
    voice = g.create_node(
        "voice",
        {
            "name": "felt_piano",
            "role": "instrument",
            "caption": "warm felt piano",
            "engine_id": "counting_guide",
            "model_ref": "guide",
            "default_params": {},
        },
        node_id="v1",
    )

    ex1 = runner.render_realization(g, phrase.id, voice.id, seed=42)
    assert ex1.cache_hit is False
    assert engine.calls == 1
    assert ex1.audio_path.is_file()
    assert store.has(ex1.node.payload["audio_sha256"])
    assert not g.is_stale(ex1.node.id)

    # Identical second render hits pre-GPU idempotent cache (0 additional engine calls!)
    ex2 = runner.render_realization(g, phrase.id, voice.id, seed=42)
    assert ex2.cache_hit is True
    assert ex2.node.id == ex1.node.id
    assert engine.calls == 1

    # Editing the `Decimal` node tagged `project.bpm` marks the Realization stale automatically!
    g.update_node(bpm.id, {"value": 124, "unit": "bpm"})
    assert g.is_stale(ex1.node.id) is True


# ---------------------------------------------------------------------------
# POS-03: ACE-Step Bridge Enforces T01 ([Chorus]), T03 (Instrument vs Vocal), T04 (Overflow)
# ---------------------------------------------------------------------------


def test_pos03_acestep_bridge_enforces_traps_t01_t03_t04_and_metrics(tmp_path: Path) -> None:
    pack = tmp_path / "super-studio-loras"
    _make_fake_lora_pack(pack)

    captured_jobs: list[dict] = []

    def fake_executor(job: dict) -> dict:
        captured_jobs.append(job)
        # Copy the neutral guide audio directly as the simulated rendered output -> oct_fold ~ 1.0!
        shutil.copy2(job["guide_audio_path"], job["output_path"])
        return {"ok": True, "output_path": job["output_path"], "warm_hit": True, "gen_sec": 0.1, "device": "xpu"}

    acestep = AceStepEngine(search_roots=[pack], allow_download=False, executor=fake_executor)

    # 1) Vocal request without section tag -> T01 prepends `[Chorus]\n`, XL Stage 5 defaults applied
    vocal_req = RenderRequest(
        phrase_notes=(
            {"start_beat": 0, "dur_beats": 1, "pitch": 61, "velocity": 96},
            {"start_beat": 1, "dur_beats": 1, "pitch": 63, "velocity": 96},
            {"start_beat": 2, "dur_beats": 1, "pitch": 65, "velocity": 96},
            {"start_beat": 3, "dur_beats": 1, "pitch": 66, "velocity": 96},
            {"start_beat": 4, "dur_beats": 1, "pitch": 68, "velocity": 96},
        ),
        length_bars=2.0,
        bpm=120.0,
        key="C# major",
        voice_name="kaikukone_vox",
        voice_role="vocal",
        caption="clear Finnish female indie vocal",
        model_ref="",  # should default to stage5_fi_vocal_xl
        lyrics_text="Hiljainen huone",
        language="fi",
        seed=7,
    )
    vres = acestep.render(vocal_req)
    assert vres.model_ref == "stage5_fi_vocal_xl"
    assert vres.warnings == ()
    assert vres.metrics["oct_fold"] > 0.95
    assert vres.metrics["chroma_cosine"] > 0.95
    vjob = captured_jobs[-1]
    assert vjob["lyrics"].startswith("[Chorus]\n")
    assert vjob["config_path"] == "acestep-v15-xl-base"
    assert vjob["steps"] == 32
    assert vjob["guidance_scale"] == pytest.approx(2.6)
    assert vjob["lora_scale"] == pytest.approx(0.82)
    assert vjob["lyric_lora_scale"] == pytest.approx(1.0)

    # 2) Vocal request with syllable overflow -> T04 warning emitted
    overflow_req = RenderRequest(
        phrase_notes=({"start_beat": 0, "dur_beats": 1, "pitch": 61, "velocity": 96}, {"start_beat": 1, "dur_beats": 1, "pitch": 63, "velocity": 96}),
        length_bars=1.0,
        bpm=120.0,
        key="C# major",
        voice_name="kaikukone_vox",
        voice_role="vocal",
        caption="clear Finnish vocal",
        lyrics_text="Katkarapukonsertto kuoriäyriäinen",
        language="fi",
    )
    ores = acestep.render(overflow_req)
    assert ores.warnings and "Syllable overflow" in ores.warnings[0]

    # 3) Instrument request -> T03 picks `stage2_xl_super` (NEVER vocal LoRA!)
    inst_req = RenderRequest(
        phrase_notes=({"start_beat": 0, "dur_beats": 1, "pitch": 61, "velocity": 96},),
        length_bars=1.0,
        bpm=120.0,
        key="C# major",
        voice_name="acoustic_piano",
        voice_role="instrument",
        caption="solo acoustic grand piano, rich natural piano tone, clean studio recording, single instrument only",
        model_ref="",  # should default to stage2_xl_super, NOT stage5_fi_vocal_xl
    )
    ires = acestep.render(inst_req)
    assert ires.model_ref == "stage2_xl_super"
    ijob = captured_jobs[-1]
    assert ijob["lyrics"] == "[Instrumental]"
    assert ijob["steps"] == 24
    assert ijob["guidance_scale"] == pytest.approx(2.0)
    assert ijob["lora_scale"] == pytest.approx(1.0)


# ---------------------------------------------------------------------------
# NEG-01 & NEG-02: Dangling Tags & Empty Vocal Lyrics Rejected Pre-Engine
# ---------------------------------------------------------------------------


def test_neg01_dangling_tag_rejected() -> None:
    g = ProvenanceGraph()
    with pytest.raises(MissingNodeError):
        g.bind_tag("project.bpm", "nonexistent")

    bad_json = {"schema_version": "super-studio-dag-v1", "counter": 0, "tags": {"project.bpm": "ghost"}, "nodes": []}
    with pytest.raises(MissingNodeError):
        ProvenanceGraph.from_dict(bad_json)


def test_neg02_empty_vocal_lyrics_rejected_before_engine_call(tmp_path: Path) -> None:
    g = ProvenanceGraph()
    store = AudioBlobStore(tmp_path / "audio")
    engine = _CountingGuideEngine()
    runner = StudioRunner(store, engines={engine.engine_id: engine})

    p = g.create_node(
        "phrase",
        {"name": "no_lyrics", "length_bars": 1, "notes": [{"start_beat": 0, "dur_beats": 1, "pitch": 61, "velocity": 96}], "lyrics_text": ""},
    )
    v = g.create_node(
        "voice",
        {"name": "singer", "role": "vocal", "caption": "Finnish vocal", "engine_id": "counting_guide", "model_ref": "stage5_fi_vocal_xl"},
    )
    with pytest.raises(EmptyLyricsError):
        runner.render_realization(g, p.id, v.id)
    assert engine.calls == 0


# ---------------------------------------------------------------------------
# BUG-001 Regression: Voice float `default_params` + legacy tagged decimal self-healing
# ---------------------------------------------------------------------------


def test_bug001_regression_voice_float_default_params_through_runner(tmp_path: Path) -> None:
    pack = tmp_path / "super-studio-loras"
    _make_fake_lora_pack(pack)

    def fake_executor(job: dict) -> dict:
        shutil.copy2(job["guide_audio_path"], job["output_path"])
        return {"ok": True, "output_path": job["output_path"], "warm_hit": False, "gen_sec": 0.1, "device": "xpu"}

    g = ProvenanceGraph()
    store = AudioBlobStore(tmp_path / "audio")
    acestep = AceStepEngine(search_roots=[pack], allow_download=False, executor=fake_executor)
    runner = StudioRunner(store, engines={"acestep": acestep})

    p = g.create_node(
        "phrase",
        {
            "name": "vox",
            "length_bars": 2,
            "notes": [{"start_beat": 0, "dur_beats": 1, "pitch": 61, "velocity": 96}],
            "lyrics_text": "Hiljainen",
        },
        node_id="p_vox",
    )
    v = g.create_node(
        "voice",
        {
            "name": "Stage 5 XL",
            "role": "vocal",
            "caption": "clear Finnish vocal",
            "engine_id": "acestep",
            "model_ref": "stage5_fi_vocal_xl",
            "default_params": {"steps": 32, "guidance_scale": 2.6, "decoder_scale": 0.82, "lyric_lora_scale": 1.0},
        },
        node_id="v_s5",
    )
    # Stored default_params must remain native JSON numbers (never leaked `{"__type__": "decimal"}`)
    assert isinstance(v.payload["default_params"]["guidance_scale"], float)
    ex = runner.render_realization(g, p.id, v.id, seed=42)
    assert ex.node.is_derived is True

    # Self-heal legacy serialized studio.json containing `{"__type__": "decimal", "value": "2.6"}`
    raw = g.to_dict()
    for node_dict in raw["nodes"]:
        if node_dict["id"] == "v_s5":
            node_dict["payload"]["default_params"]["guidance_scale"] = {"__type__": "decimal", "value": "2.6"}
    healed = ProvenanceGraph.from_dict(raw)
    assert healed.get("v_s5").payload["default_params"]["guidance_scale"] == pytest.approx(2.6)


def test_bug007_exact_lora_training_instruction_and_starter_caption(tmp_path: Path) -> None:
    """BUG-007 regression: AceStepEngine MUST send the exact training SUPER_INSTRUMENT_INSTRUCTION."""
    from engine import SUPER_INSTRUMENT_INSTRUCTION
    from ui.server import build_starter_graph

    expected_train_instr = (
        "Perform ONLY the single target instrument or voice following the exact pitch and timing of the control guide:"
    )
    assert SUPER_INSTRUMENT_INSTRUCTION == expected_train_instr

    pack = tmp_path / "super-studio-loras"
    _make_fake_lora_pack(pack)
    captured: list[dict] = []

    def fake_exec(job: dict) -> dict:
        captured.append(job)
        shutil.copy2(job["guide_audio_path"], job["output_path"])
        return {"ok": True, "output_path": job["output_path"], "warm_hit": False, "gen_sec": 0.1, "device": "xpu"}

    acestep = AceStepEngine(search_roots=[pack], allow_download=False, executor=fake_exec)
    req = RenderRequest(
        phrase_notes=({"start_beat": 0, "dur_beats": 4, "pitch": 73, "velocity": 96},),
        length_bars=2.0,
        bpm=120.0,
        key="C# major",
        voice_name="Piano",
        voice_role="instrument",
        caption="solo acoustic grand piano, rich natural piano tone, clean studio recording, single instrument only",
        model_ref="stage2_turbo_super",
    )
    acestep.render(req)
    assert captured[-1]["instruction"] == expected_train_instr

    starter = build_starter_graph()
    vp = starter.get("voice_piano")
    assert vp.payload["engine_id"] == "stem_synth"
    assert vp.payload["model_ref"] == "stem_synth_v1"
    assert vp.payload["default_params"]["instrument"] == "piano"
    vv = starter.get("voice_vocal")
    assert vv.payload["engine_id"] == "finnish_svs"
    assert vv.payload["model_ref"] == "finnish_svs_v2"
    cap = starter.get(vp.payload["caption_node_id"]).as_text()
    assert "solo acoustic grand piano" in cap
    assert "single instrument only" in cap


