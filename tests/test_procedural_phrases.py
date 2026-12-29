"""Tests for SPEC-020 / WRK-016: Composable Procedural Phrase Algebra.

Covers pure `core/procedural.py` music theory & combinators, live DAG derivations
& topological recompute in `engine/runner.py`, `CommandBus` verbs in `ui/commands.py`,
and end-to-end Gesso headless UI (`ƒ Gen` Compose modal + multi-phrase merge + Thaw).
"""
from __future__ import annotations

from decimal import Decimal
import os
from pathlib import Path
import pytest

from core import (
    ProvenanceGraph,
    apply_rhythm_to_phrase,
    arpeggiate_phrase,
    bjorklund_pattern,
    concat_phrases,
    generate_chord_phrase,
    generate_euclidean_phrase,
    harmonize_phrase,
    humanize_phrase,
    merge_phrases,
    parse_chord_symbol,
    parse_key_signature,
    repeat_phrase,
)
from ui.commands import CommandBus, format_command
from ui.gesso_app import GessoStudioApp, _import_gesso
from ui.server import StudioApp


# ---------------------------------------------------------------------------
# 1. Pure Core Unit Tests (NEG + POS)
# ---------------------------------------------------------------------------


def test_core_key_chord_voicing_and_bjorklund() -> None:
    assert parse_key_signature("C# major") == (1, "major")
    assert parse_key_signature("A minor") == (9, "minor")
    assert parse_key_signature("Dm") == (2, "minor")
    assert parse_key_signature("Bb dorian") == (10, "dorian")

    # Standard letter & slash chords
    assert parse_chord_symbol("C", octave=4) == [60, 64, 67]
    assert parse_chord_symbol("Am", octave=3) == [57, 60, 64]
    assert parse_chord_symbol("C/E", octave=4) == [52, 60, 64, 67]
    assert parse_chord_symbol("_") == []
    assert parse_chord_symbol("N.C.") == []

    # Roman numerals resolved against key (including borrowed V7 in minor!)
    assert parse_chord_symbol("i", key="A minor", octave=3) == [57, 60, 64]
    assert parse_chord_symbol("VI", key="A minor", octave=3) == [53, 57, 60]
    assert parse_chord_symbol("V7", key="A minor", octave=3) == [52, 56, 59, 62]

    # Voicings
    open_c = parse_chord_symbol("C", octave=4, voicing="open")
    assert open_c == [60, 67, 76]
    spread_c = parse_chord_symbol("C", octave=4, voicing="spread")
    assert spread_c == [48, 64, 67]

    # Bjorklund Euclidean patterns
    e38 = bjorklund_pattern(3, 8)
    assert len(e38) == 8 and sum(e38) == 3 and e38 == [1, 0, 0, 1, 0, 0, 1, 0]
    e58 = bjorklund_pattern(5, 8)
    assert len(e58) == 8 and sum(e58) == 5
    e58_rot = bjorklund_pattern(5, 8, rotation=1)
    assert e58_rot == [e58[-1], *e58[:-1]]
    assert bjorklund_pattern(0, 8) == [0] * 8
    assert bjorklund_pattern(4, 4) == [1, 1, 1, 1]

    # NEG validation guards (SPEC-020 Example 4)
    with pytest.raises(ValueError):
        bjorklund_pattern(9, 8)
    with pytest.raises(ValueError):
        bjorklund_pattern(1, 0)
    with pytest.raises(ValueError):
        parse_chord_symbol("Z#99bogus")
    with pytest.raises(ValueError):
        merge_phrases([generate_chord_phrase("C", bars=1)])


# ---------------------------------------------------------------------------
# 2. SPEC-020 Examples 1 & 2: Multi-Stage Pipeline -> 1 Phrase + Live Recompute
# ---------------------------------------------------------------------------


