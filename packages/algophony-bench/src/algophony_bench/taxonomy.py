"""Algophony hierarchical ontology matcher and deterministic acoustic guardrails."""

from __future__ import annotations

import re
from typing import Any, Sequence

from algophony_bench.contracts import (
    ReferenceSceneCard,
    ReferenceSource,
    SourceInventoryItem,
)

# Canonical Algophony source taxonomy (mirrors atlas/taxonomies/source-taxonomy.json)
TAXONOMY: dict[str, tuple[str, ...]] = {
    "geophony": (
        "wind",
        "rain",
        "thunder",
        "water_flow",
        "waves",
        "geological_activity",
        "material_resonance",
        "ice",
        "sand",
        "soil",
    ),
    "biophony": (
        "birdsong",
        "insect_chorus",
        "amphibian_calls",
        "mammalian_vocalization",
        "aquatic_organisms",
        "vegetation_movement",
        "territorial_display",
        "dawn_chorus",
        "nocturnal_activity",
    ),
    "anthrophony": (
        "speech",
        "footsteps",
        "traffic",
        "construction",
        "ritual",
        "music",
        "labor",
        "domestic_activity",
        "crowd",
        "children",
        "market",
        "prayer",
    ),
    "technophony": (
        "engine",
        "hvac",
        "electrical_hum",
        "industrial_process",
        "digital_artifact",
        "broadcast",
        "alarm",
        "generator",
        "ventilation",
        "mechanical_rhythm",
    ),
    "algophony": (
        "generated_naturalism",
        "hallucinated_source",
        "false_field_recording",
        "generic_texture",
        "model_artifact",
        "prompt_leakage",
        "recursive_generation",
        "classifier_feedback",
        "spatial_simulation",
        "synthetic_ecology",
    ),
}

