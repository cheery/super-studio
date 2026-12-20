"""Super-Instrument 2.0 Audio Engine (guide synthesis, evaluation, Dual-LoRA, SVS/SVC)."""
from __future__ import annotations

SUPER_INSTRUMENT_INSTRUCTION = (
    "Perform ONLY the single target instrument or voice following the exact pitch and timing of the control guide:"
)

from .eval import (
    compute_finnish_cer,
    measure_chroma_fidelity,
    measure_pitch_fidelity,
    normalize_finnish_text,
)
from .guide_synth import (
    GuideNote,
    bridge_f0_rms_gaps,
    extract_f0_rms,
    f0_rms_to_legato_phrase_notes,
    f0_rms_to_quantized_notes,
    measure_polyphony,
    midi_pitch_to_hz,
    parse_midi_file,
    render_f0_rms_to_guide,
    render_midi_file_to_guide,
    render_notes_to_guide,
)
from .lora_utils import (
    LYRIC_ENCODER_LORA_SUBDIR,
    get_lyric_encoder_lora_dir,
    has_lyric_encoder_lora,
    load_lyric_encoder_lora,
    load_super_lora,
    set_lyric_encoder_lora_scale,
    unload_lyric_encoder_lora,
    unload_super_lora,
)
from .registry import (
    AdapterSpec,
    ResolvedAdapter,
    list_available_adapters,
    load_registry,
    resolve_adapter,
)
from .stem_engine import DEFAULT_STEM_MODEL_REF, StemSynthEngine, resolve_stem_checkpoint
from .svs_engine import DEFAULT_SVS_MODEL_REF, FinnishSVSEngine, resolve_svs_checkpoint

__all__ = [
    "AdapterSpec",
    "DEFAULT_STEM_MODEL_REF",
    "DEFAULT_SVS_MODEL_REF",
    "FinnishSVSEngine",
    "StemSynthEngine",
    "GuideNote",
    "LYRIC_ENCODER_LORA_SUBDIR",
    "ResolvedAdapter",
    "SUPER_INSTRUMENT_INSTRUCTION",
    "bridge_f0_rms_gaps",
    "compute_finnish_cer",
    "extract_f0_rms",
    "f0_rms_to_legato_phrase_notes",
    "f0_rms_to_quantized_notes",
    "get_lyric_encoder_lora_dir",
    "has_lyric_encoder_lora",
    "list_available_adapters",
    "load_lyric_encoder_lora",
    "load_registry",
    "load_super_lora",
    "measure_chroma_fidelity",
    "measure_pitch_fidelity",
    "measure_polyphony",
    "midi_pitch_to_hz",
    "normalize_finnish_text",
    "parse_midi_file",
    "render_f0_rms_to_guide",
    "render_midi_file_to_guide",
    "render_notes_to_guide",
    "resolve_adapter",
    "resolve_stem_checkpoint",
    "resolve_svs_checkpoint",
    "set_lyric_encoder_lora_scale",
    "unload_lyric_encoder_lora",
    "unload_super_lora",
]
