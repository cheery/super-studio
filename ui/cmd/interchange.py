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
from core.kinds import beats_per_bar
from core.track_context import build_combined_staff_notes, project_track_staves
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

    if node.kind == "track":
        pl = node.payload
        tr_title = str(node.name or pl.get("name") or node.id)
        tr_ts = str(pl.get("time_sig") or "4/4")
        tr_bars = float(Decimal(str(pl.get("length_bars", 8))))
        proj = project_track_staves(g, node.id, include_muted=False)
        staves_out = []
        for idx, pst in enumerate(proj):
            comb_notes = build_combined_staff_notes(g, pst)
            if not comb_notes:
                continue
            vnode = g.get(pst.voice_id) if (pst.voice_id and pst.voice_id in g and g.get(pst.voice_id).kind == "voice") else None
            max_end_b = max(
                (float(Decimal(str(n.get("start_beat", "0")))) + float(Decimal(str(n.get("dur_beats", n.get("duration_beats", "0.5"))))) for n in comb_notes),
                default=tr_bars * 4.0,
            )
            eff_bars = max(tr_bars, max_end_b / 4.0)
            staves_out.append(
                StaffExportSpec(
                    name=pst.label or f"Lane {idx + 1}",
                    notes=comb_notes,
                    length_bars=eff_bars,
                    time_sig=tr_ts,
                    key=default_key,
                    clef=pst.clef,
                    voice_payload=(vnode.payload if vnode is not None else None),
                    channel=idx % 15 if (idx % 15) != 9 else 10,
                )
            )
        if not staves_out:
            raise ValueError(f"Track `{node.id}` has no phrase-backed staves to export")
        return tr_title, staves_out

    raise TypeError(f"Notation export requires a `phrase`, `score`, or `track` node, got `{node.kind}` ({node.id})")


