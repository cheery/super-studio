"""Tests for `WRK-104` / `SPEC-094`: Take Editing Provenance-DAG Enforcement & Live Derived Take Operations."""
from __future__ import annotations

from decimal import Decimal
from pathlib import Path

import numpy as np
import pytest

from core.graph import Derivation, ThawOrigin
from engine.audio_io import read_audio_file
from engine.protocol import GuideSynthEngine
from ui.gesso_app import GessoStudioApp, _import_gesso


def _make_studio(tmp_path: Path, name: str = "wrk104_proj") -> GessoStudioApp:
    return GessoStudioApp(
        tmp_path / name,
        engines={"guide_synth": GuideSynthEngine()},
        enable_audio=False,
        start_audio_device=False,
        auto_sync_external=False,
    )


def test_wrk104_pos01_live_derived_take_chain_staleness_and_topological_recompute(tmp_path: Path) -> None:
    """SPEC-094 POS-01: `Phrase + Voice -> Render -> take.trim -> take.reverse` stays live in the DAG and recomputes topologically."""
    with _make_studio(tmp_path, "pos01") as studio:
        g = studio.controller.graph
        p0 = g.nodes(kind="phrase")[0]
        v0 = g.nodes(kind="voice")[0]
        r0 = studio.controller.command_render({"phrase_id": p0.id, "voice_id": v0.id})
        raw_id = r0["node"]["id"]
        assert g.get(raw_id).is_derived and not g.get(raw_id).is_editable

        # 1. Trim rendered take -> creates live DAG Derivation("take.trim", inputs={"take": (raw_id,)})
        res_trim = studio.run_command(f"take.trim {raw_id} start=0.0 end=0.8 fade_ms=5")
        assert res_trim.ok, res_trim.error
        trim_id = res_trim.data["node"]["id"]
        trim_node = g.get(trim_id)
        assert isinstance(trim_node.origin, Derivation)
        assert trim_node.origin.command == "take.trim"
        assert trim_node.origin.inputs == {"take": (raw_id,)}
        assert not trim_node.is_editable

        # 2. Reverse trimmed take -> chained live DAG Derivation("take.reverse", inputs={"take": (trim_id,)})
        res_rev = studio.run_command(f"take.reverse {trim_id} fade_ms=5")
        assert res_rev.ok, res_rev.error
        rev_id = res_rev.data["node"]["id"]
        rev_node = g.get(rev_id)
        assert isinstance(rev_node.origin, Derivation)
        assert rev_node.origin.command == "take.reverse"
        assert rev_node.origin.inputs == {"take": (trim_id,)}
        rev_sha_before = rev_node.payload["audio_sha256"]

        # Full recursive upstream reaches Phrase and Voice!
        up_all = g.upstream(rev_id, recursive=True, include_structural=True)
        assert {trim_id, raw_id, p0.id, v0.id}.issubset(up_all)

        # 3. Mutate upstream Phrase -> ALL 3 derived takes become STALE!
        pp = p0.payload_copy()
        for nt in pp["notes"]:
            nt["pitch"] = int(nt["pitch"]) + 5
        g.update_node(p0.id, pp)
        assert g.is_stale(raw_id)
        assert g.is_stale(trim_id)
        assert g.is_stale(rev_id)

        # 4. Recompute the leaf `rev_id` -> refreshes raw -> trim -> rev in topological order!
        rep = studio.controller.runner.recompute_node(g, rev_id)
        assert rep.refreshed_ids == (raw_id, trim_id, rev_id)
        assert not g.is_stale(raw_id)
        assert not g.is_stale(trim_id)
        assert not g.is_stale(rev_id)
        assert g.get(rev_id).payload["audio_sha256"] != rev_sha_before
        assert float(g.get(rev_id).payload["duration_sec"]) == pytest.approx(0.8, abs=0.02)


def test_wrk104_pos02_split_atomic_live_siblings_and_recompute(tmp_path: Path) -> None:
    """SPEC-094 POS-02: `take.split` creates two live derived siblings sharing `invocation_hash`, 1-step Undo, and recomputes on upstream change."""
    with _make_studio(tmp_path, "pos02") as studio:
        g = studio.controller.graph
        sr = 48000
        t = np.linspace(0.0, 2.0, sr * 2, endpoint=False, dtype=np.float32)
        pcm1 = np.stack([0.4 * np.sin(2 * np.pi * 220 * t), 0.4 * np.sin(2 * np.pi * 220 * t)], axis=1).astype(np.float32)
        sha1, _ = studio.controller.blob_store.put_audio(pcm1, sr)
        src = g.create_node("realization", {"audio_sha256": sha1, "sample_rate": sr, "duration_sec": Decimal("2.0")}, name="Raw Mic")

        cnt0 = len(g.nodes(kind="realization"))
        res = studio.run_command(f"take.split {src.id} at=1.0 fade_ms=5")
        assert res.ok, res.error
        lid = res.data["left_node"]["id"]
        rid = res.data["right_node"]["id"]
        ln, rn = g.get(lid), g.get(rid)
        assert isinstance(ln.origin, Derivation) and ln.origin.command == "take.split" and ln.origin.output_key == "left"
        assert isinstance(rn.origin, Derivation) and rn.origin.command == "take.split" and rn.origin.output_key == "right"
        assert ln.origin.invocation_hash == rn.origin.invocation_hash
        sib_ids = {n.id for n in g.sibling_outputs(lid)}
        assert sib_ids == {lid, rid}

        # Normalize source in place -> both split siblings turn STALE and recompute cleanly!
        assert studio.run_command(f"take.normalize {src.id} peak_db=-1.0").ok
        assert g.is_stale(lid) and g.is_stale(rid)
        studio.controller.runner.recompute_node(g, lid)
        studio.controller.runner.recompute_node(g, rid)
        assert not g.is_stale(lid) and not g.is_stale(rid)
        lpcm, _ = read_audio_file(studio.controller.blob_store.path_for(g.get(lid).payload["audio_sha256"]))
        assert float(np.max(np.abs(lpcm))) > 0.75

        # Undo split cleanly (new split to test 1-step atomic Undo)
        res2 = studio.run_command(f"take.split {src.id} at=0.8 fade_ms=5")
        assert res2.ok
        assert len(g.nodes(kind="realization")) == cnt0 + 4
        assert studio.run_command("history.undo").ok
        assert len(g.nodes(kind="realization")) == cnt0 + 2


