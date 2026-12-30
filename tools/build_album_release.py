#!/usr/bin/env python3
"""Kaikukone Album Release Standard v1 builder (`SPEC-107` / `WRK-124`).

Builds the complete archival + YouTube release package for any album folder
containing `album_manifest.json`, `cover_art_raw.png`, and `youtube_art_raw.png`,
while supporting varied per-album visual layouts (`bottom_now_playing_cards`,
`right_tracklist_spectrum`, `left_tracklist_spectrum`, `minimal_cinema`).

Usage:
    python3 tools/build_album_release.py albums/vedenpinta --validate-only
    python3 tools/build_album_release.py albums/vedenpinta
    python3 tools/build_album_release.py albums/vedenpinta --skip-audio
    python3 tools/build_album_release.py albums/vedenpinta --skip-video
"""
from __future__ import annotations

import argparse
import json
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

SR = 48000

VALID_VIDEO_LAYOUTS = (
    "bottom_now_playing_cards",
    "right_tracklist_spectrum",
    "left_tracklist_spectrum",
    "minimal_cinema",
)
VALID_COVER_STYLES = ("top_centered", "bottom_left")
VALID_THUMB_STYLES = ("bottom_left", "right_editorial")


def _pick_font(*candidates: str) -> str:
    for path in candidates:
        if Path(path).is_file():
            return path
    raise FileNotFoundError(f"None of the required fonts were found: {candidates}")


FONT_SERIF_BOLD = _pick_font(
    "/usr/share/fonts/truetype/noto/NotoSerif-Bold.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSerif-Bold.ttf",
)
FONT_SANS_REG = _pick_font(
    "/usr/share/fonts/truetype/noto/NotoSans-Regular.ttf",
    "/usr/share/fonts/truetype/lato/Lato-Regular.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
)
FONT_SANS_BOLD = _pick_font(
    "/usr/share/fonts/truetype/noto/NotoSans-Bold.ttf",
    "/usr/share/fonts/truetype/lato/Lato-Bold.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
)


def _hex_to_rgb(h: str, default: tuple[int, int, int]) -> tuple[int, int, int]:
    s = str(h or "").strip().lstrip("#")
    if len(s) == 6:
        try:
            return int(s[0:2], 16), int(s[2:4], 16), int(s[4:6], 16)
        except ValueError:
            pass
    return default


def _rgb_to_ass_bgr(rgb: tuple[int, int, int]) -> str:
    r, g, b = rgb
    return f"&H00{b:02X}{g:02X}{r:02X}"


def fmt_mmss(sec: float) -> str:
    s = max(0, int(round(float(sec))))
    return f"{s // 60:02d}:{s % 60:02d}"


def fmt_cue_time(sec: float) -> str:
    total_frames = max(0, int(round(float(sec) * 75.0)))
    mins = total_frames // (60 * 75)
    rem = total_frames % (60 * 75)
    return f"{mins:02d}:{rem // 75:02d}:{rem % 75:02d}"


def fmt_ass_time(sec: float) -> str:
    cs_total = max(0, int(round(float(sec) * 100.0)))
    cs = cs_total % 100
    s_total = cs_total // 100
    s = s_total % 60
    m_total = s_total // 60
    return f"{m_total // 60}:{m_total % 60:02d}:{s:02d}.{cs:02d}"


# --- 1. Fail-Closed Manifest Validation (`SPEC-107`) ---


def validate_manifest(album_dir: Path, manifest: dict[str, Any], *, require_art: bool = True) -> dict[str, Any]:
    """Validate `album_manifest.json` against `SPEC-107` v1 fail-closed."""
    for req in ("artist", "album", "base_name", "year"):
        if not str(manifest.get(req) or "").strip():
            raise ValueError(f"album_manifest.json missing required field `{req}`")

    tracks = manifest.get("tracks")
    if not isinstance(tracks, list) or not tracks:
        raise ValueError("album_manifest.json must contain a non-empty `tracks` list")

    seen_slugs: set[str] = set()
    for i, tr in enumerate(tracks, 1):
        if not isinstance(tr, dict):
            raise ValueError(f"Track #{i} must be an object")
        slug = str(tr.get("slug") or "").strip()
        title = str(tr.get("title") or "").strip()
        if not slug or not title:
            raise ValueError(f"Track #{i} missing required `slug` or `title`")
        if slug in seen_slugs:
            raise ValueError(f"Duplicate track slug `{slug}` in album_manifest.json")
        seen_slugs.add(slug)
        if not tr.get("source_wav") and not tr.get("project_dir"):
            raise ValueError(f"Track `{slug}` must specify `source_wav` and/or `project_dir`")

    vis = dict(manifest.get("visual") or {})
    v_layout = str(vis.get("video_layout") or "bottom_now_playing_cards").strip()
    c_style = str(vis.get("cover_style") or "top_centered").strip()
    t_style = str(vis.get("thumbnail_style") or "bottom_left").strip()
    if v_layout not in VALID_VIDEO_LAYOUTS:
        raise ValueError(f"Unknown visual.video_layout `{v_layout}` (expected one of {VALID_VIDEO_LAYOUTS})")
    if c_style not in VALID_COVER_STYLES:
        raise ValueError(f"Unknown visual.cover_style `{c_style}` (expected one of {VALID_COVER_STYLES})")
    if t_style not in VALID_THUMB_STYLES:
        raise ValueError(f"Unknown visual.thumbnail_style `{t_style}` (expected one of {VALID_THUMB_STYLES})")

    if require_art:
        for art_name in ("cover_art_raw.png", "youtube_art_raw.png"):
            art_p = album_dir / art_name
            if not art_p.is_file():
                raise FileNotFoundError(f"Missing required album artwork `{art_p}`")

    return {
        "video_layout": v_layout,
        "cover_style": c_style,
        "thumbnail_style": t_style,
        "thumbnail_pill": str(vis.get("thumbnail_pill") or f"{manifest['artist'].upper()}  ·  {manifest['year']}"),
        "accent_rgb": _hex_to_rgb(vis.get("accent_hex", "#F5D08A"), (245, 208, 138)),
        "secondary_rgb": _hex_to_rgb(vis.get("secondary_hex", "#93C5FD"), (147, 197, 253)),
        "glass_rgb": _hex_to_rgb(vis.get("glass_hex", "#091324"), (9, 19, 36)),
        "spectrum": bool(vis.get("spectrum", v_layout in ("right_tracklist_spectrum", "left_tracklist_spectrum"))),
    }


# --- 2. Audio Mastering & Archival Encoding ---


