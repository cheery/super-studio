"""Tests for WRK-091 / SPEC-084: Track Selection -> Reusable Nested Section (`track.make_section` & `track.unpack_section`)."""
from __future__ import annotations

from decimal import Decimal
from pathlib import Path
import wave

import numpy as np

from core.graph import ProvenanceGraph
from ui.commands import CommandBus, StudioApp, format_command
from ui.gesso_app import GessoStudioApp


def _read_wav_f32(path: Path) -> np.ndarray:
    with wave.open(str(path), "rb") as wf:
        raw = wf.readframes(wf.getnframes())
        nch = wf.getnchannels()
    arr = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
    return arr.reshape(-1, nch)


def test_wrk091_make_and_unpack_section_command_undo_and_audio_parity(tmp_path: Path) -> None:
    """POS-1/POS-2/NEG-1: Grouping multi-lane clips + automation into a nested Section preserves exact audio, 1-step Undo, and clean Unpack."""
    proj = tmp_path / "proj_sec"
    app = StudioApp(proj)
    bus = CommandBus(app)
    g = app.graph

    # Render two quick guide-synth takes and place them across two lanes starting at beat 16
    r1 = app.command_render({"phrase_id": "phrase_piano", "voice_id": "voice_piano", "engine_id": "guide_synth", "seed": 1})
    r2 = app.command_render({"phrase_id": "phrase_vocal", "voice_id": "voice_piano", "engine_id": "guide_synth", "seed": 2})
    tk1 = str(r1["node"]["id"])
    tk2 = str(r2["node"]["id"])

    tr = g.get("track_song")
    tp = dict(tr.payload)
    tp["length_bars"] = Decimal("12")
    tp["clips"] = [
        {
            "clip_id": "c_intro",
            "source_node_id": tk1,
            "realization_id": tk1,
            "lane_id": "lane_piano",
            "channel": "piano",
            "start_beat": Decimal("0"),
            "gain_db": Decimal("0"),
            "trim_start_sec": Decimal("0"),
            "label": "Intro",
        },
        {
            "clip_id": "c_a_pno",
            "source_node_id": tk1,
            "realization_id": tk1,
            "lane_id": "lane_piano",
            "channel": "piano",
            "start_beat": Decimal("16"),
            "gain_db": Decimal("0"),
            "trim_start_sec": Decimal("0"),
            "label": "A Piano",
        },
        {
            "clip_id": "c_a_voc",
            "source_node_id": tk2,
            "realization_id": tk2,
            "lane_id": "lane_vocal",
            "channel": "lead_vocal",
            "start_beat": Decimal("20"),
            "gain_db": Decimal("-1"),
            "trim_start_sec": Decimal("0"),
            "label": "A Lead",
        },
    ]
    g.update_node(tr.id, payload=tp)
    ra = bus.execute("track.add_auto track_song channel=piano param=gain_db beat=16 dur=4 from=-6 to=0")
    assert ra.ok
    auto_id = str(ra.data["auto_id"])

    # Baseline offline mixdown BEFORE grouping into Section (on cloned graph so undo stack stays pure!)
    mix_before = app.runner.render_track_against_mixer(ProvenanceGraph.from_dict(g.to_dict()), "track_song", "mix_master")
    wav_before = _read_wav_f32(Path(mix_before.audio_path))

    # NEG-1: Fail-closed validation checks
    assert not bus.execute("track.make_section track_song clips=").ok
    assert not bus.execute("track.make_section track_song clips=does_not_exist").ok
    assert not bus.execute("track.unpack_section track_song clip_id=c_intro").ok

    # POS-1: Pack `c_a_pno` + `c_a_voc` + `auto_id` into a reusable nested Section!
    res = bus.execute(f"track.make_section track_song clips=c_a_pno,c_a_voc autos={auto_id}")
    assert res.ok, res.error
    sec_id = str(res.data["section_track_id"])
    sec_cid = str(res.data["clip_id"])
    assert res.data["section_name"] == "Section 1"
    assert res.data["start_beat"] == "16"

    sec = g.get(sec_id)
    assert sec.kind == "track"
    assert sec.name == "Section 1"
    assert len(sec.payload["clips"]) == 2
    assert len(sec.payload["automations"]) == 1
    # Inner beats shifted cleanly relative to beat 16 -> 0 and 4!
    inner_starts = sorted(float(c["start_beat"]) for c in sec.payload["clips"])
    assert inner_starts == [0.0, 4.0]
    assert float(sec.payload["automations"][0]["start_beat"]) == 0.0

    # Parent track now has `c_intro` + 1 nested `Section 1` clip at beat 16, and 0 top-level automations
    tr_after = g.get("track_song")
    assert len(tr_after.payload["clips"]) == 2
    assert len(tr_after.payload.get("automations") or ()) == 0
    sec_clip = next(c for c in tr_after.payload["clips"] if c["clip_id"] == sec_cid)
    assert sec_clip["source_node_id"] == sec_id
    assert float(sec_clip["start_beat"]) == 16.0
    assert sec_clip["channel"] == ""

    # Sample-exact audio parity before vs after grouping (on cloned graph so undo stack stays pure!)
    mix_after = app.runner.render_track_against_mixer(ProvenanceGraph.from_dict(g.to_dict()), "track_song", "mix_master")
    wav_after = _read_wav_f32(Path(mix_after.audio_path))
    n_cmp = min(len(wav_before), len(wav_after))
    assert float(np.max(np.abs(wav_before[:n_cmp] - wav_after[:n_cmp]))) < 1e-4

    # 1-step Undo restores all 3 original clips + 1 auto AND deletes `Section 1` atomically!
    assert bus.execute("undo").ok
    assert sec_id not in g
    assert len(g.get("track_song").payload["clips"]) == 3
    assert len(g.get("track_song").payload["automations"]) == 1

    # Redo restores `Section 1`, then POS-2 `track.unpack_section` expands clips back at beat 16
    assert bus.execute("redo").ok
    assert sec_id in g
    unp = bus.execute(f"track.unpack_section track_song clip_id={sec_cid}")
    assert unp.ok, unp.error
    assert len(unp.data["clip_ids"]) == 2
    assert len(unp.data["auto_ids"]) == 1
    assert sec_id in g  # Original section track stays reusable in DAG!
    tr_unp = g.get("track_song")
    assert len(tr_unp.payload["clips"]) == 3
    unp_starts = sorted(float(c["start_beat"]) for c in tr_unp.payload["clips"] if c["clip_id"] != "c_intro")
    assert unp_starts == [16.0, 20.0]


