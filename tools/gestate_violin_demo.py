#!/usr/bin/env python3
"""A/B Demo: Drive Gestate's `violin.ges` physical violin synth with Super Studio's Neural Gesture Controller.

Generates a `.ges` file that uses Gestate's exact violin body formants + rosin scratch,
replacing its fixed `sine 5.5` vibrato + fixed `adsr` bow with our 6-channel 100 Hz
`super-studio-gesture/v1` continuous performance envelopes (`gHz`, `gAmp`, `gBright`, `gNoise`).

Usage:
  /home/henri/daw/.venvs/inpainter/bin/python tools/gestate_violin_demo.py /tmp/gestate-violin-ab
"""
from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from engine.gesture_engine import GestureController

# Lyrical 8-second A-minor/A-major solo violin phrase (expressive leaps + sustained singing notes)
DEMO_NOTES = [
    {"start_sec": 0.25, "end_sec": 1.35, "pitch": 69, "velocity": 0.72},  # A4 (warm opening swell)
    {"start_sec": 1.35, "end_sec": 2.00, "pitch": 73, "velocity": 0.80},  # C#5 (+4 st glide)
    {"start_sec": 2.00, "end_sec": 3.40, "pitch": 76, "velocity": 0.90},  # E5 (soaring vibrato peak)
    {"start_sec": 3.40, "end_sec": 4.00, "pitch": 74, "velocity": 0.76},  # D5
    {"start_sec": 4.25, "end_sec": 5.10, "pitch": 73, "velocity": 0.74},  # C#5 (after brief bow lift)
    {"start_sec": 5.10, "end_sec": 5.85, "pitch": 71, "velocity": 0.78},  # B4
    {"start_sec": 5.85, "end_sec": 7.50, "pitch": 69, "velocity": 0.84},  # A4 (long singing fade)
]


def build_gestate_violin_program(envelopes_ges: str, *, mode: str = "neural") -> str:
    if mode == "static":
        return """# Static baseline: Gestate violin body with fixed 5.5 Hz sine vibrato & fixed ADSR
notesHz : List Envelope
notesHz =
    [ Step 0.000 440.00, Step 0.250 440.00, Step 1.350 554.37, Step 2.000 659.25
    , Step 3.400 587.33, Step 4.250 554.37, Step 5.100 493.88, Step 5.850 440.00 ]

gatePat : List Envelope
gatePat =
    [ Step 0.000 0.0, Step 0.250 1.0, Step 3.980 0.0, Step 4.250 1.0, Step 7.500 0.0 ]

fHz : Sig Float
fHz = slew 0.08 (map (t => on notesHz t) elapsed)

vibHz : Sig Float
vibHz = fHz * (1.0 + 0.011 * sine 5.5)

bow : Sig Float
bow = adsr (Adsr 0.09 0.2 0.8 0.16) (gateOn (!(x => x > 0.5) (map (t => on gatePat t) elapsed)))

body : Sig Float -> Sig Float
body s = 1.0 * bandpassSvf 290.0 0.7 s
       + 0.8 * bandpassSvf 650.0 0.60 s
       + 0.45 * bandpassSvf 1350.0 0.5 s
       + 0.25 * s

scratch : Sig Float
scratch = 0.05 * bandpassSvf 3600.0 0.3 (white 7) * bow

raw : Sig Float
raw = 0.55 * body (saw vibHz) * bow + scratch

sound : Sig Float
sound = brickwall 0.92 (0.85 * raw + 0.22 * reverb 0.45 0.02 raw)
"""

    return f"""# Neural Gesture Controlled Gestate Violin (`super-studio-gesture/v1`)
# Same exact Gestate violin body & rosin synth, now driven by 6-channel Flow-Matching gestures!

{envelopes_ges}

fHz : Sig Float
fHz = map (t => on gHz t) elapsed

bow : Sig Float
bow = map (t => on gAmp t) elapsed

bright : Sig Float
bright = map (t => on gBright t) elapsed

rosin : Sig Float
rosin = map (t => on gNoise t) elapsed

artic : Sig Float
artic = map (t => on gOnset t) elapsed

# Expressive tone: brightness opens the lowpass & violin wood formants organically
exc : Sig Float
exc = lowpassSvf (900.0 + 4800.0 * bright) 0.45 (saw fHz)

body : Sig Float -> Sig Float
body s = 1.0 * bandpassSvf 290.0 0.7 s
       + 0.8 * bandpassSvf 650.0 (0.50 + 0.30 * bright) s
       + 0.45 * bandpassSvf (1200.0 + 500.0 * bright) 0.5 s
       + (0.18 + 0.22 * bright) * s

scratch : Sig Float
scratch = (0.02 + 0.12 * rosin + 0.08 * artic) * bandpassSvf 3600.0 0.35 (white 7) * bow

raw : Sig Float
raw = 0.65 * body exc * bow + scratch

sound : Sig Float
sound = brickwall 0.92 (0.85 * raw + 0.22 * reverb 0.45 0.02 raw)
"""


def main() -> int:
    ap = argparse.ArgumentParser(description="Render A/B Gestate violin demo (static vs. Neural Gesture Controller).")
    ap.add_argument("out_dir", type=Path)
    ap.add_argument("--style", default="bowed_strings")
    ap.add_argument("--intensity", type=float, default=0.72)
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--checkpoint", type=Path, default=None)
    ap.add_argument("--gestate-dir", type=Path, default=Path.home() / "gestate")
    args = ap.parse_args()

    args.out_dir.mkdir(parents=True, exist_ok=True)
    ctrl = GestureController(checkpoint_path=args.checkpoint)
    stream = ctrl.generate(
        DEMO_NOTES,
        duration_sec=8.2,
        style=args.style,
        intensity=args.intensity,
        seed=args.seed,
    )
    stream.save_json(args.out_dir / "violin_ctrl.gesture.json")
    stream.save_csv(args.out_dir / "violin_ctrl.gesture.csv")
    env_ges = stream.to_gestate_envelopes(prefix="g", tol_hz=0.5, tol_norm=0.012)

    static_ges = args.out_dir / "violin_static.ges"
    neural_ges = args.out_dir / "violin_neural.ges"
    static_ges.write_text(build_gestate_violin_program("", mode="static"), encoding="utf-8")
    neural_ges.write_text(build_gestate_violin_program(env_ges, mode="neural"), encoding="utf-8")

    gestate_py = args.gestate_dir / ".venv" / "bin" / "python"
    if gestate_py.is_file():
        for tag, ges_p in (("static", static_ges), ("neural", neural_ges)):
            out_wav = args.out_dir / f"violin_{tag}.wav"
            cmd = [str(gestate_py), "-m", "gestate.audioperform", str(ges_p), "-o", str(out_wav), "--seconds", "8.2"]
            subprocess.run(cmd, cwd=str(args.gestate_dir), check=True)
            print(f"Rendered {out_wav} (model={stream.source_model})")
    else:
        print(f"Wrote {static_ges} and {neural_ges} (gestate venv not found at {gestate_py})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
