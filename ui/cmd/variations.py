"""CommandBus handlers for Anti-Loop Creative Variation Flow (`SPEC-051` / `WRK-059`).

Verbs:
  - `track.fork_clip <track_id> <clip_id> [place=replace|after] [open=true]`
  - `track.continue_clip <track_id> <clip_id> [bars=<same>] [open=true]`
  - `phrase.continue <phrase_id> [bars=<same>] [open=true]`
  - `track.split_clip <track_id> <clip_id> [beat=<auto>]`
  - `track.quick_var_clip <track_id> <clip_id> mode=<oct_up|oct_down|thin> [async=true|false]`
"""
from __future__ import annotations

import copy
import math
import re

from core import (
    ImmutableNodeError,
    beats_per_bar,
    split_track_clip_payload,
    thin_phrase_notes,
)
from .shared import *  # noqa: F401,F403

_VAR_SUFFIX_RE = re.compile(r"\s*\((?:var|cont)\s+\d+\)\s*$", re.IGNORECASE)


def _next_numbered_name(graph: Any, base_name: str, tag: str) -> str:
    root = _VAR_SUFFIX_RE.sub("", str(base_name or "Phrase").strip()) or "Phrase"
    existing = {str(n.name or n.payload.get("name") or "") for n in graph.nodes(kind="phrase")}
    idx = 2
    while True:
        cand = f"{root} ({tag} {idx})"
        if cand not in existing:
            return cand
        idx += 1


def _resolve_clip_phrase_recipe(graph: Any, clip: Mapping[str, Any]) -> tuple[Any, Any, Any, int, str, str | None, str | None]:
    """Return `(take_node, phrase_node, voice_node, seed_val, engine_id, bpm_id, key_id)` or raise `ValueError`."""
    src_id = str(clip.get("source_node_id") or clip.get("realization_id") or "")
    if not src_id or src_id not in graph:
        raise ValueError(f"Clip `{clip.get('clip_id', '')}` points to missing source `{src_id}`")
    take = graph.get(src_id)
    if take.kind != "realization":
        raise ValueError(f"Clip `{clip.get('clip_id', '')}` is a `{take.kind}` clip — only phrase-rendered takes can be forked")
    if not take.is_derived or not isinstance(take.origin, Derivation):
        raise ValueError(f"Take `{take.id}` is a raw/audio recording with no upstream phrase to fork")
    inps = take.origin.inputs
    p_ids = inps.get("phrase") or ()
    v_ids = inps.get("voice") or ()
    if not p_ids or p_ids[0] not in graph:
        raise ValueError(f"Take `{take.id}` has no upstream `phrase` node to fork")
    if not v_ids or v_ids[0] not in graph:
        raise ValueError(f"Take `{take.id}` has no upstream `voice` node")
    phrase = graph.get(p_ids[0])
    voice = graph.get(v_ids[0])
    if phrase.kind != "phrase" or voice.kind != "voice":
        raise ValueError(f"Take `{take.id}` upstream inputs must be (phrase, voice)")
    seed_val = 42
    if inps.get("seed") and inps["seed"][0] in graph:
        sn = graph.get(inps["seed"][0])
        if sn.kind == "decimal":
            seed_val = int(sn.as_decimal())
    cmd_s = str(take.origin.command or "")
    engine_id = cmd_s[len("audio.render.") :] if cmd_s.startswith("audio.render.") else str(voice.payload.get("engine_id") or "guide_synth")
    bpm_id = inps["bpm"][0] if (inps.get("bpm") and inps["bpm"][0] in graph) else None
    key_id = inps["key"][0] if (inps.get("key") and inps["key"][0] in graph) else None
    return take, phrase, voice, seed_val, engine_id, bpm_id, key_id


def _project_bpm(graph: Any) -> float:
    bn = graph.get_tag_node("project.bpm")
    if bn is not None and bn.kind == "decimal":
        return max(20.0, float(bn.as_decimal()))
    return 120.0


