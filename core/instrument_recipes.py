"""Pure-stdlib Instrument & Mixer Routing Recipe Templates (`SPEC-075` / `WRK-077`).

Headless core module (`G06` clean — zero `ui/`, `engine/`, or `torch` imports):
  - `ROUTING_RECIPES`: mixer routing + FX + send presets applied to the Revolver's active Voice.
  - `INSTRUMENT_RECIPES`: full-stack built-in recipes (`voice_spec` + mixer channel + FX + sends).
  - User custom recipe store (`~/.super-studio/instrument_recipes.json` or `SUPER_STUDIO_RECIPES_PATH`).
  - Channel key slugification, unique key allocation, voice-role auto-inference, and MixBoard send bus discovery.
"""
from __future__ import annotations

import json
import os
import re
from copy import deepcopy
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable, Mapping

from .graph import Node, ProvenanceGraph

RECIPES_SCHEMA_VERSION = "super-studio-instrument-recipes/v1"

_DIACRITIC_FOLD = str.maketrans(
    {
        "ä": "a",
        "ö": "o",
        "å": "a",
        "Ä": "a",
        "Ö": "o",
        "Å": "a",
        "é": "e",
        "è": "e",
        "ê": "e",
        "á": "a",
        "à": "a",
        "ü": "u",
        "ñ": "n",
        "ø": "o",
        "æ": "ae",
    }
)


@dataclass(frozen=True)
class RoutingRecipe:
    """Mixer channel + FX + send routing template applied to a Voice."""

    id: str
    label: str
    short_label: str
    fx_preset: str = ""
    gain_db: float = 0.0
    pan: float = 0.0
    room_send_db: float | None = None
    delay_send_db: float | None = None
    description: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "label": self.label,
            "short_label": self.short_label,
            "fx_preset": self.fx_preset,
            "gain_db": self.gain_db,
            "pan": self.pan,
            "room_send_db": self.room_send_db,
            "delay_send_db": self.delay_send_db,
            "description": self.description,
        }


@dataclass(frozen=True)
class InstrumentRecipe:
    """Full-stack instrument template (`voice_spec` + mixer routing + optional custom FX modules)."""

    id: str
    name: str
    category: str  # "calm" | "band" | "action" | "custom"
    channel_key_base: str
    voice_spec: dict[str, Any] | None = None
    fx_preset: str = ""
    fx_modules: tuple[dict[str, Any], ...] = ()
    gain_db: float = 0.0
    pan: float = 0.0
    room_send_db: float | None = None
    delay_send_db: float | None = None
    description: str = ""

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "id": self.id,
            "name": self.name,
            "category": self.category,
            "channel_key_base": self.channel_key_base,
            "fx_preset": self.fx_preset,
            "gain_db": self.gain_db,
            "pan": self.pan,
            "room_send_db": self.room_send_db,
            "delay_send_db": self.delay_send_db,
            "description": self.description,
        }
        if self.voice_spec is not None:
            out["voice_spec"] = deepcopy(self.voice_spec)
        if self.fx_modules:
            out["fx_modules"] = [deepcopy(m) for m in self.fx_modules]
        return out


