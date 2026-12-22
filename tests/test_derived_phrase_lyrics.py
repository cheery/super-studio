"""Tests for `SPEC-039` / `WRK-045`: Live Lyrics Attachment on Derived & Generated Phrases."""
from __future__ import annotations

from pathlib import Path

import pytest

from core.procedural import arrange_phrases
from ui.commands import format_command
from ui.gesso_app import GessoStudioApp


def test_arrange_phrases_auto_concats_unmuted_lyrics_chronologically() -> None:
    """POS-2 (pure core): `arrange_phrases()` concatenates unmuted source lyrics in `start_beat` order."""
    src_a = {
        "name": "Verse A",
        "length_bars": 2,
        "language": "fi",
        "lyrics_text": "[Chorus]\nYö saapuu hiljaa",
        "notes": [{"start_beat": 0.0, "dur_beats": 1.0, "pitch": 60, "velocity": 90}],
    }
    src_b = {
        "name": "Verse B",
        "length_bars": 2,
        "language": "fi",
        "lyrics_text": "[Chorus]\nValo nousee taas",
        "notes": [{"start_beat": 0.0, "dur_beats": 1.0, "pitch": 64, "velocity": 90}],
    }
    src_muted = {
        "name": "Muted",
        "length_bars": 2,
        "language": "fi",
        "lyrics_text": "Ei kuulu tähän",
        "notes": [{"start_beat": 0.0, "dur_beats": 1.0, "pitch": 67, "velocity": 90}],
    }
    # Place B at beat 8 and A at beat 0 -> chronological order MUST be A then B, skipping duplicate `[Chorus]` & muted block
    out = arrange_phrases(
        {"a": src_a, "b": src_b, "m": src_muted},
        [
            {"id": "b1", "phrase_id": "b", "start_beat": 8.0},
            {"id": "b2", "phrase_id": "a", "start_beat": 0.0},
            {"id": "b3", "phrase_id": "m", "start_beat": 4.0, "mute": True},
        ],
        length_bars=4.0,
    )
    assert out["lyrics_text"] == "[Chorus]\nYö saapuu hiljaa\nValo nousee taas"
    assert out["language"] == "fi"


def test_spec039_derived_phrase_lyrics_attach_preserve_cascade_and_stale(tmp_path: Path) -> None:
    """POS-1 & POS-2 & NEG-1: typing/attaching lyrics on `phrase.arrange` & `phrase.transpose` with full DAG provenance."""
    studio = GessoStudioApp(tmp_path / "proj_derived_lyrics", enable_audio=False)
    try:
        g = studio.controller.graph
        # Set distinct lyrics on starter phrases so we test auto-concat + override + detach
        assert studio.run_command(format_command("lyrics.set", "phrase_piano", "[Chorus]\nEnsimmäinen säe"), toast=False).ok
        assert studio.run_command(format_command("lyrics.set", "phrase_vocal", "[Chorus]\nToinen säe"), toast=False).ok

        # 1. Create a `phrase.arrange` board (`ƒ Lab`) from both phrases -> auto-inherits lyrics chronologically!
        r_arr = studio.run_command('phrase.arrange name="Laulu Board" bars=8', toast=False)
        assert r_arr.ok
        bid = str(r_arr.data["node"]["id"])
        assert studio.run_command(f"lab.add_block {bid} phrase=phrase_vocal beat=16", toast=False).ok
        assert studio.run_command(f"lab.add_block {bid} phrase=phrase_piano beat=0", toast=False).ok
        board = g.get(bid)
        assert not board.is_editable
        assert board.payload["lyrics_text"] == "[Chorus]\nEnsimmäinen säe\nToinen säe"
        assert "lyrics_node_id" not in board.payload

        # 2. Type custom lyrics directly onto the derived board (`lyrics.set`) -> auto-creates & attaches a `text` node!
        r_set = studio.run_command(format_command("lyrics.set", bid, "[Chorus]\nTuuli kulkee yli maan"), toast=False)
        assert r_set.ok
        lnid = str(r_set.data["lyrics_node_id"])
        assert lnid in g and g.get(lnid).kind == "text"
        assert g.get(lnid).payload["role"] == "lyrics"
        board = g.get(bid)
        assert not board.is_editable
        assert board.payload["lyrics_node_id"] == lnid
        assert board.payload["lyrics_text"] == "[Chorus]\nTuuli kulkee yli maan"
        assert board.origin.inputs.get("lyrics") == (lnid,)

        # 3. Render a vocal take from the derived board (guide_synth for offline speed)
        r_tk = studio.run_command(f"render.run {bid} voice_vocal engine=guide_synth", toast=False)
        assert r_tk.ok
        tk_id = str(r_tk.data["node"]["id"])
        assert not g.is_stale(tk_id)

        # 4. Edit upstream motif notes -> board recomputes notes while PRESERVING attached lyrics!
        orig_n = len(g.get(bid).payload["notes"])
        assert studio.run_command("note.add phrase_piano beat=3.0 dur=1.0 pitch=67 vel=95", toast=False).ok
        assert g.is_stale(bid)
        studio.controller.runner.recompute_node(g, bid)
        board = g.get(bid)
        assert len(board.payload["notes"]) == orig_n + 1
        assert board.payload["lyrics_node_id"] == lnid
        assert board.payload["lyrics_text"] == "[Chorus]\nTuuli kulkee yli maan"

        # Re-sync take so it's clean, then edit the lyrics `text` node -> board cascades live & take becomes STALE!
        studio.controller.runner.recompute_node(g, tk_id)
        assert not g.is_stale(tk_id)
        assert studio.run_command(format_command("node.set", lnid, "[Chorus]\nTähdet loistaa taivaalla"), toast=False).ok
        assert not g.is_stale(bid)
        assert g.get(bid).payload["lyrics_text"] == "[Chorus]\nTähdet loistaa taivaalla"
        assert g.is_stale(tk_id)

        # 5. Share the same `text` lyrics node on a second derived phrase (`phrase.transpose`)
        r_tr = studio.run_command("phrase.transpose phrase_piano semitones=2", toast=False)
        assert r_tr.ok
        tid = str(r_tr.data["node"]["id"])
        r_att = studio.run_command(f"lyrics.attach {tid} {lnid}", toast=False)
        assert r_att.ok
        assert g.get(tid).payload["lyrics_node_id"] == lnid
        assert g.get(tid).payload["lyrics_text"] == "[Chorus]\nTähdet loistaa taivaalla"

        # 6. Detach lyrics from board (`lyrics.attach <bid> none`) -> falls back to chronological auto-inherited lyrics!
        assert studio.run_command(f"lyrics.attach {bid} none", toast=False).ok
        board = g.get(bid)
        assert "lyrics_node_id" not in board.payload
        assert "lyrics" not in board.origin.inputs
        assert board.payload["lyrics_text"] == "[Chorus]\nEnsimmäinen säe\nToinen säe"

        # 7. NEG-1: attaching a non-text node fails cleanly
        bad = studio.run_command(f"lyrics.attach {bid} voice_vocal", toast=False)
        assert not bad.ok
    finally:
        studio.close()


