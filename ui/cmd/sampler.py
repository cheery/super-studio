"""Sampler & Transient Slicer CommandBus verbs (`ui/cmd/sampler.py`, `WRK-058` / `SPEC-064`).

Verbs:
  - `sampler.from_take <take_id> [name=...] [sensitivity=0.45] [min_ms=60] [mode=slices|chromatic] [base_pitch=36]`
  - `sampler.from_file <wav_path> [name=...] [sensitivity=0.45] [min_ms=60] [mode=slices|chromatic] [base_pitch=36]`
  - `sampler.bind_take <voice_id> <take_id> [reslice=true|false]`
  - `sampler.bind_file <voice_id> <wav_path> [reslice=true|false]`
  - `sampler.slice <voice_id> [sensitivity=0.45] [min_ms=60] [max_slices=32]`
  - `sampler.add_slice <voice_id> <sec>`
  - `sampler.remove_slice <voice_id> <slice_idx>`
  - `sampler.update_slice <voice_id> <slice_idx> [pitch=...] [reverse=true|false] [gain_db=...] [attack_ms=...] [release_ms=...] [choke=0..8] [loop=true|false] [start_sec=...] [end_sec=...] [label=...]`
  - `sampler.update_config <voice_id> [play_mode=slices|chromatic] [base_pitch=...] [root_pitch=...] [loop_mode=one_shot|gate|loop] [sensitivity=...] [min_slice_ms=...] [active_slice=...]`
  - `sampler.to_phrase <voice_id> [name=...] [quantize=0.25]`
"""
from __future__ import annotations

from pathlib import Path
from typing import Any

from core.kinds import beats_per_bar
from core.sampler import (
    SAMPLER_VERSION,
    default_sampler_config,
    normalize_sampler_config,
    remove_sampler_slice_at,
    sampler_slices_to_phrase_notes,
    split_sampler_slice_at,
)
from engine.audio_io import (
    MIN_TAKE_SLICE_SEC,
    STRETCH_MODES,
    denoise_audio_buffer,
    detect_silence_bounds,
    normalize_audio_buffer,
    read_audio_file,
    reverse_audio_buffer,
    stretch_audio_buffer,
    trim_audio_buffer,
)
from engine.sampler_engine import slice_audio_by_transients

from .shared import *  # noqa: F401,F403


