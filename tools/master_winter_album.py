#!/usr/bin/env python3
"""Master and assemble 'Kaikukone — Ihminen, Kone ja Talvi (2026)' (8 tracks, 48 kHz stereo)."""
from __future__ import annotations

import json
import math
import re
import subprocess
from pathlib import Path

import numpy as np
import soundfile as sf

OUT_DIR = Path("/home/henri/super-studio/albums/ihminen_kone_ja_talvi")
SR = 48000

ALBUM_PROJ_ROOT = Path("/home/henri/super-studio-projects/winter_album")

# (num, title, slug, source_wav, target_lufs, gap_after_sec)
TRACKS: list[tuple[int, str, str, str, float, float]] = [
    (1, "Yön Kirkas Kaiku", "01_Yon_Kirkas_Kaiku", str(ALBUM_PROJ_ROOT / "01_yon_kirkas_kaiku/bounce_svs_2_0.wav"), -14.2, 2.2),
    (2, "Hämähäkkivalssi (Pirtin Lämpö)", "02_Hamahakkivalssi_Pirtin_Lampo", str(ALBUM_PROJ_ROOT / "02_hamahakkivalssi/hamahakkivalssi.wav"), -14.0, 2.2),
    (3, "Keinotekoinen Blues", "03_Keinotekoinen_Blues", str(ALBUM_PROJ_ROOT / "03_keinotekoinen_blues/keinotekoinen_blues_electric.wav"), -14.2, 2.2),
    (4, "Ruudun Valossa", "04_Ruudun_Valossa", str(ALBUM_PROJ_ROOT / "04_ruudun_valossa/ruudun_valossa_henri.wav"), -14.8, 2.4),
    (5, "Revontulten Kammari", "05_Revontulten_Kammari", str(ALBUM_PROJ_ROOT / "05_revontulten_kammari/revontulten_kammari.wav"), -15.0, 2.4),
    (6, "Varjojen Katedraali", "06_Varjojen_Katedraali", str(ALBUM_PROJ_ROOT / "06_varjojen_katedraali/varjojen_katedraali.wav"), -13.8, 2.6),
    (7, "Sulle Mä, Kone", "07_Sulle_Ma_Kone", str(ALBUM_PROJ_ROOT / "07_sulle_ma_kone/sulle_ma_kone.wav"), -15.2, 3.0),
    (8, "Kettu Juoksi Yli Järven", "08_Kettu_Juoksi_Yli_Jarven", str(ALBUM_PROJ_ROOT / "08_kettu_juoksi/kettu_juoksi_yli_jarven.wav"), -14.2, 0.0),
]


def measure_lufs(wav_path: Path) -> float:
    proc = subprocess.run(
        ["ffmpeg", "-hide_banner", "-nostats", "-i", str(wav_path), "-af", "ebur128=framelog=quiet", "-f", "null", "-"],
        capture_output=True,
        text=True,
        check=True,
    )
    matches = re.findall(r"I:\s*(-?\d+(?:\.\d+)?)\s*LUFS", proc.stderr)
    if not matches:
        raise RuntimeError(f"Could not parse LUFS for {wav_path}")
    return float(matches[-1])


def soft_limit(audio: np.ndarray, ceiling_db: float = -1.0) -> np.ndarray:
    """Transparent soft-knee peak limiter at ceiling_db."""
    ceil = 10.0 ** (ceiling_db / 20.0)
    knee = ceil * 0.88
    mag = np.abs(audio)
    over = np.maximum(0.0, mag - knee)
    headroom = ceil - knee
    limited = np.where(mag > knee, knee + headroom * np.tanh(over / max(1e-6, headroom)), mag)
    return (np.sign(audio) * limited).astype(np.float32)


