#!/usr/bin/env python3
"""Master and assemble the complete 10-track album 'Murtunut sekunti (2026)' (48 kHz 24-bit stereo)."""
from __future__ import annotations

import json
import math
import re
import subprocess
import wave
from pathlib import Path

import numpy as np

SR = 48000
PROJ_ROOT = Path.home() / "super-studio-projects"
OUT_DIR = Path.home() / "super-studio" / "albums" / "murtunut_sekunti"

# (num, title, slug, rel_wav, meter, bpm_str, target_lufs, gap_after_sec, story)
TRACKS: list[tuple[int, str, str, str, str, str, float, float, str]] = [
    (
        1,
        "Hurja takaa-ajo",
        "01_Hurja_takaa-ajo",
        "hurja_takaa_ajo/hurja_takaa_ajo_preview.wav",
        "7/8",
        "134",
        -13.4,
        2.0,
        "Viimeinen ehjä sekunti viedään holvista — hälytys laukeaa ja kaupunki alkaa kompuroida 7/8:ssa.",
    ),
    (
        2,
        "Hiljainen vyöhyke",
        "02_Hiljainen_vyohyke",
        "hiljainen_vyohyke/hiljainen_vyohyke_preview.wav",
        "5/4",
        "134",
        -14.0,
        2.0,
        "Kuriiri piileskelee pimeässä aikavarjossa, jossa partiot kulkevat raskaassa 3+2-sykkeessä.",
    ),
    (
        3,
        "Katujen raivo",
        "03_Katujen_raivo",
        "katujen_raivo/katujen_raivo_preview.wav",
        "9/8",
        "164",
        -13.2,
        2.0,
        "Piilopaikka paljastuu — villi pakomatka torien ja kattojen yli.",
    ),
    (
        4,
        "Kiertävä kortteli",
        "04_Kiertava_kortteli",
        "kiertava_kortteli/kiertava_kortteli_preview.wav",
        "11/8",
        "138",
        -13.4,
        2.0,
        "Kadut kääntyvät itsensä ympäri: labyrintti, jossa jokainen kulma on kolme askelta pidempi kuin äsken.",
    ),
    (
        5,
        "Rataskoneisto",
        "05_Rataskoneisto",
        "rataskoneisto/rataskoneisto_master.wav",
        "5-7-11-13",
        "146",
        -13.4,
        2.0,
        "Kaupungin alla pyörivät jättiläismäiset epätahdissa käyvät kellorattaat.",
    ),
    (
        6,
        "Aikavartijat",
        "06_Aikavartijat",
        "aikavartijat/aikavartijat_master.wav",
        "13/8",
        "134",
        -13.3,
        2.2,
        "Raskaat rautaiset ajanvartijat marssivat vastaan — alasimet ja sotatorvet jyrisevät.",
    ),
    (
        7,
        "Revennyt hetki",
        "07_Revennyt_hetki",
        "revennyt_hetki/revennyt_hetki_master.wav",
        "5/7/9-Tupletit",
        "136",
        -13.4,
        2.0,
        "Todellisuus alkaa pätkiä: sama sekunti räjähtää viideksi, seitsemäksi ja yhdeksäksi sirpaleeksi.",
    ),
    (
        8,
        "Viisarien terät",
        "08_Viisarien_terat",
        "viisarien_terat/viisarien_terat_master.wav",
        "7/8",
        "144",
        -13.2,
        2.0,
        "Kaksintaistelu vastustajan kanssa kapealla sillalla — Erhu vs. Sooloviulu ja laserveitsi.",
    ),
    (
        9,
        "Puuttuva kuudestoistaosa",
        "09_Puuttuva_kuudestoistaosa",
        "puuttuva_kuudestoistaosa/puuttuva_kuudestoistaosa_master.wav",
        "15/16",
        "126→156→108",
        -13.3,
        2.6,
        "Kello kiihdyttää kohti nollaa — yksi kuudestoistaosa puuttuu joka tahdista, kaikki kaatuu eteenpäin!",
    ),
    (
        10,
        "Keskiyön torni",
        "10_Keskiyon_torni",
        "keskiyon_torni/keskiyon_torni_master.wav",
        "6/8 vs 4/4",
        "124→142→120→112",
        -13.4,
        0.0,
        "Lopputaistelu kellotornin huipulla, keskiyön 12 lyöntiä ja viimeisen sekunnin paluu D-duuriin.",
    ),
]


