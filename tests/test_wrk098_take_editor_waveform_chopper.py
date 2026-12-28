"""Tests for SPEC-090 / WRK-098: Take Editor Interactive Waveform Trimmer, Chopper & Sample Prep."""
from __future__ import annotations

from decimal import Decimal
from pathlib import Path
import shutil

import numpy as np
import pytest

from engine.audio_io import (
    apply_raised_cosine_fades,
    detect_silence_bounds,
    normalize_audio_buffer,
    read_audio_file,
    trim_audio_buffer,
)
from ui.commands import CommandBus
from ui.gesso_app import GessoStudioApp
from ui.server import StudioApp


def _make_padded_sample(sr: int = 48000, lead_s: float = 1.0, tone_s: float = 1.5, trail_s: float = 1.0, amp: float = 0.25) -> np.ndarray:
    n_lead = int(round(lead_s * sr))
    n_tone = int(round(tone_s * sr))
    n_trail = int(round(trail_s * sr))
    t = np.arange(n_tone, dtype=np.float32) / float(sr)
    tone = (amp * np.sin(2.0 * np.pi * 330.0 * t)).astype(np.float32)
    mono = np.concatenate([np.zeros(n_lead, dtype=np.float32), tone, np.zeros(n_trail, dtype=np.float32)])
    return np.stack([mono, mono], axis=-1)


def test_spec090_audio_io_trim_silence_fades_and_normalize_pos_neg() -> None:
    """SPEC-090 pure DSP POS/NEG: raised-cosine fades, trim, silence bounds & peak normalize."""
    sr = 48000
    pcm = _make_padded_sample(sr=sr, lead_s=1.0, tone_s=1.5, trail_s=1.0, amp=0.20)

    # POS: silence detection finds ~[0.985 .. 2.515] with 15 ms padding
    s0, s1 = detect_silence_bounds(pcm, sr, threshold_db=-42.0, pad_ms=15.0)
    assert 0.97 <= s0 <= 1.01
    assert 2.49 <= s1 <= 2.53

    # POS: trim applies click-free raised-cosine edge fades (endpoints == 0.0)
    cropped = trim_audio_buffer(pcm, sr, start_sec=1.0, end_sec=2.5, fade_ms=10.0)
    assert cropped.shape == (int(1.5 * sr), 2)
    assert abs(float(cropped[0, 0])) < 1e-5
    assert abs(float(cropped[-1, 0])) < 1e-5
    assert float(np.max(np.abs(cropped))) == pytest.approx(0.20, abs=1e-2)

    # POS: normalize lifts quiet 0.20 peak cleanly to -1.0 dBFS (~0.8913)
    normed = normalize_audio_buffer(cropped, target_peak_db=-1.0)
    assert float(np.max(np.abs(normed))) == pytest.approx(10.0 ** (-1.0 / 20.0), abs=1e-3)

    # POS: short fade clamping never crashes on tiny buffers
    tiny = np.ones((64, 2), dtype=np.float32) * 0.5
    faded = apply_raised_cosine_fades(tiny, sr, fade_in_ms=50.0, fade_out_ms=50.0)
    assert faded.shape == (64, 2) and np.all(np.isfinite(faded))

    # NEG: inverted or too-short trim range fails closed
    with pytest.raises(ValueError):
        trim_audio_buffer(pcm, sr, start_sec=2.0, end_sec=1.5)
    with pytest.raises(ValueError):
        trim_audio_buffer(pcm, sr, start_sec=1.0, end_sec=1.005)

    # NEG: pure silence normalize fails closed
    with pytest.raises(ValueError):
        normalize_audio_buffer(np.zeros((1024, 2), dtype=np.float32))


