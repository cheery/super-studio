#!/usr/bin/env python3
"""Composite cover art (`cover.png`), YouTube thumbnail (`youtube_thumbnail.png`),
1080p video backdrop (`youtube_bg.png`), and `.ass` tracklist overlay for
'Kaikukone — Murtunut sekunti (2026)'."""
from __future__ import annotations

import json
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageFont

OUT_DIR = Path("/home/henri/super-studio/albums/murtunut_sekunti")
RAW_COVER_PATH = OUT_DIR / "cover_art_raw.png"
RAW_YT_PATH = OUT_DIR / "youtube_art_raw.png"

FONT_SERIF_BOLD = "/usr/share/fonts/truetype/noto/NotoSerif-Bold.ttf"
FONT_LATO_BOLD = "/usr/share/fonts/truetype/lato/Lato-Bold.ttf"
FONT_LATO_SEMI = "/usr/share/fonts/truetype/lato/Lato-Semibold.ttf"
FONT_LATO_REG = "/usr/share/fonts/truetype/lato/Lato-Regular.ttf"
FONT_LATO_LIGHT = "/usr/share/fonts/truetype/lato/Lato-Light.ttf"


def _font(path: str, size: int) -> ImageFont.FreeTypeFont:
    return ImageFont.truetype(path, size)


def _draw_shadow_text(
    base: Image.Image,
    xy: tuple[float, float],
    text: str,
    font: ImageFont.FreeTypeFont,
    fill: tuple[int, int, int, int],
    *,
    anchor: str = "la",
    shadow_color: tuple[int, int, int, int] = (5, 9, 18, 225),
    shadow_offset: tuple[int, int] = (0, 3),
    shadow_blur: int = 8,
) -> None:
    layer = Image.new("RGBA", base.size, (0, 0, 0, 0))
    sd = ImageDraw.Draw(layer)
    sd.text((xy[0] + shadow_offset[0], xy[1] + shadow_offset[1]), text, font=font, fill=shadow_color, anchor=anchor)
    if shadow_blur > 0:
        layer = layer.filter(ImageFilter.GaussianBlur(shadow_blur))
    base.alpha_composite(layer)
    td = ImageDraw.Draw(base)
    td.text(xy, text, font=font, fill=fill, anchor=anchor)


def _tracked_text(text: str, spaces: int = 1) -> str:
    return (" " * spaces).join(list(text))


def build_cover(raw_cover: Image.Image) -> Image.Image:
    """2000x2000 square album cover matching Kaikukone's editorial house style."""
    W, H = 2000, 2000
    img = raw_cover.convert("RGBA").resize((W, H), Image.Resampling.LANCZOS)

    # Subtle top & bottom twilight vignette for crisp typography contrast
    grad = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    gd = ImageDraw.Draw(grad)
    for y in range(440):
        a = int(190 * ((1.0 - y / 440.0) ** 1.55))
        gd.line([(0, y), (W, y)], fill=(7, 11, 20, a))
    for y in range(H - 280, H):
        t = (y - (H - 280)) / 280.0
        a = int(180 * (t ** 1.55))
        gd.line([(0, y), (W, y)], fill=(7, 11, 20, a))
    img.alpha_composite(grad)

    _draw_shadow_text(
        img,
        (W / 2, 74),
        _tracked_text("KAIKUKONE", 2),
        _font(FONT_LATO_SEMI, 40),
        (146, 224, 240, 248),
        anchor="ma",
        shadow_offset=(0, 3),
        shadow_blur=10,
    )
    _draw_shadow_text(
        img,
        (W / 2, 134),
        "Murtunut Sekunti",
        _font(FONT_SERIF_BOLD, 116),
        (250, 246, 238, 255),
        anchor="ma",
        shadow_offset=(0, 5),
        shadow_blur=14,
    )

    dd = ImageDraw.Draw(img)
    dd.line([(W / 2 - 220, 286), (W / 2 + 220, 286)], fill=(244, 194, 114, 185), width=3)

    _draw_shadow_text(
        img,
        (W / 2, H - 84),
        _tracked_text("SUPER STUDIO", 1) + "   ·   2 0 2 6",
        _font(FONT_LATO_LIGHT, 30),
        (228, 224, 214, 225),
        anchor="ma",
        shadow_offset=(0, 2),
        shadow_blur=6,
    )
    return img.convert("RGB")


