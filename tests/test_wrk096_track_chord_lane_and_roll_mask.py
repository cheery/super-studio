"""Tests for WRK-096 / SPEC-088:
Collapsible Top Track Chord Lane (`♫ Chords`), Live Harmony Audition & Full-Track Roll Mask + Lock.
"""
from __future__ import annotations

from pathlib import Path
import numpy as np
import pytest

from core import (
    PayloadValidationError,
    ProvenanceGraph,
    extract_clip_chord_labels,
    extract_track_harmony_spans,
    find_chord_lane,
    is_chord_lane,
    resolve_track_harmony_at_beat,
    track_harmony_is_allowed,
    track_harmony_max_dur,
    track_harmony_nearest_pitch,
)
from core.track_context import project_track_staves
from engine.project_io import build_clean_starter_graph
from ui.gesso_app import GessoStudioApp


def _make_chord_phrase(g: ProvenanceGraph, name: str, chords: list[tuple[float, float, list[int]]], *, bars: int = 2, key_changes=None) -> str:
    notes = []
    for sb, dur, pitches in chords:
        for p in pitches:
            notes.append({"start_beat": str(sb), "dur_beats": str(dur), "pitch": int(p), "velocity": 84})
    payload = {"name": name, "time_sig": "4/4", "length_bars": str(bars), "notes": notes}
    if key_changes:
        payload["key_changes"] = key_changes
    n = g.create_node("phrase", payload, name=name)
    return n.id


def test_wrk096_core_track_harmony_spans_modulations_and_lock() -> None:
    """POS-1 & NEG-1: Pure-stdlib chord lane validation, modal span extraction, gap freedom, and lock/max_dur."""
    g = build_clean_starter_graph()
    tr = g.nodes(kind="track")[0]

    # Zero v1 hash drift when optional chord fields are absent
    orig_hash = tr.content_hash
    g.update_node(tr.id, tr.payload_copy())
    assert g.get(tr.id).content_hash == orig_hash

    # NEG-1: invalid lane role fails closed
    bad = tr.payload_copy()
    bad["lanes"] = [{"lane_id": "lane_bad", "label": "Bad", "default_channel": "chords", "role": "banana"}]
    with pytest.raises(PayloadValidationError):
        g.update_node(tr.id, bad)

    # Create 2 modal harmony phrases:
    # Phrase A (bars 1-2 @ beat 0): Em (E3-G3-B3) [0..4), F (F3-A3-C4) [4..8)
    # Phrase B (bars 3-4 @ beat 8): Dm (D3-F3-A3) [0..4), G (G3-B3-D4) [4..8) with local key D dorian
    pid_a = _make_chord_phrase(g, "00 Phryg", [(0.0, 4.0, [52, 55, 59]), (4.0, 4.0, [53, 57, 60])], bars=2)
    pid_b = _make_chord_phrase(
        g, "01 Dorian", [(0.0, 4.0, [50, 53, 57]), (4.0, 4.0, [55, 59, 62])], bars=2,
        key_changes=[{"bar": 1, "key": "D dorian"}],
    )

    labels_a = extract_clip_chord_labels(g.get(pid_a), default_key="E phrygian")
    assert [sym for _, _, sym in labels_a] == ["Em", "F"]

    tp = tr.payload_copy()
    tp["lanes"] = [
        {"lane_id": "lane_chords", "label": "Chords", "default_channel": "chords", "role": "chords", "audition": True},
        *list(tp["lanes"]),
    ]
    tp["clips"] = [
        {"clip_id": "c_ch1", "source_node_id": pid_a, "lane_id": "lane_chords", "start_beat": "0", "channel": "chords"},
        {"clip_id": "c_ch2", "source_node_id": pid_b, "lane_id": "lane_chords", "start_beat": "8", "channel": "chords"},
    ]
    g.update_node(tr.id, tp)
    tr = g.get(tr.id)

    cln = find_chord_lane(tr)
    assert cln is not None and is_chord_lane(cln)
    assert cln["role"] == "chords" and cln["audition"] is True

    # Chord lane is excluded from normal instrument staves in Track Roll/Sheet
    assert project_track_staves(g, tr.id) == []

    spans = extract_track_harmony_spans(g, tr.id, default_key="E phrygian")
    assert [(s.start_beat, s.end_beat, s.chord_symbol, s.key_str) for s in spans] == [
        (0.0, 4.0, "Em", "E phrygian"),
        (4.0, 8.0, "F", "E phrygian"),
        (8.0, 12.0, "Dm", "D dorian"),
        (12.0, 16.0, "G", "D dorian"),
    ]

    # Lock checks inside spans & free in empty gap after beat 16
    assert track_harmony_is_allowed(spans, 1.0, 64) is True   # E4 in Em
    assert track_harmony_is_allowed(spans, 1.0, 65) is False  # F4 outside Em
    assert track_harmony_is_allowed(spans, 5.0, 65) is True   # F4 in F
    assert track_harmony_is_allowed(spans, 20.0, 66) is True  # gap after beat 16 is free!

    # Duration clamp at chord change boundary: E4 (64) at beat 3.0 is NOT in F [4..8) -> clamps to 1.0 beat!
    assert track_harmony_max_dur(spans, 3.0, 64, 4.0) == pytest.approx(1.0)
    # A4 (69) at beat 6.0 IS in both F [4..8) and Dm [8..12) -> keeps 4.0 beats!
    assert track_harmony_max_dur(spans, 6.0, 69, 4.0) == pytest.approx(4.0)
    # Nearest pitch snap: F4 (65) in Em -> E4 (64)
    assert track_harmony_nearest_pitch(spans, 1.0, 65) == 64
    assert resolve_track_harmony_at_beat(spans, 10.0).chord_symbol == "Dm"


