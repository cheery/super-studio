#!/usr/bin/env python3
"""Standalone Reaper `.rpp` -> Standard MIDI (`.mid`) extractor & backup scanner.

Pure Python stdlib (zero dependencies, does NOT require Reaper installed).
Reads plain-text `.rpp` project files, extracts all inline `<SOURCE MIDI>` tracks
(including looped items, `SOFFS` source offsets, `<SOURCE SECTION>` wrappers,
project `TEMPO`, time signature, and `<TEMPOENVEX>` tempo maps), and writes
clean Standard MIDI Type-1 `.mid` files ready for direct import into Super Studio
(`import.midi` or drag-and-drop).

Usage:
    # Inspect a single .rpp or scan an entire backup folder recursively
    python3 tools/rpp_to_midi.py --inspect ~/old-reaper-backups/

    # Export one multi-track .mid from a single .rpp
    python3 tools/rpp_to_midi.py song.rpp -o song.mid

    # Export one .mid per MIDI track (`--split`)
    python3 tools/rpp_to_midi.py song.rpp --split -o out_dir/

    # Batch-extract all .rpp files in a backup directory
    python3 tools/rpp_to_midi.py ~/old-reaper-backups/ -o ~/extracted_midi/
"""
from __future__ import annotations

import argparse
from dataclasses import asdict, dataclass, field
import json
import math
from pathlib import Path
import re
import struct
import sys
from typing import Any

_FINNISH_TRANS = str.maketrans({
    "ä": "a", "ö": "o", "å": "a",
    "Ä": "a", "Ö": "o", "Å": "a",
})
_SLUG_RE = re.compile(r"[^a-zA-Z0-9_-]+")


def _safe_stem(raw: str, fallback: str = "track") -> str:
    s = str(raw or "").strip().translate(_FINNISH_TRANS)
    s = _SLUG_RE.sub("_", s).strip("_")
    return s[:64] if s else fallback


def tokenize_rpp_line(line: str) -> list[str]:
    """Tokenize a single Reaper `.rpp` line honoring `"..."`, `'...'`, and `` `...` `` quotes."""
    tokens: list[str] = []
    n = len(line)
    i = 0
    while i < n:
        while i < n and line[i] in " \t\r\n":
            i += 1
        if i >= n:
            break
        ch = line[i]
        if ch in ('"', "'", "`"):
            q = ch
            i += 1
            start = i
            while i < n and line[i] != q:
                i += 1
            tokens.append(line[start:i])
            if i < n:
                i += 1
        else:
            start = i
            while i < n and line[i] not in " \t\r\n":
                i += 1
            tokens.append(line[start:i])
    return tokens


@dataclass
class RppChunk:
    tag: str
    args: list[str] = field(default_factory=list)
    props: list[tuple[str, list[str]]] = field(default_factory=list)
    children: list["RppChunk"] = field(default_factory=list)

    def get_prop(self, name: str) -> list[str] | None:
        for k, vals in self.props:
            if k == name:
                return vals
        return None

    def iter_children(self, tag: str) -> list["RppChunk"]:
        return [c for c in self.children if c.tag == tag]


def parse_rpp_tree(text: str) -> RppChunk:
    """Parse plain-text Reaper `.rpp` content into a nested `RppChunk` tree."""
    root = RppChunk(tag="ROOT")
    stack: list[RppChunk] = [root]
    for raw_line in text.splitlines():
        s = raw_line.strip()
        if not s:
            continue
        if s == ">":
            if len(stack) > 1:
                stack.pop()
            continue
        if s.startswith("<"):
            toks = tokenize_rpp_line(s[1:])
            if not toks:
                continue
            ch = RppChunk(tag=toks[0], args=toks[1:])
            stack[-1].children.append(ch)
            stack.append(ch)
            continue
        toks = tokenize_rpp_line(s)
        if toks:
            stack[-1].props.append((toks[0], toks[1:]))
    # Return top REAPER_PROJECT chunk if present
    for ch in root.children:
        if ch.tag == "REAPER_PROJECT":
            return ch
    return root


