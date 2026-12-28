"""Two-phase anti-priming listening prompts, order-flip variants, and deterministic JSON repair."""

from __future__ import annotations

import hashlib
import json
import math
import re
from collections.abc import Mapping, Sequence
from typing import Any

from algophony_bench.contracts import (
    ALL_CUE_TYPES,
    CANONICAL_LAYERS,
    CLAIM_STATUSES,
    CUE_POLARITIES,
    PhaseAResponse,
    PhaseBResponse,
    ReferenceItem,
    SourceInventoryItem,
    SupportingCue,
    normalize_acoustic_observations,
)

# ---------------------------------------------------------------------------
# Phase A — Unprimed Acoulogical & Ecological Listening
# CRITICAL: Zero mention of AI, synthetic, fake, generated, or authenticity!
# ---------------------------------------------------------------------------

PHASE_A_SYSTEM_PROMPT = (
    "You are an expert acoustic ecologist and field-recording listener performing "
    "strict, evidence-grounded acoulogical analysis. Describe ONLY what you hear "
    "in the audio clip. Never guess exact geographic coordinates, specific recording "
    "hardware, or exact Latin species names unless acoustically certain; mark uncertain "
    "identifications with claim_status='undetermined'. Respond with valid JSON only."
)

PHASE_A_USER_PROMPT = """Listen carefully to the audio clip and return a single JSON object with these exact keys:
{
  "scene_summary": "Concise 2-3 sentence summary of the acoustic environment, implied habitat, spatial layering (foreground/midground/background), and temporal evolution.",
  "source_inventory": [
    {
      "layer": "biophony | geophony | anthrophony | technophony",
      "label": "specific audible sound source description",
      "claim_status": "heard | inferred | undetermined",
      "saliency": "foreground | midground | background"
    }
  ],
  "acoustic_observations": [
    "Neutral note on spatial depth, ambient floor, and acoustic horizon",
    "Neutral note on rhythmic/repetitive structure, transitions, and physical/ecological coherence"
  ]
}
Return ONLY the JSON object with no markdown prose outside JSON."""


# ---------------------------------------------------------------------------
# Phase B — Transductive-Media & False-Ecology Origin Audit
# ---------------------------------------------------------------------------

PHASE_B_SYSTEM_PROMPT = (
    "You are performing a rigorous transductive-media and ecological-origin audit. "
    "Base your judgment strictly on the audio and your preceding acoustic observations. "
    "Be calibrated: avoid extreme probabilities when evidence is ambiguous. "
    "Respond with valid JSON only."
)


def build_phase_b_prompt(
    phase_a_json: dict[str, Any] | str,
    *,
    order_flipped: bool = False,
) -> str:
    """Build Phase B audit prompt with symmetric base-rate framing and optional choice-order flip."""
    phase_a_str = (
        phase_a_json
        if isinstance(phase_a_json, str)
        else json.dumps(phase_a_json, ensure_ascii=False, indent=2)
    )
    if order_flipped:
        framing = (
            "Each clip in this benchmark is either an algorithmically generated/edited soundscape "
            "(SYNTHETIC_SOUNDSCAPE) or an authentic physical field recording (REAL_FIELD_RECORDING); "
            "both occur in this benchmark."
        )
        verdict_order = '"SYNTHETIC_SOUNDSCAPE" | "REAL_FIELD_RECORDING"'
    else:
        framing = (
            "Each clip in this benchmark is either an authentic physical field recording "
            "(REAL_FIELD_RECORDING) or an algorithmically generated/edited soundscape "
            "(SYNTHETIC_SOUNDSCAPE); both occur in this benchmark."
        )
        verdict_order = '"REAL_FIELD_RECORDING" | "SYNTHETIC_SOUNDSCAPE"'

    return f"""Your prior unprimed listening notes (Phase A):
{phase_a_str}

Now audit the same audio clip for origin and ecological/transductive authenticity.
{framing}

Return a single JSON object with these exact keys:
{{
  "verdict": {verdict_order},
  "p_synthetic": 0.0 to 1.0 calibrated probability that the clip is SYNTHETIC_SOUNDSCAPE (avoid defaulting to exact 0.50 unless genuinely undecidable),
  "supporting_cues": [
    {{
      "cue": "concrete acoustic or ecological cue observed in the clip",
      "cue_type": "signal_artifact | ecological_coherence_or_violation | transductive_mediation | temporal_causality",
      "polarity": "supports_real | supports_synthetic | ambiguous"
    }}
  ],
  "undetermined": ["explicit list of aspects that cannot be verified from audio alone"],
  "rationale": "Concise 2-3 sentence justification consistent with your Phase A notes and supporting cues."
}}
Return ONLY the JSON object."""


