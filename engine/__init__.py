"""Super-Instrument 2.0 Audio Engine (guide synthesis, evaluation, Dual-LoRA, SVS/SVC)."""
from __future__ import annotations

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

SUPER_INSTRUMENT_INSTRUCTION = (
    "Generate the solo instrument or vocal track following the exact melody, timing, "
    "and dynamics of the input control audio in the style described by the caption:"
)

__all__ = [
    "AdapterSpec",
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
    "set_lyric_encoder_lora_scale",
    "unload_lyric_encoder_lora",
    "unload_super_lora",
]
