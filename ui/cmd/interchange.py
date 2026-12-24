"""CommandBus handlers for `import.midi`, `export.midi`, `export.musicxml`, and `export.pdf` (`SPEC-047` / `WRK-055`)."""
from __future__ import annotations

from decimal import Decimal
from pathlib import Path
from typing import Any

from core.interchange import (
    MidiTrackData,
    StaffExportSpec,
    export_musicxml,
    export_sheet_pdf,
    read_midi_file,
    write_midi_file,
)
from engine.project_io import slugify_project_name
from .shared import *  # noqa: F401,F403


def _collect_staves_for_node(g: Any, node: Any, *, default_key: str) -> tuple[str, list[StaffExportSpec]]:
    """Build `(title, [StaffExportSpec, ...])` from a `phrase` or `score` DAG node."""
    if node.kind == "phrase":
        pl = node.payload
        name = str(node.name or pl.get("name") or node.id)
        notes = list(pl.get("notes") or ())
        rgrid = node.metadata.get("rhythm_grid") if isinstance(node.metadata, dict) else None
        spec = StaffExportSpec(
            name=name,
            notes=notes,
            length_bars=float(Decimal(str(pl.get("length_bars", 4)))),
            time_sig=str(pl.get("time_sig") or "4/4"),
            key=default_key,
            clef="auto",
            rhythm_grid=rgrid,
            key_changes=pl.get("key_changes"),
        )
        return name, [spec]

    if node.kind == "score":
        pl = node.payload
        sc_title = str(node.name or pl.get("name") or node.id)
        sc_key = str(pl.get("key") or "").strip() or default_key
        sc_ts = str(pl.get("time_sig") or "4/4")
        sc_bars = float(Decimal(str(pl.get("length_bars", 4))))
        staves_out: list[StaffExportSpec] = []
        for idx, st in enumerate(pl.get("staves") or ()):
            pid = str(st.get("phrase_id") or "")
            if not pid or pid not in g:
                continue
            pn = g.get(pid)
            if pn.kind != "phrase":
                continue
            vid = str(st.get("voice_id") or "")
            vnode = g.get(vid) if (vid and vid in g and g.get(vid).kind == "voice") else None
            v_pl = vnode.payload if vnode is not None else None
            rgrid = pn.metadata.get("rhythm_grid") if isinstance(pn.metadata, dict) else None
            st_disp = (
                str(st.get("label") or "").strip()
                or (vnode.name or vnode.label if vnode is not None else "")
                or (pn.name or str(pn.payload.get("name") or ""))
                or f"Staff {idx + 1}"
            )
            staves_out.append(
                StaffExportSpec(
                    name=st_disp,
                    notes=list(pn.payload.get("notes") or ()),
                    length_bars=max(sc_bars, float(Decimal(str(pn.payload.get("length_bars", 4))))),
                    time_sig=sc_ts,
                    key=sc_key,
                    clef=str(st.get("clef") or "auto"),
                    voice_payload=v_pl,
                    rhythm_grid=rgrid,
                    channel=idx % 15 if (idx % 15) != 9 else 10,
                    key_changes=pl.get("key_changes"),
                )
            )
        if not staves_out:
            raise ValueError(f"Score `{node.id}` has no staves to export")
        return sc_title, staves_out

    raise TypeError(f"Notation export requires a `phrase` or `score` node, got `{node.kind}` ({node.id})")