def test_spec020_composable_pipeline_and_live_topological_recompute(tmp_path: Path) -> None:
    app = StudioApp(tmp_path)
    bus = CommandBus(app)
    g = app.graph

    # Set project key to A minor
    key_node = g.get_tag_node("project.key")
    assert key_node is not None
    assert bus.execute(format_command("node.set", key_node.id, "A minor")).ok

    # Stage 1: Sources (`chords` + `euclidean`)
    r_chords = bus.execute(format_command("phrase.chords", "i | VI | III | VII", bars=4, voicing="close", octave=3))
    assert r_chords.ok, r_chords.error
    chords_id = str(r_chords.data["node"]["id"])

    r_rhythm = bus.execute(format_command("phrase.euclidean", 5, 8, rot=0, step=0.5, bars=1))
    assert r_rhythm.ok, r_rhythm.error
    rhythm_id = str(r_rhythm.data["node"]["id"])
    assert len(g.get(rhythm_id).payload["notes"]) == 5

    # Stage 2: Gate harmony with rhythm (chord comping + octave bassline)
    r_comp = bus.execute(format_command("phrase.apply_rhythm", chords_id, rhythm_id, mode="chord"))
    assert r_comp.ok, r_comp.error
    comp_id = str(r_comp.data["node"]["id"])
    # 4 bars * 5 hits/bar * 3 notes/triad = 60 notes
    assert len(g.get(comp_id).payload["notes"]) == 60

    r_bass = bus.execute(format_command("phrase.apply_rhythm", chords_id, rhythm_id, mode="bass_oct"))
    assert r_bass.ok, r_bass.error
    bass_id = str(r_bass.data["node"]["id"])
    assert len(g.get(bass_id).payload["notes"]) == 20

    # Stage 3: Compose BOTH into ONE single polyphonic `phrase` node!
    r_piano = bus.execute(format_command("phrase.merge", bass_id, comp_id, name="Full Procedural Piano"))
    assert r_piano.ok, r_piano.error
    piano_id = str(r_piano.data["node"]["id"])
    piano_node = g.get(piano_id)
    assert piano_node.kind == "phrase"
    assert len(piano_node.payload["notes"]) == 80
    # Lowest note is bass octave below F3 (F2 = 41) / C3 (C2 = 36)
    min_p = min(int(n["pitch"]) for n in piano_node.payload["notes"])
    max_p = max(int(n["pitch"]) for n in piano_node.payload["notes"])
    assert min_p < 48 and max_p >= 60

    # Stage 4 (Example 2): Edit upstream chord progression AND rhythm `k` -> transitive staleness + recompute!
    chords_origin = g.get(chords_id).origin
    prog_id = chords_origin.inputs["progression"][0]
    rhythm_origin = g.get(rhythm_id).origin
    k_id = rhythm_origin.inputs["k"][0]

    assert bus.execute(format_command("node.set", prog_id, "i | iv | V7 | i")).ok
    assert bus.execute(format_command("node.set", k_id, "3")).ok

    for nid in (chords_id, rhythm_id, comp_id, bass_id, piano_id):
        assert g.is_stale(nid), f"Expected `{nid}` to be transitively stale"

    rep = app.recompute_all_stale({"active_only": False})
    refreshed = set(rep["refreshed_ids"])
    assert {chords_id, rhythm_id, comp_id, bass_id, piano_id}.issubset(refreshed)
    for nid in (chords_id, rhythm_id, comp_id, bass_id, piano_id):
        assert not g.is_stale(nid)

    # After update: 3 hits/bar across 4 bars:
    # comp: 3*(3+3+4+3) = 39 notes (V7 has 4 tones); bass: 12 notes -> merged = 51 notes!
    updated_piano = g.get(piano_id)
    assert len(updated_piano.payload["notes"]) == 51


# ---------------------------------------------------------------------------
# 3. SPEC-020 Example 3: Handmade + Procedural Combinators + Thaw + Undo/Redo
# ---------------------------------------------------------------------------


