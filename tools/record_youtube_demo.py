#!/usr/bin/env python3
"""Standalone CLI helper to re-export or voiceover-mix Super Studio recordings (`SPEC-038`).

Examples:
  # Re-export a saved recording at 4K (3840x2160) for YouTube:
  python3 tools/record_youtube_demo.py recordings/super_studio_20261222.events.jsonl --4k

  # Mix an external narration microphone WAV over the captured Super Studio audio:
  python3 tools/record_youtube_demo.py recordings/super_studio_20261222.events.jsonl \\
      --mic /tmp/narration.wav --music-db -4 --mic-db +2 -o final_youtube.mp4
"""
from __future__ import annotations

import argparse
from pathlib import Path
import sys

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from engine.recorder import export_recording_to_mp4


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Re-export Super Studio recordings to crisp YouTube MP4 (1080p / 4K).")
    ap.add_argument("events", help="Path to `<stem>.events.jsonl` recorded by Super Studio")
    ap.add_argument("--wav", default="", help="Override studio audio WAV path (defaults to sibling `<stem>.wav`)")
    ap.add_argument("--mic", default="", help="Optional microphone voiceover WAV to mix over studio audio")
    ap.add_argument("--music-db", type=float, default=0.0, help="Studio music gain in dB when mixing with --mic")
    ap.add_argument("--mic-db", type=float, default=0.0, help="Microphone voiceover gain in dB")
    ap.add_argument("--fps", type=int, default=30, help="Output framerate (default 30)")
    ap.add_argument("--width", type=int, default=1920, help="Output width (default 1920)")
    ap.add_argument("--height", type=int, default=1080, help="Output height (default 1080)")
    ap.add_argument("--4k", dest="uhd", action="store_true", help="Shortcut for 3840x2160 YouTube 4K")
    ap.add_argument("--software", action="store_true", help="Force CPU software renderer instead of Vulkan GPU")
    ap.add_argument("-o", "--output", default="", help="Output MP4 path")
    args = ap.parse_args(argv)

    ev_p = Path(args.events).resolve()
    if not ev_p.is_file():
        print(f"Error: events file not found: {ev_p}", file=sys.stderr)
        return 1
    stem = ev_p.name.removesuffix(".events.jsonl")
    wav_p = Path(args.wav).resolve() if args.wav else (ev_p.parent / f"{stem}.wav")
    out_p = Path(args.output).resolve() if args.output else (ev_p.parent / f"{stem}_export.mp4")
    tw, th = (3840, 2160) if args.uhd else (int(args.width), int(args.height))

    def _prog(f: float) -> None:
        pct = int(round(f * 100.0))
        print(f"\rExporting {tw}x{th} MP4... {pct:3d}%", end="", flush=True)

    out = export_recording_to_mp4(
        ev_p,
        wav_p if wav_p.is_file() else None,
        out_p,
        fps=int(args.fps),
        target_width=tw,
        target_height=th,
        software=True if args.software else None,
        mic_wav_path=Path(args.mic).resolve() if args.mic else None,
        music_db=float(args.music_db),
        mic_db=float(args.mic_db),
        on_progress=_prog,
    )
    print(f"\nDone: {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
