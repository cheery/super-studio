"""Tests for `WRK-041`: Track Lane Mute & Solo buttons (core schema, flatten_track, CommandBus & Gesso UI)."""
from __future__ import annotations

from pathlib import Path
import sys

from ui.commands import CommandBus
from ui.server import StudioApp


def _import_gesso():
    for candidate in (Path("/home/henri/gesso/python"), Path.home() / "gesso" / "python"):
        if candidate.is_dir() and str(candidate) not in sys.path:
            sys.path.insert(0, str(candidate))
            break
    import gesso  # type: ignore

    return gesso


def test_wrk041_track_lane_mute_solo_schema_flatten_nested_and_undo(tmp_path: Path) -> None:
    app = StudioApp(tmp_path / "lane_ms_proj")
    bus = CommandBus(app)
    g = app.graph

    # Render two distinct guide takes
    r1 = bus.execute("render.run phrase_piano voice_piano engine=guide_synth")
    assert r1.ok
    take1 = str(r1.data["node"]["id"])
    r2 = bus.execute("render.run phrase_vocal voice_vocal engine=guide_synth")
    assert r2.ok
    take2 = str(r2.data["node"]["id"])

    # Create a 3-lane track (lanes 1 & 2 even share the SAME Mixer channel `piano`!)
    r_tr = bus.execute('track.create "Test Track" bars=8')
    assert r_tr.ok
    tid = str(r_tr.data["node"]["id"])
    orig_hash = g.get(tid).content_hash
    # Legacy hash preservation: no `mute` or `solo` keys stored when False
    for ln in g.get(tid).payload["lanes"]:
        assert "mute" not in ln
        assert "solo" not in ln

    assert bus.execute(f"track.add_lane {tid} label=AltPiano channel=piano").ok
    l3_id = str(g.get(tid).payload["lanes"][-1]["lane_id"])

    assert bus.execute(f"track.add_clip {tid} {take1} lane=lane_1 beat=0 channel=piano").ok
    assert bus.execute(f"track.add_clip {tid} {take2} lane=lane_2 beat=0 channel=lead_vocal").ok
    assert bus.execute(f"track.add_clip {tid} {take1} lane={l3_id} beat=4 channel=piano").ok

    # Unmuted baseline: all 3 clips emitted
    flat_all, _ = app.runner.flatten_track(g, tid)
    assert len(flat_all) == 3

    # Mute lane_1 -> only lane_2 and lane_3 clips emitted (even though lane_1 & lane_3 share channel `piano`!)
    r_m1 = bus.execute(f"track.update_lane {tid} lane_id=lane_1 mute=true")
    assert r_m1.ok
    assert g.get(tid).payload["lanes"][0].get("mute") is True
    flat_m1, _ = app.runner.flatten_track(g, tid)
    assert len(flat_m1) == 2
    assert [round(c["start_beat"], 2) for c in flat_m1] == [0.0, 4.0]
    assert [c["channel"] for c in flat_m1] == ["lead_vocal", "piano"]

    # 1-step Undo unmutes lane_1 and drops the `mute` key cleanly
    assert bus.execute("history.undo").ok
    assert "mute" not in g.get(tid).payload["lanes"][0]
    assert len(app.runner.flatten_track(g, tid)[0]) == 3

    # Solo lane_2 -> ONLY lane_2 emitted
    assert bus.execute(f"track.update_lane {tid} lane_id=lane_2 solo=true").ok
    flat_s2, _ = app.runner.flatten_track(g, tid)
    assert len(flat_s2) == 1
    assert flat_s2[0]["realization_id"] == take2

    # Precedence: if lane_2 is BOTH soloed and muted, lane_2 is silenced (`muted || (any_solo && !solo)`)
    assert bus.execute(f"track.update_lane {tid} lane_id=lane_2 mute=true").ok
    assert app.runner.flatten_track(g, tid)[0] == []
    assert bus.execute(f"track.update_lane {tid} lane_id=lane_2 mute=false").ok

    # Nested track honors inner lane solo recursively!
    r_outer = bus.execute('track.create "Outer Track" bars=8')
    assert r_outer.ok
    outer_id = str(r_outer.data["node"]["id"])
    assert bus.execute(f"track.add_clip {outer_id} {tid} lane=lane_1 beat=4").ok
    flat_outer, _ = app.runner.flatten_track(g, outer_id)
    assert len(flat_outer) == 1
    assert flat_outer[0]["realization_id"] == take2
    assert round(flat_outer[0]["start_beat"], 2) == 4.0

    # Unsoloing lane_2 returns clean payload without `solo` key
    assert bus.execute(f"track.update_lane {tid} lane_id=lane_2 solo=false").ok
    assert "solo" not in g.get(tid).payload["lanes"][1]
    assert orig_hash != g.get(tid).content_hash  # clips & lane 3 exist