def test_spec020_handmade_plus_procedural_combinators_and_thaw(tmp_path: Path) -> None:
    app = StudioApp(tmp_path)
    bus = CommandBus(app)
    g = app.graph

    # Hand-drawn melody already exists (`phrase_piano`)
    base_pid = "phrase_piano"
    base_notes_n = len(g.get(base_pid).payload["notes"])
    assert base_notes_n > 0

    # Harmonize +3rd layered directly into ONE phrase
    r_harm = bus.execute(format_command("phrase.harmonize", base_pid, degree=3, include_source=True))
    assert r_harm.ok, r_harm.error
    harm_id = str(r_harm.data["node"]["id"])
    assert len(g.get(harm_id).payload["notes"]) >= base_notes_n * 2 - 2

    # Arpeggiate a chord phrase
    r_ch = bus.execute(format_command("phrase.chords", "C | G | Am | F", bars=2, voicing="open"))
    assert r_ch.ok
    ch_id = str(r_ch.data["node"]["id"])

    r_arp = bus.execute(format_command("phrase.arpeggiate", ch_id, pattern="updown", rate=0.25, octaves=2))
    assert r_arp.ok
    arp_id = str(r_arp.data["node"]["id"])
    assert len(g.get(arp_id).payload["notes"]) == 32  # 2 bars * 16 sixteenths

    # Humanize + Repeat + Concat
    r_hum = bus.execute(format_command("phrase.humanize", arp_id, timing=0.02, vel=8, seed=7))
    assert r_hum.ok
    hum_id = str(r_hum.data["node"]["id"])
    assert len(g.get(hum_id).payload["notes"]) == 32

    r_rep = bus.execute(format_command("phrase.repeat", hum_id, times=2))
    assert r_rep.ok
    rep_id = str(r_rep.data["node"]["id"])
    assert Decimal(g.get(rep_id).payload["length_bars"]) == Decimal("4")
    assert len(g.get(rep_id).payload["notes"]) == 64

    r_cat = bus.execute(format_command("phrase.concat", base_pid, ch_id))
    assert r_cat.ok
    cat_id = str(r_cat.data["node"]["id"])
    expected_bars = Decimal(g.get(base_pid).payload["length_bars"]) + Decimal("2")
    assert Decimal(g.get(cat_id).payload["length_bars"]) == expected_bars

    # Merge handmade melody + procedural arpeggio into ONE phrase, then Thaw and edit manually!
    r_mix = bus.execute(format_command("phrase.merge", base_pid, arp_id, name="Handmade + Arp"))
    assert r_mix.ok
    mix_id = str(r_mix.data["node"]["id"])
    assert not g.get(mix_id).is_editable

    r_thaw = bus.execute(format_command("node.thaw", mix_id))
    assert r_thaw.ok
    thaw_id = str(r_thaw.data["node"]["id"])
    assert g.get(thaw_id).is_editable
    before_n = len(g.get(thaw_id).payload["notes"])

    r_add = bus.execute(format_command("note.add", thaw_id, beat=0.0, dur=1.0, pitch=84, vel=110))
    assert r_add.ok
    assert len(g.get(thaw_id).payload["notes"]) == before_n + 1
    # Upstream derived merge node remains completely untouched
    assert len(g.get(mix_id).payload["notes"]) == before_n


# ---------------------------------------------------------------------------
# 4. End-to-End Gesso Headless UI: `ƒ Gen` Compose Modal + Golden PNGs
# ---------------------------------------------------------------------------


def _click_widget(ui: object, studio: GessoStudioApp, widget_id: str) -> None:
    rect = None
    for w in studio.notebook._widgets:
        if w.id == widget_id and w.rect is not None:
            rect = w.rect
            break
    assert rect is not None, f"Widget `{widget_id}` not found"
    x, y, rw, rh = rect
    ui.click(x + rw * 0.5, y + rh * 0.5)


