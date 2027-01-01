"""Procedural phrase algebra & decimal transform derivations for `StudioRunner`."""
from __future__ import annotations

from core.counterpoint import (
    STYLE_DISPLAY_LABELS,
    VALID_CP_LENSES,
    VALID_CP_REGISTERS,
    VALID_CP_STYLES,
    generate_counterpoint_phrase,
)
from core.kinds import canonical_time_sig
from core.phrase_split import split_phrase_payload
from core.procedural import parse_key_signature
from core.rekey import canonical_root_name, rekey_phrase_payload
from core.step_seq import transpose_lane_lengths
from core.voice_separation import (
    VoiceSeparationConfig,
    extract_single_voice_phrase,
    split_phrase_into_voices,
    voice_role_labels,
)
from .runner_shared import *  # noqa: F401,F403


class RunnerProceduralMixin:
    # ------------------------------------------------------------------
    # Linguistic & Music-Theory DAG Commands (`WRK-002` wired to DAG!)
    # ------------------------------------------------------------------

    def detect_and_derive_key(
        self,
        graph: ProvenanceGraph,
        phrase_id: str,
        *,
        bind_project_key: bool = False,
    ) -> dict[str, Node]:
        """Run `finnish.detect_key` on a `phrase` node, deriving immutable `key` (`text`) + `in_scale_ratio` (`decimal`)."""
        phrase = graph.get(phrase_id)
        if phrase.kind != "phrase":
            raise TypeError(f"Expected `phrase` node, got `{phrase.kind}` ({phrase_id})")
        est = detect_key(phrase.payload["notes"])
        derived = graph.derive_many(
            "finnish.detect_key",
            inputs={"phrase": phrase_id},
            outputs={
                "key": ("text", {"value": est.key, "language": "", "role": "key"}),
                "in_scale_ratio": ("decimal", {"value": Decimal(str(est.in_scale_ratio)), "unit": "ratio"}),
            },
            labels={"key": f"Detected Key ({est.key})", "in_scale_ratio": "Diatonic Ratio"},
        )
        if bind_project_key:
            graph.bind_tag("project.key", derived["key"].id)
        return derived

    def check_phrase_alignment(
        self,
        graph: ProvenanceGraph,
        phrase_id: str,
        *,
        lyrics_node_id: str | None = None,
    ) -> AlignmentReport:
        """Inspect Finnish syllable-to-note alignment for a `phrase` (and optional upstream `text` lyrics node)."""
        phrase = graph.get(phrase_id)
        if phrase.kind != "phrase":
            raise TypeError(f"Expected `phrase` node, got `{phrase.kind}` ({phrase_id})")
        lyrics = self._extract_canonical_lyrics(graph, phrase, lyrics_node_id)
        return align_lyrics_to_notes(lyrics, phrase.payload["notes"])

    # ------------------------------------------------------------------
    # Live Pure-Python Derivations (`SPEC-015`: `decimal.transform`, `phrase.transpose`)
    # ------------------------------------------------------------------

    @staticmethod
    def _compute_decimal_transform_payload(
        src: Node,
        *,
        op: str,
        factor: Decimal | None = None,
        delta: Decimal | None = None,
    ) -> tuple[dict[str, Any], dict[str, Any], str]:
        if src.kind != "decimal":
            raise TypeError(f"Expected `decimal` node, got `{src.kind}` ({src.id})")
        val = src.as_decimal()
        unit = str(src.payload.get("unit", ""))
        op_norm = op.strip().lower()
        if op_norm == "scale":
            if factor is None:
                raise ValueError("`decimal.transform` with op='scale' requires `factor`")
            fac = Decimal(str(factor))
            out_val = (val * fac).normalize()
            params = {"op": "scale", "factor": str(fac)}
            suffix = f"×{fac.normalize()}"
        elif op_norm == "offset":
            if delta is None:
                raise ValueError("`decimal.transform` with op='offset' requires `delta`")
            dlt = Decimal(str(delta))
            out_val = (val + dlt).normalize()
            params = {"op": "offset", "delta": str(dlt)}
            sign = "+" if dlt >= 0 else ""
            suffix = f"{sign}{dlt.normalize()}"
        else:
            raise ValueError(f"Unsupported decimal.transform op `{op}` (expected 'scale' or 'offset')")
        if unit.lower() == "bpm" and not (Decimal("30") <= out_val <= Decimal("260")):
            raise ValueError(f"Derived BPM must be between 30 and 260 (got {out_val})")
        return {"value": out_val, "unit": unit}, params, suffix

    def derive_decimal_transform(
        self,
        graph: ProvenanceGraph,
        input_id: str,
        *,
        op: str = "scale",
        factor: Decimal | float | str | None = None,
        delta: Decimal | float | str | None = None,
        replace_id: str | None = None,
        delete_old: bool = False,
        name: str = "",
        label: str = "",
    ) -> Node:
        """Derive a live `decimal` node via `decimal.transform` (`scale`/`offset`), optionally replacing `replace_id`."""
        src = graph.get(input_id)
        fac = Decimal(str(factor)) if factor is not None else None
        dlt = Decimal(str(delta)) if delta is not None else None
        payload, params, suffix = self._compute_decimal_transform_payload(src, op=op, factor=fac, delta=dlt)
        base_name = src.name or src.label or src.id
        derived = graph.derive(
            "decimal.transform",
            inputs={"value": src.id},
            kind="decimal",
            payload=payload,
            output_key="value",
            params=params,
            name=name or f"{base_name} ({suffix})",
            label=label or f"{base_name} ({suffix})",
        )
        if replace_id:
            exclude = (derived.id,) if replace_id == src.id else ()
            graph.replace_node(replace_id, derived.id, delete_old=delete_old, exclude_ids=exclude)
        return graph.get(derived.id)

    @staticmethod
    def _compute_phrase_transpose_payload(src: Node, semitones: int) -> dict[str, Any]:
        if src.kind != "phrase":
            raise TypeError(f"Expected `phrase` node, got `{src.kind}` ({src.id})")
        semi = int(semitones)
        if not (-36 <= semi <= 36):
            raise ValueError(f"Transpose semitones must be in [-36, 36], got {semi}")
        out = src.payload_copy()
        sign = "+" if semi >= 0 else ""
        out["name"] = f"{src.payload.get('name') or src.name or src.id} ({sign}{semi}st)"
        new_notes: list[dict[str, Any]] = []
        for nt in out.get("notes") or ():
            nd = dict(nt)
            nd["pitch"] = max(24, min(108, int(nd.get("pitch", 60)) + semi))
            new_notes.append(nd)
        out["notes"] = new_notes
        if out.get("lane_lengths"):
            out["lane_lengths"] = transpose_lane_lengths(
                out.get("lane_lengths"), semi, min_pitch=24, max_pitch=108
            )
        return out

    def derive_phrase_transpose(
        self,
        graph: ProvenanceGraph,
        phrase_id: str,
        *,
        semitones: int,
        replace_id: str | None = None,
        delete_old: bool = False,
        name: str = "",
        label: str = "",
    ) -> Node:
        """Derive a live transposed `phrase` node (`phrase.transpose`), optionally replacing `replace_id`."""
        src = graph.get(phrase_id)
        semi = int(semitones)
        payload = self._compute_phrase_transpose_payload(src, semi)
        sign = "+" if semi >= 0 else ""
        base_name = src.name or src.payload.get("name") or src.id
        derived = graph.derive(
            "phrase.transpose",
            inputs={"phrase": src.id},
            kind="phrase",
            payload=payload,
            output_key="phrase",
            params={"semitones": semi},
            name=name or f"{base_name} ({sign}{semi}st)",
            label=label or f"{base_name} ({sign}{semi}st)",
        )
        if replace_id:
            exclude = (derived.id,) if replace_id == src.id else ()
            graph.replace_node(replace_id, derived.id, delete_old=delete_old, exclude_ids=exclude)
        return graph.get(derived.id)

    def _canonical_rekey_str(self, key: str) -> str:
        root_pc, mode = parse_key_signature(key)
        raw_root = key.strip().split()[0] if key.strip() else ""
        return f"{canonical_root_name(root_pc, raw_root)} {mode}"

    def derive_phrase_rekey(
        self,
        graph: ProvenanceGraph,
        phrase_id: str,
        *,
        from_key: str,
        to_key: str,
        octave_shift: int = 0,
        accidental_mode: str = "preserve",
        replace_id: str | None = None,
        delete_old: bool = False,
        name: str = "",
        label: str = "",
    ) -> Node:
        """Derive a live diatonically re-keyed `phrase` node (`phrase.rekey`, `SPEC-109`)."""
        src = graph.get(phrase_id)
        if src.kind != "phrase":
            raise TypeError(f"Expected `phrase` node, got `{src.kind}` ({phrase_id})")
        fk = self._canonical_rekey_str(from_key)
        tk = self._canonical_rekey_str(to_key)
        oct_s = max(-2, min(2, int(octave_shift)))
        acc_m = str(accidental_mode or "preserve").strip().lower()
        base_name = src.name or src.payload.get("name") or src.id
        out_name = name or f"{base_name} (→ {tk})"
        payload = rekey_phrase_payload(
            src.payload,
            fk,
            tk,
            octave_shift=oct_s,
            accidental_mode=acc_m,
            name=out_name,
        )
        derived = graph.derive(
            "phrase.rekey",
            inputs={"phrase": src.id},
            kind="phrase",
            payload=payload,
            output_key="phrase",
            params={
                "from_key": fk,
                "to_key": tk,
                "octave_shift": oct_s,
                "accidental_mode": acc_m,
            },
            name=out_name,
            label=label or out_name,
        )
        if replace_id:
            exclude = (derived.id,) if replace_id == src.id else ()
            graph.replace_node(replace_id, derived.id, delete_old=delete_old, exclude_ids=exclude)
        return graph.get(derived.id)

    def rekey_phrase_in_place(
        self,
        graph: ProvenanceGraph,
        phrase_id: str,
        *,
        from_key: str,
        to_key: str,
        octave_shift: int = 0,
        accidental_mode: str = "preserve",
    ) -> Node:
        """Remap an editable phrase's notes in place in 1 atomic Undo step (`SPEC-109`)."""
        src = graph.get(phrase_id)
        if src.kind != "phrase":
            raise TypeError(f"Expected `phrase` node, got `{src.kind}` ({phrase_id})")
        if not src.is_editable:
            raise TypeError(
                f"Phrase `{phrase_id}` is derived/read-only and cannot be re-keyed in place; "
                "use `in_place=false` to derive a live copy or thaw it first"
            )
        fk = self._canonical_rekey_str(from_key)
        tk = self._canonical_rekey_str(to_key)
        oct_s = max(-2, min(2, int(octave_shift)))
        acc_m = str(accidental_mode or "preserve").strip().lower()
        new_payload = rekey_phrase_payload(
            src.payload,
            fk,
            tk,
            octave_shift=oct_s,
            accidental_mode=acc_m,
        )
        return graph.update_node(src.id, new_payload)

    # ------------------------------------------------------------------
    # Composable Procedural Phrase Algebra (`SPEC-020` / `WRK-016`)
    # ------------------------------------------------------------------

    def _resolve_key_only(self, graph: ProvenanceGraph, key_node_id: str | None = None) -> tuple[str, str | None]:
        k_node = graph.get(key_node_id) if key_node_id is not None else graph.get_tag_node("project.key")
        if k_node is not None:
            if k_node.kind != "text":
                raise TypeError(f"Key node `{k_node.id}` must be `text`, got `{k_node.kind}`")
            return k_node.as_text(), k_node.id
        sm_node = graph.get_tag_node("project.song_map")
        if sm_node is not None and sm_node.kind == "song_map":
            return str(sm_node.payload.get("key", "C major")), None
        return "C major", None

    def derive_phrase_chords(
        self,
        graph: ProvenanceGraph,
        progression: str | None = None,
        *,
        progression_node_id: str | None = None,
        key_node_id: str | None = None,
        bars: float | str | None = None,
        octave: int = 3,
        voicing: str = "close",
        velocity: int = 84,
        gate: float = 0.95,
        time_sig: str = "4/4",
        key_override: str | None = None,
        name: str = "",
        label: str = "",
    ) -> Node:
        """Derive a live chord-progression `phrase` node (`phrase.chords`) wired to a `text` progression + key."""
        prog_node: Node | None = None
        if progression_node_id is not None:
            prog_node = graph.get(progression_node_id)
            if prog_node.kind != "text":
                raise TypeError(f"Expected `text` progression node, got `{prog_node.kind}`")
            prog_text = prog_node.as_text()
        else:
            prog_text = (progression or "").strip()
            if not prog_text:
                raise ValueError("`phrase.chords` requires a non-empty progression string (e.g. 'Am | F | C | G')")

        ko_clean = str(key_override or "").strip()
        if ko_clean:
            key_str = ko_clean
            resolved_key_id = None
        else:
            key_str, resolved_key_id = self._resolve_key_only(graph, key_node_id=key_node_id)
        is_auto_bars = bars is None or (isinstance(bars, str) and bars.strip().lower() in ("", "auto", "none"))
        bars_param: float | str = "auto" if is_auto_bars else float(bars)
        ts_clean = str(time_sig or "4/4").strip() or "4/4"
        # Validate & generate BEFORE creating the `text` progression node so invalid chords never leak orphans (`BUG-098`)
        payload = generate_chord_phrase(
            prog_text,
            key=key_str,
            bars=bars_param,
            octave=int(octave),
            voicing=str(voicing),
            velocity=int(velocity),
            gate=float(gate),
            time_sig=ts_clean,
            name=name,
            include_initial_key_change=bool(ko_clean),
        )
        if prog_node is None:
            prog_node = graph.create_node(
                "text",
                {"value": prog_text, "language": "", "role": "chord_progression"},
                name=f"Chords: {prog_text[:20]}",
                label=f"Chords: {prog_text[:20]}",
            )
        inputs: dict[str, str] = {"progression": prog_node.id}
        if resolved_key_id is not None:
            inputs["key"] = resolved_key_id
        params: dict[str, Any] = {
            "bars": bars_param,
            "octave": int(octave),
            "voicing": str(voicing),
            "velocity": int(velocity),
            "gate": float(gate),
        }
        if ts_clean != "4/4":
            params["time_sig"] = ts_clean
        if ko_clean:
            params["key_override"] = ko_clean
        disp = name or payload["name"]
        return graph.derive(
            "phrase.chords",
            inputs=inputs,
            kind="phrase",
            payload=payload,
            output_key="phrase",
            params=params,
            name=disp,
            label=label or disp,
        )

    def derive_phrase_euclidean(
        self,
        graph: ProvenanceGraph,
        k: int = 5,
        n: int = 8,
        *,
        rotation: int = 0,
        k_node_id: str | None = None,
        n_node_id: str | None = None,
        rot_node_id: str | None = None,
        step_beats: float = 0.25,
        bars: float = 4.0,
        pitch: int = 60,
        velocity: int = 92,
        accent_velocity: int = 116,
        accent_every: int = 4,
        swing: float = 0.0,
        gate: float = 0.8,
        time_sig: str = "4/4",
        name: str = "",
        label: str = "",
    ) -> Node:
        """Derive a live Euclidean rhythm `phrase` (`phrase.euclidean`) wired to editable `k`/`n`/`rot` decimals."""
        if k_node_id is not None:
            k_node = graph.get(k_node_id)
            k_val = int(k_node.as_decimal())
        else:
            k_val = int(k)
            k_node = graph.create_node("decimal", {"value": Decimal(k_val), "unit": "pulses"}, name=f"Euclid k={k_val}", label=f"Euclid k={k_val}")

        if n_node_id is not None:
            n_node = graph.get(n_node_id)
            n_val = int(n_node.as_decimal())
        else:
            n_val = int(n)
            n_node = graph.create_node("decimal", {"value": Decimal(n_val), "unit": "steps"}, name=f"Euclid n={n_val}", label=f"Euclid n={n_val}")

        if rot_node_id is not None:
            rot_node = graph.get(rot_node_id)
            rot_val = int(rot_node.as_decimal())
        else:
            rot_val = int(rotation)
            rot_node = graph.create_node("decimal", {"value": Decimal(rot_val), "unit": "rot"}, name=f"Euclid rot={rot_val}", label=f"Euclid rot={rot_val}")

        ts_clean = canonical_time_sig(time_sig or "4/4")
        payload = generate_euclidean_phrase(
            k_val,
            n_val,
            rotation=rot_val,
            step_beats=float(step_beats),
            bars=float(bars),
            pitch=int(pitch),
            velocity=int(velocity),
            accent_velocity=int(accent_velocity),
            accent_every=int(accent_every),
            swing=float(swing),
            gate=float(gate),
            time_sig=ts_clean,
            name=name,
        )
        params: dict[str, Any] = {
            "step_beats": float(step_beats),
            "bars": float(bars),
            "pitch": int(pitch),
            "velocity": int(velocity),
            "accent_velocity": int(accent_velocity),
            "accent_every": int(accent_every),
            "swing": float(swing),
            "gate": float(gate),
        }
        if ts_clean != "4/4":
            params["time_sig"] = ts_clean
        disp = name or payload["name"]
        return graph.derive(
            "phrase.euclidean",
            inputs={"k": k_node.id, "n": n_node.id, "rot": rot_node.id},
            kind="phrase",
            payload=payload,
            output_key="phrase",
            params=params,
            name=disp,
            label=label or disp,
        )

    @staticmethod
    def _node_disp(node: Node) -> str:
        """Canonical current display name preferring renamed `node.name` over creation-time `payload['name']` (`BUG-037`)."""
        return node.name or node.label or str((node.payload or {}).get("name") or "") or node.id

    @classmethod
    def _named_payload(cls, node: Node, graph: ProvenanceGraph | None = None) -> dict[str, Any]:
        pl = dict(node.payload)
        pl["name"] = cls._node_disp(node)
        if graph is not None and node.kind == "phrase":
            lnid = pl.get("lyrics_node_id")
            if lnid and str(lnid) in graph:
                ln = graph.get(str(lnid))
                if ln.kind == "text":
                    pl["lyrics_text"] = ln.as_text()
        return pl

    def derive_phrase_arpeggiate(
        self,
        graph: ProvenanceGraph,
        phrase_id: str,
        *,
        pattern: str = "up",
        rate_beats: float = 0.25,
        octaves: int = 1,
        gate: float = 0.85,
        seed: int = 42,
        replace_id: str | None = None,
        delete_old: bool = False,
        name: str = "",
        label: str = "",
    ) -> Node:
        """Derive an arpeggiated `phrase` from any chord/polyphonic `phrase` (`phrase.arpeggiate`)."""
        src = graph.get(phrase_id)
        if src.kind != "phrase":
            raise TypeError(f"Expected `phrase` node, got `{src.kind}` ({phrase_id})")
        payload = arpeggiate_phrase(
            self._named_payload(src),
            pattern=str(pattern),
            rate_beats=float(rate_beats),
            octaves=int(octaves),
            gate=float(gate),
            seed=int(seed),
            name=name,
        )
        params = {
            "pattern": str(pattern),
            "rate_beats": float(rate_beats),
            "octaves": int(octaves),
            "gate": float(gate),
            "seed": int(seed),
        }
        disp = name or payload["name"]
        derived = graph.derive(
            "phrase.arpeggiate",
            inputs={"phrase": src.id},
            kind="phrase",
            payload=payload,
            output_key="phrase",
            params=params,
            name=disp,
            label=label or disp,
        )
        if replace_id:
            exclude = (derived.id,) if replace_id == src.id else ()
            graph.replace_node(replace_id, derived.id, delete_old=delete_old, exclude_ids=exclude)
        return graph.get(derived.id)

    def derive_phrase_apply_rhythm(
        self,
        graph: ProvenanceGraph,
        harmony_id: str,
        rhythm_id: str,
        *,
        mode: str = "chord",
        octaves: int = 1,
        gate: float = 0.9,
        seed: int = 42,
        name: str = "",
        label: str = "",
    ) -> Node:
        """Gate/drive a harmony `phrase` using a rhythm `phrase` (`phrase.apply_rhythm`)."""
        h_node = graph.get(harmony_id)
        r_node = graph.get(rhythm_id)
        if h_node.kind != "phrase":
            raise TypeError(f"Expected harmony `phrase` node, got `{h_node.kind}` ({harmony_id})")
        if r_node.kind != "phrase":
            raise TypeError(f"Expected rhythm `phrase` node, got `{r_node.kind}` ({rhythm_id})")
        payload = apply_rhythm_to_phrase(
            self._named_payload(h_node),
            self._named_payload(r_node),
            mode=str(mode),
            octaves=int(octaves),
            gate=float(gate),
            seed=int(seed),
            name=name,
        )
        params = {"mode": str(mode), "octaves": int(octaves), "gate": float(gate), "seed": int(seed)}
        disp = name or payload["name"]
        return graph.derive(
            "phrase.apply_rhythm",
            inputs={"harmony": h_node.id, "rhythm": r_node.id},
            kind="phrase",
            payload=payload,
            output_key="phrase",
            params=params,
            name=disp,
            label=label or disp,
        )

    def derive_phrase_merge(
        self,
        graph: ProvenanceGraph,
        phrase_ids: Sequence[str],
        *,
        bars: float | None = None,
        dedupe: bool = True,
        name: str = "",
        label: str = "",
    ) -> Node:
        """Compose 2+ `phrase` nodes into ONE single polyphonic `phrase` (`phrase.merge`)."""
        ids = tuple(str(pid) for pid in phrase_ids)
        nodes = [graph.get(pid) for pid in ids]
        for n in nodes:
            if n.kind != "phrase":
                raise TypeError(f"`phrase.merge` expects `phrase` nodes, got `{n.kind}` ({n.id})")
        payload = merge_phrases(
            [self._named_payload(n) for n in nodes],
            bars=float(bars) if bars is not None else None,
            dedupe=bool(dedupe),
            name=name,
        )
        params: dict[str, Any] = {"dedupe": bool(dedupe)}
        if bars is not None:
            params["bars"] = float(bars)
        disp = name or payload["name"]
        return graph.derive(
            "phrase.merge",
            inputs={"phrases": ids},
            kind="phrase",
            payload=payload,
            output_key="phrase",
            params=params,
            name=disp,
            label=label or disp,
        )

    def derive_phrase_concat(
        self,
        graph: ProvenanceGraph,
        phrase_ids: Sequence[str],
        *,
        name: str = "",
        label: str = "",
    ) -> Node:
        """Chain 2+ `phrase` nodes sequentially into one longer `phrase` (`phrase.concat`)."""
        ids = tuple(str(pid) for pid in phrase_ids)
        nodes = [graph.get(pid) for pid in ids]
        for n in nodes:
            if n.kind != "phrase":
                raise TypeError(f"`phrase.concat` expects `phrase` nodes, got `{n.kind}` ({n.id})")
        payload = concat_phrases([self._named_payload(n) for n in nodes], name=name)
        disp = name or payload["name"]
        return graph.derive(
            "phrase.concat",
            inputs={"phrases": ids},
            kind="phrase",
            payload=payload,
            output_key="phrase",
            params={},
            name=disp,
            label=label or disp,
        )

    def derive_phrase_harmonize(
        self,
        graph: ProvenanceGraph,
        phrase_id: str,
        *,
        degree: int = 3,
        key_node_id: str | None = None,
        include_source: bool = False,
        velocity_scale: float = 0.88,
        replace_id: str | None = None,
        delete_old: bool = False,
        name: str = "",
        label: str = "",
    ) -> Node:
        """Derive a diatonic harmony `phrase` locked to `#project.key` (`phrase.harmonize`)."""
        src = graph.get(phrase_id)
        if src.kind != "phrase":
            raise TypeError(f"Expected `phrase` node, got `{src.kind}` ({phrase_id})")
        key_str, resolved_key_id = self._resolve_key_only(graph, key_node_id=key_node_id)
        payload = harmonize_phrase(
            self._named_payload(src),
            degree=int(degree),
            key=key_str,
            include_source=bool(include_source),
            velocity_scale=float(velocity_scale),
            name=name,
        )
        inputs: dict[str, str] = {"phrase": src.id}
        if resolved_key_id is not None:
            inputs["key"] = resolved_key_id
        params = {
            "degree": int(degree),
            "include_source": bool(include_source),
            "velocity_scale": float(velocity_scale),
        }
        disp = name or payload["name"]
        derived = graph.derive(
            "phrase.harmonize",
            inputs=inputs,
            kind="phrase",
            payload=payload,
            output_key="phrase",
            params=params,
            name=disp,
            label=label or disp,
        )
        if replace_id:
            exclude = (derived.id,) if replace_id == src.id else ()
            graph.replace_node(replace_id, derived.id, delete_old=delete_old, exclude_ids=exclude)
        return graph.get(derived.id)

    def derive_phrase_split_voices(
        self,
        graph: ProvenanceGraph,
        phrase_id: str,
        *,
        max_voices: int = 6,
        seed: int = 0,
        chord_spread: float = 0.0,
        restarts: int = 1,
    ) -> list[Node]:
        """Derive live provenance-linked voice `phrase` nodes (`phrase.split_voice`) from a polyphonic phrase."""
        src = graph.get(phrase_id)
        if src.kind != "phrase":
            raise TypeError(f"Expected `phrase` node, got `{src.kind}` ({phrase_id})")
        cfg = VoiceSeparationConfig(
            max_voices=int(max_voices),
            seed=int(seed),
            chord_spread=float(chord_spread),
            restarts=max(1, min(8, int(restarts))),
        )
        existing_names = [
            str(n.name or n.payload.get("name") or "").strip()
            for n in graph.nodes(kind="phrase")
        ]
        base_lbl = str(src.name or src.payload.get("name") or src.id).strip() or src.id
        voice_specs = split_phrase_into_voices(
            self._named_payload(src, graph),
            base_name=base_lbl,
            existing_names=existing_names,
            config=cfg,
        )
        if not voice_specs:
            raise ValueError(f"Phrase `{phrase_id}` has no notes to split into voices")
        roles = voice_role_labels(len(voice_specs))
        created: list[Node] = []
        for idx, ((v_name, v_payload), role) in enumerate(zip(voice_specs, roles)):
            params: dict[str, Any] = {
                "voice_index": idx,
                "voice_role": role,
                "max_voices": int(cfg.max_voices),
                "seed": int(cfg.seed),
                "chord_spread": float(cfg.chord_spread),
                "restarts": int(cfg.restarts),
            }
            derived = graph.derive(
                "phrase.split_voice",
                inputs={"phrase": src.id},
                kind="phrase",
                payload=v_payload,
                output_key=f"voice_{idx}",
                params=params,
                name=v_name,
                label=v_name,
            )
            created.append(graph.get(derived.id))
        return created

    def derive_phrase_counterpoint(
        self,
        graph: ProvenanceGraph,
        phrase_id: str,
        *,
        style: str = "contrary",
        register: str = "auto",
        lens: str = "strict",
        key_override: str | None = None,
        seed: int = 0,
        name: str = "",
    ) -> Node:
        """Derive a live provenance-linked counterpoint companion `phrase` (`phrase.counterpoint`, `SPEC-092`)."""
        src = graph.get(phrase_id)
        if src.kind != "phrase":
            raise TypeError(f"Expected `phrase` node, got `{src.kind}` ({phrase_id})")
        st = str(style or "contrary").strip().lower()
        if st not in VALID_CP_STYLES:
            raise ValueError(f"Invalid counterpoint style `{style}`")
        reg = str(register or "auto").strip().lower()
        if reg not in VALID_CP_REGISTERS:
            raise ValueError(f"Invalid register `{register}`")
        ln = str(lens or "strict").strip().lower()
        if ln not in VALID_CP_LENSES:
            raise ValueError(f"Invalid counterpoint lens `{lens}`")

        key_override_s = str(key_override or "").strip()
        if key_override_s:
            key_str = key_override_s
            inputs: dict[str, str] = {"phrase": src.id}
        else:
            key_str, key_id = self._resolve_key_only(graph)
            inputs = {"phrase": src.id, "key": key_id} if key_id else {"phrase": src.id}

        existing_names = {
            str(n.name or n.payload.get("name") or "").strip()
            for n in graph.nodes(kind="phrase")
        }
        base_lbl = str(src.name or src.payload.get("name") or src.id).strip() or src.id
        style_lbl = STYLE_DISPLAY_LABELS.get(st, st.title())
        want_name = str(name or "").strip() or f"{base_lbl} ({style_lbl})"
        final_name = want_name
        if final_name in existing_names:
            idx_n = 2
            while f"{want_name} {idx_n}" in existing_names:
                idx_n += 1
            final_name = f"{want_name} {idx_n}"

        payload = generate_counterpoint_phrase(
            self._named_payload(src, graph),
            style=st,
            register=reg,
            lens=ln,
            key=key_str,
            seed=int(seed),
            name=final_name,
        )
        params: dict[str, Any] = {
            "style": st,
            "register": reg,
            "lens": ln,
            "seed": int(seed),
        }
        if key_override_s:
            params["key_override"] = key_override_s
        derived = graph.derive(
            "phrase.counterpoint",
            inputs=inputs,
            kind="phrase",
            payload=payload,
            output_key="phrase",
            params=params,
            name=final_name,
            label=final_name,
        )
        return graph.get(derived.id)

    def derive_phrase_humanize(
        self,
        graph: ProvenanceGraph,
        phrase_id: str,
        *,
        timing_beats: float = 0.02,
        vel_jitter: int = 10,
        seed: int = 42,
        replace_id: str | None = None,
        delete_old: bool = False,
        name: str = "",
        label: str = "",
    ) -> Node:
        """Derive a humanized `phrase` with seeded micro-timing & velocity variation (`phrase.humanize`)."""
        src = graph.get(phrase_id)
        if src.kind != "phrase":
            raise TypeError(f"Expected `phrase` node, got `{src.kind}` ({phrase_id})")
        payload = humanize_phrase(
            self._named_payload(src),
            timing_beats=float(timing_beats),
            vel_jitter=int(vel_jitter),
            seed=int(seed),
            name=name,
        )
        params = {"timing_beats": float(timing_beats), "vel_jitter": int(vel_jitter), "seed": int(seed)}
        disp = name or payload["name"]
        derived = graph.derive(
            "phrase.humanize",
            inputs={"phrase": src.id},
            kind="phrase",
            payload=payload,
            output_key="phrase",
            params=params,
            name=disp,
            label=label or disp,
        )
        if replace_id:
            exclude = (derived.id,) if replace_id == src.id else ()
            graph.replace_node(replace_id, derived.id, delete_old=delete_old, exclude_ids=exclude)
        return graph.get(derived.id)

    def derive_phrase_repeat(
        self,
        graph: ProvenanceGraph,
        phrase_id: str,
        *,
        times: int = 2,
        replace_id: str | None = None,
        delete_old: bool = False,
        name: str = "",
        label: str = "",
    ) -> Node:
        """Derive a repeated `phrase` (`phrase.repeat`)."""
        src = graph.get(phrase_id)
        if src.kind != "phrase":
            raise TypeError(f"Expected `phrase` node, got `{src.kind}` ({phrase_id})")
        payload = repeat_phrase(self._named_payload(src), times=int(times), name=name)
        disp = name or payload["name"]
        derived = graph.derive(
            "phrase.repeat",
            inputs={"phrase": src.id},
            kind="phrase",
            payload=payload,
            output_key="phrase",
            params={"times": int(times)},
            name=disp,
            label=label or disp,
        )
        if replace_id:
            exclude = (derived.id,) if replace_id == src.id else ()
            graph.replace_node(replace_id, derived.id, delete_old=delete_old, exclude_ids=exclude)
        return graph.get(derived.id)

    def derive_phrase_slice(
        self,
        graph: ProvenanceGraph,
        phrase_id: str,
        *,
        start_bar: float = 0.0,
        end_bar: float | None = None,
        replace_id: str | None = None,
        delete_old: bool = False,
        name: str = "",
        label: str = "",
    ) -> Node:
        """Derive a bar-sliced `phrase` (`phrase.slice`, `SPEC-034`)."""
        src = graph.get(phrase_id)
        if src.kind != "phrase":
            raise TypeError(f"Expected `phrase` node, got `{src.kind}` ({phrase_id})")
        src_bars = max(0.25, float(Decimal(str(src.payload.get("length_bars", 4)))))
        sb = float(start_bar)
        eb = float(min(src_bars, max(sb + 0.5, src_bars * 0.5)) if end_bar is None else end_bar)
        payload = slice_phrase(self._named_payload(src), start_bar=sb, end_bar=eb, name=name)
        params: dict[str, Any] = {"start_bar": round(sb, 4), "end_bar": round(eb, 4)}
        disp = name or payload["name"]
        derived = graph.derive(
            "phrase.slice",
            inputs={"phrase": src.id},
            kind="phrase",
            payload=payload,
            output_key="phrase",
            params=params,
            name=disp,
            label=label or disp,
        )
        if replace_id:
            exclude = (derived.id,) if replace_id == src.id else ()
            graph.replace_node(replace_id, derived.id, delete_old=delete_old, exclude_ids=exclude)
        return graph.get(derived.id)

    def derive_phrase_invert(
        self,
        graph: ProvenanceGraph,
        phrase_id: str,
        *,
        axis_pitch: int | None = None,
        key_node_id: str | None = None,
        diatonic: bool = True,
        replace_id: str | None = None,
        delete_old: bool = False,
        name: str = "",
        label: str = "",
    ) -> Node:
        """Derive a melodically inverted `phrase` (`phrase.invert`, `SPEC-034`)."""
        src = graph.get(phrase_id)
        if src.kind != "phrase":
            raise TypeError(f"Expected `phrase` node, got `{src.kind}` ({phrase_id})")
        key_str, resolved_key_id = self._resolve_key_only(graph, key_node_id=key_node_id)
        payload = invert_phrase(
            self._named_payload(src),
            axis_pitch=axis_pitch,
            key=key_str,
            diatonic=bool(diatonic),
            name=name,
        )
        inputs: dict[str, str] = {"phrase": src.id}
        if resolved_key_id is not None:
            inputs["key"] = resolved_key_id
        params: dict[str, Any] = {"diatonic": bool(diatonic)}
        if axis_pitch is not None:
            params["axis_pitch"] = int(axis_pitch)
        disp = name or payload["name"]
        derived = graph.derive(
            "phrase.invert",
            inputs=inputs,
            kind="phrase",
            payload=payload,
            output_key="phrase",
            params=params,
            name=disp,
            label=label or disp,
        )
        if replace_id:
            exclude = (derived.id,) if replace_id == src.id else ()
            graph.replace_node(replace_id, derived.id, delete_old=delete_old, exclude_ids=exclude)
        return graph.get(derived.id)

    def derive_phrase_retrograde(
        self,
        graph: ProvenanceGraph,
        phrase_id: str,
        *,
        replace_id: str | None = None,
        delete_old: bool = False,
        name: str = "",
        label: str = "",
    ) -> Node:
        """Derive a time-reversed retrograde `phrase` (`phrase.retrograde`, `SPEC-034`)."""
        src = graph.get(phrase_id)
        if src.kind != "phrase":
            raise TypeError(f"Expected `phrase` node, got `{src.kind}` ({phrase_id})")
        payload = retrograde_phrase(self._named_payload(src), name=name)
        disp = name or payload["name"]
        derived = graph.derive(
            "phrase.retrograde",
            inputs={"phrase": src.id},
            kind="phrase",
            payload=payload,
            output_key="phrase",
            params={},
            name=disp,
            label=label or disp,
        )
        if replace_id:
            exclude = (derived.id,) if replace_id == src.id else ()
            graph.replace_node(replace_id, derived.id, delete_old=delete_old, exclude_ids=exclude)
        return graph.get(derived.id)

    def derive_phrase_scale_time(
        self,
        graph: ProvenanceGraph,
        phrase_id: str,
        *,
        factor: float = 0.5,
        replace_id: str | None = None,
        delete_old: bool = False,
        name: str = "",
        label: str = "",
    ) -> Node:
        """Derive a time-scaled (augmented/diminished) `phrase` (`phrase.scale_time`, `SPEC-034`)."""
        src = graph.get(phrase_id)
        if src.kind != "phrase":
            raise TypeError(f"Expected `phrase` node, got `{src.kind}` ({phrase_id})")
        payload = scale_time_phrase(self._named_payload(src), factor=float(factor), name=name)
        disp = name or payload["name"]
        derived = graph.derive(
            "phrase.scale_time",
            inputs={"phrase": src.id},
            kind="phrase",
            payload=payload,
            output_key="phrase",
            params={"factor": round(float(factor), 4)},
            name=disp,
            label=label or disp,
        )
        if replace_id:
            exclude = (derived.id,) if replace_id == src.id else ()
            graph.replace_node(replace_id, derived.id, delete_old=delete_old, exclude_ids=exclude)
        return graph.get(derived.id)

    def derive_phrase_voicing(
        self,
        graph: ProvenanceGraph,
        phrase_id: str,
        *,
        shape: str = "open",
        octaves: Sequence[int] | str = (0,),
        bass_oct: int = 0,
        top_oct: int = 0,
        replace_id: str | None = None,
        delete_old: bool = False,
        name: str = "",
        label: str = "",
    ) -> Node:
        """Derive a voicing/octave-shaped `phrase` via `voicing_shape_phrase` (`SPEC-036`)."""
        src = graph.get(phrase_id)
        if src.kind != "phrase":
            raise TypeError(f"Expected `phrase` node, got `{src.kind}` ({phrase_id})")
        payload = voicing_shape_phrase(
            self._named_payload(src),
            shape=shape,
            octaves=octaves,
            bass_oct=int(bass_oct),
            top_oct=int(top_oct),
            name=name,
        )
        derived = graph.derive(
            "phrase.voicing",
            inputs={"phrase": src.id},
            kind="phrase",
            payload=payload,
            output_key="phrase",
            params={
                "shape": str(shape or "keep").strip().lower(),
                "octaves": list(octaves) if isinstance(octaves, (list, tuple)) else str(octaves),
                "bass_oct": int(bass_oct),
                "top_oct": int(top_oct),
            },
            name=name,
            label=label or payload["name"],
        )
        if replace_id:
            exclude = (derived.id,) if replace_id == src.id else ()
            graph.replace_node(replace_id, derived.id, delete_old=delete_old, exclude_ids=exclude)
        return graph.get(derived.id)

    def derive_phrase_arrange(
        self,
        graph: ProvenanceGraph,
        blocks: Sequence[Mapping[str, Any]] = (),
        *,
        key_node_id: str | None = None,
        length_bars: float = 8.0,
        time_sig: str = "4/4",
        name: str = "",
        label: str = "",
    ) -> Node:
        """Derive a focused Piano-Roll Motif Board (`phrase.arrange`, `SPEC-035` + `SPEC-036`)."""
        key_str, resolved_key_id = self._resolve_key_only(graph, key_node_id=key_node_id)
        norm_blocks: list[dict[str, Any]] = []
        used_ids: set[str] = set()
        src_ids_ordered: list[str] = []
        sources_by_id: dict[str, dict[str, Any]] = {}
        for idx, raw in enumerate(blocks):
            bid = str(raw.get("block_id") or f"b{idx + 1}").strip() or f"b{idx + 1}"
            n_try = idx + 1
            while bid in used_ids:
                n_try += 1
                bid = f"b{n_try}"
            used_ids.add(bid)
            blk = normalize_arrange_block({**dict(raw), "block_id": bid}, fallback_id=bid)
            pid = blk["phrase_id"]
            pnode = graph.get(pid)
            if pnode.kind != "phrase":
                raise TypeError(f"`phrase.arrange` block expects `phrase` node, got `{pnode.kind}` ({pid})")
            if pid not in sources_by_id:
                sources_by_id[pid] = self._named_payload(pnode)
                src_ids_ordered.append(pid)
            for fx_m in blk.get("fx") or ():
                if fx_m.get("kind") in ("rhythm", "follow_chords", "punch"):
                    rpid = str((fx_m.get("params") or {}).get("phrase_id") or "").strip()
                    if rpid and rpid in graph and rpid not in sources_by_id:
                        rpnode = graph.get(rpid)
                        if rpnode.kind == "phrase":
                            sources_by_id[rpid] = self._named_payload(rpnode)
                            src_ids_ordered.append(rpid)
            norm_blocks.append(blk)

        disp = name or f"Motif Board {len(graph.nodes(kind='phrase')) + 1}"
        payload = arrange_phrases(
            sources_by_id,
            norm_blocks,
            key=key_str,
            length_bars=float(length_bars),
            time_sig=str(time_sig or "4/4"),
            name=disp,
        )
        inputs: dict[str, Any] = {}
        if src_ids_ordered:
            inputs["phrases"] = tuple(src_ids_ordered)
        if resolved_key_id is not None:
            inputs["key"] = resolved_key_id
        params = {
            "blocks": norm_blocks,
            "length_bars": round(float(length_bars), 4),
            "time_sig": str(time_sig or "4/4"),
        }
        return graph.derive(
            "phrase.arrange",
            inputs=inputs,
            kind="phrase",
            payload=payload,
            output_key="phrase",
            params=params,
            name=disp,
            label=label or disp,
        )

    @staticmethod
    def _apply_attached_lyrics(
        graph: ProvenanceGraph,
        inputs: Mapping[str, tuple[str, ...]],
        payload: dict[str, Any],
    ) -> dict[str, Any]:
        """Apply optional `origin.inputs['lyrics']` (`text` node) override onto any derived `phrase.*` payload (`SPEC-039`)."""
        lyr_ids = inputs.get("lyrics")
        if lyr_ids:
            lnid = str(lyr_ids[0]).strip()
            if lnid:
                lnode = graph.get(lnid)
                if lnode.kind != "text":
                    raise TypeError(f"`lyrics` input must be a `text` node, got `{lnode.kind}` ({lnid})")
                out = dict(payload)
                out["lyrics_node_id"] = lnid
                out["lyrics_text"] = lnode.as_text()
                lang = str(lnode.payload.get("language") or "").strip()
                if lang:
                    out["language"] = lang
                return out
        return payload

    def _eval_procedural_phrase_payload(
        self,
        graph: ProvenanceGraph,
        command: str,
        inputs: Mapping[str, tuple[str, ...]],
        params: Mapping[str, Any],
        *,
        custom_name: str = "",
        output_key: str = "phrase",
    ) -> dict[str, Any]:
        """Evaluate any `phrase.*` procedural derivation payload from `(command, inputs, params)`."""
        payload: dict[str, Any]
        if command == "phrase.transpose":
            src = graph.get(inputs["phrase"][0])
            payload = self._compute_phrase_transpose_payload(src, int(params.get("semitones", 0)))
        elif command == "phrase.rekey":
            src = graph.get(inputs["phrase"][0])
            fk = self._canonical_rekey_str(str(params.get("from_key") or "C major"))
            tk = self._canonical_rekey_str(str(params.get("to_key") or "C major"))
            base_name = src.name or src.payload.get("name") or src.id
            payload = rekey_phrase_payload(
                src.payload,
                fk,
                tk,
                octave_shift=int(params.get("octave_shift", 0) or 0),
                accidental_mode=str(params.get("accidental_mode") or "preserve"),
                name=custom_name or f"{base_name} (→ {tk})",
            )
        elif command == "phrase.chords":
            prog_node = graph.get(inputs["progression"][0])
            ko_clean = str(params.get("key_override") or "").strip()
            if ko_clean:
                key_str = ko_clean
            else:
                key_id = inputs["key"][0] if "key" in inputs else None
                key_str, _ = self._resolve_key_only(graph, key_node_id=key_id)
            raw_bars = params.get("bars", "auto")
            bars_eval: float | str = (
                "auto"
                if raw_bars is None or (isinstance(raw_bars, str) and raw_bars.strip().lower() in ("", "auto", "none"))
                else float(raw_bars)
            )
            payload = generate_chord_phrase(
                prog_node.as_text(),
                key=key_str,
                bars=bars_eval,
                octave=int(params.get("octave", 3)),
                voicing=str(params.get("voicing", "close")),
                velocity=int(params.get("velocity", 84)),
                gate=float(params.get("gate", 0.95)),
                time_sig=str(params.get("time_sig") or "4/4"),
                name=custom_name,
                include_initial_key_change=bool(ko_clean),
            )
        elif command == "phrase.euclidean":
            k_val = int(graph.get(inputs["k"][0]).as_decimal()) if "k" in inputs else int(params.get("k", 5))
            n_val = int(graph.get(inputs["n"][0]).as_decimal()) if "n" in inputs else int(params.get("n", 8))
            rot_val = int(graph.get(inputs["rot"][0]).as_decimal()) if "rot" in inputs else int(params.get("rot", 0))
            payload = generate_euclidean_phrase(
                k_val,
                n_val,
                rotation=rot_val,
                step_beats=float(params.get("step_beats", 0.25)),
                bars=float(params.get("bars", 4.0)),
                pitch=int(params.get("pitch", 60)),
                velocity=int(params.get("velocity", 92)),
                accent_velocity=int(params.get("accent_velocity", 116)),
                accent_every=int(params.get("accent_every", 4)),
                swing=float(params.get("swing", 0.0)),
                gate=float(params.get("gate", 0.8)),
                time_sig=str(params.get("time_sig") or "4/4"),
                name=custom_name,
            )
        elif command == "phrase.arpeggiate":
            src = graph.get(inputs["phrase"][0])
            payload = arpeggiate_phrase(
                self._named_payload(src, graph),
                pattern=str(params.get("pattern", "up")),
                rate_beats=float(params.get("rate_beats", 0.25)),
                octaves=int(params.get("octaves", 1)),
                gate=float(params.get("gate", 0.85)),
                seed=int(params.get("seed", 42)),
                name=custom_name,
            )
        elif command == "phrase.apply_rhythm":
            h_node = graph.get(inputs["harmony"][0])
            r_node = graph.get(inputs["rhythm"][0])
            payload = apply_rhythm_to_phrase(
                self._named_payload(h_node, graph),
                self._named_payload(r_node, graph),
                mode=str(params.get("mode", "chord")),
                octaves=int(params.get("octaves", 1)),
                gate=float(params.get("gate", 0.9)),
                seed=int(params.get("seed", 42)),
                name=custom_name,
            )
        elif command == "phrase.merge":
            srcs = [self._named_payload(graph.get(pid), graph) for pid in inputs.get("phrases", ())]
            bars_p = params.get("bars")
            payload = merge_phrases(
                srcs,
                bars=float(bars_p) if bars_p is not None else None,
                dedupe=bool(params.get("dedupe", True)),
                name=custom_name,
            )
        elif command == "phrase.concat":
            srcs = [self._named_payload(graph.get(pid), graph) for pid in inputs.get("phrases", ())]
            payload = concat_phrases(srcs, name=custom_name)
        elif command == "phrase.harmonize":
            src = graph.get(inputs["phrase"][0])
            key_id = inputs["key"][0] if "key" in inputs else None
            key_str, _ = self._resolve_key_only(graph, key_node_id=key_id)
            payload = harmonize_phrase(
                self._named_payload(src, graph),
                degree=int(params.get("degree", 3)),
                key=key_str,
                include_source=bool(params.get("include_source", False)),
                velocity_scale=float(params.get("velocity_scale", 0.88)),
                name=custom_name,
            )
        elif command == "phrase.split":
            src = graph.get(inputs["phrase"][0])
            cut_b = float(params.get("cut_beat", 4.0))
            left_p, right_p = split_phrase_payload(self._named_payload(src, graph), cut_b)
            payload = left_p if output_key == "left" else right_p
            if custom_name:
                payload["name"] = custom_name
        elif command == "phrase.split_voice":
            src = graph.get(inputs["phrase"][0])
            cfg = VoiceSeparationConfig(
                max_voices=int(params.get("max_voices", 6)),
                seed=int(params.get("seed", 0)),
                chord_spread=float(params.get("chord_spread", 0.0)),
                restarts=max(1, min(8, int(params.get("restarts", 1)))),
            )
            payload = extract_single_voice_phrase(
                self._named_payload(src, graph),
                voice_index=int(params.get("voice_index", 0)),
                base_name=str(src.name or src.payload.get("name") or src.id),
                voice_role=str(params.get("voice_role", "")),
                config=cfg,
                name=custom_name,
            )
        elif command == "phrase.counterpoint":
            src = graph.get(inputs["phrase"][0])
            key_ov = str(params.get("key_override") or "").strip()
            if key_ov:
                key_str = key_ov
            else:
                key_id = inputs["key"][0] if "key" in inputs else None
                key_str, _ = self._resolve_key_only(graph, key_node_id=key_id)
            payload = generate_counterpoint_phrase(
                self._named_payload(src, graph),
                style=str(params.get("style", "contrary")),
                register=str(params.get("register", "auto")),
                lens=str(params.get("lens", "strict")),
                key=key_str,
                seed=int(params.get("seed", 0)),
                name=custom_name,
            )
        elif command == "phrase.humanize":
            src = graph.get(inputs["phrase"][0])
            payload = humanize_phrase(
                self._named_payload(src, graph),
                timing_beats=float(params.get("timing_beats", 0.02)),
                vel_jitter=int(params.get("vel_jitter", 10)),
                seed=int(params.get("seed", 42)),
                name=custom_name,
            )
        elif command == "phrase.repeat":
            src = graph.get(inputs["phrase"][0])
            payload = repeat_phrase(self._named_payload(src, graph), times=int(params.get("times", 2)), name=custom_name)
        elif command == "phrase.slice":
            src = graph.get(inputs["phrase"][0])
            eb = params.get("end_bar")
            payload = slice_phrase(
                self._named_payload(src, graph),
                start_bar=float(params.get("start_bar", 0.0)),
                end_bar=float(eb) if eb is not None else None,
                name=custom_name,
            )
        elif command == "phrase.invert":
            src = graph.get(inputs["phrase"][0])
            key_id = inputs["key"][0] if "key" in inputs else None
            key_str, _ = self._resolve_key_only(graph, key_node_id=key_id)
            ap = params.get("axis_pitch")
            payload = invert_phrase(
                self._named_payload(src, graph),
                axis_pitch=int(ap) if ap is not None else None,
                key=key_str,
                diatonic=bool(params.get("diatonic", True)),
                name=custom_name,
            )
        elif command == "phrase.retrograde":
            src = graph.get(inputs["phrase"][0])
            payload = retrograde_phrase(self._named_payload(src, graph), name=custom_name)
        elif command == "phrase.scale_time":
            src = graph.get(inputs["phrase"][0])
            payload = scale_time_phrase(
                self._named_payload(src, graph),
                factor=float(params.get("factor", 0.5)),
                name=custom_name,
            )
        elif command == "phrase.voicing":
            src = graph.get(inputs["phrase"][0])
            payload = voicing_shape_phrase(
                self._named_payload(src, graph),
                shape=str(params.get("shape", "keep")),
                octaves=params.get("octaves", [0]),
                bass_oct=int(params.get("bass_oct", 0) or 0),
                top_oct=int(params.get("top_oct", 0) or 0),
                name=custom_name,
            )
        elif command == "phrase.arrange":
            key_id = inputs["key"][0] if "key" in inputs else None
            key_str, _ = self._resolve_key_only(graph, key_node_id=key_id)
            blocks = list(params.get("blocks") or ())
            sources_by_id: dict[str, dict[str, Any]] = {}
            for raw in blocks:
                pid = str(raw.get("phrase_id") or "")
                if pid and pid in graph and pid not in sources_by_id:
                    sources_by_id[pid] = self._named_payload(graph.get(pid), graph)
                for fx_m in raw.get("fx") or ():
                    if isinstance(fx_m, Mapping) and fx_m.get("kind") in ("rhythm", "follow_chords", "punch"):
                        rpid = str((fx_m.get("params") or {}).get("phrase_id") or "").strip()
                        if rpid and rpid in graph and rpid not in sources_by_id:
                            sources_by_id[rpid] = self._named_payload(graph.get(rpid), graph)
            lb = params.get("length_bars")
            payload = arrange_phrases(
                sources_by_id,
                blocks,
                key=key_str,
                length_bars=float(lb) if lb is not None else 8.0,
                time_sig=str(params.get("time_sig") or "4/4"),
                name=custom_name or "Motif Board",
            )
        else:
            raise ValueError(f"Unsupported procedural phrase command `{command}`")
        vel_mult = params.get("vel_mult")
        if vel_mult is not None:
            vm = max(0.05, min(4.0, float(vel_mult)))
            if abs(vm - 1.0) > 1e-4:
                for nt in payload.get("notes") or ():
                    if isinstance(nt, dict):
                        nt["velocity"] = max(1, min(127, int(round(int(nt.get("velocity", 90)) * vm))))
        return self._apply_attached_lyrics(graph, inputs, payload)

    def update_procedural_phrase(
        self,
        graph: ProvenanceGraph,
        node_id: str,
        *,
        params: Mapping[str, Any] | None = None,
        inputs: Mapping[str, str | Sequence[str]] | None = None,
    ) -> tuple[Node, tuple[str, ...]]:
        """Edit a derived `phrase.*` node's params/inputs in place and cascade fast CPU downstream phrases (`SPEC-034`)."""
        node = graph.get(node_id)
        if node.kind != "phrase" or not isinstance(node.origin, Derivation) or not node.origin.command.startswith("phrase."):
            raise ValueError(f"Node `{node_id}` is not a derived `phrase.*` node")
        orig = node.origin
        eff_params = dict(orig.params)
        if params:
            for k, v in params.items():
                if v is None:
                    eff_params.pop(k, None)
                else:
                    eff_params[k] = v
        eff_inputs: dict[str, tuple[str, ...]] = {k: tuple(v) for k, v in orig.inputs.items()}
        inputs_changed = inputs is not None
        if inputs:
            for k, v in inputs.items():
                if v is None:
                    eff_inputs.pop(k, None)
                elif isinstance(v, str):
                    if v.strip():
                        eff_inputs[k] = (v.strip(),)
                    else:
                        eff_inputs.pop(k, None)
                else:
                    seq = tuple(str(x).strip() for x in v if str(x).strip())
                    if seq:
                        eff_inputs[k] = seq
                    else:
                        eff_inputs.pop(k, None)

        pre_snap = (dict(graph._nodes), dict(graph._tags), graph._counter)
        undo_before = len(graph._undo_stack)
        redo_before = list(graph._redo_stack)
        try:
            if orig.command == "phrase.chords":
                if params and "key_override" in params:
                    ko_val = str(eff_params.get("key_override") or "").strip()
                    if ko_val:
                        eff_params["key_override"] = ko_val
                        if "key" in eff_inputs:
                            eff_inputs.pop("key", None)
                            inputs_changed = True
                    else:
                        eff_params.pop("key_override", None)
                        if "key" not in eff_inputs:
                            _, rk_id = self._resolve_key_only(graph)
                            if rk_id is not None:
                                eff_inputs["key"] = (rk_id,)
                                inputs_changed = True
                if "progression" in eff_params:
                    prog_txt = str(eff_params.pop("progression") or "").strip()
                    if prog_txt:
                        cur_prog_id = eff_inputs.get("progression", ("",))[0]
                        if cur_prog_id and cur_prog_id in graph and graph.get(cur_prog_id).is_editable:
                            ds_prog = graph.downstream(cur_prog_id, recursive=False)
                            if set(ds_prog) <= {node_id}:
                                graph.update_node(
                                    cur_prog_id,
                                    {"value": prog_txt, "language": "", "role": "chords"},
                                    name=f"Chords: {prog_txt[:20]}",
                                    label=f"Chords ({prog_txt[:28]})",
                                )
                            else:
                                new_p = graph.create_node(
                                    "text",
                                    {"value": prog_txt, "language": "", "role": "chords"},
                                    name=f"Chords: {prog_txt[:20]}",
                                    label=f"Chords ({prog_txt[:28]})",
                                    _record_undo=False,
                                )
                                eff_inputs["progression"] = (new_p.id,)
                                inputs_changed = True
                        else:
                            new_p = graph.create_node(
                                "text",
                                {"value": prog_txt, "language": "", "role": "chords"},
                                name=f"Chords: {prog_txt[:20]}",
                                label=f"Chords ({prog_txt[:28]})",
                                _record_undo=False,
                            )
                            eff_inputs["progression"] = (new_p.id,)
                            inputs_changed = True
            if orig.command == "phrase.euclidean":
                for ek, u_lbl in (("k", "hits"), ("n", "steps"), ("rot", "rot")):
                    if ek in eff_params:
                        ev = int(eff_params.pop(ek))
                        cur_eid = eff_inputs.get(ek, ("",))[0]
                        if cur_eid and cur_eid in graph and graph.get(cur_eid).is_editable and set(graph.downstream(cur_eid, recursive=False)) <= {node_id}:
                            graph.update_node(
                                cur_eid,
                                {"value": Decimal(str(ev)), "unit": u_lbl},
                                label=f"{ek}={ev}",
                            )
                        else:
                            new_en = graph.create_node(
                                "decimal",
                                {"value": Decimal(str(ev)), "unit": u_lbl},
                                name="",
                                label=f"{ek}={ev}",
                                _record_undo=False,
                            )
                            eff_inputs[ek] = (new_en.id,)
                            inputs_changed = True
            if orig.command == "phrase.arrange" and params and "blocks" in params:
                # Automatically keep `inputs["phrases"]` synced to all block & rhythm-FX source phrases (enforces cycle safety!)
                uniq_pids: list[str] = []
                for raw_b in eff_params.get("blocks") or ():
                    pid = str(raw_b.get("phrase_id") or "").strip()
                    if pid and pid not in uniq_pids:
                        uniq_pids.append(pid)
                    for fx_m in raw_b.get("fx") or ():
                        if isinstance(fx_m, Mapping) and fx_m.get("kind") in ("rhythm", "follow_chords", "punch"):
                            rpid = str((fx_m.get("params") or {}).get("phrase_id") or "").strip()
                            if rpid and rpid not in uniq_pids:
                                uniq_pids.append(rpid)
                if uniq_pids:
                    eff_inputs["phrases"] = tuple(uniq_pids)
                else:
                    eff_inputs.pop("phrases", None)
                inputs_changed = True

            new_payload = self._eval_procedural_phrase_payload(
                graph,
                orig.command,
                eff_inputs,
                eff_params,
                custom_name=str(node.name or node.payload.get("name", "")),
                output_key=orig.output_key,
            )
            new_lbl = None if orig.command == "phrase.arrange" else (str(new_payload.get("name") or "") or None)
            updated = graph.update_derivation_in_place(
                node_id,
                new_payload,
                new_params=eff_params,
                new_inputs=eff_inputs if inputs_changed else None,
                new_label=new_lbl,
                record_undo=False,
            )
            cascaded = self.cascade_stale_procedural_phrases(graph, node_id)
            del graph._undo_stack[undo_before:]
            graph._undo_stack.append(pre_snap)
            graph._redo_stack.clear()
            graph._invalidate_caches()
        except Exception:
            graph._nodes = dict(pre_snap[0])
            graph._tags = dict(pre_snap[1])
            graph._counter = pre_snap[2]
            del graph._undo_stack[undo_before:]
            graph._redo_stack = redo_before
            graph._invalidate_caches()
            raise
        return graph.get(updated.id), cascaded

    def cascade_stale_procedural_phrases(
        self,
        graph: ProvenanceGraph,
        root_id: str,
    ) -> tuple[str, ...]:
        """Instant (< 2 ms) CPU recompute for stale downstream `phrase.*` nodes after an upstream edit (`SPEC-034`/`SPEC-039`)."""
        cascaded: list[str] = []
        ds_phrases = [
            did
            for did in graph.downstream(root_id, recursive=True)
            if did in graph
            and graph.is_stale(did)
            and graph.get(did).kind == "phrase"
            and isinstance(graph.get(did).origin, Derivation)
            and graph.get(did).origin.command.startswith("phrase.")
        ]
        for did in graph.topological_order(ds_phrases):
            dn = graph.get(did)
            if not isinstance(dn.origin, Derivation):
                continue
            try:
                dp = self._eval_procedural_phrase_payload(
                    graph,
                    dn.origin.command,
                    dn.origin.inputs,
                    dn.origin.params,
                    custom_name=str(dn.name or dn.payload.get("name", "")),
                    output_key=dn.origin.output_key,
                )
            except ValueError:
                if dn.origin.command == "phrase.split":
                    # Leave out-of-range downstream split honestly STALE instead of blocking parent resize
                    continue
                raise
            graph.recompute_stale(did, dp, record_undo=False)
            cascaded.append(did)
        return tuple(cascaded)