@dataclass(frozen=True)
class TempoPoint:
    time_sec: float
    bpm: float
    linear: bool = False
    ts_num: int | None = None
    ts_den: int | None = None


class TempoMap:
    """Piecewise tempo map converting Reaper seconds <-> quarter notes (beats)."""

    def __init__(self, base_bpm: float, points: list[TempoPoint] | None = None) -> None:
        self.base_bpm = max(10.0, float(base_bpm))
        pts = sorted(points or (), key=lambda p: p.time_sec)
        if not pts:
            self.points = [TempoPoint(0.0, self.base_bpm, False)]
        else:
            if pts[0].time_sec > 1e-6:
                pts.insert(0, TempoPoint(0.0, self.base_bpm, False))
            self.points = pts
        # Precompute cumulative quarter-note offset at each tempo point
        self.qn_at: list[float] = [0.0]
        for i in range(1, len(self.points)):
            p0 = self.points[i - 1]
            p1 = self.points[i]
            dt = max(0.0, p1.time_sec - p0.time_sec)
            avg_bpm = 0.5 * (p0.bpm + p1.bpm) if p0.linear else p0.bpm
            self.qn_at.append(self.qn_at[-1] + dt * avg_bpm / 60.0)

    def sec_to_qn(self, sec: float) -> float:
        t = float(sec)
        if t <= 0.0:
            return 0.0
        # Locate last point <= t
        idx = 0
        for i, p in enumerate(self.points):
            if p.time_sec <= t + 1e-9:
                idx = i
            else:
                break
        p0 = self.points[idx]
        dt = max(0.0, t - p0.time_sec)
        if p0.linear and idx + 1 < len(self.points):
            p1 = self.points[idx + 1]
            span = max(1e-9, p1.time_sec - p0.time_sec)
            frac = min(1.0, dt / span)
            bpm_t = p0.bpm + (p1.bpm - p0.bpm) * frac
            return self.qn_at[idx] + dt * 0.5 * (p0.bpm + bpm_t) / 60.0
        return self.qn_at[idx] + dt * p0.bpm / 60.0

    def bpm_at(self, sec: float) -> float:
        t = max(0.0, float(sec))
        bpm = self.points[0].bpm
        for p in self.points:
            if p.time_sec <= t + 1e-9:
                bpm = p.bpm
            else:
                break
        return bpm


@dataclass(frozen=True)
class ExtractedNote:
    start_qn: float
    end_qn: float
    pitch: int
    velocity: int
    channel: int = 0


@dataclass(frozen=True)
class ExtractedTrack:
    index: int
    name: str
    muted: bool
    notes: tuple[ExtractedNote, ...]
    item_count: int
    external_midi_files: tuple[str, ...] = ()

    @property
    def note_count(self) -> int:
        return len(self.notes)


@dataclass(frozen=True)
class ExtractedProject:
    path: str
    bpm: float
    time_sig_num: int
    time_sig_den: int
    tempo_points: tuple[TempoPoint, ...]
    tracks: tuple[ExtractedTrack, ...]

    @property
    def time_sig(self) -> str:
        return f"{self.time_sig_num}/{self.time_sig_den}"

    @property
    def total_notes(self) -> int:
        return sum(t.note_count for t in self.tracks)


def _find_midi_sources(chunk: RppChunk) -> list[RppChunk]:
    """Find `<SOURCE MIDI>` chunks directly under `<ITEM>` or wrapped in `<SOURCE SECTION>`."""
    found: list[RppChunk] = []
    for ch in chunk.children:
        if ch.tag == "SOURCE":
            kind = (ch.args[0].upper() if ch.args else "")
            if kind == "MIDI":
                found.append(ch)
            elif kind == "SECTION":
                found.extend(_find_midi_sources(ch))
    return found


