"""Pure-stdlib Non-ABA Song Form Blueprints & Provenance-DAG Form Analyzer (`SPEC-105` / `WRK-120`).

Zero `ui/`, `torch`, `numpy`, `acestep`, or `peft` imports (`G06-core-boundary` clean).
Provides:
  - 9 curated non-ABA song-form blueprints (`SONG_FORM_BLUEPRINTS`) with `short|medium|epic` scales
  - `build_form_markers()`: deterministic color-coded Track Marker & bar-length scaffold generator
  - `analyze_track_form()`: live structural classifier reading Provenance DAG phrase lineage,
    active-lane density arc, and pitch-class similarity to detect familiar (`ABA`/`ABAB`) vs.
    fresh non-ABA forms and offer actionable structural nudges.
"""
from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
import math
from typing import Any, Mapping, Sequence

from core.hashing import canonical_decimal_str
from core.kinds import bar_to_start_beat, beats_per_bar
from core.track_harmony import chord_lane_ids


@dataclass(frozen=True)
class FormSectionTemplate:
    label: str
    bars: int
    color: str
    cue: str


@dataclass(frozen=True)
class SongFormBlueprint:
    id: str
    name: str
    formula: str
    tagline: str
    sections: tuple[FormSectionTemplate, ...]


SONG_FORM_BLUEPRINTS: tuple[SongFormBlueprint, ...] = (
    SongFormBlueprint(
        id="through_composed",
        name="Matka (Through-Composed)",
        formula="A → B → C → D",
        tagline="Ei palata alkuun — jokainen osa kasvaa edellisen viimeisestä ideasta.",
        sections=(
            FormSectionTemplate("A · Kynnys", 8, "#38BDF8", "Yksi teema & tila"),
            FormSectionTemplate("B · Käänne", 8, "#10B981", "Uusi rytmi/sävellaji"),
            FormSectionTemplate("C · Syvyys", 10, "#A855F7", "Kontrasti & kiihtyvä jännite"),
            FormSectionTemplate("D · Horisontti", 8, "#F59E0B", "Täysin uusi lopetus"),
        ),
    ),
    SongFormBlueprint(
        id="variations",
        name="Teema & muunnelmat",
        formula="A → A¹ → A² → A³ → A⁴",
        tagline="Sama ydinmotiivi, mutta joka kierroksella vaihdetaan maailma & DAG-ketju.",
        sections=(
            FormSectionTemplate("A · Paljas teema", 6, "#38BDF8", "1–2 soitinta selkeänä"),
            FormSectionTemplate("A¹ · Rytmimuunnelma", 8, "#10B981", "Uusi tahti/pulssi"),
            FormSectionTemplate("A² · Varjo / moodi", 8, "#A855F7", "Kontrapunkti / molli-duuri"),
            FormSectionTemplate("A³ · Huippukerros", 8, "#F97316", "Täysi orkestrointi"),
            FormSectionTemplate("A⁴ · Hauras kaiku", 6, "#EC4899", "Riisuttu loppu"),
        ),
    ),
    SongFormBlueprint(
        id="arch",
        name="Kaari (Bartók Arch)",
        formula="A – B – C – B' – A'",
        tagline="Peilirakenne: keskiosa C on ydin, jälkipuolisko purkaa kaiken takaperin.",
        sections=(
            FormSectionTemplate("A · Kehys", 6, "#38BDF8", "Esittely & ilmapiiri"),
            FormSectionTemplate("B · Liike", 8, "#10B981", "Kasvava tekstuuri"),
            FormSectionTemplate("C · Silmä / Ydin", 8, "#EC4899", "Käänteentekevä keskusta"),
            FormSectionTemplate("B' · Peililiike", 8, "#A855F7", "B uudessa valossa"),
            FormSectionTemplate("A' · Sulku", 6, "#F59E0B", "Muuttunut paluu kehykseen"),
        ),
    ),
    SongFormBlueprint(
        id="crescendo",
        name="Bolero / Post-Rock Kasvu",
        formula="I → II → III → IV → Tuhka",
        tagline="Ei osavaihtoja — hidas hypnoottinen kerrostaminen huippuun + äkkihiljaisuus.",
        sections=(
            FormSectionTemplate("I · Siemen", 8, "#38BDF8", "1 paljas ääni / ostinato"),
            FormSectionTemplate("II · Pulssi", 8, "#10B981", "+ basso & hienovarainen rytmi"),
            FormSectionTemplate("III · Kerrokset", 8, "#F59E0B", "+ vastamelodia & tila"),
            FormSectionTemplate("IV · Räjähdys", 8, "#F97316", "Täysi voima & huippu"),
            FormSectionTemplate("V · Tuhka", 6, "#A855F7", "Äkillinen riisuttu kaiku"),
        ),
    ),
    SongFormBlueprint(
        id="reverse_strip",
        name="Käänteinen riisuminen",
        formula="Huippu → Purku → Varjo → 1",
        tagline="Alkaa heti maksimista ilman introa ja riisuu kerroksia kohti yhtä ääntä.",
        sections=(
            FormSectionTemplate("I · Maksimi", 8, "#F97316", "Suoraan täyteen huippuun!"),
            FormSectionTemplate("II · Purku", 8, "#F59E0B", "Rummut/raskaus pois"),
            FormSectionTemplate("III · Varjo", 8, "#A855F7", "Vain harmonia & kaiku"),
            FormSectionTemplate("IV · Yksi ääni", 8, "#38BDF8", "Paljas yksinäinen motiivi"),
        ),
    ),
    SongFormBlueprint(
        id="sonata_collision",
        name="Sonaatti (A × B Törmäys)",
        formula="A → B → A×B → Kooda",
        tagline="Kaksi eri maailmaa esitellään erikseen ja törmäytetään päällekkäin keskellä.",
        sections=(
            FormSectionTemplate("A · Maailma 1", 8, "#38BDF8", "Ensimmäinen pääteema"),
            FormSectionTemplate("B · Maailma 2", 8, "#10B981", "Täysin vastakkainen teema"),
            FormSectionTemplate("A×B · Kehittely", 12, "#EC4899", "Molemmat päällekkäin & pilkottuna"),
            FormSectionTemplate("Kooda · Ratkaisu", 8, "#F59E0B", "Yhdistynyt loppuhuipennus"),
        ),
    ),
    SongFormBlueprint(
        id="passacaglia",
        name="Passacaglia / Ostinato",
        formula="Pohja + I → II → III → IV",
        tagline="Muuttumaton 4–8 tahdin bassokierto pohjalla, alati vaihtuva yläkerta.",
        sections=(
            FormSectionTemplate("I · Pelkkä pohja", 8, "#38BDF8", "Toistuva basso/sointukierto"),
            FormSectionTemplate("II · Ensimmäinen ääni", 8, "#10B981", "+ melodia päälle"),
            FormSectionTemplate("III · Kontrapunkti", 8, "#A855F7", "+ 2. ääni & rytmisiirto"),
            FormSectionTemplate("IV · Tiheys", 8, "#F97316", "Pilvet / arpeggiot päälle"),
            FormSectionTemplate("V · Pohja jää", 6, "#F59E0B", "Yläkerta katoaa, pohja jää"),
        ),
    ),
    SongFormBlueprint(
        id="rondo",
        name="Rondo (Ovi eri huoneisiin)",
        formula="A – B – A – C – A – D",
        tagline="Lyhyt koti-teema A palaa, mutta jokainen väliosa vie eri maailmaan.",
        sections=(
            FormSectionTemplate("A · Koti", 4, "#38BDF8", "Lyhyt tunnistettava motiivi"),
            FormSectionTemplate("B · Huone 1", 8, "#10B981", "Ensimmäinen seikkailu"),
            FormSectionTemplate("A · Paluu", 4, "#38BDF8", "Lyhyt koti-motiivi"),
            FormSectionTemplate("C · Huone 2", 8, "#A855F7", "Täysin uusi tunnelma/moodi"),
            FormSectionTemplate("A · Paluu 2", 4, "#38BDF8", "Koti (varioituna)"),
            FormSectionTemplate("D · Finaali", 8, "#F97316", "Yllättävä loppuhuone"),
        ),
    ),
    SongFormBlueprint(
        id="collage_suite",
        name="Kollaasi / Sviitti",
        formula="1 | 2 | 3 | 1' | Loppu",
        tagline="Äkkileikkaukset kontrastisten kohtausten välillä (Zappa / Radiohead).",
        sections=(
            FormSectionTemplate("Kohtaus 1 · Asetelma", 6, "#38BDF8", "Terävä alkuidea"),
            FormSectionTemplate("Kohtaus 2 · Katko", 8, "#EC4899", "Äkkileikkaus uuteen maailmaan"),
            FormSectionTemplate("Kohtaus 3 · Keidas", 8, "#10B981", "Yllättävä rauha / harmoniaikkuna"),
            FormSectionTemplate("Kohtaus 4 · Muisto 1'", 6, "#A855F7", "Kohtaus 1 vääntyneenä"),
            FormSectionTemplate("Kohtaus 5 · Piste", 6, "#F59E0B", "Terävä loppukaneetti"),
        ),
    ),
)