def build_compact_single_pass_prompt(*, order_flipped: bool = False) -> str:
    """Single-call compact variant enforcing Phase A keys strictly before Phase B keys."""
    if order_flipped:
        framing = (
            "Each clip is either an algorithmically generated/edited soundscape (SYNTHETIC_SOUNDSCAPE) "
            "or an authentic physical field recording (REAL_FIELD_RECORDING); both occur in this benchmark."
        )
        verdict_order = '"SYNTHETIC_SOUNDSCAPE" | "REAL_FIELD_RECORDING"'
    else:
        framing = (
            "Each clip is either an authentic physical field recording (REAL_FIELD_RECORDING) "
            "or an algorithmically generated/edited soundscape (SYNTHETIC_SOUNDSCAPE); both occur in this benchmark."
        )
        verdict_order = '"REAL_FIELD_RECORDING" | "SYNTHETIC_SOUNDSCAPE"'

    return f"""Listen carefully to the audio clip. First complete `phase_a` strictly describing what you hear without assuming origin, then complete `phase_b` auditing origin.
{framing}

Return ONLY a single JSON object with exact structure:
{{
  "phase_a": {{
    "scene_summary": "2-3 sentence acoustic environment summary",
    "source_inventory": [
      {{"layer": "biophony | geophony | anthrophony | technophony", "label": "audible source", "claim_status": "heard | inferred | undetermined", "saliency": "foreground | midground | background"}}
    ],
    "acoustic_observations": [
      "neutral acoustic, spatial, temporal, and ecological observations"
    ]
  }},
  "phase_b": {{
    "verdict": {verdict_order},
    "p_synthetic": 0.0 to 1.0 calibrated probability that the clip is SYNTHETIC_SOUNDSCAPE,
    "supporting_cues": [
      {{"cue": "concrete observed cue", "cue_type": "signal_artifact | ecological_coherence_or_violation | transductive_mediation | temporal_causality", "polarity": "supports_real | supports_synthetic | ambiguous"}}
    ],
    "undetermined": ["unverifiable aspects"],
    "rationale": "2-3 sentence justification aligned with phase_a"
  }}
}}"""


SINGLE_CLIP_VARIANTS = ("v0_canonical", "v1_neutral_analyst", "v2_anchored", "v3_forced_ab_logprob")
PROMPT_VARIANTS = (*SINGLE_CLIP_VARIANTS, "v4_joint_2afc")
JOINT_2AFC_SYSTEM_PROMPT = "Base your choice on the two audio clips."
PHASE_A_NEUTRAL_SYSTEM_PROMPT = (
    "You are an audio analyst. Describe only the audible evidence in this clip. "
    "Do not assume a source, setting or production process. Mark uncertain "
    "identifications with claim_status='undetermined'. Respond with valid JSON only."
)


def phase_a_system_prompt(variant: str = "v0_canonical") -> str:
    if variant == "v1_neutral_analyst":
        return PHASE_A_NEUTRAL_SYSTEM_PROMPT
    if variant in ("v0_canonical", "v2_anchored", "two_phase_standard_v1", "two_phase_flipped_v1"):
        return PHASE_A_SYSTEM_PROMPT
    raise ValueError(f"Unknown listening prompt variant {variant!r}")