def _parse_midi_source_notes(
    src_chunk: RppChunk,
    *,
    include_muted_notes: bool = False,
) -> tuple[list[ExtractedNote], float, list[str]]:
    """Parse inline Reaper `<SOURCE MIDI>` hex events into `(notes, source_len_qn, external_files)`."""
    ext_files: list[str] = []
    fp = src_chunk.get_prop("FILE")
    if fp and fp[0]:
        ext_files.append(fp[0])

    ppq = 960.0
    hd = src_chunk.get_prop("HASDATA")
    if hd and len(hd) >= 2:
        try:
            ppq = max(24.0, float(hd[1]))
        except ValueError:
            ppq = 960.0

    cur_tick = 0
    # Active notes keyed by `(channel, pitch)` -> list of `(start_tick, velocity)`
    active: dict[tuple[int, int], list[tuple[int, int]]] = {}
    notes: list[ExtractedNote] = []

    for prop_k, vals in src_chunk.props:
        if prop_k not in ("E", "e", "Em", "em", "X", "x", "Xm", "xm"):
            continue
        if not vals:
            continue
        try:
            delta = int(vals[0])
        except ValueError:
            continue
        cur_tick += max(0, delta)

        # Skip SysEx/Meta (`X`/`x`) and muted events (`Em`/`em`) unless explicitly included
        if prop_k[0] in ("X", "x"):
            continue
        if len(prop_k) > 1 and prop_k[1] == "m" and not include_muted_notes:
            continue
        if len(vals) < 3:
            continue
        try:
            status = int(vals[1], 16)
            d1 = int(vals[2], 16)
            d2 = int(vals[3], 16) if len(vals) >= 4 else 0
        except ValueError:
            continue

        msg_type = status & 0xF0
        ch = status & 0x0F
        if msg_type == 0x90 and d2 > 0:
            active.setdefault((ch, d1 & 0x7F), []).append((cur_tick, max(1, min(127, d2))))
        elif msg_type == 0x80 or (msg_type == 0x90 and d2 == 0):
            key = (ch, d1 & 0x7F)
            stk = active.get(key)
            if stk:
                st_tick, vel = stk.pop(0)
                if cur_tick > st_tick:
                    notes.append(
                        ExtractedNote(
                            start_qn=st_tick / ppq,
                            end_qn=cur_tick / ppq,
                            pitch=d1 & 0x7F,
                            velocity=vel,
                            channel=ch,
                        )
                    )

    src_len_qn = max(0.0, cur_tick / ppq)
    # Close any unclosed dangling notes cleanly at source end
    for (ch, pitch), stk in active.items():
        for st_tick, vel in stk:
            st_qn = st_tick / ppq
            end_qn = max(st_qn + 0.125, src_len_qn)
            notes.append(ExtractedNote(start_qn=st_qn, end_qn=end_qn, pitch=pitch, velocity=vel, channel=ch))

    notes.sort(key=lambda n: (n.start_qn, n.pitch))
    return notes, src_len_qn, ext_files


