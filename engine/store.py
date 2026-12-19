"""Content-addressed stereo WAV blob store (`engine/store.py`).

Stores audio realizations as `<root>/<sha256>.wav` with atomic writes so `Realization`
nodes in `core/` reference immutable audio artifacts purely by SHA-256.
"""
from __future__ import annotations

import hashlib
import os
import tempfile
from pathlib import Path

import numpy as np

from .audio_io import ensure_stereo_f32, read_audio_file, write_audio_file


class AudioBlobStore:
    """Content-addressed local directory store for stereo float32 WAV audio blobs."""

    def __init__(self, root: Path | str) -> None:
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)

    def path_for(self, sha256: str) -> Path:
        clean = sha256.strip().lower()
        if not clean or any(c not in "0123456789abcdef" for c in clean):
            raise ValueError(f"Invalid audio sha256: {sha256!r}")
        return self.root / f"{clean}.wav"

    def has(self, sha256: str) -> bool:
        try:
            return self.path_for(sha256).is_file()
        except ValueError:
            return False

    def put_audio(self, audio: np.ndarray, sample_rate: int, *, subtype: str = "PCM_24") -> tuple[str, Path]:
        """Atomically persist `audio` as a content-addressed WAV and return `(sha256, path)`."""
        arr = ensure_stereo_f32(audio)
        fd, tmp_name = tempfile.mkstemp(dir=str(self.root), prefix=".blob_", suffix=".wav")
        os.close(fd)
        tmp_path = Path(tmp_name)
        try:
            write_audio_file(tmp_path, arr, int(sample_rate), subtype=subtype)
            sha = self._sha256_file(tmp_path)
            dst = self.root / f"{sha}.wav"
            if dst.is_file():
                tmp_path.unlink(missing_ok=True)
            else:
                os.replace(tmp_path, dst)
            return sha, dst
        except Exception:
            tmp_path.unlink(missing_ok=True)
            raise

    def get_audio(self, sha256: str, *, target_sr: int | None = None) -> tuple[np.ndarray, int]:
        path = self.path_for(sha256)
        if not path.is_file():
            raise FileNotFoundError(f"Audio blob not found in store: {sha256}")
        return read_audio_file(path, target_sr=target_sr)

    @staticmethod
    def _sha256_file(path: Path) -> str:
        h = hashlib.sha256()
        with path.open("rb") as fh:
            for chunk in iter(lambda: fh.read(1024 * 1024), b""):
                h.update(chunk)
        return h.hexdigest()
