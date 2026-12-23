"""Offline tests for `tools/songs/generate_svs_showcase.py` (2-minute SVS 2.0 vs. ACE-Step A/B project generator)."""
from __future__ import annotations

from pathlib import Path

import pytest

from core import ProvenanceGraph
from engine.finnish import align_lyrics_to_notes
from tools.songs.generate_svs_showcase import (
    BPM,
    TOTAL_BARS,
    VOCAL_PHRASES,
    build_svs_showcase_graph,
    populate_showcase_project,
)


def test_showcase_graph_has_exact_2min_structure_and_1to1_finnish_lyrics() -> None:
    g = build_svs_showcase_graph()
    assert int(float(g.resolve_tag("project.bpm").payload["value"])) == BPM
    assert round(TOTAL_BARS * 4 * 60.0 / float(BPM), 2) == 120.0
    assert g.resolve_tag("project.master").id == "mix_master"

    # Both vocal engines exist and point to the right model refs
    v_svs = g.get("voice_vocal_svs")
    v_ace = g.get("voice_vocal_acestep")
    assert v_svs.payload["engine_id"] == "finnish_svs"
    assert v_svs.payload["model_ref"] == "finnish_svs_v2"
    assert v_ace.payload["engine_id"] == "acestep"
    assert v_ace.payload["model_ref"] == "stage5_fi_vocal_xl"

    # Every vocal phrase has exact 1:1 Finnish syllable-to-note alignment (T04) & `[Chorus]` tag (T01)
    assert len(VOCAL_PHRASES) == 9
    for vp in VOCAL_PHRASES:
        ph = g.get(vp["id"])
        lyr = g.get(ph.payload["lyrics_node_id"]).payload["value"]
        assert lyr.startswith("[Chorus]\n")
        rep = align_lyrics_to_notes(lyr, ph.payload["notes"])
        assert rep.status == "exact"


def test_showcase_generator_writes_valid_2min_project_with_both_ab_tracks(tmp_path: Path) -> None:
    pytest.importorskip("soundfile")
    out = tmp_path / "showcase"
    res = populate_showcase_project(out, render_mode="guide", bounce=False)
    assert res["duration_sec"] == 120.0
    assert (out / "studio.json").is_file()

    loaded = ProvenanceGraph.load_json(out / "studio.json")
    t_svs = loaded.get("track_song_svs")
    t_ace = loaded.get("track_song_acestep")
    assert int(t_svs.payload["length_bars"]) == TOTAL_BARS
    assert int(t_ace.payload["length_bars"]) == TOTAL_BARS
    # Nested Chorus tracks reused twice each (Chorus 1 + Chorus 2)
    svs_nested = [c["source_node_id"] for c in t_svs.payload["clips"] if c["source_node_id"] == "track_chorus_svs"]
    ace_nested = [c["source_node_id"] for c in t_ace.payload["clips"] if c["source_node_id"] == "track_chorus_acestep"]
    assert len(svs_nested) == 2
    assert len(ace_nested) == 2

    # Continuous section-length instrument clips carry natural release tails (> 1.0s) for seamless handoffs
    piano_clips = [c for c in t_svs.payload["clips"] if c["clip_id"] in ("p_in", "p_v1", "p_v2")]
    assert len(piano_clips) == 3
    for pc in piano_clips:
        r = loaded.get(pc["source_node_id"])
        assert float(r.payload["tail_sec"]) >= 1.9
    # Outro clip preserves explicit cosine fade_out_sec
    p_out = next(c for c in t_svs.payload["clips"] if c["clip_id"] == "p_out")
    assert float(p_out["fade_out_sec"]) == 1.8
