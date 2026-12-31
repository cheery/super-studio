#!/usr/bin/env python3
"""Compact LLM & power-user song/catalog inspector for Super Studio.

Usage:
    python3 tools/studio_info.py --catalog
    python3 tools/studio_info.py --project ~/super-studio-projects/talven_hiljaisuus
"""
from __future__ import annotations

import argparse
from decimal import Decimal
import math
from pathlib import Path
import sys
from typing import Any

_ROOT = Path(__file__).resolve().parent.parent
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from core import ProvenanceGraph, beats_per_bar
from core.kinds import _VALID_FX_TYPES
from core.track_context import build_combined_staff_notes, project_track_staves
from engine.wasm_cartridge import discover_cartridges
from engine.wasm_fx import discover_fx_cartridges
from ui.commands import FX_MODULE_DEFAULTS

_PC_NAMES = ("C", "C#", "D", "Eb", "E", "F", "F#", "G", "Ab", "A", "Bb", "B")


def _mname(pitch: int) -> str:
    return f"{_PC_NAMES[int(pitch) % 12]}{int(pitch) // 12 - 1}"


def format_catalog() -> str:
    lines: list[str] = ["=== SUPER STUDIO COMPOSER CATALOG ===", ""]
    lines.append(f"Valid fx_chain module types ({len(_VALID_FX_TYPES)}): {', '.join(sorted(_VALID_FX_TYPES))}")
    for mtype in sorted(FX_MODULE_DEFAULTS):
        defs = {k: v for k, v in FX_MODULE_DEFAULTS[mtype].items() if k != "type"}
        lines.append(f"  fx.{mtype}: {defs}")

    synths = discover_cartridges()
    lines.append(f"\nWASM Synth Cartridges ({len(synths)}):")
    for c in synths:
        knobs = ", ".join(f"{k.id}={k.default:g}" for k in c.knobs)
        tip = f" | TIP: {c.playing_tips}" if getattr(c, "playing_tips", "") else ""
        lines.append(f"  {c.id} [{c.family or 'synth'}]: {c.name}")
        lines.append(f"    knobs: {knobs}{tip}")

    fxs = discover_fx_cartridges()
    lines.append(f"\nWASM FX Cartridges ({len(fxs)}):")
    for c in fxs:
        knobs = ", ".join(f"{k.id}={k.default:g}" for k in c.knobs)
        lines.append(f"  {c.id} [{c.family or 'fx'}]: {c.name} | knobs: {knobs}")
    return "\n".join(lines)