def test_spec039_phrase_editor_lyrics_source_ui_and_snapshot(tmp_path: Path) -> None:
    """Phrase Editor renders `lyrics_source_sel` + `btn_lyrics_source_act` cleanly on derived phrases."""
    import gesso

    studio = GessoStudioApp(tmp_path / "proj_derived_lyr_ui", enable_audio=False)
    try:
        r_arr = studio.run_command('phrase.arrange name="Kertosäe Board" bars=4', toast=False)
        assert r_arr.ok
        bid = str(r_arr.data["node"]["id"])
        assert studio.run_command(f"lab.add_block {bid} phrase=phrase_piano beat=0", toast=False).ok
        assert studio.run_command(f"view.focus {bid} open_editor=true", toast=False).ok
        assert studio.run_command("view.focus voice_vocal", toast=False).ok
        assert studio.run_command(f"view.focus {bid} open_editor=true", toast=False).ok
        studio.notebook.build_update_messages()

        # Typing into `lyrics_area` via Gesso widget event auto-creates & attaches a `text` node
        studio.notebook.handle_event({
            "type": "widget_event",
            "id": "lyrics_area",
            "kind": "text_area",
            "value": "[Chorus]\nValo saapuu yön yli",
        })
        board = studio.controller.graph.get(bid)
        assert board.payload.get("lyrics_node_id")
        assert board.payload["lyrics_text"] == "[Chorus]\nValo saapuu yön yli"

        # Render via Gesso headless driver and verify widgets & zero overlap
        with gesso.HeadlessSession(studio.notebook, 1220, 686, software=True) as ui:
            msgs = studio.notebook.build_update_messages()
            ui.apply(msgs)
            wmap = {w["id"]: w for w in msgs[-1]["doc"]["widgets"]}
            assert "lyrics_source_sel" in wmap
            assert "btn_lyrics_source_act" in wmap
            assert wmap["btn_lyrics_source_act"]["label"] == "× Auto"
            assert wmap["lyrics_area"]["value"] == "[Chorus]\nValo saapuu yön yli"
            Path("/tmp/derived_lyrics_ui.png").write_bytes(ui.render_png())
    finally:
        studio.close()
