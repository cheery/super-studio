"""Command-Oriented Super Studio Command Bus (`SPEC-015`)."""
from __future__ import annotations

from .cmd import (
    CmdBulkAuthoringMixin,
    CmdCartridgeLibraryMixin,
    CmdInterchangeMixin,
    CmdLiveIOMixin,
    CmdPhraseVoiceScoreMixin,
    CmdProceduralLabMixin,
    CmdSamplerMixin,
    CmdStepElektronMixin,
    CmdTrackMixerMixin,
    CmdTrackRecipesMixin,
    CmdTuningMixin,
    CmdVariationsMixin,
)
from .cmd.shared import *  # noqa: F401,F403


@dataclass
class ScriptRunResult:
    """Structured result from `CommandBus.execute_script(...)` (`SPEC-065`)."""

    ok: bool
    results: list[CommandResult] = field(default_factory=list)
    line_numbers: list[int] = field(default_factory=list)
    variables: dict[str, str] = field(default_factory=dict)
    rolled_back: bool = False
    dry_run: bool = False
    failed_line: int | None = None
    error: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "executed": len(self.results),
            "succeeded": sum(1 for r in self.results if r.ok),
            "failed": sum(1 for r in self.results if not r.ok),
            "rolled_back": self.rolled_back,
            "dry_run": self.dry_run,
            "failed_line": self.failed_line,
            "error": self.error,
            "variables": dict(self.variables),
            "results": [
                {
                    "line_no": ln,
                    "ok": r.ok,
                    "verb": r.verb,
                    "line": r.line,
                    "summary": r.summary,
                    "error": r.error,
                }
                for ln, r in zip(self.line_numbers, self.results)
            ],
        }