def test_wrk096_commandbus_offline_silence_freeze_skip_and_live_audition(tmp_path: Path) -> None:
    """POS-2 & POS-3: CommandBus idempotency, 1-step Undo, offline bounce 0.0 peak / 0 unmapped, live audition > 0.01."""
    app = GessoStudioApp(tmp_path / "proj", clean_starter=True, enable_audio=False, auto_sync_external=False)
    g = app.controller.graph
    tr = g.nodes(kind="track")[0]
    bd = g.nodes(kind="mix_board")[0]
    orig_ch_cnt = len(bd.payload.get("channel_ids") or ())

    # 1. track.add_chord_lane is idempotent, creates 0 mixer channels, 1-step Undo
    r1 = app.run_command(f"track.add_chord_lane {tr.id} audition=true")
    assert r1.ok and r1.data["created"] is True and r1.data["lane_id"] == "lane_chords"
    assert len(g.get(bd.id).payload.get("channel_ids") or ()) == orig_ch_cnt
    assert is_chord_lane(g.get(tr.id).payload["lanes"][0])

    r2 = app.run_command(f"track.add_chord_lane {tr.id} collapsed=true")
    assert r2.ok and r2.data["created"] is False
    assert sum(1 for ln in g.get(tr.id).payload["lanes"] if is_chord_lane(ln)) == 1
    assert g.get(tr.id).payload["lanes"][0].get("collapsed") is True

    # Undo restores expanded state, second Undo removes chord lane cleanly
    assert app.run_command("undo").ok
    assert not g.get(tr.id).payload["lanes"][0].get("collapsed", False)
    assert app.run_command("undo").ok
    assert find_chord_lane(g.get(tr.id)) is None

    # Re-add chord lane and paste a harmony phrase onto it
    assert app.run_command(f"track.add_chord_lane {tr.id} audition=true").ok
    pid = _make_chord_phrase(g, "00 Harmony", [(0.0, 4.0, [52, 55, 59]), (4.0, 4.0, [53, 57, 60])], bars=2)
    r_add = app.run_command(f"track.add_clip {tr.id} {pid} lane=lane_chords beat=0")
    assert r_add.ok
    cl_added = g.get(tr.id).payload["clips"][-1]
    assert cl_added["channel"] == "chords"
    assert not cl_added.get("voice_node_id")

    # 2. Offline flatten_track & _synthesize_arrangement: Chord Lane clips skipped cleanly (0 unmapped warnings)!
    flat_clips, _flat_autos = app.controller.runner.flatten_track(g, tr.id)
    assert flat_clips == []
    with pytest.raises(ValueError, match="no clips to render"):
        app.controller.runner._synthesize_arrangement(g, tr.id, bd.id, bpm=120.0, sample_rate=44100)
    # With a real instrument clip alongside the Chord Lane, offline bounce renders ONLY the instrument with 0 'chords' unmapped!
    assert app.run_command(f"track.add_instrument {tr.id} name=Piano channel=piano").ok
    pid_inst = _make_chord_phrase(g, "Solo Note", [(0.0, 2.0, [72])], bars=1)
    inst_lid = next(ln["lane_id"] for ln in g.get(tr.id).payload["lanes"] if not is_chord_lane(ln) and ln["lane_id"] != "lane_auto")
    assert app.run_command(f"track.add_clip {tr.id} {pid_inst} lane={inst_lid} beat=0").ok
    audio_with_ch, _lead, _tail, unmapped, warnings = app.controller.runner._synthesize_arrangement(
        g, tr.id, bd.id, bpm=120.0, sample_rate=44100
    )
    assert float(np.max(np.abs(audio_with_ch))) > 0.01
    assert "chords" not in unmapped
    assert not any("chords" in w.lower() for w in warnings)
    # Remove instrument clip to verify Chord Lane alone is skipped by freeze_draft_clips & draft count
    assert app.run_command("undo").ok
    assert app.run_command("undo").ok

    # 3. freeze_track_drafts & draft badge count both skip Chord Lane clips!
    assert app._track_draft_clip_count(g.get(tr.id)) == 0
    fr_res = app.controller.runner.freeze_track_drafts(g, tr.id)
    assert list(fr_res["frozen_ids"]) == []
    assert g.get(tr.id).payload["clips"][-1]["source_node_id"] == pid

    # 4. Live Chord Audition injects warm audible stereo bed when audition=True, silent when audition=False!
    from core.tempo_map import TempoMap
    ch_bufs: dict[str, np.ndarray] = {}
    ch_sigs: dict[str, list] = {}
    app._inject_live_draft_buffers(
        track=g.get(tr.id),
        draft_plan=None,
        ph_plan=None,
        ch_bufs=ch_bufs,
        ch_clip_sigs=ch_sigs,
        bpm=120.0,
        sr=44100,
        sec_per_beat=0.5,
        tempo_map=TempoMap.from_automation_segments(120.0, ()),
        max_end_frame=44100,
        total_frames=44100,
    )
    assert "__chord_audition__" in ch_bufs
    peak = float(np.max(np.abs(ch_bufs["__chord_audition__"])))
    assert 0.01 < peak < 0.55

    # Toggle audition OFF -> live buffer not injected & live sig changes!
    sig_on = app._chord_audition_live_sig(g.get(tr.id))
    assert app.run_command(f"track.update_lane {tr.id} lane_id=lane_chords audition=false").ok
    sig_off = app._chord_audition_live_sig(g.get(tr.id))
    assert sig_on != sig_off and sig_off == ()
    ch_bufs2: dict[str, np.ndarray] = {}
    app._inject_live_draft_buffers(
        track=g.get(tr.id),
        draft_plan=None,
        ph_plan=None,
        ch_bufs=ch_bufs2,
        ch_clip_sigs={},
        bpm=120.0,
        sr=44100,
        sec_per_beat=0.5,
        tempo_map=TempoMap.from_automation_segments(120.0, ()),
        max_end_frame=44100,
        total_frames=44100,
    )
    assert "__chord_audition__" not in ch_bufs2


