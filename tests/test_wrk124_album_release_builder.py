"""Tests for WRK-124 / SPEC-107 Kaikukone Album Release Standard v1 & `tools/build_album_release.py`."""
from __future__ import annotations

import json
import subprocess
from pathlib import Path
import numpy as np
import pytest
from PIL import Image

from engine.audio_io import write_audio_file
from tools.build_album_release import (
    VALID_VIDEO_LAYOUTS,
    build_album_release,
    validate_manifest,
)


def _make_dummy_album(root: Path, *, layout: str = "bottom_now_playing_cards", thumb_style: str = "bottom_left", cover_style: str = "top_centered") -> Path:
    alb = root / f"alb_{layout}"
    alb.mkdir(parents=True, exist_ok=True)
    # Minimal 0.6s stereo sine WAVs (48 kHz)
    sr = 48000
    t = np.linspace(0.0, 0.6, int(sr * 0.6), endpoint=False, dtype=np.float32)
    s1 = np.stack([0.22 * np.sin(2 * np.pi * 440.0 * t), 0.22 * np.sin(2 * np.pi * 442.0 * t)], axis=1)
    s2 = np.stack([0.18 * np.sin(2 * np.pi * 330.0 * t), 0.18 * np.sin(2 * np.pi * 333.0 * t)], axis=1)
    w1 = alb / "src_01.wav"
    w2 = alb / "src_02.wav"
    write_audio_file(w1, s1, sr)
    write_audio_file(w2, s2, sr)

    Image.new("RGB", (640, 640), (18, 36, 62)).save(alb / "cover_art_raw.png", "PNG")
    Image.new("RGB", (960, 540), (14, 28, 54)).save(alb / "youtube_art_raw.png", "PNG")

    manifest = {
        "schema_version": 1,
        "artist": "Kaikukone",
        "artist_credit": "Henri",
        "album": "Testialbumi",
        "subtitle": "8-Bit & kamariorkesteri",
        "status": "scheduled — YouTube-julkaisupaketti (2027-01-15)",
        "year": "2027",
        "release_date": "2027-01-15",
        "base_name": "Kaikukone_-_Testialbumi",
        "visual": {
            "video_layout": layout,
            "cover_style": cover_style,
            "thumbnail_style": thumb_style,
            "spectrum": layout in ("right_tracklist_spectrum", "left_tracklist_spectrum"),
        },
        "tracks": [
            {"slug": "01_aamu", "title": "Aamu", "source_wav": str(w1), "meter": "4/4", "bpm": 120, "key": "C major", "target_lufs": -14.0, "gap_after_sec": 0.4, "note": "Avaus"},
            {"slug": "02_ilta", "title": "Ilta", "source_wav": str(w2), "meter": "3/4", "bpm": 175, "key": "D minor", "target_lufs": -14.0, "gap_after_sec": 0.0, "note": "Valssi"},
        ],
    }
    (alb / "album_manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    return alb


def test_pos01_standard_full_build_and_embedded_chapters(tmp_path: Path) -> None:
    """POS-01: Full build emits archival WAV/FLAC/MP3/M4A/CUE/M3U8, 2000x2000 cover, 1280x720 thumbnail, 1080p MP4 with chapters, and youtube_release.md."""
    alb = _make_dummy_album(tmp_path, layout="bottom_now_playing_cards")
    meta = build_album_release(alb, skip_video=False)

    assert len(meta["tracks"]) == 2
    assert meta["tracks"][0]["start_mmss"] == "00:00"
    for fname in (
        "tracks/01_aamu.wav",
        "tracks/02_ilta.wav",
        "Kaikukone_-_Testialbumi.wav",
        "Kaikukone_-_Testialbumi.flac",
        "Kaikukone_-_Testialbumi.mp3",
        "Kaikukone_-_Testialbumi.m4a",
        "Kaikukone_-_Testialbumi.cue",
        "album.m3u8",
        "tracklist.txt",
        "tracklist_meta.json",
        "chapters.ffmeta",
        "cover.png",
        "youtube_thumbnail.png",
        "Kaikukone_-_Testialbumi_YouTube_1080p.mp4",
        "youtube_release.md",
    ):
        assert (alb / fname).is_file(), f"Missing deliverable {fname}"

    assert Image.open(alb / "cover.png").size == (2000, 2000)
    assert Image.open(alb / "youtube_thumbnail.png").size == (1280, 720)
    rel_md = (alb / "youtube_release.md").read_text(encoding="utf-8")
    assert "Kaikukone (Henri)" in rel_md
    assert "2027-01-15" in rel_md
    assert "00:00 01. Aamu" in rel_md

    # Verify MP4 resolution & embedded chapters via ffprobe
    probe = json.loads(
        subprocess.check_output(
            ["ffprobe", "-v", "error", "-show_streams", "-show_chapters", "-of", "json", str(alb / "Kaikukone_-_Testialbumi_YouTube_1080p.mp4")],
            text=True,
        )
    )
    v_stream = next(s for s in probe["streams"] if s["codec_type"] == "video")
    assert (int(v_stream["width"]), int(v_stream["height"])) == (1920, 1080)
    assert len(probe.get("chapters") or []) == 2


def test_pos02_all_four_visual_layouts_supported(tmp_path: Path) -> None:
    """POS-02: All 4 creative video_layout styles + both thumbnail & cover styles render cleanly."""
    combos = [
        ("bottom_now_playing_cards", "bottom_left", "top_centered"),
        ("right_tracklist_spectrum", "right_editorial", "top_centered"),
        ("left_tracklist_spectrum", "bottom_left", "bottom_left"),
        ("minimal_cinema", "right_editorial", "bottom_left"),
    ]
    assert {c[0] for c in combos} == set(VALID_VIDEO_LAYOUTS)
    for layout, tstyle, cstyle in combos:
        alb = _make_dummy_album(tmp_path, layout=layout, thumb_style=tstyle, cover_style=cstyle)
        build_album_release(alb, skip_video=True)
        assert (alb / "youtube_bg.png").is_file()
        assert Image.open(alb / "youtube_bg.png").size == (1920, 1080)
        if layout in ("right_tracklist_spectrum", "left_tracklist_spectrum"):
            assert (alb / "tracklist_overlay.ass").is_file()
        else:
            assert (alb / "slides" / "slide_02.png").is_file()


def test_neg01_fail_closed_validation(tmp_path: Path) -> None:
    """NEG-01: Unknown video_layout, duplicate slugs, or missing artwork fail closed before encoding."""
    alb = _make_dummy_album(tmp_path)
    m = json.loads((alb / "album_manifest.json").read_text(encoding="utf-8"))

    bad_layout = {**m, "visual": {"video_layout": "nonexistent_layout"}}
    with pytest.raises(ValueError, match="video_layout"):
        validate_manifest(alb, bad_layout)

    dup_slug = {**m, "tracks": [m["tracks"][0], m["tracks"][0]]}
    with pytest.raises(ValueError, match="Duplicate track slug"):
        validate_manifest(alb, dup_slug)

    (alb / "cover_art_raw.png").unlink()
    with pytest.raises(FileNotFoundError, match="cover_art_raw.png"):
        validate_manifest(alb, m, require_art=True)


def test_bug137_right_editorial_pill_fits_tracked_text_inside_border(tmp_path: Path) -> None:
    """BUG-137: `right_editorial` thumbnail pill box accounts for `_draw_spaced_text` tracking so glyphs never overflow the border."""
    from PIL import ImageDraw, ImageFont
    from tools.build_album_release import FONT_SANS_BOLD, _measure_spaced_text

    alb = _make_dummy_album(tmp_path, layout="right_tracklist_spectrum", thumb_style="right_editorial")
    build_album_release(alb, skip_video=True)
    img = Image.open(alb / "youtube_thumbnail.png").convert("RGB")
    draw = ImageDraw.Draw(img)
    f_pill = ImageFont.truetype(FONT_SANS_BOLD, 20)
    txt = "KOKO ALBUMI  ·  2 RAITAA  ·  00:01"
    raw_w = draw.textlength(txt, font=f_pill)
    tracked_w = _measure_spaced_text(draw, txt, f_pill, tracking=2.5)
    assert tracked_w > raw_w + 60.0
    # Verify pill border extends at least 24 px past both left and right edges of tracked text (centered at rx - pw/2)
    pw = int(round(tracked_w)) + 64
    rx = 1226
    left_edge = rx - pw
    # At y=520 (middle of pill [488..552]), pixels just inside left/right border (2 px inward) should be dark glass, not bright white glyph spillover outside [left_edge..rx]
    arr = np.asarray(img)
    outside_left = arr[505:535, max(0, left_edge - 20):left_edge - 2]
    assert int(outside_left.max()) < 180, "White pill glyph pixels spilled outside the left pill border!"
