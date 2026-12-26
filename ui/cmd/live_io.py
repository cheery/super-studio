"""CommandBus handlers for Live MIDI Controller Input (`SPEC-049` / `WRK-029`) and Live Mic Recording (`WRK-054`)."""
from __future__ import annotations

from .shared import *  # noqa: F401,F403


class CmdLiveIOMixin:
    def _dispatch_live_io(
        self,
        cmd: ParsedCommand,
        v: str,
        args: tuple[str, ...],
        kw: dict[str, str],
        c: StudioApp,
        g: Any,
    ) -> tuple[str, dict[str, Any], bool, str] | None:
        if v == "midi.ports":
            ports = self._call_hook("midi_ports")
            if ports is None:
                from engine.midi_input import AlsaSeqMidiBackend

                bk = AlsaSeqMidiBackend()
                try:
                    ports = [
                        {"port_id": p.port_id, "client_id": p.client_id, "port_num": p.port_num, "name": p.name}
                        for p in bk.list_ports()
                    ]
                finally:
                    bk.close()
            return f"Found {len(ports)} MIDI input port(s)", {"ports": ports}, False, "midi.ports"

        if v == "midi.connect":
            target = args[0] if args else kw.get("port", "auto")
            mode = str(kw.get("mode", "replace")).strip().lower() or "replace"
            if mode not in ("replace", "add", "remove", "toggle"):
                raise ValueError(f"`midi.connect` mode must be replace|add|remove|toggle, got `{mode}`")
            res = self._call_hook("midi_connect", target, mode)
            if res is None:
                raise RuntimeError("Live MIDI controller hook is not active in this headless bus")
            canon = format_command("midi.connect", target, mode=mode if mode != "replace" else None)
            ports_on = list(res.get("ports") or [])
            if len(ports_on) >= 2:
                names = ", ".join(str(p.get("name") or p.get("port_id")) for p in ports_on[:3])
                return f"MIDI connected ({len(ports_on)}): {names}", res, False, canon
            if res.get("connected"):
                return f"MIDI connected: {res['name']} ({res['port_id']})", res, False, canon
            return "MIDI input disconnected", res, False, canon

        if v == "midi.preview":
            mode = (args[0] if args else kw.get("source", "revolver")).strip().lower()
            if mode not in ("revolver", "synth"):
                raise ValueError(f"`midi.preview` expects `revolver` or `synth`, got `{mode}`")
            res = self._call_hook("midi_preview", mode)
            if res is None:
                raise RuntimeError("Live MIDI preview hook is not active in this headless bus")
            canon = format_command("midi.preview", mode)
            lbl = "Revolver Voice" if mode == "revolver" else "Built-in Synth"
            return f"MIDI preview source: {lbl}", res, False, canon

        if v == "midi.rec_start":
            split_name = str(kw.get("split_name", kw.get("split", ""))).strip()
            raw_q = kw.get("quantize", "snap").strip().lower()
            mode = kw.get("mode", "overdub").strip().lower()
            if mode not in ("overdub", "replace"):
                raise ValueError(f"`mode` must be `overdub` or `replace`, got `{mode}`")
            if split_name:
                from core.midi_jam import DEFAULT_PAUSE_SEC, validate_pause_sec

                pause_sec = validate_pause_sec(kw.get("pause_sec", kw.get("pause", str(DEFAULT_PAUSE_SEC))))
                res = self._call_hook("midi_rec_start", "", raw_q, mode, split_name, pause_sec)
                if res is None:
                    raise RuntimeError("Live MIDI recording hook is not active in this headless bus")
                canon = format_command(
                    "midi.rec_start",
                    quantize=raw_q,
                    mode=mode,
                    split_name=split_name,
                    pause_sec=pause_sec,
                )
                return f"MIDI Jam Split armed: '{split_name} 1, 2…' (pause {pause_sec:g}s)", res, False, canon

            raw_pid = args[0] if args else kw.get("phrase", "")
            pid = self._resolve_node_ref(raw_pid) if raw_pid else ""
            if not pid:
                pid = str(self._call_hook("midi_default_phrase_id") or "")
            if not pid or pid not in g:
                raise ValueError(
                    "Usage: midi.rec_start [phrase=<id>] [quantize=off|snap|smart|<beats>] [mode=overdub|replace] [split_name=<str>] [pause_sec=2.0]"
                )
            phr = g.get(pid)
            if phr.kind != "phrase":
                raise TypeError(f"`midi.rec_start` requires a `phrase` node, got `{phr.kind}`")
            if not phr.is_editable:
                raise ValueError(
                    f"Phrase `{pid}` is derived (immutable) — Thaw a copy or pick an editable phrase to record MIDI"
                )
            res = self._call_hook("midi_rec_start", pid, raw_q, mode)
            if res is None:
                raise RuntimeError("Live MIDI recording hook is not active in this headless bus")
            canon = format_command("midi.rec_start", pid, quantize=raw_q, mode=mode)
            return f"MIDI recording armed on {phr.name or pid} ({mode}, quant={raw_q})", res, False, canon

        if v == "midi.rec_stop":
            res = self._call_hook("midi_rec_stop")
            if res is None:
                raise RuntimeError("Live MIDI recording hook is not active in this headless bus")
            if res.get("split_mode"):
                created_names = list(res.get("created_names") or [])
                created_ids = list(res.get("created_phrase_ids") or [])
                rec_n = int(res.get("recorded_count", 0))
                if not created_ids:
                    return "MIDI Jam Split stopped (0 notes captured — no phrases created)", res, False, "midi.rec_stop"
                self._call_hook("on_node_selected", created_ids[0])
                preview = ", ".join(created_names[:4]) + ("…" if len(created_names) > 4 else "")
                return (
                    f"Created {len(created_ids)} phrase(s) from MIDI jam: {preview} ({rec_n} notes)",
                    res,
                    True,
                    "midi.rec_stop",
                )
            rec_n = int(res.get("recorded_count", 0))
            curves_n = int(res.get("curves_created", 0))
            pid = str(res.get("phrase_id") or "")
            if rec_n <= 0 and curves_n <= 0:
                return "MIDI recording stopped (0 notes / 0 curves captured — no changes)", res, False, "midi.rec_stop"
            parts: list[str] = []
            if rec_n > 0:
                parts.append(f"{rec_n} MIDI note(s)")
            if curves_n > 0:
                parts.append(f"{curves_n} CC curve(s)")
            return (
                f"Recorded {' + '.join(parts)} into {pid} ({res.get('mode', 'overdub')})",
                res,
                True,
                "midi.rec_stop",
            )

        if v in ("midi.note_on", "midi.note_off", "midi.cc", "midi.pitch_bend", "midi.aftertouch"):
            beat_override = float(kw["beat"]) if "beat" in kw else None
            ch = max(0, min(15, int(kw.get("channel", "0"))))
            if v == "midi.note_on":
                if len(args) < 1:
                    raise ValueError("Usage: midi.note_on <pitch> [vel=100] [beat=<float>]")
                pitch = max(0, min(127, int(args[0])))
                vel = max(0, min(127, int(kw.get("vel", args[1] if len(args) >= 2 else "100"))))
                res = self._call_hook("midi_inject", "note_on", pitch, vel, 0, 0, beat_override, ch)
                canon = format_command("midi.note_on", pitch, vel=vel)
                return f"MIDI Note-On {pitch} (vel={vel})", dict(res or {}), False, canon
            if v == "midi.note_off":
                if len(args) < 1:
                    raise ValueError("Usage: midi.note_off <pitch> [beat=<float>]")
                pitch = max(0, min(127, int(args[0])))
                res = self._call_hook("midi_inject", "note_off", pitch, 0, 0, 0, beat_override, ch)
                canon = format_command("midi.note_off", pitch)
                return f"MIDI Note-Off {pitch}", dict(res or {}), False, canon
            if v == "midi.pitch_bend":
                if len(args) < 1:
                    raise ValueError("Usage: midi.pitch_bend <value:-8192..8191> [channel=0] [beat=<float>]")
                val = max(-8192, min(8191, int(args[0])))
                res = self._call_hook("midi_inject", "pitch_bend", 0, 0, -1, val, beat_override, ch)
                canon = format_command("midi.pitch_bend", val)
                return f"MIDI Pitch Bend {val:+d}", dict(res or {}), False, canon
            if v == "midi.aftertouch":
                if len(args) < 1:
                    raise ValueError("Usage: midi.aftertouch <value:0..127> [channel=0] [beat=<float>]")
                val = max(0, min(127, int(args[0])))
                res = self._call_hook("midi_inject", "aftertouch", 0, 0, -2, val, beat_override, ch)
                canon = format_command("midi.aftertouch", val)
                return f"MIDI Aftertouch {val}", dict(res or {}), False, canon
            if len(args) < 2:
                raise ValueError("Usage: midi.cc <cc> <value> [channel=0] [beat=<float>]")
            cc = max(0, min(127, int(args[0])))
            val = max(0, min(127, int(args[1])))
            res = self._call_hook("midi_inject", "cc", 0, 0, cc, val, beat_override, ch)
            canon = format_command("midi.cc", cc, val)
            return f"MIDI CC {cc}={val}", dict(res or {}), False, canon

        if v == "midi.learn":
            if len(args) < 3:
                raise ValueError(
                    "Usage: midi.learn <voice_knob|fx_param|mixer_gain|mixer_pan|mixer_master_gain> <node_id> <param> "
                    "[cc=<0..127|pb|at>] [channel=omni|0..15] [min=<f>] [max=<f>] [step=<f>] [invert=true|false]"
                )
            from core.midi_cc import VALID_MIDI_TARGET_KINDS, parse_midi_source_token

            tk = args[0].strip().lower()
            if tk not in VALID_MIDI_TARGET_KINDS:
                raise ValueError(f"Unsupported MIDI learn target_kind `{tk}`")
            nid = self._resolve_node_ref(args[1])
            if nid not in g:
                raise ValueError(f"Target node `{args[1]}` not found")
            prm = args[2].strip()
            min_v = float(kw["min"]) if "min" in kw else None
            max_v = float(kw["max"]) if "max" in kw else None
            step_v = float(kw["step"]) if "step" in kw else None
            inv = _as_bool(kw.get("invert"), False)
            lbl = kw.get("label", "").strip()
            ch_raw = kw.get("channel", "omni").strip().lower()
            ch_val = -1 if ch_raw in ("", "omni", "any", "-1") else max(0, min(15, int(ch_raw)))
            src_kind: str | None = None
            src_cc: int | None = None
            if "cc" in kw and kw["cc"].strip():
                src_kind, src_cc = parse_midi_source_token(kw["cc"])
            res = self._call_hook(
                "midi_learn", tk, nid, prm, src_kind, src_cc, ch_val, min_v, max_v, step_v, inv, lbl
            )
            if res is None:
                raise RuntimeError("Live MIDI learn hook is not active in this headless bus")
            canon = format_command("midi.learn", tk, nid, prm, cc=kw.get("cc") or None)
            if res.get("armed"):
                return f"MIDI Learn armed for {res.get('label', prm)} — twist any hardware CC or Pitch Bend", res, False, canon
            return f"Bound {res.get('source_label', 'MIDI')} -> {res.get('label', prm)}", res, False, canon

        if v == "midi.learn_cancel":
            res = self._call_hook("midi_learn_cancel")
            return "MIDI Learn cancelled", dict(res or {}), False, "midi.learn_cancel"

        if v == "midi.unlearn":
            if len(args) < 1:
                raise ValueError("Usage: midi.unlearn <binding_id|all>")
            target = args[0].strip()
            res = self._call_hook("midi_unlearn", target)
            if res is None:
                raise RuntimeError("Live MIDI unlearn hook is not active in this headless bus")
            n_rem = int(res.get("removed", 0))
            return f"Removed {n_rem} MIDI CC binding(s)", res, False, format_command("midi.unlearn", target)

        if v == "midi.bindings":
            res = self._call_hook("midi_bindings")
            if res is None:
                res = {"bindings": [], "armed": None}
            n = len(res.get("bindings") or [])
            return f"{n} active MIDI CC binding(s)", res, False, "midi.bindings"

        if v == "midi.cc_rec_start":
            raw_tid = args[0] if args else kw.get("track", "")
            tid = self._resolve_node_ref(raw_tid) if raw_tid else str(self._call_hook("midi_default_track_id") or "")
            if not tid or tid not in g:
                raise ValueError("Usage: midi.cc_rec_start [track=<id>] (no active track found)")
            tr = g.get(tid)
            if tr.kind != "track":
                raise TypeError(f"`midi.cc_rec_start` requires a `track` node, got `{tr.kind}`")
            if not tr.is_editable:
                raise ValueError(f"Track `{tid}` is derived (immutable) — Thaw a copy to record CC automation")
            res = self._call_hook("midi_cc_rec_start", tid)
            if res is None:
                raise RuntimeError("Live MIDI CC recording hook is not active in this headless bus")
            return f"MIDI CC automation recording armed on {tr.name or tid}", res, False, format_command("midi.cc_rec_start", tid)

        if v == "midi.cc_rec_stop":
            res = self._call_hook("midi_cc_rec_stop")
            if res is None:
                raise RuntimeError("Live MIDI CC recording hook is not active in this headless bus")
            n_curves = int(res.get("curves_created", 0))
            if n_curves <= 0:
                return "MIDI CC automation stopped (0 CC samples captured)", res, False, "midi.cc_rec_stop"
            return (
                f"Recorded {n_curves} simplified CC automation curve(s) onto {res.get('track_id', 'track')}",
                res,
                True,
                "midi.cc_rec_stop",
            )

        # --- Live Audio / Microphone Recording (`SPEC-050` / `WRK-054`) ---

        if v == "mic.devices":
            devs = self._call_hook("mic_devices")
            if devs is None:
                from engine.mic_capture import list_audio_inputs

                devs = [{"device_id": d.device_id, "name": d.name, "backend": d.backend} for d in list_audio_inputs()]
            return f"Found {len(devs)} audio input device(s)", {"devices": devs}, False, "mic.devices"

        if v == "mic.monitor":
            if len(args) < 1:
                raise ValueError("Usage: mic.monitor <on|off> [device=default]")
            enabled = _as_bool(args[0], False)
            dev = kw.get("device", "default").strip() or "default"
            res = self._call_hook("mic_monitor", enabled, dev)
            if res is None:
                raise RuntimeError("Live microphone hook is not active in this headless bus")
            canon = format_command("mic.monitor", "on" if enabled else "off", device=dev)
            return f"Mic input monitor {'ON' if enabled else 'OFF'} ({dev})", res, False, canon

        if v == "mic.rec_start":
            raw_tid = args[0] if args else kw.get("track", "")
            tid = self._resolve_node_ref(raw_tid) if raw_tid else str(self._call_hook("mic_default_track_id") or "")
            lane_id = kw.get("lane", "").strip()
            beat_val = float(kw["beat"]) if "beat" in kw else None
            dev = kw.get("device", "default").strip() or "default"
            lat_ms = float(kw.get("latency_ms", "45.0"))
            backing = _as_bool(kw.get("backing"), True)
            take_name = kw.get("name", "Mic Take").strip() or "Mic Take"
            res = self._call_hook("mic_rec_start", tid, lane_id, beat_val, dev, lat_ms, backing, take_name)
            if res is None:
                raise RuntimeError("Live microphone hook is not active in this headless bus")
            canon = format_command(
                "mic.rec_start",
                tid or None,
                lane=lane_id or None,
                beat=beat_val,
                device=dev,
                latency_ms=lat_ms,
                backing=backing,
                name=take_name,
            )
            return f"Mic recording started ({dev}, latency={lat_ms:g}ms)", res, False, canon

        if v == "mic.rec_stop":
            res = self._call_hook("mic_rec_stop")
            if res is None:
                raise RuntimeError("Live microphone hook is not active in this headless bus")
            rid = str(res.get("realization_id") or "")
            if not rid:
                return "Mic recording stopped (0 frames captured — no changes)", res, False, "mic.rec_stop"
            dur_s = float(res.get("duration_sec", 0.0))
            tr_note = f" -> placed on {res['track_id']} @{res.get('start_beat', 0):g}b" if res.get("placed") else ""
            return f"Recorded mic take {rid} ({dur_s:.2f}s){tr_note}", res, True, "mic.rec_stop"

        if v == "audio.to_phrase":
            if len(args) < 1:
                raise ValueError(
                    "Usage: audio.to_phrase <take_id|wav_path> [name=...] [bpm=...] [key=...] "
                    "[snap_key=true|false] [quantize=0.25] [min_ms=75] [fmin=75] [fmax=1200] [trim_leading=false] [open=true|false]"
                )
            from engine.audio_io import read_audio_file
            from engine.audio_to_midi import transcribe_audio_to_notes

            raw_target = args[0].strip()
            src_take_id: str | None = None
            wav_path: Path | None = None
            default_label = "Transcribed Melody"

            # Resolve either a canonical `realization` DAG node OR an external WAV/FLAC file
            resolved_ref = None
            try:
                cand_id = self._resolve_node_ref(raw_target)
                if cand_id in g:
                    resolved_ref = g.get(cand_id)
            except KeyError:
                resolved_ref = None

            if resolved_ref is not None:
                if resolved_ref.kind != "realization":
                    raise TypeError(f"Expected `realization` node or audio file path, got `{resolved_ref.kind}` ({resolved_ref.id})")
                sha = str(resolved_ref.payload.get("audio_sha256") or "").strip()
                if not sha or not c.blob_store.has(sha):
                    raise ValueError(f"Realization `{resolved_ref.id}` has no audio blob in AudioBlobStore")
                wav_path = c.blob_store.path_for(sha)
                src_take_id = resolved_ref.id
                default_label = f"{(resolved_ref.name or resolved_ref.label or resolved_ref.id).strip()} MIDI"
            else:
                p_cand = Path(raw_target).expanduser()
                if not p_cand.is_file():
                    raise ValueError(f"Target `{raw_target}` is neither a `realization` node nor an existing audio file")
                wav_path = p_cand
                default_label = f"{p_cand.stem} MIDI"

            pcm, sr = read_audio_file(wav_path)
            bpm_n = g.get_tag_node("project.bpm")
            def_bpm = float(bpm_n.as_decimal()) if (bpm_n is not None and bpm_n.kind == "decimal") else 120.0
            key_n = g.get_tag_node("project.key")
            def_key = key_n.as_text() if (key_n is not None and key_n.kind == "text") else "C major"

            bpm_v = float(kw.get("bpm", def_bpm))
            key_v = str(kw.get("key", def_key)).strip() or def_key
            ts_v = str(kw.get("time_sig", "4/4")).strip() or "4/4"
            snap_key = _as_bool(kw.get("snap_key"), True)
            quant_b = float(kw.get("quantize", "0.25"))
            min_ms = float(kw.get("min_ms", kw.get("min_note_ms", "75")))
            fmin = float(kw.get("fmin", "75"))
            fmax = float(kw.get("fmax", "1200"))
            trim_lead = _as_bool(kw.get("trim_leading"), False)
            open_ed = _as_bool(kw.get("open"), False)

            tr_res = transcribe_audio_to_notes(
                pcm,
                sr,
                bpm=bpm_v,
                key=key_v,
                time_sig=ts_v,
                snap_key=snap_key,
                quantize_beats=quant_b,
                min_note_ms=min_ms,
                fmin_hz=fmin,
                fmax_hz=fmax,
                trim_leading=trim_lead,
            )

            pname = (kw.get("name") or default_label).strip()
            meta = {"source_realization_id": src_take_id} if src_take_id else {}
            res = c.create_node(
                {
                    "kind": "phrase",
                    "node_id": kw.get("node_id"),
                    "name": pname,
                    "label": pname,
                    "metadata": meta,
                    "payload": {
                        "name": pname,
                        "length_bars": tr_res.length_bars,
                        "notes": tr_res.notes,
                        "lyrics_text": "",
                        "language": "fi",
                        "time_sig": ts_v,
                    },
                }
            )
            pid = str(res["node"]["id"])
            res.update(
                {
                    "phrase_id": pid,
                    "note_count": len(tr_res.notes),
                    "length_bars": tr_res.length_bars,
                    "elapsed_ms": tr_res.elapsed_ms,
                    "voiced_ratio": tr_res.voiced_ratio,
                    "pitch_range": [tr_res.pitch_min, tr_res.pitch_max],
                    "snap_key": snap_key,
                    "key": key_v,
                }
            )
            self._call_hook("on_node_selected", pid)
            if open_ed:
                self._call_hook("on_audio_transcribed", res)
            canon = format_command(
                "audio.to_phrase",
                src_take_id or str(wav_path),
                name=pname,
                bpm=bpm_v if "bpm" in kw else None,
                key=key_v if "key" in kw else None,
                snap_key=snap_key if "snap_key" in kw else None,
                quantize=quant_b,
                min_ms=min_ms if ("min_ms" in kw or "min_note_ms" in kw) else None,
                trim_leading=trim_lead if trim_lead else None,
                node_id=pid,
            )
            return (
                f"Transcribed {len(tr_res.notes)} note(s) -> {pname} ({tr_res.elapsed_ms:.0f} ms)",
                res,
                True,
                canon,
            )

        if v == "midi.to_score":
            if len(args) < 1 and "phrase" not in kw and "file" not in kw:
                raise ValueError(
                    "Usage: midi.to_score <phrase_id|mid_path> [split_voices=true|false] [time_sig=4/4] [name=<str>] [export_notes=<path>]"
                )
            from engine.midi_to_score import (
                format_gestate_notes,
                transcribe_midi_file,
                transcribe_phrase_notes,
            )
            from core.score_transcribe import SCORE_VOICE_NAMES

            raw_target = (args[0] if args else kw.get("phrase") or kw.get("file") or "").strip()
            split_voices = _as_bool(kw.get("split_voices"), True)
            ts_v = str(kw.get("time_sig", "4/4")).strip() or "4/4"
            ckpt_ovr = kw.get("checkpoint") or None
            export_notes_raw = (kw.get("export_notes") or "").strip()

            bpm_n = g.get_tag_node("project.bpm")
            def_bpm = float(bpm_n.as_decimal()) if (bpm_n is not None and bpm_n.kind == "decimal") else 120.0

            src_phrase_id = ""
            resolved = self._resolve_node_ref(raw_target)
            if resolved in g:
                src_node = g.get(resolved)
                if src_node.kind != "phrase":
                    raise TypeError(f"`midi.to_score` expects a `phrase` node or `.mid` path, got `{src_node.kind}`")
                src_notes = list(src_node.payload.get("notes") or [])
                if not src_notes:
                    raise ValueError(f"Phrase `{resolved}` has 0 notes to transcribe")
                src_phrase_id = resolved
                ts_v = str(kw.get("time_sig") or src_node.payload.get("time_sig") or ts_v)
                default_label = f"{src_node.name or resolved} Score"
                tr_res = transcribe_phrase_notes(
                    src_notes,
                    source_bpm=float(kw.get("bpm", def_bpm)),
                    time_sig=ts_v,
                    split_voices=split_voices,
                    checkpoint_path=ckpt_ovr,
                )
            else:
                p_cand = Path(raw_target).expanduser()
                if not p_cand.is_file():
                    raise ValueError(f"Target `{raw_target}` is neither a `phrase` node nor an existing `.mid` file")
                default_label = f"{p_cand.stem} Score"
                tr_res = transcribe_midi_file(
                    p_cand,
                    time_sig=ts_v,
                    split_voices=split_voices,
                    checkpoint_path=ckpt_ovr,
                )
                if not tr_res.all_notes:
                    raise ValueError(f"MIDI file `{p_cand}` contained 0 playable notes")

            base_name = (kw.get("name") or default_label).strip()
            voice_items = (
                sorted(tr_res.voices.items(), key=lambda kv: kv[0])
                if (split_voices and len(tr_res.voices) > 1)
                else [(0, tr_res.all_notes)]
            )

            undo_before = len(g._undo_stack)
            created_ids: list[str] = []
            created_voices: list[dict[str, Any]] = []
            try:
                for vid, v_notes in voice_items:
                    v_lbl = SCORE_VOICE_NAMES[vid] if 0 <= vid < len(SCORE_VOICE_NAMES) else f"Voice {vid + 1}"
                    pname = f"{base_name} ({v_lbl})" if len(voice_items) > 1 else base_name
                    meta: dict[str, Any] = {
                        "midi_to_score": {
                            "estimated_bpm": tr_res.estimated_bpm,
                            "used_neural": tr_res.used_neural,
                            "voice_id": vid,
                            "voice_label": v_lbl,
                            "phrase_breaks_beats": tr_res.phrase_breaks_beats,
                            "tempo_points": tr_res.tempo_points[:32],
                            "expressive_offsets_sec": tr_res.expressive_offsets_sec[:256],
                        }
                    }
                    if src_phrase_id:
                        meta["source_phrase_id"] = src_phrase_id
                    res_n = c.create_node(
                        {
                            "kind": "phrase",
                            "name": pname,
                            "label": pname,
                            "metadata": meta,
                            "payload": {
                                "name": pname,
                                "length_bars": tr_res.length_bars,
                                "notes": v_notes,
                                "lyrics_text": "",
                                "language": "fi",
                                "time_sig": ts_v,
                            },
                        }
                    )
                    nid_new = str(res_n["node"]["id"])
                    created_ids.append(nid_new)
                    created_voices.append({"phrase_id": nid_new, "voice_id": vid, "label": v_lbl, "notes": len(v_notes)})
            except Exception:
                while len(g._undo_stack) > undo_before:
                    g.undo()
                raise

            # Collapse multi-voice phrase creation into 1 single atomic Undo step!
            if len(g._undo_stack) > undo_before + 1:
                first_snap = g._undo_stack[undo_before]
                del g._undo_stack[undo_before + 1 :]
                g._undo_stack[undo_before] = first_snap

            exported_notes_path = ""
            if export_notes_raw:
                out_p = Path(export_notes_raw).expanduser()
                out_p.parent.mkdir(parents=True, exist_ok=True)
                out_p.write_text(
                    format_gestate_notes(tr_res.all_notes, bpm=tr_res.estimated_bpm, title=base_name),
                    encoding="utf-8",
                )
                exported_notes_path = str(out_p)

            if created_ids:
                self._call_hook("on_node_selected", created_ids[0])
            payload_out = {
                "phrase_ids": created_ids,
                "voices": created_voices,
                "estimated_bpm": tr_res.estimated_bpm,
                "length_bars": tr_res.length_bars,
                "note_count": len(tr_res.all_notes),
                "phrase_breaks_beats": tr_res.phrase_breaks_beats,
                "used_neural": tr_res.used_neural,
                "export_notes": exported_notes_path,
            }
            canon = format_command(
                "midi.to_score",
                src_phrase_id or raw_target,
                split_voices=split_voices,
                time_sig=ts_v if "time_sig" in kw else None,
                name=base_name if "name" in kw else None,
                export_notes=exported_notes_path or None,
            )
            eng_tag = "neural" if tr_res.used_neural else "heuristic"
            return (
                f"Transcribed {len(tr_res.all_notes)} note(s) -> {len(created_ids)} phrase(s) @ ~{tr_res.estimated_bpm:.1f} BPM ({eng_tag})",
                payload_out,
                True,
                canon,
            )

        return None