def test_wrk041_gesso_track_lane_mute_solo_clicks_derived_and_png(tmp_path: Path) -> None:
    gesso = _import_gesso()
    from ui.gesso_app import GessoStudioApp, TR_HEADER_H, TR_LANE_W, TR_RULER_H

    studio = GessoStudioApp(tmp_path / "gesso_lane_ms", enable_audio=True, start_audio_device=False)
    try:
        g = studio.controller.graph
        r1 = studio.run_command("render.run phrase_piano voice_piano engine=guide_synth")
        assert r1.ok
        take1 = str(r1.data["node"]["id"])
        r2 = studio.run_command("render.run phrase_vocal voice_vocal engine=guide_synth")
        assert r2.ok
        take2 = str(r2.data["node"]["id"])

        r_tr = studio.run_command('track.create "Band Mix" bars=8')
        assert r_tr.ok
        tid = str(r_tr.data["node"]["id"])
        assert studio.run_command(f"track.add_lane {tid} label=Strings channel=strings").ok
        l3_id = str(g.get(tid).payload["lanes"][-1]["lane_id"])
        assert studio.run_command(f"track.add_clip {tid} {take1} lane=lane_1 beat=0 channel=piano").ok
        assert studio.run_command(f"track.add_clip {tid} {take2} lane=lane_2 beat=4 channel=lead_vocal").ok
        assert studio.run_command(f"track.add_clip {tid} {take1} lane={l3_id} beat=8 channel=strings").ok
        assert studio.run_command(f"view.focus {tid} open_editor=true").ok

        with gesso.HeadlessSession(studio.notebook, 1280, 780, software=True) as ui:
            msgs = studio.notebook.build_update_messages()
            ui.apply(msgs)
            tr = g.get(tid)
            tx, ty, _tw, _th = studio._tr_rect
            view_top = ty + TR_HEADER_H + TR_RULER_H
            lane_h = studio._tr_lane_h(tr)

            # Click `M` on Lane 1 (`lane_1`) -> mutes Lane 1 without starting lane drag
            ui.click(tx + TR_LANE_W - 38.0, view_top + 33.0)
            ui.apply(studio.notebook.build_update_messages())
            assert g.get(tid).payload["lanes"][0].get("mute") is True
            assert studio._tr_drag is None

            # Click `S` on Lane 2 (`lane_2`) -> solos Lane 2 (dims Lane 1 & Lane 3 visually!)
            ui.click(tx + TR_LANE_W - 15.0, view_top + lane_h + 33.0)
            ui.apply(studio.notebook.build_update_messages())
            assert g.get(tid).payload["lanes"][1].get("solo") is True

            # Live audio sync honors Lane 2 solo (`lead_vocal` + its reverb return live; `piano` & `strings` silenced!)
            assert studio._sync_audio_for_track()
            ch_keys = set(studio.audio._channel_index.keys())
            assert "lead_vocal" in ch_keys
            assert "piano" not in ch_keys
            assert "strings" not in ch_keys

            Path("/tmp/track_lane_mute_solo.png").write_bytes(ui.render_png())
            assert Path("/tmp/track_lane_mute_solo.png").stat().st_size > 15_000

            # Also verify non-destructive audition M/S clicks on a derived Score Track (`score.to_track`)!
            r_sc = studio.run_command('score.create "Partituuri"')
            assert r_sc.ok
            sc_id = str(r_sc.data["node"]["id"])
            assert studio.run_command(f"score.add_staff {sc_id} phrase_piano voice_piano").ok
            assert studio.run_command(f"score.add_staff {sc_id} phrase_vocal voice_vocal").ok
            r_stt = studio.run_command(f"score.to_track {sc_id} engine=guide_synth")
            assert r_stt.ok
            dt_id = str(r_stt.data.get("track_id") or (r_stt.data.get("track") or {}).get("id") or (r_stt.data.get("node") or {}).get("id"))
            assert dt_id and dt_id in g
            assert not g.get(dt_id).is_editable
            assert studio.run_command(f"view.focus {dt_id} open_editor=true").ok
            ui.apply(studio.notebook.build_update_messages())
            d_tx, d_ty, _, _ = studio._tr_rect
            d_top = d_ty + TR_HEADER_H + TR_RULER_H
            # Click `M` on Lane 1 of derived Score Track -> stores transient audition override
            ui.click(d_tx + TR_LANE_W - 38.0, d_top + 33.0)
            ui.apply(studio.notebook.build_update_messages())
            d_l0 = str(g.get(dt_id).payload["lanes"][0]["lane_id"])
            assert studio._tr_derived_lane_ms.get(dt_id, {}).get(d_l0) == (True, False)
            flat_d, _ = studio.controller.runner.flatten_track(g, dt_id, lane_overrides=studio._tr_derived_lane_ms)
            assert len(flat_d) == 1
    finally:
        studio.close()