def test_wrk096_headless_ui_pinned_chord_lane_collapse_and_track_roll_lock(tmp_path: Path) -> None:
    """POS-1..3 & NEG-2: Headless Gesso render of expanded/collapsed Chord Lane + Track Roll Harmony Strip & Lock."""
    gesso = pytest.importorskip("gesso")
    app = GessoStudioApp(tmp_path / "ui_proj", clean_starter=False, enable_audio=False, auto_sync_external=False)
    g = app.controller.graph
    app.run_command('key "E phrygian"')
    tr = g.nodes(kind="track")[0]
    app.run_command(f"view.focus {tr.id} open_editor=true")

    # Add Chord Lane + paste 2 modal chord phrases
    pid_a = _make_chord_phrase(g, "00 Phryg Chords", [(0.0, 4.0, [52, 55, 59]), (4.0, 4.0, [53, 57, 60])], bars=2)
    pid_b = _make_chord_phrase(
        g, "01 Dorian Chords", [(0.0, 4.0, [50, 53, 57]), (4.0, 4.0, [55, 59, 62])], bars=2,
        key_changes=[{"bar": 1, "key": "D dorian"}],
    )
    # Add a melody draft clip so Track Roll has an editable staff
    pid_mel = _make_chord_phrase(g, "Lead Melody", [(0.0, 1.0, [64]), (2.0, 1.0, [67]), (4.0, 2.0, [65])], bars=4)
    l_inst = tr.payload["lanes"][0]["lane_id"]
    assert app.run_command(f"track.add_clip {tr.id} {pid_mel} lane={l_inst} beat=0").ok
    assert app.run_command(f"track.add_chord_lane {tr.id} audition=true").ok
    assert app.run_command(f"track.add_clip {tr.id} {pid_a} lane=lane_chords beat=0").ok
    assert app.run_command(f"track.add_clip {tr.id} {pid_b} lane=lane_chords beat=8").ok

    with gesso.HeadlessSession(app.notebook, 1280, 720, software=True) as ui:
        # 1. Expanded Track Timeline with pinned top Chord Lane
        ui.apply(app.notebook.build_update_messages())
        assert app._tr_chord_lane_rect[3] == pytest.approx(54.0)
        Path("/tmp/wrk096_timeline_chords_expanded.png").write_bytes(ui.render_png())

        # 2. Collapsed Track Timeline Chord Ribbon
        assert app.run_command(f"track.update_lane {tr.id} lane_id=lane_chords collapsed=true").ok
        ui.apply(app.notebook.build_update_messages())
        assert app._tr_chord_lane_rect[3] == pytest.approx(26.0)
        Path("/tmp/wrk096_timeline_chords_collapsed.png").write_bytes(ui.render_png())

        # 3. Track Roll with top Harmony Strip + 5-color Tone-Role shading + Lock enforcement
        assert app.run_command("view.track_mode roll").ok
        app._tr_roll_top_pitch = 76
        ui.apply(app.notebook.build_update_messages())
        assert len(app._tr_roll_harmony_spans_cache) == 4
        Path("/tmp/wrk096_track_roll_harmony_mask.png").write_bytes(ui.render_png())

        # Verify NEG-2: Track Roll Lock blocks F4 (65) at beat 1.0 (in Em), allows G4 (67) at beat 1.0!
        gx, gy, _gw, _gh = app._tr_roll_grid_rect
        row_h = app._tr_roll_row_h
        n_before = len(g.get(pid_mel).payload["notes"])
        click_x = gx + (1.0 - app.tr_left_beat) * app.tr_px_per_beat + 2.0
        click_y_f4 = gy + (app._tr_roll_top_pitch - 65) * row_h + row_h * 0.5
        click_y_g4 = gy + (app._tr_roll_top_pitch - 67) * row_h + row_h * 0.5

        class _DummyCtx:
            def __init__(self) -> None:
                self.toasts: list[str] = []
            def toast(self, msg: str) -> None:
                self.toasts.append(msg)

        dctx = _DummyCtx()
        app._handle_track_roll_pointer_down(dctx, click_x, click_y_f4, "left", {})
        assert len(g.get(pid_mel).payload["notes"]) == n_before
        assert any("Harmony Lock" in t for t in dctx.toasts)

        # Click G4 (67) at beat 1.0 -> ALLOWED!
        app._handle_track_roll_pointer_down(dctx, click_x, click_y_g4, "left", {})
        assert len(g.get(pid_mel).payload["notes"]) == n_before + 1

        # Toggle to Free via CommandBus -> F4 (65) is now ALLOWED!
        assert app.run_command("view.track_harmony lock=false").ok
        app._handle_track_roll_pointer_down(dctx, click_x, click_y_f4, "left", {})
        assert len(g.get(pid_mel).payload["notes"]) == n_before + 2

        # Fallback: view.track_harmony source=nonexistent fails closed
        r_bad = app.run_command("view.track_harmony source=nonexistent_lane")
        assert not r_bad.ok
    # Fallback: mask from an instrument lane works when chosen
        assert app.run_command(f"view.track_harmony source={l_inst}").ok
        ui.apply(app.notebook.build_update_messages())
        assert len(app._tr_roll_harmony_spans_cache) >= 1