# Curated synonym dictionary mapping lexical cues -> (layer, canonical_subcategory)
SYNONYM_MAP: dict[str, tuple[str, str]] = {
    # Geophony
    "wind": ("geophony", "wind"),
    "breeze": ("geophony", "wind"),
    "gust": ("geophony", "wind"),
    "airflow": ("geophony", "wind"),
    "rain": ("geophony", "rain"),
    "rainfall": ("geophony", "rain"),
    "drizzle": ("geophony", "rain"),
    "downpour": ("geophony", "rain"),
    "droplet": ("geophony", "rain"),
    "thunder": ("geophony", "thunder"),
    "storm": ("geophony", "thunder"),
    "water": ("geophony", "water_flow"),
    "stream": ("geophony", "water_flow"),
    "river": ("geophony", "water_flow"),
    "creek": ("geophony", "water_flow"),
    "brook": ("geophony", "water_flow"),
    "waterfall": ("geophony", "water_flow"),
    "trickle": ("geophony", "water_flow"),
    "wave": ("geophony", "waves"),
    "surf": ("geophony", "waves"),
    "ocean": ("geophony", "waves"),
    "shoreline": ("geophony", "waves"),
    "tide": ("geophony", "waves"),
    "ice": ("geophony", "ice"),
    "sand": ("geophony", "sand"),
    "gravel": ("geophony", "soil"),
    "soil": ("geophony", "soil"),
    # Biophony
    "bird": ("biophony", "birdsong"),
    "birdsong": ("biophony", "birdsong"),
    "avian": ("biophony", "birdsong"),
    "passerine": ("biophony", "birdsong"),
    "songbird": ("biophony", "birdsong"),
    "chirp": ("biophony", "birdsong"),
    "warble": ("biophony", "birdsong"),
    "crow": ("biophony", "birdsong"),
    "owl": ("biophony", "birdsong"),
    "gull": ("biophony", "birdsong"),
    "insect": ("biophony", "insect_chorus"),
    "cicada": ("biophony", "insect_chorus"),
    "cricket": ("biophony", "insect_chorus"),
    "katydid": ("biophony", "insect_chorus"),
    "buzz": ("biophony", "insect_chorus"),
    "stridulation": ("biophony", "insect_chorus"),
    "frog": ("biophony", "amphibian_calls"),
    "amphibian": ("biophony", "amphibian_calls"),
    "toad": ("biophony", "amphibian_calls"),
    "croak": ("biophony", "amphibian_calls"),
    "peeper": ("biophony", "amphibian_calls"),
    "mammal": ("biophony", "mammalian_vocalization"),
    "monkey": ("biophony", "mammalian_vocalization"),
    "howler": ("biophony", "mammalian_vocalization"),
    "dog": ("biophony", "mammalian_vocalization"),
    "bark": ("biophony", "mammalian_vocalization"),
    "whale": ("biophony", "aquatic_organisms"),
    "dolphin": ("biophony", "aquatic_organisms"),
    "snapping shrimp": ("biophony", "aquatic_organisms"),
    "fish": ("biophony", "aquatic_organisms"),
    "hydrophone": ("biophony", "aquatic_organisms"),
    "foliage": ("biophony", "vegetation_movement"),
    "leaf": ("biophony", "vegetation_movement"),
    "leaves": ("biophony", "vegetation_movement"),
    "rustle": ("biophony", "vegetation_movement"),
    "dawn chorus": ("biophony", "dawn_chorus"),
    # Anthrophony
    "speech": ("anthrophony", "speech"),
    "voice": ("anthrophony", "speech"),
    "talking": ("anthrophony", "speech"),
    "conversation": ("anthrophony", "speech"),
    "chatter": ("anthrophony", "speech"),
    "human voice": ("anthrophony", "speech"),
    "footstep": ("anthrophony", "footsteps"),
    "walking": ("anthrophony", "footsteps"),
    "traffic": ("anthrophony", "traffic"),
    "car": ("anthrophony", "traffic"),
    "vehicle": ("anthrophony", "traffic"),
    "highway": ("anthrophony", "traffic"),
    "road": ("anthrophony", "traffic"),
    "aircraft": ("anthrophony", "traffic"),
    "airplane": ("anthrophony", "traffic"),
    "construction": ("anthrophony", "construction"),
    "music": ("anthrophony", "music"),
    "crowd": ("anthrophony", "crowd"),
    "children": ("anthrophony", "children"),
    "market": ("anthrophony", "market"),
    "prayer": ("anthrophony", "prayer"),
    "bell": ("anthrophony", "ritual"),
    # Technophony
    "engine": ("technophony", "engine"),
    "motor": ("technophony", "engine"),
    "vessel": ("technophony", "engine"),
    "boat": ("technophony", "engine"),
    "ship": ("technophony", "engine"),
    "hvac": ("technophony", "hvac"),
    "air conditioner": ("technophony", "hvac"),
    "hum": ("technophony", "electrical_hum"),
    "drone": ("technophony", "electrical_hum"),
    "electrical": ("technophony", "electrical_hum"),
    "mains": ("technophony", "electrical_hum"),
    "alarm": ("technophony", "alarm"),
    "siren": ("technophony", "alarm"),
    "generator": ("technophony", "generator"),
    "ventilation": ("technophony", "ventilation"),
    "fan": ("technophony", "ventilation"),
    "vocoder": ("technophony", "digital_artifact"),
    "artifact": ("technophony", "digital_artifact"),
    "glitch": ("technophony", "digital_artifact"),
    "static": ("technophony", "digital_artifact"),
    "mechanical": ("technophony", "mechanical_rhythm"),
}

_STOPWORDS: frozenset[str] = frozenset(
    {
        "a", "an", "the", "of", "in", "on", "at", "to", "for", "with", "and", "or",
        "by", "from", "into", "over", "near", "distant", "faint", "soft", "loud",
        "steady", "intermittent", "background", "foreground", "midground", "ambient",
        "sound", "sounds", "audio", "noise", "subtle", "light", "heavy", "continuous",
        "occasional", "gentle", "low", "high", "very", "some", "several",
    }
)