def build_youtube_thumbnail(raw_yt: Image.Image, meta: dict) -> Image.Image:
    """1280x720 high-impact YouTube thumbnail (left-aligned editorial title, right-of-center clocktower)."""
    W, H = 1280, 720
    img = raw_yt.convert("RGBA").resize((W, H), Image.Resampling.LANCZOS)

    # Rich horizontal gradient scrim on left half so bold serif title pops even on small mobile screens
    scrim = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    sd = ImageDraw.Draw(scrim)
    for x in range(0, 760):
        t = 1.0 - (x / 760.0)
        a = int(224 * (t ** 1.28))
        sd.line([(x, 0), (x, H)], fill=(7, 11, 20, a))
    img.alpha_composite(scrim)

    lx = 62
    _draw_shadow_text(
        img,
        (lx, 102),
        _tracked_text("KAIKUKONE", 1),
        _font(FONT_LATO_SEMI, 32),
        (146, 224, 240, 250),
        anchor="la",
        shadow_offset=(0, 2),
        shadow_blur=8,
    )

    title_font = _font(FONT_SERIF_BOLD, 104)
    _draw_shadow_text(img, (lx, 166), "Murtunut", title_font, (252, 248, 240, 255), anchor="la", shadow_offset=(0, 5), shadow_blur=14)
    _draw_shadow_text(img, (lx, 282), "Sekunti", title_font, (248, 194, 104, 255), anchor="la", shadow_offset=(0, 5), shadow_blur=14)

    _draw_shadow_text(
        img,
        (lx + 4, 424),
        "7/8 · 11/8 · 13/8 · 15/16 · 6/8 Hemiola",
        _font(FONT_LATO_REG, 24),
        (210, 224, 236, 238),
        anchor="la",
        shadow_offset=(0, 2),
        shadow_blur=6,
    )

    bx0, by0, bx1, by1 = lx, 502, lx + 422, 574
    badge = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    bd = ImageDraw.Draw(badge)
    bd.rounded_rectangle([bx0, by0, bx1, by1], radius=16, fill=(10, 18, 30, 215), outline=(244, 194, 114, 205), width=2)
    img.alpha_composite(badge)
    dur = str(meta.get("duration_mmss") or "17:54")
    _draw_shadow_text(
        img,
        ((bx0 + bx1) / 2, (by0 + by1) / 2 + 1),
        f"K O K O   A L B U M I   ·   {dur}",
        _font(FONT_LATO_BOLD, 22),
        (248, 244, 236, 255),
        anchor="mm",
        shadow_offset=(0, 1),
        shadow_blur=4,
    )
    return img.convert("RGB")


def build_youtube_bg(raw_yt: Image.Image, meta: dict) -> Image.Image:
    """1920x1080 YouTube full-album backdrop with frosted glass left tracklist & spectrum card."""
    W, H = 1920, 1080
    img = raw_yt.convert("RGBA").resize((W, H), Image.Resampling.LANCZOS)

    # Frosted dark-obsidian glass panel on left third (leaving midnight clocktower 100% unobstructed on right!)
    px0, py0, px1, py1 = 56, 54, 756, 1026
    crop = img.crop((px0, py0, px1, py1)).filter(ImageFilter.GaussianBlur(14))
    tint = Image.new("RGBA", crop.size, (8, 13, 24, 204))
    crop.alpha_composite(tint)

    mask = Image.new("L", crop.size, 0)
    ImageDraw.Draw(mask).rounded_rectangle([0, 0, crop.size[0] - 1, crop.size[1] - 1], radius=24, fill=255)
    img.paste(crop, (px0, py0), mask)

    overlay = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    od = ImageDraw.Draw(overlay)
    od.rounded_rectangle([px0, py0, px1, py1], radius=24, outline=(146, 224, 240, 105), width=2)
    od.rounded_rectangle([px0 + 2, py0 + 2, px1 - 2, py1 - 2], radius=22, outline=(244, 194, 114, 34), width=1)
    od.line([(px0 + 40, 248), (px1 - 40, 248)], fill=(244, 194, 114, 135), width=2)

    # Spectrum frame box at bottom of panel (matches ffmpeg overlay coords x=98, y=804, w=616, h=140)
    sx0, sy0, sx1, sy1 = px0 + 40, 802, px1 - 40, 946
    od.rounded_rectangle([sx0, sy0, sx1, sy1], radius=14, fill=(6, 10, 18, 145), outline=(244, 194, 114, 88), width=1)
    img.alpha_composite(overlay)

    _draw_shadow_text(
        img,
        (px0 + 42, 90),
        _tracked_text("KAIKUKONE", 2),
        _font(FONT_LATO_SEMI, 22),
        (146, 224, 240, 248),
        shadow_offset=(0, 2),
        shadow_blur=5,
    )
    _draw_shadow_text(
        img,
        (px0 + 42, 126),
        "Murtunut Sekunti",
        _font(FONT_SERIF_BOLD, 56),
        (250, 246, 238, 255),
        shadow_offset=(0, 3),
        shadow_blur=8,
    )
    n_tracks = len(meta.get("tracks") or ())
    dur = str(meta.get("duration_mmss") or "17:54")
    _draw_shadow_text(
        img,
        (px0 + 42, 200),
        f"Koko albumi  ·  {n_tracks} raitaa  ·  {dur}  ·  2026",
        _font(FONT_LATO_REG, 22),
        (184, 210, 228, 238),
        shadow_offset=(0, 1),
        shadow_blur=4,
    )

    _draw_shadow_text(
        img,
        ((px0 + px1) / 2, 974),
        "Super Studio · Gestate WASM · Stem Synth v2 · Suomi SVS v3",
        _font(FONT_LATO_LIGHT, 17),
        (178, 198, 214, 215),
        anchor="ma",
        shadow_offset=(0, 1),
        shadow_blur=3,
    )
    return img.convert("RGB")


