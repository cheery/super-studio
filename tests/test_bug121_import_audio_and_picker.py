"""Tests for BUG-121: `import.audio` (WAV + MP3 via ffmpeg), unified file drop, and Outliner `↑ Import` button."""
from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import numpy as np

from engine.audio_io import write_audio_file
from ui.commands import CommandBus
from ui.server import StudioApp


def _make_sine_wav(path: Path, dur_sec: float = 0.6, sr: int = 44100) -> None:
    t = np.linspace(0.0, dur_sec, int(sr * dur_sec), endpoint=False, dtype=np.float32)
    sig = 0.35 * np.sin(2.0 * np.pi * 440.0 * t).astype(np.float32)
    write_audio_file(path, np.stack([sig, sig], axis=-1), sr)


def test_import_audio_wav_and_mp3_creates_portable_take_with_undo(tmp_path: Path) -> None:
    wav_src = tmp_path / "guitar_riff.wav"
    _make_sine_wav(wav_src, dur_sec=0.6, sr=44100)

    app = StudioApp(tmp_path / "proj_imp", clean_starter=True)
    bus = CommandBus(app)
    g = app.graph

    r_wav = bus.execute(f"import.audio {wav_src}")
    assert r_wav.ok, r_wav.summary
    rid = str(r_wav.data["realization_id"])
    node = g.get(rid)
    assert node.kind == "realization"
    assert node.name == "guitar_riff"
    assert node.payload["sample_rate"] == 48000
    assert abs(float(node.payload["duration_sec"]) - 0.6) < 0.05
    assert app.blob_store.has(str(node.payload["audio_sha256"]))

    # 1-step Undo removes the imported take cleanly
    assert bus.execute("history.undo").ok
    assert rid not in g

    # Also verify real MP3 decoding via ffmpeg fallback when ffmpeg is installed
    ffmpeg = shutil.which("ffmpeg")
    if ffmpeg:
        mp3_src = tmp_path / "voice_memo.mp3"
        proc = subprocess.run(
            [ffmpeg, "-v", "error", "-y", "-i", str(wav_src), "-c:a", "libmp3lame", "-q:a", "4", str(mp3_src)],
            check=False,
        )
        if proc.returncode == 0 and mp3_src.is_file():
            r_mp3 = bus.execute(f"import.audio {mp3_src}")
            assert r_mp3.ok, r_mp3.summary
            mid = str(r_mp3.data["realization_id"])
            mnode = g.get(mid)
            assert mnode.name == "voice_memo"
            assert app.blob_store.has(str(mnode.payload["audio_sha256"]))
            assert float(mnode.payload["duration_sec"]) > 0.4


def test_gesso_import_local_file_and_outliner_import_button(tmp_path: Path) -> None:
    from ui.gesso_app import GessoStudioApp

    wav_src = tmp_path / "ambient_loop.wav"
    _make_sine_wav(wav_src, dur_sec=0.5, sr=48000)

    with GessoStudioApp(tmp_path / "gesso_imp", enable_audio=False, clean_starter=True) as ga:
        g = ga.controller.graph
        # Clean starter has 0 voices: importing audio creates & opens a playable realization Take!
        res = ga._import_local_file(str(wav_src))
        assert res is not None and res.ok, getattr(res, "summary", "")
        takes = list(g.nodes(kind="realization"))
        assert len(takes) == 1
        assert ga.focal_node_id == takes[0].id

        # Verify `↑ Import` & `⊞ Bundle` footer buttons render cleanly in the Left DAG Outliner
        with ga.gesso.HeadlessSession(ga.notebook, 1280, 720, software=True) as ui:
            msgs = ga.notebook.build_update_messages()
            ui.apply(msgs)
            wmap = {w["id"]: w for w in msgs[-1]["doc"]["widgets"]}
            assert "btn_import_file" in wmap
            assert "btn_project_bundle" in wmap
            ir = wmap["btn_import_file"]["rect"]
            br = wmap["btn_project_bundle"]["rect"]
            assert ir[0] + ir[2] <= br[0] + 0.5  # zero overlap!
            Path("/tmp/bug121_outliner_import_btn.png").write_bytes(ui.render_png())
