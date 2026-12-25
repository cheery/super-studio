"""Streaming & Offline MIDI-to-Score Partituuri Transcriber (`SPEC-071` / `WRK-012`).

Loads `models/midi_to_score_v1.pt` (~5.8M, `< 15 ms` CPU inference — zero Intel Arc XPU contention!)
when available and falls back cleanly to `core/score_transcribe.py::heuristic_predict_note_score`
when no checkpoint is present (offline CI / fresh machines).
"""
from __future__ import annotations

from dataclasses import dataclass
import json
import math
from pathlib import Path
import subprocess
import sys
import threading
from typing import Any, Sequence

from core.score_transcribe import (
    NoteScorePrediction,
    RawMidiNote,
    TranscribedScoreResult,
    extract_note_event_features,
    format_gestate_notes,
    heuristic_predict_note_score,
    reconstruct_score_notes,
    sort_raw_notes,
)

REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_MIDI_TO_SCORE_CKPT = REPO_ROOT / "models" / "midi_to_score_v1.pt"


def resolve_midi_to_score_checkpoint(path: str | Path | None = None) -> Path:
    """Resolve `midi_to_score_v1.pt` from explicit path, `<repo>/models/`, or `~/super-studio-models/`."""
    if path is not None:
        return Path(path).expanduser()
    for cand in (DEFAULT_MIDI_TO_SCORE_CKPT, Path.home() / "super-studio-models" / "midi_to_score_v1.pt"):
        if cand.is_file():
            return cand
    return DEFAULT_MIDI_TO_SCORE_CKPT


