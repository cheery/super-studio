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
from engine.audio_io import read_audio_file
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