def test_spec090_commandbus_take_trim_split_normalize_and_undo(tmp_path: Path) -> None:
    """SPEC-090 CommandBus POS/NEG: `take.trim`, `take.trim_silence`, `take.split`, `take.normalize`, derived safety & 1-step Undo."""
    app = StudioApp(tmp_path / "proj_take_ops", clean_starter=True, engines={})
    bus = CommandBus(app)
    g = app.graph

    sr = 48000
    pcm = _make_padded_sample(sr=sr, lead_s=1.0, tone_s=1.5, trail_s=1.0, amp=0.22)
    orig_sha, _ = app.blob_store.put_audio(pcm, sr)
    r_cr = app.create_node({
        "kind": "realization",
        "name": "Mic Take",
        "payload": {
            "audio_sha256": orig_sha,
            "sample_rate": sr,
            "duration_sec": Decimal("3.5"),
            "lead_in_sec": Decimal("0"),
            "core_duration_sec": Decimal("3.5"),
            "tail_sec": Decimal("0"),
            "section_name": "Mic Take",
        },
    })
    tid = str(r_cr["node"]["id"])

    # POS-1: `take.trim_silence` crops mutable take in place & preserves original WAV blob for 1-step Undo!
    r1 = bus.execute(f"take.trim_silence {tid} threshold_db=-42 pad_ms=15 fade_ms=5")
    assert r1.ok, r1.summary
    t_after = g.get(tid)
    assert t_after.payload["audio_sha256"] != orig_sha
    assert 1.48 <= float(t_after.payload["duration_sec"]) <= 1.56
    assert app.blob_store.has(orig_sha)  # Original blob NEVER deleted!

    assert bus.execute("history.undo").ok
    assert g.get(tid).payload["audio_sha256"] == orig_sha
    assert float(g.get(tid).payload["duration_sec"]) == pytest.approx(3.5, abs=1e-3)

    # POS-2: `take.trim ... as_new=true` extracts multiple numbered slices without modifying original
    r2 = bus.execute(f"take.trim {tid} start=1.0 end=1.8 as_new=true fade_ms=5")
    assert r2.ok, r2.summary
    sl1_id = str(r2.data["node"]["id"])
    assert g.get(sl1_id).name == "Mic Take (Slice 1)"
    assert float(g.get(sl1_id).payload["duration_sec"]) == pytest.approx(0.8, abs=1e-2)
    assert g.get(sl1_id).metadata.get("cropped_from") == tid
    assert g.get(tid).payload["audio_sha256"] == orig_sha

    r3 = bus.execute(f"take.trim {tid} start=1.8 end=2.5 as_new=true")
    assert r3.ok and g.get(str(r3.data["node"]["id"])).name == "Mic Take (Slice 2)"

    # POS-3: `take.split` creates Pt 1 + Pt 2 in 1 atomic Undo step!
    cnt_before_split = len(g.nodes(kind="realization"))
    r4 = bus.execute(f"take.split {tid} at=1.75 fade_ms=5")
    assert r4.ok, r4.summary
    ln_id = str(r4.data["left_node"]["id"])
    rn_id = str(r4.data["right_node"]["id"])
    assert len(g.nodes(kind="realization")) == cnt_before_split + 2
    assert float(g.get(ln_id).payload["duration_sec"]) == pytest.approx(1.75, abs=1e-2)
    assert float(g.get(rn_id).payload["duration_sec"]) == pytest.approx(1.75, abs=1e-2)
    assert bus.execute("history.undo").ok
    assert len(g.nodes(kind="realization")) == cnt_before_split

    # POS-4: `take.normalize` lifts peak to -1.0 dBFS in place
    r5 = bus.execute(f"take.normalize {tid} peak_db=-1.0")
    assert r5.ok, r5.summary
    norm_pcm, _ = read_audio_file(app.blob_store.path_for(str(g.get(tid).payload["audio_sha256"])))
    assert float(np.max(np.abs(norm_pcm))) == pytest.approx(10.0 ** (-1.0 / 20.0), abs=1e-2)

    # NEG-1 & NEG-3: bad trim / out-of-bounds split fail closed
    assert not bus.execute(f"take.trim {tid} start=2.5 end=1.0").ok
    assert not bus.execute(f"take.split {tid} at=0.005").ok
    assert not bus.execute(f"take.split {tid} at=3.495").ok

    # POS-5 (Derived take safety): derived take never mutated in place (`as_new=auto` creates slice, `as_new=false` rejected)
    d_take = g.derive(
        "audio.render.test",
        inputs={},
        kind="realization",
        payload=g.get(tid).payload_copy(),
        output_key="audio",
        name="Rendered Take",
    )
    assert not d_take.is_editable
    assert not bus.execute(f"take.trim {d_take.id} start=1.0 end=2.0 as_new=false").ok
    r_der = bus.execute(f"take.trim {d_take.id} start=1.0 end=2.0")
    assert r_der.ok and str(r_der.data["node"]["id"]) != d_take.id