SONG_FORM_BY_ID: dict[str, SongFormBlueprint] = {bp.id: bp for bp in SONG_FORM_BLUEPRINTS}
VALID_FORM_SCALES: dict[str, float] = {"short": 0.5, "medium": 1.0, "epic": 1.5}


def resolve_form_blueprint(form_id: str, *, seed: int = 1) -> SongFormBlueprint:
    """Resolve a blueprint ID (or `'random'`/`'rnd'` deterministic pick); fails closed on unknown IDs."""
    key = str(form_id or "").strip().lower()
    if key in ("random", "rnd"):
        idx = abs(int(seed) * 1103515245 + 12345) % len(SONG_FORM_BLUEPRINTS)
        return SONG_FORM_BLUEPRINTS[idx]
    if key not in SONG_FORM_BY_ID:
        valid = ", ".join(SONG_FORM_BY_ID.keys())
        raise ValueError(f"Unknown song form `{form_id}` (expected one of: {valid}, random)")
    return SONG_FORM_BY_ID[key]


def build_form_markers(
    form_id: str,
    *,
    scale: str = "medium",
    time_sig: str = "4/4",
    meter_changes: Sequence[Mapping[str, Any]] = (),
    start_bar: int = 1,
    seed: int = 1,
) -> tuple[SongFormBlueprint, list[dict[str, Any]], int]:
    """Generate `(blueprint, markers, end_bar)` for placing a Song Form scaffold on a Track (`SPEC-105`, `BUG-136`)."""
    sc_key = str(scale or "medium").strip().lower()
    if sc_key not in VALID_FORM_SCALES:
        raise ValueError(f"Unknown scale `{scale}` (expected short|medium|epic)")
    mult = VALID_FORM_SCALES[sc_key]
    bp = resolve_form_blueprint(form_id, seed=seed)
    cur_bar = max(1, int(start_bar))
    markers: list[dict[str, Any]] = []
    for sec in bp.sections:
        sec_bars = max(2, int(round(sec.bars * mult)))
        beat_pos = bar_to_start_beat(cur_bar, time_sig, meter_changes)
        markers.append({
            "beat": canonical_decimal_str(Decimal(f"{beat_pos:.4f}".rstrip("0").rstrip(".") or "0")),
            "label": sec.label,
            "color": sec.color,
        })
        cur_bar += sec_bars
    total_bars = max(4, min(128, cur_bar - 1))
    return bp, markers, total_bars