def test_wrk096_phrase_editor_context_mask_and_narrow_add_chords(tmp_path: Path) -> None:
    """Phrase Editor `Mask: ♫ Context` slices Track Chord Lane at Phrase occurrence bar + narrow `+ Chords` stays visible."""
    gesso = pytest.importorskip("gesso")
    app = GessoStudioApp(tmp_path / "ctx_mask_proj", clean_starter=False, enable_audio=False, auto_sync_external=False)
    g = app.controller.graph
    app.run_command('key "E phrygian"')
    tr = g.nodes(kind="track")[0]

    # Before adding Chord Lane: right-click context menu & narrow 1024px toolbar both expose `+ Chords`!
    app.run_command(f"view.focus {tr.id} open_editor=true")
    app._tr_ctx_click_beat = 0.0
    ctx_items = app._build_context_menu_items(g.get(tr.id))
    assert any("Chords Lane" in lbl for lbl, _, _ in ctx_items)
    with gesso.HeadlessSession(app.notebook, 1024, 700, software=True) as ui_narrow:
        msgs_n = app.notebook.build_update_messages()
        ui_narrow.apply(msgs_n)
        wmap_n = {w["id"]: w for w in msgs_n[-1]["doc"]["widgets"]}
        assert "btn_tr_add_chords" in wmap_n

    # Add Chord Lane: Bar 1-2 = Em | F (E phrygian), Bar 3-4 = Dm | G (D dorian)
    pid_a = _make_chord_phrase(g, "00 Phryg", [(0.0, 4.0, [52, 55, 59]), (4.0, 4.0, [53, 57, 60])], bars=2)
    pid_b = _make_chord_phrase(
        g, "01 Dorian", [(0.0, 4.0, [50, 53, 57]), (4.0, 4.0, [55, 59, 62])], bars=2,
        key_changes=[{"bar": 1, "key": "D dorian"}],
    )
    # Melody placed at Bar 3 (beat=8.0) -> its Context mask MUST see Dm [0..4) & G [4..8) in D dorian!
    pid_mel = _make_chord_phrase(g, "Bar3 Melody", [(0.0, 1.0, [62]), (4.0, 1.0, [67])], bars=2)
    l_inst = tr.payload["lanes"][0]["lane_id"]
    assert app.run_command(f"track.add_chord_lane {tr.id} audition=true").ok
    assert app.run_command(f"track.add_clip {tr.id} {pid_a} lane=lane_chords beat=0").ok
    assert app.run_command(f"track.add_clip {tr.id} {pid_b} lane=lane_chords beat=8").ok
    assert app.run_command(f"track.add_clip {tr.id} {pid_mel} lane={l_inst} beat=8").ok

    # Focus Bar3 Melody in Phrase Editor and enable `Mask: ♫ Context`!
    assert app.run_command(f"view.focus {pid_mel} open_editor=true").ok
    r_m = app.run_command(f"phrase.set_mask {pid_mel} context enforce=true")
    assert r_m.ok and r_m.data["mask_phrase_id"] == "__track_context__"

    mask_node = app._active_mask_phrase(g.get(pid_mel))
    assert mask_node is not None and mask_node.id == "__track_context__"
    assert mask_node.payload["key_changes"] == [{"bar": 1, "key": "D dorian"}]
    # Notes at beat 0 of Bar3 Melody's mask are Dm (D=50, F=53, A=57) — NOT Em!
    b0_pcs = {int(n["pitch"]) % 12 for n in mask_node.payload["notes"] if float(n["start_beat"]) == 0.0}
    assert b0_pcs == {2, 5, 9}  # D, F, A!

    # Paint Brush (`phrase.paint`) respects `Mask: ♫ Context` + Lock!
    r_paint = app.run_command(f"phrase.paint {pid_mel} spans=62:0.0:8.0 respect_mask=true")
    assert r_paint.ok  # D4 (62) is in BOTH Dm [0..4) and G [4..8) -> full 8b allowed!
    r_paint_blocked = app.run_command(f"phrase.paint {pid_mel} spans=61:0.0:2.0 respect_mask=true")
    assert not r_paint_blocked.ok  # C#4 (61) blocked by Dm!

    with gesso.HeadlessSession(app.notebook, 1280, 720, software=True) as ui:
        ui.apply(app.notebook.build_update_messages())
        Path("/tmp/wrk096_phrase_context_mask.png").write_bytes(ui.render_png())