def test_wrk104_pos03_neg01_neg02_thaw_enforcement_fail_closed_and_idempotency(tmp_path: Path) -> None:
    """SPEC-094 POS-03, NEG-01, NEG-02: Derived takes reject `as_new=false`; `Thaw` enables in-place edit; identical derivation reuses node."""
    with _make_studio(tmp_path, "pos03_neg") as studio:
        g = studio.controller.graph
        p0 = g.nodes(kind="phrase")[0]
        v0 = g.nodes(kind="voice")[0]
        der_id = studio.controller.command_render({"phrase_id": p0.id, "voice_id": v0.id})["node"]["id"]
        der_sha = g.get(der_id).payload["audio_sha256"]
        ver_before = g.version

        # NEG-01: Every single take transform rejects `as_new=false` on derived take
        for cmd in (
            f"take.trim {der_id} start=0 end=0.5 as_new=false",
            f"take.trim_silence {der_id} as_new=false",
            f"take.normalize {der_id} peak_db=-1.0 as_new=false",
            f"take.denoise {der_id} hpf_hz=120 as_new=false",
            f"take.reverse {der_id} fade_ms=5 as_new=false",
        ):
            r = studio.run_command(cmd)
            assert not r.ok, f"Expected fail-closed on derived take for `{cmd}`"
            assert "thaw" in r.error.lower() or "immutable" in r.error.lower()
        assert g.get(der_id).payload["audio_sha256"] == der_sha
        assert g.version == ver_before

        # NEG-02: Idempotent re-derivation reuses exact derived node without duplicates
        r_a = studio.run_command(f"take.reverse {der_id} fade_ms=5")
        r_b = studio.run_command(f"take.reverse {der_id} fade_ms=5")
        assert r_a.ok and r_b.ok
        assert r_a.data["node"]["id"] == r_b.data["node"]["id"]

        # POS-03: Thaw derived take -> editable copy with ThawOrigin can be reversed in place!
        r_thaw = studio.run_command(f"node.thaw {der_id}")
        assert r_thaw.ok, r_thaw.error
        thaw_id = r_thaw.data["node"]["id"]
        thaw_node = g.get(thaw_id)
        assert isinstance(thaw_node.origin, ThawOrigin)
        assert thaw_node.is_editable

        r_rev_inplace = studio.run_command(f"take.reverse {thaw_id} fade_ms=5")
        assert r_rev_inplace.ok, r_rev_inplace.error
        assert g.get(thaw_id).payload["audio_sha256"] != der_sha
        assert g.get(der_id).payload["audio_sha256"] == der_sha


def test_wrk104_pos04_take_inspector_derived_vs_thawed_ui_and_png(tmp_path: Path) -> None:
    """SPEC-094 POS-04: Derived take shows `☀ Thaw` button + `ƒ` derive chopper labels; clicking `☀ Thaw` opens editable copy."""
    gesso = _import_gesso()
    with _make_studio(tmp_path, "pos04_ui") as studio:
        g = studio.controller.graph
        p0 = g.nodes(kind="phrase")[0]
        v0 = g.nodes(kind="voice")[0]
        der_id = studio.controller.command_render({"phrase_id": p0.id, "voice_id": v0.id})["node"]["id"]
        rev_res = studio.run_command(f"take.reverse {der_id} fade_ms=5")
        assert rev_res.ok
        rev_id = rev_res.data["node"]["id"]

        studio.run_command(f"view.focus {rev_id} open_editor=true")
        with gesso.HeadlessSession(studio.notebook, 1280, 720, software=True) as ui:
            studio._render_studio(studio.notebook.ctx)
            ui.apply(studio.notebook.build_update_messages())
            w_by_id = {w.id: w for w in studio.notebook._widgets}
            assert "btn_insp_thaw" in w_by_id, "Derived take inspector must show `☀ Thaw` button"
            assert w_by_id["btn_take_reverse"].label == "ƒ Rev"
            assert "ƒ" in w_by_id["btn_take_crop"].label
            Path("/tmp/wrk104_derived_take_inspector.png").write_bytes(ui.render_png())

            # Click `☀ Thaw` button -> switches focus to editable thawed copy without `btn_insp_thaw`
            studio.notebook.handle_event({"type": "widget_event", "id": "btn_insp_thaw", "kind": "button"})
            studio._render_studio(studio.notebook.ctx)
            ui.apply(studio.notebook.build_update_messages())
            focal = studio._focal_node()
            assert focal is not None and focal.id != rev_id and focal.is_editable
            w2 = {w.id: w for w in studio.notebook._widgets}
            assert "btn_insp_thaw" not in w2
            assert w2["btn_take_reverse"].label == "⇄ Rev"
            assert w2["btn_take_crop"].label == "✂ Crop"