class CommandBus(CmdTrackRecipesMixin, CmdTuningMixin, CmdStepElektronMixin, CmdBulkAuthoringMixin, CmdSamplerMixin, CmdCartridgeLibraryMixin, CmdVariationsMixin, CmdLiveIOMixin, CmdInterchangeMixin, CmdProceduralLabMixin, CmdPhraseVoiceScoreMixin, CmdTrackMixerMixin):
    """Single command execution & transcript recording bus for Super Studio (`SPEC-015`)."""

    def __init__(
        self,
        controller: StudioApp,
        *,
        view_hooks: Mapping[str, Callable[..., Any]] | None = None,
    ) -> None:
        self.controller = controller
        self.view_hooks: dict[str, Callable[..., Any]] = dict(view_hooks or {})
        self.transcript: list[TranscriptEntry] = []
        self._undo_labels: list[str] = []
        self._redo_labels: list[str] = []
        self._seq: int = 0
        self._tx_state: dict[str, Any] | None = None

    def register_view_hook(self, name: str, fn: Callable[..., Any]) -> None:
        self.view_hooks[name] = fn

    @property
    def last_undo_label(self) -> str:
        return self._undo_labels[-1] if self._undo_labels else ""

    @property
    def last_redo_label(self) -> str:
        return self._redo_labels[-1] if self._redo_labels else ""

    def _resolve_node_ref(self, ref: str) -> str:
        r = ref.strip()
        g = self.controller.graph
        if r.startswith("#"):
            tag = r[1:]
            node = g.get_tag_node(tag)
            if node is None:
                raise KeyError(f"Tag `{tag}` is not bound")
            return node.id
        if r in g:
            return r
        # Friendly fallback: `bpm` -> `#project.bpm`, `key` -> `#project.key`
        tagged = g.get_tag_node(f"project.{r}")
        if tagged is not None:
            return tagged.id
        return r

    def _record(self, line: str, verb: str, ok: bool, summary: str, *, mutating: bool = True) -> None:
        self._seq += 1
        self.transcript.append(
            TranscriptEntry(seq=self._seq, line=line, verb=verb, ok=ok, summary=summary, mutating=mutating)
        )

    def execute_formatted(self, verb: str, *args: Any, **kwargs: Any) -> CommandResult:
        return self.execute(format_command(verb, *args, **kwargs))

    def execute(self, cmd_line: str) -> CommandResult:
        """Parse, execute, and log a single 1-line command."""
        raw = cmd_line.strip()
        if not raw or raw.startswith("#"):
            return CommandResult(ok=True, line=raw, verb="noop", summary="comment")
        try:
            cmd = parse_command(raw)
        except Exception as exc:
            self._record(raw, "parse_error", False, f"Parse error: {exc}", mutating=False)
            return CommandResult(ok=False, line=raw, verb="parse_error", summary=str(exc), error=str(exc))

        try:
            summary, data, mutating, canonical = self._dispatch(cmd)
            if mutating and cmd.verb not in ("history.undo", "history.redo"):
                if self._tx_state is not None:
                    self._tx_state["mutating_cmds"] = int(self._tx_state["mutating_cmds"]) + 1
                else:
                    self._undo_labels.append(summary)
                    self._redo_labels.clear()
            self._record(canonical, cmd.verb, True, summary, mutating=mutating)
            return CommandResult(ok=True, line=canonical, verb=cmd.verb, summary=summary, data=data)
        except Exception as exc:
            err = str(exc)
            self._record(raw, cmd.verb, False, err, mutating=False)
            return CommandResult(ok=False, line=raw, verb=cmd.verb, summary=err, error=err)

    def _call_hook(self, name: str, *args: Any, **kwargs: Any) -> Any:
        fn = self.view_hooks.get(name)
        if fn is not None:
            return fn(*args, **kwargs)
        return None

    def _dispatch(self, cmd: ParsedCommand) -> tuple[str, dict[str, Any], bool, str]:
        v = cmd.verb
        args = cmd.args
        kw = cmd.kwargs
        c = self.controller
        g = c.graph

        for handler in (
            self._dispatch_track_recipes,
            self._dispatch_tuning,
            self._dispatch_step_elektron,
            self._dispatch_bulk_authoring,
            self._dispatch_sampler,
            self._dispatch_cartridge_library,
            self._dispatch_variations,
            self._dispatch_live_io,
            self._dispatch_interchange,
            self._dispatch_procedural_lab,
            self._dispatch_phrase_voice_score,
            self._dispatch_track_mixer,
            self._dispatch_view_project,
        ):
            res = handler(cmd, v, args, kw, c, g)
            if res is not None:
                return res
        raise ValueError(f"Unknown command `{v}`")

    def _dispatch_view_project(self, cmd: ParsedCommand, v: str, args: tuple[str, ...], kw: dict[str, str], c: StudioApp, g: Any) -> tuple[str, dict[str, Any], bool, str] | None:
        # ---- Engine & Graph ----
        if v == "render.run":
            if len(args) < 2:
                raise ValueError("Usage: render.run <phrase_id> <voice_id> [seed=42] [engine=guide_synth]")
            pid = self._resolve_node_ref(args[0])
            vid = self._resolve_node_ref(args[1])
            seed = int(kw.get("seed", "42"))
            seed_nid = self._resolve_node_ref(kw["seed_node_id"]) if kw.get("seed_node_id") else None
            eng = kw.get("engine")
            async_m = _as_bool(kw.get("async"), False)
            body: dict[str, Any] = {"phrase_id": pid, "voice_id": vid, "seed": seed, "engine_id": eng}
            if seed_nid:
                body["seed_node_id"] = seed_nid
            if async_m and "enqueue_nodes" in self.view_hooks:
                res = c.prepare_render_placeholder(body)
                self._call_hook("on_rendered", res)
                canon = format_command("render.run", pid, vid, seed=seed, engine=eng)
                if res.get("cache_hit"):
                    return f"Anchored existing clip {res['node']['id']}", res, False, canon
                self._call_hook("enqueue_nodes", [res["node"]["id"]])
                return f"Queued take {res['node']['id']}", res, True, canon
            # Ship-anchor fast-path: if an identical clip is already derived, point straight to it!
            anchored = c.resolve_render_anchor(pid, vid, seed=seed, engine_id=eng)
            if anchored is not None and (eng is None or anchored.origin is not None and anchored.origin.command == f"audio.render.{eng}"):
                res = c.command_render({"phrase_id": pid, "voice_id": vid, "seed": seed, "engine_id": eng})
                self._call_hook("on_rendered", res)
                canon = format_command("render.run", pid, vid, seed=seed, engine=eng)
                return f"Anchored existing clip {res['node']['id']}", res, False, canon
            if async_m and "enqueue_render" in self.view_hooks:
                self._call_hook("enqueue_render", pid, vid, seed, eng, True, seed_nid)
                canon = format_command("render.run", pid, vid, seed=seed, engine=eng)
                return f"Queued render ({eng or 'auto'})", {"queued": True}, False, canon
            res = c.command_render(body)
            self._call_hook("on_rendered", res)
            canon = format_command("render.run", pid, vid, seed=seed, engine=eng)
            verb_s = "Anchored existing clip" if res.get("cache_hit") else "Rendered"
            return f"{verb_s} {res['node']['id']}", res, not bool(res.get("cache_hit")), canon

        if v == "graph.refresh_stale":
            active_only = _as_bool(kw.get("active_only"), True)
            async_m = _as_bool(kw.get("async"), False)
            if async_m and "enqueue_nodes" in self.view_hooks:
                q_ids = c.plan_stale_recompute(active_only=active_only)
                canon = format_command("graph.refresh_stale", active_only=active_only)
                if not q_ids:
                    return "No stale nodes to refresh", {"queued_ids": [], "queued": False}, False, canon
                self._call_hook("enqueue_nodes", q_ids)
                return f"Queued {len(q_ids)} stale node(s)", {"queued_ids": q_ids, "queued": True}, False, canon
            res = c.recompute_all_stale({"active_only": active_only})
            canon = format_command("graph.refresh_stale", active_only=active_only)
            return f"Refreshed {len(res['refreshed_ids'])} stale node(s)", res, True, canon

        if v == "graph.prune_unused":
            res = c.prune_unused_takes()
            self._call_hook("on_graph_changed")
            return f"Pruned {len(res['pruned_ids'])} unused take(s)", res, True, "graph.prune_unused"

        # ---- Transport & View ----
        if v == "transport.play":
            mode = args[0] if args else kw.get("mode", "melody")
            self._call_hook("transport_play", mode)
            return f"Play ({mode})", {"mode": mode}, False, format_command("transport.play", mode)

        if v == "transport.stop":
            self._call_hook("transport_stop")
            return "Stop", {}, False, "transport.stop"

        if v in ("view.canvas", "view.lineage"):
            self._call_hook("view_canvas")
            return "Lineage view", {}, False, "view.lineage"

        if v in ("view.lab", "view.forge"):
            self._call_hook("view_lab")
            return "Phrase Lab view", {}, False, "view.lab"

        if v == "view.toggle_outliner":
            val = _as_bool(args[0], True) if args else None
            self._call_hook("view_toggle_outliner", val)
            canon = format_command("view.toggle_outliner", val) if val is not None else "view.toggle_outliner"
            return "Toggled DAG outliner", {"value": val}, False, canon

        if v == "view.zen":
            act = str(args[0]).strip().lower() if args else "toggle"
            if act not in ("on", "off", "toggle", "true", "false", "1", "0"):
                raise ValueError(f"Usage: view.zen [on|off|toggle], got `{act}`")
            is_on = bool(self._call_hook("view_zen", act))
            return f"Zen Focus {'ON' if is_on else 'OFF'}", {"zen_mode": is_on}, False, format_command("view.zen", "on" if is_on else "off")

        if v == "view.end_cue":
            act = str(args[0]).strip().lower() if args else "toggle"
            if act not in ("visual", "audio", "off", "toggle"):
                raise ValueError(f"Usage: view.end_cue [visual|audio|off|toggle], got `{act}`")
            mode = str(self._call_hook("view_end_cue", act) or ("visual" if act == "toggle" else act))
            lbl_map = {"visual": "Visual", "audio": "Visual + Click", "off": "OFF"}
            return f"End Cue: {lbl_map.get(mode, mode)}", {"end_cue_mode": mode}, False, format_command("view.end_cue", mode)

        if v == "view.draft_inject":
            act = str(args[0]).strip().lower() if args else ("keep" if ("bar" in kw or "preroll" in kw) else "toggle")
            if act not in ("on", "off", "toggle", "true", "false", "1", "0", "keep"):
                raise ValueError(f"Usage: view.draft_inject [on|off|toggle] [bar=auto|<N>] [preroll=<0..8>], got `{act}`")
            st = self._call_hook("view_draft_inject", act, bar=kw.get("bar"), preroll=kw.get("preroll"))
            if not isinstance(st, dict):
                st = {"enabled": act in ("on", "true", "1"), "bar_override": None, "preroll_bars": 2, "plan": None}
            en = bool(st.get("enabled", False))
            pl = st.get("plan") or {}
            bar_s = f" @B{pl['primary_bar']}" if pl.get("primary_bar") else ""
            canon_kw: dict[str, Any] = {}
            if "bar" in kw:
                canon_kw["bar"] = "auto" if st.get("bar_override") is None else st["bar_override"]
            if "preroll" in kw:
                canon_kw["preroll"] = st.get("preroll_bars", 2)
            return (
                f"Live Score Draft {'ON' if en else 'OFF'}{bar_s}",
                st,
                False,
                format_command("view.draft_inject", "on" if en else "off", **canon_kw),
            )

        if v == "view.score_mode":
            act = str(args[0]).strip().lower() if args else "toggle"
            if act not in ("sheet", "roll", "toggle"):
                raise ValueError(f"Usage: view.score_mode [sheet|roll|toggle] [ghosts=on|off|toggle], got `{act}`")
            ghosts_kw = kw.get("ghosts")
            if ghosts_kw is not None and str(ghosts_kw).strip().lower() not in ("on", "off", "toggle", "true", "false", "1", "0"):
                raise ValueError(f"Invalid ghosts value `{ghosts_kw}`; expected on|off|toggle")
            st = self._call_hook("view_score_mode", act, ghosts_kw)
            if not isinstance(st, dict):
                st = {"score_view_mode": act if act != "toggle" else "roll", "ghosts": True}
            m_out = str(st.get("score_view_mode", "sheet"))
            g_out = bool(st.get("ghosts", True))
            canon = format_command("view.score_mode", m_out, ghosts=("on" if g_out else "off") if ghosts_kw is not None else None)
            return f"Score view: {m_out} (ghosts {'ON' if g_out else 'OFF'})", st, False, canon

        if v == "view.track_mode":
            act = str(args[0]).strip().lower() if args else "toggle"
            if act not in ("timeline", "roll", "sheet", "toggle"):
                raise ValueError(f"Usage: view.track_mode [timeline|roll|sheet|toggle], got `{act}`")
            st = self._call_hook("view_track_mode", act)
            if not isinstance(st, dict):
                st = {"track_view_mode": act if act != "toggle" else "roll"}
            m_out = str(st.get("track_view_mode", "timeline"))
            return f"Track view: {m_out}", st, False, format_command("view.track_mode", m_out)

        if v == "view.phrase_context":
            raw_act = str(args[0]).strip().lower() if args else ("keep" if "ghosts" in kw else "next")
            if raw_act not in ("next", "prev", "off", "auto", "keep"):
                try:
                    ci = int(raw_act)
                except ValueError as exc:
                    raise ValueError(
                        f"Usage: view.phrase_context [next|prev|off|auto|<idx>] [ghosts=on|off|toggle], got `{raw_act}`"
                    ) from exc
                if ci < 0:
                    raise ValueError(f"Invalid phrase context index `{ci}` (must be >= 0)")
            ghosts_kw = kw.get("ghosts")
            if ghosts_kw is not None and str(ghosts_kw).strip().lower() not in ("on", "off", "toggle", "true", "false", "1", "0"):
                raise ValueError(f"Invalid ghosts value `{ghosts_kw}`; expected on|off|toggle")
            st = self._call_hook("view_phrase_context", raw_act, ghosts=ghosts_kw)
            if not isinstance(st, dict):
                st = {"enabled": raw_act != "off", "ghosts": True, "index": 0, "count": 0}
            lbl = f"Track Context @B{st['bar']}" if (st.get("enabled") and st.get("bar")) else (
                "Track Context OFF" if not st.get("enabled") else "Track Context (unplaced)"
            )
            return lbl, st, False, format_command("view.phrase_context", raw_act, ghosts=ghosts_kw)

        if v == "view.pin_track":
            raw_t = str(args[0]).strip() if args else "auto"
            if raw_t.lower() in ("auto", "off", "none", "clear"):
                self._call_hook("view_pin_track", None)
                return "Pinned track: auto", {"track_id": None}, False, "view.pin_track auto"
            tid = self._resolve_node_ref(raw_t)
            tn = g.get(tid)
            if tn.kind != "track":
                raise TypeError(f"Expected `track` node, got `{tn.kind}` ({tid})")
            self._call_hook("view_pin_track", tid)
            return f"Pinned backing track: {tn.name or tn.label or tid}", {"track_id": tid}, False, format_command("view.pin_track", tid)

        if v == "track.resync":
            tid = self._resolve_node_ref(args[0]) if args else (self._resolve_node_ref(kw["track"]) if kw.get("track") else None)
            async_m = _as_bool(kw.get("async"), False)
            res = self._call_hook("track_resync", track_id=tid, async_heavy=async_m)
            if not isinstance(res, dict):
                res = {"track_id": tid, "refreshed_ids": [], "queued_ids": [], "hot_swapped": False}
            n_ref = len(res.get("refreshed_ids") or ())
            n_q = len(res.get("queued_ids") or ())
            if n_ref or n_q:
                msg = f"Resynced {n_ref} take(s)" + (f" (+{n_q} queued)" if n_q else "")
            else:
                msg = "Backing track synced"
            return msg, res, bool(n_ref), format_command("track.resync", res.get("track_id"), **{"async": async_m if async_m else None})

        if v == "view.focus":
            if len(args) < 1:
                raise ValueError("Usage: view.focus <node_id>")
            nid = self._resolve_node_ref(args[0])
            open_ed = _as_bool(kw.get("open_editor"), True)
            self._call_hook("view_focus", nid, open_ed)
            return f"Focused {nid}", {"node_id": nid}, False, format_command("view.focus", nid, open_editor=open_ed)

        if v == "focus.kind":
            if len(args) < 1:
                raise ValueError("Usage: focus.kind <kind> [open_editor=true]")
            kind = args[0].strip().lower()
            open_ed = _as_bool(kw.get("open_editor"), True)
            if not g.nodes(kind=kind):
                raise LookupError(f"No nodes of kind `{kind}` exist in the project")
            focused_id = self._call_hook("focus_kind", kind, open_ed)
            if not focused_id:
                focused_id = g.nodes(kind=kind)[0].id
            return (
                f"Focused {kind}: {focused_id}",
                {"kind": kind, "node_id": focused_id},
                False,
                format_command("focus.kind", kind, open_editor=open_ed),
            )

        if v == "view.zoom":
            if len(args) < 1:
                raise ValueError("Usage: view.zoom <px_per_beat>")
            px = float(args[0])
            self._call_hook("view_zoom", px)
            return f"Zoom {px:g}px/beat", {"px_per_beat": px}, False, format_command("view.zoom", px)

        if v == "view.snap":
            if len(args) < 1:
                raise ValueError("Usage: view.snap <beats>")
            sb = float(args[0])
            self._call_hook("view_snap", sb)
            return f"Snap {sb:g} beats", {"snap_beats": sb}, False, format_command("view.snap", sb)

        if v == "view.loop":
            if not args or str(args[0]).strip().lower() in ("off", "clear", "none"):
                self._call_hook("view_loop", None, None, "clear")
                return "Track loop cleared", {"loop": None}, False, "view.loop off"
            if str(args[0]).strip().lower() == "toggle":
                self._call_hook("view_loop", None, None, "toggle")
                return "Track loop toggled", {"action": "toggle"}, False, "view.loop toggle"
            if len(args) < 2:
                raise ValueError("Usage: view.loop <start_beat> <end_beat> | off | toggle")
            b0 = max(0.0, float(args[0]))
            b1 = float(args[1])
            if b1 <= b0:
                raise ValueError(f"Loop end beat ({b1}) must be > start beat ({b0})")
            self._call_hook("view_loop", b0, b1, "set")
            return f"Track loop [{b0:g}..{b1:g}] beats", {"start_beat": b0, "end_beat": b1}, False, format_command("view.loop", b0, b1)

        if v == "phrase.set_mask":
            if len(args) < 1:
                raise ValueError("Usage: phrase.set_mask <phrase_id> [<mask_phrase_id|off>] [enforce=true|false]")
            pid = self._resolve_node_ref(args[0])
            pnode = g.get(pid)
            if pnode.kind != "phrase":
                raise TypeError(f"Expected `phrase` node, got `{pnode.kind}` ({pid})")
            raw_m = (args[1] if len(args) >= 2 else kw.get("mask", "")).strip()
            enf_arg = _as_bool(kw.get("enforce"), True) if "enforce" in kw else None
            patch: dict[str, Any] = {}
            if raw_m:
                if raw_m.lower() in ("off", "none", "clear"):
                    patch["mask_phrase_id"] = None
                    patch["mask_enforce"] = None
                elif raw_m.lower() in ("context", "ctx", "track", "chords", "__track_context__"):
                    patch["mask_phrase_id"] = "__track_context__"
                    if enf_arg is None and "mask_enforce" not in pnode.metadata:
                        patch["mask_enforce"] = True
                else:
                    mid = self._resolve_node_ref(raw_m)
                    mn = g.get(mid)
                    if mn.kind != "phrase":
                        raise TypeError(f"Expected `phrase` node for mask, got `{mn.kind}` ({mid})")
                    if mid == pid:
                        raise ValueError("A phrase cannot mask itself")
                    patch["mask_phrase_id"] = mid
                    if enf_arg is None and "mask_enforce" not in pnode.metadata:
                        patch["mask_enforce"] = True
            if enf_arg is not None:
                patch["mask_enforce"] = enf_arg
            res = c.update_metadata(pid, patch)
            self._call_hook("on_graph_changed")
            saved_m = res["node"]["metadata"].get("mask_phrase_id")
            saved_e = bool(res["node"]["metadata"].get("mask_enforce", True))
            lbl_s = f"Phrase mask on `{pid}`: {saved_m} ({'Lock' if saved_e else 'Free'})" if saved_m else f"Cleared phrase mask on `{pid}`"
            canon = format_command("phrase.set_mask", pid, saved_m or "off", enforce=saved_e if saved_m else None)
            return lbl_s, {"node": res["node"], "mask_phrase_id": saved_m, "enforce": saved_e}, True, canon

        if v == "phrase.set_grid":
            if len(args) < 1:
                raise ValueError(
                    "Usage: phrase.set_grid <phrase_id> [default_subdiv=1..12] [default_ratios=2,1|none] "
                    "[span=start:end div=1..12 ratios=...] [clear_span=start:end] [reset=true]"
                )
            pid = self._resolve_node_ref(args[0])
            pnode = g.get(pid)
            if pnode.kind != "phrase":
                raise TypeError(f"Expected `phrase` node, got `{pnode.kind}` ({pid})")
            cur_grid = normalize_rhythm_grid(pnode.metadata.get("rhythm_grid"))
            if _as_bool(kw.get("reset"), False):
                cur_grid = default_rhythm_grid(2)
            if "default_subdiv" in kw:
                ds = int(kw["default_subdiv"])
                dr = kw.get("default_ratios")
                if dr is not None and str(dr).strip().lower() in ("none", "off", "equal", ""):
                    dr = None
                cur_grid = normalize_rhythm_grid({
                    **cur_grid,
                    "default_subdiv": ds,
                    "default_ratios": dr if "default_ratios" in kw else (cur_grid.get("default_ratios") if ds == cur_grid["default_subdiv"] else None),
                })
            elif "default_ratios" in kw:
                dr_raw = str(kw["default_ratios"]).strip()
                dr_val: Any = None if dr_raw.lower() in ("none", "off", "equal", "") else dr_raw
                cur_grid = normalize_rhythm_grid({**cur_grid, "default_ratios": dr_val})
            if "clear_span" in kw:
                parts = str(kw["clear_span"]).split(":")
                if len(parts) != 2:
                    raise ValueError("`clear_span` must be `start:end` (e.g. `3:4`)")
                cur_grid = clear_grid_span(cur_grid, float(parts[0]), float(parts[1]))
            if "span" in kw:
                parts = str(kw["span"]).split(":")
                if len(parts) != 2:
                    raise ValueError("`span` must be `start:end` (e.g. `3:4`)")
                sp_s, sp_e = float(parts[0]), float(parts[1])
                sp_div = int(kw.get("div", 3))
                sp_rat_raw = kw.get("ratios")
                sp_rat: Any = None if (sp_rat_raw is None or str(sp_rat_raw).strip().lower() in ("none", "off", "equal", "")) else sp_rat_raw
                if _as_bool(kw.get("per_beat"), False) and (sp_e - sp_s) > 1.0 + 1e-4:
                    cur_b = sp_s
                    while cur_b < sp_e - 1e-4:
                        nxt_b = min(sp_e, round(cur_b + 1.0, 4))
                        cur_grid = set_grid_span(cur_grid, cur_b, nxt_b, sp_div, ratios=sp_rat)
                        cur_b = nxt_b
                else:
                    cur_grid = set_grid_span(cur_grid, sp_s, sp_e, sp_div, ratios=sp_rat)

            patch_val = None if is_default_grid(cur_grid) else cur_grid
            res = c.update_metadata(pid, {"rhythm_grid": patch_val})
            self._call_hook("on_graph_changed")
            lbl_s = f"Updated rhythm grid on `{pid}`" if patch_val is not None else f"Reset rhythm grid on `{pid}`"
            canon = format_command("phrase.set_grid", pid, **kw)
            return lbl_s, {"node": res["node"], "rhythm_grid": cur_grid}, True, canon

        if v == "view.mask":
            raw_m = (args[0] if args else kw.get("phrase", "")).strip()
            enf_arg = _as_bool(kw.get("enforce"), True) if "enforce" in kw else None
            if not raw_m and enf_arg is not None:
                self._call_hook("view_mask_enforce", enf_arg)
                return f"Phrase mask {'locked' if enf_arg else 'free (guide only)'}", {"enforce": enf_arg}, False, format_command("view.mask", enforce=enf_arg)
            if not raw_m or raw_m.lower() in ("off", "none", "clear"):
                self._call_hook("view_mask", None)
                return "Phrase mask off", {"mask_phrase_id": None}, False, "view.mask off"
            mid = self._resolve_node_ref(raw_m)
            mn = g.get(mid)
            if mn.kind != "phrase":
                raise TypeError(f"Expected `phrase` node for mask, got `{mn.kind}` ({mid})")
            self._call_hook("view_mask", mid)
            if enf_arg is not None:
                self._call_hook("view_mask_enforce", enf_arg)
            return f"Phrase mask: {mn.name or mn.label or mid}", {"mask_phrase_id": mid, "enforce": enf_arg}, False, format_command("view.mask", mid, enforce=enf_arg)

        if v == "studio.rec_start":
            tw = int(kw.get("width", "1920"))
            th = int(kw.get("height", "1080"))
            fps = int(kw.get("fps", "30"))
            stem = str(kw.get("name", "")).strip()
            out_p = self._call_hook("studio_rec_start", width=tw, height=th, fps=fps, stem=stem)
            return f"Recording {tw}x{th} video + 48kHz audio...", {"mp4_path": str(out_p or "")}, False, format_command("studio.rec_start", width=tw, height=th, fps=fps)

        if v == "studio.rec_stop":
            wait_ex = _as_bool(kw.get("wait"), False)
            res_rec = self._call_hook("studio_rec_stop", wait=wait_ex)
            mp4_s = str(res_rec) if res_rec else ""
            msg_s = f"Exporting YouTube MP4 -> {mp4_s}" if mp4_s else "Recording stopped"
            return msg_s, {"mp4_path": mp4_s}, False, format_command("studio.rec_stop", wait=wait_ex if wait_ex else None)

        if v == "view.seed":
            if len(args) < 1:
                raise ValueError("Usage: view.seed <int>")
            sv = int(args[0])
            self._call_hook("view_seed", sv)
            return f"Seed {sv}", {"seed": sv}, False, format_command("view.seed", sv)

        if v == "view.select_voice":
            if len(args) < 1:
                raise ValueError("Usage: view.select_voice <voice_id>")
            vid = self._resolve_node_ref(args[0])
            self._call_hook("view_select_voice", vid)
            return f"Selected voice {vid}", {"voice_id": vid}, False, format_command("view.select_voice", vid)

        if v == "view.toggle_hidden":
            val = _as_bool(args[0], True) if args else None
            self._call_hook("view_toggle_hidden", val)
            canon = format_command("view.toggle_hidden", val) if val is not None else "view.toggle_hidden"
            return "Toggled hidden nodes", {"value": val}, False, canon

        if v == "project.reload":
            diff = c.sync_from_disk_if_changed(force=True)
            if diff is not None and diff.has_changes:
                summary_part = diff.summary(c.graph)
                self._undo_labels.append(f"External sync ({summary_part})")
                self._redo_labels.clear()
                self._call_hook("on_external_sync", diff)
                self._call_hook("on_graph_changed")
                return (
                    f"Synced: {summary_part}",
                    {
                        "changed": True,
                        "added": list(diff.added),
                        "updated": list(diff.updated),
                        "removed": list(diff.removed),
                        "tags_changed": list(diff.tags_changed),
                    },
                    False,
                    "project.reload",
                )
            return "Project already up to date", {"changed": False}, False, "project.reload"

        if v in ("project.bundle", "project.freeze"):
            raw_zip = kw.get("zip")
            export_zip = False
            zip_out: str | None = None
            if raw_zip is not None:
                s_z = str(raw_zip).strip()
                if s_z.lower() in ("1", "true", "yes", "on"):
                    export_zip = True
                elif s_z.lower() not in ("0", "false", "no", "off", ""):
                    export_zip = True
                    zip_out = s_z
            res = c.command_bundle_project(export_zip=export_zip, zip_path=zip_out)
            self._call_hook("on_graph_changed")
            parts: list[str] = []
            if res["assets_copied"]:
                parts.append(f"{res['assets_copied']} asset(s)")
            if res["paths_relativized"]:
                parts.append(f"{res['paths_relativized']} path(s) portable")
            if res["wasm_bundled"]:
                parts.append(f"{len(res['wasm_bundled'])} WASM")
            if res["wasm_fx_bundled"]:
                parts.append(f"{len(res['wasm_fx_bundled'])} WASM FX")
            if res["zip_path"]:
                parts.append(f"zip={Path(res['zip_path']).name}")
            if res["warnings"]:
                parts.append(f"{len(res['warnings'])} warning(s)")
            summary = ", ".join(parts) if parts else "already self-contained"
            canon = format_command("project.bundle", zip=zip_out or (True if export_zip else None))
            return f"Bundled project ({summary})", res, bool(res["paths_relativized"]), canon

        if v == "project.check":
            rep = c.command_audit_project()
            if rep["is_self_contained"]:
                msg = f"Project OK ({rep['schema_version']}, {rep['node_count']} nodes, self-contained)"
            else:
                issues: list[str] = []
                if rep["missing_audio_blobs"]:
                    issues.append(f"{len(rep['missing_audio_blobs'])} missing audio")
                if rep["external_reference_paths"]:
                    issues.append(f"{len(rep['external_reference_paths'])} ext ref(s)")
                if rep["missing_reference_paths"]:
                    issues.append(f"{len(rep['missing_reference_paths'])} missing ref(s)")
                if rep["unbundled_wasm_synths"]:
                    issues.append(f"{len(rep['unbundled_wasm_synths'])} unbundled WASM")
                if rep["unbundled_wasm_fx"]:
                    issues.append(f"{len(rep['unbundled_wasm_fx'])} unbundled FX")
                msg = f"Project check: {', '.join(issues)} — run `project.bundle`"
            return msg, rep, False, "project.check"

        if v == "project.open":
            target = str(kw.get("path") or (args[0] if args else "")).strip()
            if not target:
                raise ValueError("Usage: project.open <path_or_name>")
            self._call_hook("before_project_switch")
            res = c.switch_project(target, create_new=False)
            self._undo_labels.clear()
            self._redo_labels.clear()
            self._call_hook("on_project_switched", res)
            disp = res.get("title") or res.get("dir_name") or target
            return f"Opened project: {disp}", res, False, format_command("project.open", res["project_dir"])

        if v == "project.new":
            target = str(kw.get("name") or kw.get("path") or (args[0] if args else "")).strip()
            if not target:
                raise ValueError("Usage: project.new <name_or_path> [title=...] [bpm=120] [key=\"C major\"]")
            self._call_hook("before_project_switch")
            bpm_arg = float(kw["bpm"]) if kw.get("bpm") else None
            key_arg = str(kw.get("key") or "").strip()
            title_arg = str(kw.get("title") or "").strip()
            res = c.switch_project(
                target,
                create_new=True,
                title=title_arg,
                bpm=bpm_arg,
                key=key_arg,
            )
            self._undo_labels.clear()
            self._redo_labels.clear()
            self._call_hook("on_project_switched", res)
            disp = res.get("title") or res.get("dir_name") or target
            canon = format_command("project.new", target, title=title_arg or None, bpm=bpm_arg, key=key_arg or None)
            return f"Created project: {disp}", res, False, canon

        if v == "project.sketch":
            from engine.project_io import next_sketch_project_name

            self._call_hook("before_project_switch")
            prefix = str(kw.get("prefix") or (args[0] if args else "luonnos")).strip() or "luonnos"
            bpm_arg = float(kw["bpm"]) if kw.get("bpm") else None
            key_arg = str(kw.get("key") or "").strip()
            slug, title_s = next_sketch_project_name(prefix=prefix)
            res = c.switch_project(
                slug,
                create_new=True,
                title=title_s,
                bpm=bpm_arg,
                key=key_arg,
            )
            self._undo_labels.clear()
            self._redo_labels.clear()
            self._call_hook("on_project_switched", res)
            canon = format_command("project.sketch", prefix=prefix, bpm=bpm_arg, key=key_arg or None)
            return f"New sketch ready: {res.get('title') or slug}", res, False, canon

        if v == "project.rename":
            new_name = str(kw.get("name") or (" ".join(args) if args else "")).strip()
            if not new_name:
                raise ValueError('Usage: project.rename "<new_name>" [title=...]')
            title_arg = str(kw.get("title") or "").strip()
            self._call_hook("before_project_switch")
            res = c.rename_project(new_name, title=title_arg)
            self._call_hook("on_project_switched", res)
            canon = format_command("project.rename", new_name, title=title_arg or None)
            return f"Renamed project -> {res.get('title') or res.get('dir_name')}", res, False, canon

        if v == "project.export":
            from engine.project_io import export_project_outputs

            mode = str(kw.get("mode") or (args[0] if args else "wav")).strip().lower()
            tid = self._resolve_node_ref(kw["track"]) if kw.get("track") else None
            mid = self._resolve_node_ref(kw["mixer"]) if kw.get("mixer") else None
            out_p = str(kw.get("path") or "").strip() or None
            custom_name = str(kw.get("name") or "").strip() or None
            with c._lock:
                res = export_project_outputs(
                    c.project_dir,
                    c.graph,
                    c.runner,
                    mode=mode,
                    track_id=tid,
                    mixer_id=mid,
                    out_path=out_p,
                    custom_name=custom_name,
                )
                if mode == "zip":
                    c._save_gen += 1
                    c._record_disk_signature()
            if mode == "zip":
                self._call_hook("on_graph_changed")
                summary = f"Exported portable .zip -> {Path(res['path']).name}"
            elif mode == "stems":
                summary = f"Exported {res['count']} stem(s) -> {Path(res['path']).name}/ ({res['duration_sec']:.1f}s)"
            elif mode == "mp3":
                summary = f"Exported {Path(res['path']).name} (320k MP3 · {res['duration_sec']:.1f}s · peak {res['peak_dbfs']:+.1f} dBFS)"
            else:
                summary = f"Exported {Path(res['path']).name} ({res['duration_sec']:.1f}s · peak {res['peak_dbfs']:+.1f} dBFS · RMS {res['rms_db']:+.1f} dB)"
            canon = format_command("project.export", mode=mode, track=tid, mixer=mid, name=custom_name, path=out_p)
            return summary, res, False, canon

        if v == "project.export_all":
            from engine.project_io import export_project_all_variants

            mode = str(kw.get("mode") or (args[0] if args else "wav")).strip().lower()
            out_dir = str(kw.get("dir") or kw.get("path") or "").strip() or None
            with c._lock:
                res = export_project_all_variants(
                    c.project_dir,
                    c.graph,
                    c.runner,
                    mode=mode,
                    out_dir=out_dir,
                )
            names = ", ".join(Path(f).name for f in res["files"][:4])
            more = f" (+{len(res['files']) - 4})" if len(res["files"]) > 4 else ""
            summary = f"Exported {res['count']} {mode.upper()} variant(s) -> {names}{more}"
            canon = format_command("project.export_all", mode=mode, dir=out_dir)
            return summary, res, False, canon

        if v == "project.set_title":
            val = str(kw["value"]) if "value" in kw else (" ".join(args) if args else "")
            res = c.command_set_project_text(
                "project.title",
                val.strip(),
                role="project_title",
                default_name="Song Title",
                language="fi",
            )
            self._call_hook("on_graph_changed")
            disp = val.strip() or "(untitled)"
            return f"Song title -> {disp}", res, bool(res.get("changed")), format_command("project.set_title", val.strip())

        if v == "project.set_album":
            val = str(kw["value"]) if "value" in kw else (" ".join(args) if args else "")
            res = c.command_set_project_text(
                "project.album",
                val.strip(),
                role="project_album",
                default_name="Published Album",
                language="fi",
            )
            self._call_hook("on_graph_changed")
            disp = val.strip() or "(none)"
            return f"Published album -> {disp}", res, bool(res.get("changed")), format_command("project.set_album", val.strip())

        if v == "project.set_notes":
            val = str(kw["value"]) if "value" in kw else (" ".join(args) if args else "")
            res = c.command_set_project_text(
                "project.notes",
                val,
                role="project_notes",
                default_name="Song Memories & Notes",
                language="fi",
            )
            self._call_hook("on_graph_changed")
            return f"Saved song memories ({len(val)} chars)", res, bool(res.get("changed")), format_command("project.set_notes", val)

        if v == "project.set_seed":
            raw = str(kw.get("value", args[0] if args else "toggle")).strip().lower()
            cur_n = c.graph.get_tag_node("project.seed")
            cur_seed = bool(
                cur_n is not None
                and cur_n.kind == "text"
                and cur_n.as_text().strip().lower() in ("1", "true", "yes", "seed")
            )
            if raw in ("", "toggle"):
                new_seed = not cur_seed
            elif raw in ("1", "true", "yes", "on", "seed"):
                new_seed = True
            elif raw in ("0", "false", "no", "off", "song"):
                new_seed = False
            else:
                raise ValueError(f"Expected true, false, or toggle for project.set_seed, got {raw!r}")
            res = c.command_set_project_text(
                "project.seed",
                "true" if new_seed else "",
                role="project_seed",
                default_name="Seed / Source Project Flag",
                language="",
            )
            self._call_hook("on_graph_changed")
            msg = (
                "Marked as Seed / Source project (excluded from album catalog)"
                if new_seed
                else "Marked as Song project (included in album catalog)"
            )
            return msg, res, bool(res.get("changed")), format_command("project.set_seed", "true" if new_seed else "false")

        if v == "history.undo":
            res = c.undo()
            if res["changed"] and self._undo_labels:
                lbl = self._undo_labels.pop()
                self._redo_labels.append(lbl)
                msg = f"Undo: {lbl}"
            else:
                msg = "Undid last action" if res["changed"] else "Nothing to undo"
            self._call_hook("on_graph_changed")
            return msg, res, False, "history.undo"

        if v == "history.redo":
            res = c.redo()
            if res["changed"] and self._redo_labels:
                lbl = self._redo_labels.pop()
                self._undo_labels.append(lbl)
                msg = f"Redo: {lbl}"
            else:
                msg = "Redid action" if res["changed"] else "Nothing to redo"
            self._call_hook("on_graph_changed")
            return msg, res, False, "history.redo"

        return None

    def export_transcript(self, *, include_view: bool = False) -> str:
        """Emit replayable `.ss` transcript lines (successful mutating commands by default)."""
        lines = ["# Super Studio Command Transcript (.ss)"]
        for entry in self.transcript:
            if not entry.ok:
                continue
            if not entry.mutating and not include_view:
                continue
            lines.append(entry.line)
        return "\n".join(lines) + "\n"

    def replay(self, script: str) -> list[CommandResult]:
        """Deterministically replay a `.ss` transcript string line-by-line."""
        return self.execute_script(script, atomic=False, stop_on_error=False, dry_run=False).results

    @staticmethod
    def _join_script_lines(script: str) -> list[tuple[int, str]]:
        """Parse a `.ss` script into `(start_line_no, logical_command)` pairs supporting `\\` continuations."""
        logical: list[tuple[int, str]] = []
        buf: list[str] = []
        start_ln = 0
        for ln_no, raw in enumerate(script.splitlines(), start=1):
            s = raw.strip()
            if not buf:
                if not s or s.startswith("#"):
                    continue
                start_ln = ln_no
            if s.endswith("\\"):
                buf.append(s[:-1].rstrip())
                continue
            buf.append(s)
            joined = " ".join(part for part in buf if part).strip()
            if joined and not joined.startswith("#"):
                logical.append((start_ln, joined))
            buf.clear()
        if buf:
            joined = " ".join(part for part in buf if part).strip()
            if joined and not joined.startswith("#"):
                logical.append((start_ln, joined))
        return logical

    @staticmethod
    def _expand_script_vars(line: str, variables: Mapping[str, str]) -> str:
        if "$" not in line or not variables:
            return line

        def _sub(m: re.Match[str]) -> str:
            name = m.group(1) or m.group(2)
            if name in variables:
                return variables[name]
            return m.group(0)

        return re.sub(r"\$\{([A-Za-z_][A-Za-z0-9_]*)\}|\$([A-Za-z_][A-Za-z0-9_]*)", _sub, line)

    @staticmethod
    def _extract_captured_id(res: CommandResult) -> str:
        d = res.data or {}
        if isinstance(d.get("node"), Mapping) and d["node"].get("id"):
            return str(d["node"]["id"])
        for key in ("node_id", "phrase_id", "voice_id", "curve_id", "track_id", "clip_id", "auto_id", "channel_id"):
            if d.get(key):
                return str(d[key])
        return ""

    def execute_script(
        self,
        script: str,
        *,
        atomic: bool = False,
        stop_on_error: bool = True,
        dry_run: bool = False,
        label: str = "Script Batch",
    ) -> ScriptRunResult:
        """Execute a multi-line `.ss` script with optional `let <var>`, atomic rollback, and dry-run (`SPEC-065`)."""
        entries = self._join_script_lines(script)
        run = ScriptRunResult(ok=True, dry_run=bool(dry_run))
        implicit_tx = bool(atomic or dry_run)
        started_implicit_tx = False
        if implicit_tx and self._tx_state is None:
            self._begin_transaction(label=label)
            started_implicit_tx = True

        try:
            for ln_no, raw_line in entries:
                expanded = self._expand_script_vars(raw_line, run.variables)
                let_var: str | None = None
                m_let = re.match(r"^let\s+([A-Za-z_][A-Za-z0-9_]*)\s+(.+)$", expanded)
                if m_let:
                    let_var = m_let.group(1)
                    cmd_str = m_let.group(2).strip()
                else:
                    cmd_str = expanded

                res = self.execute(cmd_str)
                run.results.append(res)
                run.line_numbers.append(ln_no)
                if res.ok:
                    cap_id = self._extract_captured_id(res)
                    if cap_id:
                        run.variables["last_id"] = cap_id
                    if let_var is not None:
                        if not cap_id:
                            res_err = CommandResult(
                                ok=False,
                                line=cmd_str,
                                verb=res.verb,
                                summary=f"`let {let_var}` captured no node/item ID",
                                error=f"`let {let_var}` captured no node/item ID from `{res.verb}`",
                            )
                            run.results[-1] = res_err
                            run.ok = False
                            run.failed_line = ln_no
                            run.error = res_err.error
                            if stop_on_error or implicit_tx:
                                break
                        else:
                            run.variables[let_var] = cap_id
                else:
                    run.ok = False
                    if run.failed_line is None:
                        run.failed_line = ln_no
                        run.error = res.error or res.summary
                    if stop_on_error or implicit_tx:
                        break
        finally:
            if dry_run:
                if self._tx_state is not None:
                    self._rollback_transaction(persist=False)
                    run.rolled_back = True
            elif started_implicit_tx and self._tx_state is not None:
                if run.ok:
                    self._commit_transaction(persist=True)
                else:
                    self._rollback_transaction(persist=False)
                    run.rolled_back = True
            elif not run.ok and self._tx_state is not None:
                # Script opened an explicit `tx.begin` and failed before `tx.commit` -> fail-closed rollback!
                self._rollback_transaction(persist=False)
                run.rolled_back = True
        return run