ROUTING_RECIPES: tuple[RoutingRecipe, ...] = (
    RoutingRecipe(
        id="auto",
        label="Auto Role (Smart FX)",
        short_label="Auto",
        fx_preset="",
        gain_db=0.0,
        room_send_db=-16.0,
        description="Infers FX & sends from the Revolver Voice.",
    ),
    RoutingRecipe(
        id="vocal",
        label="Vocal (HPF + EQ + Comp + Room)",
        short_label="Vocal",
        fx_preset="finnish_vocal",
        gain_db=0.0,
        room_send_db=-14.0,
        description="Present vocal chain with gentle room send.",
    ),
    RoutingRecipe(
        id="warm_keys",
        label="Warm Keys (EQ + Drive + Room)",
        short_label="Keys",
        fx_preset="warm_piano",
        gain_db=-2.0,
        room_send_db=-16.0,
        description="Warm piano, Rhodes, pad, or mallet channel.",
    ),
    RoutingRecipe(
        id="tight_bass",
        label="Tight Bass (HPF 32 + Comp)",
        short_label="Bass",
        fx_preset="bass",
        gain_db=-1.0,
        room_send_db=None,
        description="Focused dry low-end with 32 Hz sub guard.",
    ),
    RoutingRecipe(
        id="lead_space",
        label="Lead / Solo (+Room & Delay)",
        short_label="Lead",
        fx_preset="finnish_vocal",
        gain_db=-1.5,
        room_send_db=-12.0,
        delay_send_db=-18.0,
        description="Forward lead voice with room + subtle tape delay.",
    ),
    RoutingRecipe(
        id="heavy_action",
        label="Heavy / Action (Punch + Room)",
        short_label="Heavy",
        fx_preset="warm_piano",
        gain_db=-3.0,
        room_send_db=-16.0,
        description="Headroom-safe brass, djent, or cinematic hit bus.",
    ),
    RoutingRecipe(
        id="dry",
        label="Dry / Clean (Flat)",
        short_label="Dry",
        fx_preset="",
        gain_db=0.0,
        room_send_db=None,
        description="Clean flat channel with no FX or sends.",
    ),
)

ROUTING_RECIPE_BY_ID: dict[str, RoutingRecipe] = {r.id: r for r in ROUTING_RECIPES}