def _tile_item_notes(
    src_notes: list[ExtractedNote],
    src_len_qn: float,
    *,
    item_start_qn: float,
    item_dur_qn: float,
    soffs_qn: float,
    loop: bool,
    playrate: float,
) -> list[ExtractedNote]:
    """Place, trim, and (when `loop=True`) tile source notes onto the project timeline."""
    if not src_notes or item_dur_qn <= 1e-5:
        return []
    rate = max(0.05, float(playrate))
    # Window in source QN coordinates
    win_start = max(0.0, float(soffs_qn))
    win_dur = item_dur_qn * rate
    win_end = win_start + win_dur
    out: list[ExtractedNote] = []

    if loop and src_len_qn > 1e-3:
        first_rep = int(math.floor(win_start / src_len_qn))
        last_rep = int(math.ceil(win_end / src_len_qn))
        # Safety cap against corrupted tiny loop sources
        last_rep = min(last_rep, first_rep + 2048)
        for rep in range(first_rep, last_rep + 1):
            base = rep * src_len_qn
            for nt in src_notes:
                s = base + nt.start_qn
                e = base + nt.end_qn
                if e <= win_start + 1e-6 or s >= win_end - 1e-6:
                    continue
                cs = max(s, win_start)
                ce = min(e, win_end)
                if ce - cs <= 1e-4:
                    continue
                out.append(
                    ExtractedNote(
                        start_qn=item_start_qn + (cs - win_start) / rate,
                        end_qn=item_start_qn + (ce - win_start) / rate,
                        pitch=nt.pitch,
                        velocity=nt.velocity,
                        channel=nt.channel,
                    )
                )
    else:
        for nt in src_notes:
            s = nt.start_qn
            e = nt.end_qn
            if e <= win_start + 1e-6 or s >= win_end - 1e-6:
                continue
            cs = max(s, win_start)
            ce = min(e, win_end)
            if ce - cs <= 1e-4:
                continue
            out.append(
                ExtractedNote(
                    start_qn=item_start_qn + (cs - win_start) / rate,
                    end_qn=item_start_qn + (ce - win_start) / rate,
                    pitch=nt.pitch,
                    velocity=nt.velocity,
                    channel=nt.channel,
                )
            )
    return out


def extract_rpp_project(
    rpp_path: Path,
    *,
    include_muted_tracks: bool = True,
    include_muted_items: bool = False,
    include_muted_notes: bool = False,
) -> ExtractedProject:
    """Parse a Reaper `.rpp` file and extract tempo, time signature, and all MIDI tracks."""
    text = rpp_path.read_text(encoding="utf-8", errors="replace")
    proj = parse_rpp_tree(text)

    # 1. Base TEMPO & Time Signature
    bpm = 120.0
    ts_num, ts_den = 4, 4
    tp_prop = proj.get_prop("TEMPO")
    if tp_prop:
        try:
            bpm = max(10.0, float(tp_prop[0]))
            if len(tp_prop) >= 3:
                ts_num = max(1, int(tp_prop[1]))
                ts_den = max(1, int(tp_prop[2]))
        except ValueError:
            pass

    # 2. Optional <TEMPOENVEX> tempo / meter markers
    tempo_pts: list[TempoPoint] = []
    for env in proj.iter_children("TEMPOENVEX"):
        for pk, pvals in env.props:
            if pk != "PT" or len(pvals) < 3:
                continue
            try:
                t_sec = float(pvals[0])
                p_bpm = max(10.0, float(pvals[1]))
                shape = int(pvals[2])
                pt_num: int | None = None
                pt_den: int | None = None
                if len(pvals) >= 4:
                    packed = int(pvals[3])
                    if packed > 0:
                        cand_num = packed & 0xFFFF
                        cand_den = (packed >> 16) & 0xFFFF
                        if 1 <= cand_num <= 64 and cand_den in (1, 2, 4, 8, 16, 32):
                            pt_num, pt_den = cand_num, cand_den
                tempo_pts.append(TempoPoint(t_sec, p_bpm, linear=(shape == 0), ts_num=pt_num, ts_den=pt_den))
            except ValueError:
                continue
    tmap = TempoMap(bpm, tempo_pts)
    if tempo_pts:
        bpm = tmap.points[0].bpm
        if tmap.points[0].ts_num and tmap.points[0].ts_den:
            ts_num, ts_den = tmap.points[0].ts_num, tmap.points[0].ts_den

    # 3. Extract all MIDI tracks
    extracted_tracks: list[ExtractedTrack] = []
    for tr_idx, tr in enumerate(proj.iter_children("TRACK"), start=1):
        nm_prop = tr.get_prop("NAME")
        tr_name = (nm_prop[0].strip() if nm_prop and nm_prop[0].strip() else f"Track {tr_idx}")
        ms_prop = tr.get_prop("MUTESOLO")
        tr_muted = bool(ms_prop and ms_prop[0] == "1")
        if tr_muted and not include_muted_tracks:
            continue

        tr_notes: list[ExtractedNote] = []
        ext_files: list[str] = []
        midi_items = 0

        for item in tr.iter_children("ITEM"):
            mute_prop = item.get_prop("MUTE")
            if mute_prop and mute_prop[0] == "1" and not include_muted_items:
                continue
            sources = _find_midi_sources(item)
            if not sources:
                continue
            midi_items += 1
            pos_s = float((item.get_prop("POSITION") or ["0"])[0])
            len_s = float((item.get_prop("LENGTH") or ["0"])[0])
            soffs_s = float((item.get_prop("SOFFS") or ["0"])[0])
            loop_prop = item.get_prop("LOOP")
            is_loop = True if loop_prop is None else (loop_prop[0] != "0")
            pr_prop = item.get_prop("PLAYRATE")
            playrate = float(pr_prop[0]) if (pr_prop and pr_prop[0]) else 1.0

            item_start_qn = tmap.sec_to_qn(pos_s)
            item_end_qn = tmap.sec_to_qn(pos_s + max(0.0, len_s))
            item_dur_qn = max(0.0, item_end_qn - item_start_qn)
            soffs_qn = max(0.0, soffs_s * tmap.bpm_at(pos_s) / 60.0)

            for src in sources:
                s_notes, s_len_qn, s_ext = _parse_midi_source_notes(src, include_muted_notes=include_muted_notes)
                ext_files.extend(s_ext)
                tr_notes.extend(
                    _tile_item_notes(
                        s_notes,
                        s_len_qn,
                        item_start_qn=item_start_qn,
                        item_dur_qn=item_dur_qn,
                        soffs_qn=soffs_qn,
                        loop=is_loop,
                        playrate=playrate,
                    )
                )

        if tr_notes or ext_files:
            tr_notes.sort(key=lambda n: (n.start_qn, n.pitch))
            extracted_tracks.append(
                ExtractedTrack(
                    index=tr_idx,
                    name=tr_name,
                    muted=tr_muted,
                    notes=tuple(tr_notes),
                    item_count=midi_items,
                    external_midi_files=tuple(sorted(set(ext_files))),
                )
            )

    return ExtractedProject(
        path=str(rpp_path),
        bpm=round(bpm, 3),
        time_sig_num=ts_num,
        time_sig_den=ts_den,
        tempo_points=tuple(tmap.points),
        tracks=tuple(extracted_tracks),
    )