def test_bug106_track_duplicate_lands_on_musical_core_end_over_tail(tmp_path: Path) -> None:
    """BUG-106: Dup / Ctrl+D on a clip with a reverb tail places the duplicate at core end (overlapping tail), not after tail."""
    app = GessoStudioApp(tmp_path / "dup_tail_proj", clean_starter=False, enable_audio=False, auto_sync_external=False)
    g = app.controller.graph
    tr = g.nodes(kind="track")[0]
    app.run_command(f"view.focus {tr.id} open_editor=true")

    # Create a realization with 4 bars (16 beats = 8.0s @ 120 BPM) core + 1.5s (3.0 beats) reverb tail = 9.5s total
    rn = g.create_node(
        "realization",
        {
            "engine_id": "guide_synth",
            "audio_sha256": "0" * 64,
            "sample_rate": 44100,
            "duration_sec": "9.5",
            "core_duration_sec": "8.0",
            "lead_in_sec": "0",
            "tail_sec": "1.5",
        },
        name="EPiano With Tail",
    )
    lid = tr.payload["lanes"][0]["lane_id"]
    r_add = app.run_command(f"track.add_clip {tr.id} {rn.id} lane={lid} beat=0")
    assert r_add.ok
    cid = str(r_add.data["clip_id"])

    # Select clip and press Dup / Ctrl+D -> MUST land at beat 16.0 (overlapping the 3-beat tail), NOT 19.0!
    app._tr_rect = (0.0, 0.0, 1200.0, 500.0)
    app.tr_left_beat = 0.0
    app.tr_px_per_beat = 24.0
    app._tr_selected_clip_ids = {cid}
    app._tr_selected_auto_ids.clear()
    app._mark_track_selection_changed()

    class _DummyCtx:
        def toast(self, _msg: str) -> None:
            pass

    app._track_duplicate_selected(_DummyCtx(), from_keyboard=True)
    clips = [cl for cl in g.get(tr.id).payload["clips"] if str(cl.get("source_node_id")) == rn.id]
    assert len(clips) == 2
    starts = sorted(float(cl["start_beat"]) for cl in clips)
    assert starts == [0.0, 16.0]

    # Duplicate a second time -> lands at beat 32.0 (exact bar-locked chain!)
    app._track_duplicate_selected(_DummyCtx(), from_keyboard=True)
    clips2 = [cl for cl in g.get(tr.id).payload["clips"] if str(cl.get("source_node_id")) == rn.id]
    assert sorted(float(cl["start_beat"]) for cl in clips2) == [0.0, 16.0, 32.0]