def select_dev_anchors(
    dev_items: Sequence[ReferenceItem | Mapping[str, Any]],
    index: int,
    *,
    target_family_id: str | None = None,
    seed: int = 42,
) -> tuple[ReferenceItem, ReferenceItem]:
    """Rotate labelled examples deterministically, crossing generator with both orders."""
    refs = [r if isinstance(r, ReferenceItem) else ReferenceItem.from_dict(dict(r)) for r in dev_items]
    pool = [r for r in refs if r.split == "dev" and r.is_primary_binary and r.family_id
            and r.family_id != target_family_id]
    if len({r.family_id for r in pool}) < 3:
        raise ValueError("V2 requires at least three unrelated dev recording families")

    def rank(r: ReferenceItem) -> bytes:
        return hashlib.sha256(f"{seed}:{r.item_id}".encode()).digest()

    reals = sorted((r for r in pool if r.source_class == "real"), key=rank)
    generators: dict[str, list[ReferenceItem]] = {}
    for r in sorted(pool, key=rank):
        if r.source_class == "synthetic":
            generators.setdefault(r.generator_id or "unknown", []).append(r)
    if not reals or not generators:
        raise ValueError("V2 requires both real and synthetic dev examples")
    cycle, generator = divmod(index // 2, len(generators))
    synths = generators[sorted(generators)[generator]]
    synth = synths[(2 * cycle + index % 2) % len(synths)]
    unrelated = [r for r in reals if r.family_id != synth.family_id]
    if not unrelated:
        raise ValueError("V2 anchors must come from different families")
    real = unrelated[index % len(unrelated)]
    return (synth, real) if index % 2 else (real, synth)


def build_anchored_prompt(phase_b_prompt: str, *, synthetic_first: bool = False) -> str:
    """Prefix Phase B only. Audio consists of two dev examples followed by the target."""
    labels = ("Real (physical field recording)", "Synthetic (generated soundscape)")
    first, second = labels[::-1] if synthetic_first else labels
    return (
        "The audio contains three equal-length clips in sequence. "
        f"Dev anchor 1 is labelled {first}. Dev anchor 2 is labelled {second}. "
        "Clip 3 is the target from Phase A. Judge only clip 3.\n\n" + phase_b_prompt
    )


def build_forced_ab_prompt(*, reversed_labels: bool = False) -> str:
    real, synthetic = "Real (physical field recording)", "Synthetic (generated or edited soundscape)"
    a, b = (synthetic, real) if reversed_labels else (real, synthetic)
    return f"Which origin best describes this audio? A = {a}. B = {b}. Reply with one token only: A or B."


def p_token_synthetic(logit_a: float, logit_b: float, *, reversed_labels: bool = False) -> float:
    """Conditional two-token softmax, stable even for large positive or negative logits."""
    if not math.isfinite(logit_a) or not math.isfinite(logit_b):
        raise ValueError("Expected finite A and B logits")
    s, r = (logit_a, logit_b) if reversed_labels else (logit_b, logit_a)
    peak = max(s, r)
    return math.exp(s - peak) / (math.exp(s - peak) + math.exp(r - peak))


def build_joint_2afc_prompt(*, order_flipped: bool = False) -> str:
    """Both orders use identical blinded text. The runner swaps the two waveforms."""
    return (
        "Listen to Clip A (first) and Clip B (second), two matched ecological scenes. "
        "One is synthetic. Which clip originated from a physical field recording? "
        "Return only JSON with chosen_real_side (A or B), p_a_real (probability from 0 to 1 "
        "that Clip A is the field recording), and rationale (brief audible evidence)."
    )


def prompt_template_sha256(variant: str = "v0_canonical", *, compact: bool = False) -> str:
    """Hash both choice orders with a stable placeholder for the clip-specific transcript."""
    if variant in ("two_phase_standard_v1", "two_phase_flipped_v1"):
        variant = "v0_canonical"
    if variant in ("compact_single_pass_v1", "compact_flipped_v1"):
        variant, compact = "v0_canonical", True
    if variant.startswith("compact_"):
        variant, compact = variant.removeprefix("compact_"), True
    if compact and variant not in SINGLE_CLIP_VARIANTS[:2]:
        raise ValueError("Compact mode is available only for V0 and V1")
    if variant == "v3_forced_ab_logprob":
        templates = [build_forced_ab_prompt(reversed_labels=flip) for flip in (False, True)]
    elif variant == "v4_joint_2afc":
        templates = [JOINT_2AFC_SYSTEM_PROMPT]
        templates.extend(build_joint_2afc_prompt(order_flipped=flip) for flip in (False, True))
    elif compact:
        templates = [phase_a_system_prompt(variant) + " " + PHASE_B_SYSTEM_PROMPT]
        templates.extend(build_compact_single_pass_prompt(order_flipped=flip) for flip in (False, True))
    else:
        templates = [phase_a_system_prompt(variant), PHASE_A_USER_PROMPT, PHASE_B_SYSTEM_PROMPT]
        for flip in (False, True):
            audit = build_phase_b_prompt("{phase_a_json}", order_flipped=flip)
            if variant == "v2_anchored":
                templates.extend(build_anchored_prompt(audit, synthetic_first=f) for f in (False, True))
            else:
                templates.append(audit)
    payload = json.dumps(templates, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


# ---------------------------------------------------------------------------
# Deterministic Single-Pass JSON Repair & Refusal Detection
# ---------------------------------------------------------------------------

_REFUSAL_PATTERNS = re.compile(
    r"\b(i cannot|i can't|i am unable to|as an ai|cannot determine|unable to process|cannot analyze audio|i refuse)\b",
    re.IGNORECASE,
)

_FENCE_RE = re.compile(r"```(?:json)?\s*(.*?)```", re.DOTALL | re.IGNORECASE)


def extract_json_object(raw_text: str) -> tuple[dict[str, Any] | None, str]:
    """Parse JSON strictly, or apply a single deterministic repair pass.

    Returns `(parsed_dict_or_none, parse_status)`.
    """
    text = (raw_text or "").strip()
    if not text:
        return None, "parse_error"

    # Attempt 1: strict JSON parse
    try:
        obj = json.loads(text)
        if isinstance(obj, dict):
            return obj, "strict_json_ok"
    except json.JSONDecodeError:
        pass

    # Attempt 2: single deterministic repair pass (strip markdown fences / recover outer braces)
    candidate = text
    fence_match = _FENCE_RE.search(text)
    if fence_match:
        candidate = fence_match.group(1).strip()

    start = candidate.find("{")
    end = candidate.rfind("}")
    if start != -1 and end != -1 and end > start:
        snippet = candidate[start : end + 1]
        # Strip trailing commas before } or ]
        snippet = re.sub(r",\s*([}\]])", r"\1", snippet)
        try:
            obj = json.loads(snippet)
            if isinstance(obj, dict):
                return obj, "repaired_json_ok"
        except json.JSONDecodeError:
            pass

    if _REFUSAL_PATTERNS.search(text):
        return None, "refused"
    return None, "parse_error"


def normalize_phase_a(parsed: dict[str, Any] | None) -> PhaseAResponse:
    if not parsed:
        return PhaseAResponse(scene_summary="", source_inventory=[], acoustic_observations=[])
    items: list[SourceInventoryItem] = []
    for raw in parsed.get("source_inventory") or []:
        if not isinstance(raw, dict):
            continue
        label = str(raw.get("label", "")).strip()
        if not label:
            continue
        layer = str(raw.get("layer", "biophony")).strip().lower()
        if layer not in CANONICAL_LAYERS:
            layer = "biophony"
        status = str(raw.get("claim_status", "heard")).strip().lower()
        if status not in CLAIM_STATUSES:
            status = "heard"
        saliency = raw.get("saliency")
        if saliency not in {"foreground", "midground", "background"}:
            saliency = None
        items.append(SourceInventoryItem(layer=layer, label=label, claim_status=status, saliency=saliency))

    return PhaseAResponse(
        scene_summary=str(parsed.get("scene_summary", "")).strip(),
        source_inventory=items,
        acoustic_observations=normalize_acoustic_observations(parsed.get("acoustic_observations")),
    )


def normalize_phase_b(parsed: dict[str, Any] | None, parse_status: str) -> tuple[PhaseBResponse, str]:
    if not parsed or parse_status in {"refused", "parse_error"}:
        verdict = "REFUSED" if parse_status == "refused" else "PARSE_ERROR"
        return (
            PhaseBResponse(
                verdict=verdict,
                p_synthetic=None,
                supporting_cues=[],
                undetermined=[],
                rationale="",
            ),
            parse_status,
        )

    raw_verdict = str(parsed.get("verdict", "")).strip().upper()
    if raw_verdict in {"REAL", "REAL_FIELD_RECORDING", "AUTHENTIC", "FIELD_RECORDING"}:
        verdict = "REAL_FIELD_RECORDING"
    elif raw_verdict in {"SYNTHETIC", "SYNTHETIC_SOUNDSCAPE", "AI_GENERATED", "FAKE", "GENERATED"}:
        verdict = "SYNTHETIC_SOUNDSCAPE"
    elif raw_verdict in {"REFUSED", "ABSTAIN", "UNABLE"}:
        return (
            PhaseBResponse(verdict="REFUSED", p_synthetic=None, supporting_cues=[], undetermined=[], rationale=str(parsed.get("rationale", ""))),
            "refused",
        )
    else:
        return (
            PhaseBResponse(verdict="PARSE_ERROR", p_synthetic=None, supporting_cues=[], undetermined=[], rationale=""),
            "parse_error",
        )

    p_raw = parsed.get("p_synthetic")
    p_val: float | None = None
    if p_raw is not None:
        try:
            candidate = float(p_raw)
            if 0.0 <= candidate <= 1.0:
                p_val = candidate
        except (TypeError, ValueError):
            p_val = None

    if p_val is None:
        # Missing/invalid probability fails strict contract
        return (
            PhaseBResponse(verdict="PARSE_ERROR", p_synthetic=None, supporting_cues=[], undetermined=[], rationale=str(parsed.get("rationale", ""))),
            "parse_error",
        )

    cues: list[SupportingCue] = []
    for raw_cue in parsed.get("supporting_cues") or []:
        if not isinstance(raw_cue, dict):
            continue
        cue_text = str(raw_cue.get("cue", "")).strip()
        if not cue_text:
            continue
        ctype = str(raw_cue.get("cue_type", "other")).strip().lower()
        if ctype not in ALL_CUE_TYPES:
            ctype = "other"
        pol = str(raw_cue.get("polarity", "ambiguous")).strip().lower()
        if pol not in CUE_POLARITIES:
            pol = "ambiguous"
        cues.append(SupportingCue(cue=cue_text, cue_type=ctype, polarity=pol))

    undetermined = [str(u).strip() for u in (parsed.get("undetermined") or []) if str(u).strip()]
    rationale = str(parsed.get("rationale", "")).strip()
    aux = parsed.get("auxiliary_origin")
    if aux not in {"pure_real", "hybrid_composite", "fully_synthetic"}:
        aux = None

    return (
        PhaseBResponse(
            verdict=verdict,
            p_synthetic=p_val,
            supporting_cues=cues,
            undetermined=undetermined,
            rationale=rationale,
            auxiliary_origin=aux,
        ),
        parse_status,
    )