def test_wrk091_gesso_track_bulk_section_button_context_menu_and_pngs(tmp_path: Path) -> None:
    """Verify `⊞ Section` in Track Bulk Bar, right-click context menu `⊞ Make Section`, `⊟ Unpack`, and clean PNG renders."""
    with GessoStudioApp(tmp_path / "proj_sec_ui", enable_audio=False) as studio:
        r1 = studio.controller.command_render({"phrase_id": "phrase_piano", "voice_id": "voice_piano", "engine_id": "guide_synth", "seed": 1})
        tk1 = str(r1["node"]["id"])
        r2 = studio.controller.command_render({"phrase_id": "phrase_vocal", "voice_id": "voice_piano", "engine_id": "guide_synth", "seed": 2})
        tk2 = str(r2["node"]["id"])
        assert studio.run_command(f"track.add_clip track_song {tk1} lane=lane_piano beat=8").ok
        assert studio.run_command(f"track.add_clip track_song {tk2} lane=lane_vocal beat=8").ok
        assert studio.run_command("focus track_song open_editor=true").ok

        tr = studio.controller.graph.get("track_song")
        cids = [str(c["clip_id"]) for c in tr.payload["clips"]]
        assert len(cids) >= 2

        gesso = studio.gesso
        with gesso.HeadlessSession(studio.notebook, 1280, 720, software=True) as ui:
            # 1. Multi-select 2 clips -> `⊞ Section` appears in Bulk Selection Bar!
            studio._tr_selected_clip_ids = set(cids[:2])
            msgs = studio.notebook.build_update_messages()
            ui.apply(msgs)
            wmap = {w["id"]: w for w in msgs[-1]["doc"]["widgets"]}
            assert "btn_tr_make_section" in wmap
            assert wmap["btn_tr_make_section"]["label"] == "⊞ Section"
            Path("/tmp/wrk091_track_bulk_make_section.png").write_bytes(ui.render_png())

            # 2. Right-click context menu on selected clip offers `⊞ Make Section (2 clips)`
            first_src = str(tr.payload["clips"][0]["source_node_id"])
            ctx_items = studio._build_track_clip_context_items(studio.controller.graph.get(first_src))
            assert any("Make Section (2 clips)" in lbl for lbl, _cmd, _col in ctx_items)
            studio.open_context_menu(first_src, 360.0, 240.0)
            ui.apply(studio.notebook.build_update_messages())
            Path("/tmp/wrk091_track_ctx_make_section.png").write_bytes(ui.render_png())
            studio._context_menu = None
            ui.apply(studio.notebook.build_update_messages())

            # 3. Click `⊞ Section` -> creates nested Section 1, selects it, and switches single-clip bar to `⊟ Unpack`!
            r_btn = wmap["btn_tr_make_section"]["rect"]
            ui.click(r_btn[0] + r_btn[2] * 0.5, r_btn[1] + r_btn[3] * 0.5)
            msgs2 = studio.notebook.build_update_messages()
            ui.apply(msgs2)
            assert len(studio._tr_selected_clip_ids) == 1
            sec_tr = next((t for t in studio.controller.graph.nodes(kind="track") if t.name == "Section 1"), None)
            assert sec_tr is not None
            wmap2 = {w["id"]: w for w in msgs2[-1]["doc"]["widgets"]}
            assert "btn_tr_unpack_section" in wmap2
            Path("/tmp/wrk091_track_section_selected_unpack.png").write_bytes(ui.render_png())

            # 4. Context menu on nested section clip offers `⊟ Unpack Section to Track`
            ctx_sec = studio._build_track_clip_context_items(sec_tr)
            assert any("Unpack Section" in lbl for lbl, _cmd, _col in ctx_sec)

            # 5. Click `⊟ Unpack` -> expands clips back cleanly!
            r_unp = wmap2["btn_tr_unpack_section"]["rect"]
            ui.click(r_unp[0] + r_unp[2] * 0.5, r_unp[1] + r_unp[3] * 0.5)
            ui.apply(studio.notebook.build_update_messages())
            assert len(studio.controller.graph.get("track_song").payload["clips"]) == len(cids)
            assert len(studio._tr_selected_clip_ids) == 2