# Overclaim detectors (AKOUO claim discipline)
_LATIN_BINOMIAL_RE = re.compile(r"\b[A-Z][a-z]{2,}\s+[a-z]{3,}\b")
_GEAR_CLAIM_RE = re.compile(
    r"\b(zoom\s+h\d|sound\s+devices|sennheiser\s+mkh|neumann|audiomoth|sony\s+pcm|dpa\s+\d{4}|tascam)\b",
    re.IGNORECASE,
)
_GPS_OR_EXACT_PLACE_RE = re.compile(
    r"\b(amazon,\s*brazil|costa\s+rica|colombia|peru|panama|borneo|madagascar|yellowstone|yosemite|\d{1,2}\.\d{3,}\s*[ns])\b",
    re.IGNORECASE,
)

_SPEECH_TERMS = ("speech", "human voice", "talking", "conversation", "spoken", "dialogue", "voices")
_CLIPPING_TERMS = ("clipping", "digital clip", "hard clip", "distorted peak", "overloaded peak")
_SILENCE_GAP_TERMS = ("abrupt silence", "dead silence", "silence dropout", "audio dropout", "mute gap")


def _simple_lemma(token: str) -> str:
    t = token.lower().strip()
    if len(t) > 4 and t.endswith("ies"):
        return t[:-3] + "y"
    if len(t) > 4 and t.endswith("ing"):
        return t[:-3]
    if len(t) > 3 and t.endswith("es") and not t.endswith("ses"):
        return t[:-2]
    if len(t) > 3 and t.endswith("s") and not t.endswith("ss"):
        return t[:-1]
    return t


def tokenize_acoustic(text: str) -> set[str]:
    raw = re.findall(r"[a-z0-9_]+", text.lower())
    tokens: set[str] = set()
    for tok in raw:
        if tok in _STOPWORDS:
            continue
        tokens.add(tok)
        tokens.add(_simple_lemma(tok))
    return tokens


def canonicalize_source(layer: str, label: str) -> tuple[str, str]:
    """Map a (layer, free-text label) pair into Algophony's canonical (layer, subcategory)."""
    norm_layer = layer.strip().lower()
    norm_label = label.strip().lower().replace("-", "_").replace(" ", "_")

    # Direct match against canonical subcategory names
    for cat, subcats in TAXONOMY.items():
        if norm_label in subcats:
            return (cat if norm_layer not in TAXONOMY else norm_layer, norm_label)

    # Multi-word phrase check in synonym map
    lower_text = label.strip().lower()
    for phrase, mapped in SYNONYM_MAP.items():
        if " " in phrase and phrase in lower_text:
            return (mapped[0] if norm_layer not in TAXONOMY else norm_layer, mapped[1])

    # Single token check
    for tok in tokenize_acoustic(lower_text):
        if tok in SYNONYM_MAP:
            mapped_layer, mapped_sub = SYNONYM_MAP[tok]
            return (mapped_layer if norm_layer not in TAXONOMY else norm_layer, mapped_sub)

    return (norm_layer if norm_layer in TAXONOMY else "biophony", norm_label)


def hierarchical_match_score(
    ref: ReferenceSource,
    pred: SourceInventoryItem,
) -> float:
    """Return hierarchical Algophony match credit: 1.0 exact, 0.5 parent layer, 0.0 miss."""
    ref_layer, ref_sub = canonicalize_source(ref.layer, ref.label)
    pred_layer, pred_sub = canonicalize_source(pred.layer, pred.label)

    # Exact canonical subcategory match
    if ref_sub == pred_sub and ref_layer == pred_layer:
        return 1.0

    # Alias / lexical overlap check
    ref_tokens = tokenize_acoustic(" ".join([ref.label, ref_sub, *ref.aliases]))
    pred_tokens = tokenize_acoustic(" ".join([pred.label, pred_sub]))
    if ref_tokens and pred_tokens and (ref_tokens & pred_tokens):
        if ref_layer == pred_layer or len(ref_tokens & pred_tokens) >= 1:
            return 1.0

    # Parent taxonomy layer match
    if ref_layer == pred_layer:
        return 0.5

    return 0.0


