"""Tests for `WRK-093` / `SPEC-085` Phrase Editor Scissors (`✂ Cut` Tool & `phrase.split`)."""
from __future__ import annotations

from pathlib import Path
import pytest

from core.phrase_split import next_split_part_names, split_phrase_payload
from ui.gesso_app import GessoStudioApp


def test_core_phrase_split_crossing_notes_lyrics_key_changes_and_names() -> None:
    """Pure core split trims crossing notes cleanly, shifts right half to beat 0, splits lyrics & modulations."""
    payload = {
        "name": "Vocal Solo",
        "length_bars": "8",
        "time_sig": "4/4",
        "language": "fi",
        "lyrics_text": "Tanssin mä vain\nkyynelten kans",
        "key_changes": [
            {"bar": 1, "key": "C minor"},
            {"bar": 3, "key": "Eb major"},
            {"bar": 6, "key": "G minor"},
        ],
        "automations": [
            {"auto_id": "a1", "param": "knob.vibrato", "start_beat": 4.0, "duration_beats": 16.0, "points": []},
        ],
        "notes": [
            {"start_beat": "0", "dur_beats": "2", "pitch": 60, "velocity": 80},
            {"start_beat": "2", "dur_beats": "2", "pitch": 62, "velocity": 80},
            {"start_beat": "4", "dur_beats": "2", "pitch": 63, "velocity": 80},
            {"start_beat": "14", "dur_beats": "4", "pitch": 67, "velocity": 90},  # crosses beat 16!
            {"start_beat": "16", "dur_beats": "2", "pitch": 72, "velocity": 96},
            {"start_beat": "20", "dur_beats": "4", "pitch": 70, "velocity": 88},
        ],
    }
    lp, rp = split_phrase_payload(payload, 16.0)
    assert lp["length_bars"] == "4"
    assert rp["length_bars"] == "4"
    # Crossing note (14, dur=4) trimmed to dur=2 on left; NOT duplicated onto right!
    assert [(n["start_beat"], n["dur_beats"], n["pitch"]) for n in lp["notes"]] == [
        ("0", "2", 60),
        ("2", "2", 62),
        ("4", "2", 63),
        ("14", "2", 67),
    ]
    assert [(n["start_beat"], n["dur_beats"], n["pitch"]) for n in rp["notes"]] == [
        ("0", "2", 72),
        ("4", "4", 70),
    ]
    # Key changes carried forward onto bar 1 of right half + shifted bar 6 -> bar 2
    assert lp["key_changes"] == [{"bar": 1, "key": "C minor"}, {"bar": 3, "key": "Eb major"}]
    assert rp["key_changes"] == [{"bar": 1, "key": "Eb major"}, {"bar": 2, "key": "G minor"}]
    # Automation clipped cleanly on left (4..16 -> dur 12) and carried onto right (0..4 -> dur 4)
    assert lp["automations"][0]["duration_beats"] == pytest.approx(12.0)
    assert rp["automations"][0]["start_beat"] == pytest.approx(0.0)
    assert rp["automations"][0]["duration_beats"] == pytest.approx(4.0)
    # Inline lyrics split at syllable boundary
    assert "Tanssin" in lp["lyrics_text"]
    assert "kyynelten" in rp["lyrics_text"] or "kans" in rp["lyrics_text"]

    # Sequential `Pt N` naming without nested suffixes
    assert next_split_part_names("Violin", {"Violin"}, in_place=True) == ("Violin Pt 1", "Violin Pt 2")
    assert next_split_part_names("Violin Pt 2", {"Violin Pt 1", "Violin Pt 2"}, in_place=True) == (
        "Violin Pt 2",
        "Violin Pt 3",
    )

    # NEG-01: out-of-range cut beat raises ValueError
    with pytest.raises(ValueError):
        split_phrase_payload(payload, 0.0)
    with pytest.raises(ValueError):
        split_phrase_payload(payload, 32.0)