def test_wrk098_gesso_take_editor_waveform_drag_audition_crop_and_png(tmp_path: Path) -> None:
    """WRK-098 Gesso UI: interactive waveform selection, Auto-Trim, Play Sel audition, Save Slice, Split & PNG render."""
    with GessoStudioApp(tmp_path / "gesso_take_ed", clean_starter=True, enable_audio=True, start_audio_device=False) as studio:
        sr = 48000
        pcm = _make_padded_sample(sr=sr, lead_s=1.0, tone_s=1.6, trail_s=0.9, amp=0.35)
        sha, _ = studio.controller.blob_store.put_audio(pcm, sr)
        r_cr = studio.controller.create_node({
            "kind": "realization",
            "name": "Mic Sample",
            "payload": {
                "audio_sha256": sha,
                "sample_rate": sr,
                "duration_sec": Decimal("3.5"),
                "lead_in_sec": Decimal("0"),
                "core_duration_sec": Decimal("3.5"),
                "tail_sec": Decimal("0"),
                "section_name": "Mic Sample",
            },
        })
        tid = str(r_cr["node"]["id"])
        assert studio.run_command(f"view.focus {tid} open_editor=true").ok

        gesso = studio.gesso
        with gesso.HeadlessSession(studio.notebook, 1280, 800, software=True) as ui:
            msgs = studio.notebook.build_update_messages()
            ui.apply(msgs)
            wmap = {w["id"]: w for w in msgs[-1]["doc"]["widgets"]}
            for wid in (
                "btn_take_play_sel", "btn_take_auto_trim", "btn_take_crop",
                "btn_take_save_slice", "btn_take_split", "btn_take_norm",
                "take_fade_sel", "btn_take_to_sampler",
            ):
                assert wid in wmap, f"Missing widget {wid}"

            # 1. Click `⟿ Auto-Trim` -> snaps selection handles tightly around [~0.985 .. ~2.615]
            ra = wmap["btn_take_auto_trim"]["rect"]
            ui.click(ra[0] + ra[2] * 0.5, ra[1] + ra[3] * 0.5)
            assert 0.95 <= studio._take_ed_sel_start <= 1.02
            assert 2.58 <= studio._take_ed_sel_end <= 2.65
            ui.apply(studio.notebook.build_update_messages())
            Path("/tmp/wrk098_take_chopper_autotrim.png").write_bytes(ui.render_png())

            # 2. Click `▶ Play Sel` -> plays non-silent trimmed selection immediately!
            rp = wmap["btn_take_play_sel"]["rect"]
            ui.click(rp[0] + rp[2] * 0.5, rp[1] + rp[3] * 0.5)
            assert studio.is_playing and studio._take_ed_playing_sel
            m = studio.step_playback_headless(8192)
            assert float(m.get("master_peak", 0.0)) > 0.05
            # Stop selection preview
            ui.click(rp[0] + rp[2] * 0.5, rp[1] + rp[3] * 0.5)
            assert not studio.is_playing

            # 3. Drag on waveform to swipe-select [~0.7s .. ~2.1s]
            wx, wy, ww, wh = studio._take_ed_rect
            ui.drag((wx + ww * 0.2, wy + wh * 0.5), (wx + ww * 0.6, wy + wh * 0.5), steps=5)
            assert 0.55 <= studio._take_ed_sel_start <= 0.85
            assert 1.95 <= studio._take_ed_sel_end <= 2.25

            # 4. Click `✂ Save Slice` -> extracts a brand-new Take node!
            before_n = len(studio.controller.graph.nodes(kind="realization"))
            rs = wmap["btn_take_save_slice"]["rect"]
            ui.click(rs[0] + rs[2] * 0.5, rs[1] + rs[3] * 0.5)
            assert len(studio.controller.graph.nodes(kind="realization")) == before_n + 1

            # 5. Wheel zoom in on waveform narrows view span cleanly
            span_before = studio._take_ed_view_end - studio._take_ed_view_start
            ui.wheel(wx + ww * 0.5, wy + wh * 0.5, dy=1.0)
            assert (studio._take_ed_view_end - studio._take_ed_view_start) < span_before * 0.9

    # Also capture a visual PNG on a read-only copy of Henri's real `~/super-studio-projects/default` if it has a Mic Take!
    def_src = Path.home() / "super-studio-projects/default"
    if (def_src / "studio.json").is_file():
        ro_copy = tmp_path / "default_ro"
        shutil.copytree(def_src, ro_copy)
        with GessoStudioApp(ro_copy, enable_audio=False) as s2:
            takes = list(s2.controller.graph.nodes(kind="realization"))
            if takes:
                assert s2.run_command(f"view.focus {takes[0].id} open_editor=true").ok
                with s2.gesso.HeadlessSession(s2.notebook, 1280, 800, software=True) as ui2:
                    ui2.apply(s2.notebook.build_update_messages())
                    Path("/tmp/wrk098_default_mic_take_chopper.png").write_bytes(ui2.render_png())