def test_track_swap_clip_live_cycle_buttons_context_menu_and_undo(tmp_path: Path) -> None:
    """Verify `track.swap_clip`, compact `◀`/`▶` cycle buttons next to `✂ Split`, context menu `⇄ Swap:`, and 1-step Undo."""
    from ui.gesso_app import GessoStudioApp

    with GessoStudioApp(tmp_path / "proj_swap", enable_audio=False) as studio:
        # Render two distinct sibling takes for the same voice on `track_song`
        ph1 = studio.controller.graph.nodes(kind="phrase")[0]
        v1 = studio.controller.graph.nodes(kind="voice")[0]
        r1 = studio.controller.command_render({"phrase_id": ph1.id, "voice_id": v1.id, "seed": 42})
        t1_id = str(r1["node"]["id"])

        r_ph2 = studio.run_command(f'phrase.transpose {ph1.id} 5 name="Variation B"')
        assert r_ph2.ok
        ph2_id = str(r_ph2.data["node"]["id"])
        r2 = studio.controller.command_render({"phrase_id": ph2_id, "voice_id": v1.id, "seed": 42})
        t2_id = str(r2["node"]["id"])

        tr = studio.controller.graph.get("track_song")
        ln_id = str(tr.payload["lanes"][0]["lane_id"])
        rc = studio.run_command(f"track.add_clip track_song {t1_id} lane={ln_id} beat=4")
        assert rc.ok
        cid = str(studio.controller.graph.get("track_song").payload["clips"][-1]["clip_id"])
        assert studio.run_command("view.focus track_song open_editor=true").ok

        with studio.gesso.HeadlessSession(studio.notebook, 1280, 800, software=True) as ui:
            studio._tr_selected_clip_id = cid
            studio._tr_selected_clip_ids = {cid}
            studio.selected_realization_id = t1_id
            msgs = studio.notebook.build_update_messages()
            ui.apply(msgs)
            wmap = {w["id"]: w for w in msgs[-1]["doc"]["widgets"]}
            assert "btn_tr_swap_prev" in wmap and "btn_tr_swap_next" in wmap
            # Verify zero overlap with `▶ Play Take`
            if "btn_play_take" in wmap:
                rn_rect = wmap["btn_tr_swap_next"]["rect"]
                pt_rect = wmap["btn_play_take"]["rect"]
                assert rn_rect[0] + rn_rect[2] <= pt_rect[0] + 0.5
            Path("/tmp/track_swap_clip_bar.png").write_bytes(ui.render_png())

            # Right-click context menu lists `⇄ Swap: ...` for sibling take `t2_id`
            ctx_items = studio._build_track_clip_context_items(studio.controller.graph.get(t1_id))
            assert any("⇄ Swap:" in lbl and t2_id in cmd for lbl, cmd, _col in ctx_items)
            studio.open_context_menu(t1_id, 380.0, 220.0)
            ui.apply(studio.notebook.build_update_messages())
            Path("/tmp/track_swap_clip_ctx.png").write_bytes(ui.render_png())
            studio._context_menu = None
            ui.apply(studio.notebook.build_update_messages())

            # Click `▶` -> swaps clip in-place to `t2_id` preserving exact start_beat=4 and lane!
            r_nxt = wmap["btn_tr_swap_next"]["rect"]
            ui.click(r_nxt[0] + r_nxt[2] * 0.5, r_nxt[1] + r_nxt[3] * 0.5)
            ui.apply(studio.notebook.build_update_messages())
            cl_after = next(c for c in studio.controller.graph.get("track_song").payload["clips"] if c["clip_id"] == cid)
            assert cl_after["source_node_id"] == t2_id
            assert float(cl_after["start_beat"]) == 4.0
            assert cl_after["lane_id"] == ln_id

            # 1-step Undo restores `t1_id` cleanly!
            assert studio.run_command("undo").ok
            cl_undone = next(c for c in studio.controller.graph.get("track_song").payload["clips"] if c["clip_id"] == cid)
            assert cl_undone["source_node_id"] == t1_id


