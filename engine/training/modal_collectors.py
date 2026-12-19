#!/usr/bin/env python3
"""Standalone Modal.com dataset collectors for Super Studio (`engine/training/`).

Cleanly extracted from `~/daw` v1 so anyone can populate (or refresh) the persistent Modal Volume
`daw-instrument-vol` with high-bandwidth Finnish speech, 48 kHz studio singing, and solo instrument stems:

  modal run engine/training/modal_collectors.py --dataset finnish_hq
  modal run engine/training/modal_collectors.py --dataset gtsinger_guitarset
  modal run engine/training/modal_collectors.py --dataset urmp
  modal run engine/training/modal_collectors.py --dataset slakh2100
  modal run engine/training/modal_collectors.py --dataset checkpoints
  modal run engine/training/modal_collectors.py --dataset all

All datasets are publicly accessible (`gated=False` on HuggingFace Hub / Zenodo / Dryad).
"""
from __future__ import annotations

import csv
import io
import json
import math
import os
import random
import re
import shutil
import subprocess
import tarfile
import time
import urllib.parse
import urllib.request
import zipfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import modal

APP_NAME = "super-studio-collectors"
VOLUME_NAME = "daw-instrument-vol"
VOL_MOUNT = "/vol"
ACESTEP_ROOT = "/opt/ACE-Step-1.5"

DRYAD_DOI_API = "https://datadryad.org/api/v2/datasets/doi%3A10.5061%2Fdryad.ng3r749"
SLAKH_HF_URL = "https://huggingface.co/datasets/projectlosangeles/Slakh2100/resolve/main/slakh2100_flac_redux.tar.gz"

app = modal.App(APP_NAME)
vol = modal.Volume.from_name(VOLUME_NAME, create_if_missing=True)

collector_image = (
    modal.Image.debian_slim(python_version="3.12")
    .apt_install("git", "ffmpeg", "libsndfile1", "curl", "pigz")
    .pip_install(
        "numpy>=1.26,<2.3",
        "soundfile",
        "scipy",
        "huggingface_hub>=0.27.0",
        "pyarrow",
        "pyyaml",
        "tqdm",
    )
    .env({"PYTHONPATH": "/app", "HF_HOME": f"{VOL_MOUNT}/hf_cache"})
    .add_local_dir("engine", remote_path="/app/engine")
)

acestep_ckpt_image = (
    collector_image.pip_install("torch==2.6.0", "loguru", "einops", "transformers>=4.51.0,<5.0.0")
    .run_commands(
        f"git clone --depth 1 https://github.com/ace-step/ACE-Step-1.5.git {ACESTEP_ROOT}",
        f"pip install --no-deps -e {ACESTEP_ROOT}",
    )
    .env({"PYTHONPATH": f"/app:{ACESTEP_ROOT}", "HF_HOME": f"{VOL_MOUNT}/hf_cache"})
)


def _resolve_dryad_urmp_download_url() -> str:
    """Resolve the direct download URL for URMP `Dataset.tar.gz` via Dryad's public v2 REST API."""
    req = urllib.request.Request(DRYAD_DOI_API, headers={"Accept": "application/json", "User-Agent": "super-studio/0.1"})
    with urllib.request.urlopen(req, timeout=30) as resp:
        ds = json.loads(resp.read().decode("utf-8"))
    ver_href = ds["_links"]["stash:version"]["href"]
    ver_url = ver_href if ver_href.startswith("http") else f"https://datadryad.org{ver_href}"
    req2 = urllib.request.Request(f"{ver_url}/files", headers={"Accept": "application/json", "User-Agent": "super-studio/0.1"})
    with urllib.request.urlopen(req2, timeout=30) as resp2:
        files_data = json.loads(resp2.read().decode("utf-8"))
    for fobj in files_data.get("_embedded", {}).get("stash:files", []):
        if fobj.get("path", "").lower().endswith(".tar.gz"):
            dl_href = fobj["_links"]["stash:download"]["href"]
            return dl_href if dl_href.startswith("http") else f"https://datadryad.org{dl_href}"
    raise RuntimeError("Could not locate Dataset.tar.gz in Dryad API response")