def test_bug107_chord_lane_hidden_from_piano_roll_ghosts_and_caches_warm(tmp_path: Path) -> None:
    """BUG-107: Chord Lane never leaks into Piano Roll sibling ghosts when Mask is Off, and per-frame caches stay warm."""
    app = GessoStudioApp(tmp_path / "bug107_proj", clean_starter=False, enable_audio=False, auto_sync_external=False)
    g = app.controller.graph
    tr = g.nodes(kind="track")[0]
    pid_ch = _make_chord_phrase(g, "Chords", [(0.0, 4.0, [48, 52, 55]), (4.0, 4.0, [55, 59, 62])], bars=2)
    pid_mel = _make_chord_phrase(g, "Melody", [(0.0, 1.0, [64])], bars=2)
    l_inst = tr.payload["lanes"][0]["lane_id"]
    assert app.run_command(f"track.add_chord_lane {tr.id} audition=true").ok
    assert app.run_command(f"track.add_clip {tr.id} {pid_ch} lane=lane_chords beat=0").ok
    assert app.run_command(f"track.add_clip {tr.id} {pid_mel} lane={l_inst} beat=0").ok
    assert app.run_command(f"view.focus {pid_mel} open_editor=true").ok

    # Chord Lane clips MUST NOT appear in Piano Roll sibling ghosts!
    ctxs = app._active_phrase_track_contexts(g.get(pid_mel))
    assert len(ctxs) == 1
    assert all(s.event.lane_id != "lane_chords" for s in ctxs[0].siblings)
    assert all(s.event.phrase_id != pid_ch for s in ctxs[0].siblings)

    # Enable Mask: Context -> caches populate & stay hot across repeated renders
    assert app.run_command(f"phrase.set_mask {pid_mel} context enforce=false").ok
    app.notebook.build_update_messages()
    assert len(app._tr_harmony_extract_cache) >= 1
    assert len(app._tr_ctx_mask_node_cache) >= 1
    assert len(app._pr_track_ctx_cache) >= 1
    assert len(getattr(app, "_pr_mask_enriched_cache", {})) >= 1
    cached_node_1 = app._active_mask_phrase(g.get(pid_mel))
    cached_node_2 = app._active_mask_phrase(g.get(pid_mel))
    assert cached_node_1 is cached_node_2