@dataclass(frozen=True)
class FormWindowSummary:
    index: int
    start_bar: int
    end_bar: int
    letter: str
    base_letter: str
    density: int
    root_phrases: tuple[str, ...]
    marker_label: str = ""


@dataclass(frozen=True)
class TrackFormReport:
    sequence: str
    form_id: str
    form_label: str
    familiarity: str  # "familiar" | "fresh" | "sketch"
    sections: tuple[FormWindowSummary, ...]
    density_arc: tuple[int, ...]
    nudge: str
    summary: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "sequence": self.sequence,
            "form_id": self.form_id,
            "form_label": self.form_label,
            "familiarity": self.familiarity,
            "density_arc": list(self.density_arc),
            "nudge": self.nudge,
            "summary": self.summary,
            "sections": [
                {
                    "index": s.index,
                    "start_bar": s.start_bar,
                    "end_bar": s.end_bar,
                    "letter": s.letter,
                    "base_letter": s.base_letter,
                    "density": s.density,
                    "root_phrases": list(s.root_phrases),
                    "marker_label": s.marker_label,
                }
                for s in self.sections
            ],
        }


def _root_phrase_id(graph: Any, phrase_id: str) -> str:
    """Walk `origin.inputs['phrase']` upward to find the canonical root phrase lineage ID."""
    cur = str(phrase_id or "")
    seen: set[str] = set()
    while cur and cur not in seen and cur in graph:
        seen.add(cur)
        nd = graph.get(cur)
        if nd.kind != "phrase" or nd.origin is None:
            break
        p_in = nd.origin.inputs.get("phrase") or nd.origin.inputs.get("source") or ()
        nxt = next((str(x) for x in p_in if str(x) in graph and graph.get(str(x)).kind == "phrase"), "")
        if not nxt:
            break
        cur = nxt
    return cur