def _extract_urmp_audio_and_notes_from_stream(url: str, dst_dir: Path) -> int:
    """Stream-download URMP tar.gz and extract ONLY solo WAVs, Notes_*.txt, and MIDI (skipping ~10GB .mp4 videos)."""
    dst_dir.mkdir(parents=True, exist_ok=True)
    req = urllib.request.Request(url, headers={"User-Agent": "super-studio/0.1"})
    extracted = 0
    with urllib.request.urlopen(req, timeout=1800) as resp:
        with tarfile.open(fileobj=resp, mode="r|gz") as tf:
            for member in tf:
                if not member.isfile():
                    continue
                base = os.path.basename(member.name)
                keep = (
                    (base.startswith("AuSep_") and base.lower().endswith(".wav"))
                    or (base.startswith("Notes_") and base.lower().endswith(".txt"))
                    or base.lower().endswith((".mid", ".midi"))
                )
                if not keep:
                    continue
                parts = [p for p in Path(member.name).parts if p not in ("", ".", "..")]
                rel = Path(*parts[-2:]) if len(parts) >= 2 else Path(base)
                out_path = dst_dir / rel
                out_path.parent.mkdir(parents=True, exist_ok=True)
                src_f = tf.extractfile(member)
                if src_f is not None:
                    with out_path.open("wb") as out_f:
                        shutil.copyfileobj(src_f, out_f)
                    extracted += 1
                    if extracted % 25 == 0:
                        print(f"[URMP] Extracted {extracted} audio/note files...", flush=True)
    return extracted


@app.function(image=acestep_ckpt_image, volumes={VOL_MOUNT: vol}, cpu=4, memory=8192, timeout=3600)
def collect_acestep_checkpoints(models: tuple[str, ...] = ("acestep-v15-xl-base", "acestep-v15-turbo")) -> dict[str, Any]:
    """Download ACE-Step 1.5 main components (Oobleck VAE + Qwen3 text encoder) + requested DiT submodels."""
    from acestep.model_downloader import download_main_model, download_submodel

    ckpt_dir = Path(VOL_MOUNT) / "checkpoints"
    ckpt_dir.mkdir(parents=True, exist_ok=True)

    ok_main, msg_main = download_main_model(ckpt_dir)
    if not ok_main:
        raise RuntimeError(f"Main model download failed: {msg_main}")
    results: dict[str, str] = {"main": str(msg_main)}

    for name in models:
        ok, msg = download_submodel(name, ckpt_dir)
        if not ok:
            raise RuntimeError(f"{name} download failed: {msg}")
        results[name] = str(msg)
    vol.commit()
    return {"checkpoints": str(ckpt_dir), "downloaded": results}


@app.function(image=collector_image, volumes={VOL_MOUNT: vol}, cpu=4, memory=8192, timeout=3600)
def collect_urmp(urmp_url: str = "") -> dict[str, Any]:
    """Download URMP solo orchestral stems + exact Notes_*.txt annotations (skipping .mp4 videos)."""
    urmp_dir = Path(VOL_MOUNT) / "urmp"
    existing_wavs = list(urmp_dir.rglob("AuSep_*.wav")) if urmp_dir.exists() else []
    if len(existing_wavs) >= 20:
        print(f"[collect_urmp] Already present ({len(existing_wavs)} AuSep WAVs), skipping.", flush=True)
        return {"urmp_dir": str(urmp_dir), "urmp_files": len(existing_wavs), "skipped": True}

    if urmp_url.strip():
        extracted = _extract_urmp_audio_and_notes_from_stream(urmp_url.strip(), urmp_dir)
    else:
        from huggingface_hub import snapshot_download

        urmp_dir.mkdir(parents=True, exist_ok=True)
        snapshot_download(
            repo_id="Eredis02/URMP",
            repo_type="dataset",
            local_dir=str(urmp_dir),
            allow_patterns=["**/AuSep_*.wav", "**/Notes_*.txt", "**/F0s_*.txt", "**/*.mid"],
        )
        extracted = len(list(urmp_dir.rglob("AuSep_*.wav")))

    vol.commit()
    return {"urmp_dir": str(urmp_dir), "urmp_files": extracted}


