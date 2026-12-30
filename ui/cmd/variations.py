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
from core.counterpoint import (
    STYLE_DISPLAY_LABELS,
    VALID_CP_LENSES,
    VALID_CP_REGISTERS,
    VALID_CP_STYLES,
    analyze_two_voice_counterpoint,
    generate_counterpoint_phrase,
)
from core.phrase_paint import (
    apply_paint_spans_to_notes,
    format_paint_spans,
    parse_paint_spans,
)
from core.phrase_split import next_split_part_names, split_phrase_payload
from core.voice_separation import VoiceSeparationConfig, split_phrase_into_voices
from core.step_seq import transpose_lane_lengths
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
    for k in ("mask_phrase_id", "mask_enforce", "rhythm_grid", "cp_enabled", "cp_lens", "cp_ref_phrase_id"):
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


def _next_section_track_name(graph: Any, base_name: str = "Section") -> str:
    root = str(base_name or "Section").strip() or "Section"
    existing = {str(n.name or n.payload.get("name") or "") for n in graph.nodes(kind="track")}
    idx = 1
    while True:
        cand = f"{root} {idx}"
        if cand not in existing:
            return cand
        idx += 1


def _clip_span_beats(graph: Any, clip: Mapping[str, Any], bpm: float, fallback_bpb: float = 4.0) -> float:
    src_id = str(clip.get("source_node_id") or clip.get("realization_id") or "")
    if not src_id or src_id not in graph:
        return fallback_bpb
    node = graph.get(src_id)
    if node.kind == "realization":
        return _clip_core_beats(clip, node, bpm)
    if node.kind == "phrase":
        bars = max(0.25, float(Decimal(str(node.payload.get("length_bars", 4)))))
        return bars * beats_per_bar(str(node.payload.get("time_sig") or "4/4"))
    if node.kind == "track":
        bpb = beats_per_bar(str(node.payload.get("time_sig") or "4/4"))
        bars = max(1.0, float(Decimal(str(node.payload.get("length_bars", 4)))))
        max_b = bars * bpb
        for sub_cl in node.payload.get("clips") or ():
            sb = float(Decimal(str(sub_cl.get("start_beat", 0))))
            sub_id = str(sub_cl.get("source_node_id") or sub_cl.get("realization_id") or "")
            if sub_id and sub_id in graph and sub_id != node.id:
                sub_n = graph.get(sub_id)
                if sub_n.kind == "realization":
                    max_b = max(max_b, sb + _clip_core_beats(sub_cl, sub_n, bpm))
                elif sub_n.kind == "phrase":
                    sb_bars = max(0.25, float(Decimal(str(sub_n.payload.get("length_bars", 4)))))
                    max_b = max(max_b, sb + sb_bars * beats_per_bar(str(sub_n.payload.get("time_sig") or "4/4")))
        return max(0.25, max_b)
    return fallback_bpb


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
                from core.track_context import compute_clip_timing_beats

                lead_b, core_b, tail_b = compute_clip_timing_beats(g, cl, bpm=bpm)
                core_b = max(0.25, core_b)
                src_dur_s = max(0.05, (lead_b + core_b + tail_b) * spb)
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
                if p_pl.get("lane_lengths"):
                    p_pl["lane_lengths"] = transpose_lane_lengths(p_pl.get("lane_lengths"), 12)
                tag_lbl = "+1 Oct"
            elif mode == "oct_down":
                for nt_d in orig_notes:
                    nt_d["pitch"] = max(0, int(nt_d["pitch"]) - 12)
                if p_pl.get("lane_lengths"):
                    p_pl["lane_lengths"] = transpose_lane_lengths(p_pl.get("lane_lengths"), -12)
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

        if v == "track.make_section":
            if len(args) < 1:
                raise ValueError("Usage: track.make_section <track_id> clips=c1,c2,... [autos=a1,...] [name=<str>] [lane=<lane_id>] [open=true|false]")
            tid = args[0]
            tr = g.get(tid)
            if tr.kind != "track":
                raise ValueError(f"`{tid}` is a `{tr.kind}`, expected `track`")
            if not tr.is_editable:
                raise ImmutableNodeError(f"Track `{tid}` is immutable; thaw it first.")
            req_cids = [x.strip() for x in str(kw.get("clips", "")).split(",") if x.strip()]
            req_aids = [x.strip() for x in str(kw.get("autos", "")).split(",") if x.strip()]
            if not req_cids:
                raise ValueError("`track.make_section` requires at least one clip in `clips=c1,c2,...`")
            tp = copy.deepcopy(tr.payload)
            all_clips = list(tp.get("clips") or [])
            all_autos = list(tp.get("automations") or [])
            all_lanes = list(tp.get("lanes") or [])
            clip_by_id = {str(cl.get("clip_id")): cl for cl in all_clips}
            auto_by_id = {str(au.get("auto_id")): au for au in all_autos}
            missing_c = [cid for cid in req_cids if cid not in clip_by_id]
            if missing_c:
                raise ValueError(f"Clip(s) not found on `{tid}`: {', '.join(missing_c)}")
            missing_a = [aid for aid in req_aids if aid not in auto_by_id]
            if missing_a:
                raise ValueError(f"Automation(s) not found on `{tid}`: {', '.join(missing_a)}")

            sel_cset = set(req_cids)
            sel_aset = set(req_aids)
            sel_clips = [copy.deepcopy(cl) for cl in all_clips if str(cl.get("clip_id")) in sel_cset]
            sel_autos = [copy.deepcopy(au) for au in all_autos if str(au.get("auto_id")) in sel_aset]
            bpm = _project_bpm(g)
            ts = str(tp.get("time_sig") or "4/4")
            bpb = beats_per_bar(ts)

            starts = [Decimal(str(cl.get("start_beat", "0"))) for cl in sel_clips]
            starts.extend(Decimal(str(au.get("start_beat", "0"))) for au in sel_autos)
            min_beat = min(starts)

            max_end = float(min_beat) + bpb
            for cl in sel_clips:
                sb_f = float(Decimal(str(cl.get("start_beat", "0"))))
                max_end = max(max_end, sb_f + _clip_span_beats(g, cl, bpm, fallback_bpb=bpb))
            for au in sel_autos:
                sb_f = float(Decimal(str(au.get("start_beat", "0"))))
                dur_f = max(0.25, float(Decimal(str(au.get("dur_beats", "4")))))
                max_end = max(max_end, sb_f + dur_f)

            span_beats = max(bpb, max_end - float(min_beat))
            sec_bars = Decimal(str(max(1, int(math.ceil((span_beats - 1e-6) / bpb)))))

            used_lids = {str(cl.get("lane_id") or "") for cl in sel_clips} | {str(au.get("lane_id") or "") for au in sel_autos}
            sec_lanes = [copy.deepcopy(ln) for ln in all_lanes if str(ln.get("lane_id") or "") in used_lids]
            if not sec_lanes:
                sec_lanes = [copy.deepcopy(all_lanes[0])] if all_lanes else [{"lane_id": "lane_1", "label": "Lane 1", "default_channel": "piano"}]

            for cl in sel_clips:
                shifted = max(Decimal("0"), Decimal(str(cl.get("start_beat", "0"))) - min_beat)
                cl["start_beat"] = shifted
            for au in sel_autos:
                shifted = max(Decimal("0"), Decimal(str(au.get("start_beat", "0"))) - min_beat)
                au["start_beat"] = shifted

            req_name = str(kw.get("name", "")).strip()
            sec_name = req_name or _next_section_track_name(g, "Section")
            target_lane = str(kw.get("lane", "")).strip()
            if not target_lane or not any(str(ln.get("lane_id")) == target_lane for ln in all_lanes):
                # Place the section clip on the topmost lane referenced by selected clips
                lane_order = {str(ln.get("lane_id")): i for i, ln in enumerate(all_lanes)}
                target_lane = min(
                    (str(cl.get("lane_id") or "") for cl in sel_clips),
                    key=lambda lid: lane_order.get(lid, 9999),
                )
                if not target_lane and all_lanes:
                    target_lane = str(all_lanes[0].get("lane_id") or "lane_1")

            undo_before = len(g._undo_stack)
            sec_node = g.create_node(
                "track",
                {
                    "name": sec_name,
                    "length_bars": sec_bars,
                    "time_sig": ts,
                    "lanes": sec_lanes,
                    "clips": sel_clips,
                    "automations": sel_autos,
                },
                name=sec_name,
            )

            rem_clips = [cl for cl in all_clips if str(cl.get("clip_id")) not in sel_cset]
            rem_autos = [au for au in all_autos if str(au.get("auto_id")) not in sel_aset]
            new_cid = _unique_clip_id(rem_clips, sec_node.id.split("_")[-1])
            rem_clips.append(
                {
                    "clip_id": new_cid,
                    "source_node_id": sec_node.id,
                    "realization_id": sec_node.id,
                    "lane_id": target_lane,
                    "channel": "",
                    "start_beat": min_beat,
                    "gain_db": Decimal("0"),
                    "trim_start_sec": Decimal("0"),
                    "label": sec_name,
                }
            )
            tp["clips"] = rem_clips
            tp["automations"] = rem_autos
            g.update_node(tid, payload=tp)
            _collapse_undo(g, undo_before)
            c._save()

            open_sec = str(kw.get("open", "false")).strip().lower() in ("1", "true", "yes", "on")
            data = {
                "action": "make_section",
                "track_id": tid,
                "section_track_id": sec_node.id,
                "section_name": sec_name,
                "clip_id": new_cid,
                "clip_ids": [new_cid],
                "clip_count": len(sel_clips),
                "auto_count": len(sel_autos),
                "length_bars": str(sec_bars),
                "start_beat": str(min_beat),
                "open": open_sec,
                "node": sec_node.to_dict(),
            }
            self._call_hook("on_track_section", data)
            canon = format_command(
                "track.make_section",
                tid,
                clips=",".join(req_cids),
                autos=",".join(req_aids) if req_aids else None,
                name=sec_name,
                lane=target_lane,
                open=open_sec if open_sec else None,
            )
            return f"Created section `{sec_name}` ({len(sel_clips)} clips, {sec_bars} bars) -> {sec_node.id}", data, True, canon

        if v == "track.unpack_section":
            if len(args) < 1:
                raise ValueError("Usage: track.unpack_section <track_id> clip_id=<cid>")
            tid = args[0]
            cid = str(kw.get("clip_id", "")).strip() or (args[1] if len(args) >= 2 else "")
            if not cid:
                raise ValueError("Usage: track.unpack_section <track_id> clip_id=<cid>")
            tr = g.get(tid)
            if tr.kind != "track":
                raise ValueError(f"`{tid}` is a `{tr.kind}`, expected `track`")
            if not tr.is_editable:
                raise ImmutableNodeError(f"Track `{tid}` is immutable; thaw it first.")
            tp = copy.deepcopy(tr.payload)
            all_clips = list(tp.get("clips") or [])
            all_autos = list(tp.get("automations") or [])
            all_lanes = list(tp.get("lanes") or [])
            parent_cl = next((cl for cl in all_clips if str(cl.get("clip_id")) == cid), None)
            if parent_cl is None:
                raise ValueError(f"Clip `{cid}` not found on track `{tid}`")
            src_id = str(parent_cl.get("source_node_id") or parent_cl.get("realization_id") or "")
            if not src_id or src_id not in g or g.get(src_id).kind != "track":
                raise ValueError(f"Clip `{cid}` is not a nested track section (source `{src_id}`)")
            child_tr = g.get(src_id)
            child_pl = copy.deepcopy(child_tr.payload)
            base_beat = Decimal(str(parent_cl.get("start_beat", "0")))

            # Map child lanes onto parent track (match by lane_id, else default_channel, else append)
            lane_by_id = {str(ln.get("lane_id")): ln for ln in all_lanes}
            lane_by_ch = {str(ln.get("default_channel") or ""): str(ln.get("lane_id")) for ln in all_lanes if ln.get("default_channel")}
            child_lane_map: dict[str, str] = {}
            for cln in child_pl.get("lanes") or []:
                clid = str(cln.get("lane_id") or "")
                cch = str(cln.get("default_channel") or "")
                if clid in lane_by_id:
                    child_lane_map[clid] = clid
                elif cch and cch in lane_by_ch:
                    child_lane_map[clid] = lane_by_ch[cch]
                else:
                    new_lid = clid or f"lane_{len(all_lanes) + 1}"
                    while new_lid in lane_by_id:
                        new_lid = f"{clid}_{len(all_lanes) + 1}"
                    ln_copy = copy.deepcopy(cln)
                    ln_copy["lane_id"] = new_lid
                    all_lanes.append(ln_copy)
                    lane_by_id[new_lid] = ln_copy
                    if cch:
                        lane_by_ch[cch] = new_lid
                    child_lane_map[clid] = new_lid

            rem_clips = [cl for cl in all_clips if str(cl.get("clip_id")) != cid]
            new_cids: list[str] = []
            for scl in child_pl.get("clips") or []:
                nc = copy.deepcopy(scl)
                s_src = str(nc.get("source_node_id") or nc.get("realization_id") or "item")
                nc_id = _unique_clip_id(rem_clips, s_src.split("_")[-1])
                nc["clip_id"] = nc_id
                nc["start_beat"] = Decimal(str(nc.get("start_beat", "0"))) + base_beat
                nc["lane_id"] = child_lane_map.get(str(nc.get("lane_id") or ""), str(parent_cl.get("lane_id") or all_lanes[0]["lane_id"]))
                rem_clips.append(nc)
                new_cids.append(nc_id)

            ex_aids = {str(a.get("auto_id", "")) for a in all_autos}
            new_aids: list[str] = []
            for sau in child_pl.get("automations") or []:
                na = copy.deepcopy(sau)
                idx_a = len(all_autos) + 1
                while f"auto_{idx_a}" in ex_aids:
                    idx_a += 1
                na_id = f"auto_{idx_a}"
                ex_aids.add(na_id)
                na["auto_id"] = na_id
                na["start_beat"] = Decimal(str(na.get("start_beat", "0"))) + base_beat
                na["lane_id"] = child_lane_map.get(str(na.get("lane_id") or ""), str(parent_cl.get("lane_id") or all_lanes[0]["lane_id"]))
                all_autos.append(na)
                new_aids.append(na_id)

            tp["lanes"] = all_lanes
            tp["clips"] = rem_clips
            tp["automations"] = all_autos
            g.update_node(tid, payload=tp)
            c._save()

            data = {
                "action": "unpack_section",
                "track_id": tid,
                "source_track_id": child_tr.id,
                "clip_ids": new_cids,
                "auto_ids": new_aids,
                "node": g.get(tid).to_dict(),
            }
            self._call_hook("on_track_section", data)
            canon = format_command("track.unpack_section", tid, clip_id=cid)
            return f"Unpacked `{child_tr.name or child_tr.id}` ({len(new_cids)} clips) onto `{tid}`", data, True, canon

        if v == "phrase.split":
            if not args:
                raise ValueError("Usage: phrase.split <phrase_id> beat=<float> [keep_orig=auto|true|false] [derived=auto|true|false]")
            pid = self._resolve_node_ref(args[0])
            if pid not in g:
                raise ValueError(f"Unknown phrase `{pid}`")
            pnode = g.get(pid)
            if pnode.kind != "phrase":
                raise ValueError(f"`{pid}` is a `{pnode.kind}`, expected `phrase`")
            raw_beat = kw.get("beat", args[1] if len(args) > 1 else None)
            if raw_beat is None:
                raise ValueError("Usage: phrase.split <phrase_id> beat=<float> [keep_orig=auto|true|false] [derived=auto|true|false]")
            try:
                cut_beat = float(raw_beat)
            except (TypeError, ValueError) as exc:
                raise ValueError(f"Invalid split beat `{raw_beat}`") from exc

            keep_mode = str(kw.get("keep_orig", "auto") or "auto").strip().lower()
            if keep_mode not in ("auto", "true", "false"):
                raise ValueError(f"Invalid keep_orig `{keep_mode}` (expected auto|true|false)")
            der_mode = str(kw.get("derived", "auto") or "auto").strip().lower()
            if der_mode not in ("auto", "true", "false"):
                raise ValueError(f"Invalid derived `{der_mode}` (expected auto|true|false)")
            if der_mode == "true" and keep_mode == "false":
                raise ValueError("Cannot combine derived=true with keep_orig=false (derived split requires keeping the source phrase)")

            has_downstream = bool(g.downstream(pid, recursive=False))
            if der_mode == "true":
                keep_orig = True
            elif keep_mode == "auto":
                keep_orig = (not pnode.is_editable) or has_downstream
            elif keep_mode == "true":
                keep_orig = True
            else:
                if not pnode.is_editable:
                    raise ValueError(f"Derived phrase `{pid}` cannot be split in-place; use keep_orig=auto or keep_orig=true")
                keep_orig = False

            use_derived = (der_mode == "true") or (der_mode == "auto" and keep_orig)

            left_p, right_p = split_phrase_payload(pnode.payload, cut_beat)

            existing_names = {
                str(n.name or n.payload.get("name") or "").strip()
                for n in g.nodes(kind="phrase")
            }
            base_lbl = str(pnode.name or pnode.payload.get("name") or pid).strip() or pid
            left_name, right_name = next_split_part_names(base_lbl, existing_names, in_place=not keep_orig)
            left_p["name"] = left_name
            right_p["name"] = right_name
            cut_r = round(cut_beat, 4)

            undo_before = len(g._undo_stack)
            if keep_orig:
                if use_derived:
                    derived_map = g.derive_many(
                        "phrase.split",
                        inputs={"phrase": pid},
                        outputs={"left": ("phrase", left_p), "right": ("phrase", right_p)},
                        params={"cut_beat": cut_r},
                        names={"left": left_name, "right": right_name},
                        labels={"left": left_name, "right": right_name},
                    )
                    left_node = derived_map["left"]
                    right_node = derived_map["right"]
                else:
                    left_node = g.create_node("phrase", left_p, name=left_name, metadata={"split_from": pid, "split_beat": cut_r})
                    right_node = g.create_node("phrase", right_p, name=right_name, metadata={"split_from": pid, "split_beat": cut_r})
            else:
                g.update_node(pid, payload=left_p, name=left_name)
                left_node = g.get(pid)
                right_node = g.create_node("phrase", right_p, name=right_name, metadata={"split_from": pid, "split_beat": cut_r})
            _collapse_undo(g, undo_before)
            c._save()

            data = {
                "action": "phrase_split",
                "source_phrase_id": pid,
                "left_phrase_id": left_node.id,
                "right_phrase_id": right_node.id,
                "left_label": left_name,
                "right_label": right_name,
                "cut_beat": cut_r,
                "left_bars": int(float(left_p["length_bars"])),
                "right_bars": int(float(right_p["length_bars"])),
                "left_notes": len(left_p.get("notes") or ()),
                "right_notes": len(right_p.get("notes") or ()),
                "kept_original": keep_orig,
                "derived": use_derived,
            }
            self._call_hook("on_phrase_split", data)
            canon = format_command(
                "phrase.split",
                pid,
                beat=cut_r,
                keep_orig=keep_mode if keep_mode != "auto" else None,
                derived=der_mode if der_mode != "auto" else None,
            )
            der_tag = " [ƒ derived]" if use_derived else ""
            msg = (
                f'✂ Split{der_tag} → "{left_name}" ({data["left_bars"]}b, {data["left_notes"]}n)'
                f' + "{right_name}" ({data["right_bars"]}b, {data["right_notes"]}n)'
            )
            return msg, data, True, canon

        if v == "phrase.split_voices":
            if not args:
                raise ValueError(
                    "Usage: phrase.split_voices <phrase_id> [max_voices=6] [seed=0] [chord_spread=0.0] [derived=true|false]"
                )
            pid = self._resolve_node_ref(args[0])
            if pid not in g:
                raise ValueError(f"Unknown phrase `{pid}`")
            pnode = g.get(pid)
            if pnode.kind != "phrase":
                raise ValueError(f"`{pid}` is a `{pnode.kind}`, expected `phrase`")
            raw_notes = list(pnode.payload.get("notes") or [])
            if not raw_notes:
                raise ValueError(f"Phrase `{pid}` has no notes to split into voices")

            try:
                max_voices = int(kw.get("max_voices", 6))
                seed = int(kw.get("seed", 0))
                chord_spread = float(kw.get("chord_spread", 0.0))
                restarts = int(kw.get("restarts", 1))
            except (TypeError, ValueError) as exc:
                raise ValueError(f"Invalid voice-separation parameter: {exc}") from exc
            if max_voices < 1 or max_voices > 16:
                raise ValueError("`max_voices` must be between 1 and 16")
            if chord_spread < 0.0:
                raise ValueError("`chord_spread` must be >= 0.0")

            derived_raw = str(kw.get("derived", "true") or "true").strip().lower()
            if derived_raw not in ("true", "false"):
                raise ValueError(f"Invalid derived `{derived_raw}` (expected true|false)")
            derived_mode = derived_raw == "true"

            keep_mode = str(kw.get("keep_orig", "true") or "true").strip().lower()
            if keep_mode not in ("true", "false"):
                raise ValueError(f"Invalid keep_orig `{keep_mode}` (expected true|false)")
            keep_orig = keep_mode == "true"
            if not keep_orig:
                derived_mode = False
                if not pnode.is_editable or bool(g.downstream(pid, recursive=False)):
                    raise ValueError(
                        f"Phrase `{pid}` is derived or referenced downstream; use keep_orig=true"
                    )

            undo_before = len(g._undo_stack)
            created_ids: list[str] = []
            created_labels: list[str] = []
            note_counts: list[int] = []
            if derived_mode:
                created_nodes = c.runner.derive_phrase_split_voices(
                    g,
                    pid,
                    max_voices=max_voices,
                    seed=seed,
                    chord_spread=chord_spread,
                    restarts=max(1, min(8, restarts)),
                )
                for vn in created_nodes:
                    created_ids.append(vn.id)
                    created_labels.append(str(vn.name or vn.payload.get("name") or vn.id))
                    note_counts.append(len(vn.payload.get("notes") or ()))
            else:
                existing_names = [
                    str(n.name or n.payload.get("name") or "").strip()
                    for n in g.nodes(kind="phrase")
                ]
                base_lbl = str(pnode.name or pnode.payload.get("name") or pid).strip() or pid
                cfg = VoiceSeparationConfig(
                    max_voices=max_voices,
                    chord_spread=chord_spread,
                    seed=seed,
                    restarts=max(1, min(8, restarts)),
                )
                voice_specs = split_phrase_into_voices(
                    pnode.payload,
                    base_name=base_lbl,
                    existing_names=existing_names,
                    config=cfg,
                )
                if not voice_specs:
                    raise ValueError(f"No voice layers extracted from `{pid}`")
                for idx, (v_name, v_payload) in enumerate(voice_specs):
                    if idx == 0 and not keep_orig:
                        g.update_node(pid, payload=v_payload, name=v_name)
                        created_ids.append(pid)
                    else:
                        vn = g.create_node("phrase", v_payload, name=v_name)
                        created_ids.append(vn.id)
                    created_labels.append(v_name)
                    note_counts.append(len(v_payload.get("notes") or ()))
            _collapse_undo(g, undo_before)
            c._save()

            data = {
                "action": "phrase_split_voices",
                "source_phrase_id": pid,
                "voice_phrase_ids": created_ids,
                "voice_labels": created_labels,
                "voice_count": len(created_ids),
                "note_counts": note_counts,
                "kept_original": keep_orig,
                "derived": derived_mode,
            }
            canon = format_command(
                "phrase.split_voices",
                pid,
                max_voices=max_voices if max_voices != 6 else None,
                seed=seed if seed != 0 else None,
                chord_spread=chord_spread if chord_spread > 0.0 else None,
                derived="false" if not derived_mode else None,
                keep_orig="false" if not keep_orig else None,
            )
            parts = ", ".join(f'"{lbl}" ({cnt}n)' for lbl, cnt in zip(created_labels, note_counts))
            return f"≡ Split {len(created_ids)} voices → {parts}", data, True, canon

        if v == "phrase.counterpoint":
            if not args:
                raise ValueError(
                    "Usage: phrase.counterpoint <phrase_id> [style=contrary|lament|halo|suspension] "
                    "[register=auto|above|below] [lens=strict|dark] [key=<str>] [seed=0] [derived=true|false]"
                )
            pid = self._resolve_node_ref(args[0])
            if pid not in g:
                raise ValueError(f"Unknown phrase `{pid}`")
            pnode = g.get(pid)
            if pnode.kind != "phrase":
                raise ValueError(f"`{pid}` is a `{pnode.kind}`, expected `phrase`")
            raw_notes = list(pnode.payload.get("notes") or [])
            if not raw_notes:
                raise ValueError(f"Phrase `{pid}` has no notes for counterpoint")

            style = str(kw.get("style", args[1] if len(args) > 1 else "contrary") or "contrary").strip().lower()
            if style not in VALID_CP_STYLES:
                raise ValueError(f"Invalid style `{style}` (expected {'|'.join(VALID_CP_STYLES)})")
            register = str(kw.get("register", "auto") or "auto").strip().lower()
            if register not in VALID_CP_REGISTERS:
                raise ValueError(f"Invalid register `{register}` (expected {'|'.join(VALID_CP_REGISTERS)})")
            lens = str(kw.get("lens", "strict") or "strict").strip().lower()
            if lens not in VALID_CP_LENSES:
                raise ValueError(f"Invalid lens `{lens}` (expected {'|'.join(VALID_CP_LENSES)})")
            try:
                seed = int(kw.get("seed", 0))
            except (TypeError, ValueError) as exc:
                raise ValueError(f"Invalid seed `{kw.get('seed')}`") from exc
            derived_raw = str(kw.get("derived", "true") or "true").strip().lower()
            if derived_raw not in ("true", "false"):
                raise ValueError(f"Invalid derived `{derived_raw}` (expected true|false)")
            derived_mode = derived_raw == "true"
            key_ov = str(kw.get("key") or "").strip() or None
            custom_name = str(kw.get("name") or "").strip()

            undo_before = len(g._undo_stack)
            if derived_mode:
                cp_node = c.runner.derive_phrase_counterpoint(
                    g,
                    pid,
                    style=style,
                    register=register,
                    lens=lens,
                    key_override=key_ov,
                    seed=seed,
                    name=custom_name,
                )
            else:
                kn = g.get_tag_node("project.key")
                eff_key = key_ov or (str(kn.payload.get("value", "C major")) if (kn is not None and kn.kind == "text") else "C major")
                existing_names = {
                    str(n.name or n.payload.get("name") or "").strip()
                    for n in g.nodes(kind="phrase")
                }
                base_lbl = str(pnode.name or pnode.payload.get("name") or pid).strip() or pid
                style_lbl = STYLE_DISPLAY_LABELS.get(style, style.title())
                want_name = custom_name or f"{base_lbl} ({style_lbl})"
                final_name = want_name
                if final_name in existing_names:
                    idx_n = 2
                    while f"{want_name} {idx_n}" in existing_names:
                        idx_n += 1
                    final_name = f"{want_name} {idx_n}"
                cp_payload = generate_counterpoint_phrase(
                    pnode.payload,
                    style=style,
                    register=register,
                    lens=lens,
                    key=eff_key,
                    seed=seed,
                    name=final_name,
                )
                cp_node = g.create_node("phrase", cp_payload, name=final_name)
            _collapse_undo(g, undo_before)
            c._save()

            bpb = max(0.25, float(beats_per_bar(str(pnode.payload.get("time_sig") or "4/4"))))
            rep = analyze_two_voice_counterpoint(
                cp_node.payload.get("notes") or (),
                raw_notes,
                lens=lens,
                beats_per_bar=bpb,
            )
            data = {
                "action": "phrase_counterpoint",
                "source_phrase_id": pid,
                "phrase_id": cp_node.id,
                "name": str(cp_node.name or cp_node.payload.get("name") or cp_node.id),
                "style": style,
                "register": register,
                "lens": lens,
                "derived": derived_mode,
                "note_count": len(cp_node.payload.get("notes") or ()),
                "report": rep.to_dict(),
                "report_summary": rep.summary,
                "node": cp_node.to_dict(),
            }
            self._call_hook("on_counterpoint_ready", data)
            canon = format_command(
                "phrase.counterpoint",
                pid,
                style=style if style != "contrary" else None,
                register=register if register != "auto" else None,
                lens=lens if lens != "strict" else None,
                key=key_ov,
                seed=seed if seed != 0 else None,
                derived="false" if not derived_mode else None,
                name=custom_name or None,
            )
            return (
                f'⇄ Generated "{data["name"]}" ({data["note_count"]}n · {rep.summary})',
                data,
                True,
                canon,
            )

        if v == "counterpoint.analyze":
            if len(args) < 1:
                raise ValueError("Usage: counterpoint.analyze <phrase_a> [self|<phrase_b> ...] [lens=strict|dark] [max_voices=6]")
            lens = str(kw.get("lens", "strict") or "strict").strip().lower()
            if lens not in VALID_CP_LENSES:
                raise ValueError(f"Invalid lens `{lens}` (expected strict|dark)")
            pid_a = self._resolve_node_ref(args[0])
            na = g.get(pid_a)
            if na.kind != "phrase":
                raise TypeError(f"Expected `phrase` node, got `{na.kind}`")
            bpb = max(0.25, float(beats_per_bar(str(na.payload.get("time_sig") or "4/4"))))
            if len(args) == 1 or str(args[1]).strip().lower() == "self":
                from core.counterpoint import analyze_multi_voice_counterpoint, default_voice_labels
                from core.voice_separation import VoiceSeparationConfig, separate_voices
                mv = max(2, min(6, int(float(kw.get("max_voices", "6")))))
                raw = list(na.payload.get("notes") or ())
                on = [float(Decimal(str(n.get("start_beat", "0")))) for n in raw]
                off = [o + max(0.05, float(Decimal(str(n.get("dur_beats", "0.25"))))) for o, n in zip(on, raw)]
                pit = [int(n.get("pitch", 60)) for n in raw]
                groups = separate_voices(on, off, pit, config=VoiceSeparationConfig(max_voices=mv, seed=0)) if raw else []
                lbls = default_voice_labels(len(groups))
                v_list = [(lbls[i], [raw[idx] for idx in grp]) for i, grp in enumerate(groups)]
                mrep = analyze_multi_voice_counterpoint(v_list, lens=lens, beats_per_bar=bpb)
                data = {"phrase_a": pid_a, "mode": "self", **mrep.to_dict()}
                canon = format_command("counterpoint.analyze", pid_a, "self", lens=lens if lens != "strict" else None)
                return mrep.summary, data, False, canon
            if len(args) >= 3:
                from core.counterpoint import analyze_multi_voice_counterpoint
                pids = [self._resolve_node_ref(a) for a in args[:6]]
                pnodes = [g.get(pid) for pid in pids]
                for pn in pnodes:
                    if pn.kind != "phrase":
                        raise TypeError(f"Expected `phrase` nodes, got `{pn.kind}`")
                v_list = [(str(pn.name or pn.label or pn.id), list(pn.payload.get("notes") or ())) for pn in pnodes]
                mrep = analyze_multi_voice_counterpoint(v_list, lens=lens, beats_per_bar=bpb)
                data = {"phrases": pids, **mrep.to_dict()}
                canon = format_command("counterpoint.analyze", *pids, lens=lens if lens != "strict" else None)
                return mrep.summary, data, False, canon
            pid_b = self._resolve_node_ref(args[1])
            nb = g.get(pid_b)
            if nb.kind != "phrase":
                raise TypeError(f"Expected two `phrase` nodes, got `{na.kind}` and `{nb.kind}`")
            rep = analyze_two_voice_counterpoint(
                na.payload.get("notes") or (),
                nb.payload.get("notes") or (),
                lens=lens,
                beats_per_bar=bpb,
            )
            data = {
                "phrase_a": pid_a,
                "phrase_b": pid_b,
                **rep.to_dict(),
            }
            canon = format_command("counterpoint.analyze", pid_a, pid_b, lens=lens if lens != "strict" else None)
            return rep.summary, data, False, canon

        if v == "view.counterpoint":
            raw_act = str(args[0] if args else kw.get("mode", "toggle") or "toggle").strip().lower()
            lens_arg = str(kw.get("lens") or "").strip().lower() or None
            if raw_act in ("strict", "dark"):
                lens_arg = raw_act
                raw_act = "on"
            if raw_act not in ("on", "off", "toggle", "keep"):
                raise ValueError(f"Invalid view.counterpoint action `{raw_act}` (expected on|off|toggle|strict|dark)")
            if lens_arg is not None and lens_arg not in VALID_CP_LENSES:
                raise ValueError(f"Invalid lens `{lens_arg}` (expected strict|dark)")
            ref_raw = kw.get("ref")
            ref_id: str | None = None
            if ref_raw is not None:
                rs = str(ref_raw).strip()
                if rs.lower() in ("", "auto", "ghost", "none"):
                    ref_id = "auto"
                elif rs.lower() == "self":
                    ref_id = "self"
                else:
                    rid = self._resolve_node_ref(rs)
                    rn = g.get(rid)
                    if rn.kind != "phrase":
                        raise TypeError(f"Counterpoint ref must be a `phrase` node, got `{rn.kind}` ({rid})")
                    ref_id = rid
            res = self._call_hook("view_counterpoint", raw_act, lens=lens_arg, ref=ref_id) or {}
            enabled = bool(res.get("enabled", raw_act == "on"))
            cur_lens = str(res.get("lens") or lens_arg or "strict")
            canon = format_command(
                "view.counterpoint",
                "on" if enabled else "off",
                lens=cur_lens if enabled else None,
                ref=ref_id if (ref_id and ref_id != "auto") else None,
            )
            msg = (
                f"⇄ Counterpoint Overlay ON ({'Baroque' if cur_lens == 'strict' else 'Dark'})"
                if enabled
                else "⇄ Counterpoint Overlay OFF"
            )
            return msg, res, False, canon

        if v == "phrase.paint":
            if not args:
                raise ValueError("Usage: phrase.paint <phrase_id> spans=<p:s:d,...> [vel=96] [merge=true|false] [respect_mask=true|false]")
            pid = self._resolve_node_ref(args[0])
            if pid not in g:
                raise ValueError(f"Unknown phrase `{pid}`")
            pnode = g.get(pid)
            if pnode.kind != "phrase":
                raise ValueError(f"`{pid}` is a `{pnode.kind}`, expected `phrase`")
            if not pnode.is_editable:
                raise ImmutableNodeError(f"Phrase `{pid}` is derived/immutable — thaw it before painting")
            raw_spans = kw.get("spans", args[1] if len(args) > 1 else None)
            spans = parse_paint_spans(str(raw_spans or ""))
            try:
                vel = int(kw.get("vel", 96))
            except (TypeError, ValueError) as exc:
                raise ValueError(f"Invalid vel `{kw.get('vel')}`") from exc
            if not (1 <= vel <= 127):
                raise ValueError(f"vel `{vel}` out of range 1..127")
            merge_raw = str(kw.get("merge", "true") or "true").strip().lower()
            if merge_raw not in ("true", "false", "1", "0", "yes", "no"):
                raise ValueError(f"Invalid merge `{merge_raw}` (expected true|false)")
            merge_existing = merge_raw in ("true", "1", "yes")
            rm_raw = str(kw.get("respect_mask", "true") or "true").strip().lower()
            if rm_raw not in ("true", "false", "1", "0", "yes", "no"):
                raise ValueError(f"Invalid respect_mask `{rm_raw}` (expected true|false)")
            respect_mask = rm_raw in ("true", "1", "yes")

            mask_payload: Mapping[str, Any] | None = None
            mask_enforced = False
            if respect_mask:
                mp_id = str(pnode.metadata.get("mask_phrase_id") or "").strip()
                if mp_id == "__track_context__":
                    from core.track_harmony import build_track_context_mask_for_phrase
                    kn = g.get_tag_node("project.key")
                    dk = str(kn.payload.get("value", "C major")) if (kn is not None and kn.kind == "text") else "C major"
                    ctx_pl = build_track_context_mask_for_phrase(g, pnode, default_key=dk)
                    if ctx_pl is not None and ctx_pl.get("notes"):
                        mask_payload = ctx_pl
                        mask_enforced = bool(pnode.metadata.get("mask_enforce", True))
                elif mp_id and mp_id != pid and mp_id in g:
                    mp_node = g.get(mp_id)
                    if mp_node.kind == "phrase":
                        mask_payload = mp_node.payload
                        mask_enforced = bool(pnode.metadata.get("mask_enforce", True))

            cur_notes = list(pnode.payload.get("notes") or [])
            new_notes, affected_indices = apply_paint_spans_to_notes(
                cur_notes,
                spans,
                velocity=vel,
                merge_existing=merge_existing,
                mask_payload=mask_payload,
                mask_enforced=mask_enforced,
            )
            if not affected_indices:
                raise ValueError("Blocked by Phrase Mask — click Free to paint outside chords")

            new_payload = copy.deepcopy(pnode.payload)
            new_payload["notes"] = new_notes
            bpb = max(0.25, float(beats_per_bar(str(new_payload.get("time_sig") or "4/4"))))
            cur_bars = max(1.0, float(new_payload.get("length_bars", 4.0)))
            max_end = max(
                (float(nt.get("start_beat", 0.0)) + float(nt.get("dur_beats", 0.5)) for nt in new_notes),
                default=0.0,
            )
            if max_end > cur_bars * bpb + 1e-4:
                new_payload["length_bars"] = max(cur_bars, float(math.ceil((max_end - 1e-4) / bpb)))

            g.update_node(pid, payload=new_payload)
            c._save()

            data = {
                "action": "phrase_paint",
                "phrase_id": pid,
                "affected_indices": affected_indices,
                "note_count": len(new_notes),
                "painted_count": len(affected_indices),
                "mask_enforced": mask_enforced,
                "node": g.get(pid).to_dict(),
            }
            canon = format_command(
                "phrase.paint",
                pid,
                spans=format_paint_spans(spans),
                vel=vel if vel != 96 else None,
                merge="false" if not merge_existing else None,
                respect_mask="false" if not respect_mask else None,
            )
            msg = f"✎ Painted {len(affected_indices)} note(s) on `{pid}`"
            return msg, data, True, canon

        if v == "track.swap_clip":
            if len(args) < 3:
                raise ValueError("Usage: track.swap_clip <track_id> <clip_id> <new_source_id>")
            tid = self._resolve_node_ref(args[0])
            cid = str(args[1]).strip()
            new_sid = self._resolve_node_ref(args[2])
            tr = g.get(tid)
            if tr.kind != "track":
                raise TypeError(f"Expected `track` node, got `{tr.kind}` ({tid})")
            if not tr.is_editable:
                raise ImmutableNodeError(f"Track `{tid}` is derived/immutable — thaw it first")
            new_src = g.get(new_sid)
            if new_src.kind not in ("realization", "phrase", "track"):
                raise TypeError(f"Swap target must be `realization`, `phrase`, or `track`, got `{new_src.kind}` ({new_sid})")
            if new_src.kind == "track":
                if new_sid == tid or tid in g.downstream(new_sid):
                    raise ValueError(f"Cannot swap clip to track `{new_sid}` — would create a cycle")
            tp = tr.payload_copy()
            clips = [dict(x) for x in (tp.get("clips") or ())]
            target_idx = next((i for i, x in enumerate(clips) if str(x.get("clip_id")) == cid), None)
            if target_idx is None:
                raise KeyError(f"Clip `{cid}` not found on track `{tid}`")
            cl = clips[target_idx]
            old_sid = str(cl.get("source_node_id") or cl.get("realization_id") or "")
            if old_sid == new_sid:
                return (
                    f"Clip `{cid}` already uses `{new_sid}`",
                    {"track": tr.to_dict(), "clip_id": cid, "source_node_id": new_sid, "changed": False},
                    False,
                    format_command("track.swap_clip", tid, cid, new_sid),
                )
            cl["source_node_id"] = new_sid
            if new_src.kind == "realization":
                cl["realization_id"] = new_sid
                new_dur = float(Decimal(str(new_src.payload.get("duration_sec", "0"))))
                if cl.get("trim_end_sec") is not None and new_dur > 0.0:
                    if float(Decimal(str(cl["trim_end_sec"]))) > new_dur + 1e-4:
                        cl.pop("trim_end_sec", None)
                if cl.get("trim_start_sec") is not None and new_dur > 0.0:
                    if float(Decimal(str(cl["trim_start_sec"]))) >= max(0.0, new_dur - 0.05):
                        cl["trim_start_sec"] = "0"
            else:
                cl.pop("realization_id", None)
                cl.pop("trim_end_sec", None)
                cl["trim_start_sec"] = "0"
            clips[target_idx] = cl
            tp["clips"] = clips
            res = c.update_node(tid, {"payload": tp})
            res["clip_id"] = cid
            res["old_source_id"] = old_sid
            res["source_node_id"] = new_sid
            res["changed"] = True
            if new_src.kind == "realization":
                self._call_hook("on_realization_selected", new_sid)
            new_lbl = str(new_src.name or new_src.label or new_sid)
            return (
                f"⇄ Swapped clip `{cid}` → {new_lbl}",
                res,
                True,
                format_command("track.swap_clip", tid, cid, new_sid),
            )

        if v == "phrase.gesture_draw":
            if not args or "pts" not in kw:
                raise ValueError(
                    "Usage: phrase.gesture_draw <phrase_id> brush=<arc|cloud|ribbon|wave|erase> pts=<b:p[:t],...> "
                    "[snap=free|key|mask] [vel=84] [density=0.5] [spread=5] [harmony=fifth] [param=knob.cutoff] [seed=1]"
                )
            from core.gesture_canvas import (
                VALID_GESTURE_BRUSHES,
                VALID_RIBBON_HARMONIES,
                VALID_SNAP_MODES,
                erase_notes_by_stroke,
                mask_pcs_at_beat,
                parse_stroke_points,
                simplify_wave_stroke,
                synthesize_arc_stroke,
                synthesize_cloud_stroke,
                synthesize_ribbon_stroke,
            )
            from core.harmony import scale_pitch_classes

            pid = self._resolve_node_ref(args[0])
            pnode = g.get(pid)
            if pnode.kind != "phrase":
                raise TypeError(f"Expected `phrase` node, got `{pnode.kind}` ({pid})")
            if not pnode.is_editable:
                raise ValueError(f"Phrase `{pid}` is derived/immutable — click ☀ Thaw to draw on a copy")

            brush = str(kw.get("brush") or "arc").strip().lower()
            if brush not in VALID_GESTURE_BRUSHES:
                raise ValueError(f"Unknown gesture brush `{brush}` (expected {'|'.join(VALID_GESTURE_BRUSHES)})")
            snap_raw = str(kw.get("snap") or "free").strip().lower()
            snap_mode = {"strict": "mask", "loose": "mask_loose", "color": "mask_loose", "mask+": "mask_loose"}.get(snap_raw, snap_raw)
            if snap_mode not in VALID_SNAP_MODES:
                raise ValueError(f"Unknown snap mode `{snap_mode}` (expected {'|'.join(VALID_SNAP_MODES)})")
            pts = parse_stroke_points(kw["pts"])

            p = pnode.payload_copy()
            bpb = beats_per_bar(str(p.get("time_sig") or "4/4"))
            min_b = -float(Decimal(str(p.get("lead_in_beats", 0) or 0)))
            max_b = max(1.0, float(Decimal(str(p.get("length_bars", 4)))) * bpb)
            vel = max(1, min(127, int(round(float(kw.get("vel", "84"))))))
            density = max(0.05, min(1.0, float(kw.get("density", "0.5"))))
            spread = max(0.5, min(24.0, float(kw.get("spread", "5.0"))))
            harmony_m = str(kw.get("harmony") or "fifth").strip().lower()
            if harmony_m not in VALID_RIBBON_HARMONIES:
                harmony_m = "fifth"
            seed_i = int(kw.get("seed", "1"))

            # Resolve optional pitch-class snap set (`key` or time-varying beat-by-beat `mask`/`mask_loose`, `BUG-129`)
            snap_pcs: tuple[int, ...] | None = None
            snap_pcs_fn: Any = None
            if snap_mode in ("key", "mask", "mask_loose"):
                kn = g.get_tag_node("project.key")
                key_s = kn.as_text() if kn is not None else "C major"
                try:
                    snap_pcs = tuple(sorted(scale_pitch_classes(key_s)))
                except Exception:
                    snap_pcs = None
                if snap_mode in ("mask", "mask_loose"):
                    mask_id = str(kw.get("mask_phrase") or pnode.metadata.get("mask_phrase_id") or "").strip()
                    mask_pl: Mapping[str, Any] | None = None
                    if mask_id == "__track_context__":
                        from core.track_harmony import build_track_context_mask_for_phrase

                        ctx_pl = build_track_context_mask_for_phrase(g, pnode, default_key=key_s)
                        if ctx_pl is not None and ctx_pl.get("notes"):
                            mask_pl = ctx_pl
                    elif mask_id and mask_id != pid and mask_id in g and g.get(mask_id).kind == "phrase":
                        mask_pl = g.get(mask_id).payload
                    if mask_pl is not None:
                        _mpl = mask_pl
                        _fb_pcs = snap_pcs
                        _is_loose = snap_mode == "mask_loose"
                        snap_pcs_fn = (
                            lambda b_val, _m=_mpl, _fb=_fb_pcs, _ls=_is_loose: mask_pcs_at_beat(
                                b_val, _m, fallback_pcs=_fb, loose=_ls
                            )
                        )

            if brush == "wave":
                param = str(kw.get("param") or "knob.cutoff").strip().lower()
                if not param:
                    raise ValueError("`brush=wave` requires `param=knob.<id>`")
                y_lo = float(kw.get("y_min", "36.0"))
                y_hi = float(kw.get("y_max", "84.0"))
                curve_pts = simplify_wave_stroke(pts, y_min=y_lo, y_max=y_hi, min_beat=min_b, max_beat=max_b)
                if len(curve_pts) < 2:
                    raise ValueError("Wave stroke produced fewer than 2 curve points")
                b_start = min(pt.beat for pt in pts)
                b_start = max(min_b, min(max_b - 0.1, b_start))
                dur_b = max(0.25, float(curve_pts[-1]["beat"]))
                lbl = param[5:] if param.startswith("knob.") else param
                undo_before = len(g._undo_stack)
                autos = [dict(a) for a in (p.get("automations") or ())]
                existing_idx = next((i for i, a in enumerate(autos) if str(a.get("param") or "").lower() == param), None)
                if existing_idx is not None and str(autos[existing_idx].get("curve_node_id") or "") in g:
                    cid_wave = str(autos[existing_idx]["curve_node_id"])
                    cp = g.get(cid_wave).payload_copy()
                    cp["target_param"] = param
                    cp["points"] = curve_pts
                    g.update_node(cid_wave, payload=cp)
                    autos[existing_idx]["start_beat"] = Decimal(f"{b_start:.4f}".rstrip("0").rstrip(".") or "0")
                    autos[existing_idx]["duration_beats"] = Decimal(f"{dur_b:.4f}".rstrip("0").rstrip(".") or "1")
                else:
                    c_node = g.create_node(
                        "curve",
                        {"target_param": param, "unit": "", "points": curve_pts},
                        name=f"Phrase: {lbl}",
                        label=f"{pnode.name or pid} · {lbl}",
                    )
                    cid_wave = c_node.id
                    autos.append({
                        "auto_id": f"pauto_{cid_wave}",
                        "curve_node_id": cid_wave,
                        "param": param,
                        "start_beat": Decimal(f"{b_start:.4f}".rstrip("0").rstrip(".") or "0"),
                        "duration_beats": Decimal(f"{dur_b:.4f}".rstrip("0").rstrip(".") or "1"),
                        "label": lbl,
                    })
                p["automations"] = autos
                g.update_node(pid, payload=p)
                _collapse_undo(g, undo_before)
                c._save()
                canon = format_command("phrase.gesture_draw", pid, brush="wave", pts=kw["pts"], param=param)
                return (
                    f"∿ Sculpted {param} wave ({len(curve_pts)} pts)",
                    {"node": g.get(pid).to_dict(), "curve_id": cid_wave, "param": param, "point_count": len(curve_pts)},
                    True,
                    canon,
                )

            existing_notes = list(p.get("notes") or ())
            if brush == "erase":
                br = float(kw.get("beat_r", "0.42"))
                pr = float(kw.get("pitch_r", "2.0"))
                kept, removed = erase_notes_by_stroke(existing_notes, pts, beat_radius=br, pitch_radius=pr)
                if removed == 0:
                    return (
                        "Gesture erase touched 0 notes",
                        {"node": pnode.to_dict(), "removed": 0},
                        False,
                        format_command("phrase.gesture_draw", pid, brush="erase", pts=kw["pts"]),
                    )
                p["notes"] = kept
                res = c.update_node(pid, {"payload": p})
                canon = format_command("phrase.gesture_draw", pid, brush="erase", pts=kw["pts"])
                return f"× Gesture erased {removed} note(s)", {**res, "removed": removed}, True, canon

            if brush == "arc":
                added = synthesize_arc_stroke(
                    pts, snap_pcs=snap_pcs, snap_pcs_fn=snap_pcs_fn, vel_base=vel, density=density, min_beat=min_b, max_beat=max_b
                )
            elif brush == "cloud":
                added = synthesize_cloud_stroke(
                    pts,
                    snap_pcs=snap_pcs,
                    snap_pcs_fn=snap_pcs_fn,
                    vel_base=vel,
                    spread_st=spread,
                    density=density,
                    seed=seed_i,
                    min_beat=min_b,
                    max_beat=max_b,
                )
            else:
                added = synthesize_ribbon_stroke(
                    pts, snap_pcs=snap_pcs, snap_pcs_fn=snap_pcs_fn, vel_base=vel, harmony_mode=harmony_m, min_beat=min_b, max_beat=max_b,
                )

            if not added:
                return (
                    f"Gesture {brush} produced 0 notes",
                    {"node": pnode.to_dict(), "added": 0},
                    False,
                    format_command("phrase.gesture_draw", pid, brush=brush, pts=kw["pts"]),
                )
            merged_notes = existing_notes + added
            merged_notes.sort(key=lambda nt: (float(Decimal(str(nt.get("start_beat", 0)))), int(nt.get("pitch", 60))))
            p["notes"] = merged_notes
            res = c.update_node(pid, {"payload": p})
            canon = format_command(
                "phrase.gesture_draw",
                pid,
                brush=brush,
                pts=kw["pts"],
                snap=snap_mode if snap_mode != "free" else None,
                vel=vel if vel != 84 else None,
                density=density if abs(density - 0.5) > 1e-4 else None,
                spread=spread if brush == "cloud" else None,
                harmony=harmony_m if brush == "ribbon" else None,
                seed=seed_i if brush == "cloud" else None,
            )
            return f"∿ Gesture {brush} added {len(added)} note(s)", {**res, "added": len(added), "brush": brush}, True, canon

        return None