def read_wav_f32(path: Path) -> tuple[np.ndarray, int]:
    """Read 16/24/32-bit PCM WAV into `(N, 2)` float32 in `[-1, 1]` using stdlib `wave`."""
    with wave.open(str(path), "rb") as wf:
        sr = wf.getframerate()
        ch = wf.getnchannels()
        sw = wf.getsampwidth()
        raw = wf.readframes(wf.getnframes())
    if sw == 2:
        data = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
    elif sw == 3:
        b = np.frombuffer(raw, dtype=np.uint8).reshape(-1, 3)
        v = b[:, 0].astype(np.int32) | (b[:, 1].astype(np.int32) << 8) | (b[:, 2].astype(np.int32) << 16)
        v = np.where(v >= 0x800000, v - 0x1000000, v)
        data = v.astype(np.float32) / 8388608.0
    elif sw == 4:
        data = np.frombuffer(raw, dtype=np.int32).astype(np.float32) / 2147483648.0
    else:
        raise ValueError(f"Unsupported sample width {sw} in {path}")
    arr = data.reshape(-1, ch)
    if ch == 1:
        arr = np.repeat(arr, 2, axis=1)
    elif ch > 2:
        arr = arr[:, :2]
    return np.ascontiguousarray(arr, dtype=np.float32), sr


def write_wav_pcm24(path: Path, audio: np.ndarray, sr: int = SR) -> None:
    """Write `(N, 2)` float32 stereo audio to 24-bit little-endian PCM WAV."""
    clipped = np.clip(audio, -1.0, 1.0 - 1.0 / 8388608.0)
    ints = np.round(clipped * 8388607.0).astype(np.int32)
    flat = ints.reshape(-1)
    b0 = (flat & 0xFF).astype(np.uint8)
    b1 = ((flat >> 8) & 0xFF).astype(np.uint8)
    b2 = ((flat >> 16) & 0xFF).astype(np.uint8)
    packed = np.empty((flat.size, 3), dtype=np.uint8)
    packed[:, 0] = b0
    packed[:, 1] = b1
    packed[:, 2] = b2
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(2)
        wf.setsampwidth(3)
        wf.setframerate(sr)
        wf.writeframes(packed.tobytes())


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
    """C-infinity transparent soft-knee peak limiter at `ceiling_db`."""
    ceil = 10.0 ** (ceiling_db / 20.0)
    knee = ceil * 0.88
    mag = np.abs(audio)
    over = np.maximum(0.0, mag - knee)
    headroom = ceil - knee
    limited = np.where(mag > knee, knee + headroom * np.tanh(over / max(1e-6, headroom)), mag)
    return (np.sign(audio) * limited).astype(np.float32)


def trim_silence_edges(audio: np.ndarray, sr: int, max_lead_s: float = 0.20, max_tail_s: float = 1.4) -> np.ndarray:
    peak_env = np.max(np.abs(audio), axis=1)
    active = np.where(peak_env > 3e-4)[0]
    if len(active) == 0:
        return audio
    s0 = max(0, int(active[0]) - int(max_lead_s * sr))
    s1 = min(len(audio), int(active[-1]) + int(max_tail_s * sr))
    out = audio[s0:s1].copy()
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
    return f"{m:02d}:{rem // 75:02d}:{rem % 75:02d}"