# ── Pure-Stdlib Standard MIDI File (SMF Type 1) Writer ───────────────────────


def _vlq(value: int) -> bytes:
    v = max(0, int(value))
    buf = [v & 0x7F]
    v >>= 7
    while v:
        buf.append((v & 0x7F) | 0x80)
        v >>= 7
    buf.reverse()
    return bytes(buf)


def _meta_event(meta_type: int, payload: bytes) -> bytes:
    return bytes([0xFF, meta_type & 0x7F]) + _vlq(len(payload)) + payload


def _encode_track_chunk(events: list[tuple[int, int, bytes]]) -> bytes:
    """Encode `(tick, sort_priority, raw_event_bytes)` into an `MTrk` chunk."""
    events_sorted = sorted(events, key=lambda e: (e[0], e[1]))
    body = bytearray()
    last_tick = 0
    for tick, _prio, raw in events_sorted:
        delta = max(0, tick - last_tick)
        body.extend(_vlq(delta))
        body.extend(raw)
        last_tick = tick
    body.extend(_vlq(0))
    body.extend(b"\xFF\x2F\x00")  # End of Track
    return b"MTrk" + struct.pack(">I", len(body)) + bytes(body)


def write_smf_type1(
    out_path: Path,
    *,
    bpm: float,
    time_sig_num: int,
    time_sig_den: int,
    tracks: list[ExtractedTrack],
    tempo_points: tuple[TempoPoint, ...] = (),
    ppq: int = 480,
) -> Path:
    """Write a clean Standard MIDI Type-1 `.mid` file directly compatible with Super Studio."""
    out_path.parent.mkdir(parents=True, exist_ok=True)
    den_pow = int(round(math.log2(max(1, time_sig_den))))
    tmap = TempoMap(bpm, list(tempo_points))

    # Track 0: Tempo & Time Signature meta track
    meta_events: list[tuple[int, int, bytes]] = [
        (0, 0, _meta_event(0x58, bytes([time_sig_num & 0xFF, den_pow & 0xFF, 24, 8]))),
        (0, 1, _meta_event(0x51, int(round(60_000_000.0 / max(10.0, bpm))).to_bytes(3, "big"))),
    ]
    for pt in tempo_points:
        tick = int(round(tmap.sec_to_qn(pt.time_sec) * ppq))
        if tick > 0:
            us_per_qn = int(round(60_000_000.0 / max(10.0, pt.bpm)))
            meta_events.append((tick, 1, _meta_event(0x51, us_per_qn.to_bytes(3, "big"))))
            if pt.ts_num and pt.ts_den:
                dp = int(round(math.log2(max(1, pt.ts_den))))
                meta_events.append((tick, 0, _meta_event(0x58, bytes([pt.ts_num & 0xFF, dp & 0xFF, 24, 8]))))

    chunks: list[bytes] = [_encode_track_chunk(meta_events)]

    for tr in tracks:
        evs: list[tuple[int, int, bytes]] = [
            (0, 0, _meta_event(0x03, tr.name.encode("utf-8", errors="replace"))),
        ]
        for nt in tr.notes:
            t0 = max(0, int(round(nt.start_qn * ppq)))
            t1 = max(t0 + 1, int(round(nt.end_qn * ppq)))
            ch = nt.channel & 0x0F
            p = nt.pitch & 0x7F
            v = max(1, min(127, nt.velocity))
            evs.append((t0, 2, bytes([0x90 | ch, p, v])))
            evs.append((t1, 1, bytes([0x80 | ch, p, 0])))  # Note Off sorts before same-tick Note On
        chunks.append(_encode_track_chunk(evs))

    header = b"MThd" + struct.pack(">IHHH", 6, 1, len(chunks), ppq)
    out_path.write_bytes(header + b"".join(chunks))
    return out_path