@app.function(image=collector_image, volumes={VOL_MOUNT: vol}, cpu=4, memory=16384, timeout=3600)
def collect_gtsinger_and_guitarset(max_wavs_per_singer: int = 160, skip_guitarset: bool = False) -> dict[str, Any]:
    """Download 48 kHz GTSinger (EN/DE/IT/ES studio singing + MIDI JSONs) and GuitarSet (Zenodo)."""
    gts_dir = Path(VOL_MOUNT) / "gtsinger"
    gts_dir.mkdir(parents=True, exist_ok=True)
    existing_gts = [p for p in gts_dir.rglob("*.wav") if p.with_suffix(".json").is_file()]

    if len(existing_gts) >= 800:
        print(f"[collect_gtsinger] Already present ({len(existing_gts)} paired WAV+JSONs), skipping.", flush=True)
    else:
        base_resolve = "https://huggingface.co/datasets/GTSinger/GTSinger/resolve/main/"
        selected_items: list[dict[str, Any]] = []

        for lang in ("English", "German", "Italian", "Spanish"):
            meta_url = f"{base_resolve}processed/{lang}/metadata.json"
            req = urllib.request.Request(meta_url, headers={"User-Agent": "super-studio/0.1"})
            with urllib.request.urlopen(req, timeout=120) as resp:
                entries = json.loads(resp.read().decode("utf-8"))

            by_singer_song: dict[str, dict[str, list[dict[str, Any]]]] = {}
            for item in entries:
                wav_fn = str(item.get("wav_fn", ""))
                if not wav_fn.endswith(".wav"):
                    continue
                if not any(g in wav_fn for g in ("Control_Group", "Vibrato_Group", "Breathy_Group")):
                    continue
                ph_durs = item.get("ph_durs") or []
                ep_pitches = item.get("ep_pitches") or []
                if len(ph_durs) != len(ep_pitches) or not ph_durs:
                    continue
                tot_dur = sum(float(x) for x in ph_durs)
                if tot_dur < 3.5 or tot_dur > 22.0:
                    continue
                words = [str(w).strip() for w in (item.get("txt") or []) if str(w).strip() not in {"", "<SP>", "<AP>"}]
                if len(words) < 3:
                    continue
                singer = str(item.get("singer") or "unknown")
                parts = wav_fn.split("/")
                song = parts[3] if len(parts) >= 5 else parts[-2]
                by_singer_song.setdefault(singer, {}).setdefault(song, []).append(item)

            rng = random.Random(42)
            for singer, songs_map in sorted(by_singer_song.items()):
                song_queues = {
                    song: sorted(items, key=lambda it: (0 if "Control_Group" in it["wav_fn"] else 1, it["wav_fn"]))
                    for song, items in sorted(songs_map.items())
                }
                song_names = list(song_queues.keys())
                rng.shuffle(song_names)
                picked: list[dict[str, Any]] = []
                while len(picked) < max_wavs_per_singer and song_names:
                    next_songs = []
                    for sname in song_names:
                        q = song_queues[sname]
                        if q and len(picked) < max_wavs_per_singer:
                            picked.append(q.pop(0))
                        if q:
                            next_songs.append(sname)
                    song_names = next_songs
                selected_items.extend(picked)

        def _write_meta_json_from_item(item: dict[str, Any], json_dst: Path) -> None:
            ph_durs = item.get("ph_durs") or []
            ep_pitches = item.get("ep_pitches") or []
            merged_pitches: list[int] = []
            merged_starts: list[float] = []
            merged_ends: list[float] = []
            t = 0.0
            for dur_raw, p_raw in zip(ph_durs, ep_pitches):
                dur = float(dur_raw)
                p = int(round(float(p_raw)))
                if p > 0:
                    if merged_pitches and merged_pitches[-1] == p and abs(merged_ends[-1] - t) < 1e-3:
                        merged_ends[-1] = round(t + dur, 4)
                    else:
                        merged_pitches.append(p)
                        merged_starts.append(round(t, 4))
                        merged_ends.append(round(t + dur, 4))
                t += dur
            words = [str(w).strip() for w in (item.get("txt") or []) if str(w).strip() not in {"", "<SP>", "<AP>"}]
            meta_fields = {
                "singing_method": str(item.get("singing_method", "pop")),
                "pace": str(item.get("pace", "moderate")),
                "range": str(item.get("range", "medium")),
                "emotion": str(item.get("emotion", "neutral")),
            }
            out_list = []
            for w_idx, w in enumerate(words):
                rec: dict[str, Any] = {"word": w, **meta_fields}
                if w_idx == 0:
                    rec.update({"note": merged_pitches, "note_start": merged_starts, "note_end": merged_ends})
                else:
                    rec.update({"note": [], "note_start": [], "note_end": []})
                out_list.append(rec)
            json_dst.parent.mkdir(parents=True, exist_ok=True)
            json_dst.write_text(json.dumps(out_list, ensure_ascii=False), encoding="utf-8")

        def _dl_one(item: dict[str, Any]) -> bool:
            wav_fn = str(item["wav_fn"])
            wav_dst = gts_dir / wav_fn
            json_dst = wav_dst.with_suffix(".json")
            if wav_dst.is_file() and wav_dst.stat().st_size > 10000 and json_dst.is_file():
                return True
            wav_dst.parent.mkdir(parents=True, exist_ok=True)
            url = base_resolve + urllib.parse.quote(wav_fn)
            for attempt in range(4):
                try:
                    req = urllib.request.Request(url, headers={"User-Agent": "super-studio/0.1"})
                    tmp_p = wav_dst.with_suffix(".wav.tmp")
                    with urllib.request.urlopen(req, timeout=60) as resp, tmp_p.open("wb") as fh:
                        shutil.copyfileobj(resp, fh, length=262144)
                    tmp_p.replace(wav_dst)
                    _write_meta_json_from_item(item, json_dst)
                    return True
                except Exception:
                    if attempt == 3:
                        return False
                    time.sleep(2.0 * (attempt + 1))
            return False

        with ThreadPoolExecutor(max_workers=6) as pool:
            for idx, _ok in enumerate(pool.map(_dl_one, selected_items), 1):
                if idx % 400 == 0:
                    vol.commit()
        existing_gts = [p for p in gts_dir.rglob("*.wav") if p.with_suffix(".json").is_file()]
    vol.commit()

    gset_dir = Path(VOL_MOUNT) / "guitarset"
    gset_dir.mkdir(parents=True, exist_ok=True)
    existing_gset = list(gset_dir.rglob("*.jams"))
    gset_wavs = list(gset_dir.rglob("*.wav"))
    if not skip_guitarset and not (len(existing_gset) >= 100 and len(gset_wavs) >= 100):
        for fname, url, dst in (
            ("annotation.zip", "https://zenodo.org/records/3371780/files/annotation.zip?download=1", gset_dir / "annotation"),
            ("audio_mono-mic.zip", "https://zenodo.org/records/3371780/files/audio_mono-mic.zip?download=1", gset_dir / "audio_mono-mic"),
        ):
            dst.mkdir(parents=True, exist_ok=True)
            zpath = gset_dir / fname
            req = urllib.request.Request(url, headers={"User-Agent": "super-studio/0.1"})
            with urllib.request.urlopen(req, timeout=1200) as resp, zpath.open("wb") as out_f:
                shutil.copyfileobj(resp, out_f, length=1024 * 1024)
            with zipfile.ZipFile(zpath, "r") as zf:
                zf.extractall(dst)
            zpath.unlink(missing_ok=True)
        existing_gset = list(gset_dir.rglob("*.jams"))
        gset_wavs = list(gset_dir.rglob("*.wav"))

    vol.commit()
    return {"gtsinger_wavs": len(existing_gts), "guitarset_wavs": len(gset_wavs), "guitarset_jams": len(existing_gset)}