def measure_lufs(wav_path: Path) -> float:
    proc = subprocess.run(
        ["ffmpeg", "-hide_banner", "-nostats", "-i", str(wav_path), "-af", "ebur128=framelog=quiet", "-f", "null", "-"],
        capture_output=True, text=True, check=True,
    )
    matches = re.findall(r"I:\s*(-?\d+(?:\.\d+)?)\s*LUFS", proc.stderr)
    if not matches:
        raise RuntimeError(f"Could not parse LUFS for {wav_path}")
    return float(matches[-1])


def soft_limit(audio: np.ndarray, ceiling_db: float = -1.0) -> np.ndarray:
    ceil = 10.0 ** (ceiling_db / 20.0)
    knee = ceil * 0.88
    mag = np.abs(audio)
    over = np.maximum(0.0, mag - knee)
    headroom = ceil - knee
    limited = np.where(mag > knee, knee + headroom * np.tanh(over / max(1e-6, headroom)), mag)
    return (np.sign(audio) * limited).astype(np.float32)


def trim_edges(audio: np.ndarray, sr: int, max_lead_s: float = 0.20, max_tail_s: float = 1.80) -> np.ndarray:
    peak_env = np.max(np.abs(audio), axis=1)
    active = np.where(peak_env > 1e-4)[0]
    if len(active) == 0:
        return audio
    s0 = max(0, int(active[0]) - int(max_lead_s * sr))
    s1 = min(len(audio), int(active[-1]) + int(max_tail_s * sr))
    out = audio[s0:s1].copy()
    fi = min(int(0.015 * sr), len(out) // 4)
    fo = min(int(0.140 * sr), len(out) // 4)
    if fi > 1:
        out[:fi] *= np.linspace(0.0, 1.0, fi, dtype=np.float32)[:, None]
    if fo > 1:
        out[-fo:] *= np.linspace(1.0, 0.0, fo, dtype=np.float32)[:, None]
    return out


def resolve_track_source_wav(spec: dict[str, Any], *, force_bounce: bool = False) -> Path:
    """Resolve track WAV: explicit `source_wav` -> cached bounce in `project_dir` -> headless `StudioApp` bounce."""
    src_raw = spec.get("source_wav")
    src_path = Path(src_raw).expanduser() if src_raw else None
    if src_path is not None and src_path.is_file() and not force_bounce:
        return src_path

    proj_raw = spec.get("project_dir")
    proj_dir = Path(proj_raw).expanduser() if proj_raw else (src_path.parent if src_path else None)
    if proj_dir is None or not (proj_dir / "studio.json").is_file():
        raise FileNotFoundError(f"Missing source_wav ({src_path}) and no studio.json in {proj_dir}")

    if not force_bounce:
        data = json.loads((proj_dir / "studio.json").read_text(encoding="utf-8"))
        bounces = [
            n for n in data.get("nodes", [])
            if n.get("kind") == "realization" and (n.get("origin") or {}).get("command") == "mixer.bounce"
        ]
        if bounces:
            sha = (bounces[-1].get("payload") or {}).get("audio_sha256")
            if sha:
                cand = proj_dir / "audio" / f"{sha}.wav"
                if cand.is_file():
                    return cand

    from ui.server import StudioApp

    print(f"Bouncing canonical master from {proj_dir.name} ...")
    app = StudioApp(proj_dir)
    g = app.graph
    tracks = g.nodes(kind="track")
    tr = next((t for t in tracks if t.id == "track_song"), tracks[0])
    mb = g.nodes(kind="mix_board")[0]
    ex = app.runner.render_track_against_mixer(g, tr.id, mb.id)
    out = Path(ex.audio_path)
    if src_path is not None:
        src_path.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(out, src_path)
        return src_path
    return out


def master_album_audio(album_dir: Path, manifest: dict[str, Any], *, force_bounce: bool = False) -> dict[str, Any]:
    from engine.audio_io import ensure_stereo_f32, read_audio_file, write_audio_file

    tracks_dir = album_dir / "tracks"
    tracks_dir.mkdir(parents=True, exist_ok=True)
    segments: list[np.ndarray] = []
    meta_tracks: list[dict[str, Any]] = []
    m3u_lines = ["#EXTM3U"]
    cursor_sec = 0.0

    for idx, spec in enumerate(manifest["tracks"], start=1):
        src = resolve_track_source_wav(spec, force_bounce=force_bounce)
        raw_lufs = measure_lufs(src)
        target_lufs = float(spec.get("target_lufs", -13.8))
        gain_db = max(-9.0, min(9.0, target_lufs - raw_lufs))

        pcm, _ = read_audio_file(src, target_sr=SR)
        pcm = ensure_stereo_f32(pcm)
        pcm = trim_edges(pcm, SR)
        pcm = soft_limit(pcm * np.float32(10.0 ** (gain_db / 20.0)), ceiling_db=-1.0)

        slug = spec["slug"]
        out_trk = tracks_dir / f"{slug}.wav"
        write_audio_file(out_trk, pcm, SR)
        final_lufs = measure_lufs(out_trk)
        dur_s = len(pcm) / float(SR)
        gap_s = float(spec.get("gap_after_sec", 2.2)) if idx < len(manifest["tracks"]) else 0.0

        meta_tracks.append({
            "num": idx,
            "title": spec["title"],
            "slug": slug,
            "meter": str(spec.get("meter") or "4/4"),
            "bpm": int(spec.get("bpm") or 120),
            "key": str(spec.get("key") or ""),
            "start_sec": round(cursor_sec, 3),
            "start_mmss": fmt_mmss(cursor_sec),
            "duration_sec": round(dur_s, 3),
            "dur_mmss": fmt_mmss(dur_s),
            "lufs": round(final_lufs, 2),
            "gap_after_sec": gap_s,
            "note": str(spec.get("note") or ""),
            "wav_path": str(out_trk),
        })
        m3u_lines.append(f"#EXTINF:{int(round(dur_s))},{manifest['artist']} - {spec['title']}")
        m3u_lines.append(f"tracks/{slug}.wav")
        print(
            f"  {idx:02d}. {spec['title']:28s} | {fmt_mmss(cursor_sec)} ({fmt_mmss(dur_s)}) "
            f"| {raw_lufs:5.1f} -> {final_lufs:5.1f} LUFS ({gain_db:+.1f} dB)"
        )

        segments.append(pcm)
        cursor_sec += dur_s
        if gap_s > 0.0:
            segments.append(np.zeros((int(round(gap_s * SR)), 2), dtype=np.float32))
            cursor_sec += gap_s

    full_audio = np.concatenate(segments, axis=0)
    base = manifest["base_name"]
    full_wav = album_dir / f"{base}.wav"
    write_audio_file(full_wav, full_audio, SR)
    album_lufs = measure_lufs(full_wav)
    album_peak_db = 20.0 * np.log10(max(1e-9, float(np.max(np.abs(full_audio)))))

    credit = str(manifest.get("artist_credit") or "").strip()
    artist_disp = f"{manifest['artist']} ({credit})" if credit else manifest["artist"]
    lines = [
        f"{artist_disp} — {manifest['album']} ({manifest['year']})",
        f"Kesto: {fmt_mmss(cursor_sec)}  |  Integrated Loudness: {album_lufs:.1f} LUFS  |  Peak: {album_peak_db:.2f} dBFS",
        "=" * 88,
    ]
    for t in meta_tracks:
        lines.append(f"{t['num']:02d}. [{t['start_mmss']}]  {t['title']}  ({t['dur_mmss']})  — {t['note']}")
    (album_dir / "tracklist.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")
    (album_dir / "album.m3u8").write_text("\n".join(m3u_lines) + "\n", encoding="utf-8")

    meta = {
        "schema_version": 1,
        "artist": manifest["artist"],
        "artist_credit": credit,
        "album": manifest["album"],
        "subtitle": str(manifest.get("subtitle") or ""),
        "status": str(manifest.get("status") or "final — YouTube-julkaisupaketti"),
        "year": str(manifest["year"]),
        "release_date": str(manifest.get("release_date") or manifest["year"]),
        "base_name": base,
        "duration_sec": round(cursor_sec, 3),
        "duration_mmss": fmt_mmss(cursor_sec),
        "integrated_lufs": round(album_lufs, 2),
        "peak_dbfs": round(album_peak_db, 2),
        "tracks": meta_tracks,
    }
    (album_dir / "tracklist_meta.json").write_text(json.dumps(meta, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"Mastered WAV -> {full_wav.name} ({fmt_mmss(cursor_sec)}, {album_lufs:.1f} LUFS, peak {album_peak_db:.2f} dBFS)")
    return meta


def write_cue_and_ffmeta(album_dir: Path, manifest: dict[str, Any], meta: dict[str, Any]) -> tuple[Path, Path]:
    base = manifest["base_name"]
    tracks = meta["tracks"]
    total_sec = float(meta["duration_sec"])
    genre = str(manifest.get("genre") or "Experimental Instrumental")

    cue_lines = [
        f'REM GENRE "{genre}"',
        f"REM DATE {meta['year']}",
        f'PERFORMER "{meta["artist"]}"',
        f'TITLE "{meta["album"]}"',
        f'FILE "{base}.wav" WAVE',
    ]
    for t in tracks:
        cue_lines += [
            f"  TRACK {t['num']:02d} AUDIO",
            f'    TITLE "{t["title"]}"',
            f'    PERFORMER "{meta["artist"]}"',
            f"    INDEX 01 {fmt_cue_time(float(t['start_sec']))}",
        ]
    cue_path = album_dir / f"{base}.cue"
    cue_path.write_text("\n".join(cue_lines) + "\n", encoding="utf-8")

    ff_lines = [
        ";FFMETADATA1",
        f"title={meta['artist']} – {meta['album']} (Koko albumi)",
        f"artist={meta['artist']}",
        f"album={meta['album']}",
        f"date={meta['release_date']}",
        "",
    ]
    for i, t in enumerate(tracks):
        s_ms = int(round(float(t["start_sec"]) * 1000.0))
        e_ms = int(round(float(tracks[i + 1]["start_sec"]) * 1000.0)) if i + 1 < len(tracks) else int(round(total_sec * 1000.0))
        ff_lines += [
            "[CHAPTER]",
            "TIMEBASE=1/1000",
            f"START={s_ms}",
            f"END={e_ms}",
            f"title={t['num']:02d}. {t['title']}",
            "",
        ]
    chap_path = album_dir / "chapters.ffmeta"
    chap_path.write_text("\n".join(ff_lines), encoding="utf-8")
    return cue_path, chap_path


def encode_archival_audio(album_dir: Path, manifest: dict[str, Any], meta: dict[str, Any], cover_path: Path, chap_path: Path) -> None:
    base = manifest["base_name"]
    wav_path = album_dir / f"{base}.wav"
    credit = str(manifest.get("artist_credit") or "").strip()
    artist_tag = f"{meta['artist']} ({credit})" if credit else meta["artist"]
    common_meta = [
        "-metadata", f"artist={artist_tag}",
        "-metadata", f"album_artist={meta['artist']}",
        "-metadata", f"album={meta['album']}",
        "-metadata", f"title={meta['album']}",
        "-metadata", f"date={meta['year']}",
    ]

    subprocess.run([
        "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
        "-i", str(wav_path), "-i", str(cover_path),
        "-map", "0:a", "-map", "1:v",
        "-c:a", "flac", "-compression_level", "8",
        "-c:v", "png", "-disposition:v", "attached_pic",
        *common_meta,
        str(album_dir / f"{base}.flac"),
    ], check=True)
    subprocess.run([
        "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
        "-i", str(wav_path), "-i", str(cover_path), "-i", str(chap_path),
        "-map", "0:a", "-map", "1:v", "-map_metadata", "2",
        "-c:a", "aac", "-b:a", "320k", "-movflags", "+faststart",
        "-c:v", "mjpeg", "-disposition:v", "attached_pic",
        *common_meta,
        str(album_dir / f"{base}.m4a"),
    ], check=True)
    subprocess.run([
        "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
        "-i", str(wav_path), "-i", str(cover_path),
        "-map", "0:a", "-map", "1:v",
        "-c:a", "libmp3lame", "-b:a", "320k",
        "-c:v", "mjpeg", "-id3v2_version", "3",
        "-metadata:s:v", "title=Album cover", "-metadata:s:v", "comment=Cover (front)",
        *common_meta,
        str(album_dir / f"{base}.mp3"),
    ], check=True)
    print(f"Encoded cover-tagged archival {base}.{{flac,m4a,mp3}}")


# --- 3. Visual Rendering Helpers (Deliberate Multi-Style Variety!) ---


def _fit_cover(img: Image.Image, tw: int, th: int, inset_frac: float = 0.0) -> Image.Image:
    if inset_frac > 0.0:
        w, h = img.size
        mx, my = int(round(w * inset_frac)), int(round(h * inset_frac))
        img = img.crop((mx, my, w - mx, h - my))
    iw, ih = img.size
    scale = max(tw / iw, th / ih)
    nw, nh = int(round(iw * scale)), int(round(ih * scale))
    res = img.resize((nw, nh), Image.Resampling.LANCZOS)
    x0 = (nw - tw) // 2
    y0 = (nh - th) // 2
    return res.crop((x0, y0, x0 + tw, y0 + th))


def _draw_shadow_text(
    draw: ImageDraw.ImageDraw,
    xy: tuple[float, float],
    text: str,
    font: ImageFont.FreeTypeFont,
    fill: tuple[int, int, int, int],
    *,
    offset: tuple[int, int] = (0, 3),
    shadow: tuple[int, int, int, int] = (6, 12, 24, 195),
) -> None:
    x, y = xy
    draw.text((x + offset[0], y + offset[1]), text, font=font, fill=shadow)
    draw.text((x, y), text, font=font, fill=fill)


def _measure_spaced_text(
    draw: ImageDraw.ImageDraw,
    text: str,
    font: ImageFont.FreeTypeFont,
    *,
    tracking: float = 0.0,
) -> float:
    if not text:
        return 0.0
    widths = [draw.textlength(ch, font=font) for ch in text]
    return float(sum(widths) + tracking * max(0, len(text) - 1))


def _draw_spaced_text(
    draw: ImageDraw.ImageDraw,
    anchor_x: float,
    y: float,
    text: str,
    font: ImageFont.FreeTypeFont,
    fill: tuple[int, int, int, int],
    *,
    tracking: float = 0.0,
    align: str = "center",
    shadow: tuple[int, int, tuple[int, int, int, int]] | None = None,
) -> float:
    widths = [draw.textlength(ch, font=font) for ch in text]
    total_w = sum(widths) + tracking * max(0, len(text) - 1)
    x = anchor_x - total_w / 2.0 if align == "center" else (anchor_x - total_w if align == "right" else anchor_x)
    for ch, w in zip(text, widths):
        if shadow is not None:
            draw.text((x + shadow[0], y + shadow[1]), ch, font=font, fill=shadow[2])
        draw.text((x, y), ch, font=font, fill=fill)
        x += w + tracking
    return total_w


def _bottom_left_vignette(img: Image.Image, glass_rgb: tuple[int, int, int], strength: float = 0.76) -> Image.Image:
    w, h = img.size
    yy = np.linspace(0.0, 1.0, h, dtype=np.float32)[:, None]
    xx = np.linspace(0.0, 1.0, w, dtype=np.float32)[None, :]
    bot = np.clip((yy - 0.48) / 0.52, 0.0, 1.0) ** 1.65
    left = np.clip((0.70 - xx) / 0.70, 0.0, 1.0) ** 1.35
    alpha = np.clip(bot * (0.50 + 0.55 * left) * strength, 0.0, 1.0)
    arr = np.zeros((h, w, 4), dtype=np.uint8)
    arr[..., 0], arr[..., 1], arr[..., 2] = glass_rgb
    arr[..., 3] = (alpha * 255.0).astype(np.uint8)
    return Image.alpha_composite(img, Image.fromarray(arr, mode="RGBA"))


def render_cover(album_dir: Path, meta: dict[str, Any], vis: dict[str, Any]) -> Path:
    raw = Image.open(album_dir / "cover_art_raw.png").convert("RGBA")
    cov = _fit_cover(raw, 2000, 2000, inset_frac=0.01)
    ar, ag, ab = vis["accent_rgb"]
    gr, gg, gb = vis["glass_rgb"]

    grad = Image.new("RGBA", (2000, 2000), (0, 0, 0, 0))
    gdraw = ImageDraw.Draw(grad)
    for y in range(520):
        a = int(195 * ((1.0 - y / 520.0) ** 1.5))
        gdraw.line([(0, y), (2000, y)], fill=(gr, gg, gb, a))
    for y in range(1520, 2000):
        a = int(205 * (((y - 1520) / 480.0) ** 1.5))
        gdraw.line([(0, y), (2000, y)], fill=(gr, gg, gb, a))
    cov = Image.alpha_composite(cov, grad)
    draw = ImageDraw.Draw(cov)

    f_title = ImageFont.truetype(FONT_SERIF_BOLD, 138)
    f_artist = ImageFont.truetype(FONT_SANS_BOLD, 38)
    f_foot = ImageFont.truetype(FONT_SANS_REG, 30)

    credit = meta.get("artist_credit") or ""
    byline = f"{meta['artist'].upper()}  ·  {credit.upper()}  ·  {meta['year']}" if credit else f"{meta['artist'].upper()}  ·  {meta['year']}"

    if vis["cover_style"] == "bottom_left":
        _draw_spaced_text(draw, 110, 1620, byline, f_artist, (ar, ag, ab, 245), tracking=8, align="left", shadow=(0, 3, (gr, gg, gb, 220)))
        _draw_shadow_text(draw, (106, 1682), meta["album"].upper(), f_title, (250, 250, 252, 255), offset=(0, 6))
        if meta.get("subtitle"):
            _draw_shadow_text(draw, (110, 1852), meta["subtitle"], f_foot, (219, 234, 254, 235), offset=(0, 2))
    else:
        _draw_spaced_text(draw, 1000, 128, meta["album"].upper(), f_title, (250, 250, 252, 255), tracking=4, align="center", shadow=(0, 6, (gr, gg, gb, 235)))
        _draw_spaced_text(draw, 1000, 306, byline, f_artist, (ar, ag, ab, 245), tracking=12, align="center", shadow=(0, 3, (gr, gg, gb, 215)))
        if meta.get("subtitle"):
            _draw_spaced_text(draw, 1000, 1916, meta["subtitle"].upper(), f_foot, (216, 228, 242, 215), tracking=6, align="center", shadow=(0, 2, (gr, gg, gb, 200)))

    out = album_dir / "cover.png"
    cov.convert("RGB").save(out, "PNG", optimize=True)
    print(f"Rendered 2000x2000 cover -> {out.name} ({vis['cover_style']})")
    return out


def render_thumbnail(album_dir: Path, meta: dict[str, Any], vis: dict[str, Any]) -> Path:
    raw = Image.open(album_dir / "youtube_art_raw.png").convert("RGBA")
    thumb = _fit_cover(raw, 1280, 720)
    ar, ag, ab = vis["accent_rgb"]
    sr, sg, sb = vis["secondary_rgb"]
    gr, gg, gb = vis["glass_rgb"]
    n_tr = len(meta["tracks"])

    if vis["thumbnail_style"] == "right_editorial":
        grad = Image.new("RGBA", (1280, 720), (0, 0, 0, 0))
        gdraw = ImageDraw.Draw(grad)
        for x in range(520, 1280):
            a = int(226 * (((x - 520) / 760.0) ** 1.15))
            gdraw.line([(x, 0), (x, 720)], fill=(gr, gg, gb, a))
        thumb = Image.alpha_composite(thumb, grad)
        draw = ImageDraw.Draw(thumb)

        f_artist = ImageFont.truetype(FONT_SANS_BOLD, 26)
        f_title = ImageFont.truetype(FONT_SERIF_BOLD, 74)
        f_sub = ImageFont.truetype(FONT_SANS_REG, 22)
        f_pill = ImageFont.truetype(FONT_SANS_BOLD, 20)
        rx = 1226
        _draw_spaced_text(draw, rx, 110, meta["artist"].upper(), f_artist, (sr, sg, sb, 250), tracking=12, align="right", shadow=(0, 3, (gr, gg, gb, 225)))
        _draw_spaced_text(draw, rx, 178, meta["album"], f_title, (252, 248, 242, 255), tracking=1.0, align="right", shadow=(0, 6, (gr, gg, gb, 235)))
        draw.line([(rx - 420, 294), (rx, 294)], fill=(ar, ag, ab, 228), width=3)
        sub_txt = meta.get("subtitle") or f"{n_tr} kappaletta"
        _draw_spaced_text(draw, rx, 318, sub_txt, f_sub, (226, 236, 246, 242), tracking=0.4, align="right", shadow=(0, 2, (gr, gg, gb, 215)))

        pill_txt = f"KOKO ALBUMI  ·  {n_tr} RAITAA  ·  {meta['duration_mmss']}"
        pill_track = 2.5
        pw = int(round(_measure_spaced_text(draw, pill_txt, f_pill, tracking=pill_track))) + 64
        ov = Image.new("RGBA", (1280, 720), (0, 0, 0, 0))
        ImageDraw.Draw(ov).rounded_rectangle([rx - pw, 488, rx, 552], radius=14, fill=(gr, gg, gb, 214), outline=(ar, ag, ab, 230), width=2)
        thumb = Image.alpha_composite(thumb, ov)
        draw = ImageDraw.Draw(thumb)
        _draw_spaced_text(draw, rx - pw / 2.0, 507, pill_txt, f_pill, (252, 248, 244, 252), tracking=pill_track, align="center")
    else:
        thumb = _bottom_left_vignette(thumb, vis["glass_rgb"], strength=0.78)
        draw = ImageDraw.Draw(thumb)
        f_kicker = ImageFont.truetype(FONT_SANS_BOLD, 20)
        f_title = ImageFont.truetype(FONT_SERIF_BOLD, 76)
        f_sub = ImageFont.truetype(FONT_SANS_REG, 24)
        f_badge = ImageFont.truetype(FONT_SANS_BOLD, 18)

        x0 = 64
        _draw_shadow_text(draw, (x0, 474), f"FULL ALBUM  ·  {n_tr} KAPPALETTA  ·  {meta['duration_mmss']}", f_kicker, (ar, ag, ab, 248), offset=(0, 2))
        _draw_shadow_text(draw, (x0 - 2, 502), meta["album"].upper(), f_title, (248, 250, 252, 255), offset=(0, 4))
        draw.rounded_rectangle((x0, 602, x0 + 180, 605), radius=2, fill=(ar, ag, ab, 228))
        credit = meta.get("artist_credit") or ""
        sub_line = f"{credit}  —  {meta['subtitle']}" if (credit and meta.get("subtitle")) else (meta.get("subtitle") or credit)
        if sub_line:
            _draw_shadow_text(draw, (x0, 620), sub_line, f_sub, (219, 234, 254, 235), offset=(0, 2))

        pill_txt = vis["thumbnail_pill"]
        pill_w = int(draw.textlength(pill_txt, font=f_badge)) + 44
        ov = Image.new("RGBA", (1280, 720), (0, 0, 0, 0))
        ImageDraw.Draw(ov).rounded_rectangle((x0, 42, x0 + pill_w, 78), radius=18, fill=(gr, gg, gb, 180), outline=(ar, ag, ab, 165), width=1)
        thumb = Image.alpha_composite(thumb, ov)
        draw = ImageDraw.Draw(thumb)
        draw.text((x0 + 22, 49), pill_txt, font=f_badge, fill=(ar, ag, ab, 248))

    out = album_dir / "youtube_thumbnail.png"
    thumb.convert("RGB").save(out, "PNG", optimize=True)
    print(f"Rendered 1280x720 thumbnail -> {out.name} ({vis['thumbnail_style']})")
    return out


# --- 4. Four Distinct Video Layouts (`SPEC-107`) ---


def _render_side_tracklist_assets(album_dir: Path, meta: dict[str, Any], vis: dict[str, Any], *, side: str) -> tuple[Path, Path, tuple[int, int, int, int]]:
    raw = Image.open(album_dir / "youtube_art_raw.png").convert("RGBA")
    base = _fit_cover(raw, 1920, 1080)
    ar, ag, ab = vis["accent_rgb"]
    sr, sg, sb = vis["secondary_rgb"]
    gr, gg, gb = vis["glass_rgb"]

    px0, py0, px1, py1 = (1136, 50, 1866, 1030) if side == "right" else (54, 50, 784, 1030)
    cropped = base.crop((px0, py0, px1, py1)).filter(ImageFilter.GaussianBlur(radius=14))
    mask = Image.new("L", (px1 - px0, py1 - py0), 0)
    ImageDraw.Draw(mask).rounded_rectangle([0, 0, px1 - px0 - 1, py1 - py0 - 1], radius=24, fill=255)
    base.paste(cropped, (px0, py0), mask)

    overlay = Image.new("RGBA", (1920, 1080), (0, 0, 0, 0))
    od = ImageDraw.Draw(overlay)
    od.rounded_rectangle([px0, py0, px1, py1], radius=24, fill=(gr, gg, gb, 218), outline=(sr, sg, sb, 134), width=2)
    spec_box = (px0 + 38, 796, px1 - 38, 944)
    if vis["spectrum"]:
        od.rounded_rectangle(spec_box, radius=14, fill=(4, 8, 16, 188), outline=(ar, ag, ab, 140), width=1)
    base = Image.alpha_composite(base, overlay)
    draw = ImageDraw.Draw(base)

    f_artist = ImageFont.truetype(FONT_SANS_BOLD, 22)
    f_title = ImageFont.truetype(FONT_SERIF_BOLD, 54)
    f_sub = ImageFont.truetype(FONT_SANS_REG, 19)
    f_foot = ImageFont.truetype(FONT_SANS_REG, 15)

    lx = px0 + 38
    credit = meta.get("artist_credit") or ""
    hdr = f"{meta['artist'].upper()}  ·  {credit.upper()}" if credit else meta["artist"].upper()
    _draw_spaced_text(draw, lx, 80, hdr, f_artist, (sr, sg, sb, 248), tracking=8, align="left")
    _draw_spaced_text(draw, lx, 116, meta["album"], f_title, (252, 248, 242, 255), tracking=0.8, align="left")
    n_tr = len(meta["tracks"])
    draw.text((lx, 188), f"{n_tr} raitaa · {meta['duration_mmss']} · {meta['year']}", font=f_sub, fill=(ar, ag, ab, 238))
    draw.line([(lx, 228), (px1 - 38, 228)], fill=(ar, ag, ab, 168), width=2)
    draw.text((lx, 972), f"{meta['artist']} · Super Studio · {meta['release_date']}", font=f_foot, fill=(180, 198, 218, 205))

    bg_path = album_dir / "youtube_bg.png"
    base.convert("RGB").save(bg_path, "PNG", optimize=True)

    # Dynamic row spacing so 6..14 tracks always stay safely above the spectrum box (y=796)!
    tracks = meta["tracks"]
    total_sec = float(meta["duration_sec"])
    avail_h = (772 if vis["spectrum"] else 930) - 252
    dy = min(58, max(34, avail_h // max(1, len(tracks))))
    f_sz = 23 if dy >= 48 else 20
    act_bgr = _rgb_to_ass_bgr(vis["accent_rgb"])
    sec_bgr = _rgb_to_ass_bgr(vis["secondary_rgb"])

    ass_lines = [
        "[Script Info]",
        "ScriptType: v4.00+",
        "PlayResX: 1920",
        "PlayResY: 1080",
        "ScaledBorderAndShadow: yes",
        "",
        "[V4+ Styles]",
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding",
        f"Style: TrackDim,Noto Sans,{f_sz},&H00DCE6F0,&H00FFFFFF,&H00080D18,&H00000000,0,0,0,0,100,100,0.3,0,1,0.8,0,7,0,0,0,1",
        f"Style: TrackAct,Noto Sans,{f_sz + 2},{act_bgr},&H00FFFFFF,&H00120A04,&H00000000,1,0,0,0,100,100,0.5,0,1,1.4,0,7,0,0,0,1",
        "Style: TimeDim,DejaVu Sans Mono,16,&H00A6B8CC,&H00FFFFFF,&H00080D18,&H00000000,0,0,0,0,100,100,0,0,1,0.6,0,9,0,0,0,1",
        f"Style: TimeAct,DejaVu Sans Mono,17,{sec_bgr},&H00FFFFFF,&H00120A04,&H00000000,1,0,0,0,100,100,0,0,1,1.0,0,9,0,0,0,1",
        "",
        "[Events]",
        "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text",
    ]
    for cur_idx, cur_t in enumerate(tracks):
        t0 = fmt_ass_time(float(cur_t["start_sec"]))
        t1 = fmt_ass_time(float(tracks[cur_idx + 1]["start_sec"])) if cur_idx + 1 < len(tracks) else fmt_ass_time(total_sec)
        for row_idx, row_t in enumerate(tracks):
            y = 252 + row_idx * dy
            is_act = row_idx == cur_idx
            prefix = "▶ " if is_act else "   "
            ass_lines.append(f"Dialogue: 1,{t0},{t1},{'TrackAct' if is_act else 'TrackDim'},,0,0,0,,{{\\pos({lx},{y})}}{prefix}{row_t['num']:02d}. {row_t['title']}")
            ass_lines.append(f"Dialogue: 1,{t0},{t1},{'TimeAct' if is_act else 'TimeDim'},,0,0,0,,{{\\pos({px1 - 38},{y + 3})}}{row_t['start_mmss']} ({row_t['dur_mmss']})")

    ass_path = album_dir / "tracklist_overlay.ass"
    ass_path.write_text("\n".join(ass_lines) + "\n", encoding="utf-8")
    return bg_path, ass_path, spec_box


def _render_chapter_slides(album_dir: Path, meta: dict[str, Any], vis: dict[str, Any], *, minimal: bool) -> Path:
    slides_dir = album_dir / "slides"
    slides_dir.mkdir(parents=True, exist_ok=True)
    raw = Image.open(album_dir / "youtube_art_raw.png").convert("RGBA")
    base = _bottom_left_vignette(_fit_cover(raw, 1920, 1080), vis["glass_rgb"], strength=0.72 if not minimal else 0.64)
    ar, ag, ab = vis["accent_rgb"]
    sr, sg, sb = vis["secondary_rgb"]
    gr, gg, gb = vis["glass_rgb"]

    fv_album = ImageFont.truetype(FONT_SERIF_BOLD, 34)
    fv_kicker = ImageFont.truetype(FONT_SANS_BOLD, 21)
    fv_track = ImageFont.truetype(FONT_SERIF_BOLD, 56)
    fv_meta = ImageFont.truetype(FONT_SANS_REG, 24)

    credit = meta.get("artist_credit") or ""
    wm_sub = f"{meta['artist'].upper()}  ·  {credit.upper()}  ·  {meta['year']}" if credit else f"{meta['artist'].upper()}  ·  {meta['year']}"
    tracks = meta["tracks"]
    n_tr = len(tracks)

    concat_lines: list[str] = []
    total_sec = float(meta["duration_sec"])

    for i, tr in enumerate(tracks):
        idx = int(tr["num"])
        frame = base.copy()
        if not minimal:
            card_x, card_y, card_w, card_h = 72, 818, 1060, 198
            ov = Image.new("RGBA", (1920, 1080), (0, 0, 0, 0))
            ImageDraw.Draw(ov).rounded_rectangle(
                (card_x, card_y, card_x + card_w, card_y + card_h),
                radius=20,
                fill=(gr, gg, gb, 178),
                outline=(ar, ag, ab, 118),
                width=2,
            )
            frame = Image.alpha_composite(frame, ov)
            df = ImageDraw.Draw(frame)
            _draw_shadow_text(df, (76, 52), meta["album"].upper(), fv_album, (248, 250, 252, 232), offset=(0, 2))
            _draw_shadow_text(df, (78, 96), wm_sub, fv_kicker, (ar, ag, ab, 218), offset=(0, 2))

            tx = card_x + 36
            _draw_shadow_text(df, (tx, card_y + 24), f"NYT SOI  ·  RAITA {idx:02d} / {n_tr}  ·  {tr['start_mmss']}", fv_kicker, (ar, ag, ab, 245), offset=(0, 1))
            _draw_shadow_text(df, (tx, card_y + 56), tr["title"], fv_track, (248, 250, 252, 255), offset=(0, 3))
            meta_parts = [p for p in (tr.get("meter"), f"{tr['bpm']} BPM" if tr.get("bpm") else "", tr.get("key"), tr["dur_mmss"]) if p]
            _draw_shadow_text(df, (tx, card_y + 132), "  ·  ".join(meta_parts), fv_meta, (sr, sg, sb, 228), offset=(0, 1))

            dot_y = card_y + 168
            dot_gap = 12
            avail_w = card_w - 72 - dot_gap * max(0, n_tr - 1)
            dot_w = max(16, avail_w // max(1, n_tr))
            for j in range(1, n_tr + 1):
                dx = tx + (j - 1) * (dot_w + dot_gap)
                col = (ar, ag, ab, 255) if j == idx else ((ar, ag, ab, 155) if j < idx else (148, 163, 184, 72))
                hb = 6 if j == idx else 4
                df.rounded_rectangle((dx, dot_y - (1 if j == idx else 0), dx + dot_w, dot_y + hb), radius=3, fill=col)
        else:
            df = ImageDraw.Draw(frame)
            _draw_shadow_text(df, (76, 52), meta["album"].upper(), fv_album, (248, 250, 252, 210), offset=(0, 2))
            _draw_shadow_text(df, (78, 96), wm_sub, fv_kicker, (ar, ag, ab, 195), offset=(0, 2))
            _draw_shadow_text(df, (78, 888), f"{idx:02d} / {n_tr}  ·  {tr['start_mmss']}", fv_kicker, (ar, ag, ab, 235), offset=(0, 1))
            _draw_shadow_text(df, (76, 920), tr["title"], fv_track, (248, 250, 252, 248), offset=(0, 3))

        out_p = slides_dir / f"slide_{idx:02d}.png"
        frame.convert("RGB").save(out_p, "PNG")
        if idx == 1:
            shutil.copy2(out_p, album_dir / "youtube_bg.png")

        t0 = float(tr["start_sec"])
        t1 = float(tracks[i + 1]["start_sec"]) if i + 1 < len(tracks) else total_sec
        concat_lines.append(f"file '{out_p.resolve()}'")
        concat_lines.append(f"duration {max(0.5, t1 - t0):.3f}")

    last_slide = (slides_dir / f"slide_{int(tracks[-1]['num']):02d}.png").resolve()
    concat_lines.append(f"file '{last_slide}'")
    concat_path = album_dir / "slides_concat.txt"
    concat_path.write_text("\n".join(concat_lines) + "\n", encoding="utf-8")
    print(f"Rendered {n_tr} 1920x1080 chapter slides ({'minimal_cinema' if minimal else 'bottom_now_playing_cards'})")
    return concat_path


def render_youtube_mp4(album_dir: Path, manifest: dict[str, Any], meta: dict[str, Any], vis: dict[str, Any], chap_path: Path) -> Path:
    base = manifest["base_name"]
    wav_path = album_dir / f"{base}.wav"
    out_mp4 = album_dir / f"{base}_YouTube_1080p.mp4"
    layout = vis["video_layout"]
    total_sec = float(meta["duration_sec"])
    fade_out = f"{max(0.5, total_sec - 2.5):.2f}"
    credit = str(manifest.get("artist_credit") or "").strip()
    artist_tag = f"{meta['artist']} ({credit})" if credit else meta["artist"]

    if layout in ("right_tracklist_spectrum", "left_tracklist_spectrum"):
        side = "right" if layout == "right_tracklist_spectrum" else "left"
        bg_path, ass_path, spec_box = _render_side_tracklist_assets(album_dir, meta, vis, side=side)
        ass_esc = str(ass_path).replace("\\", "\\\\").replace(":", "\\:")
        ar, ag, ab = vis["accent_rgb"]
        sr, sg, sb = vis["secondary_rgb"]
        c1 = f"0x{ar:02X}{ag:02X}{ab:02X}"
        c2 = f"0x{sr:02X}{sg:02X}{sb:02X}"
        if vis["spectrum"]:
            sx, sy = spec_box[0] + 10, spec_box[1] + 10
            sw, sh = (spec_box[2] - spec_box[0]) - 20, (spec_box[3] - spec_box[1]) - 20
            fc = (
                f"[1:a]showfreqs=s={sw}x{sh}:mode=bar:ascale=log:fscale=log:win_size=2048:overlap=0.75:"
                f"averaging=3:colors={c1}|{c2}:cmode=separate,format=rgba,"
                f"geq=r='r(X,Y)':g='g(X,Y)':b='b(X,Y)':a='if(gt(r(X,Y)+g(X,Y)+b(X,Y),18),232,0)'[spec];"
                f"[0:v][spec]overlay={sx}:{sy}:shortest=1,ass='{ass_esc}',"
                f"fade=t=in:st=0:d=1.2,fade=t=out:st={fade_out}:d=2.2,format=yuv420p[vout]"
            )
        else:
            fc = f"[0:v]ass='{ass_esc}',fade=t=in:st=0:d=1.2,fade=t=out:st={fade_out}:d=2.2,format=yuv420p[vout]"
        cmd = [
            "ffmpeg", "-y", "-hide_banner", "-loglevel", "warning",
            "-loop", "1", "-framerate", "24", "-i", str(bg_path),
            "-i", str(wav_path), "-i", str(chap_path),
            "-filter_complex", fc,
            "-map", "[vout]", "-map", "1:a", "-map_metadata", "2",
            "-c:v", "libx264", "-preset", "veryfast", "-tune", "stillimage", "-crf", "18",
            "-profile:v", "high", "-level", "4.1", "-r", "24",
            "-c:a", "aac", "-b:a", "320k", "-ar", "48000",
            "-movflags", "+faststart", "-shortest",
            "-metadata", f"artist={artist_tag}", "-metadata", f"album={meta['album']}",
            str(out_mp4),
        ]
    else:
        concat_path = _render_chapter_slides(album_dir, meta, vis, minimal=(layout == "minimal_cinema"))
        cmd = [
            "ffmpeg", "-y", "-hide_banner", "-loglevel", "warning",
            "-f", "concat", "-safe", "0", "-i", str(concat_path),
            "-i", str(wav_path), "-i", str(chap_path),
            "-vf", f"fps=24,format=yuv420p,fade=t=in:st=0:d=1.2,fade=t=out:st={fade_out}:d=2.2",
            "-map", "0:v", "-map", "1:a", "-map_metadata", "2",
            "-c:v", "libx264", "-preset", "veryfast", "-tune", "stillimage", "-crf", "18",
            "-profile:v", "high", "-level", "4.1",
            "-c:a", "aac", "-b:a", "320k", "-ar", "48000",
            "-movflags", "+faststart", "-shortest",
            "-metadata", f"artist={artist_tag}", "-metadata", f"album={meta['album']}",
            str(out_mp4),
        ]

    print(f"Encoding 1080p YouTube MP4 ({layout}) -> {out_mp4.name} ...")
    subprocess.run(cmd, check=True)
    print(f"Rendered -> {out_mp4.name} ({out_mp4.stat().st_size / (1024 * 1024):.1f} MB)")
    return out_mp4


# --- 5. Copy-Paste YouTube Release Sheet (`youtube_release.md`) ---


def write_youtube_release_md(album_dir: Path, manifest: dict[str, Any], meta: dict[str, Any], vis: dict[str, Any]) -> Path:
    base = manifest["base_name"]
    yt = dict(manifest.get("youtube") or {})
    credit = str(manifest.get("artist_credit") or "").strip()
    artist_full = f"{meta['artist']} ({credit})" if credit else meta["artist"]
    n_tr = len(meta["tracks"])

    yt_title = str(yt.get("title") or f"{meta['artist']} – {meta['album']} (Koko albumi / {meta['subtitle']})").strip()
    tr_lines = "\n".join(f"{t['start_mmss']} {t['num']:02d}. {t['title']}" for t in meta["tracks"])
    intros = yt.get("intro_paragraphs") or [
        f"{artist_full} – {meta['album']} ({meta['year']})\nKoko albumi ({n_tr} raitaa, {meta['duration_mmss']}) — {meta['subtitle']}."
    ]
    intro_block = "\n\n".join(str(p).strip() for p in intros)
    prod_note = str(yt.get("production_note") or "Sävelletty, orkestroitu ja masteroitu 100 % paikallisesti Super Studiolla / Gestate WASM -soittimilla.").strip()
    hashtags = " ".join(yt.get("hashtags") or [f"#{meta['artist']}", f"#{meta['album'].replace(' ', '')}", "#KokoAlbumi", "#FullAlbum", "#SuperStudio"])
    tags = ", ".join(yt.get("tags") or [meta["artist"], meta["album"], "koko albumi", "full album", "super studio"])

    md = f"""# YouTube-julkaisupaketti: {artist_full} — {meta['album']}

> **Julkaisupäivä:** `{meta['release_date']}` · **Kesto:** `{meta['duration_mmss']}` ({n_tr} raitaa) · **Master:** `{meta['integrated_lufs']:.1f} LUFS` / Peak `{meta['peak_dbfs']:.2f} dBFS` · **Videotyyli:** `{vis['video_layout']}`

## 1. Ladattavat tiedostot
- **Video (1080p Full HD, 24 fps, 320 kbps AAC + upotetut MP4-kappalemerkit):**
  `{album_dir / f"{base}_YouTube_1080p.mp4"}`
- **Pikkukuva / Custom Thumbnail (1280×720 PNG):**
  `{album_dir / "youtube_thumbnail.png"}`
- **Albumin neliökansi (2000×2000 PNG, esim. Bandcamp / arkisto):**
  `{album_dir / "cover.png"}`
- **Puhdas kansimaalaus ilman tekstejä:**
  `{album_dir / "cover_art_raw.png"}` · `{album_dir / "youtube_art_raw.png"}`
- **Häviötön arkistomasteri & jakelumuodot:**
  `{album_dir / f"{base}.flac"}` · `{album_dir / f"{base}.wav"}` · `{album_dir / f"{base}.mp3"}` · `{album_dir / f"{base}.m4a"}` · `{album_dir / f"{base}.cue"}`

---

## 2. Otsikko (Title — kopioi suoraan)
```text
{yt_title}
```

---

## 3. Kuvaus (Description — kopioi suoraan, sisältää YouTube-kappalemerkit!)
```text
{intro_block}

Kappaleet / Chapters:
{tr_lines}

Tuotanto & tekniikka:
{prod_note}

{hashtags}
```

---

## 4. Tagit (YouTube Studio → Näytä lisää → Tagit)
```text
{tags}
```
"""
    out = album_dir / "youtube_release.md"
    out.write_text(md, encoding="utf-8")
    print(f"Wrote release guide -> {out.name}")
    return out


# --- 6. CLI Entry Point ---


def build_album_release(
    album_dir: Path,
    *,
    validate_only: bool = False,
    skip_audio: bool = False,
    skip_video: bool = False,
    force_bounce: bool = False,
) -> dict[str, Any]:
    album_dir = album_dir.resolve()
    manifest_path = album_dir / "album_manifest.json"
    if not manifest_path.is_file():
        raise FileNotFoundError(f"Missing `{manifest_path}`")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    vis = validate_manifest(album_dir, manifest, require_art=not validate_only)

    if validate_only:
        print(f"[OK] {manifest['artist']} — {manifest['album']} ({len(manifest['tracks'])} tracks, layout={vis['video_layout']}, cover={vis['cover_style']}, thumb={vis['thumbnail_style']})")
        return {"manifest": manifest, "visual": vis}

    meta_path = album_dir / "tracklist_meta.json"
    if skip_audio and meta_path.is_file():
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
        print(f"Reusing existing mastered audio ({meta['duration_mmss']}, {meta['integrated_lufs']} LUFS)")
    else:
        meta = master_album_audio(album_dir, manifest, force_bounce=force_bounce)

    _cue, chap_path = write_cue_and_ffmeta(album_dir, manifest, meta)
    cover_path = render_cover(album_dir, meta, vis)
    render_thumbnail(album_dir, meta, vis)

    if not skip_audio:
        encode_archival_audio(album_dir, manifest, meta, cover_path, chap_path)

    if not skip_video:
        render_youtube_mp4(album_dir, manifest, meta, vis, chap_path)
    else:
        if vis["video_layout"] in ("right_tracklist_spectrum", "left_tracklist_spectrum"):
            _render_side_tracklist_assets(album_dir, meta, vis, side="right" if vis["video_layout"].startswith("right") else "left")
        else:
            _render_chapter_slides(album_dir, meta, vis, minimal=(vis["video_layout"] == "minimal_cinema"))

    write_youtube_release_md(album_dir, manifest, meta, vis)
    print(f"\nDONE! Standard release package ready at: {album_dir}")
    return meta


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Build Kaikukone standard album archival & YouTube release package (SPEC-107).")
    ap.add_argument("album_dir", type=Path, help="Path to album folder containing album_manifest.json")
    ap.add_argument("--validate-only", action="store_true", help="Validate manifest & print layout plan without rendering")
    ap.add_argument("--skip-audio", action="store_true", help="Reuse existing mastered tracks & WAV; rebuild visuals/MP4/release.md")
    ap.add_argument("--skip-video", action="store_true", help="Build audio, covers, and slide/ASS assets without encoding 1080p MP4")
    ap.add_argument("--force-bounce", action="store_true", help="Force re-bouncing every track from its Super Studio project")
    args = ap.parse_args(argv)
    build_album_release(
        args.album_dir,
        validate_only=args.validate_only,
        skip_audio=args.skip_audio,
        skip_video=args.skip_video,
        force_bounce=args.force_bounce,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
