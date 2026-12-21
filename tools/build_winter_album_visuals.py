#!/usr/bin/env python3
"""Composite cover art, YouTube thumbnail, 1080p background, and .ass tracklist overlay
for 'Kaikukone — Ihminen, Kone ja Talvi (2026)'."""
from __future__ import annotations

import json
import shutil
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageFont

OUT_DIR = Path("/home/henri/super-studio/albums/ihminen_kone_ja_talvi")
RAW_COVER_SRC = Path("/home/henri/.gemini/antigravity-cli/brain/390083ab-1419-4b48-bcb7-337835bc4f2a/cover_art_raw_1797788769374.jpg")
RAW_YT_SRC = Path("/home/henri/.gemini/antigravity-cli/brain/390083ab-1419-4b48-bcb7-337835bc4f2a/youtube_art_raw_1797788801952.jpg")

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
    shadow_color: tuple[int, int, int, int] = (5, 9, 18, 210),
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
    sep = " " * spaces
    return sep.join(list(text))


def build_cover(raw_cover: Image.Image) -> Image.Image:
    """2000x2000 museum-grade Nordic winter album cover."""
    W, H = 2000, 2000
    img = raw_cover.convert("RGBA").resize((W, H), Image.Resampling.LANCZOS)

    # Subtle top & bottom twilight vignette so lettering sits effortlessly without hiding the painting
    grad = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    gd = ImageDraw.Draw(grad)
    for y in range(420):
        a = int(175 * ((1.0 - y / 420.0) ** 1.6))
        gd.line([(0, y), (W, y)], fill=(8, 12, 22, a))
    for y in range(H - 260, H):
        t = (y - (H - 260)) / 260.0
        a = int(165 * (t ** 1.6))
        gd.line([(0, y), (W, y)], fill=(8, 11, 19, a))
    img.alpha_composite(grad)

    # Top editorial header
    _draw_shadow_text(
        img,
        (W / 2, 108),
        _tracked_text("KAIKUKONE", 2),
        _font(FONT_LATO_SEMI, 44),
        (238, 206, 150, 245),
        anchor="ma",
        shadow_offset=(0, 3),
        shadow_blur=10,
    )
    _draw_shadow_text(
        img,
        (W / 2, 174),
        "Ihminen, Kone ja Talvi",
        _font(FONT_SERIF_BOLD, 104),
        (248, 244, 236, 255),
        anchor="ma",
        shadow_offset=(0, 5),
        shadow_blur=14,
    )

    # Subtle golden hairline accent & bottom year
    dd = ImageDraw.Draw(img)
    dd.line([(W / 2 - 140, 312), (W / 2 + 140, 312)], fill=(238, 206, 150, 140), width=2)

    _draw_shadow_text(
        img,
        (W / 2, H - 86),
        "2 0 2 6",
        _font(FONT_LATO_LIGHT, 34),
        (228, 222, 210, 215),
        anchor="ma",
        shadow_offset=(0, 2),
        shadow_blur=6,
    )
    return img.convert("RGB")