@app.function(image=collector_image, volumes={VOL_MOUNT: vol}, cpu=8, memory=8192, timeout=3600)
def collect_slakh2100(max_tracks: int = 240, slakh_url: str = SLAKH_HF_URL) -> dict[str, Any]:
    """Stream-download a curated, drum-free subset of Slakh2100-redux via curl | pigz onto Modal Volume."""
    from engine.training.dataset import classify_slakh_program, discover_slakh_stems, parse_slakh_metadata_yaml

    slakh_dir = Path(VOL_MOUNT) / "slakh2100"
    slakh_dir.mkdir(parents=True, exist_ok=True)
    existing_stems = discover_slakh_stems(slakh_dir)
    existing_tracks = {s.piece_id for s in existing_stems}
    if len(existing_tracks) >= int(max_tracks * 0.85):
        return {"tracks": len(existing_tracks), "melodic_stems": len(existing_stems), "skipped": True}

    for child in list(slakh_dir.iterdir()):
        if child.is_dir():
            shutil.rmtree(child, ignore_errors=True)
    vol.commit()

    whitelist_tracks = {f"Track{i:05d}" for i in range(1, int(round(max_tracks * 1.25)) + 1)}
    touched_tracks: set[Path] = set()

    curl_proc = subprocess.Popen(
        ["curl", "-sSL", "--retry", "5", "--retry-delay", "3", slakh_url],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    pigz_proc = subprocess.Popen(["pigz", "-dc"], stdin=curl_proc.stdout, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    assert curl_proc.stdout is not None and pigz_proc.stdout is not None
    curl_proc.stdout.close()

    try:
        with tarfile.open(fileobj=pigz_proc.stdout, mode="r|") as tf:
            for member in tf:
                if not member.isfile():
                    continue
                parts = [p for p in Path(member.name).parts if p not in ("", ".", "..")]
                if any(p.lower() == "omitted" for p in parts):
                    continue
                track_idx = next((i for i, p in enumerate(parts) if p.startswith("Track")), -1)
                if track_idx < 0 or track_idx + 1 >= len(parts):
                    continue
                track_name = parts[track_idx]
                if track_name not in whitelist_tracks:
                    continue
                rel_in_track = parts[track_idx + 1 :]
                base = rel_in_track[-1]
                if base in ("mix.flac", "all_src.mid") or base.startswith("."):
                    continue
                keep = (
                    (len(rel_in_track) == 1 and base == "metadata.yaml")
                    or (len(rel_in_track) == 2 and rel_in_track[0] == "stems" and base.endswith(".flac"))
                    or (len(rel_in_track) == 2 and rel_in_track[0] == "MIDI" and base.endswith(".mid"))
                )
                if not keep:
                    continue
                split_folder = (
                    parts[track_idx - 1]
                    if track_idx >= 1 and parts[track_idx - 1] in ("train", "validation", "test")
                    else "train"
                )
                track_dir = slakh_dir / split_folder / track_name
                out_path = track_dir.joinpath(*rel_in_track)
                out_path.parent.mkdir(parents=True, exist_ok=True)
                src_f = tf.extractfile(member)
                if src_f is not None:
                    with out_path.open("wb") as out_f:
                        shutil.copyfileobj(src_f, out_f, length=262144)
                    touched_tracks.add(track_dir)
    finally:
        pigz_proc.wait()
        curl_proc.wait()

    kept_tracks = 0
    for td in sorted(touched_tracks):
        meta_p = td / "metadata.yaml"
        if not meta_p.is_file():
            shutil.rmtree(td, ignore_errors=True)
            continue
        stems_meta = parse_slakh_metadata_yaml(meta_p)
        keep_ids = {
            sid
            for sid, attrs in stems_meta.items()
            if attrs.get("is_drum") is not True
            and attrs.get("audio_rendered") is not False
            and attrs.get("midi_saved") is not False
            and classify_slakh_program(
                int(attrs["program_num"]) if isinstance(attrs.get("program_num"), (int, float)) else None,
                inst_class=str(attrs.get("inst_class") or ""),
                midi_program_name=str(attrs.get("midi_program_name") or ""),
                is_drum=bool(attrs.get("is_drum", False)),
            )
            is not None
        }
        kept = 0
        stems_sub, midi_sub = td / "stems", td / "MIDI"
        if stems_sub.is_dir():
            for flac_p in list(stems_sub.glob("*.flac")):
                if flac_p.stem not in keep_ids or not (midi_sub / f"{flac_p.stem}.mid").is_file():
                    flac_p.unlink(missing_ok=True)
                else:
                    kept += 1
        if midi_sub.is_dir():
            for mid_p in list(midi_sub.glob("*.mid")):
                if mid_p.stem not in keep_ids or not (stems_sub / f"{mid_p.stem}.flac").is_file():
                    mid_p.unlink(missing_ok=True)
        if kept == 0:
            shutil.rmtree(td, ignore_errors=True)
        else:
            kept_tracks += 1

    vol.commit()
    stems = discover_slakh_stems(slakh_dir)
    return {"tracks": kept_tracks, "melodic_stems": len(stems)}


@app.function(image=collector_image, volumes={VOL_MOUNT: vol}, cpu=4, memory=16384, timeout=5400)
def collect_finnish_vocal_hq(
    max_cv: int = 3000,
    max_eurospeech: int = 3600,
    max_css10: int = 1800,
    force_refresh: bool = False,
) -> dict[str, Any]:
    """Download & quality-filter high-bandwidth (22-48 kHz) multi-speaker Finnish speech (0% 16 kHz FLEURS!).

    All 3 sources are open (`gated=False`) on HuggingFace Hub:
      1. `fsicoli/common_voice_22_0` (`fi`, native 32-48 kHz MP3, CC0)
      2. `disco-eth/EuroSpeech-24kHz` (`finland/`, 24 kHz multi-speaker)
      3. `davidguzmanr/CSS10-Multilingual-LJSpeech` (`Finnish/`, 22.05 kHz studio audiobook)
    """
    import numpy as np
    import pyarrow.parquet as pq
    import soundfile as sf
    from huggingface_hub import HfApi, hf_hub_download

    from engine.guide_synth import extract_f0_rms

    fi_root = Path(VOL_MOUNT) / "finnish_vocal_hq"
    manifest_p = fi_root / "manifest.jsonl"
    if manifest_p.is_file() and not force_refresh:
        n_lines = sum(1 for ln in manifest_p.read_text(encoding="utf-8").splitlines() if ln.strip())
        if n_lines >= 4000:
            print(f"[collect_finnish_vocal_hq] Already prepared ({n_lines} items), skipping.", flush=True)
            return {"finnish_root": str(fi_root), "items": n_lines, "skipped": True}

    fi_root.mkdir(parents=True, exist_ok=True)
    api = HfApi()

    def _clean_text(raw: Any) -> str:
        txt = re.sub(r"\s+", " ", str(raw or "")).strip()
        if len(txt) < 12 or len(txt.split()) < 3 or len(txt) > 260:
            return ""
        if re.search(r"[0-9]|http|www\.|\[|\]|\{|\}|@|#", txt, re.IGNORECASE):
            return ""
        if len(re.findall(r"[a-zA-ZäöåÄÖÅ]", txt)) < 10:
            return ""
        return txt

    def _decode_audio(raw_bytes: bytes) -> tuple[np.ndarray, int] | None:
        if not raw_bytes:
            return None
        try:
            arr, sr = sf.read(io.BytesIO(raw_bytes), dtype="float32", always_2d=False)
            return (arr.mean(axis=1) if arr.ndim == 2 else arr).astype(np.float32), int(sr)
        except Exception:
            pass
        try:
            proc = subprocess.run(
                ["ffmpeg", "-hide_banner", "-loglevel", "error", "-i", "pipe:0", "-ac", "1", "-f", "wav", "pipe:1"],
                input=raw_bytes,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                check=True,
            )
            arr, sr = sf.read(io.BytesIO(proc.stdout), dtype="float32", always_2d=False)
            return (arr.mean(axis=1) if arr.ndim == 2 else arr).astype(np.float32), int(sr)
        except Exception:
            return None

    def _inspect_quality(arr: np.ndarray, sr: int, min_hi_band_db: float = -46.0) -> dict[str, Any] | None:
        if sr < 22050 or len(arr) < int(2.8 * sr):
            return None
        dur = float(len(arr)) / float(sr)
        if dur < 2.8 or dur > 16.5:
            return None
        rms = float(np.sqrt(np.mean(arr.astype(np.float64) ** 2)))
        if rms < 0.008 or float(np.mean(np.abs(arr) >= 0.995)) > 0.015:
            return None

        frame_n = max(512, int(0.04 * sr))
        hop_n = frame_n // 2
        n_frames = max(1, (len(arr) - frame_n) // hop_n)
        if n_frames < 8:
            return None
        f_rms = np.array(
            [float(np.sqrt(np.mean(arr[i * hop_n : i * hop_n + frame_n] ** 2))) for i in range(n_frames)],
            dtype=np.float32,
        )
        active_idx = np.where(f_rms >= 0.08 * (float(np.max(f_rms)) + 1e-9))[0]
        voiced_ratio = float(len(active_idx)) / float(n_frames)
        if voiced_ratio < 0.30 or len(active_idx) < 6:
            return None

        # High-frequency sibilant energy check (4.5..10.5 kHz in 85th-percentile active frames)
        sel = active_idx[np.linspace(0, len(active_idx) - 1, min(32, len(active_idx)), dtype=int)]
        win = np.hanning(frame_n).astype(np.float32)
        freqs = np.fft.rfftfreq(frame_n, d=1.0 / float(sr))
        hi_mask = (freqs >= 4500.0) & (freqs <= min(10500.0, 0.48 * sr))
        hi_ratios: list[float] = []
        rolloffs: list[float] = []
        for idx in sel:
            seg = arr[idx * hop_n : idx * hop_n + frame_n] * win
            pwr = np.abs(np.fft.rfft(seg)) ** 2
            tot = float(np.sum(pwr))
            if tot <= 1e-12:
                continue
            hi_ratios.append(float(np.sum(pwr[hi_mask])) / tot)
            r_idx = int(np.searchsorted(np.cumsum(pwr) / tot, 0.95))
            rolloffs.append(float(freqs[min(r_idx, len(freqs) - 1)]))
        if not hi_ratios:
            return None
        hi_band_db = 10.0 * math.log10(max(1e-10, float(np.percentile(hi_ratios, 85))))
        if hi_band_db < min_hi_band_db:
            return None

        f0, _ = extract_f0_rms(arr, sr, hop_sec=0.03, fmin=65.0, fmax=420.0)
        v_f0 = f0[f0 > 65.0]
        med_f0 = float(np.median(v_f0)) if len(v_f0) >= 5 else 0.0
        gender_f0 = "male" if (65.0 < med_f0 < 165.0) else ("female" if med_f0 >= 175.0 else "unknown")
        return {
            "duration_sec": round(dur, 3),
            "sample_rate": int(sr),
            "hi_band_db": round(hi_band_db, 2),
            "rolloff95_hz": round(float(np.percentile(rolloffs, 90)), 1),
            "gender_f0": gender_f0,
        }

    records: list[dict[str, Any]] = []
    source_stats: dict[str, int] = {}
    seen_texts: set[str] = set()

    # 1. Common Voice 22.0 Finnish (32-48 kHz CC0)
    cv_dir = fi_root / "common_voice"
    cv_dir.mkdir(parents=True, exist_ok=True)
    cv_added = 0
    cv_spk_counts: dict[str, int] = {}
    for split in ("train", "dev", "test", "other"):
        if cv_added >= max_cv:
            break
        try:
            tsv_local = hf_hub_download("fsicoli/common_voice_22_0", f"transcript/fi/{split}.tsv", repo_type="dataset")
            tar_local = hf_hub_download("fsicoli/common_voice_22_0", f"audio/fi/{split}/fi_{split}_0.tar", repo_type="dataset")
        except Exception:
            continue
        meta_by_name: dict[str, dict[str, str]] = {}
        with open(tsv_local, "r", encoding="utf-8", errors="ignore") as fh:
            for row in csv.DictReader(fh, delimiter="\t"):
                p_name = Path(str(row.get("path") or "")).name
                if p_name and int(row.get("down_votes") or 0) == 0:
                    meta_by_name[p_name] = row
        with tarfile.open(tar_local, "r:*") as tf:
            for member in tf:
                if cv_added >= max_cv or not member.isfile():
                    continue
                row = meta_by_name.get(Path(member.name).name)
                if row is None:
                    continue
                txt = _clean_text(row.get("sentence"))
                if not txt or txt.lower() in seen_texts:
                    continue
                cid = str(row.get("client_id") or "")[:16]
                spk_id = f"cv_{cid}" if cid else f"cv_{split}_{cv_added // 20}"
                if cv_spk_counts.get(spk_id, 0) >= 35:
                    continue
                fobj = tf.extractfile(member)
                if fobj is None:
                    continue
                decoded = _decode_audio(fobj.read())
                if decoded is None:
                    continue
                arr, sr = decoded
                if sr < 24000:
                    continue
                q = _inspect_quality(arr, sr, min_hi_band_db=-44.0)
                if q is None:
                    continue
                raw_gen = str(row.get("gender") or "").strip().lower()
                gender = "female" if "female" in raw_gen else ("male" if "male" in raw_gen else q["gender_f0"])
                out_wav = cv_dir / f"cv_{split}_{cv_added:05d}.wav"
                if not out_wav.is_file():
                    pk = float(np.max(np.abs(arr))) + 1e-9
                    if pk > 0.95:
                        arr = arr * (0.95 / pk)
                    sf.write(out_wav, arr, sr, subtype="PCM_16")
                records.append(
                    {
                        "id": f"cv_{split}_{cv_added:05d}",
                        "wav_path": str(out_wav.resolve()),
                        "text": txt,
                        "duration_sec": q["duration_sec"],
                        "sample_rate": q["sample_rate"],
                        "hi_band_db": q["hi_band_db"],
                        "rolloff95_hz": q["rolloff95_hz"],
                        "speaker_id": spk_id,
                        "gender": gender,
                        "source": "common_voice",
                    }
                )
                seen_texts.add(txt.lower())
                cv_spk_counts[spk_id] = cv_spk_counts.get(spk_id, 0) + 1
                cv_added += 1
    source_stats["common_voice"] = cv_added

    def _ingest_parquet_repo(
        *,
        repo_id: str,
        source_name: str,
        out_subdir: str,
        file_predicate: Any,
        max_items: int,
        max_per_speaker: int,
        min_sr: int,
        min_hi_band_db: float,
        default_speaker: str = "",
        default_gender: str = "",
        max_shards: int = 24,
    ) -> int:
        if max_items <= 0:
            return 0
        out_dir = fi_root / out_subdir
        out_dir.mkdir(parents=True, exist_ok=True)
        parquets = sorted(f for f in api.list_repo_files(repo_id, repo_type="dataset") if f.endswith(".parquet") and file_predicate(f))
        added = 0
        spk_counts: dict[str, int] = {}
        for shard_i, pq_rel in enumerate(parquets[:max_shards]):
            if added >= max_items:
                break
            table = pq.read_table(hf_hub_download(repo_id, pq_rel, repo_type="dataset"))
            cols_set = set(table.column_names)
            txt_col = next((c for c in ("normalized_text", "human_transcript", "transcript", "transcription", "text", "sentence", "asr_transcript") if c in cols_set), None)
            aud_col = next((c for c in ("audio", "mp3", "wav", "flac") if c in cols_set), None)
            spk_col = next((c for c in ("speaker_id", "speaker", "client_id", "voice_id", "spk_id", "video_id") if c in cols_set), None)
            gen_col = next((c for c in ("gender", "sex") if c in cols_set), None)
            if not txt_col or not aud_col:
                continue
            txts = table[txt_col].to_pylist()
            auds = table[aud_col].to_pylist()
            spks = table[spk_col].to_pylist() if spk_col else [None] * table.num_rows
            gens = table[gen_col].to_pylist() if gen_col else [None] * table.num_rows
            for r_i in range(table.num_rows):
                if added >= max_items:
                    break
                txt = _clean_text(txts[r_i])
                if not txt or txt.lower() in seen_texts:
                    continue
                raw_spk = str(spks[r_i] or "").strip() if spks[r_i] is not None else ""
                spk_id = f"{source_name}_{raw_spk}" if raw_spk else (default_speaker or f"{source_name}_spk_{shard_i}_{r_i // 20}")
                if max_per_speaker > 0 and spk_counts.get(spk_id, 0) >= max_per_speaker:
                    continue
                aud_obj = auds[r_i]
                raw_bytes = aud_obj.get("bytes") if isinstance(aud_obj, dict) else (aud_obj if isinstance(aud_obj, (bytes, bytearray)) else None)
                if not raw_bytes:
                    continue
                decoded = _decode_audio(bytes(raw_bytes))
                if decoded is None:
                    continue
                arr, sr = decoded
                if sr < min_sr:
                    continue
                q = _inspect_quality(arr, sr, min_hi_band_db=min_hi_band_db)
                if q is None:
                    continue
                raw_gen = str(gens[r_i] or default_gender or "").strip().lower()
                gender = "female" if ("female" in raw_gen or raw_gen in ("f", "woman")) else ("male" if ("male" in raw_gen or raw_gen in ("m", "man")) else q["gender_f0"])
                out_wav = out_dir / f"{source_name}_s{shard_i:03d}_{r_i:06d}.wav"
                if not out_wav.is_file():
                    pk = float(np.max(np.abs(arr))) + 1e-9
                    if pk > 0.95:
                        arr = arr * (0.95 / pk)
                    sf.write(out_wav, arr, sr, subtype="PCM_16")
                records.append(
                    {
                        "id": f"{source_name}_s{shard_i:03d}_{r_i:06d}",
                        "wav_path": str(out_wav.resolve()),
                        "text": txt,
                        "duration_sec": q["duration_sec"],
                        "sample_rate": q["sample_rate"],
                        "hi_band_db": q["hi_band_db"],
                        "rolloff95_hz": q["rolloff95_hz"],
                        "speaker_id": spk_id,
                        "gender": gender,
                        "source": source_name,
                    }
                )
                seen_texts.add(txt.lower())
                spk_counts[spk_id] = spk_counts.get(spk_id, 0) + 1
                added += 1
        source_stats[source_name] = added
        return added

    # 2. EuroSpeech-24kHz Finnish
    _ingest_parquet_repo(
        repo_id="disco-eth/EuroSpeech-24kHz",
        source_name="eurospeech",
        out_subdir="eurospeech",
        file_predicate=lambda f: f.startswith("finland/train-"),
        max_items=max_eurospeech,
        max_per_speaker=25,
        min_sr=22050,
        min_hi_band_db=-45.0,
        max_shards=20,
    )
    # 3. CSS10 Finnish (22.05 kHz studio audiobook)
    _ingest_parquet_repo(
        repo_id="davidguzmanr/CSS10-Multilingual-LJSpeech",
        source_name="css10",
        out_subdir="css10",
        file_predicate=lambda f: f.startswith("Finnish/train-"),
        max_items=max_css10,
        max_per_speaker=0,
        min_sr=22050,
        min_hi_band_db=-52.0,
        default_speaker="css10_fi_main",
        default_gender="male",
        max_shards=7,
    )

    if not records:
        raise RuntimeError("Failed to collect any high-bandwidth Finnish audio!")
    with manifest_p.open("w", encoding="utf-8") as fh:
        for rec in records:
            fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
    vol.commit()
    return {"finnish_root": str(fi_root), "items": len(records), "sources": source_stats}


@app.local_entrypoint()
def main(dataset: str = "finnish_hq", force_refresh: bool = False) -> None:
    """Collect datasets onto persistent Modal Volume `daw-instrument-vol`."""
    if dataset in ("finnish_hq", "all"):
        print(json.dumps(collect_finnish_vocal_hq.remote(force_refresh=force_refresh), indent=2))
    if dataset in ("gtsinger_guitarset", "all"):
        print(json.dumps(collect_gtsinger_and_guitarset.remote(), indent=2))
    if dataset in ("urmp", "all"):
        print(json.dumps(collect_urmp.remote(), indent=2))
    if dataset in ("slakh2100", "all"):
        print(json.dumps(collect_slakh2100.remote(), indent=2))
    if dataset in ("checkpoints", "all"):
        print(json.dumps(collect_acestep_checkpoints.remote(), indent=2))