def test_bug108_lane_drag_and_move_many_with_pinned_chord_lane(tmp_path: Path) -> None:
    """BUG-108: Lane drag, ▲/▼ buttons, and multi-clip vertical drag stay aligned 1:1 with scrollable lanes when ♫ Chords is pinned."""
    app = GessoStudioApp(tmp_path / "bug108_proj", clean_starter=True, enable_audio=False, auto_sync_external=False)
    g = app.controller.graph
    tr = g.nodes(kind="track")[0]
    assert app.run_command(f"track.add_chord_lane {tr.id} audition=true").ok
    assert app.run_command(f'track.add_lane {tr.id} label="Piano" channel=piano').ok
    assert app.run_command(f'track.add_lane {tr.id} label="Drums" channel=drums').ok
    assert app.run_command(f'track.add_lane {tr.id} label="Bass" channel=bass').ok
    assert app.run_command(f'track.add_lane {tr.id} label="Pad" channel=pad').ok

    # Initial order: lane_chords pinned at raw[0], 5 scrollable lanes below it
    raw_ids = [ln["lane_id"] for ln in g.get(tr.id).payload["lanes"]]
    scroll_ids = [ln["lane_id"] for ln in app._tr_scroll_lanes(g.get(tr.id))]
    assert raw_ids[0] == "lane_chords"
    assert len(scroll_ids) == 5
    l0, l1, l2, l3, l4 = scroll_ids

    # Moving top normal lane UP or moving lane_chords itself is a clean no-op (never swaps above lane_chords!)
    r_top = app.run_command(f"track.move_lane {tr.id} lane_id={l0} dir=up")
    assert r_top.ok and "already at" in r_top.summary
    r_ch = app.run_command(f"track.move_lane {tr.id} lane_id=lane_chords dir=down")
    assert r_ch.ok and "already at" in r_ch.summary
    assert [ln["lane_id"] for ln in g.get(tr.id).payload["lanes"]] == ["lane_chords", l0, l1, l2, l3, l4]

    # Moving top normal lane DOWN moves visibly on the very first click!
    r_dn = app.run_command(f"track.move_lane {tr.id} lane_id={l0} dir=down")
    assert r_dn.ok and "Moved lane" in r_dn.summary
    assert [ln["lane_id"] for ln in app._tr_scroll_lanes(g.get(tr.id))] == [l1, l0, l2, l3, l4]
    assert app.run_command("undo").ok
    assert [ln["lane_id"] for ln in app._tr_scroll_lanes(g.get(tr.id))] == [l0, l1, l2, l3, l4]

    # Headless Gesso vertical lane-header drag tracks the mouse 1:1 both DOWN and UP
    assert app.run_command(f"view.focus {tr.id} open_editor=true").ok
    with app.gesso.HeadlessSession(app.notebook, 1280, 720, software=True) as ui:
        ui.apply(app.notebook.build_update_messages())
        tx, ty, _tw, _th = app._tr_rect
        tr_now = g.get(tr.id)
        view_top = ty + 28.0 + 18.0 + app._tr_chord_lane_h(tr_now)
        lh = app._tr_lane_h(tr_now)
        x0 = tx + 40.0

        # Drag scroll[0] (l0) down 1 lane -> lands at scroll[1], NOT stuck at scroll[0]!
        ui.drag((x0, view_top + lh * 0.5), (x0, view_top + lh * 1.5), steps=6)
        ui.apply(app.notebook.build_update_messages())
        assert [ln["lane_id"] for ln in app._tr_scroll_lanes(g.get(tr.id))] == [l1, l0, l2, l3, l4]
        assert g.get(tr.id).payload["lanes"][0]["lane_id"] == "lane_chords"

        # Drag scroll[3] (l3) up 1 lane -> lands at scroll[2], NOT jumping 2 rows to scroll[1]!
        ui.drag((x0, view_top + lh * 3.5), (x0, view_top + lh * 2.5), steps=6)
        ui.apply(app.notebook.build_update_messages())
        assert [ln["lane_id"] for ln in app._tr_scroll_lanes(g.get(tr.id))] == [l1, l0, l3, l2, l4]
        assert g.get(tr.id).payload["lanes"][0]["lane_id"] == "lane_chords"

    # track.move_many dlane=-5 NEVER shifts audio/draft clips onto lane_chords!
    pid = _make_chord_phrase(g, "Clip", [(0.0, 2.0, [60])], bars=1)
    r_c1 = app.run_command(f"track.add_clip {tr.id} {pid} lane={l1} beat=0")
    r_c2 = app.run_command(f"track.add_clip {tr.id} {pid} lane={l0} beat=4")
    assert r_c1.ok and r_c2.ok
    c1, c2 = str(r_c1.data["clip_id"]), str(r_c2.data["clip_id"])
    assert app.run_command(f"track.move_many {tr.id} clips={c1},{c2} dbeat=0 dlane=-5").ok
    moved = {cl["clip_id"]: cl["lane_id"] for cl in g.get(tr.id).payload["clips"]}
    assert moved[c1] == l1 and moved[c2] == l1
    assert "lane_chords" not in moved.values()