def main() -> int:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    wav_dir = OUT_DIR / "wav"
    mp3_dir = OUT_DIR / "mp3"
    wav_dir.mkdir(parents=True, exist_ok=True)
    mp3_dir.mkdir(parents=True, exist_ok=True)

    segments: list[np.ndarray] = []
    meta_tracks: list[dict] = []
    cursor_sec = 0.0

    print("=== Mastering 'Murtunut sekunti' (10 Tracks, 48 kHz 24-bit Stereo) ===")
    for num, title, slug, rel_wav, meter, bpm_str, target_lufs, gap_s, story in TRACKS:
        src = PROJ_ROOT / rel_wav
        if not src.is_file():
            raise FileNotFoundError(f"Missing track {num:02d} source WAV: {src}")
        audio, sr = read_wav_f32(src)
        if sr != SR:
            raise ValueError(f"Expected {SR} Hz, got {sr} Hz for {src}")
        audio = trim_silence_edges(audio, SR)

        tmp_wav = wav_dir / f".{slug}_tmp.wav"
        write_wav_pcm24(tmp_wav, audio, SR)
        cur_lufs = measure_lufs(tmp_wav)
        tmp_wav.unlink()

        gain_db = max(-8.0, min(6.0, target_lufs - cur_lufs))
        mastered = soft_limit(audio * float(10.0 ** (gain_db / 20.0)), ceiling_db=-1.0)
        indiv_wav = wav_dir / f"{slug}.wav"
        write_wav_pcm24(indiv_wav, mastered, SR)
        final_lufs = measure_lufs(indiv_wav)
        peak_db = 20.0 * math.log10(max(1e-9, float(np.max(np.abs(mastered)))))
        rms_db = 20.0 * math.log10(max(1e-9, float(np.sqrt(np.mean(mastered.astype(np.float64) ** 2)))))
        dur_sec = len(mastered) / float(SR)

        indiv_mp3 = mp3_dir / f"{slug}.mp3"
        subprocess.run(
            [
                "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
                "-i", str(indiv_wav),
                "-metadata", "artist=Henri & Super Studio",
                "-metadata", "album=Murtunut sekunti",
                "-metadata", f"title={title}",
                "-metadata", f"track={num}/10",
                "-metadata", "date=2026",
                "-metadata", "genre=Progressive Action Soundtrack",
                "-c:a", "libmp3lame", "-b:a", "320k",
                str(indiv_mp3),
            ],
            check=True,
        )

        print(
            f"  {num:02d}. {title:<26s}  @{fmt_mmss(cursor_sec)}  dur={fmt_mmss(dur_sec)}"
            f"  {cur_lufs:5.1f} -> {final_lufs:5.1f} LUFS (gain {gain_db:+.2f} dB, peak {peak_db:.2f} dBFS, rms {rms_db:.1f} dB)"
        )

        meta_tracks.append({
            "num": num,
            "title": title,
            "slug": slug,
            "meter": meter,
            "bpm": bpm_str,
            "story": story,
            "start_sec": round(cursor_sec, 4),
            "duration_sec": round(dur_sec, 4),
            "gap_after_sec": gap_s,
            "start_mmss": fmt_mmss(cursor_sec),
            "dur_mmss": fmt_mmss(dur_sec),
            "lufs": round(final_lufs, 2),
            "rms_db": round(rms_db, 2),
            "peak_db": round(peak_db, 2),
            "wav_rel": f"wav/{slug}.wav",
            "mp3_rel": f"mp3/{slug}.mp3",
        })

        segments.append(mastered)
        cursor_sec += dur_sec
        if gap_s > 0.0:
            segments.append(np.zeros((int(round(gap_s * SR)), 2), dtype=np.float32))
            cursor_sec += gap_s

    full_audio = np.concatenate(segments, axis=0)
    full_dur = len(full_audio) / float(SR)

    full_wav = OUT_DIR / "Murtunut_sekunti_FULL.wav"
    full_flac = OUT_DIR / "Murtunut_sekunti_FULL.flac"
    full_mp3 = OUT_DIR / "Murtunut_sekunti_FULL.mp3"
    cue_path = OUT_DIR / "Murtunut_sekunti.cue"
    m3u_wav = OUT_DIR / "Murtunut_sekunti.m3u8"
    m3u_mp3 = OUT_DIR / "Murtunut_sekunti_mp3.m3u8"
    md_path = OUT_DIR / "TRACKLIST.md"
    json_path = OUT_DIR / "album_manifest.json"

    print(f"\nWriting 24-bit 48 kHz Full Album Master WAV ({fmt_mmss(full_dur)})...")
    write_wav_pcm24(full_wav, full_audio, SR)
    album_lufs = measure_lufs(full_wav)
    album_peak = 20.0 * math.log10(max(1e-9, float(np.max(np.abs(full_audio)))))
    print(f"✓ Album Master: {fmt_mmss(full_dur)} | Integrated: {album_lufs:.1f} LUFS | Peak: {album_peak:.2f} dBFS")

    meta_flags = [
        "-metadata", "artist=Henri & Super Studio",
        "-metadata", "album=Murtunut sekunti",
        "-metadata", "title=Murtunut sekunti (Koko albumi)",
        "-metadata", "date=2026",
        "-metadata", "genre=Progressive Action Soundtrack",
    ]
    subprocess.run(
        ["ffmpeg", "-y", "-hide_banner", "-loglevel", "error", "-i", str(full_wav), *meta_flags, "-c:a", "flac", "-compression_level", "8", str(full_flac)],
        check=True,
    )
    subprocess.run(
        ["ffmpeg", "-y", "-hide_banner", "-loglevel", "error", "-i", str(full_wav), *meta_flags, "-c:a", "libmp3lame", "-b:a", "320k", str(full_mp3)],
        check=True,
    )

    cue_lines = [
        'REM GENRE "Progressive Action Soundtrack"',
        "REM DATE 2026",
        'PERFORMER "Henri & Super Studio"',
        'TITLE "Murtunut sekunti"',
        'FILE "Murtunut_sekunti_FULL.wav" WAVE',
    ]
    for t in meta_tracks:
        cue_lines.append(f'  TRACK {t["num"]:02d} AUDIO')
        cue_lines.append(f'    TITLE "{t["title"]}"')
        cue_lines.append('    PERFORMER "Henri & Super Studio"')
        cue_lines.append(f'    INDEX 01 {fmt_cue_time(t["start_sec"])}')
    cue_path.write_text("\n".join(cue_lines) + "\n", encoding="utf-8")

    m3u_wav.write_text(
        "#EXTM3U\n" + "\n".join(
            f"#EXTINF:{int(round(t['duration_sec']))},Henri & Super Studio - {t['title']}\n{t['wav_rel']}"
            for t in meta_tracks
        ) + "\n",
        encoding="utf-8",
    )
    m3u_mp3.write_text(
        "#EXTM3U\n" + "\n".join(
            f"#EXTINF:{int(round(t['duration_sec']))},Henri & Super Studio - {t['title']}\n{t['mp3_rel']}"
            for t in meta_tracks
        ) + "\n",
        encoding="utf-8",
    )

    md_lines = [
        "# Murtunut sekunti — Koko albumi (01–10)",
        "",
        f"> **Kokonaiskesto:** `{fmt_mmss(full_dur)}` (10 kappaletta, 48 kHz / 24-bit, integroitu `{album_lufs:.1f} LUFS`, True/Soft Peak `{album_peak:.2f} dBFS`, siistit taukosiirtymät)",
        "",
        "| # | Aika | Kappale | Kesto | Tahtilaji | BPM | LUFS | Kohtaus |",
        "|---:|:---:|---|:---:|:---:|---:|---:|---|",
    ]
    for t in meta_tracks:
        md_lines.append(
            f"| {t['num']:02d} | `{t['start_mmss']}` | **{t['title']}** | {t['dur_mmss']} | `{t['meter']}` | {t['bpm']} | `{t['lufs']:.1f}` | {t['story']} |"
        )
    md_path.write_text("\n".join(md_lines) + "\n", encoding="utf-8")
    json_path.write_text(
        json.dumps(
            {"album": "Murtunut sekunti", "duration_sec": round(full_dur, 4), "duration_mmss": fmt_mmss(full_dur), "integrated_lufs": round(album_lufs, 2), "peak_db": round(album_peak, 2), "tracks": meta_tracks},
            indent=2,
            ensure_ascii=False,
        ) + "\n",
        encoding="utf-8",
    )
    print(f"✓ Written to {OUT_DIR}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