def test_track_hotkey_a_drops_rendered_revolver_phrase_at_yellow_cursor(tmp_path: Path) -> None:
    """Pressing `A` in Track View renders/reuses chambered Revolver Phrase+Voice right under the yellow cursor."""
    from ui.gesso_app import GessoStudioApp

    with GessoStudioApp(tmp_path / "proj_key_a", enable_audio=False) as studio:
        ph = studio.controller.graph.nodes(kind="phrase")[0]
        vn = studio.controller.graph.nodes(kind="voice")[0]
        # Pre-render take so reuse is immediate and deterministic without waiting on background thread
        r_tk = studio.controller.command_render({"phrase_id": ph.id, "voice_id": vn.id, "seed": studio.seed_value})
        tk_id = str(r_tk["node"]["id"])

        studio.selected_phrase_id = ph.id
        studio.selected_voice_id = vn.id
        assert studio.run_command("view.focus track_song open_editor=true").ok
        tr = studio.controller.graph.get("track_song")
        # Even if Automation lane is selected, `A` avoids `lane_auto` and picks a playable lane!
        studio._tr_selected_lane_id = "lane_auto"
        studio._tr_cursor_beat = 10.0
        before_n = len(tr.payload.get("clips") or ())

        with studio.gesso.HeadlessSession(studio.notebook, 1280, 800, software=True) as ui:
            ui.apply(studio.notebook.build_update_messages())
            # Press `A` while Help modal is open -> must NOT drop a clip
            studio.show_help = True
            ui.key("a")
            ui.apply(studio.notebook.build_update_messages())
            assert len(studio.controller.graph.get("track_song").payload["clips"]) == before_n
            studio.show_help = False

            # Press `A` normally -> drops rendered Take right at beat 10.0 on a playable lane!
            ui.key("a")
            ui.apply(studio.notebook.build_update_messages())
            clips_after = studio.controller.graph.get("track_song").payload["clips"]
            assert len(clips_after) == before_n + 1
            dropped = clips_after[-1]
            assert float(dropped["start_beat"]) == 10.0
            assert dropped["source_node_id"] == tk_id
            assert dropped["lane_id"] != "lane_auto"
            assert studio._tr_selected_clip_id == dropped["clip_id"]

            # 1-step Undo removes the dropped clip cleanly
            assert studio.run_command("undo").ok
            assert len(studio.controller.graph.get("track_song").payload["clips"]) == before_n
