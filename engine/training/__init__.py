"""Modular Modal.com data collectors, dataset discovery, and Stage 5 Dual-LoRA training pipeline.

All datasets are stored on persistent Modal Volume `daw-instrument-vol` mounted at `/vol`:
  - `/vol/finnish_vocal_hq/` : 6,920 high-bandwidth (22-48 kHz) multi-speaker Finnish clips (no 16 kHz FLEURS!)
  - `/vol/gtsinger/`         : 48 kHz studio singing (EN/DE/IT/ES) with exact phoneme/MIDI JSON annotations
  - `/vol/guitarset/`        : Mono-mic acoustic guitar stems + JAMS note_midi annotations
  - `/vol/urmp/`             : Solo acoustic orchestral stems + exact Notes_*.txt annotations
  - `/vol/slakh2100/`        : Curated drum-free melodic Slakh2100 FLAC stems + MIDI
"""
from __future__ import annotations

VOLUME_NAME = "daw-instrument-vol"
VOL_MOUNT = "/vol"

__all__ = ["VOLUME_NAME", "VOL_MOUNT"]