def test_pos01_pos02_neg01_phrase_split_chain_undo_and_non_destructive_takes(tmp_path: Path) -> None:
    """POS-01, POS-02 & NEG-01: 3-snip rapid chain ('naps, naps, naps'), 1-step Undo, and take safety."""
    with GessoStudioApp(tmp_path / "proj_wrk093_cmd", enable_audio=False) as app:
        g = app.controller.graph
        # Create editable 16-bar phrase with 4 distinct 4-bar motifs
        r_cr = app.run_command('phrase.create name="Violin Jam" bars=16', toast=False)
        assert r_cr.ok
        pid = str(r_cr.data["node"]["id"])
        for bar_i, pitch in enumerate((60, 64, 67, 72)):
            assert app.run_command(f"note.add {pid} beat={bar_i * 16} dur=2 pitch={pitch} vel=90", toast=False).ok

        # NEG-01: out-of-range beat fails closed without mutating graph or undo stack
        undo_n = len(g._undo_stack)
        assert not app.run_command(f"phrase.split {pid} beat=0", toast=False).ok
        assert not app.run_command(f"phrase.split {pid} beat=64", toast=False).ok
        assert len(g._undo_stack) == undo_n

        # POS-01: 3 sequential snips -> Pt 1, Pt 2, Pt 3, Pt 4 with right half auto-chambered each time!
        r1 = app.run_command(f"phrase.split {pid} beat=16", toast=False)
        assert r1.ok and not r1.data["kept_original"]
        assert r1.data["left_label"] == "Violin Jam Pt 1"
        assert r1.data["right_label"] == "Violin Jam Pt 2"
        p2 = str(r1.data["right_phrase_id"])
        assert app.focal_node_id == p2 and app.selection_by_kind["phrase"] == p2

        r2 = app.run_command(f"phrase.split {p2} beat=16", toast=False)
        assert r2.ok and r2.data["left_label"] == "Violin Jam Pt 2"
        assert r2.data["right_label"] == "Violin Jam Pt 3"
        p3 = str(r2.data["right_phrase_id"])
        assert app.focal_node_id == p3

        r3 = app.run_command(f"phrase.split {p3} beat=16", toast=False)
        assert r3.ok and r3.data["left_label"] == "Violin Jam Pt 3"
        assert r3.data["right_label"] == "Violin Jam Pt 4"
        p4 = str(r3.data["right_phrase_id"])
        assert app.focal_node_id == p4

        # Verify all 4 clean 4-bar phrases hold their exact shifted pitch at beat 0
        for nid, exp_p in ((pid, 60), (p2, 64), (p3, 67), (p4, 72)):
            pn = g.get(nid)
            assert pn.payload["length_bars"] == "4"
            assert [(n["start_beat"], n["pitch"]) for n in pn.payload["notes"]] == [("0", exp_p)]

        # 1-step Undo reverses snip 3 atomically (removes Pt 4 and restores Pt 3 to 8 bars!)
        assert app.run_command("history.undo", toast=False).ok
        assert p4 not in g
        assert g.get(p3).payload["length_bars"] == "8"
        assert len(g.get(p3).payload["notes"]) == 2

        # POS-02: Phrase with downstream Take (`phrase_piano` -> guide_synth take) splits NON-DESTRUCTIVELY!
        r_tk = app.controller.command_render(
            {"phrase_id": "phrase_piano", "voice_id": "voice_piano", "engine_id": "guide_synth", "seed": 7}
        )
        tk_id = str(r_tk["node"]["id"])
        assert tk_id in g and not g.is_stale(tk_id)
        orig_p = g.get("phrase_piano")
        orig_bars = orig_p.payload["length_bars"]
        r_nd = app.run_command("phrase.split phrase_piano beat=8", toast=False)
        assert r_nd.ok and r_nd.data["kept_original"] is True
        assert g.get("phrase_piano").payload["length_bars"] == orig_bars
        assert not g.is_stale(tk_id)
        assert r_nd.data["left_phrase_id"] != "phrase_piano"
        assert app.focal_node_id == r_nd.data["right_phrase_id"]