def trim_silence_edges(audio: np.ndarray, sr: int, max_lead_s: float = 0.25, max_tail_s: float = 1.6) -> np.ndarray:
    peak_env = np.max(np.abs(audio), axis=1)
    active = np.where(peak_env > 1e-4)[0]
    if len(active) == 0:
        return audio
    s0 = max(0, int(active[0]) - int(max_lead_s * sr))
    s1 = min(len(audio), int(active[-1]) + int(max_tail_s * sr))
    out = audio[s0:s1].copy()
    # Gentle 15 ms fade-in and 80 ms fade-out for zero clicks
    fi = min(int(0.015 * sr), len(out) // 4)
    fo = min(int(0.080 * sr), len(out) // 4)
    if fi > 1:
        out[:fi] *= np.linspace(0.0, 1.0, fi, dtype=np.float32)[:, None]
    if fo > 1:
        out[-fo:] *= np.linspace(1.0, 0.0, fo, dtype=np.float32)[:, None]
    return out


def fmt_mmss(sec: float) -> str:
    s = int(round(sec))
    return f"{s // 60:02d}:{s % 60:02d}"


def fmt_cue_time(sec: float) -> str:
    total_frames = int(round(sec * 75.0))
    m = total_frames // (60 * 75)
    rem = total_frames % (60 * 75)
    s = rem // 75
    f = rem % 75
    return f"{m:02d}:{s:02d}:{f:02d}"


def main() -> int:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    tracks_dir = OUT_DIR / "tracks"
    tracks_dir.mkdir(parents=True, exist_ok=True)

    segments: list[np.ndarray] = []
    meta_tracks: list[dict] = []
    cursor_sec = 0.0

    for num, title, slug, src_str, target_lufs, gap_s in TRACKS:
        src = Path(src_str)
        audio, sr = sf.read(str(src), dtype="float32", always_2d=True)
        if sr != SR:
            raise ValueError(f"Expected {SR} Hz, got {sr} Hz for {src}")
        audio = trim_silence_edges(audio, SR)

        tmp_wav = tracks_dir / f"{slug}_tmp.wav"
        sf.write(str(tmp_wav), audio, SR, subtype="PCM_24")
        cur_lufs = measure_lufs(tmp_wav)
        tmp_wav.unlink()

        gain_db = max(-6.0, min(6.0, target_lufs - cur_lufs))
        mastered = soft_limit(audio * float(10.0 ** (gain_db / 20.0)), ceiling_db=-1.0)
        peak_db = 20.0 * math.log10(max(1e-9, float(np.max(np.abs(mastered)))))
        dur_sec = len(mastered) / float(SR)

        # Save individual mastered FLAC
        indiv_flac = tracks_dir / f"{slug}.flac"
        sf.write(str(indiv_flac), mastered, SR, subtype="PCM_24")

        print(f"  {num:02d}. {title:<32s}  {fmt_mmss(cursor_sec)}  dur={fmt_mmss(dur_sec)}  {cur_lufs:5.1f} -> {target_lufs:5.1f} LUFS (gain {gain_db:+.2f} dB, peak {peak_db:.2f} dBFS)")

        meta_tracks.append({
            "num": num,
            "title": title,
            "slug": slug,
            "start_sec": round(cursor_sec, 4),
            "duration_sec": round(dur_sec, 4),
            "gap_after_sec": gap_s,
            "start_mmss": fmt_mmss(cursor_sec),
            "dur_mmss": fmt_mmss(dur_sec),
            "target_lufs": target_lufs,
            "flac_path": str(indiv_flac),
        })

        segments.append(mastered)
        cursor_sec += dur_sec
        if gap_s > 0:
            segments.append(np.zeros((int(round(gap_s * SR)), 2), dtype=np.float32))
            cursor_sec += gap_s

    full_audio = np.concatenate(segments, axis=0)
    full_dur = len(full_audio) / float(SR)
    base = "Kaikukone_-_Ihminen_Kone_ja_Talvi"
    wav_path = OUT_DIR / f"{base}.wav"
    flac_path = OUT_DIR / f"{base}.flac"
    mp3_path = OUT_DIR / f"{base}.mp3"
    m4a_path = OUT_DIR / f"{base}.m4a"
    cue_path = OUT_DIR / f"{base}.cue"

    print(f"\nWriting 24-bit 48 kHz album master WAV ({fmt_mmss(full_dur)})...")
    sf.write(str(wav_path), full_audio, SR, subtype="PCM_24")
    album_lufs = measure_lufs(wav_path)
    album_peak = 20.0 * math.log10(max(1e-9, float(np.max(np.abs(full_audio)))))
    print(f"Album Master: {fmt_mmss(full_dur)} | Integrated: {album_lufs:.1f} LUFS | Peak: {album_peak:.2f} dBFS")

    # Encode FLAC, MP3 (320k), M4A (320k AAC) with metadata tags
    meta_flags = [
        "-metadata", "artist=Kaikukone",
        "-metadata", "album=Ihminen, Kone ja Talvi",
        "-metadata", "title=Ihminen, Kone ja Talvi (Koko albumi)",
        "-metadata", "date=2026",
        "-metadata", "genre=Nordic Folk / Chamber Indie",
    ]
    subprocess.run(["ffmpeg", "-y", "-hide_banner", "-loglevel", "error", "-i", str(wav_path), *meta_flags, "-c:a", "flac", "-compression_level", "8", str(flac_path)], check=True)
    subprocess.run(["ffmpeg", "-y", "-hide_banner", "-loglevel", "error", "-i", str(wav_path), *meta_flags, "-c:a", "libmp3lame", "-b:a", "320k", str(mp3_path)], check=True)
    subprocess.run(["ffmpeg", "-y", "-hide_banner", "-loglevel", "error", "-i", str(wav_path), *meta_flags, "-c:a", "aac", "-b:a", "320k", str(m4a_path)], check=True)

    # Write CUE sheet
    cue_lines = [
        'REM GENRE "Nordic Folk / Chamber Indie"',
        'REM DATE 2026',
        'PERFORMER "Kaikukone"',
        'TITLE "Ihminen, Kone ja Talvi"',
        f'FILE "{base}.wav" WAVE',
    ]
    for t in meta_tracks:
        cue_lines.append(f'  TRACK {t["num"]:02d} AUDIO')
        cue_lines.append(f'    TITLE "{t["title"]}"')
        cue_lines.append('    PERFORMER "Kaikukone"')
        cue_lines.append(f'    INDEX 01 {fmt_cue_time(t["start_sec"])}')
    cue_path.write_text("\n".join(cue_lines) + "\n", encoding="utf-8")

    # Write tracklist.txt
    tl_lines = [
        "Kaikukone — Ihminen, Kone ja Talvi (2026)",
        f"Kesto: {fmt_mmss(full_dur)}  |  Integrated Loudness: {album_lufs:.1f} LUFS  |  Peak: {album_peak:.2f} dBFS",
        "=" * 74,
    ]
    for t in meta_tracks:
        tl_lines.append(f'{t["num"]:02d}. [{t["start_mmss"]}]  {t["title"]}  ({t["dur_mmss"]})')
    (OUT_DIR / "tracklist.txt").write_text("\n".join(tl_lines) + "\n", encoding="utf-8")

    # Save structured metadata JSON for video/overlay builder
    summary = {
        "artist": "Kaikukone",
        "album": "Ihminen, Kone ja Talvi",
        "year": 2026,
        "duration_sec": round(full_dur, 4),
        "duration_mmss": fmt_mmss(full_dur),
        "integrated_lufs": round(album_lufs, 2),
        "peak_dbfs": round(album_peak, 2),
        "base_name": base,
        "tracks": meta_tracks,
    }
    (OUT_DIR / "tracklist_meta.json").write_text(json.dumps(summary, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print("Mastered all album formats cleanly into:", OUT_DIR)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