class MidiToScoreTranscriber:
    """Fast CPU rolling-window neural MIDI-to-Score transcriber with persistent venv bridge & heuristic fallback."""

    def __init__(self, checkpoint_path: str | Path | None = None, *, device: str = "cpu") -> None:
        self.checkpoint_path = resolve_midi_to_score_checkpoint(checkpoint_path)
        self.device = device
        self._model: Any = None
        self._loaded_path: str | None = None
        self._load_attempted: bool = False
        self._use_worker: bool = False
        self._worker_proc: subprocess.Popen[str] | None = None
        self._worker_lock = threading.Lock()

    def _ensure_model(self) -> Any | None:
        if self._model is not None and self._loaded_path == str(self.checkpoint_path):
            return self._model
        if self._load_attempted and self._loaded_path == str(self.checkpoint_path):
            return self._model
        self._load_attempted = True
        self._loaded_path = str(self.checkpoint_path)
        if not self.checkpoint_path.is_file():
            return None
        try:
            import torch

            from engine.midi_to_score_model import MidiToScoreConfig, StreamingMidiToScoreModel

            ck = torch.load(str(self.checkpoint_path), map_location="cpu", weights_only=False)
            cfg = MidiToScoreConfig.from_dict(ck.get("config") or {})
            m = StreamingMidiToScoreModel(cfg).eval().to(self.device)
            m.load_state_dict(ck["state_dict"], strict=True)
            self._model = m
            self._use_worker = False
            return self._model
        except ImportError:
            # Desktop UI runs under system python3 without torch -> bridge cleanly to the torch venv on CPU!
            try:
                from engine.svs_engine import resolve_svs_python

                py_exec = resolve_svs_python()
                if Path(py_exec).is_file() and str(py_exec) != sys.executable:
                    self._use_worker = True
            except Exception:
                self._use_worker = False
            self._model = None
            return None
        except Exception:
            self._model = None
            self._use_worker = False
            return None

    def _predict_via_worker(self, ordered: Sequence[RawMidiNote]) -> tuple[list[NoteScorePrediction], bool] | None:
        from engine.svs_engine import resolve_svs_python

        py_exec = resolve_svs_python()
        if not Path(py_exec).is_file():
            return None
        req = {
            "checkpoint_path": str(self.checkpoint_path),
            "notes": [
                {
                    "pitch": int(n.pitch),
                    "onset_sec": round(float(n.onset_sec), 6),
                    "dur_sec": round(float(n.dur_sec), 6),
                    "velocity": int(n.velocity),
                    "channel": int(n.channel),
                }
                for n in ordered
            ],
        }
        with self._worker_lock:
            try:
                if self._worker_proc is None or self._worker_proc.poll() is not None:
                    self._worker_proc = subprocess.Popen(
                        [str(py_exec), "-m", "engine.midi_to_score", "--serve"],
                        cwd=str(REPO_ROOT),
                        stdin=subprocess.PIPE,
                        stdout=subprocess.PIPE,
                        stderr=subprocess.PIPE,
                        text=True,
                        bufsize=1,
                    )
                assert self._worker_proc.stdin is not None and self._worker_proc.stdout is not None
                self._worker_proc.stdin.write(json.dumps(req) + "\n")
                self._worker_proc.stdin.flush()
                line = self._worker_proc.stdout.readline()
                if not line:
                    self._worker_proc.kill()
                    self._worker_proc = None
                    return None
                resp = json.loads(line)
                if not resp.get("ok") or not resp.get("used_neural"):
                    return None
                preds = [
                    NoteScorePrediction(
                        beat_dur_sec=float(p["beat_dur_sec"]),
                        subdiv_12=int(p["subdiv_12"]),
                        dur_class=int(p["dur_class"]),
                        voice_id=int(p["voice_id"]),
                        downbeat_prob=float(p.get("downbeat_prob", 0.0)),
                        phrase_break_prob=float(p.get("phrase_break_prob", 0.0)),
                    )
                    for p in resp["preds"]
                ]
                return preds, True
            except Exception:
                if self._worker_proc is not None:
                    try:
                        self._worker_proc.kill()
                    except Exception:
                        pass
                    self._worker_proc = None
                return None

    @property
    def is_neural_ready(self) -> bool:
        return (self._ensure_model() is not None) or (self._use_worker and self.checkpoint_path.is_file())

    def predict(self, notes: Sequence[RawMidiNote]) -> tuple[list[NoteScorePrediction], bool]:
        if not notes:
            return [], False
        ordered = sort_raw_notes(notes)
        model = self._ensure_model()
        if model is None:
            if self._use_worker and self.checkpoint_path.is_file():
                w_out = self._predict_via_worker(ordered)
                if w_out is not None:
                    return w_out
            return heuristic_predict_note_score(ordered), False

        import torch

        feats = extract_note_event_features(ordered)
        T = len(feats)
        win = int(model.cfg.window_size)
        la = int(model.cfg.lookahead)
        x_all = torch.tensor(feats, dtype=torch.float32, device=self.device).unsqueeze(0)  # [1, T, 14]

        # Process long sequences in overlapping rolling windows matching streaming behavior
        preds: list[NoteScorePrediction] = []
        with torch.inference_mode():
            if T <= win + la:
                out = model(x_all)
                bd_arr = torch.exp(out["log_beat_dur"][0]).clamp(0.28, 1.35).cpu().tolist()
                sd_arr = out["subdiv_logits"][0].argmax(dim=-1).cpu().tolist()
                du_arr = out["dur_logits"][0].argmax(dim=-1).cpu().tolist()
                vo_arr = out["voice_logits"][0].argmax(dim=-1).cpu().tolist()
                db_arr = torch.sigmoid(out["downbeat_logit"][0]).cpu().tolist()
                pb_arr = torch.sigmoid(out["phrase_break_logit"][0]).cpu().tolist()
                for i in range(T):
                    preds.append(
                        NoteScorePrediction(
                            beat_dur_sec=float(bd_arr[i]),
                            subdiv_12=int(sd_arr[i]),
                            dur_class=int(du_arr[i]),
                            voice_id=int(vo_arr[i]),
                            downbeat_prob=float(db_arr[i]),
                            phrase_break_prob=float(pb_arr[i]),
                        )
                    )
            else:
                stride = max(64, win // 2)
                pos = 0
                while pos < T:
                    s0 = max(0, pos - (win - stride))
                    s1 = min(T, pos + stride + la)
                    out = model(x_all[:, s0:s1, :])
                    emit_end = min(T, pos + stride)
                    for gi in range(pos, emit_end):
                        li = gi - s0
                        preds.append(
                            NoteScorePrediction(
                                beat_dur_sec=float(torch.exp(out["log_beat_dur"][0, li]).clamp(0.28, 1.35).item()),
                                subdiv_12=int(out["subdiv_logits"][0, li].argmax().item()),
                                dur_class=int(out["dur_logits"][0, li].argmax().item()),
                                voice_id=int(out["voice_logits"][0, li].argmax().item()),
                                downbeat_prob=float(torch.sigmoid(out["downbeat_logit"][0, li]).item()),
                                phrase_break_prob=float(torch.sigmoid(out["phrase_break_logit"][0, li]).item()),
                            )
                        )
                    pos = emit_end
        return preds, True

    def transcribe(
        self,
        notes: Sequence[RawMidiNote],
        *,
        time_sig: str = "4/4",
        split_voices: bool = True,
        reference_bpm: float | None = None,
    ) -> TranscribedScoreResult:
        ordered = sort_raw_notes(notes)
        preds, used_neural = self.predict(ordered)
        return reconstruct_score_notes(
            ordered,
            preds,
            time_sig=time_sig,
            split_voices=split_voices,
            used_neural=used_neural,
            reference_bpm=reference_bpm,
        )


_GLOBAL_TRANSCRIBER: MidiToScoreTranscriber | None = None


def get_default_transcriber(checkpoint_path: str | Path | None = None) -> MidiToScoreTranscriber:
    global _GLOBAL_TRANSCRIBER
    if checkpoint_path is not None:
        return MidiToScoreTranscriber(checkpoint_path=checkpoint_path)
    if _GLOBAL_TRANSCRIBER is None:
        _GLOBAL_TRANSCRIBER = MidiToScoreTranscriber()
    return _GLOBAL_TRANSCRIBER


class StreamingMidiToScoreSession:
    """Real-time rolling-window free-time MIDI listener (`SPEC-071` / `WRK-012`).

    Feed live `note_on` / `note_off` events (wall-clock seconds, NO metronome required!)
    and call `snapshot()` for live beat/BPM/voice preview or `finish()` to commit clean score phrases.
    """

    def __init__(
        self,
        *,
        transcriber: MidiToScoreTranscriber | None = None,
        time_sig: str = "4/4",
        split_voices: bool = True,
        rolling_window_notes: int = 256,
    ) -> None:
        self.transcriber = transcriber or get_default_transcriber()
        self.time_sig = time_sig
        self.split_voices = split_voices
        self.rolling_window_notes = max(32, int(rolling_window_notes))
        self._active: dict[tuple[int, int], tuple[float, int]] = {}  # (ch, pitch) -> (onset_sec, vel)
        self._completed: list[RawMidiNote] = []
        self._last_result: TranscribedScoreResult | None = None

    def feed_note_on(self, pitch: int, velocity: int, t_sec: float, *, channel: int = 0) -> None:
        p = max(0, min(127, int(pitch)))
        v = max(0, min(127, int(velocity)))
        t = float(t_sec)
        if v == 0:
            self.feed_note_off(p, t, channel=channel)
            return
        key = (int(channel), p)
        if key in self._active:
            st, sv = self._active.pop(key)
            self._completed.append(RawMidiNote(pitch=p, onset_sec=st, dur_sec=max(0.03, t - st), velocity=sv, channel=int(channel)))
        self._active[key] = (t, v)

    def feed_note_off(self, pitch: int, t_sec: float, *, channel: int = 0) -> None:
        p = max(0, min(127, int(pitch)))
        key = (int(channel), p)
        if key not in self._active:
            return
        st, sv = self._active.pop(key)
        self._completed.append(RawMidiNote(pitch=p, onset_sec=st, dur_sec=max(0.03, float(t_sec) - st), velocity=sv, channel=int(channel)))

    def snapshot(self, now_sec: float | None = None) -> TranscribedScoreResult:
        """Run rolling-window inference on completed + currently held notes without mutating state."""
        cur = list(self._completed)
        if self._active:
            t_ref = float(now_sec) if now_sec is not None else max(st for st, _ in self._active.values()) + 0.25
            for (ch, p), (st, sv) in self._active.items():
                cur.append(RawMidiNote(pitch=p, onset_sec=st, dur_sec=max(0.06, t_ref - st), velocity=sv, channel=ch))
        if len(cur) > self.rolling_window_notes:
            cur = sort_raw_notes(cur)[-self.rolling_window_notes :]
        self._last_result = self.transcriber.transcribe(cur, time_sig=self.time_sig, split_voices=self.split_voices)
        return self._last_result

    def finish(self, end_sec: float | None = None) -> TranscribedScoreResult:
        """Finalize any held notes and transcribe the complete recorded free-time session."""
        if self._active:
            t_end = float(end_sec) if end_sec is not None else max(st for st, _ in self._active.values()) + 0.35
            for (ch, p), (st, sv) in list(self._active.items()):
                self._completed.append(RawMidiNote(pitch=p, onset_sec=st, dur_sec=max(0.05, t_end - st), velocity=sv, channel=ch))
            self._active.clear()
        self._last_result = self.transcriber.transcribe(
            self._completed,
            time_sig=self.time_sig,
            split_voices=self.split_voices,
        )
        return self._last_result


def transcribe_midi_events(
    notes: Sequence[RawMidiNote],
    *,
    time_sig: str = "4/4",
    split_voices: bool = True,
    checkpoint_path: str | Path | None = None,
    reference_bpm: float | None = None,
) -> TranscribedScoreResult:
    return get_default_transcriber(checkpoint_path).transcribe(
        notes,
        time_sig=time_sig,
        split_voices=split_voices,
        reference_bpm=reference_bpm,
    )


def transcribe_phrase_notes(
    phrase_notes: Sequence[dict[str, Any]],
    *,
    source_bpm: float = 120.0,
    time_sig: str = "4/4",
    split_voices: bool = True,
    checkpoint_path: str | Path | None = None,
) -> TranscribedScoreResult:
    """Convert an unquantized Super Studio `phrase` note list into wall-clock seconds and re-transcribe."""
    sec_per_beat = 60.0 / max(20.0, float(source_bpm))
    raw = [
        RawMidiNote(
            pitch=int(n["pitch"]),
            onset_sec=float(n["start_beat"]) * sec_per_beat,
            dur_sec=max(0.03, float(n["dur_beats"]) * sec_per_beat),
            velocity=int(n.get("velocity", 96)),
        )
        for n in phrase_notes
    ]
    return transcribe_midi_events(
        raw,
        time_sig=time_sig,
        split_voices=split_voices,
        checkpoint_path=checkpoint_path,
        reference_bpm=source_bpm,
    )


def load_raw_notes_from_midi_file(mid_path: str | Path) -> list[RawMidiNote]:
    """Parse a Standard MIDI File (`.mid`) into wall-clock `RawMidiNote` events (pure stdlib fallback + mido)."""
    p = Path(mid_path).expanduser().resolve()
    if not p.is_file():
        raise FileNotFoundError(f"MIDI file not found: {p}")
    try:
        import mido

        mf = mido.MidiFile(str(p))
        tempo = 500_000  # 120 BPM default
        tpb = max(1, int(mf.ticks_per_beat))
        active: dict[tuple[int, int], tuple[float, int]] = {}
        out: list[RawMidiNote] = []
        t_sec = 0.0
        for msg in mido.merge_tracks(mf.tracks):
            t_sec += mido.tick2second(msg.time, tpb, tempo)
            if msg.type == "set_tempo":
                tempo = int(msg.tempo)
            elif msg.type == "note_on" and msg.velocity > 0:
                key = (int(getattr(msg, "channel", 0)), int(msg.note))
                if key in active:
                    st, sv = active.pop(key)
                    out.append(RawMidiNote(pitch=key[1], onset_sec=st, dur_sec=max(0.03, t_sec - st), velocity=sv, channel=key[0]))
                active[key] = (t_sec, int(msg.velocity))
            elif msg.type == "note_off" or (msg.type == "note_on" and msg.velocity == 0):
                key = (int(getattr(msg, "channel", 0)), int(msg.note))
                if key in active:
                    st, sv = active.pop(key)
                    out.append(RawMidiNote(pitch=key[1], onset_sec=st, dur_sec=max(0.03, t_sec - st), velocity=sv, channel=key[0]))
        return sort_raw_notes(out)
    except ImportError:
        from core.interchange import import_midi_file

        parsed = import_midi_file(p)
        bpm = float(parsed.get("bpm", 120.0))
        spb = 60.0 / max(20.0, bpm)
        out2: list[RawMidiNote] = []
        for tr_i, tr in enumerate(parsed.get("tracks") or ()):
            for nt in tr.get("notes") or ():
                out2.append(
                    RawMidiNote(
                        pitch=int(nt["pitch"]),
                        onset_sec=float(nt["start_beat"]) * spb,
                        dur_sec=max(0.03, float(nt["dur_beats"]) * spb),
                        velocity=int(nt.get("velocity", 96)),
                        channel=tr_i,
                    )
                )
        return sort_raw_notes(out2)


def transcribe_midi_file(
    mid_path: str | Path,
    *,
    time_sig: str = "4/4",
    split_voices: bool = True,
    checkpoint_path: str | Path | None = None,
) -> TranscribedScoreResult:
    raw = load_raw_notes_from_midi_file(mid_path)
    return transcribe_midi_events(
        raw,
        time_sig=time_sig,
        split_voices=split_voices,
        checkpoint_path=checkpoint_path,
    )


def _serve_stdio() -> int:
    """Persistent CPU JSON-lines inference worker for system-Python callers without `torch`."""
    cache: dict[str, MidiToScoreTranscriber] = {}
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            req = json.loads(line)
            ck_p = str(req.get("checkpoint_path") or resolve_midi_to_score_checkpoint())
            tr = cache.get(ck_p)
            if tr is None:
                tr = MidiToScoreTranscriber(ck_p, device="cpu")
                cache[ck_p] = tr
            raw = [
                RawMidiNote(
                    pitch=int(n["pitch"]),
                    onset_sec=float(n["onset_sec"]),
                    dur_sec=float(n["dur_sec"]),
                    velocity=int(n.get("velocity", 96)),
                    channel=int(n.get("channel", 0)),
                )
                for n in (req.get("notes") or [])
            ]
            preds, used_neural = tr.predict(raw)
            resp = {
                "ok": True,
                "used_neural": bool(used_neural),
                "preds": [
                    {
                        "beat_dur_sec": round(p.beat_dur_sec, 6),
                        "subdiv_12": int(p.subdiv_12),
                        "dur_class": int(p.dur_class),
                        "voice_id": int(p.voice_id),
                        "downbeat_prob": round(p.downbeat_prob, 5),
                        "phrase_break_prob": round(p.phrase_break_prob, 5),
                    }
                    for p in preds
                ],
            }
        except Exception as exc:  # noqa: BLE001
            resp = {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
        sys.stdout.write(json.dumps(resp) + "\n")
        sys.stdout.flush()
    return 0


if __name__ == "__main__":
    if "--serve" in sys.argv[1:]:
        raise SystemExit(_serve_stdio())


__all__ = [
    "DEFAULT_MIDI_TO_SCORE_CKPT",
    "MidiToScoreTranscriber",
    "RawMidiNote",
    "StreamingMidiToScoreSession",
    "TranscribedScoreResult",
    "format_gestate_notes",
    "get_default_transcriber",
    "load_raw_notes_from_midi_file",
    "transcribe_midi_events",
    "transcribe_midi_file",
    "transcribe_phrase_notes",
]
