"""Headless tests for Studio Ergonomics across Phrase, Track & Mixer (`SPEC-018` / `WRK-022`)."""
from __future__ import annotations

import os
from pathlib import Path

import numpy as np
import pytest

from core import ProvenanceGraph
from engine.audio_io import read_audio_file
from ui.gesso_app import GessoStudioApp


def _maybe_dump(name: str, png: bytes) -> None:
    if os.environ.get("SUPER_STUDIO_DUMP_GOLDEN") == "1":
        out = Path("/tmp/super-studio-spec018-golden")
        out.mkdir(parents=True, exist_ok=True)
        (out / name).write_bytes(png)


def _rms(x: np.ndarray) -> float:
    return float(np.sqrt(np.mean(np.square(x.astype(np.float64)))))


def test_spec018_example_1_phrase_multiselect_transpose_copy_duplicate_bars_and_undo(tmp_path: Path) -> None:
    """POS Example 1: Phrase multi-select (`Ctrl+A`, `Shift+Up`, `Ctrl+D`, `Ctrl+C`/`V`, `phrase.set_bars`, 1-step Undo delete)."""
    with GessoStudioApp(tmp_path / "proj_erg_p", enable_audio=False) as studio:
        res = studio.run_command('phrase.create name="Erg Test" bars=4')
        assert res.ok
        pid = str(res.data["node"]["id"])
        assert studio.run_command(f"focus {pid} open_editor=true").ok
        assert studio.run_command(f"note.add {pid} beat=0 dur=1 pitch=60").ok
        assert studio.run_command(f"note.add {pid} beat=1 dur=1 pitch=64").ok

        gesso = studio.gesso
        with gesso.HeadlessSession(studio.notebook, 1280, 720, software=True) as ui:
            # 1. `Ctrl+A` selects all 2 notes
            ui.key("a", ctrl=True)
            assert studio.selected_note_indices == {0, 1}

            # 2. `Shift+ArrowUp` transposes selected notes +12 semitones!
            ui.key("ArrowUp", shift=True)
            pitches = [int(n["pitch"]) for n in studio.controller.graph.get(pid).payload["notes"]]
            assert pitches == [72, 76]

            # 3. `Ctrl+D` duplicates selected 2 notes right after beat 2.0 (2 -> 4 notes)!
            ui.key("d", ctrl=True)
            notes = studio.controller.graph.get(pid).payload["notes"]
            assert len(notes) == 4
            assert [float(n["start_beat"]) for n in notes[2:]] == [2.0, 3.0]
            assert studio.selected_note_indices == {2, 3}

            # 4. Atomic group move (`note.move_many`) shifts newly selected pair by +1 beat, -2 semitones
            assert studio.run_command(f"note.move_many {pid} indices=2,3 dbeat=1.0 dpitch=-2").ok
            notes = studio.controller.graph.get(pid).payload["notes"]
            assert [float(n["start_beat"]) for n in notes[2:]] == [3.0, 4.0]
            assert [int(n["pitch"]) for n in notes[2:]] == [70, 74]

            # 5. `Delete` deletes both selected notes in ONE Undo step -> `Ctrl+Z` restores BOTH!
            ui.key("Delete")
            assert len(studio.controller.graph.get(pid).payload["notes"]) == 2
            ui.key("z", ctrl=True)
            assert len(studio.controller.graph.get(pid).payload["notes"]) == 4

            # 6. `phrase.set_bars` updates length 4 -> 8 bars
            assert studio.run_command(f"phrase.set_bars {pid} 8").ok
            assert float(studio.controller.graph.get(pid).payload["length_bars"]) == pytest.approx(8.0)


def test_spec018_example_2_track_live_automation_waveforms_clip_duplicate_and_auto_delete(tmp_path: Path) -> None:
    """POS Example 2: Live Gestate `auto_gain` fade-in automation plays audibly in C, plus waveforms, Ctrl+D duplicate & auto delete."""
    with GessoStudioApp(
        tmp_path / "proj_erg_t",
        enable_audio=True,
        start_audio_device=False,
        audio_fade_in=False,
    ) as studio:
        r_p = studio.run_command("render.run phrase_piano voice_piano seed=42 engine=guide_synth")
        assert r_p.ok
        take_id = str(r_p.data["node"]["id"])

        assert studio.run_command("focus track_song open_editor=true").ok
        c_res = studio.run_command(f"track.add_clip track_song {take_id} lane=lane_piano beat=0")
        assert c_res.ok
        clip_id = str(c_res.data["clip_id"])
        # Steep fade-in from -48 dB -> 0 dB over beats 0..4 (0.0s .. 2.0s at 120 BPM)
        a_res = studio.run_command("track.add_auto track_song channel=piano param=gain_db beat=0 dur=4 from=-48 to=0 lane=lane_auto")
        assert a_res.ok
        auto_id = str(studio.controller.graph.get("track_song").payload["automations"][0]["auto_id"])

        # Start live multi-track playback and verify early PCM RMS << late PCM RMS (proving live C `auto_gain`!)
        assert studio.run_command("transport.play track").ok
        assert studio.audio is not None
        early_pcm = studio.audio.fill(12000)   # 0.00s .. 0.25s (around -48..-42 dB)
        _mid_pcm = studio.audio.fill(72000)    # 0.25s .. 1.75s
        late_pcm = studio.audio.fill(24000)    # 1.75s .. 2.25s (around -6..0 dB)
        assert _rms(late_pcm) > _rms(early_pcm) * 6.0
        assert studio.run_command("transport.stop").ok

        gesso = studio.gesso
        with gesso.HeadlessSession(studio.notebook, 1280, 720, software=True) as ui:
            # Verify waveform peak cache populated when rendering Track Timeline
            png = ui.render_png()
            assert png.startswith(b"\x89PNG\r\n\x1a\n")
            _maybe_dump("track_ergonomics.png", png)
            assert len(studio._waveform_cache) >= 1

            # `Ctrl+D` duplicates selected clip cleanly!
            studio._tr_selected_clip_id = clip_id
            ui.key("d", ctrl=True)
            assert len(studio.controller.graph.get("track_song").payload["clips"]) == 2

            # `track.delete_auto` deletes automation & cleans up private curve; `track.set_bars` updates 8 -> 12
            assert studio.run_command(f"track.delete_auto track_song auto_id={auto_id}").ok
            assert len(studio.controller.graph.get("track_song").payload.get("automations") or []) == 0
            assert studio.run_command("track.set_bars track_song 12").ok
            assert float(studio.controller.graph.get("track_song").payload["length_bars"]) == pytest.approx(12.0)