def test_wrk093_headless_scissors_tool_hover_guide_and_click_chain_png(tmp_path: Path) -> None:
    """Interactive Phrase Editor `✂ Cut` button, `C` hotkey, live amber hover guide & rapid click-to-split."""
    gesso = pytest.importorskip("gesso")
    with GessoStudioApp(tmp_path / "proj_wrk093_ui", enable_audio=False) as app:
        r_cr = app.run_command('phrase.create name="Jazz Solo" bars=12', toast=False)
        assert r_cr.ok
        pid = str(r_cr.data["node"]["id"])
        for b, p in ((0, 60), (4, 63), (16, 67), (20, 70), (32, 72)):
            assert app.run_command(f"note.add {pid} beat={b} dur=2 pitch={p} vel=92", toast=False).ok
        app.focal_node_id = pid
        app.selection_by_kind["phrase"] = pid
        app.view_mode = "editor"
        app.pr_px_per_beat = 24.0  # fit 12 bars nicely on 1280x720

        with gesso.HeadlessSession(app.notebook, 1280, 720, software=True) as ui:
            msgs = app.notebook.build_update_messages()
            ui.apply(msgs)
            wmap = {w["id"]: w for w in msgs[-1]["doc"]["widgets"]}
            assert "btn_pr_cut_mode" in wmap
            cr = wmap["btn_pr_cut_mode"]["rect"]

            # 1. Click `✂ Cut` button to arm Scissors mode
            ui.click(cr[0] + cr[2] * 0.5, cr[1] + cr[3] * 0.5)
            ui.apply(app.notebook.build_update_messages())
            assert getattr(app, "_pr_cut_mode", False) is True

            # 2. Hover over Piano Roll at Bar 5 (beat 16) -> renders glowing amber scissor guide + `✂ B5 (16b)` pill!
            pr_x, pr_y, _pr_w, pr_h = app._pr_rect
            cut_x = pr_x + 52.0 + 16.0 * app.pr_px_per_beat  # KEY_RAIL_W=52
            cut_y = pr_y + pr_h * 0.5
            ui.pointer_move(cut_x, cut_y)
            ui.apply(app.notebook.build_update_messages())
            assert app._pr_cut_hover_beat == pytest.approx(16.0)
            Path("/tmp/wrk093_phrase_scissors_guide.png").write_bytes(ui.render_png())

            # 3. Click #1 ('naps!') -> splits into Pt 1 (4b) + Pt 2 (8b), chambers Pt 2 at beat 0, keeps Cut ON!
            ui.click(cut_x, cut_y)
            ui.apply(app.notebook.build_update_messages())
            assert getattr(app, "_pr_cut_mode", False) is True
            p2_id = app.focal_node_id
            assert p2_id is not None and p2_id != pid
            assert app.controller.graph.get(p2_id).name == "Jazz Solo Pt 2"
            assert app.controller.graph.get(p2_id).payload["length_bars"] == "8"
            assert app.pr_left_beat == pytest.approx(0.0)

            # 4. Click #2 ('naps!') at Bar 5 (beat 16) of Pt 2 -> Pt 2 (4b) + Pt 3 (4b), chambers Pt 3!
            ui.click(cut_x, cut_y)
            ui.apply(app.notebook.build_update_messages())
            p3_id = app.focal_node_id
            assert p3_id is not None and p3_id != p2_id
            assert app.controller.graph.get(p3_id).name == "Jazz Solo Pt 3"
            assert app.controller.graph.get(p3_id).payload["length_bars"] == "4"

            # 5. Press `Esc` -> exits Scissors mode cleanly without leaving editor!
            ui.key("Escape")
            ui.apply(app.notebook.build_update_messages())
            assert getattr(app, "_pr_cut_mode", False) is False
            assert app.view_mode == "editor"