def _clip_core_beats(clip: Mapping[str, Any], take_node: Any, bpm: float) -> float:
    spb = 60.0 / max(20.0, bpm)
    trim_s = float(Decimal(str(clip.get("trim_start_sec", "0"))))
    if clip.get("trim_end_sec") is not None:
        dur_s = max(0.05, float(Decimal(str(clip["trim_end_sec"]))) - trim_s)
    else:
        core_raw = take_node.payload.get("core_duration_sec")
        dur_raw = take_node.payload.get("duration_sec", "4")
        total_s = float(Decimal(str(core_raw if core_raw is not None else dur_raw)))
        dur_s = max(0.05, total_s - trim_s)
    return max(0.25, round((dur_s / spb) * 4.0) / 4.0)


def _collapse_undo(graph: Any, depth_before: int) -> None:
    while len(graph._undo_stack) > depth_before + 1:
        graph._undo_stack.pop()


def _copy_phrase_metadata_for_link(orig_phrase: Any) -> dict[str, Any]:
    meta: dict[str, Any] = {"prev_phrase_id": orig_phrase.id}
    for k in ("mask_phrase_id", "mask_enforce", "rhythm_grid"):
        if k in orig_phrase.metadata:
            meta[k] = copy.deepcopy(orig_phrase.metadata[k])
    return meta


def _unique_clip_id(clips: Sequence[Mapping[str, Any]], suffix: str) -> str:
    existing = {str(c.get("clip_id", "")) for c in clips}
    idx = len(clips) + 1
    while True:
        cand = f"clip_{idx}_{suffix}"
        if cand not in existing:
            return cand
        idx += 1