def _resolve_clip_phrase(graph: Any, clip: Mapping[str, Any]) -> tuple[str | None, Any | None]:
    """Return `(phrase_id, phrase_node)` backing a Track clip (`realization` or draft `phrase`)."""
    sid = str(clip.get("realization_id") or clip.get("source_node_id") or "").strip()
    if not sid or sid not in graph:
        return None, None
    nd = graph.get(sid)
    if nd.kind == "phrase":
        return nd.id, nd
    if nd.kind == "realization":
        if nd.origin is not None:
            p_in = nd.origin.inputs.get("phrase") or ()
            for pid in p_in:
                ps = str(pid)
                if ps in graph and graph.get(ps).kind == "phrase":
                    return ps, graph.get(ps)
            # Walk through derived take chain (e.g. take.trim -> take.render)
            t_in = nd.origin.inputs.get("take") or ()
            for tid in t_in:
                ts = str(tid)
                if ts in graph and graph.get(ts).kind == "realization":
                    sub_p, sub_n = _resolve_clip_phrase(graph, {"realization_id": ts})
                    if sub_p is not None:
                        return sub_p, sub_n
        return f"take:{nd.id}", None
    return f"{nd.kind}:{nd.id}", None


def _clip_span_beats(graph: Any, clip: Mapping[str, Any], bpb: float, bpm: float) -> tuple[float, float]:
    sb = float(Decimal(str(clip.get("start_beat", "0"))))
    dur_b = 4.0 * bpb
    sid = str(clip.get("realization_id") or clip.get("source_node_id") or "").strip()
    if sid and sid in graph:
        nd = graph.get(sid)
        if nd.kind == "phrase":
            dur_b = max(0.5, float(Decimal(str(nd.payload.get("length_bars", "4")))) * bpb)
        elif nd.kind == "realization":
            core_s = float(Decimal(str(nd.payload.get("core_duration_sec", nd.payload.get("duration_sec", "0")))))
            if core_s > 0.05:
                dur_b = max(0.5, core_s * (max(30.0, bpm) / 60.0))
            else:
                pid, pnode = _resolve_clip_phrase(graph, clip)
                if pnode is not None:
                    dur_b = max(0.5, float(Decimal(str(pnode.payload.get("length_bars", "4")))) * bpb)
        elif nd.kind == "track":
            dur_b = max(1.0, float(Decimal(str(nd.payload.get("length_bars", "4")))) * bpb)
    return sb, sb + dur_b


