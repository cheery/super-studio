# Spec 008: Finnish Forced Alignment & F0 Extraction (`WRK-005a`)
- **Status:** approved (`WRK-005a` shipped on `daw-instrument-vol`: 6,915/6,920 OK, 16.33 h, `mean_ok_align_score=0.9425`)

## Problem & Scope

Training a lightweight ~80M Finnish Flow-Matching SVS (`WRK-006`) requires frame-accurate phoneme-level IPA timestamps, word/syllable boundaries, and clean singing/speech F0 contours on our high-bandwidth Finnish corpus (`/vol/finnish_vocal_hq`, 6,920 clips on Modal volume `daw-instrument-vol`). Today that corpus only has raw transcripts (`manifest.jsonl`) and WAV files — no phoneme timestamps, no standardized IPA phoneme vocabulary, and no GPU-extracted F0/UV tracks.

**Scope of `WRK-005a`:**
1. **Pure-Python Alignment & Projection Core (`engine/training/alignment.py`):**
   - Canonical Finnish IPA phoneme inventory & deterministic `vocab.json` builder (`<pad>`, `<sil>`, `<sp>`, plus all Finnish IPA symbols emitted by `engine/finnish.py`, preserving vowel length `ː`, geminates, `ä/ö/y`, and `ŋ`/`ŋː`).
   - Exact character-index mapping from Finnish orthography → romanized `MMS_FA` alignment targets (`a-z`) → canonical IPA phoneme units, guaranteeing `"".join(u.ipa for u in word_to_ipa_units(w)) == word_to_ipa(w)`.
   - CTC character-span projection (`project_char_spans_to_ipa`): merges long-vowel (`aa`/`ää`), geminate (`ss`/`kk`), and velar nasal (`ng`) spans, splits multi-phoneme letters (`x -> k+s`, `z -> t+s`) cleanly, inserts explicit `<sil>` spans for leading/trailing/inter-word pauses, and fills tiny intra-word CTC blank gaps at the midpoint so every clip has a contiguous, monotonic, non-overlapping phoneme timeline covering `[0.0, duration_sec]`.
   - Deterministic Quality Control (`evaluate_alignment_quality`): computes `mean_score`, `min_word_score`, `speech_coverage`, `collapsed_ratio`, `voiced_ratio`, `median_f0_hz`, `p5_f0_hz`, `p95_f0_hz`, and structured `ok` + `reject_reasons` without ever discarding rejected records from `manifest.jsonl`.
2. **Modular Modal GPU Alignment Runner (`engine/training/modal_align.py`):**
   - Uses `torchaudio.pipelines.MMS_FA` (`torchaudio.functional.forced_align` + `merge_tokens`) on `L4` GPU for boundary-accurate forced alignment (zero CTC spike-lag) and `torchfcpe` (100 Hz / `hop_sec = 0.010`, `f0_min = 50 Hz`, `f0_max = 1100 Hz`) for robust singing/speech F0 + voiced/unvoiced extraction.
   - Resumable, sharded execution (`500` clips/shard by default) writing compact `.npz` F0/RMS shards (`f0_shards/f0_shard_NNN.npz`), per-shard JSONL checkpoints, merged `/vol/aligned/finnish_vocal_hq/manifest.jsonl`, `vocab.json`, and `summary.json`.
   - Supports `--limit N` (e.g. `--limit 10` for a `< $0.05` smoke test) and `--workers K` (parallel Modal `.map()` across shards for full 6,920-clip runs in ~6–10 min wall-clock).

**Explicit Non-Goals:** Stage 5 distillation dataset generation (`WRK-005b`, separate script), SVS model training (`WRK-006`), or modifying `core/` (pure DAG stays untouched).

## Contracts & Invariants

- **ALN-1 (Orthography ↔ IPA Bijection Invariant):**
  - For every Finnish word `w` accepted by `extract_lyric_words`, `"".join(u.ipa for u in word_to_ipa_units(w)) == word_to_ipa(w)`.
  - Every `IpaUnit` carries exact character indices `(char_start, char_end)` into the subword's romanized `MMS_FA` string (`[a-z]+`), with `ä -> a`, `ö -> o`, `å -> o`, `š -> s`, `ž -> z`.
  - Apostrophe/hyphen hiatus forms (`vaa'an`, `linja-auto`) split into separate subwords under the same `word_idx` so `MMS_FA` never collapses triple vowels (`aaa`).
- **ALN-2 (Contiguous Monotonic Timeline Invariant):**
  - `project_char_spans_to_ipa(...)` returns phoneme spans `p[0..M-1]` satisfying:
    - `p[0].start_sec == 0.0` and `abs(p[-1].end_sec - duration_sec) <= 1e-4`
    - Strict monotonicity & zero gaps/overlaps: `p[i].start_sec < p[i].end_sec` and `abs(p[i].end_sec - p[i + 1].start_sec) <= 1e-6` for all `i`.
    - Every emitted `p[i].ipa` exists in `FINNISH_IPA_VOCAB` (`build_finnish_ipa_vocab()`).