def _collect_midi_tracks_for_node(g: Any, node: Any, *, default_key: str) -> tuple[str, list[MidiTrackData], str]:
    """Build `(title, [MidiTrackData, ...], time_sig)` from `phrase`, `score`, or `track`."""
    if node.kind in ("phrase", "score", "track"):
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
                raise ValueError("Usage: import.midi <path.mid> [create_track=auto|true|false] [create_score=false|true] [set_bpm=auto|true|false]")
            doc = read_midi_file(raw_path)
            if not doc.tracks:
                raise ValueError(f"MIDI file `{Path(raw_path).name}` contains no playable notes")

            undo_depth_before = len(g._undo_stack)
            stem = Path(raw_path).stem
            created_phrase_ids: list[str] = []
            for idx, tr in enumerate(doc.tracks):
                p_name = tr.name if (tr.name and tr.name != f"Track {idx + 1}") else f"{stem} #{idx + 1}"
                if len(doc.tracks) == 1 and tr.name in ("", "Track 1", "Track 2"):
                    p_name = stem
                lyrics_parts = [str(n.get("syllable") or "").strip() for n in tr.notes if n.get("syllable")]
                p_meta: dict[str, Any] = {}
                if doc.has_tempo:
                    p_meta["source_bpm"] = round(float(doc.bpm), 2)
                    if len(doc.tempo_events) >= 2:
                        p_meta["tempo_events"] = [[b, bv] for b, bv in doc.tempo_events]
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
                    "metadata": p_meta or None,
                })
                created_phrase_ids.append(str(res_p["node"]["id"]))

            # Default `set_bpm=auto`: apply the MIDI file's tempo to `#project.bpm` whenever it
            # explicitly carries a `0xFF 0x51` tempo meta event (never clobbering existing BPM on
            # tempo-less MIDI files). Pass `set_bpm=false` to keep current BPM, or `set_bpm=true` to force.
            set_bpm_raw = str(kw.get("set_bpm", "auto")).strip().lower()
            if set_bpm_raw in ("false", "0", "no", "off"):
                want_set_bpm = False
            elif set_bpm_raw in ("true", "1", "yes", "on"):
                want_set_bpm = True
            else:
                want_set_bpm = bool(doc.has_tempo)

            bpm_applied = False
            applied_bpm_val = round(max(30.0, min(260.0, float(doc.bpm))), 2)
            if want_set_bpm:
                bpm_n = g.get_tag_node("project.bpm")
                if bpm_n is not None and bpm_n.is_editable:
                    bp = bpm_n.payload_copy()
                    bp["value"] = Decimal(str(applied_bpm_val))
                    c.update_node(bpm_n.id, {"payload": bp})
                    bpm_applied = True

            # Multi-tempo MIDI files (`>= 2` tempo events, or an offset tempo change after beat 0)
            # are preserved via a canonical Track `master · bpm` step Tempo Map (`SPEC-056`).
            has_tempo_changes = (
                len(doc.tempo_events) >= 2
                or (len(doc.tempo_events) == 1 and doc.tempo_events[0][0] > 0.05)
            )

            # Unified Track Composition (`SPEC-063`): multi-track (or multi-tempo) MIDI creates a
            # multi-lane Track with direct Draft `(phrase, voice)` clips by default (never spawns a
            # legacy `score` unless explicitly requested via `create_score=true`).
            create_sc_raw = str(kw.get("create_score", "false")).strip().lower()
            want_score = create_sc_raw == "true"
            create_tr_raw = str(kw.get("create_track", "auto")).strip().lower()
            want_track = (not want_score) and (
                create_tr_raw == "true"
                or (create_tr_raw == "auto" and (len(created_phrase_ids) >= 2 or (has_tempo_changes and want_set_bpm)))
            )
            created_score_id: str | None = None
            created_track_id: str | None = None
            tempo_curve_id: str | None = None
            voices = g.nodes(kind="voice")
            default_vid = voices[0].id if voices else ""
            if want_track:
                lanes = []
                clips = []
                for idx, (pid, tr) in enumerate(zip(created_phrase_ids, doc.tracks)):
                    lbl = tr.name[:24] or f"Part {idx + 1}"
                    ch = slugify_project_name(tr.name) or f"ch_{idx + 1}"
                    lid = f"lane_{idx + 1}"
                    lanes.append({"lane_id": lid, "label": lbl, "default_channel": ch})
                    cl: dict[str, Any] = {
                        "clip_id": f"clip_{idx + 1}",
                        "lane_id": lid,
                        "source_node_id": pid,
                        "start_beat": Decimal("0"),
                        "channel": ch,
                        "gain_db": Decimal("0"),
                        "pan": Decimal("0"),
                    }
                    if default_vid:
                        cl["voice_node_id"] = default_vid
                    clips.append(cl)
                max_bars = max(tr.length_bars for tr in doc.tracks)
                res_tr = c.create_node({
                    "kind": "track",
                    "name": stem,
                    "label": f"Track: {stem}",
                    "payload": {
                        "name": stem,
                        "length_bars": max_bars,
                        "time_sig": doc.time_sig,
                        "lanes": lanes,
                        "clips": clips,
                        "automations": [],
                    },
                })
                created_track_id = str(res_tr["node"]["id"])
                if has_tempo_changes and want_set_bpm and lanes:
                    bpb = max(1.0, beats_per_bar(doc.time_sig))
                    last_te_beat = max(b_ev for b_ev, _ in doc.tempo_events)
                    total_beats = round(max(4.0, float(max_bars) * bpb, last_te_beat + bpb), 4)
                    pts_tm: list[dict[str, Any]] = []
                    if doc.tempo_events[0][0] > 1e-4:
                        pts_tm.append({"beat": 0.0, "value": round(float(doc.bpm), 2), "interp": "step"})
                    for b_ev, v_ev in doc.tempo_events:
                        pts_tm.append({"beat": round(max(0.0, float(b_ev)), 4), "value": round(float(v_ev), 2), "interp": "step"})
                    if pts_tm[-1]["beat"] < total_beats - 1e-4:
                        pts_tm.append({"beat": total_beats, "value": pts_tm[-1]["value"], "interp": "step"})
                    res_tm = c.command_add_automation({
                        "track_id": created_track_id,
                        "lane_id": lanes[0]["lane_id"],
                        "channel": "master",
                        "param": "bpm",
                        "unit": "bpm",
                        "start_beat": 0.0,
                        "duration_beats": total_beats,
                        "points": pts_tm,
                        "interpolation": "step",
                        "label": f"MIDI Tempo ({len(doc.tempo_events)} changes)",
                    })
                    tempo_curve_id = str(res_tm.get("curve", {}).get("id", "")) or None
            elif want_score:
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

            # Collapse multi-node MIDI import (phrases + BPM update + Track + Tempo Map) into 1 atomic Undo step
            while len(g._undo_stack) > undo_depth_before + 1:
                g._undo_stack.pop()

            focus_id = created_track_id or created_score_id or created_phrase_ids[0]
            self._call_hook("on_graph_changed")
            self._call_hook("view_focus", focus_id, True)
            if tempo_curve_id:
                tempo_desc = f"{applied_bpm_val:g} BPM + {len(doc.tempo_events)} tempo changes"
            elif bpm_applied:
                tempo_desc = f"{applied_bpm_val:g} BPM"
            elif doc.has_tempo:
                tempo_desc = f"{doc.bpm:g} BPM (kept project BPM)"
            else:
                tempo_desc = "no tempo meta"
            msg = (
                f"Imported MIDI `{Path(raw_path).name}`: {len(created_phrase_ids)} phrase(s)"
                + (f" + Track `{created_track_id}`" if created_track_id else "")
                + (f" + Score `{created_score_id}`" if created_score_id else "")
                + f" ({tempo_desc} · {doc.time_sig})"
            )
            data = {
                "phrase_ids": created_phrase_ids,
                "track_id": created_track_id,
                "score_id": created_score_id,
                "tempo_curve_id": tempo_curve_id,
                "bpm": doc.bpm,
                "bpm_applied": bpm_applied,
                "has_tempo": doc.has_tempo,
                "tempo_events": list(doc.tempo_events),
                "time_sig": doc.time_sig,
                "key": doc.key,
                "focus_id": focus_id,
            }
            return msg, data, True, format_command("import.midi", str(Path(raw_path).expanduser().resolve()))

        if v == "import.audio":
            if len(args) < 1:
                raise ValueError("Usage: import.audio <path> [name=<str>] [open=true|false]")
            from engine.audio_io import read_audio_file

            raw_path = args[0]
            src_p = Path(raw_path).expanduser().resolve()
            if not src_p.is_file():
                raise FileNotFoundError(f"Audio file not found: {src_p}")
            pcm, sr = read_audio_file(src_p, target_sr=48000)
            if len(pcm) == 0:
                raise ValueError(f"Audio file `{src_p.name}` decoded to 0 samples")
            dur_s = float(len(pcm)) / float(max(1, sr))
            sha, _blob_path = c.blob_store.put_audio(pcm, sr)
            base_name = str(kw.get("name") or src_p.stem or "Imported Audio").strip() or "Imported Audio"
            existing_names = {str(n.name or "").strip().lower() for n in g.nodes(kind="realization") if n.name}
            final_name = base_name
            if final_name.lower() in existing_names:
                idx_n = 2
                while f"{base_name} ({idx_n})".lower() in existing_names:
                    idx_n += 1
                final_name = f"{base_name} ({idx_n})"
            dur_d = Decimal(str(round(max(0.001, dur_s), 4)))
            res_r = c.create_node(
                {
                    "kind": "realization",
                    "name": final_name,
                    "label": final_name,
                    "payload": {
                        "audio_sha256": sha,
                        "sample_rate": int(sr),
                        "duration_sec": dur_d,
                        "lead_in_sec": Decimal("0"),
                        "core_duration_sec": dur_d,
                        "tail_sec": Decimal("0"),
                        "engine_id": "imported_audio",
                        "section_name": final_name,
                        "metrics": {
                            "engine_id": "imported_audio",
                            "source_file": src_p.name,
                        },
                    },
                }
            )
            rid = str(res_r["node"]["id"])
            if _as_bool(kw.get("open"), True):
                self._call_hook("view_focus", rid, open_editor=True)
            else:
                self._call_hook("on_node_selected", rid)
            canon = format_command("import.audio", str(src_p), name=kw.get("name") or None)
            return f"Imported audio `{final_name}` ({dur_s:.2f}s)", {"node": res_r["node"], "realization_id": rid, "duration_sec": round(dur_s, 3), "audio_sha256": sha}, True, canon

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
                export_te: list[tuple[float, float]] = []
                if node.kind == "track":
                    for au in (node.payload.get("automations") or ()):
                        if str(au.get("channel") or "").strip().lower() == "master" and str(au.get("param") or "").strip().lower() == "bpm":
                            cid = str(au.get("curve_node_id") or "")
                            if cid and cid in g and g.get(cid).kind == "curve":
                                sb = float(Decimal(str(au.get("start_beat", 0))))
                                for pt in (g.get(cid).payload.get("points") or ()):
                                    pb = sb + float(Decimal(str(pt.get("beat", pt.get("t", 0)))))
                                    pv = float(Decimal(str(pt.get("value", pt.get("v", bpm)))))
                                    export_te.append((pb, pv))
                write_midi_file(out_p, tracks, bpm=bpm, time_sig=ts, key=key_s, tempo_events=export_te or None)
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