def _collect_midi_tracks_for_node(g: Any, node: Any, *, default_key: str) -> tuple[str, list[MidiTrackData], str]:
    """Build `(title, [MidiTrackData, ...], time_sig)` from `phrase`, `score`, or `track`."""
    if node.kind in ("phrase", "score"):
        title, specs = _collect_staves_for_node(g, node, default_key=default_key)
        ts = specs[0].time_sig if specs else "4/4"
        tracks: list[MidiTrackData] = []
        for idx, sp in enumerate(specs):
            is_perc = sp.clef == "percussion"
            tracks.append(
                MidiTrackData(
                    name=sp.name,
                    notes=tuple(sp.notes),
                    channel=9 if is_perc else (sp.channel if sp.channel != 9 else 10),
                    is_percussion=is_perc,
                    length_bars=max(1, int(round(sp.length_bars))),
                    time_sig=sp.time_sig,
                )
            )
        return title, tracks, ts

    if node.kind == "track":
        # Collect phrase notes from each placed realization (offset by clip start_beat!)
        tr_name = str(node.name or node.payload.get("name") or node.id)
        ts = str(node.payload.get("time_sig") or "4/4")
        by_lane: dict[str, list[dict[str, Any]]] = {}
        for cl in node.payload.get("clips") or ():
            src_id = str(cl.get("source_node_id") or cl.get("realization_id") or "")
            if not src_id or src_id not in g:
                continue
            src = g.get(src_id)
            if src.kind != "realization" or src.origin is None or not hasattr(src.origin, "inputs"):
                continue
            p_ids = src.origin.inputs.get("phrase") or ()
            if not p_ids or p_ids[0] not in g:
                continue
            pn = g.get(p_ids[0])
            if pn.kind != "phrase":
                continue
            c_start = float(Decimal(str(cl.get("start_beat", 0))))
            lane_key = str(cl.get("channel") or cl.get("lane_id") or "track")
            dst = by_lane.setdefault(lane_key, [])
            for n in pn.payload.get("notes") or ():
                sb = float(Decimal(str(n.get("start_beat", 0)))) + c_start
                item = {
                    "start_beat": f"{sb:.4f}".rstrip("0").rstrip(".") or "0",
                    "dur_beats": str(n.get("dur_beats", "0.5")),
                    "pitch": int(n.get("pitch", 60)),
                    "velocity": int(n.get("velocity", 92)),
                }
                if n.get("syllable"):
                    item["syllable"] = str(n["syllable"])
                dst.append(item)
        if not by_lane:
            raise ValueError(f"Track `{node.id}` has no phrase-backed clips to export as MIDI")
        tracks_t: list[MidiTrackData] = []
        for idx, (lk, lnotes) in enumerate(by_lane.items()):
            lnotes.sort(key=lambda x: (float(x["start_beat"]), int(x["pitch"])))
            is_perc = lk.lower() in ("drums", "percussion", "kit")
            ch = 9 if is_perc else (idx % 15 if idx % 15 != 9 else 10)
            tracks_t.append(MidiTrackData(name=lk, notes=tuple(lnotes), channel=ch, is_percussion=is_perc, time_sig=ts))
        return tr_name, tracks_t, ts

    raise TypeError(f"MIDI export requires a `phrase`, `score`, or `track` node, got `{node.kind}` ({node.id})")


