"""Zero-Dependency Standard MIDI (`.mid`), MusicXML 4.0 & Vector Sheet Music PDF Interchange (`SPEC-047` / `WRK-055`).

100% Python stdlib (`G06-core-boundary` clean — zero third-party, UI, engine, or GPU/ML imports):
  - **SMF `.mid` (Format 0 & Format 1):** `parse_midi_bytes`, `read_midi_file`, `write_midi_bytes`, `write_midi_file`
  - **MusicXML 4.0 Partwise (`.musicxml`):** `export_musicxml`
  - **Vector Sheet Music PDF 1.4 (`.pdf`, A4 multi-page):** `export_sheet_pdf`
"""
from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal
import math
from pathlib import Path
import struct
from typing import Any, Mapping, Sequence
import xml.etree.ElementTree as ET

from .kinds import beats_per_bar, canonical_time_sig, parse_time_signature
from .tempo_map import clamp_bpm
from .notation import (
    EngravedChord,
    EngravedMeasure,
    EngravedNote,
    EngravedRest,
    EngravedStaff,
    LETTER_NAMES,
    engrave_phrase_to_measures,
    key_signature_info,
)

# ---------------------------------------------------------------------------
# Shared Data Models
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class MidiTrackData:
    """Normalized MIDI track ready for Super Studio `phrase` import or SMF export."""

    name: str
    notes: tuple[dict[str, Any], ...]
    channel: int = 0
    is_percussion: bool = False
    length_bars: int = 4
    time_sig: str = "4/4"


@dataclass(frozen=True)
class MidiDocument:
    """Parsed Standard MIDI File containing metadata and non-empty musical tracks."""

    bpm: float
    time_sig: str
    key: str
    tpqn: int
    tracks: tuple[MidiTrackData, ...]
    has_tempo: bool = False
    tempo_events: tuple[tuple[float, float], ...] = ()


@dataclass(frozen=True)
class StaffExportSpec:
    """Input description for one staff/part when exporting MusicXML or Vector Sheet PDF."""

    name: str
    notes: Sequence[Mapping[str, Any]]
    length_bars: float = 4.0
    time_sig: str = "4/4"
    key: str = "C major"
    clef: str = "auto"
    voice_payload: Mapping[str, Any] | None = None
    rhythm_grid: Mapping[str, Any] | None = None
    channel: int = 0
    key_changes: Sequence[Mapping[str, Any]] | None = None


# ---------------------------------------------------------------------------
# Standard MIDI File (SMF Format 0 & 1) Reader & Writer
# ---------------------------------------------------------------------------

_KEY_SIG_MAJOR: dict[int, str] = {
    -7: "Cb major", -6: "Gb major", -5: "Db major", -4: "Ab major",
    -3: "Eb major", -2: "Bb major", -1: "F major", 0: "C major",
    1: "G major", 2: "D major", 3: "A major", 4: "E major",
    5: "B major", 6: "F# major", 7: "C# major",
}
_KEY_SIG_MINOR: dict[int, str] = {
    -7: "Ab minor", -6: "Eb minor", -5: "Bb minor", -4: "F minor",
    -3: "C minor", -2: "G minor", -1: "D minor", 0: "A minor",
    1: "E minor", 2: "B minor", 3: "F# minor", 4: "C# minor",
    5: "G# minor", 6: "D# minor", 7: "A# minor",
}


def _read_vlq(buf: bytes, pos: int, end: int) -> tuple[int, int]:
    val = 0
    for _ in range(4):
        if pos >= end:
            raise ValueError("Unexpected EOF while decoding MIDI VLQ")
        b = buf[pos]
        pos += 1
        val = (val << 7) | (b & 0x7F)
        if not (b & 0x80):
            return val, pos
    raise ValueError("MIDI VLQ exceeded 4 bytes")


def _encode_vlq(val: int) -> bytes:
    v = max(0, int(val))
    out = [v & 0x7F]
    v >>= 7
    while v > 0:
        out.append((v & 0x7F) | 0x80)
        v >>= 7
    out.reverse()
    return bytes(out)


def _fmt_beat(val: float) -> str:
    q = round(max(0.0, float(val)), 4)
    s = f"{q:.4f}".rstrip("0").rstrip(".")
    return s or "0"


def _infer_length_bars(notes: Sequence[Mapping[str, Any]], time_sig: str) -> int:
    bpb = max(1.0, beats_per_bar(time_sig))
    if not notes:
        return 4
    max_end = max(
        float(Decimal(str(n.get("start_beat", 0)))) + float(Decimal(str(n.get("dur_beats", 0.25))))
        for n in notes
    )
    return max(1, int(math.ceil(max_end / bpb - 1e-6)))