class CmdVariationsMixin:
    def _dispatch_variations(
        self,
        cmd: ParsedCommand,
        v: str,
        args: tuple[str, ...],
        kw: dict[str, str],
        c: StudioApp,
        g: Any,
    ) -> tuple[str, dict[str, Any], bool, str] | None:
        if v == "track.fork_clip":
            if len(args) < 2:
                raise ValueError("Usage: track.fork_clip <track_id> <clip_id> [place=replace|after] [open=true|false]")
            tid = self._resolve_node_ref(args[0])
            cid = str(args[1]).strip()
            place = str(kw.get("place", "replace")).strip().lower()
            if place not in ("replace", "after"):
                raise ValueError(f"`place` must be `replace` or `after`, got `{place}`")
            open_ed = _as_bool(kw.get("open"), True)

            tr = g.get(tid)
            if tr.kind != "track":
                raise TypeError(f"Expected `track` node, got `{tr.kind}` ({tid})")
            if not tr.is_editable:
                raise ImmutableNodeError(f"Derived track `{tid}` is immutable; Thaw a copy before forking clips")
            tp = tr.payload_copy()
            clips = [dict(cl) for cl in (tp.get("clips") or [])]
            c_idx = next((i for i, cl in enumerate(clips) if str(cl.get("clip_id")) == cid), -1)
            if c_idx < 0:
                raise LookupError(f"Clip `{cid}` not found on track `{tid}`")
            cl = clips[c_idx]
            take, orig_phrase, voice, seed_val, engine_id, bpm_id, key_id = _resolve_clip_phrase_recipe(g, cl)

            undo_before = len(g._undo_stack)
            var_name = _next_numbered_name(g, orig_phrase.name or orig_phrase.payload.get("name") or orig_phrase.id, "var")
            p_pl = orig_phrase.payload_copy()
            p_pl["name"] = var_name
            forked_phrase = g.create_node(
                "phrase",
                p_pl,
                name=var_name,
                label=var_name,
                metadata=_copy_phrase_metadata_for_link(orig_phrase),
            )
            new_seed_val = seed_val + 1
            seed_node = g.create_node(
                "decimal",
                {"value": Decimal(str(new_seed_val)), "unit": "seed"},
                name="",
                label=f"Seed ({new_seed_val})",
            )
            # Clone take payload onto a fresh derived realization linked to `forked_phrase` so
            # playback works immediately, and editing any note marks ONLY this clip's take stale!
            new_inputs = dict(take.origin.inputs)
            new_inputs["phrase"] = (forked_phrase.id,)
            new_inputs["voice"] = (voice.id,)
            new_inputs["seed"] = (seed_node.id,)
            if bpm_id:
                new_inputs["bpm"] = (bpm_id,)
            if key_id:
                new_inputs["key"] = (key_id,)
            new_take_pl = take.payload_copy()
            new_take_pl["pending"] = False
            new_take = g.derive(
                take.origin.command,
                inputs={k: (vals[0] if len(vals) == 1 else list(vals)) for k, vals in new_inputs.items()},
                kind="realization",
                payload=new_take_pl,
                output_key=take.origin.output_key,
                params=dict(take.origin.params),
                name=f"{var_name} × {voice.name or voice.id}",
                label=var_name,
            )

            bpm = _project_bpm(g)
            if place == "replace":
                cl["source_node_id"] = new_take.id
                cl["realization_id"] = new_take.id
                cl["label"] = var_name
                clips[c_idx] = cl
                out_clip_id = cid
            else:
                sb = float(Decimal(str(cl.get("start_beat", "0"))))
                core_b = _clip_core_beats(cl, take, bpm)
                next_beat = round((sb + core_b) * 4.0) / 4.0
                out_clip_id = _unique_clip_id(clips, new_take.id[-4:])
                new_cl = {
                    "clip_id": out_clip_id,
                    "source_node_id": new_take.id,
                    "realization_id": new_take.id,
                    "lane_id": str(cl.get("lane_id") or ""),
                    "channel": str(cl.get("channel") or "piano"),
                    "start_beat": Decimal(str(next_beat)),
                    "gain_db": cl.get("gain_db", Decimal("0")),
                    "trim_start_sec": Decimal("0"),
                    "label": var_name,
                }
                clips.append(new_cl)
                bpb = beats_per_bar(str(tp.get("time_sig") or "4/4"))
                needed_bars = int(math.ceil((next_beat + core_b) / max(1.0, bpb)))
                if needed_bars > int(Decimal(str(tp.get("length_bars", "8")))):
                    tp["length_bars"] = Decimal(str(needed_bars))

            tp["clips"] = clips
            g.update_node(tid, payload=tp)
            _collapse_undo(g, undo_before)
            c._save()

            data = {
                "track_id": tid,
                "clip_id": out_clip_id,
                "phrase_id": forked_phrase.id,
                "realization_id": new_take.id,
                "voice_id": voice.id,
                "place": place,
                "node": forked_phrase.to_dict(),
            }
            if open_ed:
                self._call_hook("on_variation_ready", data)
            canon = format_command("track.fork_clip", tid, cid, place=place, open=open_ed)
            return f"Forked variation `{var_name}` ({place})", data, True, canon

        if v == "track.continue_clip":
            if len(args) < 2:
                raise ValueError("Usage: track.continue_clip <track_id> <clip_id> [bars=<same>] [open=true|false]")
            tid = self._resolve_node_ref(args[0])
            cid = str(args[1]).strip()
            open_ed = _as_bool(kw.get("open"), True)

            tr = g.get(tid)
            if tr.kind != "track":
                raise TypeError(f"Expected `track` node, got `{tr.kind}` ({tid})")
            if not tr.is_editable:
                raise ImmutableNodeError(f"Derived track `{tid}` is immutable; Thaw a copy before adding continuations")
            tp = tr.payload_copy()
            clips = [dict(cl) for cl in (tp.get("clips") or [])]
            cl = next((x for x in clips if str(x.get("clip_id")) == cid), None)
            if cl is None:
                raise LookupError(f"Clip `{cid}` not found on track `{tid}`")
            take, orig_phrase, voice, seed_val, engine_id, bpm_id, key_id = _resolve_clip_phrase_recipe(g, cl)

            undo_before = len(g._undo_stack)
            bars_val = Decimal(str(kw["bars"])) if kw.get("bars") else Decimal(str(orig_phrase.payload.get("length_bars", "4")))
            cont_name = _next_numbered_name(g, orig_phrase.name or orig_phrase.payload.get("name") or orig_phrase.id, "cont")
            new_p_pl: dict[str, Any] = {
                "name": cont_name,
                "length_bars": bars_val,
                "notes": [],
                "lyrics_text": "",
                "language": str(orig_phrase.payload.get("language", "")),
            }
            if orig_phrase.payload.get("time_sig"):
                new_p_pl["time_sig"] = orig_phrase.payload["time_sig"]
            cont_phrase = g.create_node(
                "phrase",
                new_p_pl,
                name=cont_name,
                label=cont_name,
                metadata=_copy_phrase_metadata_for_link(orig_phrase),
            )

            placed_take_id: str | None = None
            out_clip_id: str | None = None
            # For instrumental voices, pre-wire a pending placeholder take right after `cid` on the Track!
            if str(voice.payload.get("role", "instrument")) != "vocal":
                seed_node = g.create_node(
                    "decimal",
                    {"value": Decimal(str(seed_val + 1)), "unit": "seed"},
                    name="",
                    label=f"Seed ({seed_val + 1})",
                )
                try:
                    ph_take, _ = c.runner.prepare_realization_placeholder(
                        g,
                        cont_phrase.id,
                        voice.id,
                        bpm_node_id=bpm_id,
                        key_node_id=key_id,
                        seed_node_id=seed_node.id,
                        engine_id=engine_id,
                        name=f"{cont_name} × {voice.name or voice.id}",
                        label=cont_name,
                    )
                    placed_take_id = ph_take.id
                    bpm = _project_bpm(g)
                    sb = float(Decimal(str(cl.get("start_beat", "0"))))
                    core_b = _clip_core_beats(cl, take, bpm)
                    next_beat = round((sb + core_b) * 4.0) / 4.0
                    out_clip_id = _unique_clip_id(clips, ph_take.id[-4:])
                    clips.append(
                        {
                            "clip_id": out_clip_id,
                            "source_node_id": ph_take.id,
                            "realization_id": ph_take.id,
                            "lane_id": str(cl.get("lane_id") or ""),
                            "channel": str(cl.get("channel") or "piano"),
                            "start_beat": Decimal(str(next_beat)),
                            "gain_db": cl.get("gain_db", Decimal("0")),
                            "trim_start_sec": Decimal("0"),
                            "label": cont_name,
                        }
                    )
                    bpb = beats_per_bar(str(tp.get("time_sig") or "4/4"))
                    needed_bars = int(math.ceil((next_beat + float(bars_val) * bpb) / max(1.0, bpb)))
                    if needed_bars > int(Decimal(str(tp.get("length_bars", "8")))):
                        tp["length_bars"] = Decimal(str(needed_bars))
                    tp["clips"] = clips
                    g.update_node(tid, payload=tp)
                except Exception:
                    placed_take_id = None
                    out_clip_id = None

            _collapse_undo(g, undo_before)
            c._save()
            data = {
                "track_id": tid,
                "clip_id": out_clip_id,
                "phrase_id": cont_phrase.id,
                "realization_id": placed_take_id,
                "voice_id": voice.id,
                "prev_phrase_id": orig_phrase.id,
                "node": cont_phrase.to_dict(),
            }
            if open_ed:
                self._call_hook("on_variation_ready", data)
            canon = format_command("track.continue_clip", tid, cid, bars=str(bars_val), open=open_ed)
            return f"Created continuation `{cont_name}`", data, True, canon

        if v == "phrase.continue":
            if len(args) < 1:
                raise ValueError("Usage: phrase.continue <phrase_id> [bars=<same>] [open=true|false]")
            pid = self._resolve_node_ref(args[0])
            orig_phrase = g.get(pid)
            if orig_phrase.kind != "phrase":
                raise TypeError(f"Expected `phrase` node, got `{orig_phrase.kind}` ({pid})")
            open_ed = _as_bool(kw.get("open"), True)
            bars_val = Decimal(str(kw["bars"])) if kw.get("bars") else Decimal(str(orig_phrase.payload.get("length_bars", "4")))
            cont_name = _next_numbered_name(g, orig_phrase.name or orig_phrase.payload.get("name") or orig_phrase.id, "cont")
            new_p_pl: dict[str, Any] = {
                "name": cont_name,
                "length_bars": bars_val,
                "notes": [],
                "lyrics_text": "",
                "language": str(orig_phrase.payload.get("language", "")),
            }
            if orig_phrase.payload.get("time_sig"):
                new_p_pl["time_sig"] = orig_phrase.payload["time_sig"]
            cont_phrase = g.create_node(
                "phrase",
                new_p_pl,
                name=cont_name,
                label=cont_name,
                metadata=_copy_phrase_metadata_for_link(orig_phrase),
            )
            c._save()
            data = {
                "phrase_id": cont_phrase.id,
                "prev_phrase_id": orig_phrase.id,
                "node": cont_phrase.to_dict(),
            }
            if open_ed:
                self._call_hook("on_variation_ready", data)
            canon = format_command("phrase.continue", pid, bars=str(bars_val), open=open_ed)
            return f"Created continuation `{cont_name}`", data, True, canon

        if v == "track.split_clip":
            if len(args) < 2:
                raise ValueError("Usage: track.split_clip <track_id> <clip_id> [beat=<auto>]")
            tid = self._resolve_node_ref(args[0])
            cid = str(args[1]).strip()
            tr = g.get(tid)
            if tr.kind != "track":
                raise TypeError(f"Expected `track` node, got `{tr.kind}` ({tid})")
            if not tr.is_editable:
                raise ImmutableNodeError(f"Derived track `{tid}` is immutable; Thaw a copy before splitting clips")
            tp = tr.payload_copy()
            cl = next((x for x in (tp.get("clips") or []) if str(x.get("clip_id")) == cid), None)
            if cl is None:
                raise LookupError(f"Clip `{cid}` not found on track `{tid}`")
            src_id = str(cl.get("source_node_id") or cl.get("realization_id") or "")
            bpm = _project_bpm(g)
            spb = 60.0 / bpm
            if src_id in g and g.get(src_id).kind == "realization":
                rn = g.get(src_id)
                src_dur_s = float(Decimal(str(rn.payload.get("duration_sec", "4"))))
                core_b = _clip_core_beats(cl, rn, bpm)
            elif src_id in g and g.get(src_id).kind == "phrase":
                pn = g.get(src_id)
                bpb = beats_per_bar(str(pn.payload.get("time_sig") or tr.payload.get("time_sig") or "4/4"))
                bars = max(0.25, float(Decimal(str(pn.payload.get("length_bars", "4")))))
                core_b = max(0.25, bars * bpb)
                src_dur_s = core_b * spb
            elif src_id in g and g.get(src_id).kind == "track":
                sub_tr = g.get(src_id)
                sub_bpb = beats_per_bar(str(sub_tr.payload.get("time_sig") or "4/4"))
                max_end = sub_bpb * 4.0
                for scl in sub_tr.payload.get("clips") or ():
                    max_end = max(max_end, float(Decimal(str(scl.get("start_beat", "0")))) + sub_bpb)
                core_b = max(0.25, max_end)
                src_dur_s = core_b * spb
            else:
                src_dur_s = 4.0 * spb
                core_b = 4.0

            sb = float(Decimal(str(cl.get("start_beat", "0"))))
            if kw.get("beat") is not None:
                split_beat = float(kw["beat"])
            else:
                split_beat = round((sb + core_b * 0.5) * 2.0) / 2.0

            xf_s = float(kw["crossfade"]) if kw.get("crossfade") is not None else 0.010
            if xf_s < 0.0 or xf_s > 0.5:
                raise ValueError(f"`crossfade` must be in [0.0, 0.5] s, got {xf_s}")
            new_tp, left_cid, right_cid = split_track_clip_payload(
                tp,
                cid,
                split_beat=split_beat,
                bpm=bpm,
                source_duration_sec=src_dur_s,
                crossfade_sec=xf_s,
            )
            res = c.update_node(tid, {"payload": new_tp})
            canon = format_command(
                "track.split_clip", tid, cid, beat=split_beat, crossfade=xf_s if abs(xf_s - 0.010) > 1e-6 else None
            )
            return (
                f"Split `{cid}` @ beat {split_beat:g} -> `{left_cid}` + `{right_cid}`",
                {"left_clip_id": left_cid, "right_clip_id": right_cid, "split_beat": split_beat, **res},
                True,
                canon,
            )

        if v == "track.trim_clip":
            if len(args) < 2:
                raise ValueError(
                    "Usage: track.trim_clip <track_id> <clip_id> [trim_start=<sec>] [trim_end=<sec|none>] [fade_in=<sec|none>] [fade_out=<sec|none>] [beat=<f>] [reset=true]"
                )
            tid = self._resolve_node_ref(args[0])
            cid = str(args[1]).strip()
            tr = g.get(tid)
            if tr.kind != "track":
                raise TypeError(f"Expected `track` node, got `{tr.kind}` ({tid})")
            if not tr.is_editable:
                raise ImmutableNodeError(f"Derived track `{tid}` is immutable; Thaw a copy before trimming clips")
            tp = tr.payload_copy()
            clips = [dict(x) for x in (tp.get("clips") or [])]
            c_idx = next((i for i, x in enumerate(clips) if str(x.get("clip_id")) == cid), -1)
            if c_idx < 0:
                raise LookupError(f"Clip `{cid}` not found on track `{tid}`")
            cl = clips[c_idx]
            src_id = str(cl.get("source_node_id") or cl.get("realization_id") or "")
            src_dur_s: float | None = None
            if src_id in g and g.get(src_id).kind == "realization":
                src_dur_s = float(Decimal(str(g.get(src_id).payload.get("duration_sec", "0"))))
                if src_dur_s <= 0.0:
                    src_dur_s = None

            canon_kw: dict[str, Any] = {}
            if _as_bool(kw.get("reset"), False):
                cl["trim_start_sec"] = "0"
                cl.pop("trim_end_sec", None)
                cl.pop("fade_in_sec", None)
                cl.pop("fade_out_sec", None)
                cl.pop("offset_beats", None)
                canon_kw["reset"] = True
            else:
                if "beat" in kw and str(kw["beat"]).strip():
                    nb_val = round(float(kw["beat"]), 4)
                    if nb_val < 0.0:
                        raise ValueError(f"`beat` must be >= 0, got {nb_val}")
                    cl["start_beat"] = nb_val
                    canon_kw["beat"] = nb_val
                if "offset" in kw or "offset_beats" in kw or "nudge_offset" in kw:
                    if "nudge_offset" in kw and str(kw["nudge_offset"]).strip():
                        cur_ob = float(Decimal(str(cl.get("offset_beats", "0") or "0")))
                        ob_val = max(-4.0, min(4.0, round(cur_ob + float(kw["nudge_offset"]), 4)))
                        if abs(ob_val) < 1e-4:
                            cl.pop("offset_beats", None)
                            canon_kw["offset"] = "none"
                        else:
                            cl["offset_beats"] = ob_val
                            canon_kw["offset"] = ob_val
                    else:
                        raw_ob = str(kw.get("offset", kw.get("offset_beats", ""))).strip().lower()
                        if raw_ob in ("none", "clear", "0", "0.0", ""):
                            cl.pop("offset_beats", None)
                            canon_kw["offset"] = "none"
                        else:
                            ob_val = round(float(raw_ob), 4)
                            if ob_val < -4.0 or ob_val > 4.0:
                                raise ValueError(f"`offset` must be in [-4, 4] beats, got {ob_val}")
                            if abs(ob_val) < 1e-4:
                                cl.pop("offset_beats", None)
                                canon_kw["offset"] = "none"
                            else:
                                cl["offset_beats"] = ob_val
                                canon_kw["offset"] = ob_val
                if "trim_start" in kw or "trim_start_sec" in kw:
                    ts_val = round(float(kw.get("trim_start", kw.get("trim_start_sec", "0"))), 4)
                    if ts_val < 0.0:
                        raise ValueError(f"`trim_start` must be >= 0, got {ts_val}")
                    cl["trim_start_sec"] = ts_val
                    canon_kw["trim_start"] = ts_val
                if "trim_end" in kw or "trim_end_sec" in kw:
                    raw_te = str(kw.get("trim_end", kw.get("trim_end_sec", ""))).strip().lower()
                    if raw_te in ("none", "clear", "full", ""):
                        cl.pop("trim_end_sec", None)
                        canon_kw["trim_end"] = "none"
                    else:
                        te_val = round(float(raw_te), 4)
                        if src_dur_s is not None and te_val > src_dur_s + 0.02:
                            raise ValueError(
                                f"`trim_end` ({te_val:.3f}s) exceeds clip source duration ({src_dur_s:.3f}s)"
                            )
                        cl["trim_end_sec"] = te_val
                        canon_kw["trim_end"] = te_val
                eff_ts = float(Decimal(str(cl.get("trim_start_sec", "0"))))
                if cl.get("trim_end_sec") is not None:
                    eff_te = float(Decimal(str(cl["trim_end_sec"])))
                    if eff_te <= eff_ts + 0.02:
                        raise ValueError(
                            f"`trim_end` ({eff_te:.3f}s) must be at least 20 ms after `trim_start` ({eff_ts:.3f}s)"
                        )
                elif src_dur_s is not None and eff_ts >= src_dur_s - 0.02:
                    raise ValueError(
                        f"`trim_start` ({eff_ts:.3f}s) leaves < 20 ms before source end ({src_dur_s:.3f}s)"
                    )
                for fk, k_short in (("fade_in_sec", "fade_in"), ("fade_out_sec", "fade_out")):
                    if k_short in kw or fk in kw:
                        raw_f = str(kw.get(k_short, kw.get(fk, ""))).strip().lower()
                        if raw_f in ("none", "auto", "clear", ""):
                            cl.pop(fk, None)
                            canon_kw[k_short] = "none"
                        else:
                            fv = round(float(raw_f), 4)
                            if fv < 0.0:
                                raise ValueError(f"`{k_short}` must be >= 0, got {fv}")
                            cl[fk] = fv
                            canon_kw[k_short] = fv

            clips[c_idx] = cl
            tp["clips"] = clips
            res = c.update_node(tid, {"payload": tp})
            canon = format_command("track.trim_clip", tid, cid, **canon_kw)
            return f"Updated trim/fades on `{cid}`", {"clip": cl, **res}, True, canon

        if v == "track.quick_var_clip":
            if len(args) < 2 or "mode" not in kw:
                raise ValueError("Usage: track.quick_var_clip <track_id> <clip_id> mode=oct_up|oct_down|thin [async=true|false]")
            tid = self._resolve_node_ref(args[0])
            cid = str(args[1]).strip()
            mode = str(kw["mode"]).strip().lower()
            if mode not in ("oct_up", "oct_down", "thin"):
                raise ValueError(f"Unknown quick variation mode `{mode}` (expected oct_up, oct_down, or thin)")
            async_m = _as_bool(kw.get("async"), False)

            tr = g.get(tid)
            if tr.kind != "track":
                raise TypeError(f"Expected `track` node, got `{tr.kind}` ({tid})")
            if not tr.is_editable:
                raise ImmutableNodeError(f"Derived track `{tid}` is immutable; Thaw a copy before creating variations")
            tp = tr.payload_copy()
            clips = [dict(cl) for cl in (tp.get("clips") or [])]
            c_idx = next((i for i, cl in enumerate(clips) if str(cl.get("clip_id")) == cid), -1)
            if c_idx < 0:
                raise LookupError(f"Clip `{cid}` not found on track `{tid}`")
            cl = clips[c_idx]
            take, orig_phrase, voice, seed_val, engine_id, bpm_id, key_id = _resolve_clip_phrase_recipe(g, cl)

            undo_before = len(g._undo_stack)
            base_nm = _VAR_SUFFIX_RE.sub("", str(orig_phrase.name or orig_phrase.payload.get("name") or orig_phrase.id))
            p_pl = orig_phrase.payload_copy()
            orig_notes = [copy.deepcopy(dict(n)) for n in (p_pl.get("notes") or ())]
            if mode == "oct_up":
                for nt_d in orig_notes:
                    nt_d["pitch"] = min(127, int(nt_d["pitch"]) + 12)
                tag_lbl = "+1 Oct"
            elif mode == "oct_down":
                for nt_d in orig_notes:
                    nt_d["pitch"] = max(0, int(nt_d["pitch"]) - 12)
                tag_lbl = "−1 Oct"
            else:
                orig_notes = thin_phrase_notes(orig_notes, keep_ratio=0.5)
                tag_lbl = "Thin 50%"

            var_name = f"{base_nm} ({tag_lbl})"
            p_pl["name"] = var_name
            p_pl["notes"] = orig_notes
            var_phrase = g.create_node(
                "phrase",
                p_pl,
                name=var_name,
                label=var_name,
                metadata=_copy_phrase_metadata_for_link(orig_phrase),
            )
            seed_node = g.create_node(
                "decimal",
                {"value": Decimal(str(seed_val + 1)), "unit": "seed"},
                name="",
                label=f"Seed ({seed_val + 1})",
            )

            queued = False
            if async_m and "enqueue_nodes" in self.view_hooks:
                new_take, cache_hit = c.runner.prepare_realization_placeholder(
                    g,
                    var_phrase.id,
                    voice.id,
                    bpm_node_id=bpm_id,
                    key_node_id=key_id,
                    seed_node_id=seed_node.id,
                    engine_id=engine_id,
                    name=f"{var_name} × {voice.name or voice.id}",
                    label=var_name,
                )
                queued = not cache_hit
            else:
                ren = c.runner.render_realization(
                    g,
                    var_phrase.id,
                    voice.id,
                    bpm_node_id=bpm_id,
                    key_node_id=key_id,
                    seed_node_id=seed_node.id,
                    engine_id=engine_id,
                    name=f"{var_name} × {voice.name or voice.id}",
                    label=var_name,
                )
                new_take = ren.node

            cl["source_node_id"] = new_take.id
            cl["realization_id"] = new_take.id
            cl["label"] = var_name
            clips[c_idx] = cl
            tp["clips"] = clips
            g.update_node(tid, payload=tp)
            _collapse_undo(g, undo_before)
            c._save()

            if queued:
                self._call_hook("enqueue_nodes", [new_take.id])
            self._call_hook("on_rendered", {"node": new_take.to_dict()})

            data = {
                "track_id": tid,
                "clip_id": cid,
                "phrase_id": var_phrase.id,
                "realization_id": new_take.id,
                "mode": mode,
                "queued": queued,
                "node": new_take.to_dict(),
            }
            canon = format_command("track.quick_var_clip", tid, cid, mode=mode, **({"async": True} if async_m else {}))
            return f"Quick variation `{tag_lbl}` -> {new_take.id}", data, True, canon

        return None