class CmdSamplerMixin:
    @staticmethod
    def _require_sampler_voice(g: Any, vid: str) -> Any:
        node = g.get(vid)
        if node.kind != "voice":
            raise TypeError(f"Expected `voice` node, got `{node.kind}` ({vid})")
        if str(node.payload.get("engine_id") or "").strip().lower() != "sampler":
            raise ValueError(f"Voice `{vid}` is not a sampler voice (engine_id={node.payload.get('engine_id')!r})")
        return node

    @staticmethod
    def _load_sampler_source(c: StudioApp, g: Any, voice: Any) -> tuple[Any, int, float, Path]:
        ref_path = c.runner._resolve_timbre_ref_path(g, voice)
        if ref_path is None or not ref_path.is_file():
            raise ValueError(
                f"Sampler voice `{voice.id}` has no bound source audio file "
                "(bind a take with `sampler.bind_take` or WAV with `sampler.bind_file`)."
            )
        pcm, sr = read_audio_file(ref_path)
        dur_sec = max(0.02, float(pcm.shape[0]) / float(max(8000, sr)))
        return pcm, int(sr), dur_sec, ref_path

    def _dispatch_sampler(
        self,
        cmd: ParsedCommand,
        v: str,
        args: tuple[str, ...],
        kw: dict[str, str],
        c: StudioApp,
        g: Any,
    ) -> tuple[str, dict[str, Any], bool, str] | None:
        if v.startswith("take."):
            return self._dispatch_take_ops(cmd, v, args, kw, c, g)
        if not v.startswith("sampler."):
            return None

        if v == "sampler.from_take":
            if len(args) < 1:
                raise ValueError(
                    "Usage: sampler.from_take <take_id> [name=...] [sensitivity=0.45] [min_ms=60] [mode=slices|chromatic] [base_pitch=36]"
                )
            tid = self._resolve_node_ref(args[0])
            take = g.get(tid)
            if take.kind != "realization":
                raise TypeError(f"Expected `realization` node, got `{take.kind}` ({tid})")
            sha = str(take.payload.get("audio_sha256") or "").strip()
            if not sha or not c.blob_store.has(sha):
                raise ValueError(f"Realization `{tid}` has no audio blob in AudioBlobStore")
            wav_path = c.blob_store.path_for(sha)
            pcm, sr = read_audio_file(wav_path)
            dur_sec = max(0.02, float(pcm.shape[0]) / float(max(8000, sr)))
            sens = float(kw.get("sensitivity", kw.get("sens", "0.45")))
            min_ms = float(kw.get("min_ms", kw.get("min_slice_ms", "60")))
            max_sl = int(kw.get("max_slices", "32"))
            play_mode = str(kw.get("mode", kw.get("play_mode", "slices"))).strip().lower()
            base_p = int(kw.get("base_pitch", "36"))
            root_p = int(kw.get("root_pitch", "60"))
            slices = slice_audio_by_transients(pcm, sr, sensitivity=sens, min_slice_ms=min_ms, max_slices=max_sl)
            scfg = normalize_sampler_config(
                {
                    "version": SAMPLER_VERSION,
                    "play_mode": play_mode,
                    "base_pitch": base_p,
                    "root_pitch": root_p,
                    "active_slice": 0,
                    "loop_mode": str(kw.get("loop_mode", "one_shot")).strip().lower(),
                    "sensitivity": sens,
                    "min_slice_ms": min_ms,
                    "slices": slices,
                },
                max_dur_sec=dur_sec + 0.01,
            )
            base_name = str(take.name or take.label or take.id).strip()
            name = (kw.get("name") or f"{base_name} Sampler").strip()
            undo_before = len(g._undo_stack)
            cap_res = c.create_node(
                {
                    "kind": "text",
                    "name": "",
                    "label": f"{name} Caption",
                    "payload": {"value": "", "language": "en", "role": "caption"},
                }
            )
            cap_id = str(cap_res["node"]["id"])
            res = c.create_node(
                {
                    "kind": "voice",
                    "node_id": kw.get("node_id"),
                    "name": name,
                    "label": name,
                    "payload": {
                        "name": name,
                        "role": "instrument",
                        "caption": "",
                        "caption_node_id": cap_id,
                        "engine_id": "sampler",
                        "model_ref": SAMPLER_VERSION,
                        "timbre_ref_node_id": take.id,
                        "timbre_ref_sha": sha,
                        "reference_audio_path": f"audio/{sha}.wav",
                        "default_params": {"sampler": scfg},
                    },
                }
            )
            while len(g._undo_stack) > undo_before + 1:
                g._undo_stack.pop()
            vid = str(res["node"]["id"])
            res["slice_count"] = len(scfg["slices"])
            self._call_hook("on_node_selected", vid)
            canon = format_command(
                "sampler.from_take",
                take.id,
                name=name,
                sensitivity=scfg["sensitivity"],
                min_ms=scfg["min_slice_ms"],
                mode=scfg["play_mode"],
                base_pitch=scfg["base_pitch"],
                node_id=vid,
            )
            return f"Sliced {base_name} -> {name} ({len(scfg['slices'])} slices)", res, True, canon

        if v == "sampler.from_file":
            if len(args) < 1:
                raise ValueError(
                    "Usage: sampler.from_file <wav_path> [name=...] [sensitivity=0.45] [min_ms=60] [mode=slices|chromatic] [base_pitch=36]"
                )
            src_p = Path(args[0]).expanduser()
            if not src_p.is_file():
                raise ValueError(f"Audio file not found: {src_p}")
            pcm, sr = read_audio_file(src_p, target_sr=48000)
            if pcm.shape[0] <= 0:
                raise ValueError(f"Audio file is empty: {src_p}")
            sha, _blob_path = c.blob_store.put_audio(pcm, sr)
            dur_sec = max(0.02, float(pcm.shape[0]) / float(sr))
            sens = float(kw.get("sensitivity", kw.get("sens", "0.45")))
            min_ms = float(kw.get("min_ms", kw.get("min_slice_ms", "60")))
            max_sl = int(kw.get("max_slices", "32"))
            play_mode = str(kw.get("mode", kw.get("play_mode", "slices"))).strip().lower()
            base_p = int(kw.get("base_pitch", "36"))
            root_p = int(kw.get("root_pitch", "60"))
            slices = slice_audio_by_transients(pcm, sr, sensitivity=sens, min_slice_ms=min_ms, max_slices=max_sl)
            scfg = normalize_sampler_config(
                {
                    "version": SAMPLER_VERSION,
                    "play_mode": play_mode,
                    "base_pitch": base_p,
                    "root_pitch": root_p,
                    "active_slice": 0,
                    "loop_mode": str(kw.get("loop_mode", "one_shot")).strip().lower(),
                    "sensitivity": sens,
                    "min_slice_ms": min_ms,
                    "slices": slices,
                },
                max_dur_sec=dur_sec + 0.01,
            )
            name = (kw.get("name") or f"{src_p.stem} Sampler").strip()
            undo_before = len(g._undo_stack)
            cap_res = c.create_node(
                {
                    "kind": "text",
                    "name": "",
                    "label": f"{name} Caption",
                    "payload": {"value": "", "language": "en", "role": "caption"},
                }
            )
            cap_id = str(cap_res["node"]["id"])
            res = c.create_node(
                {
                    "kind": "voice",
                    "node_id": kw.get("node_id"),
                    "name": name,
                    "label": name,
                    "payload": {
                        "name": name,
                        "role": "instrument",
                        "caption": "",
                        "caption_node_id": cap_id,
                        "engine_id": "sampler",
                        "model_ref": SAMPLER_VERSION,
                        "timbre_ref_sha": sha,
                        "reference_audio_path": f"audio/{sha}.wav",
                        "default_params": {"sampler": scfg},
                    },
                }
            )
            while len(g._undo_stack) > undo_before + 1:
                g._undo_stack.pop()
            vid = str(res["node"]["id"])
            res["slice_count"] = len(scfg["slices"])
            res["audio_sha256"] = sha
            self._call_hook("on_node_selected", vid)
            canon = format_command(
                "sampler.from_file",
                str(src_p),
                name=name,
                sensitivity=scfg["sensitivity"],
                min_ms=scfg["min_slice_ms"],
                mode=scfg["play_mode"],
                base_pitch=scfg["base_pitch"],
                node_id=vid,
            )
            return f"Imported {src_p.name} -> {name} ({len(scfg['slices'])} slices)", res, True, canon

        if v == "sampler.bind_take":
            if len(args) < 2:
                raise ValueError("Usage: sampler.bind_take <voice_id> <take_id> [reslice=true|false]")
            vid = self._resolve_node_ref(args[0])
            tid = self._resolve_node_ref(args[1])
            voice = self._require_sampler_voice(g, vid)
            take = g.get(tid)
            if take.kind != "realization":
                raise TypeError(f"Expected `realization` node, got `{take.kind}` ({tid})")
            sha = str(take.payload.get("audio_sha256") or "").strip()
            if not sha or not c.blob_store.has(sha):
                raise ValueError(f"Realization `{tid}` has no audio blob")
            pcm, sr = read_audio_file(c.blob_store.path_for(sha))
            dur_sec = max(0.02, float(pcm.shape[0]) / float(max(8000, sr)))
            vp = voice.payload_copy()
            dp = dict(vp.get("default_params") or {})
            old_cfg = dict(dp.get("sampler") or default_sampler_config(duration_sec=dur_sec))
            vp["timbre_ref_node_id"] = take.id
            vp["timbre_ref_sha"] = sha
            vp["reference_audio_path"] = f"audio/{sha}.wav"
            if _as_bool(kw.get("reslice"), True):
                sens = float(old_cfg.get("sensitivity", 0.45))
                min_ms = float(old_cfg.get("min_slice_ms", 60.0))
                old_cfg["slices"] = slice_audio_by_transients(pcm, sr, sensitivity=sens, min_slice_ms=min_ms)
                old_cfg["active_slice"] = 0
            dp["sampler"] = normalize_sampler_config(old_cfg, max_dur_sec=dur_sec + 0.01)
            vp["default_params"] = dp
            res = c.update_node(vid, {"payload": vp})
            res["slice_count"] = len(dp["sampler"]["slices"])
            canon = format_command("sampler.bind_take", vid, take.id, reslice=_as_bool(kw.get("reslice"), True))
            return f"Bound take `{take.id}` -> {voice.name or vid} ({len(dp['sampler']['slices'])} slices)", res, True, canon

        if v == "sampler.bind_file":
            if len(args) < 2:
                raise ValueError("Usage: sampler.bind_file <voice_id> <wav_path> [reslice=true|false]")
            vid = self._resolve_node_ref(args[0])
            voice = self._require_sampler_voice(g, vid)
            src_p = Path(args[1]).expanduser()
            if not src_p.is_file():
                raise ValueError(f"Audio file not found: {src_p}")
            pcm, sr = read_audio_file(src_p, target_sr=48000)
            if pcm.shape[0] <= 0:
                raise ValueError(f"Audio file is empty: {src_p}")
            sha, _ = c.blob_store.put_audio(pcm, sr)
            dur_sec = max(0.02, float(pcm.shape[0]) / float(sr))
            vp = voice.payload_copy()
            dp = dict(vp.get("default_params") or {})
            old_cfg = dict(dp.get("sampler") or default_sampler_config(duration_sec=dur_sec))
            vp.pop("timbre_ref_node_id", None)
            vp["timbre_ref_sha"] = sha
            vp["reference_audio_path"] = f"audio/{sha}.wav"
            if _as_bool(kw.get("reslice"), True):
                sens = float(old_cfg.get("sensitivity", 0.45))
                min_ms = float(old_cfg.get("min_slice_ms", 60.0))
                old_cfg["slices"] = slice_audio_by_transients(pcm, sr, sensitivity=sens, min_slice_ms=min_ms)
                old_cfg["active_slice"] = 0
            dp["sampler"] = normalize_sampler_config(old_cfg, max_dur_sec=dur_sec + 0.01)
            vp["default_params"] = dp
            res = c.update_node(vid, {"payload": vp})
            res["slice_count"] = len(dp["sampler"]["slices"])
            canon = format_command("sampler.bind_file", vid, str(src_p), reslice=_as_bool(kw.get("reslice"), True))
            return f"Bound {src_p.name} -> {voice.name or vid} ({len(dp['sampler']['slices'])} slices)", res, True, canon

        if v == "sampler.slice":
            if len(args) < 1:
                raise ValueError("Usage: sampler.slice <voice_id> [sensitivity=0.45] [min_ms=60] [max_slices=32]")
            vid = self._resolve_node_ref(args[0])
            voice = self._require_sampler_voice(g, vid)
            pcm, sr, dur_sec, _ = self._load_sampler_source(c, g, voice)
            vp = voice.payload_copy()
            dp = dict(vp.get("default_params") or {})
            old_cfg = dict(dp.get("sampler") or default_sampler_config(duration_sec=dur_sec))
            sens = float(kw.get("sensitivity", kw.get("sens", old_cfg.get("sensitivity", 0.45))))
            min_ms = float(kw.get("min_ms", kw.get("min_slice_ms", old_cfg.get("min_slice_ms", 60.0))))
            max_sl = int(kw.get("max_slices", "32"))
            slices = slice_audio_by_transients(pcm, sr, sensitivity=sens, min_slice_ms=min_ms, max_slices=max_sl)
            old_cfg["sensitivity"] = sens
            old_cfg["min_slice_ms"] = min_ms
            old_cfg["slices"] = slices
            old_cfg["active_slice"] = 0
            scfg = normalize_sampler_config(old_cfg, max_dur_sec=dur_sec + 0.01)
            dp["sampler"] = scfg
            vp["default_params"] = dp
            res = c.update_node(vid, {"payload": vp})
            res["slice_count"] = len(scfg["slices"])
            canon = format_command("sampler.slice", vid, sensitivity=scfg["sensitivity"], min_ms=scfg["min_slice_ms"], max_slices=max_sl)
            return f"Auto-sliced {voice.name or vid} ({len(scfg['slices'])} slices)", res, True, canon

        if v == "sampler.add_slice":
            if len(args) < 2:
                raise ValueError("Usage: sampler.add_slice <voice_id> <sec>")
            vid = self._resolve_node_ref(args[0])
            split_sec = float(args[1])
            voice = self._require_sampler_voice(g, vid)
            _pcm, _sr, dur_sec, _ = self._load_sampler_source(c, g, voice)
            vp = voice.payload_copy()
            dp = dict(vp.get("default_params") or {})
            old_cfg = dp.get("sampler") or default_sampler_config(duration_sec=dur_sec)
            new_cfg = split_sampler_slice_at(old_cfg, split_sec, total_dur_sec=dur_sec)
            dp["sampler"] = new_cfg
            vp["default_params"] = dp
            res = c.update_node(vid, {"payload": vp})
            res["slice_count"] = len(new_cfg["slices"])
            canon = format_command("sampler.add_slice", vid, round(split_sec, 4))
            return f"Added slice marker at {split_sec:.3f}s ({len(new_cfg['slices'])} slices)", res, True, canon

        if v == "sampler.remove_slice":
            if len(args) < 2:
                raise ValueError("Usage: sampler.remove_slice <voice_id> <slice_idx>")
            vid = self._resolve_node_ref(args[0])
            sl_idx = int(args[1])
            voice = self._require_sampler_voice(g, vid)
            vp = voice.payload_copy()
            dp = dict(vp.get("default_params") or {})
            old_cfg = dp.get("sampler")
            if not isinstance(old_cfg, dict):
                raise ValueError(f"Sampler voice `{vid}` has no slices")
            new_cfg = remove_sampler_slice_at(old_cfg, sl_idx)
            dp["sampler"] = new_cfg
            vp["default_params"] = dp
            res = c.update_node(vid, {"payload": vp})
            res["slice_count"] = len(new_cfg["slices"])
            canon = format_command("sampler.remove_slice", vid, sl_idx)
            return f"Removed slice {sl_idx + 1} ({len(new_cfg['slices'])} slices left)", res, True, canon

        if v == "sampler.update_slice":
            if len(args) < 2:
                raise ValueError(
                    "Usage: sampler.update_slice <voice_id> <slice_idx> [pitch=...] [reverse=true|false] [gain_db=...] [attack_ms=...] [release_ms=...] [choke=0..8] [loop=true|false]"
                )
            vid = self._resolve_node_ref(args[0])
            sl_idx = int(args[1])
            voice = self._require_sampler_voice(g, vid)
            vp = voice.payload_copy()
            dp = dict(vp.get("default_params") or {})
            old_cfg = normalize_sampler_config(dp.get("sampler"))
            slices = [dict(s) for s in old_cfg["slices"]]
            if sl_idx < 0 or sl_idx >= len(slices):
                raise ValueError(f"Slice index {sl_idx} out of range [0, {len(slices) - 1}]")
            sl = slices[sl_idx]
            canon_kw: dict[str, Any] = {}
            if "pitch" in kw or "pitch_semi" in kw:
                sl["pitch_semi"] = float(kw.get("pitch", kw.get("pitch_semi", "0")))
                canon_kw["pitch"] = sl["pitch_semi"]
            if "reverse" in kw:
                sl["reverse"] = _as_bool(kw["reverse"], False)
                canon_kw["reverse"] = sl["reverse"]
            if "gain_db" in kw or "gain" in kw:
                sl["gain_db"] = float(kw.get("gain_db", kw.get("gain", "0")))
                canon_kw["gain_db"] = sl["gain_db"]
            if "attack_ms" in kw or "attack" in kw:
                sl["attack_ms"] = float(kw.get("attack_ms", kw.get("attack", "2")))
                canon_kw["attack_ms"] = sl["attack_ms"]
            if "release_ms" in kw or "release" in kw:
                sl["release_ms"] = float(kw.get("release_ms", kw.get("release", "15")))
                canon_kw["release_ms"] = sl["release_ms"]
            if "choke" in kw or "choke_group" in kw:
                sl["choke_group"] = int(kw.get("choke", kw.get("choke_group", "0")))
                canon_kw["choke"] = sl["choke_group"]
            if "loop" in kw:
                sl["loop"] = _as_bool(kw["loop"], False)
                canon_kw["loop"] = sl["loop"]
            if "start_sec" in kw:
                sl["start_sec"] = float(kw["start_sec"])
                canon_kw["start_sec"] = sl["start_sec"]
            if "end_sec" in kw:
                sl["end_sec"] = float(kw["end_sec"])
                canon_kw["end_sec"] = sl["end_sec"]
            if "label" in kw:
                sl["label"] = str(kw["label"]).strip()
                canon_kw["label"] = sl["label"]
            old_cfg["slices"] = slices
            old_cfg["active_slice"] = sl_idx
            new_cfg = normalize_sampler_config(old_cfg)
            dp["sampler"] = new_cfg
            vp["default_params"] = dp
            res = c.update_node(vid, {"payload": vp})
            canon = format_command("sampler.update_slice", vid, sl_idx, **canon_kw)
            return f"Updated slice {sl_idx + 1} on {voice.name or vid}", res, True, canon

        if v == "sampler.update_config":
            if len(args) < 1:
                raise ValueError(
                    "Usage: sampler.update_config <voice_id> [play_mode=slices|chromatic] [base_pitch=36] [root_pitch=60] [loop_mode=one_shot|gate|loop] [sensitivity=...] [min_slice_ms=...] [active_slice=...]"
                )
            vid = self._resolve_node_ref(args[0])
            voice = self._require_sampler_voice(g, vid)
            vp = voice.payload_copy()
            dp = dict(vp.get("default_params") or {})
            old_cfg = normalize_sampler_config(dp.get("sampler"))
            canon_kw = {}
            if "play_mode" in kw or "mode" in kw:
                old_cfg["play_mode"] = str(kw.get("play_mode", kw.get("mode"))).strip().lower()
                canon_kw["play_mode"] = old_cfg["play_mode"]
            if "base_pitch" in kw:
                old_cfg["base_pitch"] = int(kw["base_pitch"])
                canon_kw["base_pitch"] = old_cfg["base_pitch"]
            if "root_pitch" in kw:
                old_cfg["root_pitch"] = int(kw["root_pitch"])
                canon_kw["root_pitch"] = old_cfg["root_pitch"]
            if "loop_mode" in kw:
                old_cfg["loop_mode"] = str(kw["loop_mode"]).strip().lower()
                canon_kw["loop_mode"] = old_cfg["loop_mode"]
            if "sensitivity" in kw or "sens" in kw:
                old_cfg["sensitivity"] = float(kw.get("sensitivity", kw.get("sens", "0.45")))
                canon_kw["sensitivity"] = old_cfg["sensitivity"]
            if "min_slice_ms" in kw or "min_ms" in kw:
                old_cfg["min_slice_ms"] = float(kw.get("min_slice_ms", kw.get("min_ms", "60")))
                canon_kw["min_slice_ms"] = old_cfg["min_slice_ms"]
            if "active_slice" in kw:
                old_cfg["active_slice"] = int(kw["active_slice"])
                canon_kw["active_slice"] = old_cfg["active_slice"]
            if "polyphony" in kw:
                old_cfg["polyphony"] = int(kw["polyphony"])
                canon_kw["polyphony"] = old_cfg["polyphony"]
            new_cfg = normalize_sampler_config(old_cfg)
            dp["sampler"] = new_cfg
            vp["default_params"] = dp
            res = c.update_node(vid, {"payload": vp})
            canon = format_command("sampler.update_config", vid, **canon_kw)
            return f"Updated sampler config on {voice.name or vid}", res, True, canon

        if v == "sampler.to_phrase":
            if len(args) < 1:
                raise ValueError("Usage: sampler.to_phrase <voice_id> [name=...] [quantize=0]")
            vid = self._resolve_node_ref(args[0])
            voice = self._require_sampler_voice(g, vid)
            dp = voice.payload.get("default_params") or {}
            scfg = normalize_sampler_config(dp.get("sampler"))
            bpm_n = g.get_tag_node("project.bpm")
            bpm = float(bpm_n.as_decimal()) if (bpm_n is not None and bpm_n.kind == "decimal") else 120.0
            ts = str(kw.get("time_sig", "4/4")).strip()
            bpb = beats_per_bar(ts)
            quant = float(kw.get("quantize", "0"))
            notes, length_bars = sampler_slices_to_phrase_notes(scfg, bpm=bpm, beats_per_bar=bpb, quantize_beats=quant)
            pname = (kw.get("name") or f"{voice.name or vid} Chop").strip()
            res = c.create_node(
                {
                    "kind": "phrase",
                    "node_id": kw.get("node_id"),
                    "name": pname,
                    "label": pname,
                    "payload": {
                        "name": pname,
                        "length_bars": length_bars,
                        "notes": notes,
                        "lyrics_text": "",
                        "language": "fi",
                        "time_sig": ts,
                    },
                }
            )
            pid = str(res["node"]["id"])
            res["note_count"] = len(notes)
            self._call_hook("on_node_selected", pid)
            canon = format_command("sampler.to_phrase", vid, name=pname, quantize=quant if quant > 0 else None, node_id=pid)
            return f"Created slice phrase {pname} ({len(notes)} notes)", res, True, canon

        return None

    # --- Take Editor Sample Chopper Verbs (`SPEC-090` / `WRK-098`) ---

    @staticmethod
    def _next_take_slice_name(g: Any, base_name: str, suffix: str = "Slice") -> str:
        clean = (base_name or "Take").strip() or "Take"
        existing = {(n.name or "").strip().lower() for n in g.nodes(kind="realization") if n.name}
        i = 1
        while f"{clean} ({suffix} {i})".lower() in existing:
            i += 1
        return f"{clean} ({suffix} {i})"

    @staticmethod
    def _load_take_pcm(c: StudioApp, g: Any, tid: str) -> tuple[Any, Any, int, float]:
        take = g.get(tid)
        if take.kind != "realization":
            raise TypeError(f"Expected `realization` node, got `{take.kind}` ({tid})")
        sha = str(take.payload.get("audio_sha256") or "").strip()
        if not sha or not c.blob_store.has(sha):
            raise ValueError(f"Take `{tid}` has no audio blob in AudioBlobStore")
        pcm, sr = read_audio_file(c.blob_store.path_for(sha))
        dur_s = float(pcm.shape[0]) / float(max(1, sr))
        return take, pcm, int(sr), dur_s

    @staticmethod
    def _build_take_payload(
        src_payload: Mapping[str, Any],
        sha: str,
        sr: int,
        dur_s: float,
        *,
        section_name: str | None = None,
        op_name: str | None = None,
    ) -> dict[str, Any]:
        dur_d = Decimal(str(round(max(0.001, dur_s), 4)))
        out = dict(src_payload)
        out["audio_sha256"] = sha
        out["sample_rate"] = int(sr)
        out["duration_sec"] = dur_d
        out["lead_in_sec"] = Decimal("0")
        out["core_duration_sec"] = dur_d
        out["tail_sec"] = Decimal("0")
        out.pop("pending", None)
        if section_name is not None:
            out["section_name"] = section_name
        if op_name:
            metrics = dict(out.get("metrics") or {}) if isinstance(out.get("metrics"), Mapping) else {}
            metrics["engine_id"] = op_name
            metrics["model_ref"] = "take_dsp"
            out["metrics"] = metrics
        return out

    @staticmethod
    def _derive_take_child(
        c: StudioApp,
        g: Any,
        *,
        command: str,
        parent_take: Any,
        payload: dict[str, Any],
        params: Mapping[str, Any],
        name: str,
        meta_key: str = "cropped_from",
        extra_inputs: Mapping[str, str] | None = None,
    ) -> tuple[Any, dict[str, Any]]:
        meta = {**(dict(parent_take.metadata) if isinstance(parent_take.metadata, dict) else {}), meta_key: parent_take.id}
        in_map: dict[str, str] = {"take": parent_take.id}
        if extra_inputs:
            in_map.update(extra_inputs)
        with c._lock:
            node = g.derive(
                command,
                inputs=in_map,
                kind="realization",
                payload=payload,
                output_key="audio",
                params=params,
                name=name,
                label=name,
                metadata=meta,
            )
            c._save()
            res = {"node": c._serialize_node(node), "state": c.get_state()}
        return node, res

    def _dispatch_take_ops(
        self,
        cmd: ParsedCommand,
        v: str,
        args: tuple[str, ...],
        kw: dict[str, str],
        c: StudioApp,
        g: Any,
    ) -> tuple[str, dict[str, Any], bool, str] | None:
        if v in ("take.trim", "take.trim_silence"):
            if len(args) < 1:
                raise ValueError(
                    "Usage: take.trim <take_id> start=<sec> end=<sec> [fade_ms=5] [as_new=auto|true|false]"
                    if v == "take.trim"
                    else "Usage: take.trim_silence <take_id> [threshold_db=-42] [pad_ms=15] [fade_ms=5] [as_new=auto|true|false]"
                )
            tid = self._resolve_node_ref(args[0])
            take, pcm, sr, dur_s = self._load_take_pcm(c, g, tid)
            fade_ms = max(0.0, float(kw.get("fade_ms", "5")))
            if v == "take.trim_silence":
                thresh_db = float(kw.get("threshold_db", "-42"))
                pad_ms = float(kw.get("pad_ms", "15"))
                s0, s1 = detect_silence_bounds(pcm, sr, threshold_db=thresh_db, pad_ms=pad_ms)
                d_params = {"threshold_db": str(round(thresh_db, 4)), "pad_ms": str(round(pad_ms, 4)), "fade_ms": str(round(fade_ms, 4))}
            else:
                s0 = float(kw.get("start", args[1] if len(args) >= 2 else "0"))
                s1 = float(kw.get("end", args[2] if len(args) >= 3 else str(dur_s)))
                d_params = {"start": str(round(s0, 4)), "end": str(round(s1, 4)), "fade_ms": str(round(fade_ms, 4))}
            raw_new = str(kw.get("as_new", "auto")).strip().lower()
            if raw_new == "auto":
                make_new = not take.is_editable
            else:
                make_new = _as_bool(raw_new, False)
                if not make_new and not take.is_editable:
                    raise ValueError(f"Take `{tid}` is derived/immutable — thaw first to edit in-place, or omit `as_new=false` to derive a live DAG child")
            sliced = trim_audio_buffer(pcm, sr, start_sec=s0, end_sec=s1, fade_ms=fade_ms)
            new_dur = float(sliced.shape[0]) / float(sr)
            new_sha, _ = c.blob_store.put_audio(sliced, sr)
            base_name = str(take.name or take.label or take.id).strip()
            if make_new:
                sname = str(kw.get("name") or self._next_take_slice_name(g, base_name, "Slice")).strip()
                pl = self._build_take_payload(take.payload, new_sha, sr, new_dur, section_name=sname, op_name=v)
                dnode, res = self._derive_take_child(c, g, command=v, parent_take=take, payload=pl, params=d_params, name=sname, meta_key="cropped_from")
                self._call_hook("on_node_selected", dnode.id)
                canon = format_command(v, tid, start=round(s0, 4), end=round(s1, 4), fade_ms=fade_ms, as_new=True, name=dnode.name or sname) if v == "take.trim" else format_command(v, tid, threshold_db=thresh_db, pad_ms=pad_ms, fade_ms=fade_ms, as_new=True, name=dnode.name or sname)
                return f"Derived slice `{dnode.name or sname}` ({new_dur:.2f}s)", res, True, canon
            pl = self._build_take_payload(take.payload, new_sha, sr, new_dur)
            res = c.update_node(tid, {"payload": pl})
            canon = format_command("take.trim", tid, start=round(s0, 4), end=round(s1, 4), fade_ms=fade_ms)
            return f"Cropped `{base_name}` to {s0:.2f}s–{s1:.2f}s ({new_dur:.2f}s)", res, True, canon

        if v == "take.split":
            if len(args) < 1:
                raise ValueError("Usage: take.split <take_id> at=<sec> [fade_ms=5]")
            tid = self._resolve_node_ref(args[0])
            take, pcm, sr, dur_s = self._load_take_pcm(c, g, tid)
            at_sec = float(kw.get("at", args[1] if len(args) >= 2 else str(dur_s * 0.5)))
            fade_ms = max(0.0, float(kw.get("fade_ms", "5")))
            if not (MIN_TAKE_SLICE_SEC <= at_sec <= dur_s - MIN_TAKE_SLICE_SEC):
                raise ValueError(
                    f"Split point {at_sec:.3f}s must lie inside [{MIN_TAKE_SLICE_SEC:.2f}s .. {dur_s - MIN_TAKE_SLICE_SEC:.2f}s]"
                )
            left_pcm = trim_audio_buffer(pcm, sr, start_sec=0.0, end_sec=at_sec, fade_ms=fade_ms)
            right_pcm = trim_audio_buffer(pcm, sr, start_sec=at_sec, end_sec=dur_s, fade_ms=fade_ms)
            l_sha, _ = c.blob_store.put_audio(left_pcm, sr)
            r_sha, _ = c.blob_store.put_audio(right_pcm, sr)
            l_dur = float(left_pcm.shape[0]) / float(sr)
            r_dur = float(right_pcm.shape[0]) / float(sr)
            base_name = str(take.name or take.label or take.id).strip()
            existing_names = {(n.name or "").strip().lower() for n in g.nodes(kind="realization") if n.name}
            i_pt = 1
            while f"{base_name} (Pt {i_pt})".lower() in existing_names:
                i_pt += 1
            l_name = f"{base_name} (Pt {i_pt})"
            j_pt = i_pt + 1
            while f"{base_name} (Pt {j_pt})".lower() in existing_names:
                j_pt += 1
            r_name = f"{base_name} (Pt {j_pt})"
            l_meta = {**(dict(take.metadata) if isinstance(take.metadata, dict) else {}), "cropped_from": take.id}
            with c._lock:
                derived_map = g.derive_many(
                    "take.split",
                    inputs={"take": take.id},
                    outputs={
                        "left": ("realization", self._build_take_payload(take.payload, l_sha, sr, l_dur, section_name=l_name, op_name="take.split")),
                        "right": ("realization", self._build_take_payload(take.payload, r_sha, sr, r_dur, section_name=r_name, op_name="take.split")),
                    },
                    params={"at": str(round(at_sec, 4)), "fade_ms": str(round(fade_ms, 4))},
                    names={"left": l_name, "right": r_name},
                    labels={"left": l_name, "right": r_name},
                    metadata_by_key={"left": l_meta, "right": dict(l_meta)},
                )
                l_node = derived_map["left"]
                r_node = derived_map["right"]
                c._save()
                res = {
                    "left_node": c._serialize_node(l_node),
                    "right_node": c._serialize_node(r_node),
                    "node": c._serialize_node(r_node),
                    "state": c.get_state(),
                }
            self._call_hook("on_node_selected", r_node.id)
            canon = format_command("take.split", tid, at=round(at_sec, 4), fade_ms=fade_ms)
            return f"Split `{base_name}` @ {at_sec:.2f}s → `{l_node.name or l_name}` ({l_dur:.2f}s) + `{r_node.name or r_name}` ({r_dur:.2f}s)", res, True, canon

        if v == "take.normalize":
            if len(args) < 1:
                raise ValueError("Usage: take.normalize <take_id> [peak_db=-1.0] [as_new=auto|true|false]")
            tid = self._resolve_node_ref(args[0])
            take, pcm, sr, dur_s = self._load_take_pcm(c, g, tid)
            peak_db = float(kw.get("peak_db", "-1.0"))
            raw_new = str(kw.get("as_new", "auto")).strip().lower()
            make_new = (not take.is_editable) if raw_new == "auto" else _as_bool(raw_new, False)
            if not make_new and not take.is_editable:
                raise ValueError(f"Take `{tid}` is derived/immutable — thaw first to edit in-place, or omit `as_new=false` to derive a live DAG child")
            norm_pcm = normalize_audio_buffer(pcm, target_peak_db=peak_db)
            new_sha, _ = c.blob_store.put_audio(norm_pcm, sr)
            base_name = str(take.name or take.label or take.id).strip()
            if make_new:
                nname = str(kw.get("name") or self._next_take_slice_name(g, base_name, "Norm")).strip()
                pl = self._build_take_payload(take.payload, new_sha, sr, dur_s, section_name=nname, op_name="take.normalize")
                dnode, res = self._derive_take_child(
                    c, g, command="take.normalize", parent_take=take, payload=pl,
                    params={"peak_db": str(round(peak_db, 4))}, name=nname, meta_key="cropped_from",
                )
                self._call_hook("on_node_selected", dnode.id)
                return f"Derived normalized `{dnode.name or nname}` ({peak_db:g} dBFS)", res, True, format_command("take.normalize", tid, peak_db=peak_db, as_new=True)
            pl = self._build_take_payload(take.payload, new_sha, sr, dur_s)
            res = c.update_node(tid, {"payload": pl})
            return f"Normalized `{base_name}` to {peak_db:g} dBFS", res, True, format_command("take.normalize", tid, peak_db=peak_db)

        if v == "take.denoise":
            if len(args) < 1:
                raise ValueError("Usage: take.denoise <take_id> [hpf_hz=140] [strength=0.80] [as_new=auto|true|false]")
            tid = self._resolve_node_ref(args[0])
            take, pcm, sr, dur_s = self._load_take_pcm(c, g, tid)
            hpf_hz = float(kw.get("hpf_hz", kw.get("hpf", "140")))
            strength = float(kw.get("strength", kw.get("amount", "0.80")))
            raw_new = str(kw.get("as_new", "auto")).strip().lower()
            make_new = (not take.is_editable) if raw_new == "auto" else _as_bool(raw_new, False)
            if not make_new and not take.is_editable:
                raise ValueError(f"Take `{tid}` is derived/immutable — thaw first to edit in-place, or omit `as_new=false` to derive a live DAG child")
            clean_pcm = denoise_audio_buffer(pcm, sr, hpf_hz=hpf_hz, strength=strength)
            new_sha, _ = c.blob_store.put_audio(clean_pcm, sr)
            base_name = str(take.name or take.label or take.id).strip()
            if make_new:
                nname = str(kw.get("name") or self._next_take_slice_name(g, base_name, "Clean")).strip()
                pl = self._build_take_payload(take.payload, new_sha, sr, dur_s, section_name=nname, op_name="take.denoise")
                dnode, res = self._derive_take_child(
                    c, g, command="take.denoise", parent_take=take, payload=pl,
                    params={"hpf_hz": str(round(hpf_hz, 4)), "strength": str(round(strength, 4))},
                    name=nname, meta_key="cropped_from",
                )
                self._call_hook("on_node_selected", dnode.id)
                return (
                    f"Derived denoised `{dnode.name or nname}` (HPF {hpf_hz:g} Hz, {int(round(strength * 100))}%)",
                    res,
                    True,
                    format_command("take.denoise", tid, hpf_hz=hpf_hz, strength=strength, as_new=True),
                )
            pl = self._build_take_payload(take.payload, new_sha, sr, dur_s)
            res = c.update_node(tid, {"payload": pl})
            return (
                f"Denoised `{base_name}` (HPF {hpf_hz:g} Hz, {int(round(strength * 100))}%)",
                res,
                True,
                format_command("take.denoise", tid, hpf_hz=hpf_hz, strength=strength),
            )

        if v == "take.reverse":
            if len(args) < 1:
                raise ValueError("Usage: take.reverse <take_id> [fade_ms=5] [as_new=auto|true|false] [name=...]")
            tid = self._resolve_node_ref(args[0])
            take, pcm, sr, dur_s = self._load_take_pcm(c, g, tid)
            fade_ms = max(0.0, float(kw.get("fade_ms", "5")))
            raw_new = str(kw.get("as_new", "auto")).strip().lower()
            make_new = (not take.is_editable) if raw_new == "auto" else _as_bool(raw_new, False)
            if not make_new and not take.is_editable:
                raise ValueError(f"Take `{tid}` is derived/immutable — thaw first to edit in-place, or omit `as_new=false` to derive a live DAG child")
            rev_pcm = reverse_audio_buffer(pcm, sr, fade_ms=fade_ms)
            new_sha, _ = c.blob_store.put_audio(rev_pcm, sr)
            base_name = str(take.name or take.label or take.id).strip()
            if make_new:
                rname = str(kw.get("name") or self._next_take_slice_name(g, base_name, "Rev")).strip()
                pl = self._build_take_payload(take.payload, new_sha, sr, dur_s, section_name=rname, op_name="take.reverse")
                dnode, res = self._derive_take_child(
                    c, g, command="take.reverse", parent_take=take, payload=pl,
                    params={"fade_ms": str(round(fade_ms, 4))}, name=rname, meta_key="reversed_from",
                )
                self._call_hook("on_node_selected", dnode.id)
                return (
                    f"Derived reversed `{dnode.name or rname}` ({dur_s:.2f}s)",
                    res,
                    True,
                    format_command("take.reverse", tid, fade_ms=fade_ms, as_new=True, name=dnode.name or rname),
                )
            pl = self._build_take_payload(take.payload, new_sha, sr, dur_s)
            res = c.update_node(tid, {"payload": pl})
            return (
                f"Reversed `{base_name}` ({dur_s:.2f}s)",
                res,
                True,
                format_command("take.reverse", tid, fade_ms=fade_ms),
            )

        if v == "take.stretch":
            if len(args) < 1:
                raise ValueError(
                    "Usage: take.stretch <take_id> [rate=1.0] [semitones=0] [mode=pv|wsola|tape] "
                    "[fit_bars=<float>] [src_bpm=<float>] [follow_bpm=auto|true|false] [fade_ms=5] [as_new=auto|true|false]"
                )
            tid = self._resolve_node_ref(args[0])
            take, pcm, sr, dur_s = self._load_take_pcm(c, g, tid)
            mode = str(kw.get("mode", "pv")).strip().lower()
            if mode not in STRETCH_MODES:
                raise ValueError(f"Unsupported stretch mode `{mode}` (expected pv, wsola, or tape)")
            semitones = float(kw.get("semitones", kw.get("pitch", "0")))
            fade_ms = max(0.0, float(kw.get("fade_ms", "5")))

            bpm_node = g.get_tag_node("project.bpm")
            proj_bpm = float(bpm_node.as_decimal()) if (bpm_node is not None and bpm_node.kind == "decimal") else 120.0
            arr_tr = g.get_tag_node("project.arrangement") or (g.nodes(kind="track")[0] if g.nodes(kind="track") else None)
            ts_str = str(kw.get("time_sig") or (arr_tr.payload.get("time_sig") if arr_tr is not None else "4/4") or "4/4")
            bpb = float(beats_per_bar(ts_str))

            fit_bars = float(kw["fit_bars"]) if "fit_bars" in kw and str(kw["fit_bars"]).strip() else None
            src_bpm = float(kw["src_bpm"]) if "src_bpm" in kw and str(kw["src_bpm"]).strip() else None
            if fit_bars is not None:
                if not (fit_bars > 0.0):
                    raise ValueError(f"fit_bars must be > 0, got {fit_bars}")
                target_sec = fit_bars * bpb * (60.0 / max(20.0, proj_bpm))
                rate = dur_s / max(0.02, target_sec)
            elif src_bpm is not None:
                if not (src_bpm > 0.0):
                    raise ValueError(f"src_bpm must be > 0, got {src_bpm}")
                rate = proj_bpm / src_bpm
            else:
                rate = float(kw.get("rate", "1.0"))

            raw_fbpm = str(kw.get("follow_bpm", "auto")).strip().lower()
            link_bpm = (bpm_node is not None) and (
                ((fit_bars is not None) or (src_bpm is not None)) if raw_fbpm == "auto" else _as_bool(raw_fbpm, False)
            )
            raw_new = str(kw.get("as_new", "auto")).strip().lower()
            make_new = ((not take.is_editable) or link_bpm) if raw_new == "auto" else _as_bool(raw_new, False)
            if not make_new and not take.is_editable:
                raise ValueError(f"Take `{tid}` is derived/immutable — thaw first to edit in-place, or omit `as_new=false` to derive a live DAG child")

            st_pcm = stretch_audio_buffer(pcm, sr, rate=rate, semitones=semitones, mode=mode, fade_ms=fade_ms)
            new_sha, _ = c.blob_store.put_audio(st_pcm, sr)
            new_dur = float(st_pcm.shape[0]) / float(sr)
            base_name = str(take.name or take.label or take.id).strip()
            tag_parts: list[str] = []
            if fit_bars is not None:
                tag_parts.append(f"{fit_bars:g}b@{proj_bpm:g}")
            elif src_bpm is not None:
                tag_parts.append(f"{src_bpm:g}→{proj_bpm:g}")
            elif abs(rate - 1.0) >= 1e-3:
                tag_parts.append(f"{rate:.2f}x")
            if abs(semitones) >= 1e-3:
                tag_parts.append(f"{semitones:+g}st")
            suffix = " ".join(tag_parts) if tag_parts else "Stretch"

            if make_new:
                sname = str(kw.get("name") or self._next_take_slice_name(g, base_name, suffix)).strip()
                pl = self._build_take_payload(take.payload, new_sha, sr, new_dur, section_name=sname, op_name="take.stretch")
                d_params: dict[str, Any] = {
                    "rate": str(round(rate, 6)),
                    "semitones": str(round(semitones, 4)),
                    "mode": mode,
                    "fade_ms": str(round(fade_ms, 4)),
                }
                if fit_bars is not None:
                    d_params["fit_bars"] = str(round(fit_bars, 4))
                    d_params["time_sig"] = ts_str
                if src_bpm is not None:
                    d_params["src_bpm"] = str(round(src_bpm, 4))
                extra_in = {"bpm": bpm_node.id} if (link_bpm and bpm_node is not None) else None
                dnode, res = self._derive_take_child(
                    c, g, command="take.stretch", parent_take=take, payload=pl,
                    params=d_params, name=sname, meta_key="stretched_from", extra_inputs=extra_in,
                )
                self._call_hook("on_node_selected", dnode.id)
                canon_kw: dict[str, Any] = {"mode": mode, "semitones": round(semitones, 3), "fade_ms": fade_ms, "as_new": True}
                if fit_bars is not None:
                    canon_kw["fit_bars"] = round(fit_bars, 4)
                elif src_bpm is not None:
                    canon_kw["src_bpm"] = round(src_bpm, 4)
                else:
                    canon_kw["rate"] = round(rate, 4)
                return (
                    f"Derived stretched `{dnode.name or sname}` ({new_dur:.2f}s · {mode.upper()})",
                    res,
                    True,
                    format_command("take.stretch", tid, **canon_kw),
                )
            pl = self._build_take_payload(take.payload, new_sha, sr, new_dur)
            res = c.update_node(tid, {"payload": pl})
            return (
                f"Stretched `{base_name}` → {new_dur:.2f}s ({rate:.2f}x, {semitones:+g} st, {mode.upper()})",
                res,
                True,
                format_command("take.stretch", tid, rate=round(rate, 4), semitones=round(semitones, 3), mode=mode, fade_ms=fade_ms),
            )

        return None