def build_youtube_bg(raw_yt: Image.Image, meta: dict) -> Image.Image:
    """1920x1080 YouTube backdrop with frosted dark-indigo glass card on the right third."""
    W, H = 1920, 1080
    img = raw_yt.convert("RGBA").resize((W, H), Image.Resampling.LANCZOS)

    # Frosted glass panel on right side (leaves cabin desk, monitor, mug, guitar, spiderweb & fox 100% clear!)
    px0, py0, px1, py1 = 1045, 68, 1858, 1012
    # Blurred crop underneath for authentic frosted glass depth
    crop = img.crop((px0, py0, px1, py1)).filter(ImageFilter.GaussianBlur(14))
    tint = Image.new("RGBA", crop.size, (10, 16, 28, 188))
    crop.alpha_composite(tint)

    mask = Image.new("L", crop.size, 0)
    ImageDraw.Draw(mask).rounded_rectangle([0, 0, crop.size[0] - 1, crop.size[1] - 1], radius=24, fill=255)
    img.paste(crop, (px0, py0), mask)

    # Crisp glass border + subtle inner highlight
    overlay = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    od = ImageDraw.Draw(overlay)
    od.rounded_rectangle([px0, py0, px1, py1], radius=24, outline=(185, 224, 226, 82), width=2)
    od.rounded_rectangle([px0 + 2, py0 + 2, px1 - 2, py1 - 2], radius=22, outline=(255, 240, 210, 26), width=1)

    # Header divider
    od.line([(px0 + 44, 262), (px1 - 44, 262)], fill=(236, 202, 144, 95), width=2)

    # Spectrum frame box at bottom of panel (matches ffmpeg overlay coords x=1092, y=792, w=720, h=136)
    sx0, sy0, sx1, sy1 = 1090, 790, 1814, 930
    od.rounded_rectangle([sx0, sy0, sx1, sy1], radius=14, fill=(6, 11, 20, 130), outline=(145, 215, 212, 65), width=1)
    img.alpha_composite(overlay)

    # Panel Header Typography
    _draw_shadow_text(
        img,
        (px0 + 46, 102),
        _tracked_text("KAIKUKONE", 2),
        _font(FONT_LATO_SEMI, 23),
        (238, 204, 146, 245),
        shadow_offset=(0, 2),
        shadow_blur=5,
    )
    _draw_shadow_text(
        img,
        (px0 + 46, 140),
        "Ihminen, Kone ja Talvi",
        _font(FONT_SERIF_BOLD, 50),
        (249, 245, 237, 255),
        shadow_offset=(0, 3),
        shadow_blur=8,
    )
    subtitle = f"Koko albumi  ·  {len(meta['tracks'])} raitaa  ·  {meta['duration_mmss']}  ·  {meta['year']}"
    _draw_shadow_text(
        img,
        (px0 + 46, 212),
        subtitle,
        _font(FONT_LATO_REG, 22),
        (178, 206, 222, 235),
        shadow_offset=(0, 1),
        shadow_blur=4,
    )

    # Footer inside panel
    _draw_shadow_text(
        img,
        ((px0 + px1) / 2, 956),
        "Super Studio · Super-Instrument 2.0  (Suomi SVS v2 + Akustinen kamariyhtye)",
        _font(FONT_LATO_LIGHT, 18),
        (175, 196, 210, 205),
        anchor="ma",
        shadow_offset=(0, 1),
        shadow_blur=3,
    )
    return img.convert("RGB")