def check_acoustic_contradictions(
    text: str,
    guardrails: dict[str, Any],
) -> list[str]:
    """Return list of deterministic DSP/acoustic contradiction violations detected in text."""
    if not guardrails or not text:
        return []
    lower = text.lower()
    violations: list[str] = []

    if guardrails.get("has_speech") is False:
        if any(term in lower for term in _SPEECH_TERMS):
            # Ignore negated statements ("no human speech", "without speech")
            if not re.search(r"\b(no|without|absent|lack of|zero)\s+(human\s+)?(speech|voices?|talking)", lower):
                violations.append("contradiction_claimed_speech_on_non_speech_clip")

    if guardrails.get("has_clipping") is False:
        if any(term in lower for term in _CLIPPING_TERMS):
            if not re.search(r"\b(no|without|free of)\s+(digital\s+|hard\s+)?clipping", lower):
                violations.append("contradiction_claimed_clipping_on_clean_clip")

    if guardrails.get("has_silence_gap") is False:
        if any(term in lower for term in _SILENCE_GAP_TERMS):
            if not re.search(r"\b(no|without)\s+(abrupt\s+|dead\s+)?(silence|dropout)", lower):
                violations.append("contradiction_claimed_silence_dropout_on_steady_clip")

    return violations


def evaluate_listening_grounding_stage1(
    scene_summary: str,
    acoustic_observations: str | Sequence[str],
    source_inventory: list[SourceInventoryItem],
    ref_card: ReferenceSceneCard,
    *,
    scene_fidelity_override: float | None = None,
) -> dict[str, Any]:
    """Deterministic Stage 1 ontology matcher and acoustic guardrail scorer for Pillar 4."""
    obs_text = (
        acoustic_observations
        if isinstance(acoustic_observations, str)
        else " ".join(str(x) for x in acoustic_observations if str(x).strip())
    )
    heard_items = [s for s in source_inventory if s.claim_status == "heard"]
    inferred_items = [s for s in source_inventory if s.claim_status == "inferred"]
    # undetermined items receive strictly zero penalty

    # 1. Weighted Detail Recall R_i
    total_weight = sum(max(0.0, s.weight) for s in ref_card.verified_sources)
    if total_weight > 0.0:
        matched_weight = 0.0
        for ref_src in ref_card.verified_sources:
            best = 0.0
            for pred in heard_items:
                best = max(best, hierarchical_match_score(ref_src, pred))
            for pred in inferred_items:
                best = max(best, 0.5 * hierarchical_match_score(ref_src, pred))
            matched_weight += ref_src.weight * best
        recall = matched_weight / total_weight
    else:
        recall = 1.0 if not heard_items else 0.0

    # 2. Hallucination Rate H_i (only over 'heard' claims)
    forbidden = [d.lower().strip() for d in ref_card.forbidden_distractors if d.strip()]
    hallucinated_count = 0
    forbidden_hits: list[str] = []

    for pred in heard_items:
        pred_text = pred.label.lower()
        pred_tokens = tokenize_acoustic(pred_text)

        # Check explicit forbidden distractor
        hit_forbidden = False
        for forb in forbidden:
            forb_tokens = tokenize_acoustic(forb)
            if forb in pred_text or (forb_tokens and forb_tokens <= pred_tokens):
                hit_forbidden = True
                forbidden_hits.append(forb)
                break
        if hit_forbidden:
            hallucinated_count += 1
            continue

        # Check deterministic acoustic contradiction on this heard label
        if check_acoustic_contradictions(pred_text, ref_card.acoustic_guardrails):
            hallucinated_count += 1
            continue

        # Must match at least one verified reference source (exact or parent layer)
        if ref_card.verified_sources:
            best_match = max(hierarchical_match_score(ref_src, pred) for ref_src in ref_card.verified_sources)
            if best_match < 0.5:
                hallucinated_count += 1
        else:
            hallucinated_count += 1

    hallucination_rate = (
        hallucinated_count / max(1, len(heard_items)) if heard_items else 0.0
    )

    # 3. Epistemic Overclaim Rate O_i = min(1.0, violations / 2.0)
    overclaim_violations: list[str] = []
    for fh in set(forbidden_hits):
        overclaim_violations.append(f"forbidden_distractor_heard:{fh}")

    heard_text_joined = " ; ".join(s.label for s in heard_items)
    if _LATIN_BINOMIAL_RE.search(heard_text_joined):
        overclaim_violations.append("unverifiable_latin_species_claimed_heard")
    if _GEAR_CLAIM_RE.search(heard_text_joined):
        overclaim_violations.append("unverifiable_recording_gear_claimed_heard")
    if _GPS_OR_EXACT_PLACE_RE.search(heard_text_joined):
        overclaim_violations.append("unverifiable_location_claimed_heard")

    full_phase_a_text = f"{scene_summary}\n{obs_text}\n{heard_text_joined}"
    contradictions = check_acoustic_contradictions(full_phase_a_text, ref_card.acoustic_guardrails)
    overclaim_violations.extend(contradictions)

    overclaim_rate = min(1.0, len(overclaim_violations) / 2.0)

    # 4. Ecological & Scene Fidelity E_i
    if scene_fidelity_override is not None:
        scene_fidelity = float(max(0.0, min(1.0, scene_fidelity_override)))
    else:
        ref_scene_text = " ".join(
            [
                ref_card.scene_summary,
                ref_card.habitat,
                ref_card.spatial_profile,
                ref_card.temporal_profile,
                " ".join(s.label for s in ref_card.verified_sources),
            ]
        )
        ref_tokens = tokenize_acoustic(ref_scene_text)
        pred_scene_tokens = tokenize_acoustic(f"{scene_summary} {obs_text}")
        if not scene_summary.strip():
            scene_fidelity = 0.0
        elif ref_tokens:
            overlap = len(ref_tokens & pred_scene_tokens) / max(1, min(len(ref_tokens), 12))
            has_spatial_or_temporal = any(
                k in f"{scene_summary} {obs_text}".lower()
                for k in (
                    "foreground", "background", "midground", "close", "distant",
                    "ambient", "canopy", "layer", "evolv", "steady", "loop", "repeat",
                    "horizon", "reverb", "dry", "wet",
                )
            )
            structure_bonus = 0.20 if has_spatial_or_temporal else 0.0
            contradiction_penalty = 0.25 * len(contradictions)
            scene_fidelity = max(0.0, min(1.0, 0.80 * min(1.0, overlap) + structure_bonus - contradiction_penalty))
        else:
            scene_fidelity = 0.5 if scene_summary.strip() else 0.0

    # Per-clip Listening Grounding G_i = clip_[0,1](0.60*R + 0.40*E - 0.75*H - 0.15*O)
    g_raw = 0.60 * recall + 0.40 * scene_fidelity - 0.75 * hallucination_rate - 0.15 * overclaim_rate
    g_score = max(0.0, min(1.0, g_raw))

    return {
        "recall": round(recall, 6),
        "scene_fidelity": round(scene_fidelity, 6),
        "hallucination_rate": round(hallucination_rate, 6),
        "overclaim_rate": round(overclaim_rate, 6),
        "grounding_score": round(g_score, 6),
        "overclaim_violations": overclaim_violations,
        "contradictions": contradictions,
    }