INSTRUMENT_RECIPES: tuple[InstrumentRecipe, ...] = (
    InstrumentRecipe(
        id="intimate_piano",
        name="Intimate Piano",
        category="calm",
        channel_key_base="piano",
        voice_spec={"role": "instrument", "engine_id": "stem_synth", "model_ref": "stem_synth_v2", "default_params": {"instrument": "piano"}},
        fx_preset="warm_piano",
        gain_db=-2.0,
        room_send_db=-15.0,
        description="Neural piano + warm EQ + room.",
    ),
    InstrumentRecipe(
        id="warm_rhodes",
        name="Warm Rhodes",
        category="calm",
        channel_key_base="rhodes",
        voice_spec={"role": "instrument", "engine_id": "wasm_synth", "model_ref": "gestate_epiano_v1", "default_params": {}},
        fx_preset="warm_piano",
        gain_db=-2.0,
        room_send_db=-15.0,
        description="Gestate electric piano + warm drive + room.",
    ),
    InstrumentRecipe(
        id="finnish_vocal",
        name="Finnish Vocal",
        category="calm",
        channel_key_base="vocal",
        voice_spec={"role": "vocal", "engine_id": "finnish_svs", "model_ref": "finnish_svs_v3", "default_params": {}},
        fx_preset="finnish_vocal",
        gain_db=0.0,
        room_send_db=-14.0,
        description="Finnish SVS v3 + vocal chain + room.",
    ),
    InstrumentRecipe(
        id="cathedral_choir",
        name="Cathedral Choir",
        category="calm",
        channel_key_base="choir",
        voice_spec={"role": "instrument", "engine_id": "wasm_synth", "model_ref": "gestate_choir_v1", "default_params": {}},
        fx_preset="warm_piano",
        gain_db=-3.0,
        room_send_db=-10.0,
        description="Polyphonic vowel-morphing choir + wide room.",
    ),
    InstrumentRecipe(
        id="ambient_pad",
        name="Ambient Pad",
        category="calm",
        channel_key_base="pad",
        voice_spec={"role": "instrument", "engine_id": "wasm_synth", "model_ref": "gestate_stereopad_v1", "default_params": {}},
        fx_preset="warm_piano",
        gain_db=-4.0,
        room_send_db=-11.0,
        description="Lush stereo pad with generous room tail.",
    ),
    InstrumentRecipe(
        id="solo_violin",
        name="Solo Violin",
        category="band",
        channel_key_base="violin",
        voice_spec={"role": "instrument", "engine_id": "wasm_synth", "model_ref": "gestate_violin_v1", "default_params": {}},
        fx_preset="finnish_vocal",
        gain_db=-2.0,
        room_send_db=-12.0,
        description="Expressive solo violin + space.",
    ),
    InstrumentRecipe(
        id="deep_bass",
        name="Deep Sub Bass",
        category="band",
        channel_key_base="bass",
        voice_spec={"role": "instrument", "engine_id": "wasm_synth", "model_ref": "gestate_moog_sub_v1", "default_params": {}},
        fx_preset="bass",
        gain_db=-1.5,
        room_send_db=None,
        description="Moog sub bass + 32 Hz HPF + tight comp.",
    ),
    InstrumentRecipe(
        id="neural_drums",
        name="Neural Drums",
        category="band",
        channel_key_base="drums",
        voice_spec={"role": "instrument", "engine_id": "stem_synth", "model_ref": "stem_synth_v2", "default_params": {"instrument": "drums"}},
        fx_preset="",
        gain_db=-1.0,
        room_send_db=-20.0,
        description="Stem Synth v2 human acoustic drum kit.",
    ),
    InstrumentRecipe(
        id="war_brass",
        name="War Brass",
        category="action",
        channel_key_base="war_brass",
        voice_spec={"role": "instrument", "engine_id": "wasm_synth", "model_ref": "gestate_war_brass_v1", "default_params": {}},
        fx_preset="warm_piano",
        gain_db=-4.0,
        room_send_db=-14.0,
        description="Cinematic action brass + room.",
    ),
    InstrumentRecipe(
        id="cyber_reese",
        name="Cyber Reese",
        category="action",
        channel_key_base="reese",
        voice_spec={"role": "instrument", "engine_id": "wasm_synth", "model_ref": "gestate_reese_bass_v1", "default_params": {}},
        fx_preset="bass",
        gain_db=-2.5,
        room_send_db=None,
        description="Detuned dark reese bass + tight low end.",
    ),
    InstrumentRecipe(
        id="djent_guitar",
        name="Djent Guitar",
        category="action",
        channel_key_base="djent",
        voice_spec={"role": "instrument", "engine_id": "wasm_synth", "model_ref": "gestate_djent_guitar_v1", "default_params": {}},
        fx_preset="warm_piano",
        gain_db=-3.5,
        room_send_db=-18.0,
        description="Palm-muted heavy guitar + cabinet headroom.",
    ),
    InstrumentRecipe(
        id="fast_spiccato",
        name="Fast Spiccato",
        category="action",
        channel_key_base="spiccato",
        voice_spec={"role": "instrument", "engine_id": "wasm_synth", "model_ref": "gestate_string_spiccato_v1", "default_params": {}},
        fx_preset="warm_piano",
        gain_db=-2.5,
        room_send_db=-13.0,
        description="Bowed ostinato strings + hall tail.",
    ),
)

INSTRUMENT_RECIPE_BY_ID: dict[str, InstrumentRecipe] = {r.id: r for r in INSTRUMENT_RECIPES}


def slugify_channel_key(name: str, fallback: str = "inst") -> str:
    """Convert any free-form Finnish/English label into a clean ASCII mixer `channel_key`."""
    folded = str(name or "").strip().translate(_DIACRITIC_FOLD).lower()
    slug = re.sub(r"[^a-z0-9]+", "_", folded).strip("_")
    return slug[:32] if slug else fallback


def allocate_unique_channel_key(base_key: str, existing_keys: Iterable[str]) -> str:
    """Return `base_key` if unused (case-insensitive), otherwise `<base_key>_2`, `_3`, ..."""
    base = slugify_channel_key(base_key, fallback="inst")
    used = {str(k or "").strip().lower() for k in existing_keys if str(k or "").strip()}
    if base not in used:
        return base
    n = 2
    while f"{base}_{n}" in used:
        n += 1
    return f"{base}_{n}"