def _cosine_sim(a: Sequence[float], b: Sequence[float]) -> float:
    dot = sum(x * y for x, y in zip(a, b))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))
    if na <= 1e-9 or nb <= 1e-9:
        return 0.0
    return dot / (na * nb)


def analyze_track_form(graph: Any, track_node: Any) -> TrackFormReport:
    """Analyze a Track node's emerging macro song form using DAG lineage, density & pitch-class similarity."""
    tp = track_node.payload or {}
    base_ts = str(tp.get("time_sig") or "4/4")
    bpb = max(0.25, float(beats_per_bar(base_ts)))
    bpm = 120.0
    try:
        bn = graph.get_tag_node("project.bpm")
        if bn is not None:
            bpm = max(30.0, float(bn.as_decimal()))
    except Exception:
        pass

    c_lids = chord_lane_ids(track_node)
    raw_clips = [c for c in (tp.get("clips") or ()) if str(c.get("lane_id") or "") not in c_lids and not c.get("mute")]
    if not raw_clips:
        return TrackFormReport(
            sequence="—",
            form_id="sketch",
            form_label="Tyhjä luonnos",
            familiarity="sketch",
            sections=(),
            density_arc=(),
            nudge="Valitse alta jokin ei-ABA-muoto (esim. Matka, Kaari tai Kasvu) raidan rungoksi!",
            summary="Tyhjä raita — valitse muotosapluuna alta.",
        )

    clip_infos: list[dict[str, Any]] = []
    max_end_b = 0.0
    for cl in raw_clips:
        sb, eb = _clip_span_beats(graph, cl, bpb, bpm)
        max_end_b = max(max_end_b, eb)
        pid, pnode = _resolve_clip_phrase(graph, cl)
        root_id = _root_phrase_id(graph, pid) if (pid and not pid.startswith("take:")) else (pid or "clip")
        pcs = [0.0] * 12
        if pnode is not None:
            for nt in pnode.payload.get("notes") or ():
                pc = int(nt.get("pitch", 60)) % 12
                dur_n = max(0.1, float(Decimal(str(nt.get("dur_beats", nt.get("duration_beats", 0.5))))))
                pcs[pc] += dur_n
        lane_key = str(cl.get("channel") or cl.get("lane_id") or "main").strip().lower()
        clip_infos.append({
            "sb": sb,
            "eb": eb,
            "lane": lane_key,
            "exact": pid or root_id,
            "root": root_id,
            "pcs": pcs,
        })

    total_bars = max(1, int(math.ceil((max_end_b - 1e-4) / bpb)))
    markers = sorted(
        (
            (float(Decimal(str(mk.get("beat", "0")))), str(mk.get("label") or "").strip())
            for mk in (tp.get("markers") or ())
            if float(Decimal(str(mk.get("beat", "0")))) < max_end_b - 0.5
        ),
        key=lambda x: x[0],
    )

    # Build macro section boundaries (use markers when >= 3 cover the span; else adaptive 4-bar / 8-bar windows)
    win_bounds: list[tuple[float, float, str]] = []
    if len(markers) >= 3:
        dedup_m: list[tuple[float, str]] = []
        for mb, ml in markers:
            if not dedup_m or mb - dedup_m[-1][0] >= bpb * 1.5:
                dedup_m.append((mb, ml))
        if dedup_m and dedup_m[0][0] >= bpb * 2.0:
            dedup_m.insert(0, (0.0, ""))
        for i, (mb, ml) in enumerate(dedup_m):
            end_b = dedup_m[i + 1][0] if i + 1 < len(dedup_m) else max_end_b
            if end_b - mb >= bpb * 0.75:
                win_bounds.append((mb, end_b, ml))
    if len(win_bounds) < 2:
        win_bars = 4 if total_bars <= 28 else (8 if total_bars <= 64 else 12)
        win_b = win_bars * bpb
        cur_b = 0.0
        while cur_b < max_end_b - 1e-3:
            nxt_b = min(max_end_b, cur_b + win_b)
            if win_bounds and (nxt_b - cur_b) < win_b * 0.35:
                prev_s, _prev_e, prev_l = win_bounds[-1]
                win_bounds[-1] = (prev_s, nxt_b, prev_l)
                break
            win_bounds.append((cur_b, nxt_b, ""))
            cur_b = nxt_b

    # Extract per-window structural fingerprint & assign letters (A, A', B, C, ...)
    win_feats: list[dict[str, Any]] = []
    for wb0, wb1, wlbl in win_bounds:
        lanes_w: set[str] = set()
        roots_w: set[str] = set()
        exacts_w: set[str] = set()
        pc_acc = [0.0] * 12
        for ci in clip_infos:
            ov = min(wb1, ci["eb"]) - max(wb0, ci["sb"])
            if ov > 0.25:
                lanes_w.add(ci["lane"])
                roots_w.add(ci["root"])
                exacts_w.add(ci["exact"])
                w_frac = ov / max(0.25, ci["eb"] - ci["sb"])
                for k in range(12):
                    pc_acc[k] += ci["pcs"][k] * w_frac
        if not lanes_w:
            continue
        win_feats.append({
            "b0": wb0,
            "b1": wb1,
            "label": wlbl,
            "lanes": frozenset(lanes_w),
            "roots": frozenset(roots_w),
            "exacts": frozenset(exacts_w),
            "pcs": tuple(pc_acc),
        })

    if len(win_feats) < 2:
        d_arc = tuple(len(w["lanes"]) for w in win_feats)
        return TrackFormReport(
            sequence="A" if win_feats else "—",
            form_id="sketch",
            form_label="Alkuaihio (1 osio)",
            familiarity="sketch",
            sections=tuple(
                FormWindowSummary(0, 1, total_bars, "A", "A", len(w["lanes"]), tuple(sorted(w["roots"])), w["label"])
                for w in win_feats
            ),
            density_arc=d_arc,
            nudge="Kappale on vielä ensimmäisessä osiossa — kokeile jatkaa uuteen B- tai A¹-suuntaan sapluunalla!",
            summary=f"Alkuaihio ({total_bars} tahtia) — muoto vasta muotoutumassa.",
        )

    prototypes: list[dict[str, Any]] = []
    letter_pool = "ABCDEFGHJKLMNPQRSTUVWXYZ"
    sections_out: list[FormWindowSummary] = []

    for idx_w, wf in enumerate(win_feats):
        best_proto_i = -1
        best_score = 0.0
        best_exact = False
        for pi, pr in enumerate(prototypes):
            u_r = len(wf["roots"] | pr["roots"])
            j_root = (len(wf["roots"] & pr["roots"]) / u_r) if u_r else 0.0
            u_e = len(wf["exacts"] | pr["exacts"])
            j_exact = (len(wf["exacts"] & pr["exacts"]) / u_e) if u_e else 0.0
            cos_pc = _cosine_sim(wf["pcs"], pr["pcs"])
            score = 0.55 * j_root + 0.25 * j_exact + 0.20 * cos_pc
            if score > best_score:
                best_score = score
                best_proto_i = pi
                best_exact = (j_exact >= 0.70 and abs(len(wf["lanes"]) - len(pr["lanes"])) <= 1)
        if best_proto_i >= 0 and best_score >= 0.48:
            base_l = prototypes[best_proto_i]["letter"]
            letter = base_l if best_exact else f"{base_l}'"
        else:
            base_l = letter_pool[len(prototypes) % len(letter_pool)]
            letter = base_l
            prototypes.append({
                "letter": base_l,
                "roots": wf["roots"],
                "exacts": wf["exacts"],
                "lanes": wf["lanes"],
                "pcs": wf["pcs"],
            })
        s_bar = int(round(wf["b0"] / bpb)) + 1
        e_bar = max(s_bar, int(round(wf["b1"] / bpb)))
        sections_out.append(
            FormWindowSummary(
                index=idx_w,
                start_bar=s_bar,
                end_bar=e_bar,
                letter=letter,
                base_letter=base_l,
                density=len(wf["lanes"]),
                root_phrases=tuple(sorted(wf["roots"])),
                marker_label=wf["label"],
            )
        )

    bases = [s.base_letter for s in sections_out]
    letters = [s.letter for s in sections_out]
    densities = tuple(s.density for s in sections_out)
    seq_str = " – ".join(letters)

    # Collapse consecutive identical base letters for macro-pattern matching (e.g. A A B B A -> A B A)
    collapsed: list[str] = []
    for b_l in bases:
        if not collapsed or collapsed[-1] != b_l:
            collapsed.append(b_l)

    # Check special non-ABA structural fingerprints first!
    # 1) Sonata Collision: two earlier distinct sections A & B whose roots later appear together in one section!
    has_collision = False
    if len(win_feats) >= 3:
        for i in range(2, len(win_feats)):
            cur_r = win_feats[i]["roots"]
            # Look for two earlier disjoint windows whose roots both intersect cur_r
            for a_i in range(i):
                for b_i in range(a_i + 1, i):
                    ra, rb = win_feats[a_i]["roots"], win_feats[b_i]["roots"]
                    if ra and rb and not (ra & rb) and (cur_r & ra) and (cur_r & rb):
                        has_collision = True
                        break
                if has_collision:
                    break
            if has_collision:
                break

    # 2) Passacaglia / Ostinato: one persistent lane across >= 80% of windows while upper texture changes
    all_lane_sets = [wf["lanes"] for wf in win_feats]
    n_w = len(win_feats)
    lane_counts: dict[str, int] = {}
    for ls in all_lane_sets:
        for ln in ls:
            lane_counts[ln] = lane_counts.get(ln, 0) + 1
    persistent_lanes = {ln for ln, cnt in lane_counts.items() if cnt >= max(3, int(math.ceil(n_w * 0.80)))}
    upper_combos = {ls - persistent_lanes for ls in all_lane_sets}
    is_passacaglia = bool(persistent_lanes) and len(upper_combos) >= 3 and n_w >= 4

    # 3) Bolero / Post-Rock Crescendo vs Reverse Strip-Down
    peak_d = max(densities)
    peak_idx = densities.index(peak_d)
    is_crescendo = (
        n_w >= 3
        and peak_d >= densities[0] + 2
        and peak_idx >= n_w - 2
        and all(densities[i + 1] >= densities[i] for i in range(peak_idx))
    )
    is_reverse_strip = (
        n_w >= 3
        and densities[0] >= 3
        and densities[-1] <= max(1, densities[0] - 2)
        and all(densities[i + 1] <= densities[i] for i in range(n_w - 1))
    )

    # 4) Classify into Familiar vs Fresh!
    uniq_bases = set(bases)
    if len(uniq_bases) == 1:
        if is_crescendo:
            fid, flbl, fam = "crescendo", "Bolero / Kasvu", "fresh"
            nudge = "Hieno jatkuva kasvu! Kokeile vielä äkillistä 2–4 tahdin hiljaista Tuhka-loppua huipun jälkeen."
        elif is_reverse_strip:
            fid, flbl, fam = "reverse_strip", "Käänteinen riisuminen", "fresh"
            nudge = "Rohkea käänteinen rakenne — kappale riisuu itsensä kauniisti kohti ydintä!"
        elif any("'" in lt for lt in letters) and n_w >= 3:
            fid, flbl, fam = "variations", "Teema & muunnelmat", "fresh"
            nudge = "Hieno muunnelmakaari — sama juuri elää uusissa muodoissa! Kokeile vielä tahtilaji- tai moodivaihtoa loppuun."
        else:
            fid, flbl, fam = "single_loop", "Toistuva looppi (A–A–A)", "familiar"
            nudge = "Tuttu yhden idean kierto — riko se joko Kasvu-kerrostamisella, uudella B-maailmalla tai käänteisellä riisumisella!"
    elif is_crescendo and len(uniq_bases) <= 2:
        fid, flbl, fam = "crescendo", "Bolero / Post-Rock Kasvu", "fresh"
        nudge = "Vahva kerrostuva nousukaari! Kokeile lisätä vielä äkkihiljaisuus + yhden äänen Tuhka-päätös."
    elif is_reverse_strip:
        fid, flbl, fam = "reverse_strip", "Käänteinen riisuminen", "fresh"
        nudge = "Harvinainen ja vaikuttava käänteinen kaari — harva biisi uskaltaa alkaa huipusta ja riisua!"
    elif has_collision:
        fid, flbl, fam = "sonata_collision", "Sonaatti (A × B Törmäys)", "fresh"
        nudge = "Hienoa! Kaksi erillistä teemaa törmäävät yhteen — voit vielä korostaa lopun koodassa sitä, kumpi maailma voitti."
    elif n_w >= 5 and bases[0] == bases[-1] and bases[1] == bases[-2] and len(uniq_bases) >= 3 and bases[n_w // 2] not in (bases[0], bases[1]):
        fid, flbl, fam = "arch", "Kaari (Bartók Arch)", "fresh"
        nudge = "Upea peilirakenne! Keskiosan ydin kantaa koko kaarta molempiin suuntiin."
    elif n_w >= 5 and bases.count(bases[0]) >= 3 and len(uniq_bases) >= 3:
        fid, flbl, fam = "rondo", "Rondo (A–B–A–C–A)", "fresh"
        nudge = "Leikkisä rondo — jokainen välihuone vie eri maailmaan ennen kotiinpaluuta!"
    elif collapsed == ["A", "B", "A"] or (len(collapsed) == 3 and collapsed[0] == collapsed[2] and collapsed[0] != collapsed[1]):
        fid, flbl, fam = "aba", "Tuttu ABA-kolmiosaisuus", "familiar"
        nudge = "Huomio: muoto alkaa olla tuttu ABA! Kokeile vaihtaa lopun A uuteen C-osaan (Matka), törmäyttää A×B päällekkäin tai jatkaa Rondo-huoneeseen C."
    elif collapsed in (["A", "B", "A", "B"], ["A", "B", "A", "B", "A"]):
        fid, flbl, fam = "abab", "Tuttu ABAB-vuorottelu", "familiar"
        nudge = "Tuttu ABAB-vuorottelu! Kokeile katkaista kierto täysin uudella C-käännekohdalla tai riisua viimeinen osa yhdeksi ääneksi."
    elif is_passacaglia:
        fid, flbl, fam = "passacaglia", "Passacaglia / Ostinato", "fresh"
        nudge = "Hypnoottinen Passacaglia — muuttumaton pohja pitää otteen kun yläkerta vaihtaa väriä!"
    elif len(uniq_bases) >= max(3, int(math.ceil(n_w * 0.75))):
        fid, flbl, fam = "through_composed", "Läpisävelletty matka", "fresh"
        nudge = "Tuore läpisävelletty matka — et jää kiertämään samaa ympyrää! Pieni kaiku alusta lopussa voi sitoa matkan jos haluat."
    else:
        fid, flbl, fam = "collage_suite", "Kollaasi / Sviitti", "fresh"
        nudge = "Rikas, yllätyksellinen episodirakenne — kokeile pelata 1–2 iskun hiljaisilla saumoilla kohtausten välissä!"

    fam_txt = "Tuttu muoto!" if fam == "familiar" else "Tuore muoto"
    summary = f"{flbl} ({seq_str}) · {fam_txt}"
    return TrackFormReport(
        sequence=seq_str,
        form_id=fid,
        form_label=flbl,
        familiarity=fam,
        sections=tuple(sections_out),
        density_arc=densities,
        nudge=nudge,
        summary=summary,
    )