class CmdInterchangeMixin:
    def _dispatch_interchange(
        self,
        cmd: ParsedCommand,
        v: str,
        args: tuple[str, ...],
        kw: dict[str, str],
        c: StudioApp,
        g: Any,
    ) -> tuple[str, dict[str, Any], bool, str] | None:
        if v == "import.midi":
            raw_path = str(kw.get("path") or (args[0] if args else "")).strip()
            if not raw_path:
                raise ValueError("Usage: import.midi <path.mid> [create_score=auto|true|false] [set_bpm=false]")
            doc = read_midi_file(raw_path)
            if not doc.tracks:
                raise ValueError(f"MIDI file `{Path(raw_path).name}` contains no playable notes")

            stem = Path(raw_path).stem
            created_phrase_ids: list[str] = []
            for idx, tr in enumerate(doc.tracks):
                p_name = tr.name if (tr.name and tr.name != f"Track {idx + 1}") else f"{stem} #{idx + 1}"
                if len(doc.tracks) == 1 and tr.name in ("", "Track 1", "Track 2"):
                    p_name = stem
                lyrics_parts = [str(n.get("syllable") or "").strip() for n in tr.notes if n.get("syllable")]
                res_p = c.create_node({
                    "kind": "phrase",
                    "name": p_name,
                    "label": p_name,
                    "payload": {
                        "name": p_name,
                        "length_bars": tr.length_bars,
                        "time_sig": tr.time_sig,
                        "notes": list(tr.notes),
                        "lyrics_text": " ".join(lyrics_parts),
                        "language": "fi",
                    },
                })
                created_phrase_ids.append(str(res_p["node"]["id"]))

            # Optionally set project BPM only when explicitly requested
            if _as_bool(kw.get("set_bpm"), False):
                bpm_n = g.get_tag_node("project.bpm")
                if bpm_n is not None and bpm_n.is_editable:
                    bp = bpm_n.payload_copy()
                    bp["value"] = Decimal(str(round(doc.bpm, 2)))
                    c.update_node(bpm_n.id, {"payload": bp})

            # For multi-track MIDI files, also create a convenient multi-stave Partituuri `score`!
            create_sc_raw = str(kw.get("create_score", "auto")).strip().lower()
            want_score = (create_sc_raw == "true") or (create_sc_raw == "auto" and len(created_phrase_ids) >= 2)
            created_score_id: str | None = None
            if want_score:
                voices = g.nodes(kind="voice")
                default_vid = voices[0].id if voices else ""
                staves = []
                for idx, (pid, tr) in enumerate(zip(created_phrase_ids, doc.tracks)):
                    staves.append({
                        "staff_id": f"st_{idx + 1}",
                        "label": tr.name[:24] or f"Part {idx + 1}",
                        "phrase_id": pid,
                        "voice_id": default_vid,
                        "clef": "percussion" if tr.is_percussion else "auto",
                        "channel": slugify_project_name(tr.name) or f"ch_{idx + 1}",
                        "mute": False,
                        "solo": False,
                    })
                res_sc = c.create_node({
                    "kind": "score",
                    "name": stem,
                    "label": f"Score: {stem}",
                    "payload": {
                        "name": stem,
                        "length_bars": max(tr.length_bars for tr in doc.tracks),
                        "time_sig": doc.time_sig,
                        "key": doc.key,
                        "staves": staves,
                    },
                })
                created_score_id = str(res_sc["node"]["id"])

            focus_id = created_score_id or created_phrase_ids[0]
            self._call_hook("on_graph_changed")
            self._call_hook("view_focus", focus_id, True)
            msg = (
                f"Imported MIDI `{Path(raw_path).name}`: {len(created_phrase_ids)} phrase(s)"
                + (f" + Score `{created_score_id}`" if created_score_id else "")
                + f" ({doc.bpm:g} BPM · {doc.time_sig})"
            )
            data = {
                "phrase_ids": created_phrase_ids,
                "score_id": created_score_id,
                "bpm": doc.bpm,
                "time_sig": doc.time_sig,
                "key": doc.key,
                "focus_id": focus_id,
            }
            return msg, data, True, format_command("import.midi", str(Path(raw_path).expanduser().resolve()))

        if v in ("export.midi", "export.musicxml", "export.pdf"):
            if len(args) < 1:
                raise ValueError(f"Usage: {v} <node_id> [path=<output_file>]")
            nid = self._resolve_node_ref(args[0])
            node = g.get(nid)
            bpm_n = g.get_tag_node("project.bpm")
            bpm = float(bpm_n.as_decimal()) if (bpm_n is not None and bpm_n.kind == "decimal") else 120.0
            key_n = g.get_tag_node("project.key")
            key_s = key_n.as_text().strip() if (key_n is not None and key_n.kind == "text") else "C major"

            raw_out = str(kw.get("path") or "").strip()
            ext_map = {"export.midi": ".mid", "export.musicxml": ".musicxml", "export.pdf": ".pdf"}
            ext = ext_map[v]

            if v == "export.midi":
                title, tracks, ts = _collect_midi_tracks_for_node(g, node, default_key=key_s)
                stem = slugify_project_name(title) or node.id
                out_p = Path(raw_out).expanduser().resolve() if raw_out else (c.project_dir / "exports" / f"{stem}{ext}")
                write_midi_file(out_p, tracks, bpm=bpm, time_sig=ts, key=key_s)
                note_cnt = sum(len(t.notes) for t in tracks)
                msg = f"Exported MIDI -> {out_p.name} ({len(tracks)} track(s), {note_cnt} notes)"
                return msg, {"path": str(out_p), "tracks": len(tracks), "notes": note_cnt}, False, format_command(v, nid, path=str(out_p))

            title, specs = _collect_staves_for_node(g, node, default_key=key_s)
            stem = slugify_project_name(title) or node.id
            out_p = Path(raw_out).expanduser().resolve() if raw_out else (c.project_dir / "exports" / f"{stem}{ext}")
            out_p.parent.mkdir(parents=True, exist_ok=True)
            ts = specs[0].time_sig if specs else "4/4"

            if v == "export.musicxml":
                xml_str = export_musicxml(specs, title=title, bpm=bpm, key=specs[0].key or key_s, time_sig=ts)
                out_p.write_text(xml_str, encoding="utf-8")
                msg = f"Exported MusicXML -> {out_p.name} ({len(specs)} staff/staves)"
                return msg, {"path": str(out_p), "staves": len(specs), "bytes": len(xml_str.encode('utf-8'))}, False, format_command(v, nid, path=str(out_p))

            pdf_bytes = export_sheet_pdf(specs, title=title, bpm=bpm, key=specs[0].key or key_s, time_sig=ts)
            out_p.write_bytes(pdf_bytes)
            msg = f"Exported Sheet PDF -> {out_p.name} ({len(specs)} staff/staves, {len(pdf_bytes) // 1024} KB)"
            return msg, {"path": str(out_p), "staves": len(specs), "bytes": len(pdf_bytes)}, False, format_command(v, nid, path=str(out_p))

        return None
