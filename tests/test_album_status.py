"""Tests for `tools/album_status.py` daily uncollected-song & album inventory tool."""
from __future__ import annotations

import json
from pathlib import Path

from tools.album_status import build_inventory, format_report


def _write_project(
    proj_dir: Path,
    *,
    title: str,
    bpm: float = 120.0,
    key: str = "A minor",
    clips: int = 2,
    time_sig: str = "4/4",
    meter_changes: list[dict[str, object]] | None = None,
    notes: str = "",
) -> None:
    proj_dir.mkdir(parents=True, exist_ok=True)
    clip_list = [
        {"clip_id": f"c{i}", "source_node_id": "p1", "start_beat": str(i * 16), "lane_id": "l1"}
        for i in range(clips)
    ]
    tr_payload: dict[str, object] = {"length_bars": 8 if clips else 0, "time_sig": time_sig, "clips": clip_list}
    if meter_changes:
        tr_payload["meter_changes"] = meter_changes
    nodes: dict[str, object] = {
        "bpm": {"id": "bpm", "kind": "decimal", "payload": {"value": str(bpm)}},
        "key": {"id": "key", "kind": "text", "payload": {"text": key}},
        "title": {"id": "title", "kind": "text", "payload": {"text": title}},
        "p1": {"id": "p1", "kind": "phrase", "payload": {"length_bars": 4, "notes": []}},
        "track_song": {
            "id": "track_song",
            "kind": "track",
            "payload": tr_payload,
        },
    }
    tags: dict[str, str] = {"project.bpm": "bpm", "project.key": "key", "project.title": "title"}
    if notes:
        nodes["notes"] = {"id": "notes", "kind": "text", "payload": {"value": notes}}
        tags["project.notes"] = "notes"
    data = {"nodes": nodes, "tags": tags}
    (proj_dir / "studio.json").write_text(json.dumps(data), encoding="utf-8")


def test_album_status_classifies_uncollected_in_album_empty_and_containers(tmp_path: Path) -> None:
    projs = tmp_path / "projects"
    albs = tmp_path / "albums"
    projs.mkdir()
    albs.mkdir()

    _write_project(projs / "etanatahti", title="Etanatahti", bpm=78, key="A minor", clips=4)
    _write_project(projs / "lyijysumu", title="Lyijysumu", bpm=120, key="C major", clips=6)
    _write_project(projs / "alien_tekno", title="Vieras signaali", bpm=132, clips=5)
    _write_project(projs / "rataskoneisto", title="Rataskoneisto", bpm=128, clips=4)
    _write_project(projs / "empty_sketch", title="Empty Sketch", bpm=120, clips=0)
    _write_project(projs / "winter_album", title="Winter Album", bpm=120, clips=3)

    # Album 1 matches `alien_tekno` via `source_wav` path even though title differs!
    alb1 = albs / "aikaportti"
    alb1.mkdir()
    (alb1 / "album_manifest.json").write_text(
        json.dumps({
            "album": "Aikaportti",
            "duration_sec": 300.0,
            "status": "mastered",
            "tracks": [
                {
                    "title": "Vieras signaali (Alien-tekno)",
                    "slug": "01_vieras_signaali",
                    "source_wav": "/home/henri/super-studio-projects/alien_tekno/alien_tekno_master.wav",
                }
            ],
        }),
        encoding="utf-8",
    )

    # Album 2 matches `rataskoneisto` via numbered slug (`05_Rataskoneisto`)
    alb2 = albs / "murtunut_sekunti"
    alb2.mkdir()
    (alb2 / "album_manifest.json").write_text(
        json.dumps({
            "album": "Murtunut sekunti",
            "duration_sec": 600.0,
            "tracks": [{"title": "Rataskoneisto", "slug": "05_Rataskoneisto"}],
        }),
        encoding="utf-8",
    )

    # Sketch album folder ignored by default
    alb_sk = albs / "murtunut_sekunti_sketsialbumi"
    alb_sk.mkdir()
    (alb_sk / "album_manifest.json").write_text(
        json.dumps({"album": "Sketsi", "tracks": [{"title": "Etanatahti", "slug": "01_etanatahti"}]}),
        encoding="utf-8",
    )

    inv = build_inventory(projs, albs)
    assert inv["counts"]["uncollected"] == 2
    assert {p["dir_name"] for p in inv["uncollected"]} == {"etanatahti", "lyijysumu"}
    assert inv["counts"]["in_album"] == 2
    assert {p["dir_name"] for p in inv["in_album"]} == {"alien_tekno", "rataskoneisto"}
    assert inv["counts"]["sketch_empty"] == 1
    assert inv["counts"]["album_containers"] == 1
    assert inv["counts"]["albums"] == 2

    txt = format_report(inv, show_all=True)
    assert "2 biisiä ilman albumia" in txt
    assert "etanatahti" in txt and "lyijysumu" in txt
    assert "alien_tekno" in txt and "Aikaportti" in txt
    assert "Tahtilajit: 4/4 (2)  <- kaikki 4/4:ssä!" in txt


def test_album_status_reports_time_signatures_and_meter_changes(tmp_path: Path) -> None:
    projs = tmp_path / "projects"
    albs = tmp_path / "albums"
    projs.mkdir()
    albs.mkdir()

    _write_project(projs / "valssi", title="Valssi", bpm=108, time_sig="3/4", clips=4)
    _write_project(projs / "balladi", title="Balladi", bpm=120, time_sig="6/8", clips=4)
    _write_project(
        projs / "vaihtuva",
        title="Vaihtuva",
        bpm=128,
        time_sig="4/4",
        meter_changes=[{"bar": 9, "time_sig": "7/8"}],
        clips=4,
    )
    _write_project(projs / "perus", title="Perus", bpm=114, time_sig="4/4", clips=4)

    inv = build_inventory(projs, albs)
    by_dir = {p["dir_name"]: p for p in inv["uncollected"]}
    assert by_dir["valssi"]["time_sig"] == "3/4"
    assert by_dir["balladi"]["time_sig"] == "6/8"
    assert by_dir["vaihtuva"]["time_sig"] == "4/4"
    assert by_dir["vaihtuva"]["meters"] == ("4/4", "7/8") or by_dir["vaihtuva"]["meters"] == ["4/4", "7/8"]
    assert inv["meter_counts"] == {"3/4": 1, "4/4": 1, "4/4→7/8": 1, "6/8": 1}

    txt = format_report(inv)
    assert "Tahti" in txt
    assert "3/4" in txt and "6/8" in txt and "4/4→7/8" in txt
    assert "kaikki 4/4:ssä" not in txt


def test_album_status_shows_project_notes(tmp_path: Path) -> None:
    projs = tmp_path / "projects"
    albs = tmp_path / "albums"
    projs.mkdir()
    albs.mkdir()

    _write_project(
        projs / "happosamba",
        title="Happosamba",
        bpm=138,
        time_sig="5/4",
        key="D phrygian",
        clips=6,
        notes="Cyberpunk-industrial 4-vs-5 polyrytmi — Acid 303 & Cyber Güiro.\nToinen rivi piiloon.",
    )
    inv = build_inventory(projs, albs)
    assert inv["uncollected"][0]["notes"].startswith("Cyberpunk-industrial")
    txt = format_report(inv)
    assert "↳ Cyberpunk-industrial 4-vs-5 polyrytmi — Acid 303 & Cyber Güiro." in txt
    assert "Toinen rivi piiloon." not in txt