def build_youtube_thumbnail(raw_yt: Image.Image) -> Image.Image:
    """1280x720 high-impact YouTube thumbnail legible even on small phone screens."""
    W, H = 1280, 720
    img = raw_yt.convert("RGBA").resize((W, H), Image.Resampling.LANCZOS)

    # Rich horizontal gradient scrim over right half so big serif title pops effortlessly
    scrim = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    sd = ImageDraw.Draw(scrim)
    for x in range(440, W):
        t = (x - 440) / float(W - 440)
        a = int(218 * (t ** 1.25))
        sd.line([(x, 0), (x, H)], fill=(8, 13, 24, a))
    img.alpha_composite(scrim)

    rx = 1212
    # Artist pill/tag
    _draw_shadow_text(
        img,
        (rx, 108),
        _tracked_text("KAIKUKONE", 2),
        _font(FONT_LATO_BOLD, 34),
        (244, 206, 138, 255),
        anchor="ra",
        shadow_offset=(0, 3),
        shadow_blur=8,
    )

    # Bold stacked Nordic serif title
    title_font = _font(FONT_SERIF_BOLD, 98)
    _draw_shadow_text(img, (rx, 168), "Ihminen,", title_font, (252, 248, 240, 255), anchor="ra", shadow_offset=(0, 5), shadow_blur=14)
    _draw_shadow_text(img, (rx, 278), "Kone ja", title_font, (252, 248, 240, 255), anchor="ra", shadow_offset=(0, 5), shadow_blur=14)
    _draw_shadow_text(img, (rx, 388), "Talvi", title_font, (172, 236, 232, 255), anchor="ra", shadow_offset=(0, 5), shadow_blur=14)

    # Frosted badge bottom right: KOKO ALBUMI · 2026
    bx0, by0, bx1, by1 = 835, 558, 1212, 628
    badge = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    bd = ImageDraw.Draw(badge)
    bd.rounded_rectangle([bx0, by0, bx1, by1], radius=14, fill=(14, 26, 42, 210), outline=(244, 206, 138, 185), width=2)
    img.alpha_composite(badge)
    _draw_shadow_text(
        img,
        ((bx0 + bx1) / 2, (by0 + by1) / 2 + 1),
        "KOKO ALBUMI  ·  2026",
        _font(FONT_LATO_BOLD, 26),
        (248, 244, 234, 255),
        anchor="mm",
        shadow_offset=(0, 1),
        shadow_blur=4,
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
    """Generate 1920x1080 ASS subtitle tracklist highlighting the currently playing track."""
    tracks = meta["tracks"]
    total_sec = float(meta["duration_sec"])

    header = """[Script Info]
ScriptType: v4.00+
PlayResX: 1920
PlayResY: 1080
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: TrackDim,Lato,26,&H00D8CFC2,&H00FFFFFF,&H00081018,&H00000000,0,0,0,0,100,100,0.4,0,1,0.8,0,7,0,0,0,1
Style: TrackAct,Lato,28,&H008AD9FF,&H00FFFFFF,&H00120B04,&H00000000,1,0,0,0,100,100,0.6,0,1,1.4,0,7,0,0,0,1
Style: TimeDim,DejaVu Sans Mono,20,&H00B5A898,&H00FFFFFF,&H00081018,&H00000000,0,0,0,0,100,100,0,0,1,0.6,0,9,0,0,0,1
Style: TimeAct,DejaVu Sans Mono,21,&H00E8E68C,&H00FFFFFF,&H00120B04,&H00000000,1,0,0,0,100,100,0,0,1,1.0,0,9,0,0,0,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    lines: list[str] = [header.rstrip("\n")]
    x_title = 1090
    x_time = 1812
    y_start = 304
    y_step = 56

    for active_idx, cur in enumerate(tracks):
        t0 = float(cur["start_sec"])
        t1 = float(tracks[active_idx + 1]["start_sec"]) if active_idx + 1 < len(tracks) else total_sec
        s0, s1 = fmt_ass_time(t0), fmt_ass_time(t1)
        for row_idx, tr in enumerate(tracks):
            y = y_start + row_idx * y_step
            is_act = row_idx == active_idx
            st_t = "TrackAct" if is_act else "TrackDim"
            st_m = "TimeAct" if is_act else "TimeDim"
            prefix = "▶ " if is_act else "   "
            title_txt = f"{prefix}{tr['num']:02d}.  {tr['title']}"
            time_txt = f"{tr['start_mmss']}  ({tr['dur_mmss']})"
            lines.append(f"Dialogue: 1,{s0},{s1},{st_t},,0,0,0,,{{\\pos({x_title},{y})}}{title_txt}")
            lines.append(f"Dialogue: 1,{s0},{s1},{st_m},,0,0,0,,{{\\pos({x_time},{y + 4})}}{time_txt}")

    return "\n".join(lines) + "\n"


def main() -> int:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    meta = json.loads((OUT_DIR / "tracklist_meta.json").read_text(encoding="utf-8"))

    raw_cover = Image.open(RAW_COVER_SRC if RAW_COVER_SRC.is_file() else OUT_DIR / "cover_art_raw.png")
    raw_yt = Image.open(RAW_YT_SRC if RAW_YT_SRC.is_file() else OUT_DIR / "youtube_art_raw.png")

    # Preserve clean text-free master paintings too
    raw_cover.save(OUT_DIR / "cover_art_raw.png")
    raw_yt.save(OUT_DIR / "youtube_art_raw.png")

    cover = build_cover(raw_cover)
    cover.save(OUT_DIR / "cover.png", optimize=True)

    yt_bg = build_youtube_bg(raw_yt, meta)
    yt_bg.save(OUT_DIR / "youtube_bg.png", optimize=True)

    yt_thumb = build_youtube_thumbnail(raw_yt)
    yt_thumb.save(OUT_DIR / "youtube_thumbnail.png", optimize=True)

    ass_text = build_ass_overlay(meta)
    (OUT_DIR / "tracklist_overlay.ass").write_text(ass_text, encoding="utf-8")

    print("Saved cover.png, youtube_bg.png, youtube_thumbnail.png, tracklist_overlay.ass into:", OUT_DIR)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