- **ALN-3 (Non-Destructive Quality Control):**
  - Every clip is written to `manifest.jsonl` with `quality.ok` (`bool`) and `quality.reject_reasons` (`list[str]`).
  - Default QC thresholds: `mean_score >= 0.25`, `speech_coverage >= 0.15`, `collapsed_ratio <= 0.50`, `voiced_ratio >= 0.15`.
- **ALN-4 (Resumable Sharded Storage on `daw-instrument-vol`):**
  - Output layout under `/vol/aligned/finnish_vocal_hq/` (or `/vol/aligned/finnish_vocal_hq_smoke/` when `--limit > 0`):
    - `shards/shard_NNN.jsonl` + `f0_shards/f0_shard_NNN.npz` (atomic skip when both exist unless `--force`)
    - `manifest.jsonl`, `vocab.json`, `summary.json`
  - Each F0 shard stores `f"{clip_id}__f0"` (`float32`, Hz, `0.0` = unvoiced) and `f"{clip_id}__rms"` (`float32`, `[0, 1]`) at `hop_sec = 0.010` (100 Hz).

## Worked Examples (Graduate Directly into `tests/test_alignment.py`)

- **POS-01 (Finnish Word → MMS_FA Chars & IPA Units):**
  - `"tämä"` → subword `"tama"`, units `[('t','t',0,1), ('æ','ä',1,2), ('m','m',2,3), ('æ','ä',3,4)]`, concat IPA == `"tæmæ"`.
  - `"jäässä"` → subword `"jaassa"`, units `[('j','j',0,1), ('æː','ää',1,3), ('sː','ss',3,5), ('æ','ä',5,6)]`, concat IPA == `"jæːsːæ"`.
  - `"kangas"` → subword `"kangas"`, units `[('k','k',0,1), ('ɑ','a',1,2), ('ŋː','ng',2,4), ('ɑ','a',4,5), ('s','s',5,6)]`, concat IPA == `"kɑŋːɑs"`.
  - `"pankki"` → subword `"pankki"`, units `[('p','p',0,1), ('ɑ','a',1,2), ('ŋ','n',2,3), ('kː','kk',3,5), ('i','i',5,6)]`, concat IPA == `"pɑŋkːi"`.
  - `"vaa'an"` → two subwords `"vaa"` + `"an"` under the same `word_idx`, concat IPA == `"ʋɑːɑn"`.
  - `"taxi"` → `'x'` expands cleanly to `('k','x',2,3)` + `('s','x',2,3)` (sub-split `0/2` and `1/2`), concat IPA == `"tɑksi"`.
- **POS-02 (CTC Char Spans → Contiguous Gap-Free IPA Timeline):**
  - Given synthetic 20 ms character spans for `"kissa jäässä"` over `duration_sec = 2.0`:
    - Leading `[0.0, first_start]` becomes `<sil>`, inter-word pause `>= 0.08s` becomes `<sil>`, trailing `[last_end, 2.0]` becomes `<sil>`.
    - Geminate `sː` merges both `s` character spans (including any internal CTC blank frame); long vowel `æː` merges both `ä` character spans.
    - All spans are strictly contiguous from `0.0` to `2.0`, monotonic, and every IPA token is in `FINNISH_IPA_VOCAB`.
- **POS-03 (QC Pass vs. Reject):**
  - Clean clip (`mean_score=0.72`, `speech_coverage=0.80`, `collapsed_ratio=0.05`, `voiced_ratio=0.58`) → `ok=True, reject_reasons=[]`.
  - Mismatched transcript (`mean_score=0.14`) or silent audio (`voiced_ratio=0.02`) → `ok=False` with explicit machine-readable reason codes (`"low_align_score"`, `"low_voiced_ratio"`).
- **NEG-01 (Empty / Non-Alphabetic Text):**
  - `prepare_alignment_words("[Chorus] !!! 123")` returns `[]`; `project_char_spans_to_ipa` raises `ValueError` on mismatched token/span counts or non-positive duration.
- **NEG-02 (Unknown Vocab Symbol Guard):**
  - `validate_phoneme_timeline(...)` raises `ValueError` if any span has `end_sec <= start_sec`, a gap `> 1e-4`, or an IPA symbol missing from `FINNISH_IPA_VOCAB`.

## Blind Spots

- `MMS_FA` romanizes `ä -> a` and `ö -> o` in its acoustic character head; because Finnish transcripts are known ground truth and vowel quality is 1-to-1 with orthography, boundary timing is preserved, though rare audio-transcript mismatches that swap only `a`/`ä` will not be penalized by `MMS_FA` acoustic score alone (downstream Whisper CER or human spot-check catches transcript typos).
- `MMS_FA` was trained primarily on speech rather than heavily vibrato/melismatic opera singing; for `/vol/finnish_vocal_hq` (speech/audiobook/narration) this is ideal, whereas future distilled singing clips (`WRK-005b`) already know their exact note/syllable timing from the guide MIDI and should be verified against both `MMS_FA` and guide note boundaries.
- Offline unit tests verify the projection, vocab, QC, and `.npz` shard math deterministically using synthetic CTC spans, but cannot validate live `MMS_FA` + `torchfcpe` model weights until the 10-clip Modal smoke test runs.