def format_project_report(project_dir: Path, *, track_id: str | None = None) -> str:
    gpath = project_dir / "studio.json" if project_dir.is_dir() else project_dir
    if not gpath.is_file():
        raise FileNotFoundError(f"Project file not found: {gpath}")
    g = ProvenanceGraph.load_json(gpath)

    title_n = g.get_tag_node("project.title")
    album_n = g.get_tag_node("project.album")
    notes_n = g.get_tag_node("project.notes")
    bpm_n = g.get_tag_node("project.bpm")
    key_n = g.get_tag_node("project.key")
    title = title_n.as_text() if title_n is not None else gpath.parent.name
    album = album_n.as_text().strip() if album_n is not None else ""
    notes = notes_n.as_text().strip() if notes_n is not None else ""
    bpm = float(bpm_n.as_decimal()) if bpm_n is not None else 120.0
    key_s = key_n.as_text() if key_n is not None else "C major"

    album_part = f" | Album: {album}" if album else ""
    lines: list[str] = [
        f"=== PROJECT: {title} ({gpath.parent}) ===",
        f"BPM: {bpm:g} | Key: {key_s}{album_part} | Nodes: {len(g.nodes())} | Stale: {sum(1 for n in g.nodes() if g.is_stale(n.id))}",
    ]
    if notes:
        first_note = next((ln.strip() for ln in notes.splitlines() if ln.strip()), "")
        if first_note:
            lines.append(f"Notes: {first_note}")

    tracks = list(g.nodes(kind="track"))
    tr = None
    if track_id and track_id in g and g.get(track_id).kind == "track":
        tr = g.get(track_id)
    else:
        tr = next((t for t in tracks if t.metadata.get("active") is True), None) or (tracks[0] if tracks else None)

    if tr is not None:
        ts = str(tr.payload.get("time_sig") or "4/4")
        bpb = max(0.25, beats_per_bar(ts))
        staves = project_track_staves(g, tr.id, bpm=bpm, include_muted=True)
        markers = {int(round(float(Decimal(str(m.get("beat", 0)))) / bpb)) + 1: str(m.get("label", "")) for m in (tr.payload.get("markers") or ())}
        lines.append(
            f"\nActive Track: {tr.id} ({tr.name}) | {tr.payload.get('length_bars')} bars ({ts}) | "
            f"{len(tr.payload.get('clips') or ())} clips | {len(tr.payload.get('automations') or ())} automations"
        )
        from core.song_forms import analyze_track_form
        f_rep = analyze_track_form(g, tr)
        lines.append(f"  Form: {f_rep.summary} | density={list(f_rep.density_arc)}")
        if f_rep.familiarity == "familiar":
            lines.append(f"  Tip:  {f_rep.nudge}")
        for au in tr.payload.get("automations") or ():
            cid = str(au.get("curve_node_id") or "")
            pts = g.get(cid).payload.get("points") if cid in g else ()
            pts_s = ", ".join(f"b{p['beat']}={p['value']}" for p in (pts or ())[:8])
            lines.append(
                f"  auto {au.get('auto_id')}: {au.get('channel')}.{au.get('param')} "
                f"@b{au.get('start_beat')}+{au.get('duration_beats')}b [{pts_s}]"
            )

        # Bar-by-bar vertical harmony table across all projected Track staves!
        if staves:
            staff_notes = [(st, build_combined_staff_notes(g, st)) for st in staves]
            max_end = max(
                (
                    float(Decimal(str(n.get("start_beat", 0)))) + float(Decimal(str(n.get("dur_beats", n.get("duration_beats", 0.5)))))
                    for _st, ns in staff_notes
                    for n in ns
                ),
                default=float(Decimal(str(tr.payload.get("length_bars", 8)))) * bpb,
            )
            n_bars = max(1, int(math.ceil(max_end / bpb)))
            lines.append(f"\n=== VERTICAL HARMONY TABLE ({len(staves)} staves x {n_bars} bars) ===")
            hdr_cols = [f"{st.label[:14]}({st.channel})" for st in staves]
            lines.append("Bar  | " + " | ".join(f"{c:<22s}" for c in hdr_cols))
            lines.append("-----+" + "+".join("-" * 24 for _ in staves))
            for bar_i in range(1, n_bars + 1):
                if bar_i in markers:
                    lines.append(f"  >> {markers[bar_i]}")
                b0 = (bar_i - 1) * bpb
                b1 = bar_i * bpb
                cells: list[str] = []
                for _st, ns in staff_notes:
                    hits: list[str] = []
                    vels: list[int] = []
                    for n in ns:
                        nb = float(Decimal(str(n.get("start_beat", 0))))
                        nd = float(Decimal(str(n.get("dur_beats", n.get("duration_beats", 0.5)))))
                        if nb < b1 - 1e-4 and nb + nd > b0 + 1e-4:
                            tag = _mname(int(n.get("pitch", 60)))
                            if nb < b0 - 1e-4:
                                tag = f"({tag})"
                            if tag not in hits:
                                hits.append(tag)
                            vels.append(int(n.get("velocity", 90)))
                    if not hits:
                        cells.append("—")
                    else:
                        vr = f"v{min(vels)}" if min(vels) == max(vels) else f"v{min(vels)}-{max(vels)}"
                        cell = f"{','.join(hits[:4])} {vr}"
                        cells.append(cell[:22])
                lines.append(f"B{bar_i:02d}  | " + " | ".join(f"{c:<22s}" for c in cells))

    lines.append("\n=== VOICES ===")
    for v in g.nodes(kind="voice"):
        dp = v.payload.get("default_params") or {}
        knobs = dp.get("knobs") if isinstance(dp.get("knobs"), dict) else {}
        k_s = f" knobs={knobs}" if knobs else ""
        lines.append(f"  {v.id} ({v.name}): {v.payload.get('role')} | {v.payload.get('engine_id')}:{v.payload.get('model_ref')}{k_s}")

    lines.append("\n=== MIXER ===")
    for ch in g.nodes(kind="mix_channel"):
        gn = g.get(ch.payload["gain_node_id"]).as_decimal() if ch.payload.get("gain_node_id") in g else "?"
        pn = g.get(ch.payload["pan_node_id"]).as_decimal() if ch.payload.get("pan_node_id") in g else "?"
        fx = g.get(ch.payload["fx_chain_node_id"]) if ch.payload.get("fx_chain_node_id") in g else None
        mods = [f"{m.get('type')}{':' + m.get('cartridge_id') if m.get('cartridge_id') else ''}" for m in (fx.payload.get("modules") or ()) if m.get("enabled", True)] if fx else []
        sends = [f"{s.get('target_channel_id')}={g.get(s['level_node_id']).as_decimal()}" for s in (ch.payload.get("sends") or ()) if s.get("level_node_id") in g]
        lines.append(f"  {ch.id} ({ch.name}, ch={ch.payload.get('channel_key')}): {gn}dB pan={pn} sends={sends} fx={mods}")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Inspect Super Studio composer catalog or project vertical harmony.")
    ap.add_argument("--catalog", action="store_true", help="Print valid FX types and all WASM synth/FX cartridges with knobs & tips.")
    ap.add_argument("--project", type=Path, help="Project directory (or studio.json path) to inspect.")
    ap.add_argument("--track", type=str, default=None, help="Optional track_id override.")
    args = ap.parse_args(argv)
    if not args.catalog and not args.project:
        ap.print_help()
        return 2
    if args.catalog:
        print(format_catalog())
    if args.project:
        if args.catalog:
            print()
        print(format_project_report(args.project.expanduser(), track_id=args.track))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