def find_rpp_files(target: Path) -> list[Path]:
    """Return a single `.rpp` file or recursively find all `.rpp` files under a directory."""
    p = target.expanduser().resolve()
    if p.is_file():
        return [p]
    if p.is_dir():
        return sorted(
            f for f in p.rglob("*")
            if f.is_file() and f.suffix.lower() == ".rpp" and not any(part.startswith(".") for part in f.parts)
        )
    raise FileNotFoundError(f"Path not found: {target}")


def format_inspection_report(projects: list[ExtractedProject]) -> str:
    lines: list[str] = []
    with_midi = [p for p in projects if p.total_notes > 0]
    lines.append(f"=== REAPER .RPP MIDI SCAN: {len(with_midi)}/{len(projects)} projektissa MIDI-raitoja ===")
    if not projects:
        lines.append("  (Ei .rpp-tiedostoja löytynyt)")
        return "\n".join(lines)
    lines.append(f"  {'Tiedosto':<34} {'BPM':>6} {'Tahti':<6} {'Raidat':>6} {'Nuotit':>7}  MIDI-raidat")
    lines.append("  " + "-" * 100)
    for proj in projects:
        fname = Path(proj.path).name
        tr_names = ", ".join(
            f"{t.name} ({t.note_count}{', M' if t.muted else ''})" for t in proj.tracks if t.note_count > 0
        ) or "—"
        lines.append(
            f"  {fname[:34]:<34} {proj.bpm:>6.1f} {proj.time_sig:<6} "
            f"{sum(1 for t in proj.tracks if t.note_count > 0):>6d} {proj.total_notes:>7d}  {tr_names}"
        )
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        description="Extract Standard MIDI (.mid) tracks directly from Reaper .rpp files without Reaper."
    )
    ap.add_argument("input", type=Path, help="Path to a .rpp file or a folder containing .rpp backup projects")
    ap.add_argument("-o", "--output", type=Path, default=None, help="Output .mid file (single .rpp) or output directory")
    ap.add_argument("--inspect", action="store_true", help="Only scan & report MIDI tracks without writing files")
    ap.add_argument("--split", action="store_true", help="Write one separate .mid file per MIDI track")
    ap.add_argument("--skip-muted", action="store_true", help="Skip muted Reaper tracks")
    ap.add_argument("--include-muted-items", action="store_true", help="Include muted MIDI items")
    ap.add_argument("--json", action="store_true", help="Emit JSON summary (with --inspect)")
    args = ap.parse_args(argv)

    rpp_files = find_rpp_files(args.input)
    projects = [
        extract_rpp_project(
            f,
            include_muted_tracks=not args.skip_muted,
            include_muted_items=args.include_muted_items,
        )
        for f in rpp_files
    ]

    if args.inspect:
        if args.json:
            payload = [
                {
                    "path": p.path,
                    "bpm": p.bpm,
                    "time_sig": p.time_sig,
                    "total_notes": p.total_notes,
                    "tracks": [
                        {"index": t.index, "name": t.name, "muted": t.muted, "note_count": t.note_count, "items": t.item_count}
                        for t in p.tracks
                    ],
                }
                for p in projects
            ]
            print(json.dumps(payload, indent=2, ensure_ascii=False))
        else:
            print(format_inspection_report(projects))
        return 0

    written: list[Path] = []
    single_file_mode = (len(projects) == 1 and not args.split)
    for proj in projects:
        midi_tracks = [t for t in proj.tracks if t.note_count > 0]
        if not midi_tracks:
            continue
        rpp_p = Path(proj.path)
        stem = _safe_stem(rpp_p.stem, "reaper_song")
        if single_file_mode:
            out_p = args.output.expanduser().resolve() if args.output else rpp_p.with_suffix(".mid")
            if out_p.is_dir():
                out_p = out_p / f"{stem}.mid"
            write_smf_type1(
                out_p,
                bpm=proj.bpm,
                time_sig_num=proj.time_sig_num,
                time_sig_den=proj.time_sig_den,
                tracks=midi_tracks,
                tempo_points=proj.tempo_points,
            )
            written.append(out_p)
        elif args.split:
            base_dir = args.output.expanduser().resolve() if args.output else (rpp_p.parent / f"{stem}_midi")
            if len(projects) > 1:
                base_dir = base_dir / stem
            for idx, tr in enumerate(midi_tracks, start=1):
                tr_slug = _safe_stem(tr.name, f"track_{idx}")
                out_p = base_dir / f"{idx:02d}_{tr_slug}.mid"
                write_smf_type1(
                    out_p,
                    bpm=proj.bpm,
                    time_sig_num=proj.time_sig_num,
                    time_sig_den=proj.time_sig_den,
                    tracks=[tr],
                    tempo_points=proj.tempo_points,
                )
                written.append(out_p)
        else:
            out_dir = args.output.expanduser().resolve() if args.output else (args.input.expanduser().resolve() / "extracted_midi")
            out_p = out_dir / f"{stem}.mid"
            write_smf_type1(
                out_p,
                bpm=proj.bpm,
                time_sig_num=proj.time_sig_num,
                time_sig_den=proj.time_sig_den,
                tracks=midi_tracks,
                tempo_points=proj.tempo_points,
            )
            written.append(out_p)

    print(f"Exported {len(written)} MIDI file(s) from {len(projects)} .rpp project(s):")
    for w in written:
        print(f"  -> {w}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
