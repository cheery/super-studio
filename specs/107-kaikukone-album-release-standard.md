# SPEC-107: Kaikukone Album Release Standard v1 & Reusable Release Builder (`tools/build_album_release.py`)

> **Status:** Active (`WRK-124`)
> **Owner:** Super Studio release pipeline (`tools/build_album_release.py`, `albums/<slug>/`)
> **Goal:** Eliminate per-album copy-pasted `build_master.py` / `build_release.py` boilerplate by standardizing the canonical Kaikukone album folder, manifest schema, archival/streaming audio deliverables, and YouTube release package — while **explicitly preserving visual & editorial variety** across albums.

---

## 1. Design Principle: Standard Frame, Varied Visual Art

Every released Kaikukone album shares the **exact same reliable file frame, loudness hygiene, metadata tagging, and chapter accuracy**, while each album's **visual storytelling stays fresh and unique** via declarative `visual` options in `album_manifest.json` (and custom artwork `cover_art_raw.png` + `youtube_art_raw.png`).

---

## 2. Canonical Directory Frame (`albums/<album_slug>/`)

An album ready for archival and YouTube publication lives at `albums/<album_slug>/` (e.g. `albums/vedenpinta/`, `albums/toinen_elama/`):

### Inputs (authored once per album)
1. **`album_manifest.json`** — single source of truth (schema in §3).
2. **`cover_art_raw.png`** — clean square artwork (no baked-in text, `>= 1024×1024`).
3. **`youtube_art_raw.png`** — clean 16:9 widescreen artwork (no baked-in text, `>= 1280×720`).

### Generated Deliverables (100% reproducible from `tools/build_album_release.py`)
- **`tracks/<01_slug>.wav`** — 48 kHz stereo mastered individual tracks (edge-trimmed, LUFS-targeted, `C¹` soft-limited at `-1.0 dBFS`).
- **`<base_name>.wav`** — continuous sequenced album master (48 kHz stereo with per-track `gap_after_sec`).
- **`<base_name>.flac`** — lossless archival master with embedded `cover.png` and full metadata.
- **`<base_name>.mp3`** — 320 kbps CBR MP3 with embedded `cover.png` (ID3v2.3) and full metadata.
- **`<base_name>.m4a`** — 320 kbps AAC with embedded `cover.png` and MP4 chapter markers.
- **`<base_name>.cue`** — standard CD/archival CUE sheet with `MM:SS:FF` (75 fps) track indices.
- **`album.m3u8`** — relative playlist pointing to `tracks/<slug>.wav`.
- **`tracklist.txt`** — human-readable plain-text tracklist with integrated LUFS, peak dBFS, and timestamps.
- **`tracklist_meta.json`** — machine-readable mastered metrics & exact start/duration timestamps (read by `tools/album_status.py`).
- **`chapters.ffmeta`** — FFMETADATA1 chapter file embedded in `.m4a` and `_YouTube_1080p.mp4`.
- **`cover.png`** — `2000×2000` titled square album cover.
- **`youtube_thumbnail.png`** — `1280×720` YouTube Custom Thumbnail.
- **`<base_name>_YouTube_1080p.mp4`** — `1920×1080`, `24 fps`, H.264 High (`crf 18`, `+faststart`), `48 kHz` `320 kbps` AAC, embedded MP4 chapters.
- **`youtube_release.md`** — copy-paste YouTube Studio release sheet (title, description with `00:00` chapter list, scheduled `release_date`, tags, and absolute deliverable paths).

*(Sketch albums being auditioned prior to finalization continue to live in `albums/sketsialbumi_*` and are distinguished by `tools/album_status.py`.)*

---

## 3. `album_manifest.json` Schema (v1)

```json
{
  "schema_version": 1,
  "artist": "Kaikukone",
  "artist_credit": "Henri",
  "album": "Vedenpinta",
  "subtitle": "8-Bit, huilut & kuvitteellinen kamariorkesteri",
  "status": "scheduled — YouTube-julkaisupaketti (2027-01-15)",
  "year": "2027",
  "release_date": "2027-01-15",
  "base_name": "Kaikukone_-_Vedenpinta",
  "genre": "Experimental Instrumental / Chiptune Chamber Orchestra",
  "youtube": {
    "title": "Kaikukone – Vedenpinta (Koko albumi / 8-Bit, huilut & kuvitteellinen kamariorkesteri)",
    "intro_paragraphs": [
      "..."
    ],
    "production_note": "...",
    "hashtags": ["#Kaikukone", "#Vedenpinta", "..."],
    "tags": ["Kaikukone", "Henri", "Vedenpinta", "..."]
  },
  "visual": {
    "video_layout": "bottom_now_playing_cards",
    "cover_style": "top_centered",
    "thumbnail_style": "bottom_left",
    "thumbnail_pill": "KAIKUKONE  ·  2027",
    "accent_hex": "#F5D08A",
    "secondary_hex": "#93C5FD",
    "glass_hex": "#091324",
    "spectrum": false
  },
  "tracks": [
    {
      "slug": "01_kevainen_aamu",
      "title": "Keväinen aamu",
      "source_wav": "/abs/path/to/master.wav",
      "project_dir": "/home/henri/super-studio-projects/kevainen_aamu",
      "meter": "4/4",
      "bpm": 124,
      "key": "C major",
      "target_lufs": -13.6,
      "gap_after_sec": 2.2,
      "note": "..."
    }
  ]
}
```