def infer_routing_recipe_for_voice(voice: Node | None) -> RoutingRecipe:
    """Heuristically pick the best built-in `RoutingRecipe` for a Voice node."""
    if voice is None:
        return ROUTING_RECIPE_BY_ID["dry"]
    vp = voice.payload or {}
    role = str(vp.get("role") or "").strip().lower()
    eng = str(vp.get("engine_id") or "").strip().lower()
    mref = str(vp.get("model_ref") or "").strip().lower()
    dp = vp.get("default_params") if isinstance(vp.get("default_params"), Mapping) else {}
    inst = str(dp.get("instrument") or "").strip().lower()
    blob = f"{voice.name} {voice.label} {mref} {inst}".lower()

    if role == "vocal" or eng == "finnish_svs" or any(k in blob for k in ("vocal", "laulu", "singer", "baritone", "soprano")):
        return ROUTING_RECIPE_BY_ID["vocal"]
    if any(k in blob for k in ("bass", "basso", "sub", "reese", "tuba", "303")):
        return ROUTING_RECIPE_BY_ID["tight_bass"]
    if any(k in blob for k in ("drum", "rumpu", "perc", "taiko", "cymbal", "shaker", "guiro", "guira", "membrane", "anvil")):
        return ROUTING_RECIPE_BY_ID["dry"]
    if any(k in blob for k in ("brass", "djent", "guitar", "kitara", "sword", "hull", "monolith", "whoosh", "riser")):
        return ROUTING_RECIPE_BY_ID["heavy_action"]
    if any(k in blob for k in ("violin", "viulu", "erhu", "theremin", "lead", "solo", "flute", "huilu", "harmonica", "huuliharppu", "ocarina", "okariina")):
        return ROUTING_RECIPE_BY_ID["lead_space"]
    if any(k in blob for k in ("piano", "epiano", "rhodes", "choir", "kuoro", "pad", "keys", "marimba", "spiccato", "cello", "strings")):
        return ROUTING_RECIPE_BY_ID["warm_keys"]
    return ROUTING_RECIPE_BY_ID["warm_keys"]


def find_board_send_targets(graph: ProvenanceGraph, board_id: str) -> dict[str, str]:
    """Discover existing `'room'` and `'delay'` return-bus `mix_channel` IDs on a `mix_board`."""
    out: dict[str, str] = {}
    if not board_id or board_id not in graph:
        return out
    bd = graph.get(board_id)
    if bd.kind != "mix_board":
        return out
    for raw_cid in bd.payload.get("channel_ids") or ():
        cid = str(raw_cid)
        if cid not in graph:
            continue
        ch = graph.get(cid)
        if ch.kind != "mix_channel":
            continue
        ck = str(ch.payload.get("channel_key") or "").strip().lower()
        nm = f"{ch.name} {ch.label} {ck}".lower()
        fx_id = str(ch.payload.get("fx_chain_node_id") or "")
        fx_mods: list[Mapping[str, Any]] = []
        if fx_id and fx_id in graph and graph.get(fx_id).kind == "fx_chain":
            fx_mods = [m for m in (graph.get(fx_id).payload.get("modules") or ()) if isinstance(m, Mapping)]

        if "room" not in out:
            has_wet_room = any(
                str(m.get("type", "")).lower() == "room"
                and bool(m.get("enabled", True))
                and float(m.get("wet", 0.0) or 0.0) >= 0.7
                for m in fx_mods
            )
            if has_wet_room or any(tok in ck or tok in nm for tok in ("room", "reverb", "hall", "kaiku")):
                out["room"] = cid

        if "delay" not in out:
            has_wet_delay = any(
                str(m.get("type", "")).lower() == "delay"
                and bool(m.get("enabled", True))
                and float(m.get("wet", 0.0) or 0.0) >= 0.7
                for m in fx_mods
            )
            if has_wet_delay or any(tok in ck or tok in nm for tok in ("delay", "echo", "viive")):
                out["delay"] = cid
    return out


# --- Custom User Recipe Persistence (`~/.super-studio/instrument_recipes.json`) ---


def user_recipes_path() -> Path:
    override = os.environ.get("SUPER_STUDIO_RECIPES_PATH", "").strip()
    if override:
        return Path(override).expanduser()
    return Path.home() / ".super-studio" / "instrument_recipes.json"


