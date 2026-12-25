"""Microtonal Tuning CommandBus Verbs (`ui/cmd/tuning.py`, `WRK-074` / `SPEC-069`).

Verbs:
  - `tuning.set <voice_id|project> preset=<id> [root=<midi|C4>] [a4=<hz>]`
  - `tuning.load <voice_id|project> path=<file.scl> [root=<midi|C4>] [a4=<hz>]`
  - `tuning.clear <voice_id|project>`
  - `tuning.info [voice_id|project]`
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import re
import shutil
from typing import Any

from core.tuning import (
    BUILTIN_TUNING_DEFS,
    find_project_tuning_node,
    midi_to_note_name,
    normalize_tuning_spec,
    parse_note_name_or_midi,
    parse_scl_text,
    resolve_effective_tuning_spec,
    tuning_from_spec,
)

from .shared import *  # noqa: F401,F403

_SAFE_SCL_RE = re.compile(r"[^A-Za-z0-9._\-]+")


class CmdTuningMixin:
    @staticmethod
    def _is_project_target(raw: str) -> bool:
        return raw.strip().lower() in ("project", "#project", "global", "default", "#project.tuning")

    def _apply_tuning_to_target(
        self,
        c: StudioApp,
        g: Any,
        target_raw: str,
        spec: dict[str, Any] | None,
    ) -> tuple[str, dict[str, Any]]:
        if self._is_project_target(target_raw):
            tn = find_project_tuning_node(g)
            val_str = json.dumps(spec, sort_keys=True, separators=(",", ":")) if spec is not None else ""
            if tn is None:
                if spec is None:
                    return "project", {"target": "project", "tuning": None}
                res = c.create_node(
                    {
                        "kind": "text",
                        "payload": {"value": val_str, "language": "", "role": "tuning"},
                        "name": "Project Tuning",
                        "label": "Project Tuning",
                    }
                )
                nid = str(res["node"]["id"])
                c.bind_tag({"tag": "project.tuning", "node_id": nid})
                return "project", {"target": "project", "node_id": nid, "tuning": spec}
            tp = tn.payload_copy()
            tp["value"] = val_str
            res = c.update_node(tn.id, {"payload": tp})
            return "project", {"target": "project", "node_id": tn.id, "tuning": spec, **res}

        vid = self._resolve_node_ref(target_raw)
        vn = g.get(vid)
        if vn.kind != "voice":
            raise TypeError(f"Expected `voice` node or `project`, got `{vn.kind}` ({vid})")
        if not vn.is_editable:
            raise ImmutableNodeError(f"Derived voice `{vid}` is immutable")
        vp = vn.payload_copy()
        dp = dict(vp.get("default_params") or {})
        if spec is None:
            dp.pop("tuning", None)
        else:
            dp["tuning"] = spec
        vp["default_params"] = dp
        res = c.update_node(vid, {"payload": vp})
        return vid, {"target": vid, "tuning": spec, **res}

    def _existing_tuning_defaults(self, g: Any, target_raw: str) -> tuple[int, float]:
        if self._is_project_target(target_raw):
            spec, _ = resolve_effective_tuning_spec(g, None)
        else:
            vid = self._resolve_node_ref(target_raw)
            vn = g.get(vid)
            spec, _ = resolve_effective_tuning_spec(g, vn.payload if vn.kind == "voice" else None)
        if spec:
            return int(spec.get("root_midi", 60)), float(spec.get("a4_hz", 440.0))
        return 60, 440.0

    def _dispatch_tuning(
        self,
        cmd: ParsedCommand,
        v: str,
        args: tuple[str, ...],
        kw: dict[str, str],
        c: StudioApp,
        g: Any,
    ) -> tuple[str, dict[str, Any], bool, str] | None:
        if v not in ("tuning.set", "tuning.load", "tuning.clear", "tuning.info"):
            return None

        if v == "tuning.info":
            target_raw = args[0] if args else "project"
            voice_p = None
            if not self._is_project_target(target_raw):
                vid = self._resolve_node_ref(target_raw)
                vn = g.get(vid)
                if vn.kind != "voice":
                    raise TypeError(f"Expected `voice` or `project`, got `{vn.kind}` ({vid})")
                voice_p = vn.payload
                target_lbl = vid
            else:
                target_lbl = "project"
            spec, src_nid = resolve_effective_tuning_spec(g, voice_p)
            tbl = tuning_from_spec(spec)
            if tbl is None:
                return (
                    f"{target_lbl}: 12-TET (A4=440 Hz)",
                    {"target": target_lbl, "tuning": None, "source_node_id": src_nid, "sample_hz": {60: 261.6256, 69: 440.0}},
                    False,
                    format_command("tuning.info", target_lbl),
                )
            sample_hz = {m: round(tbl.midi_to_hz(m), 4) for m in range(tbl.root_midi, min(128, tbl.root_midi + tbl.scale.degree_count + 1))}
            return (
                f"{target_lbl}: {tbl.summary_label()}",
                {
                    "target": target_lbl,
                    "tuning": spec,
                    "source_node_id": src_nid,
                    "degrees": tbl.scale.degree_count,
                    "period_cents": round(tbl.scale.period_cents, 4),
                    "sample_hz": sample_hz,
                },
                False,
                format_command("tuning.info", target_lbl),
            )

        if len(args) < 1:
            raise ValueError(f"Usage: {v} <voice_id|project> ...")
        target_raw = args[0]

        if v == "tuning.clear":
            tgt, data = self._apply_tuning_to_target(c, g, target_raw, None)
            canon = format_command("tuning.clear", tgt)
            return f"Cleared tuning on `{tgt}` (12-TET A4=440 Hz)", data, True, canon

        if v == "tuning.set":
            cur_root, cur_a4 = self._existing_tuning_defaults(g, target_raw)
            cur_spec: dict[str, Any] | None = None
            if self._is_project_target(target_raw):
                cur_spec, _ = resolve_effective_tuning_spec(g, None)
            else:
                vn0 = g.get(self._resolve_node_ref(target_raw))
                if vn0.kind == "voice":
                    dp0 = vn0.payload.get("default_params") or {}
                    cur_spec = dp0.get("tuning") if isinstance(dp0, dict) else None
            preset = str(kw.get("preset") or (cur_spec.get("preset") if isinstance(cur_spec, dict) else "12tet")).strip().lower()
            root_m = parse_note_name_or_midi(kw["root"]) if "root" in kw else cur_root
            a4_hz = float(kw["a4"]) if "a4" in kw else cur_a4
            raw_spec: dict[str, Any] = {"preset": preset, "root_midi": root_m, "a4_hz": a4_hz}
            if preset == "custom" and isinstance(cur_spec, dict):
                raw_spec["scl_text"] = cur_spec.get("scl_text", "")
                if cur_spec.get("name"):
                    raw_spec["name"] = cur_spec["name"]
                if cur_spec.get("scl_path"):
                    raw_spec["scl_path"] = cur_spec["scl_path"]
            norm = normalize_tuning_spec(raw_spec)
            tgt, data = self._apply_tuning_to_target(c, g, target_raw, norm)
            tbl = tuning_from_spec(norm)
            summary = f"Tuning `{tgt}` -> {tbl.summary_label()}" if tbl is not None else f"Tuning `{tgt}` -> 12-TET (A4=440 Hz)"
            canon_kw: dict[str, Any] = {"preset": preset, "root": midi_to_note_name(root_m)}
            if abs(a4_hz - 440.0) > 1e-4:
                canon_kw["a4"] = round(a4_hz, 4)
            canon = format_command("tuning.set", tgt, **canon_kw)
            return summary, data, True, canon

        if v == "tuning.load":
            raw_path = str(kw.get("path") or (args[1] if len(args) > 1 else "")).strip()
            if not raw_path:
                raise ValueError("Usage: tuning.load <voice_id|project> path=<file.scl> [root=<midi|C4>] [a4=<hz>]")
            scl_file = Path(raw_path).expanduser()
            if not scl_file.is_absolute():
                pdir = getattr(c, "project_dir", None)
                if pdir is not None and (Path(pdir) / scl_file).is_file():
                    scl_file = (Path(pdir) / scl_file).resolve()
            if not scl_file.is_file():
                raise FileNotFoundError(f"Scala `.scl` file not found: {raw_path}")
            scl_text = scl_file.read_text(encoding="utf-8", errors="replace")
            scale = parse_scl_text(scl_text, name=str(kw.get("name") or scl_file.stem))
            cur_root, cur_a4 = self._existing_tuning_defaults(g, target_raw)
            root_m = parse_note_name_or_midi(kw["root"]) if "root" in kw else cur_root
            a4_hz = float(kw["a4"]) if "a4" in kw else cur_a4

            # Optionally copy `.scl` into project `assets/tunings/` for clean bundle portability
            copy_asset = str(kw.get("copy", "true")).strip().lower() not in ("0", "false", "no")
            scl_path_stored = str(scl_file.resolve())
            pdir = getattr(c, "project_dir", None)
            if copy_asset and pdir is not None:
                pdir_p = Path(pdir).resolve()
                sha12 = hashlib.sha256(scl_text.encode("utf-8")).hexdigest()[:12]
                safe_nm = _SAFE_SCL_RE.sub("_", scl_file.name).strip("._") or "scale.scl"
                dst = pdir_p / "assets" / "tunings" / f"{sha12}_{safe_nm}"
                dst.parent.mkdir(parents=True, exist_ok=True)
                if not dst.is_file():
                    shutil.copy2(scl_file, dst)
                scl_path_stored = f"assets/tunings/{dst.name}"

            norm = normalize_tuning_spec(
                {
                    "preset": "custom",
                    "name": scale.name,
                    "root_midi": root_m,
                    "a4_hz": a4_hz,
                    "scl_text": scl_text,
                    "scl_path": scl_path_stored,
                }
            )
            tgt, data = self._apply_tuning_to_target(c, g, target_raw, norm)
            tbl = tuning_from_spec(norm)
            assert tbl is not None
            canon = format_command(
                "tuning.load", tgt, path=scl_path_stored, root=midi_to_note_name(root_m), a4=round(a4_hz, 4)
            )
            return f"Loaded Scala `.scl` on `{tgt}` -> {tbl.summary_label()}", data, True, canon

        return None