def test_gesso_compose_modal_and_merge_into_one_phrase(tmp_path: Path) -> None:
    gesso = _import_gesso()
    dump_dir = Path("/tmp/super-studio-spec020-golden") if os.environ.get("SUPER_STUDIO_DUMP_GOLDEN") else None
    if dump_dir is not None:
        dump_dir.mkdir(parents=True, exist_ok=True)

    with GessoStudioApp(tmp_path, enable_audio=False) as studio:
        with gesso.HeadlessSession(studio.notebook, 1280, 720, software=True) as ui:
            # 1. Open `ƒ Gen` Composable Procedural Modal
            _click_widget(ui, studio, "btn_open_compose")
            assert studio.show_compose is True
            info = ui.inspect()
            assert "modal_popover" in info["overlay_layers"]
            if dump_dir is not None:
                (dump_dir / "compose_modal.png").write_bytes(ui.render_png())

            # 2. Generate Chords from modal -> auto-closes modal & focuses new chord phrase!
            _click_widget(ui, studio, "btn_gen_chords")
            assert studio.show_compose is False
            chords_id = studio.focal_node_id
            assert chords_id is not None
            chords_node = studio.controller.graph.get(chords_id)
            assert chords_node.kind == "phrase" and chords_node.is_derived
            assert len(chords_node.payload["notes"]) == 12  # Am | F | C | G (4 triads)

            # 3. Re-open modal and merge active chord phrase with handmade `phrase_piano` into ONE phrase!
            _click_widget(ui, studio, "btn_open_compose")
            studio._comp_partner_id = "phrase_piano"
            _click_widget(ui, studio, "btn_do_merge")
            assert studio.show_compose is False
            merged_id = studio.focal_node_id
            assert merged_id not in (None, chords_id, "phrase_piano")
            merged_node = studio.controller.graph.get(str(merged_id))
            assert merged_node.kind == "phrase" and merged_node.is_derived
            assert len(merged_node.payload["notes"]) >= 12 + len(studio.controller.graph.get("phrase_piano").payload["notes"]) - 4

            if dump_dir is not None:
                (dump_dir / "composed_piano_phrase.png").write_bytes(ui.render_png())

            # 4. 1-click Thaw from the Phrase toolbar unlocks manual Piano Roll editing!
            _click_widget(ui, studio, "btn_thaw_phrase")
            thawed_id = studio.focal_node_id
            assert thawed_id is not None and thawed_id != merged_id
            assert studio.controller.graph.get(thawed_id).is_editable


def test_bug027_derived_nodes_have_delete_in_context_menu(tmp_path: Path) -> None:
    """BUG-027: Both derived phrases (>10 menu rows) and derived decimals expose clickable `× Delete` in NodeContextMenu."""
    gesso = _import_gesso()
    with GessoStudioApp(tmp_path / "proj_bug027", enable_audio=False) as studio:
        # Create a derived phrase and a derived decimal
        r_ch = studio.run_command('phrase.chords "Am | F | C | G" bars=4')
        assert r_ch.ok
        dp_id = str(r_ch.data["node"]["id"])
        r_dec = studio.run_command("decimal.derive #project.bpm op=scale factor=0.5")
        assert r_dec.ok
        dd_id = str(r_dec.data["node"]["id"])

        with gesso.HeadlessSession(studio.notebook, 1280, 720, software=True) as ui:
            # Derived phrase menu must render its `× Delete Phrase` button (was clipped at index 10!)
            studio.open_context_menu(dp_id, 400.0, 200.0)
            ui.apply(studio.notebook.build_update_messages())
            del_idx = next(
                (i for i, (lbl, _cmd, _c) in enumerate(studio._context_menu["items"]) if "Delete" in lbl),
                None,
            )
            assert del_idx is not None
            _click_widget(ui, studio, f"ctx_item_{del_idx}")
            assert dp_id not in studio.controller.graph

            # Derived decimal menu must also expose clickable `× Delete Node`
            studio.open_context_menu(dd_id, 400.0, 200.0)
            ui.apply(studio.notebook.build_update_messages())
            del_idx_d = next(
                (i for i, (lbl, _cmd, _c) in enumerate(studio._context_menu["items"]) if "Delete" in lbl),
                None,
            )
            assert del_idx_d is not None
            _click_widget(ui, studio, f"ctx_item_{del_idx_d}")
            assert dd_id not in studio.controller.graph


def test_arp_1_32_rate_supported(tmp_path: Path) -> None:
    """Verify 1/32 (0.125 beat) arpeggiator rate works end-to-end in core and Composer UI."""
    from core.procedural import arpeggiate_phrase

    src = {
        "length_bars": "1",
        "notes": [
            {"start_beat": "0", "dur_beats": "4", "pitch": 46, "velocity": 96},
        ],
    }
    arp32 = arpeggiate_phrase(src, pattern="updown", rate_beats=0.125, octaves=2)
    assert len(arp32["notes"]) == 32
    assert float(arp32["notes"][1]["start_beat"]) == pytest.approx(0.125)

    # Confirm Gesso Composer UI exposes 1/32 in compose_arp_rate dropdown
    import inspect
    from ui.gesso.chrome import GessoChromeMixin
    chrome_src = inspect.getsource(GessoChromeMixin._render_compose_modal)
    assert '("0.125", "1/32")' in chrome_src