def fmt_ass_time(sec: float) -> str:
    cs_total = int(round(sec * 100.0))
    h = cs_total // 360000
    rem = cs_total % 360000
    m = rem // 6000
    rem %= 6000
    s = rem // 100
    cs = rem % 100
    return f"{h}:{m:02d}:{s:02d}.{cs:02d}"


def build_ass_overlay(meta: dict) -> str:
    """1920x1080 ASS tracklist overlay highlighting the active track in real time."""
    tracks = meta["tracks"]
    total_sec = float(meta["duration_sec"])
    header = """[Script Info]
ScriptType: v4.00+
PlayResX: 1920
PlayResY: 1080
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: TrackDim,Lato,23,&H00D4DCE6,&H00FFFFFF,&H00081018,&H00000000,0,0,0,0,100,100,0.3,0,1,0.8,0,7,0,0,0,1
Style: TrackActive,Lato,24,&H0068C2F8,&H00FFFFFF,&H00081018,&H00000000,1,0,0,0,100,100,0.4,0,1,1.1,0,7,0,0,0,1
Style: TimeDim,Lato,21,&H009AA8B8,&H00FFFFFF,&H00081018,&H00000000,0,0,0,0,100,100,0.3,0,1,0.8,0,9,0,0,0,1
Style: TimeActive,Lato,22,&H00F0E092,&H00FFFFFF,&H00081018,&H00000000,1,0,0,0,100,100,0.4,0,1,1.0,0,9,0,0,0,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    lines = [header.rstrip()]
    x_left = 98
    x_right = 714
    y0 = 274
    step = 50
    for idx, t in enumerate(tracks):
        t_start = float(t["start_sec"])
        t_end = float(tracks[idx + 1]["start_sec"]) if idx + 1 < len(tracks) else total_sec
        st = fmt_ass_time(t_start)
        en = fmt_ass_time(t_end)
        for j, tr in enumerate(tracks):
            y = y0 + j * step
            active = j == idx
            prefix = "▸ " if active else f"{tr['num']:02d}. "
            lbl = f"{prefix}{tr['title']}  ({tr['meter']})"
            s_lbl = "TrackActive" if active else "TrackDim"
            s_tm = "TimeActive" if active else "TimeDim"
            lines.append(f"Dialogue: 0,{st},{en},{s_lbl},,0,0,0,,{{\\pos({x_left},{y})}}{lbl}")
            lines.append(f"Dialogue: 0,{st},{en},{s_tm},,0,0,0,,{{\\pos({x_right},{y})}}{tr['start_mmss']}")
    return "\n".join(lines) + "\n"


def main() -> int:
    meta = json.loads((OUT_DIR / "album_manifest.json").read_text(encoding="utf-8"))
    if not RAW_COVER_PATH.is_file() or not RAW_YT_PATH.is_file():
        raise FileNotFoundError(f"Expected raw art at {RAW_COVER_PATH} and {RAW_YT_PATH}")

    raw_cover = Image.open(RAW_COVER_PATH)
    raw_yt = Image.open(RAW_YT_PATH)

    cover_path = OUT_DIR / "cover.png"
    thumb_path = OUT_DIR / "youtube_thumbnail.png"
    bg_path = OUT_DIR / "youtube_bg.png"
    ass_path = OUT_DIR / "tracklist.ass"

    build_cover(raw_cover).save(cover_path, format="PNG", optimize=True)
    build_youtube_thumbnail(raw_yt, meta).save(thumb_path, format="PNG", optimize=True)
    build_youtube_bg(raw_yt, meta).save(bg_path, format="PNG", optimize=True)
    ass_path.write_text(build_ass_overlay(meta), encoding="utf-8")

    print(f"✓ {cover_path} ({cover_path.stat().st_size / 1e6:.2f} MB)")
    print(f"✓ {thumb_path} ({thumb_path.stat().st_size / 1e6:.2f} MB)")
    print(f"✓ {bg_path} ({bg_path.stat().st_size / 1e6:.2f} MB)")
    print(f"✓ {ass_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