def parse_midi_bytes(data: bytes) -> MidiDocument:
    """Parse a Standard MIDI File (`.mid`, Format 0 or 1) into a `MidiDocument`."""
    if len(data) < 14 or data[:4] != b"MThd":
        raise ValueError("Not a valid Standard MIDI file (missing `MThd` header)")
    hdr_len = struct.unpack(">I", data[4:8])[0]
    if hdr_len < 6 or 8 + hdr_len > len(data):
        raise ValueError(f"Invalid MIDI header length: {hdr_len}")
    fmt, ntrks, division = struct.unpack(">HHH", data[8:14])
    if fmt not in (0, 1, 2):
        raise ValueError(f"Unsupported MIDI format: {fmt}")
    if division & 0x8000:
        raise ValueError("SMPTE timecode MIDI division is not supported (expected PPQN ticks per beat)")
    tpqn = max(1, int(division))

    pos = 8 + hdr_len
    raw_tempo_events: list[tuple[int, float]] = []
    time_sig = "4/4"
    ts_found = False
    key_str = "C major"
    key_found = False

    raw_tracks: list[tuple[str, list[dict[str, Any]], list[tuple[float, str]]]] = []

    for tr_idx in range(ntrks):
        if pos + 8 > len(data):
            break
        chunk_id = data[pos : pos + 4]
        chunk_len = struct.unpack(">I", data[pos + 4 : pos + 8])[0]
        pos += 8
        chunk_end = min(len(data), pos + chunk_len)
        if chunk_id != b"MTrk":
            pos = chunk_end
            continue

        cur = pos
        tick = 0
        running_status = 0
        tr_name = ""
        # active[(channel, pitch)] -> list of (start_tick, velocity)
        active: dict[tuple[int, int], list[tuple[int, int]]] = {}
        notes: list[dict[str, Any]] = []
        lyrics_ev: list[tuple[float, str]] = []

        while cur < chunk_end:
            delta, cur = _read_vlq(data, cur, chunk_end)
            tick += delta
            if cur >= chunk_end:
                break
            status = data[cur]
            if status < 0x80:
                if running_status < 0x80:
                    raise ValueError(f"Invalid MIDI running status at offset {cur}")
                status = running_status
            else:
                cur += 1
                if status < 0xF0:
                    running_status = status

            if status == 0xFF:
                if cur >= chunk_end:
                    break
                meta_type = data[cur]
                cur += 1
                mlen, cur = _read_vlq(data, cur, chunk_end)
                mdata = data[cur : min(chunk_end, cur + mlen)]
                cur = min(chunk_end, cur + mlen)
                if meta_type == 0x2F:  # End of Track
                    break
                if meta_type == 0x51 and len(mdata) == 3:
                    us_per_q = (mdata[0] << 16) | (mdata[1] << 8) | mdata[2]
                    if us_per_q > 0:
                        raw_tempo_events.append((tick, round(clamp_bpm(60_000_000.0 / float(us_per_q)), 2)))
                elif meta_type == 0x58 and len(mdata) >= 2 and not ts_found:
                    num = max(1, int(mdata[0]))
                    den = 1 << int(mdata[1])
                    if den in (2, 4, 8, 16):
                        time_sig = canonical_time_sig(f"{num}/{den}")
                        ts_found = True
                elif meta_type == 0x59 and len(mdata) >= 2 and not key_found:
                    sf = struct.unpack("b", mdata[0:1])[0]
                    mi = int(mdata[1])
                    tbl = _KEY_SIG_MINOR if mi == 1 else _KEY_SIG_MAJOR
                    if sf in tbl:
                        key_str = tbl[sf]
                        key_found = True
                elif meta_type == 0x03 and not tr_name:
                    tr_name = mdata.decode("utf-8", errors="replace").strip()
                elif meta_type == 0x05:
                    syl = mdata.decode("utf-8", errors="replace").strip()
                    if syl:
                        lyrics_ev.append((tick / float(tpqn), syl))
            elif status in (0xF0, 0xF7):
                slen, cur = _read_vlq(data, cur, chunk_end)
                cur = min(chunk_end, cur + slen)
            else:
                msg_type = status & 0xF0
                ch = status & 0x0F
                if msg_type in (0xC0, 0xD0):
                    cur = min(chunk_end, cur + 1)
                elif msg_type in (0x80, 0x90, 0xA0, 0xB0, 0xE0):
                    if cur + 2 > chunk_end:
                        break
                    d1 = data[cur]
                    d2 = data[cur + 1]
                    cur += 2
                    if msg_type == 0x90 and d2 > 0:
                        active.setdefault((ch, d1), []).append((tick, d2))
                    elif msg_type == 0x80 or (msg_type == 0x90 and d2 == 0):
                        stack = active.get((ch, d1))
                        if stack:
                            st_tick, vel = stack.pop(0)
                            dur_ticks = max(1, tick - st_tick)
                            notes.append({
                                "start_beat": _fmt_beat(st_tick / float(tpqn)),
                                "dur_beats": _fmt_beat(max(0.0625, dur_ticks / float(tpqn))),
                                "pitch": int(d1),
                                "velocity": int(max(1, min(127, vel))),
                                "_channel": int(ch),
                            })
                else:
                    # Unknown system common
                    break

        # Close any hanging notes cleanly at end of track
        for (ch, p), stack in active.items():
            for st_tick, vel in stack:
                dur_ticks = max(tpqn // 4, tick - st_tick)
                notes.append({
                    "start_beat": _fmt_beat(st_tick / float(tpqn)),
                    "dur_beats": _fmt_beat(max(0.0625, dur_ticks / float(tpqn))),
                    "pitch": int(p),
                    "velocity": int(max(1, min(127, vel))),
                    "_channel": int(ch),
                })

        if notes:
            raw_tracks.append((tr_name or f"Track {tr_idx + 1}", notes, lyrics_ev))
        pos = chunk_end

    # Build final MidiTrackData list (splitting Format 0 multi-channel files cleanly per MIDI channel!)
    tracks_out: list[MidiTrackData] = []
    for base_name, notes, lyrics_ev in raw_tracks:
        channels_present = sorted({int(n["_channel"]) for n in notes})
        if fmt == 0 and len(channels_present) > 1:
            groups = [(ch, [n for n in notes if int(n["_channel"]) == ch]) for ch in channels_present]
        else:
            groups = [(channels_present[0], notes)]

        for ch, grp in groups:
            grp.sort(key=lambda x: (float(x["start_beat"]), int(x["pitch"])))
            clean_notes: list[dict[str, Any]] = []
            for n in grp:
                item: dict[str, Any] = {
                    "start_beat": n["start_beat"],
                    "dur_beats": n["dur_beats"],
                    "pitch": int(n["pitch"]),
                    "velocity": int(n["velocity"]),
                }
                clean_notes.append(item)

            # Attach MIDI lyrics meta events to matching note onsets
            if lyrics_ev and len(groups) == 1:
                for ly_beat, syl in lyrics_ev:
                    best_idx = -1
                    best_dist = 0.12
                    for ni, cn in enumerate(clean_notes):
                        if "syllable" in cn:
                            continue
                        dist = abs(float(cn["start_beat"]) - ly_beat)
                        if dist < best_dist:
                            best_dist = dist
                            best_idx = ni
                    if best_idx >= 0:
                        clean_notes[best_idx]["syllable"] = syl

            t_name = f"{base_name} (Ch {ch + 1})" if len(groups) > 1 else base_name
            tracks_out.append(
                MidiTrackData(
                    name=t_name,
                    notes=tuple(clean_notes),
                    channel=int(ch),
                    is_percussion=(int(ch) == 9),
                    length_bars=_infer_length_bars(clean_notes, time_sig),
                    time_sig=time_sig,
                )
            )

    # Normalize all `0xFF 0x51` tempo meta events across tracks:
    # keep the last value at identical ticks, drop redundant consecutive duplicates, and derive initial BPM.
    by_tick: dict[int, float] = {}
    for t_ev, b_val in raw_tempo_events:
        by_tick[int(t_ev)] = float(b_val)
    tempo_events_list: list[tuple[float, float]] = []
    for t_ev in sorted(by_tick):
        b_ev = round(t_ev / float(tpqn), 4)
        v_ev = round(clamp_bpm(by_tick[t_ev]), 2)
        if not tempo_events_list or abs(v_ev - tempo_events_list[-1][1]) > 0.01:
            tempo_events_list.append((b_ev, v_ev))
    if len(tempo_events_list) == 1 and tempo_events_list[0][0] <= 0.05:
        tempo_events_list = [(0.0, tempo_events_list[0][1])]
    has_tempo = bool(tempo_events_list)
    if tempo_events_list and tempo_events_list[0][0] <= 0.05:
        bpm = tempo_events_list[0][1]
    else:
        bpm = 120.0

    return MidiDocument(
        bpm=float(bpm),
        time_sig=time_sig,
        key=key_str,
        tpqn=tpqn,
        tracks=tuple(tracks_out),
        has_tempo=has_tempo,
        tempo_events=tuple(tempo_events_list),
    )


def read_midi_file(path: Path | str) -> MidiDocument:
    p = Path(path).expanduser()
    if not p.is_file():
        raise FileNotFoundError(f"MIDI file not found: `{p}`")
    return parse_midi_bytes(p.read_bytes())


def _encode_mtrk(events: list[tuple[int, int, bytes]]) -> bytes:
    """Encode `(abs_tick, order_priority, raw_event_bytes)` into an `MTrk` chunk."""
    events.sort(key=lambda e: (e[0], e[1]))
    body = bytearray()
    prev_tick = 0
    for abs_t, _prio, raw in events:
        dt = max(0, int(abs_t) - prev_tick)
        prev_tick = max(prev_tick, int(abs_t))
        body.extend(_encode_vlq(dt))
        body.extend(raw)
    body.extend(b"\x00\xFF\x2F\x00")
    return b"MTrk" + struct.pack(">I", len(body)) + bytes(body)


def write_midi_bytes(
    tracks: Sequence[MidiTrackData | Mapping[str, Any]],
    *,
    bpm: float = 120.0,
    time_sig: str = "4/4",
    key: str = "C major",
    tpqn: int = 480,
    tempo_events: Sequence[tuple[float, float]] | None = None,
) -> bytes:
    """Serialize one or more tracks into a standards-compliant SMF Format 1 `.mid` byte payload."""
    if not tracks:
        raise ValueError("At least one track is required to export MIDI")
    eff_tpqn = max(48, int(tpqn))
    def _encode_tempo_meta(bpm_val: float) -> bytes:
        us = max(100_000, min(5_000_000, int(round(60_000_000.0 / max(20.0, float(bpm_val))))))
        return b"\xFF\x51\x03" + bytes([(us >> 16) & 0xFF, (us >> 8) & 0xFF, us & 0xFF])

    num, den = parse_time_signature(time_sig)
    den_pow = int(round(math.log2(max(1, den))))
    ki = key_signature_info(key)
    sf_byte = struct.pack("b", max(-7, min(7, int(ki.fifths))))
    mi_byte = b"\x01" if ki.mode == "minor" else b"\x00"

    chunks: list[bytes] = []
    # Track 0: tempo (plus optional mid-song tempo changes), time signature, key signature meta track
    meta_events: list[tuple[int, int, bytes]] = []
    if tempo_events:
        norm_te = sorted(((max(0.0, float(b)), clamp_bpm(float(v))) for b, v in tempo_events), key=lambda x: x[0])
        if norm_te[0][0] > 1e-4:
            meta_events.append((0, 0, _encode_tempo_meta(bpm)))
        for b_ev, v_ev in norm_te:
            meta_events.append((max(0, int(round(b_ev * eff_tpqn))), 0, _encode_tempo_meta(v_ev)))
    else:
        meta_events.append((0, 0, _encode_tempo_meta(bpm)))
    meta_events.append((0, 1, b"\xFF\x58\x04" + bytes([num & 0xFF, den_pow & 0xFF, 24, 8])))
    meta_events.append((0, 2, b"\xFF\x59\x02" + sf_byte + mi_byte))
    chunks.append(_encode_mtrk(meta_events))

    for idx, tr in enumerate(tracks):
        if isinstance(tr, MidiTrackData):
            t_name = tr.name
            t_notes = tr.notes
            ch = 9 if tr.is_percussion else (tr.channel & 0x0F)
        else:
            t_name = str(tr.get("name") or f"Track {idx + 1}")
            t_notes = tuple(tr.get("notes") or ())
            is_perc = bool(tr.get("is_percussion", False))
            ch = 9 if is_perc else (int(tr.get("channel", idx % 15 if idx % 15 != 9 else 10)) & 0x0F)

        ev: list[tuple[int, int, bytes]] = []
        name_b = t_name.encode("utf-8")[:120]
        ev.append((0, 0, b"\xFF\x03" + _encode_vlq(len(name_b)) + name_b))

        for n in t_notes:
            sb = float(Decimal(str(n.get("start_beat", 0))))
            db = max(0.03125, float(Decimal(str(n.get("dur_beats", 0.5)))))
            pitch = max(0, min(127, int(n.get("pitch", 60))))
            vel = max(1, min(127, int(n.get("velocity", 92))))
            t_on = max(0, int(round(sb * eff_tpqn)))
            t_off = max(t_on + 1, int(round((sb + db) * eff_tpqn)))
            syl = str(n.get("syllable") or "").strip()
            if syl:
                sb_bytes = syl.encode("utf-8")[:64]
                ev.append((t_on, 1, b"\xFF\x05" + _encode_vlq(len(sb_bytes)) + sb_bytes))
            # Priority: Note Off (2) before Note On (3) at same tick to prevent clipped legato notes!
            ev.append((t_on, 3, bytes([0x90 | ch, pitch, vel])))
            ev.append((t_off, 2, bytes([0x80 | ch, pitch, 0])))

        chunks.append(_encode_mtrk(ev))

    header = b"MThd" + struct.pack(">IHHH", 6, 1, len(chunks), eff_tpqn)
    return header + b"".join(chunks)


def write_midi_file(
    path: Path | str,
    tracks: Sequence[MidiTrackData | Mapping[str, Any]],
    *,
    bpm: float = 120.0,
    time_sig: str = "4/4",
    key: str = "C major",
    tpqn: int = 480,
    tempo_events: Sequence[tuple[float, float]] | None = None,
) -> Path:
    out = Path(path).expanduser().resolve()
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_bytes(
        write_midi_bytes(tracks, bpm=bpm, time_sig=time_sig, key=key, tpqn=tpqn, tempo_events=tempo_events)
    )
    return out


# ---------------------------------------------------------------------------
# MusicXML 4.0 Partwise Exporter (`.musicxml`)
# ---------------------------------------------------------------------------

_DIVISIONS = 240  # Exact integer divisions for 1/16 (60), 1/32 (30), triplets (80/40), quintuplets (48)

_FIG_TO_XML_TYPE: dict[str, str] = {
    "whole": "whole",
    "half": "half",
    "quarter": "quarter",
    "eighth": "eighth",
    "sixteenth": "16th",
}


def _diatonic_pitch_to_xml(note: EngravedNote, key_fifths: int) -> tuple[str, int, int]:
    """Return `(step, alter, octave)` matching `note.diatonic_step` and `note.pitch`."""
    octave = note.diatonic_step // 7
    letter_idx = note.diatonic_step % 7
    step = LETTER_NAMES[letter_idx]
    natural_pc = (0, 2, 4, 5, 7, 9, 11)[letter_idx]
    natural_midi = (octave + 1) * 12 + natural_pc
    alter = int(note.pitch) - int(natural_midi)
    if alter < -2 or alter > 2:
        # Safe fallback from MIDI pitch directly
        octave = (int(note.pitch) // 12) - 1
        pc = int(note.pitch) % 12
        fallback = {
            0: ("C", 0), 1: ("D", -1) if key_fifths < 0 else ("C", 1),
            2: ("D", 0), 3: ("E", -1) if key_fifths < 0 else ("D", 1),
            4: ("E", 0), 5: ("F", 0),
            6: ("G", -1) if key_fifths < 0 else ("F", 1),
            7: ("G", 0), 8: ("A", -1) if key_fifths < 0 else ("G", 1),
            9: ("A", 0), 10: ("B", -1) if key_fifths < 0 else ("A", 1),
            11: ("B", 0),
        }
        step, alter = fallback[pc]
    return step, alter, octave


def _engrave_specs(
    staves: Sequence[StaffExportSpec],
    *,
    key: str,
    time_sig: str,
) -> list[tuple[StaffExportSpec, EngravedStaff]]:
    if not staves:
        raise ValueError("At least one staff is required for notation export")
    max_bars = max(
        max(1.0, float(s.length_bars), float(_infer_length_bars(s.notes, s.time_sig or time_sig)))
        for s in staves
    )
    out: list[tuple[StaffExportSpec, EngravedStaff]] = []
    for sp in staves:
        eng = engrave_phrase_to_measures(
            sp.notes,
            length_bars=max_bars,
            time_sig=sp.time_sig or time_sig,
            key=sp.key or key,
            clef=sp.clef or "auto",
            voice_payload=sp.voice_payload,
            rhythm_grid=sp.rhythm_grid,
            key_changes=sp.key_changes,
        )
        out.append((sp, eng))
    return out


def export_musicxml(
    staves: Sequence[StaffExportSpec],
    *,
    title: str = "Super Studio Score",
    bpm: float = 120.0,
    key: str = "C major",
    time_sig: str = "4/4",
) -> str:
    """Export one or more staves to clean, indented MusicXML 4.0 Partwise XML."""
    engraved = _engrave_specs(staves, key=key, time_sig=time_sig)
    root = ET.Element("score-partwise", {"version": "4.0"})

    work = ET.SubElement(root, "work")
    ET.SubElement(work, "work-title").text = title or "Super Studio Score"

    ident = ET.SubElement(root, "identification")
    enc = ET.SubElement(ident, "encoding")
    ET.SubElement(enc, "software").text = "Super Studio"

    part_list = ET.SubElement(root, "part-list")
    for p_idx, (sp, _eng) in enumerate(engraved, start=1):
        pid = f"P{p_idx}"
        sp_el = ET.SubElement(part_list, "score-part", {"id": pid})
        ET.SubElement(sp_el, "part-name").text = sp.name or f"Part {p_idx}"

    for p_idx, (sp, eng) in enumerate(engraved, start=1):
        pid = f"P{p_idx}"
        part_el = ET.SubElement(root, "part", {"id": pid})
        num, den = parse_time_signature(eng.time_sig)

        for m_idx, meas in enumerate(eng.measures, start=1):
            m_el = ET.SubElement(part_el, "measure", {"number": str(m_idx)})
            if m_idx == 1:
                attr = ET.SubElement(m_el, "attributes")
                ET.SubElement(attr, "divisions").text = str(_DIVISIONS)
                k_el = ET.SubElement(attr, "key")
                ET.SubElement(k_el, "fifths").text = str(int(eng.key_info.fifths))
                ET.SubElement(k_el, "mode").text = eng.key_info.mode
                t_el = ET.SubElement(attr, "time")
                ET.SubElement(t_el, "beats").text = str(num)
                ET.SubElement(t_el, "beat-type").text = str(den)
                if eng.clef == "grand":
                    ET.SubElement(attr, "staves").text = "2"
                    c1 = ET.SubElement(attr, "clef", {"number": "1"})
                    ET.SubElement(c1, "sign").text = "G"
                    ET.SubElement(c1, "line").text = "2"
                    c2 = ET.SubElement(attr, "clef", {"number": "2"})
                    ET.SubElement(c2, "sign").text = "F"
                    ET.SubElement(c2, "line").text = "4"
                elif eng.clef == "bass":
                    c1 = ET.SubElement(attr, "clef")
                    ET.SubElement(c1, "sign").text = "F"
                    ET.SubElement(c1, "line").text = "4"
                elif eng.clef == "percussion":
                    c1 = ET.SubElement(attr, "clef")
                    ET.SubElement(c1, "sign").text = "percussion"
                    ET.SubElement(c1, "line").text = "2"
                else:
                    c1 = ET.SubElement(attr, "clef")
                    ET.SubElement(c1, "sign").text = "G"
                    ET.SubElement(c1, "line").text = "2"

                if p_idx == 1:
                    d_el = ET.SubElement(m_el, "direction", {"placement": "above"})
                    dt_el = ET.SubElement(d_el, "direction-type")
                    met = ET.SubElement(dt_el, "metronome")
                    ET.SubElement(met, "beat-unit").text = "quarter"
                    ET.SubElement(met, "per-minute").text = f"{float(bpm):g}"
                    ET.SubElement(d_el, "sound", {"tempo": f"{float(bpm):g}"})
            elif meas.key_change_from is not None and meas.key_info is not None:
                bl = ET.SubElement(m_el, "barline", {"location": "left"})
                ET.SubElement(bl, "bar-style").text = "light-light"
                attr_kc = ET.SubElement(m_el, "attributes")
                k_el = ET.SubElement(attr_kc, "key")
                ET.SubElement(k_el, "fifths").text = str(int(meas.key_info.fifths))
                ET.SubElement(k_el, "mode").text = meas.key_info.mode

            # Chronological merge of chords & rests for sub-staff 0 (and sub-staff 1 if grand)
            sub_staves = (0, 1) if eng.clef == "grand" else (0,)
            for s_idx, sub_s in enumerate(sub_staves):
                if s_idx > 0:
                    bk = ET.SubElement(m_el, "backup")
                    ET.SubElement(bk, "duration").text = str(max(1, int(round(meas.dur_beats * _DIVISIONS))))

                events: list[tuple[float, int, Any]] = []
                for ch in meas.chords:
                    if ch.sub_staff == sub_s:
                        events.append((ch.beat_in_bar, 0, ch))
                for rst in meas.rests:
                    if rst.sub_staff == sub_s:
                        events.append((rst.beat_in_bar, 1, rst))
                events.sort(key=lambda e: (e[0], e[1]))

                for _b, kind_code, obj in events:
                    if kind_code == 1:
                        rst: EngravedRest = obj
                        n_el = ET.SubElement(m_el, "note")
                        ET.SubElement(n_el, "rest")
                        ET.SubElement(n_el, "duration").text = str(max(1, int(round(rst.dur_beats * _DIVISIONS))))
                        ET.SubElement(n_el, "voice").text = str(sub_s + 1)
                        ET.SubElement(n_el, "type").text = _FIG_TO_XML_TYPE.get(rst.figure, "quarter")
                        if rst.dotted:
                            ET.SubElement(n_el, "dot")
                        if eng.clef == "grand":
                            ET.SubElement(n_el, "staff").text = str(sub_s + 1)
                    else:
                        ch_obj: EngravedChord = obj
                        dur_div = max(1, int(round(ch_obj.dur_beats * _DIVISIONS)))
                        for ni, note in enumerate(ch_obj.notes):
                            n_el = ET.SubElement(m_el, "note")
                            if ni > 0:
                                ET.SubElement(n_el, "chord")
                            if eng.clef == "percussion":
                                step, _alt, octv = _diatonic_pitch_to_xml(note, 0)
                                unp = ET.SubElement(n_el, "unpitched")
                                ET.SubElement(unp, "display-step").text = step
                                ET.SubElement(unp, "display-octave").text = str(octv)
                            else:
                                m_fifths = meas.key_info.fifths if meas.key_info is not None else eng.key_info.fifths
                                step, alter, octv = _diatonic_pitch_to_xml(note, m_fifths)
                                p_el = ET.SubElement(n_el, "pitch")
                                ET.SubElement(p_el, "step").text = step
                                if alter != 0:
                                    ET.SubElement(p_el, "alter").text = str(alter)
                                ET.SubElement(p_el, "octave").text = str(octv)
                            ET.SubElement(n_el, "duration").text = str(dur_div)
                            if note.tie_from_prev:
                                ET.SubElement(n_el, "tie", {"type": "stop"})
                            if note.tie_to_next:
                                ET.SubElement(n_el, "tie", {"type": "start"})
                            ET.SubElement(n_el, "voice").text = str(sub_s + 1)
                            ET.SubElement(n_el, "type").text = _FIG_TO_XML_TYPE.get(ch_obj.figure, "quarter")
                            if ch_obj.dotted:
                                ET.SubElement(n_el, "dot")
                            if note.accidental:
                                acc_map = {"#": "sharp", "b": "flat", "n": "natural"}
                                if note.accidental in acc_map:
                                    ET.SubElement(n_el, "accidental").text = acc_map[note.accidental]
                            if eng.clef == "grand":
                                ET.SubElement(n_el, "staff").text = str(sub_s + 1)
                            if note.tie_from_prev or note.tie_to_next:
                                nt_el = ET.SubElement(n_el, "notations")
                                if note.tie_from_prev:
                                    ET.SubElement(nt_el, "tied", {"type": "stop"})
                                if note.tie_to_next:
                                    ET.SubElement(nt_el, "tied", {"type": "start"})
                            if ni == 0 and ch_obj.syllable:
                                ly_el = ET.SubElement(n_el, "lyric", {"number": "1"})
                                ET.SubElement(ly_el, "text").text = ch_obj.syllable

    ET.indent(root, space="  ")
    return '<?xml version="1.0" encoding="UTF-8"?>\n' + ET.tostring(root, encoding="unicode") + "\n"


# ---------------------------------------------------------------------------
# Pure Stdlib Vector Sheet Music PDF 1.4 Exporter (`.pdf`, A4 Portrait)
# ---------------------------------------------------------------------------

_PDF_PAGE_W = 595.0
_PDF_PAGE_H = 842.0
_PDF_MARGIN_X = 46.0
_PDF_LINE_GAP = 6.0  # 5 staff lines span 4 * 6 = 24 pt; 1 diatonic step = 3 pt
_PDF_STEP_H = _PDF_LINE_GAP * 0.5


def _pdf_escape(text: str) -> bytes:
    """Encode text in WinAnsi (cp1252, preserving Finnish ä/ö/å!) and escape PDF string literals."""
    raw = str(text or "").encode("cp1252", errors="replace")
    out = bytearray()
    for b in raw:
        if b in (0x5C, 0x28, 0x29):  # \ ( )
            out.append(0x5C)
        out.append(b)
    return bytes(out)


class _PdfPageCanvas:
    """Minimal vector drawing buffer emitting crisp PDF 1.4 content-stream operators."""

    def __init__(self) -> None:
        self.ops: list[bytes] = []

    def stroke_rgb(self, r: float, g: float, b: float) -> None:
        self.ops.append(f"{r:.3f} {g:.3f} {b:.3f} RG".encode("ascii"))

    def fill_rgb(self, r: float, g: float, b: float) -> None:
        self.ops.append(f"{r:.3f} {g:.3f} {b:.3f} rg".encode("ascii"))

    def line_width(self, w: float) -> None:
        self.ops.append(f"{w:.2f} w".encode("ascii"))

    def line(self, x1: float, y1: float, x2: float, y2: float) -> None:
        self.ops.append(f"{x1:.2f} {y1:.2f} m {x2:.2f} {y2:.2f} l S".encode("ascii"))

    def rect_fill(self, x: float, y: float, w: float, h: float) -> None:
        self.ops.append(f"{x:.2f} {y:.2f} {w:.2f} {h:.2f} re f".encode("ascii"))

    def notehead(self, cx: float, cy: float, rx: float, ry: float, *, filled: bool, is_x: bool = False) -> None:
        if is_x:
            self.line_width(1.1)
            self.line(cx - rx * 0.85, cy - ry * 0.85, cx + rx * 0.85, cy + ry * 0.85)
            self.line(cx - rx * 0.85, cy + ry * 0.85, cx + rx * 0.85, cy - ry * 0.85)
            return
        # Tilted ellipse (+18 deg) approximated cleanly with 4 cubic Bezier curves
        c = math.cos(math.radians(18.0))
        s = math.sin(math.radians(18.0))
        k = 0.55228475
        op = "f" if filled else "S"
        pts = [
            f"q {c:.4f} {s:.4f} {-s:.4f} {c:.4f} {cx:.2f} {cy:.2f} cm",
            f"{rx:.2f} 0 m",
            f"{rx:.2f} {ry * k:.2f} {rx * k:.2f} {ry:.2f} 0 {ry:.2f} c",
            f"{-rx * k:.2f} {ry:.2f} {-rx:.2f} {ry * k:.2f} {-rx:.2f} 0 c",
            f"{-rx:.2f} {-ry * k:.2f} {-rx * k:.2f} {-ry:.2f} 0 {-ry:.2f} c",
            f"{rx * k:.2f} {-ry:.2f} {rx:.2f} {-ry * k:.2f} {rx:.2f} 0 c",
            f"{op} Q",
        ]
        self.ops.append(" ".join(pts).encode("ascii"))

    def arc_tie(self, x1: float, y1: float, x2: float, y2: float, curve_dy: float) -> None:
        xm1 = x1 + (x2 - x1) * 0.3
        xm2 = x1 + (x2 - x1) * 0.7
        self.line_width(0.9)
        self.ops.append(
            f"{x1:.2f} {y1:.2f} m {xm1:.2f} {y1 + curve_dy:.2f} {xm2:.2f} {y2 + curve_dy:.2f} {x2:.2f} {y2:.2f} c S".encode("ascii")
        )

    def text(self, x: float, y: float, s: str, *, size: float = 10.0, bold: bool = False) -> None:
        font = "F2" if bold else "F1"
        esc = _pdf_escape(s)
        self.ops.append(b"BT /" + font.encode("ascii") + f" {size:.1f} Tf {x:.2f} {y:.2f} Td (".encode("ascii") + esc + b") Tj ET")

    def stream_bytes(self) -> bytes:
        return b"\n".join(self.ops) + b"\n"


def _draw_pdf_clef(cv: _PdfPageCanvas, clef: str, x: float, y_bottom: float) -> None:
    cv.stroke_rgb(0.10, 0.12, 0.16)
    cv.fill_rgb(0.10, 0.12, 0.16)
    if clef == "bass":
        # Stylized F-clef curve + two dots straddling F3 line (step 6)
        cv.line_width(1.6)
        y_f = y_bottom + 6 * _PDF_STEP_H
        cv.notehead(x + 3.0, y_f, 2.2, 2.2, filled=True)
        cv.ops.append(
            f"{x + 3.0:.2f} {y_f:.2f} m {x + 12.0:.2f} {y_f + 7.0:.2f} {x + 12.0:.2f} {y_bottom + 4.0:.2f} {x + 2.0:.2f} {y_bottom - 2.0:.2f} c S".encode("ascii")
        )
        cv.notehead(x + 13.5, y_f + 2.5, 1.3, 1.3, filled=True)
        cv.notehead(x + 13.5, y_f - 2.5, 1.3, 1.3, filled=True)
    elif clef == "percussion":
        cv.rect_fill(x + 4.0, y_bottom + _PDF_LINE_GAP, 2.4, _PDF_LINE_GAP * 2.0)
        cv.rect_fill(x + 8.5, y_bottom + _PDF_LINE_GAP, 2.4, _PDF_LINE_GAP * 2.0)
    else:
        # Clean stylized vector G-clef loop + stem
        cv.line_width(1.25)
        y_g = y_bottom + 2 * _PDF_STEP_H
        cv.line(x + 6.5, y_bottom - 7.0, x + 6.5, y_bottom + 29.0)
        cv.notehead(x + 6.5, y_g, 4.4, 4.0, filled=False)
        cv.notehead(x + 6.5, y_bottom + 21.0, 2.8, 5.2, filled=False)
        cv.notehead(x + 4.5, y_bottom - 7.0, 1.8, 1.8, filled=True)


def _assemble_pdf(page_streams: Sequence[bytes]) -> bytes:
    """Assemble a valid multi-page PDF 1.4 file with exact byte-offset xref table."""
    # Object numbering:
    # 1 = Catalog, 2 = Pages, 3 = F1 (Helvetica), 4 = F2 (Helvetica-Bold),
    # then per page: (5 + 2*i) = Page, (6 + 2*i) = Content stream
    objs: list[tuple[int, bytes]] = []
    page_ids = [5 + 2 * i for i in range(len(page_streams))]
    kids_s = " ".join(f"{pid} 0 R" for pid in page_ids)

    objs.append((1, b"<< /Type /Catalog /Pages 2 0 R >>"))
    objs.append((2, f"<< /Type /Pages /Kids [ {kids_s} ] /Count {len(page_ids)} >>".encode("ascii")))
    objs.append((3, b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>"))
    objs.append((4, b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica-Bold /Encoding /WinAnsiEncoding >>"))

    for i, stream in enumerate(page_streams):
        pid = 5 + 2 * i
        cid = 6 + 2 * i
        page_dict = (
            f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 {_PDF_PAGE_W:.0f} {_PDF_PAGE_H:.0f}] "
            f"/Resources << /Font << /F1 3 0 R /F2 4 0 R >> >> /Contents {cid} 0 R >>"
        ).encode("ascii")
        content_obj = (
            f"<< /Length {len(stream)} >>\nstream\n".encode("ascii") + stream + b"endstream"
        )
        objs.append((pid, page_dict))
        objs.append((cid, content_obj))

    buf = bytearray(b"%PDF-1.4\n%\xE2\xE3\xCF\xD3\n")
    offsets: dict[int, int] = {}
    for oid, body in objs:
        offsets[oid] = len(buf)
        buf.extend(f"{oid} 0 obj\n".encode("ascii"))
        buf.extend(body)
        buf.extend(b"\nendobj\n")

    xref_pos = len(buf)
    max_id = max(offsets.keys())
    buf.extend(f"xref\n0 {max_id + 1}\n".encode("ascii"))
    buf.extend(b"0000000000 65535 f \n")
    for oid in range(1, max_id + 1):
        buf.extend(f"{offsets[oid]:010d} 00000 n \n".encode("ascii"))
    buf.extend(
        f"trailer\n<< /Size {max_id + 1} /Root 1 0 R >>\nstartxref\n{xref_pos}\n%%EOF\n".encode("ascii")
    )
    return bytes(buf)


def export_sheet_pdf(
    staves: Sequence[StaffExportSpec],
    *,
    title: str = "Super Studio Score",
    bpm: float = 120.0,
    key: str = "C major",
    time_sig: str = "4/4",
) -> bytes:
    """Render one or more staves into a crisp, zero-dependency multi-page A4 Vector PDF."""
    engraved = _engrave_specs(staves, key=key, time_sig=time_sig)
    total_bars = max(len(eng.measures) for _sp, eng in engraved)

    # Expand grand staves into 2 visual sub-staves
    visual_rows: list[tuple[str, EngravedStaff, int, str]] = []
    for sp, eng in engraved:
        if eng.clef == "grand":
            visual_rows.append((sp.name, eng, 0, "treble"))
            visual_rows.append(("", eng, 1, "bass"))
        else:
            visual_rows.append((sp.name, eng, 0, eng.clef))

    bars_per_sys = 4
    staff_pitch_h = 66.0  # vertical spacing between staves inside one system
    sys_h = max(72.0, len(visual_rows) * staff_pitch_h + 24.0)

    pages: list[_PdfPageCanvas] = []
    cur_page = _PdfPageCanvas()
    pages.append(cur_page)

    # Page 1 Header
    cur_page.fill_rgb(0.08, 0.10, 0.14)
    cur_page.text(_PDF_MARGIN_X, _PDF_PAGE_H - 52.0, title or "Super Studio Score", size=18.0, bold=True)
    sub_hdr = f"{key}  |  {float(bpm):g} BPM  |  {time_sig}  |  Super Studio"
    cur_page.fill_rgb(0.35, 0.39, 0.45)
    cur_page.text(_PDF_MARGIN_X, _PDF_PAGE_H - 68.0, sub_hdr, size=9.5, bold=False)

    y_cursor = _PDF_PAGE_H - 118.0
    content_x0 = _PDF_MARGIN_X + 18.0
    content_w = _PDF_PAGE_W - _PDF_MARGIN_X - content_x0

    for sys_start in range(0, total_bars, bars_per_sys):
        if y_cursor - sys_h < 52.0:
            cur_page = _PdfPageCanvas()
            pages.append(cur_page)
            cur_page.fill_rgb(0.42, 0.46, 0.52)
            cur_page.text(_PDF_MARGIN_X, _PDF_PAGE_H - 36.0, f"{title or 'Super Studio Score'} (p. {len(pages)})", size=8.5)
            y_cursor = _PDF_PAGE_H - 82.0

        sys_bars = min(bars_per_sys, total_bars - sys_start)
        max_fifths = max(
            abs((eng.measures[sys_start].key_info.fifths if sys_start < len(eng.measures) and eng.measures[sys_start].key_info is not None else eng.key_info.fifths))
            for _sp, eng in engraved
        )
        header_w = (30.0 + max_fifths * 5.0 + 20.0) if sys_start == 0 else (26.0 + max_fifths * 5.0 + 8.0)
        meas_w = (content_w - header_w) / float(bars_per_sys)

        # System left bracket connecting multi-staff systems
        if len(visual_rows) > 1:
            top_y = y_cursor + 4.0 * _PDF_LINE_GAP
            bot_y = y_cursor - (len(visual_rows) - 1) * staff_pitch_h
            cur_page.stroke_rgb(0.10, 0.12, 0.16)
            cur_page.line_width(1.6)
            cur_page.line(content_x0 - 4.0, bot_y, content_x0 - 4.0, top_y)
            cur_page.line(content_x0 - 4.0, top_y, content_x0 + 1.0, top_y + 2.0)
            cur_page.line(content_x0 - 4.0, bot_y, content_x0 + 1.0, bot_y - 2.0)

        for r_idx, (r_label, eng, sub_s, clef_s) in enumerate(visual_rows):
            y_bot = y_cursor - r_idx * staff_pitch_h
            x_end = content_x0 + header_w + sys_bars * meas_w

            # Staff label above left edge
            if r_label:
                cur_page.fill_rgb(0.20, 0.24, 0.30)
                cur_page.text(content_x0, y_bot + 30.0, r_label[:26], size=8.5, bold=True)

            # 5 staff lines
            cur_page.stroke_rgb(0.28, 0.31, 0.36)
            cur_page.line_width(0.6)
            for li in range(5):
                ly = y_bot + li * _PDF_LINE_GAP
                cur_page.line(content_x0, ly, x_end, ly)

            # Left barline + clef + key signature + (time sig on system 0)
            cur_page.stroke_rgb(0.10, 0.12, 0.16)
            cur_page.line_width(0.9)
            cur_page.line(content_x0, y_bot, content_x0, y_bot + 4.0 * _PDF_LINE_GAP)
            _draw_pdf_clef(cur_page, clef_s, content_x0 + 3.0, y_bot)

            ks_x = content_x0 + 21.0
            sys_ki = (
                eng.measures[sys_start].key_info
                if (sys_start < len(eng.measures) and eng.measures[sys_start].key_info is not None)
                else eng.key_info
            )
            ks_sym = "#" if sys_ki.fifths > 0 else "b"
            for stp in sys_ki.signature_steps(clef_s):
                cur_page.fill_rgb(0.12, 0.14, 0.18)
                cur_page.text(ks_x, y_bot + stp * _PDF_STEP_H - 3.0, ks_sym, size=8.0, bold=True)
                ks_x += 4.5

            if sys_start == 0:
                num, den = parse_time_signature(eng.time_sig)
                tx = max(ks_x + 2.0, content_x0 + header_w - 15.0)
                cur_page.fill_rgb(0.10, 0.12, 0.16)
                cur_page.text(tx, y_bot + 13.5, str(num), size=10.5, bold=True)
                cur_page.text(tx, y_bot + 2.0, str(den), size=10.5, bold=True)

            # Measures in this system
            for bi in range(sys_bars):
                m_idx = sys_start + bi
                mx0 = content_x0 + header_w + bi * meas_w
                mx1 = mx0 + meas_w

                # Bar number on top staff
                if r_idx == 0 and bi == 0 and m_idx > 0:
                    cur_page.fill_rgb(0.45, 0.48, 0.54)
                    cur_page.text(mx0 + 1.0, y_bot + 28.0, str(m_idx + 1), size=7.5)

                # Closing barline (double final barline on last bar!)
                cur_page.stroke_rgb(0.12, 0.14, 0.18)
                if m_idx == total_bars - 1:
                    cur_page.line_width(0.75)
                    cur_page.line(mx1 - 3.2, y_bot, mx1 - 3.2, y_bot + 4.0 * _PDF_LINE_GAP)
                    cur_page.line_width(2.2)
                    cur_page.line(mx1 - 0.8, y_bot, mx1 - 0.8, y_bot + 4.0 * _PDF_LINE_GAP)
                else:
                    cur_page.line_width(0.8)
                    cur_page.line(mx1, y_bot, mx1, y_bot + 4.0 * _PDF_LINE_GAP)

                if m_idx >= len(eng.measures):
                    continue
                meas: EngravedMeasure = eng.measures[m_idx]
                pad_l = 10.0
                if meas.key_change_from is not None and meas.key_info is not None:
                    if bi > 0:
                        cur_page.stroke_rgb(0.12, 0.14, 0.18)
                        cur_page.line_width(0.75)
                        cur_page.line(mx0 - 2.6, y_bot, mx0 - 2.6, y_bot + 4.0 * _PDF_LINE_GAP)
                        cur_page.line(mx0, y_bot, mx0, y_bot + 4.0 * _PDF_LINE_GAP)
                        if clef_s != "percussion":
                            ix_k = mx0 + 3.0
                            old_ki = meas.key_change_from
                            new_ki = meas.key_info
                            need_c = (new_ki.fifths == 0 and old_ki.fifths != 0) or (old_ki.fifths * new_ki.fifths < 0)
                            if need_c:
                                for stp in old_ki.signature_steps(clef_s):
                                    cur_page.fill_rgb(0.32, 0.35, 0.40)
                                    cur_page.text(ix_k, y_bot + stp * _PDF_STEP_H - 3.0, "n", size=7.5, bold=True)
                                    ix_k += 4.0
                            nsym = "#" if new_ki.fifths > 0 else "b"
                            for stp in new_ki.signature_steps(clef_s):
                                cur_page.fill_rgb(0.10, 0.12, 0.16)
                                cur_page.text(ix_k, y_bot + stp * _PDF_STEP_H - 3.0, nsym, size=8.0, bold=True)
                                ix_k += 4.2
                            pad_l = max(pad_l, (ix_k - mx0) + 4.0)
                    if r_idx == 0:
                        cur_page.fill_rgb(0.28, 0.22, 0.45)
                        cur_page.text(mx0 + 2.0, y_bot + 29.0, meas.key_info.key, size=7.5, bold=True)
                pad_r = 10.0
                usable_w = max(20.0, meas_w - pad_l - pad_r)
                m_dur = max(0.5, float(meas.dur_beats))

                def _beat_x(b_in_bar: float) -> float:
                    return mx0 + pad_l + max(0.0, min(1.0, b_in_bar / m_dur)) * usable_w

                # Rests
                for rst in meas.rests:
                    if rst.sub_staff != sub_s:
                        continue
                    rx = _beat_x(rst.beat_in_bar)
                    cur_page.fill_rgb(0.25, 0.28, 0.34)
                    if rst.figure == "whole":
                        cur_page.rect_fill(rx - 3.5, y_bot + 15.0, 7.0, 3.0)
                    elif rst.figure == "half":
                        cur_page.rect_fill(rx - 3.5, y_bot + 12.0, 7.0, 3.0)
                    else:
                        sym = "z" if rst.figure == "quarter" else ("/" if rst.figure == "eighth" else "//")
                        cur_page.text(rx - 2.5, y_bot + 9.0, sym, size=9.5, bold=True)

                # Chords & notes
                chord_xy: dict[int, tuple[float, float, int]] = {}
                last_ly_x = -1e9
                for ci, ch in enumerate(meas.chords):
                    if ch.sub_staff != sub_s or not ch.notes:
                        continue
                    cx = _beat_x(ch.beat_in_bar)
                    cur_page.stroke_rgb(0.08, 0.10, 0.14)
                    cur_page.fill_rgb(0.08, 0.10, 0.14)

                    # Ledger lines
                    cur_page.line_width(0.65)
                    for l_stp in ch.ledger_steps:
                        ly = y_bot + l_stp * _PDF_STEP_H
                        cur_page.line(cx - 6.0, ly, cx + 6.0, ly)

                    # Noteheads + accidentals + ties
                    for note in ch.notes:
                        nx = cx + note.head_dx * 5.8
                        ny = y_bot + note.staff_step * _PDF_STEP_H
                        is_filled = note.head_style == "filled"
                        is_x = note.head_style == "x"
                        cur_page.line_width(1.0)
                        cur_page.notehead(nx, ny, 3.6, 2.5, filled=is_filled, is_x=is_x)
                        if ch.dotted:
                            cur_page.notehead(nx + 6.0, ny + (1.5 if note.staff_step % 2 == 0 else 0.0), 1.0, 1.0, filled=True)
                        if note.accidental:
                            cur_page.text(nx - 9.5, ny - 3.0, note.accidental, size=8.0, bold=True)
                        if note.tie_to_next:
                            tx2 = min(mx1 - 2.0, cx + max(10.0, (ch.dur_beats / m_dur) * usable_w * 0.85))
                            cur_page.arc_tie(nx + 3.0, ny - 2.5, tx2, ny - 2.5, -5.0)

                    # Stem
                    if ch.stem_dir != 0:
                        stem_len = 20.0
                        if ch.stem_dir > 0:
                            sx_s = cx + 3.3
                            sy0 = y_bot + ch.min_step * _PDF_STEP_H
                            sy1 = y_bot + ch.max_step * _PDF_STEP_H + stem_len
                        else:
                            sx_s = cx - 3.3
                            sy0 = y_bot + ch.max_step * _PDF_STEP_H
                            sy1 = y_bot + ch.min_step * _PDF_STEP_H - stem_len
                        cur_page.line_width(0.85)
                        cur_page.line(sx_s, sy0, sx_s, sy1)
                        chord_xy[ci] = (sx_s, sy1, ch.stem_dir)
                        # Flag for unbeamed 8th / 16th
                        if ch.beam_group_id is None and ch.figure in ("eighth", "sixteenth"):
                            dy_f = -5.5 if ch.stem_dir > 0 else 5.5
                            cur_page.line_width(1.2)
                            cur_page.line(sx_s, sy1, sx_s + 4.8, sy1 + dy_f)
                            if ch.figure == "sixteenth":
                                cur_page.line(sx_s, sy1 + dy_f * 0.7, sx_s + 4.8, sy1 + dy_f * 1.65)

                    # Lyrics syllable under staff (prevent adjacent syllables from colliding)
                    if ch.syllable:
                        syl_txt = ch.syllable[:14]
                        ly_x = max(cx - 4.0, last_ly_x + 3.0)
                        cur_page.fill_rgb(0.15, 0.22, 0.35)
                        cur_page.text(ly_x, y_bot - 14.0, syl_txt, size=7.2)
                        last_ly_x = ly_x + len(syl_txt) * 4.1

                # Beams
                for bm in meas.beams:
                    if bm.sub_staff != sub_s or len(bm.chord_indices) < 2:
                        continue
                    c_first = chord_xy.get(bm.chord_indices[0])
                    c_last = chord_xy.get(bm.chord_indices[-1])
                    if c_first and c_last:
                        cur_page.stroke_rgb(0.08, 0.10, 0.14)
                        cur_page.line_width(2.2)
                        cur_page.line(c_first[0], c_first[1], c_last[0], c_last[1])
                        if bm.beam_levels >= 2:
                            off_y = -3.4 if bm.stem_dir > 0 else 3.4
                            cur_page.line(c_first[0], c_first[1] + off_y, c_last[0], c_last[1] + off_y)

                # Tuplet brackets (`3`, `5`, `3:2`)
                for tup in meas.tuplets:
                    if tup.sub_staff != sub_s:
                        continue
                    tx0 = _beat_x(tup.start_beat)
                    tx1 = _beat_x(max(tup.start_beat + 0.2, tup.end_beat - 0.1))
                    ty = y_bot + 30.5 if tup.above else y_bot - 10.0
                    cur_page.stroke_rgb(0.32, 0.36, 0.42)
                    cur_page.fill_rgb(0.25, 0.29, 0.35)
                    cur_page.line_width(0.65)
                    cur_page.line(tx0, ty - 2.5, tx0, ty)
                    cur_page.line(tx0, ty, tx1, ty)
                    cur_page.line(tx1, ty, tx1, ty - 2.5)
                    cur_page.text((tx0 + tx1) * 0.5 - 2.5, ty + 1.5, tup.label, size=7.2, bold=True)

        y_cursor -= sys_h + 18.0

    return _assemble_pdf([p.stream_bytes() for p in pages])