def test_wrk114_phrase_split_live_provenance_cascade_recompute_and_fx_bar(tmp_path: Path) -> None:
    """WRK-114 (`SPEC-100`): Splitting a derived phrase creates live `phrase.split` derivations (`left`/`right`) with DAG lineage, live cascade, recompute, chained splits, and `ƒ SPLIT` FX strip."""
    gesso = pytest.importorskip("gesso")
    with GessoStudioApp(tmp_path / "proj_wrk114_split", clean_starter=True, enable_audio=False) as app:
        g = app.controller.graph
        # Build a 4-bar chord phrase -> derive a 4-bar arpeggio (`phrase.arpeggiate`)
        r_ch = app.run_command('phrase.chords "I | V | vi | IV" voicing=close', toast=False)
        assert r_ch.ok
        ch_id = str(r_ch.data["node"]["id"])
        r_arp = app.run_command(f"phrase.arpeggiate {ch_id} pattern=up rate=0.5 octaves=1", toast=False)
        assert r_arp.ok
        arp_id = str(r_arp.data["node"]["id"])

        # POS-01: Split derived `phrase.arpeggiate` at beat 8 (2b + 2b) -> live `phrase.split` derivations in 1 Undo!
        undo_before = len(g._undo_stack)
        r_sp = app.run_command(f"phrase.split {arp_id} beat=8", toast=False)
        assert r_sp.ok
        assert r_sp.data["kept_original"] is True
        assert r_sp.data["derived"] is True
        assert len(g._undo_stack) == undo_before + 1
        l_id = str(r_sp.data["left_phrase_id"])
        r_id = str(r_sp.data["right_phrase_id"])
        ln = g.get(l_id)
        rn = g.get(r_id)
        assert ln.is_derived and ln.origin is not None and ln.origin.command == "phrase.split" and ln.origin.output_key == "left"
        assert rn.is_derived and rn.origin is not None and rn.origin.command == "phrase.split" and rn.origin.output_key == "right"
        assert ln.origin.inputs == {"phrase": (arp_id,)}
        assert rn.origin.inputs == {"phrase": (arp_id,)}
        assert float(ln.origin.params["cut_beat"]) == pytest.approx(8.0)
        assert ln.payload["length_bars"] == "2" and rn.payload["length_bars"] == "2"

        # Live parent derivation edit (`pattern=up -> down`) cascades automatically into BOTH split halves!
        old_l_pitches = [int(n["pitch"]) for n in ln.payload["notes"]]
        old_r_pitches = [int(n["pitch"]) for n in rn.payload["notes"]]
        assert app.run_command(f"phrase.edit_derivation {arp_id} pattern=down", toast=False).ok
        assert not g.is_stale(l_id) and not g.is_stale(r_id)
        assert [int(n["pitch"]) for n in g.get(l_id).payload["notes"]] != old_l_pitches
        assert [int(n["pitch"]) for n in g.get(r_id).payload["notes"]] != old_r_pitches

        # Upstream raw source edit marks `arp_id`, `l_id`, `r_id` STALE -> `node.recompute r_id` topologically refreshes both!
        prog_id = g.get(ch_id).origin.inputs["progression"][0]
        assert app.run_command(f'node.set {prog_id} "I | IV | V | I"', toast=False).ok
        assert g.is_stale(ch_id) and g.is_stale(arp_id) and g.is_stale(r_id)
        assert app.run_command(f"node.recompute {r_id}", toast=False).ok
        assert not g.is_stale(ch_id) and not g.is_stale(arp_id) and not g.is_stale(r_id)

        # POS-02: Chained split on `r_id` (`beat=4`) preserves full lineage (`ch_id -> arp_id -> r_id -> r2_id`)
        r_sp2 = app.run_command(f"phrase.split {r_id} beat=4", toast=False)
        assert r_sp2.ok and r_sp2.data["derived"] is True
        r2_id = str(r_sp2.data["right_phrase_id"])
        assert g.get(r2_id).origin.inputs == {"phrase": (r_id,)}
        assert g.get(r2_id).payload["length_bars"] == "1"
        assert app.run_command("history.undo", toast=False).ok
        assert r2_id not in g

        # Live `ƒ SPLIT` FX bar in Phrase Editor (`Cut −`/`Cut +` adjusts `cut_beat` live in 1 Undo!)
        assert app.run_command(f"view.focus {r_id} open_editor=true", toast=False).ok
        with gesso.HeadlessSession(app.notebook, 1280, 720, software=True) as ui:
            msgs = app.notebook.build_update_messages()
            ui.apply(msgs)
            wmap = {w["id"]: w for w in msgs[-1]["doc"]["widgets"]}
            assert "btn_pfx_goto_src" in wmap and "btn_pfx_sp_dec" in wmap and "btn_pfx_sp_inc" in wmap
            Path("/tmp/wrk114_split_fx_bar_1280.png").write_bytes(ui.render_png())
            rb = wmap["btn_pfx_sp_inc"]["rect"]
            ui.click(rb[0] + rb[2] * 0.5, rb[1] + rb[3] * 0.5)
            assert float(g.get(r_id).origin.params["cut_beat"]) == pytest.approx(12.0)
            assert g.get(r_id).payload["length_bars"] == "1"
            assert app.run_command("history.undo", toast=False).ok
            assert float(g.get(r_id).origin.params["cut_beat"]) == pytest.approx(8.0)

        # NEG-01: Unreferenced raw phrase with `derived=true` creates live derived split; `keep_orig=false derived=true` fails closed
        r_raw = app.run_command('phrase.create "Raw Jam" bars=4', toast=False)
        raw_id = str(r_raw.data["node"]["id"])
        assert app.run_command(f"note.add {raw_id} start=0 dur=2 pitch=60", toast=False).ok
        assert not app.run_command(f"phrase.split {raw_id} beat=8 keep_orig=false derived=true", toast=False).ok
        r_raw_der = app.run_command(f"phrase.split {raw_id} beat=8 derived=true", toast=False)
        assert r_raw_der.ok and r_raw_der.data["derived"] is True and r_raw_der.data["kept_original"] is True
        assert g.get(str(r_raw_der.data["left_phrase_id"])).origin.command == "phrase.split"

