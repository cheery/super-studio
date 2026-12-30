"""StudioApp render, mixer, track & bounce command mixin extracted from `ui/server.py` (`WRK-107`)."""
from __future__ import annotations

import json
import re
from decimal import Decimal
from pathlib import Path
from typing import Any, Mapping

from core import (
    MissingNodeError,
    Node,
    PayloadValidationError,
)
from engine.mixer_dsp import FX_ROLE_PRESETS
from engine.registry import list_available_adapters
from engine.stem_engine import DEFAULT_STEM_MODEL_REF
from engine.stem_planner import resolve_stem_instrument


class StudioCommandsMixin:
    """Extracted render, voice/channel/FX, track/score bounce & fork methods for `StudioApp`."""

    def resolve_render_anchor(
        self,
        phrase_id: str,
        voice_id: str,
        *,
        seed: int = 42,
        engine_id: str | None = None,
    ) -> Node | None:
        """Ship-anchor lookup: return an existing non-stale `Realization` matching `(phrase, voice, seed)`."""
        with self._lock:
            hit = self.runner.find_anchored_realization(
                self.graph, phrase_id, voice_id, seed=int(seed), engine_id=engine_id
            )
            if hit is not None or engine_id is not None:
                return hit
            # When browsing with default voice engine, also surface an existing `guide_synth` take for the same pair
            return self.runner.find_anchored_realization(
                self.graph, phrase_id, voice_id, seed=int(seed), engine_id="guide_synth"
            )

    def command_render(self, body: Mapping[str, Any]) -> dict[str, Any]:
        with self._lock:
            phrase_id = str(body["phrase_id"])
            voice_id = str(body["voice_id"])
            seed_node_id = body.get("seed_node_id")
            if seed_node_id is not None and str(seed_node_id) in self.graph:
                s_existing = self.graph.get(str(seed_node_id))
                seed_val = int(s_existing.as_decimal()) if s_existing.kind == "decimal" else int(body.get("seed", 42))
            else:
                seed_val = int(body.get("seed", 42))
            created_seed_id: str | None = None

            # Ship-anchor fast-path BEFORE allocating any new seed node!
            anchored = self.runner.find_anchored_realization(
                self.graph,
                phrase_id,
                voice_id,
                seed=seed_val,
                engine_id=body.get("engine_id"),
                bpm_node_id=body.get("bpm_node_id"),
                key_node_id=body.get("key_node_id"),
                song_map_id=body.get("song_map_id"),
                lyrics_node_id=body.get("lyrics_node_id"),
                prefix_realization_id=body.get("prefix_realization_id"),
                section_name=str(body.get("section_name", "")),
                params=body.get("params"),
                sample_rate=int(body.get("sample_rate", 48000)),
            )
            if anchored is not None:
                return {
                    "node": self._serialize_node(anchored),
                    "audio_url": f"/api/audio/{anchored.payload['audio_sha256']}.wav",
                    "cache_hit": True,
                    "warnings": [],
                    "state": self.get_state(),
                }

            # BUG-011 fix: each realization gets its OWN private unnamed `Decimal` seed node by default
            # (reusing an existing private seed node for the exact same phrase+voice+seed for cache hits!)
            if seed_node_id is None:
                for n in self.graph.nodes(kind="realization"):
                    if not n.is_derived or n.origin is None or not hasattr(n.origin, "inputs"):
                        continue
                    inps = n.origin.inputs
                    if inps.get("phrase") == (phrase_id,) and inps.get("voice") == (voice_id,) and "seed" in inps:
                        cand_sid = inps["seed"][0]
                        cand_s = self.graph.get(cand_sid)
                        if (
                            cand_s.kind == "decimal"
                            and int(cand_s.as_decimal()) == seed_val
                            and len(self.graph.downstream(cand_sid, recursive=False)) <= 1
                        ):
                            seed_node_id = cand_sid
                            break
                if seed_node_id is None:
                    s_node = self.graph.create_node(
                        "decimal",
                        {"value": Decimal(str(seed_val)), "unit": "seed"},
                        name="",
                        label=f"Seed ({seed_val})",
                    )
                    seed_node_id = s_node.id
                    created_seed_id = s_node.id

            try:
                ex = self.runner.render_realization(
                    self.graph,
                    phrase_id,
                    voice_id,
                    bpm_node_id=body.get("bpm_node_id"),
                    key_node_id=body.get("key_node_id"),
                    song_map_id=body.get("song_map_id"),
                    lyrics_node_id=body.get("lyrics_node_id"),
                    seed_node_id=seed_node_id,
                    prefix_realization_id=body.get("prefix_realization_id"),
                    section_name=str(body.get("section_name", "")),
                    seed=seed_val,
                    params=body.get("params"),
                    engine_id=body.get("engine_id"),
                    sample_rate=int(body.get("sample_rate", 48000)),
                    name=str(body.get("name", "")),
                    label=str(body.get("label", "")),
                )
            except Exception:
                if created_seed_id and created_seed_id in self.graph and not self.graph.downstream(created_seed_id, recursive=False):
                    self.graph.delete_node(created_seed_id)
                raise
            if ex.cache_hit and created_seed_id and created_seed_id in self.graph and not self.graph.downstream(created_seed_id, recursive=False):
                self.graph.delete_node(created_seed_id)
            # Optionally auto-assign freshly rendered audio to a mix channel if requested
            channel_id = body.get("assign_channel_id")
            if channel_id and channel_id in self.graph:
                ch = self.graph.get(str(channel_id))
                if ch.kind == "mix_channel" and ch.is_editable:
                    cp = ch.payload_copy()
                    cp["source_node_id"] = ex.node.id
                    cp["placements"] = [{"realization_id": ex.node.id, "start_bar": 0}]
                    self.graph.update_node(ch.id, cp)
            self._save()
            return {
                "node": self._serialize_node(ex.node),
                "audio_url": f"/api/audio/{ex.node.payload['audio_sha256']}.wav",
                "cache_hit": ex.cache_hit,
                "warnings": list(ex.warnings),
                "state": self.get_state(),
            }

    def prepare_render_placeholder(self, body: Mapping[str, Any]) -> dict[str, Any]:
        """Phase 1 for async `render.run`: validate & return cache hit or empty `pending=True` placeholder (`SPEC-023`)."""
        with self._lock:
            phrase_id = str(body["phrase_id"])
            voice_id = str(body["voice_id"])
            seed_node_id = body.get("seed_node_id")
            if seed_node_id is not None and str(seed_node_id) in self.graph:
                s_existing = self.graph.get(str(seed_node_id))
                seed_val = int(s_existing.as_decimal()) if s_existing.kind == "decimal" else int(body.get("seed", 42))
            else:
                seed_val = int(body.get("seed", 42))
            created_seed_id: str | None = None

            # Ship-anchor fast-path BEFORE allocating any new seed node!
            anchored = self.runner.find_anchored_realization(
                self.graph,
                phrase_id,
                voice_id,
                seed=seed_val,
                engine_id=body.get("engine_id"),
                bpm_node_id=body.get("bpm_node_id"),
                key_node_id=body.get("key_node_id"),
                song_map_id=body.get("song_map_id"),
                lyrics_node_id=body.get("lyrics_node_id"),
                prefix_realization_id=body.get("prefix_realization_id"),
                section_name=str(body.get("section_name", "")),
                params=body.get("params"),
                sample_rate=int(body.get("sample_rate", 48000)),
            )
            if anchored is not None:
                return {
                    "node": self._serialize_node(anchored),
                    "audio_url": f"/api/audio/{anchored.payload['audio_sha256']}.wav",
                    "cache_hit": True,
                    "queued": False,
                    "warnings": [],
                }

            if seed_node_id is None:
                for n in self.graph.nodes(kind="realization"):
                    if not n.is_derived or n.origin is None or not hasattr(n.origin, "inputs"):
                        continue
                    inps = n.origin.inputs
                    if inps.get("phrase") == (phrase_id,) and inps.get("voice") == (voice_id,) and "seed" in inps:
                        cand_sid = inps["seed"][0]
                        cand_s = self.graph.get(cand_sid)
                        if (
                            cand_s.kind == "decimal"
                            and int(cand_s.as_decimal()) == seed_val
                            and len(self.graph.downstream(cand_sid, recursive=False)) <= 1
                        ):
                            seed_node_id = cand_sid
                            break
                if seed_node_id is None:
                    s_node = self.graph.create_node(
                        "decimal",
                        {"value": Decimal(str(seed_val)), "unit": "seed"},
                        name="",
                        label=f"Seed ({seed_val})",
                    )
                    seed_node_id = s_node.id
                    created_seed_id = s_node.id

            try:
                node, cache_hit = self.runner.prepare_realization_placeholder(
                    self.graph,
                    phrase_id,
                    voice_id,
                    bpm_node_id=body.get("bpm_node_id"),
                    key_node_id=body.get("key_node_id"),
                    song_map_id=body.get("song_map_id"),
                    lyrics_node_id=body.get("lyrics_node_id"),
                    seed_node_id=seed_node_id,
                    prefix_realization_id=body.get("prefix_realization_id"),
                    section_name=str(body.get("section_name", "")),
                    seed=seed_val,
                    params=body.get("params"),
                    engine_id=body.get("engine_id"),
                    sample_rate=int(body.get("sample_rate", 48000)),
                    name=str(body.get("name", "")),
                    label=str(body.get("label", "")),
                )
            except Exception:
                if created_seed_id and created_seed_id in self.graph and not self.graph.downstream(created_seed_id, recursive=False):
                    self.graph.delete_node(created_seed_id)
                raise
            if cache_hit and created_seed_id and created_seed_id in self.graph and not self.graph.downstream(created_seed_id, recursive=False):
                self.graph.delete_node(created_seed_id)
            if not cache_hit:
                self._save()
            sha = str(node.payload.get("audio_sha256", ""))
            return {
                "node": self._serialize_node(node),
                "audio_url": f"/api/audio/{sha}.wav" if sha else "",
                "cache_hit": cache_hit,
                "queued": not cache_hit,
                "warnings": [],
            }

    def prepare_arrangement_placeholder(self, body: Mapping[str, Any]) -> dict[str, Any]:
        """Phase 1 for async `track.render`: return cache hit or empty `pending=True` placeholder (`SPEC-023`)."""
        with self._lock:
            track_id = str(body["track_id"])
            mixer_id = body.get("mixer_id")
            if mixer_id is None:
                master_node = self.graph.get_tag_node("project.master")
                mixer_id = master_node.id if master_node is not None and master_node.kind == "mix_board" else None
            node, cache_hit = self.runner.prepare_arrangement_placeholder(
                self.graph,
                track_id,
                str(mixer_id) if mixer_id else None,
                bpm_node_id=body.get("bpm_node_id"),
                sample_rate=int(body.get("sample_rate", 48000)),
                name=str(body.get("name", "")),
                label=str(body.get("label", "")),
            )
            if not cache_hit:
                self._save()
            sha = str(node.payload.get("audio_sha256", ""))
            return {
                "node": self._serialize_node(node),
                "audio_url": f"/api/audio/{sha}.wav" if sha else "",
                "cache_hit": cache_hit,
                "queued": not cache_hit,
                "warnings": [],
            }

    def plan_stale_recompute(self, *, node_id: str | None = None, active_only: bool = False) -> list[str]:
        """Return topological list of stale derived node IDs to queue (`SPEC-023`)."""
        with self._lock:
            return list(self.runner.plan_stale_recompute_ids(self.graph, node_id=node_id, active_only=active_only))

    def execute_async_recompute_node(self, node_id: str) -> dict[str, Any]:
        """Lock-free 3-phase recompute for one node: snapshot (<2ms) -> compute (no lock!) -> commit (<1ms)."""
        with self._lock:
            job, did_inline, inline_warns = self.runner.snapshot_async_recompute(self.graph, node_id)
            if job is None:
                if did_inline:
                    self._save()
                node_d = self._serialize_node(self.graph.get(node_id)) if node_id in self.graph else None
                return {
                    "node_id": node_id,
                    "node": node_d,
                    "refreshed": did_inline,
                    "warnings": list(inline_warns),
                    "deleted": node_d is None,
                    "stale_after_commit": self.graph.is_stale(node_id) if node_id in self.graph else False,
                }

        # Phase 2: HEAVY AUDIO/DSP COMPUTE RUNS COMPLETELY OUTSIDE `self._lock`!
        payload, warns = self.runner.execute_async_job(job)

        # Phase 3: Commit in-place with exact snapshotted provenance hashes
        with self._lock:
            committed = self.runner.commit_async_job(self.graph, job, payload)
            if committed is None:
                return {
                    "node_id": node_id,
                    "node": None,
                    "refreshed": False,
                    "warnings": list(warns),
                    "deleted": True,
                    "stale_after_commit": False,
                }
            self._save()
            return {
                "node_id": node_id,
                "node": self._serialize_node(committed),
                "refreshed": True,
                "warnings": list(warns),
                "deleted": False,
                "stale_after_commit": self.graph.is_stale(committed.id),
            }

    def command_create_voice(self, body: Mapping[str, Any]) -> dict[str, Any]:
        """Create a new Super-Instrument `voice` node paired with its private `text` caption node."""
        with self._lock:
            role = str(body.get("role", "instrument")).strip().lower()
            if role not in ("vocal", "instrument"):
                role = "instrument"
            v_name = str(body.get("name", "New Vocal" if role == "vocal" else "New Instrument")).strip()
            default_eng = "finnish_svs" if role == "vocal" else "stem_synth"
            engine_id = str(body.get("engine_id", default_eng)).strip() or default_eng
            avail = list_available_adapters()
            if engine_id == "stem_synth":
                default_ref = DEFAULT_STEM_MODEL_REF
            elif engine_id == "finnish_svs":
                default_ref = "finnish_svs_v2"
            elif engine_id == "guide_synth":
                default_ref = "guide_synth"
            else:
                default_ref = "stage5_fi_vocal_xl" if role == "vocal" else "stage2_xl_super"
            model_ref = str(body.get("model_ref", default_ref)).strip()
            if engine_id == "stem_synth":
                inst = resolve_stem_instrument(str(body.get("instrument") or "piano"))
                rec_params: dict[str, Any] = {"instrument": inst}
            elif engine_id in ("finnish_svs", "wasm_synth", "guide_synth"):
                rec_params = {}
            else:
                rec_params = dict(avail[model_ref].spec.recommended_params) if model_ref in avail else (
                    {"steps": 32, "guidance_scale": 2.6, "decoder_scale": 0.82, "lyric_lora_scale": 1.0, "use_adg": True, "shift": 3.0}
                    if role == "vocal"
                    else {"steps": 24, "guidance_scale": 2.0, "decoder_scale": 1.0, "use_adg": True, "shift": 3.0}
                )
            default_caption = (
                "clear expressive Finnish vocal, intimate dry close mic"
                if role == "vocal"
                else "clean dry solo acoustic instrument, studio close mic"
            )
            cap_text = str(body.get("caption", default_caption))
            cap_node = self.graph.create_node(
                "text",
                {"value": cap_text, "language": "en", "role": "caption"},
                name="",
                label=f"{v_name} Caption",
            )
            voice = self.graph.create_node(
                "voice",
                {
                    "name": v_name,
                    "role": role,
                    "caption": "",
                    "caption_node_id": cap_node.id,
                    "engine_id": engine_id,
                    "model_ref": model_ref,
                    "default_params": rec_params,
                },
                name=v_name,
                label=v_name,
            )
            self._save()
            return {"node": self._serialize_node(voice), "state": self.get_state()}

    def command_create_channel(self, body: Mapping[str, Any]) -> dict[str, Any]:
        """Create a new `mix_channel` with private unnamed `gain`, `pan`, and `fx_chain` nodes & attach to a board."""
        with self._lock:
            ch_name = str(body.get("name", "Channel")).strip() or "Channel"
            ch_key = str(body.get("channel_key", "")).strip()
            preset = str(body.get("preset", "")).strip()
            modules = FX_ROLE_PRESETS.get(preset, []) if preset else []
            g_node = self.graph.create_node("decimal", {"value": Decimal("0"), "unit": "dB"}, name="")
            p_node = self.graph.create_node("decimal", {"value": Decimal("0"), "unit": "pan"}, name="")
            fx_node = self.graph.create_node("fx_chain", {"modules": modules, "preset": preset}, name="")
            ch_payload: dict[str, Any] = {
                "name": ch_name,
                "gain_node_id": g_node.id,
                "pan_node_id": p_node.id,
                "fx_chain_node_id": fx_node.id,
                "sends": [],
            }
            if ch_key:
                ch_payload["channel_key"] = ch_key
            ch = self.graph.create_node(
                "mix_channel",
                ch_payload,
                name=ch_name,
                label=f"Mix: {ch_name}",
            )
            board_id = body.get("board_id")
            if board_id and str(board_id) in self.graph:
                board = self.graph.get(str(board_id))
                if board.kind == "mix_board" and board.is_editable:
                    bp = board.payload_copy()
                    bp["channel_ids"] = [*bp.get("channel_ids", []), ch.id]
                    self.graph.update_node(board.id, bp)
            self._save()
            return {"node": self._serialize_node(ch), "state": self.get_state()}

    def command_delete_channel(self, body: Mapping[str, Any]) -> dict[str, Any]:
        """Atomically detach & delete a `mix_channel` (cleaning board `channel_ids`, `sends`, and sidechain refs)."""
        with self._lock:
            ch_id = str(body["channel_id"])
            ch = self.graph.get(ch_id)
            if ch.kind != "mix_channel":
                raise TypeError(f"Expected `mix_channel` node, got `{ch.kind}` ({ch_id})")

            undo_depth = len(self.graph._undo_stack)
            orphan_send_lvl_ids: list[str] = []

            # 1. Detach from all mix_boards' channel_ids and sends
            for bd in list(self.graph.nodes(kind="mix_board")):
                if not bd.is_editable:
                    continue
                bp = bd.payload_copy()
                changed = False
                cids = list(bp.get("channel_ids") or ())
                if ch_id in cids:
                    bp["channel_ids"] = [c for c in cids if c != ch_id]
                    changed = True
                if ch_id in (bp.get("muted_channel_ids") or ()):
                    bp["muted_channel_ids"] = [c for c in bp["muted_channel_ids"] if c != ch_id]
                    if not bp["muted_channel_ids"]:
                        bp.pop("muted_channel_ids", None)
                    changed = True
                raw_sends = bp.get("sends")
                if isinstance(raw_sends, list):
                    kept = [s for s in raw_sends if s.get("target_channel_id") != ch_id]
                    for s in raw_sends:
                        if s.get("target_channel_id") == ch_id and s.get("level_node_id"):
                            orphan_send_lvl_ids.append(str(s["level_node_id"]))
                    if len(kept) != len(raw_sends):
                        bp["sends"] = kept
                        changed = True
                if changed:
                    self.graph.update_node(bd.id, bp)

            # 2. Remove sends targeting this channel from all other mix_channels
            for other in list(self.graph.nodes(kind="mix_channel")):
                if other.id == ch_id or not other.is_editable:
                    continue
                raw_sends = other.payload.get("sends")
                if not isinstance(raw_sends, list):
                    continue
                if any(s.get("target_channel_id") == ch_id for s in raw_sends):
                    op = other.payload_copy()
                    kept = []
                    for s in op["sends"]:
                        if s.get("target_channel_id") == ch_id:
                            if s.get("level_node_id"):
                                orphan_send_lvl_ids.append(str(s["level_node_id"]))
                        else:
                            kept.append(s)
                    op["sends"] = kept
                    self.graph.update_node(other.id, op)

            # 3. Clear any fx_chain sidechain references pointing to this channel
            for fx in list(self.graph.nodes(kind="fx_chain")):
                if not fx.is_editable:
                    continue
                mods = fx.payload.get("modules") or []
                if any(m.get("sidechain_node_id") == ch_id for m in mods):
                    fp = fx.payload_copy()
                    for m in fp["modules"]:
                        if m.get("sidechain_node_id") == ch_id:
                            m.pop("sidechain_node_id", None)
                    self.graph.update_node(fx.id, fp)

            # 4. Delete the channel node itself (and any orphaned private send level nodes)
            deleted_ids = list(self.graph.delete_node(ch_id, cascade=True))
            for lvl_id in orphan_send_lvl_ids:
                if lvl_id in self.graph:
                    ln = self.graph.get(lvl_id)
                    if not ln.is_named and not self.graph.owner_ids(lvl_id) and not self.graph.tags_for_node(lvl_id):
                        deleted_ids.extend(self.graph.delete_node(lvl_id))

            # Collapse intermediate undo frames so one Ctrl+Z restores the channel + board/send wiring atomically
            if len(self.graph._undo_stack) > undo_depth + 1:
                del self.graph._undo_stack[undo_depth + 1 :]

            self._save()
            return {"deleted_ids": deleted_ids, "state": self.get_state()}

    def command_apply_fx(self, body: Mapping[str, Any]) -> dict[str, Any]:
        with self._lock:
            ex = self.runner.apply_fx_chain(
                self.graph,
                str(body["source_realization_id"]),
                str(body["fx_chain_id"]),
                sample_rate=int(body.get("sample_rate", 48000)),
                name=str(body.get("name", "")),
                label=str(body.get("label", "")),
            )
            self._save()
            return {
                "node": self._serialize_node(ex.node),
                "audio_url": f"/api/audio/{ex.node.payload['audio_sha256']}.wav",
                "cache_hit": ex.cache_hit,
                "state": self.get_state(),
            }

    def command_bounce_mix(self, body: Mapping[str, Any]) -> dict[str, Any]:
        with self._lock:
            ex = self.runner.bounce_mix_board(
                self.graph,
                str(body["board_id"]),
                bpm_node_id=body.get("bpm_node_id"),
                sample_rate=int(body.get("sample_rate", 48000)),
                name=str(body.get("name", "")),
                label=str(body.get("label", "")),
            )
            self._save()
            return {
                "node": self._serialize_node(ex.node),
                "audio_url": f"/api/audio/{ex.node.payload['audio_sha256']}.wav",
                "cache_hit": ex.cache_hit,
                "state": self.get_state(),
            }

    def command_render_arrangement(self, body: Mapping[str, Any]) -> dict[str, Any]:
        """Render a `track` against a `mix_board` (`render(Track, Mixer) -> AudioClip`, Spec 007)."""
        with self._lock:
            track_id = str(body["track_id"])
            mixer_id = body.get("mixer_id")
            if mixer_id is None:
                master_node = self.graph.get_tag_node("project.master")
                mixer_id = master_node.id if master_node is not None and master_node.kind == "mix_board" else None
            ex = self.runner.render_track_against_mixer(
                self.graph,
                track_id,
                str(mixer_id) if mixer_id else None,
                bpm_node_id=body.get("bpm_node_id"),
                sample_rate=int(body.get("sample_rate", 48000)),
                name=str(body.get("name", "")),
                label=str(body.get("label", "")),
            )
            self._save()
            metrics = ex.node.payload.get("metrics") or {}
            return {
                "node": self._serialize_node(ex.node),
                "audio_url": f"/api/audio/{ex.node.payload['audio_sha256']}.wav",
                "cache_hit": ex.cache_hit,
                "warnings": list(ex.warnings),
                "unmapped_channels": list(metrics.get("unmapped_channels") or ()),
                "state": self.get_state(),
            }

    def command_add_automation(self, body: Mapping[str, Any]) -> dict[str, Any]:
        """Create a private `curve` node and attach it to a `track` (validating non-overlap atomically)."""
        with self._lock:
            track_id = str(body["track_id"])
            tr = self.graph.get(track_id)
            if tr.kind != "track":
                raise TypeError(f"Expected `track` node, got `{tr.kind}` ({track_id})")
            param = str(body.get("param", "gain_db")).strip() or "gain_db"
            channel = str(body.get("channel", "master")).strip() or "master"
            unit = (
                "dB" if param == "gain_db"
                else ("pan" if param == "pan" else ("bpm" if param == "bpm" else ("send" if param.lower().startswith("send.") else str(body.get("unit", "")))))
            )
            dur_beats = Decimal(str(body.get("duration_beats", 4)))
            raw_points = body.get("points") or [{"beat": 0, "value": -12}, {"beat": dur_beats, "value": 0}]
            interpolation = str(body.get("interpolation", "linear"))
            curve_name = str(body.get("name", "")).strip()
            curve_label = str(body.get("label", "")).strip() or f"{channel}.{param}"

            curve_node = self.graph.create_node(
                "curve",
                {"points": raw_points, "target_param": param, "interpolation": interpolation, "unit": unit},
                name=curve_name,
                label=curve_label,
            )
            try:
                tp = tr.payload_copy()
                autos = list(tp.get("automations") or [])
                autos.append(
                    {
                        "auto_id": str(body.get("auto_id") or f"auto_{len(autos) + 1}_{curve_node.id[-4:]}"),
                        "curve_node_id": curve_node.id,
                        "lane_id": str(body.get("lane_id") or (tp["lanes"][-1]["lane_id"] if tp.get("lanes") else "lane_1")),
                        "channel": channel,
                        "param": param,
                        "start_beat": body.get("start_beat", 0),
                        "duration_beats": body.get("duration_beats", 4),
                        "label": curve_label,
                    }
                )
                tp["automations"] = autos
                updated = self.graph.update_node(track_id, tp)
            except Exception:
                # Roll back orphan private curve if track overlap validation rejected it!
                if curve_node.id in self.graph:
                    self.graph.delete_node(curve_node.id)
                raise
            self._save()
            return {
                "curve": self._serialize_node(curve_node),
                "track": self._serialize_node(updated),
                "state": self.get_state(),
            }

    def prepare_score_to_track_async(self, body: Mapping[str, Any]) -> dict[str, Any]:
        """Non-blocking `< 2 ms` Score→Track prep: creates `pending=True` take placeholders and returns queued IDs."""
        with self._lock:
            score_id = str(body["score_id"])
            res, queued_ids = self.runner.prepare_score_to_track_async(
                self.graph,
                score_id,
                seed=int(body.get("seed", 42)),
                track_name=str(body.get("track_name", "")),
                engine_override=(str(body["engine_id"]) if body.get("engine_id") else None),
                track_id=(str(body["track_id"]) if body.get("track_id") else None),
            )
            self._save()
            return {
                "track": self._serialize_node(res.track_node),
                "track_id": res.track_node.id,
                "realization_ids": list(res.realization_ids),
                "queued_ids": list(queued_ids),
                "rendered_count": res.rendered_count,
                "reused_count": res.reused_count,
                "warnings": list(res.warnings),
            }

    def command_score_to_track(self, body: Mapping[str, Any]) -> dict[str, Any]:
        """Render all active staves of a `score` node into a multi-lane `track` (`SPEC-032`)."""
        with self._lock:
            score_id = str(body["score_id"])
            res = self.runner.render_score_to_track(
                self.graph,
                score_id,
                seed=int(body.get("seed", 42)),
                track_name=str(body.get("track_name", "")),
                engine_override=(str(body["engine_id"]) if body.get("engine_id") else None),
                track_id=(str(body["track_id"]) if body.get("track_id") else None),
            )
            self._save()
            return {
                "track": self._serialize_node(res.track_node),
                "track_id": res.track_node.id,
                "realization_ids": list(res.realization_ids),
                "rendered_count": res.rendered_count,
                "reused_count": res.reused_count,
                "warnings": list(res.warnings),
            }

    def command_freeze_track_drafts(self, body: Mapping[str, Any]) -> dict[str, Any]:
        """Freeze all direct `draft_phrase` clips on a `track` into canonical `realization` takes (`SPEC-063`)."""
        with self._lock:
            track_id = str(body["track_id"])
            res = self.runner.freeze_track_drafts(
                self.graph,
                track_id,
                seed=int(body.get("seed", 42)),
                engine_override=(str(body["engine_id"]) if body.get("engine_id") else None),
                placeholder_only=bool(body.get("placeholder_only", False)),
            )
            if res["frozen_ids"]:
                self._save()
            return {
                "track": self._serialize_node(res["track_node"]),
                "track_id": res["track_node"].id,
                "frozen_ids": list(res["frozen_ids"]),
                "queued_ids": list(res["queued_ids"]),
                "warnings": list(res["warnings"]),
            }

    def command_bounce_track(self, body: Mapping[str, Any]) -> dict[str, Any]:
        with self._lock:
            track_id = str(body["track_id"])
            ex = self.runner.bounce_track(
                self.graph,
                track_id,
                bpm_node_id=body.get("bpm_node_id"),
                song_map_id=body.get("song_map_id"),
                sample_rate=int(body.get("sample_rate", 48000)),
                label=str(body.get("label", "")),
            )
            channel_id = body.get("assign_channel_id")
            if channel_id and channel_id in self.graph:
                ch = self.graph.get(str(channel_id))
                if ch.kind == "mix_channel" and ch.is_editable:
                    cp = ch.payload_copy()
                    cp["placements"] = [{"realization_id": ex.node.id, "start_bar": 0}]
                    self.graph.update_node(ch.id, cp)
            self._save()
            return {
                "node": self._serialize_node(ex.node),
                "audio_url": f"/api/audio/{ex.node.payload['audio_sha256']}.wav",
                "cache_hit": ex.cache_hit,
                "state": self.get_state(),
            }

    def command_fork_render(self, node_id: str, body: Mapping[str, Any]) -> dict[str, Any]:
        """Fork an existing derived realization with a new Voice (1-click model upgrade / A/B)."""
        with self._lock:
            src = self.graph.get(node_id)
            if not src.is_derived or src.origin is None:
                raise ValueError(f"Node `{node_id}` is not a derived realization")
            assert hasattr(src.origin, "inputs")
            inputs = src.origin.inputs
            phrase_id = str(body.get("phrase_id") or inputs["phrase"][0])
            voice_id = str(body.get("voice_id") or inputs["voice"][0])
            lyrics_id = body.get("lyrics_node_id") or (inputs["lyrics"][0] if "lyrics" in inputs else None)
            seed = int(body.get("seed", src.origin.params.get("seed", 42)))
            engine_id = body.get("engine_id")
            return self.command_render(
                {
                    "phrase_id": phrase_id,
                    "voice_id": voice_id,
                    "lyrics_node_id": lyrics_id,
                    "section_name": str(body.get("section_name", src.payload.get("section_name", ""))),
                    "seed": seed,
                    "engine_id": engine_id,
                    "params": body.get("params"),
                    "label": body.get("label", ""),
                }
            )