def test_spec018_example_3_mixer_send_drag_multiknob_fx_and_master_wav_export(tmp_path: Path) -> None:
    """POS Example 3: Drag Send slider, add/tweak/remove multi-knob FX modules, and 1-click `export.master` WAV export."""
    with GessoStudioApp(
        tmp_path / "proj_erg_m",
        enable_audio=True,
        start_audio_device=False,
        audio_fade_in=False,
    ) as studio:
        # Render + place one clip so `export.master` mixes a real Track -> WAV
        r_p = studio.run_command("render.run phrase_piano voice_piano seed=42 engine=guide_synth")
        assert r_p.ok
        assert studio.run_command(f"track.add_clip track_song {r_p.data['node']['id']} lane=lane_piano beat=0").ok
        assert studio.run_command("focus mix_master open_editor=true").ok

        gesso = studio.gesso
        with gesso.HeadlessSession(studio.notebook, 1280, 720, software=True) as ui:
            # 1. Drag `ch_piano` Send slider (`s_room`) toward 0.80 -> persists to upstream `level_node_id`!
            sx, sy, sw, sh = studio._mixer_send_rects[("ch_piano", "s_room")]
            ui.drag((sx + sw * 0.2, sy + sh * 0.5), (sx + sw * 0.8, sy + sh * 0.5), steps=4)
            reloaded = ProvenanceGraph.load_json(tmp_path / "proj_erg_m" / "studio.json")
            lnid = str(reloaded.get("ch_piano").payload["sends"][0]["level_node_id"])
            assert float(reloaded.get(lnid).as_decimal()) > 0.65

            # 2. Add a `room` FX module to `ch_vocal`'s FX Rack, tweak `wet` & `decay_sec`, dump PNG, then remove it!
            studio.selected_mixer_channel_id = "ch_vocal"
            ui.apply(studio.notebook.build_update_messages())
            fx_id = str(studio.controller.graph.get("ch_vocal").payload["fx_chain_node_id"])
            n_before = len(studio.controller.graph.get(fx_id).payload["modules"])
            assert studio.run_command(f"fx.add_module {fx_id} type=room").ok
            assert len(studio.controller.graph.get(fx_id).payload["modules"]) == n_before + 1
            assert studio.run_command(f"fx.set_param {fx_id} idx={n_before} key=decay_sec value=2.4").ok
            assert float(studio.controller.graph.get(fx_id).payload["modules"][n_before]["decay_sec"]) == pytest.approx(2.4)

            # 3. Run `export.master` -> writes a valid non-silent 48 kHz stereo `.wav` on disk!
            out_wav = tmp_path / "exports" / "custom_master.wav"
            ex_res = studio.run_command(f"export.master path={out_wav}")
            assert ex_res.ok
            assert out_wav.is_file()
            pcm, sr = read_audio_file(out_wav)
            assert sr == 48000 and pcm.ndim == 2 and pcm.shape[1] == 2
            assert _rms(pcm) > 0.01
            assert ex_res.data["peak_dbfs"] <= 0.1

            studio._last_export_summary = ex_res.summary
            ui.apply(studio.notebook.build_update_messages())
            png = ui.render_png()
            assert png.startswith(b"\x89PNG\r\n\x1a\n")
            _maybe_dump("mixer_ergonomics.png", png)

            assert studio.run_command(f"fx.remove_module {fx_id} idx={n_before}").ok
            assert len(studio.controller.graph.get(fx_id).payload["modules"]) == n_before


def test_spec018_example_4_neg_bounds_and_immutable_send_guard(tmp_path: Path) -> None:
    """NEG Example 4: Out-of-range bars, unknown FX type, and derived Send level node reject cleanly."""
    with GessoStudioApp(tmp_path / "proj_erg_neg", enable_audio=False) as studio:
        assert studio.run_command("phrase.set_bars phrase_piano 0").ok is False
        assert studio.run_command("phrase.set_bars phrase_piano 999").ok is False
        assert studio.run_command("track.set_bars track_song 0").ok is False

        fx_id = str(studio.controller.graph.get("ch_vocal").payload["fx_chain_node_id"])
        assert studio.run_command(f"fx.add_module {fx_id} type=kazoo").ok is False

        lnid = str(studio.controller.graph.get("ch_piano").payload["sends"][0]["level_node_id"])
        assert studio.run_command(f"decimal.derive {lnid} op=scale factor=0.5 replace_id={lnid}").ok
        assert studio.run_command("mixer.set_send ch_piano send_id=s_room level=0.5").ok is False