### Supported `visual.video_layout` Presets (Creative Variety)
1. **`bottom_now_playing_cards`** — Full unobstructed widescreen artwork with a translucent lower-left "Now Playing" glass card showing track number, title, `meter · BPM · key · duration`, and an N-segment album progress bar (switches cleanly on every chapter boundary; optional subtle bottom-right live spectrum when `spectrum: true`).
2. **`right_tracklist_spectrum`** — Frosted glass panel on the right third displaying the full tracklist with live ASS active-track highlight (`▶`) and a dual-channel `showfreqs` live stereo spectrum at the bottom (classic *Toinen elämä* layout).
3. **`left_tracklist_spectrum`** — Mirror of `right_tracklist_spectrum` placed on the left third so right-anchored artwork subjects remain unobstructed.
4. **`minimal_cinema`** — Clean full-screen cinematic painting with understated bottom-left serif chapter titles and smooth fade-in/out transitions (no heavy card chrome).

### Supported `visual.thumbnail_style` & `visual.cover_style`
- `thumbnail_style`: `"bottom_left"` (keeps right-side subjects open) | `"right_editorial"` (classic right-aligned split with pill badge).
- `cover_style`: `"top_centered"` (gallery framing in upper sky) | `"bottom_left"` (editorial corner lockup).

---

## 4. Audio Source Resolution & Fail-Closed Rules

1. **Source resolution order per track:**
   - Explicit `source_wav` (if file exists and `--force-bounce` is false).
   - Latest valid `mixer.bounce` realization WAV inside `project_dir/studio.json` (when `project_dir` is set and `--force-bounce` is false).
   - Automatic headless bounce via `StudioApp(project_dir)` (`render_track_against_mixer`), cached to `source_wav` if specified.
2. **Loudness & safety:**
   - Every track is edge-trimmed (preserving up to `0.20 s` lead-in and `1.80 s` tail with micro-fades), normalized to `target_lufs` (clamped to `±9.0 dB` sanity bound), and passed through a `C¹`-smooth `tanh` soft-limiter at `-1.0 dBFS` (`ceiling_db=-1.0`) so inter-sample true peaks stay clean across FLAC/MP3/AAC.
3. **Fail-closed validation:**
   - Missing required manifest fields (`artist`, `album`, `base_name`, `year`, non-empty `tracks`), unknown `video_layout` / `thumbnail_style` / `cover_style`, duplicate track slugs, or missing artwork files raise a clear `ValueError` / `FileNotFoundError` before encoding starts.

---

## 5. CLI Interface

```bash
# Validate manifest & inputs (sub-second, no encoding)
python3 tools/build_album_release.py albums/vedenpinta --validate-only

# Build full release package (mastering + archival formats + visuals + 1080p MP4 + youtube_release.md)
python3 tools/build_album_release.py albums/vedenpinta

# Rebuild visuals & YouTube package only (reuse already-mastered tracks & WAV)
python3 tools/build_album_release.py albums/vedenpinta --skip-audio

# Build audio & visuals only (skip 1080p MP4 encode for quick cover/thumbnail iteration)
python3 tools/build_album_release.py albums/vedenpinta --skip-video
```

---

## 6. Worked Examples (`POS` / `NEG`)

- **`POS-01` (Full Standard Build — `bottom_now_playing_cards`):** Running `build_album_release.py` on a valid 2-track test album with `video_layout="bottom_now_playing_cards"` produces `tracks/*.wav`, `<base>.{wav,flac,mp3,m4a,cue}`, `album.m3u8`, `tracklist.txt`, `tracklist_meta.json`, `chapters.ffmeta`, `2000×2000` `cover.png`, `1280×720` `youtube_thumbnail.png`, `youtube_release.md` (with `00:00` chapters + `artist`/`artist_credit`), and a valid `1920×1080` MP4 with embedded chapters.
- **`POS-02` (Visual Variety Across All 4 Layouts):** Rendering visuals with `right_tracklist_spectrum`, `left_tracklist_spectrum`, `bottom_now_playing_cards`, and `minimal_cinema` all succeed cleanly, producing distinct `youtube_bg.png` / `slides/` + `tracklist_overlay.ass` (where applicable) and properly positioned thumbnails (`bottom_left` vs `right_editorial`).
- **`POS-03` (Production Verification — `albums/vedenpinta`):** Running `python3 tools/build_album_release.py albums/vedenpinta` builds the complete `Kaikukone — Vedenpinta` (`2027-01-15`) release package matching `albums/toinen_elama/`'s archival frame while keeping *Vedenpinta*'s serene `bottom_now_playing_cards` artwork layout, and `python3 tools/album_status.py` recognizes `vedenpinta` as a finished 10-track album.
- **`NEG-01` (Fail-Closed Manifest Validation):** Unknown `video_layout`, duplicate track `slug`, missing `album`/`base_name`, or missing artwork raises a descriptive error with zero partial corrupted output.