def _parse_user_recipe(raw: Mapping[str, Any]) -> InstrumentRecipe | None:
    rid = str(raw.get("id") or "").strip()
    name = str(raw.get("name") or "").strip()
    if not rid or not name:
        return None
    ck_base = slugify_channel_key(str(raw.get("channel_key_base") or name))
    vspec = raw.get("voice_spec")
    vspec_clean = dict(vspec) if isinstance(vspec, Mapping) else None
    raw_mods = raw.get("fx_modules")
    fx_mods = tuple(dict(m) for m in raw_mods if isinstance(m, Mapping)) if isinstance(raw_mods, list) else ()
    room_v = raw.get("room_send_db")
    delay_v = raw.get("delay_send_db")
    return InstrumentRecipe(
        id=rid,
        name=name,
        category="custom",
        channel_key_base=ck_base,
        voice_spec=vspec_clean,
        fx_preset=str(raw.get("fx_preset") or "").strip(),
        fx_modules=fx_mods,
        gain_db=float(raw.get("gain_db", 0.0) or 0.0),
        pan=max(-1.0, min(1.0, float(raw.get("pan", 0.0) or 0.0))),
        room_send_db=float(room_v) if room_v is not None else None,
        delay_send_db=float(delay_v) if delay_v is not None else None,
        description=str(raw.get("description") or "Saved custom instrument recipe."),
    )


def load_user_recipes(path: Path | None = None) -> list[InstrumentRecipe]:
    p = path if path is not None else user_recipes_path()
    if not p.exists():
        return []
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        return []
    rows = data.get("recipes") if isinstance(data, Mapping) else (data if isinstance(data, list) else [])
    if not isinstance(rows, list):
        return []
    out: list[InstrumentRecipe] = []
    seen: set[str] = set()
    for row in rows:
        if not isinstance(row, Mapping):
            continue
        rec = _parse_user_recipe(row)
        if rec is not None and rec.id not in seen:
            seen.add(rec.id)
            out.append(rec)
    return out


def save_user_recipe(recipe: InstrumentRecipe, path: Path | None = None) -> list[InstrumentRecipe]:
    p = path if path is not None else user_recipes_path()
    existing = [r for r in load_user_recipes(p) if r.id != recipe.id]
    updated = [recipe, *existing]
    p.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "schema": RECIPES_SCHEMA_VERSION,
        "recipes": [r.to_dict() for r in updated],
    }
    p.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return updated


def delete_user_recipe(recipe_id: str, path: Path | None = None) -> bool:
    rid = str(recipe_id or "").strip()
    if not rid:
        return False
    p = path if path is not None else user_recipes_path()
    existing = load_user_recipes(p)
    kept = [r for r in existing if r.id != rid]
    if len(kept) == len(existing):
        return False
    p.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "schema": RECIPES_SCHEMA_VERSION,
        "recipes": [r.to_dict() for r in kept],
    }
    p.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return True


def list_all_instrument_recipes(path: Path | None = None) -> list[InstrumentRecipe]:
    """Return user custom recipes first, followed by curated built-in instrument recipes."""
    return [*load_user_recipes(path), *INSTRUMENT_RECIPES]


def resolve_recipe(
    recipe_id: str, path: Path | None = None
) -> tuple[str, RoutingRecipe | InstrumentRecipe] | None:
    """Resolve `recipe_id` into `('routing', RoutingRecipe)` or `('instrument', InstrumentRecipe)`."""
    rid = str(recipe_id or "").strip()
    if not rid:
        return ("routing", ROUTING_RECIPE_BY_ID["auto"])
    if rid in ROUTING_RECIPE_BY_ID:
        return ("routing", ROUTING_RECIPE_BY_ID[rid])
    for ur in load_user_recipes(path):
        if ur.id == rid:
            return ("instrument", ur)
    if rid in INSTRUMENT_RECIPE_BY_ID:
        return ("instrument", INSTRUMENT_RECIPE_BY_ID[rid])
    return None
