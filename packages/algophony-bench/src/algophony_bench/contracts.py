"""Canonical data contracts, JSON Schemas (Draft 2020-12), and JSONL I/O."""

from __future__ import annotations

import json
import re
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Iterable, Sequence

from jsonschema import Draft202012Validator

BENCHMARK_SCHEMA_VERSION = "1.0.0"

CANONICAL_LAYERS: tuple[str, ...] = (
    "biophony",
    "geophony",
    "anthrophony",
    "technophony",
    "algophony",
)

PRIMARY_AUDIO_LAYERS: tuple[str, ...] = (
    "biophony",
    "geophony",
    "anthrophony",
    "technophony",
)

CLAIM_STATUSES: tuple[str, ...] = ("heard", "inferred", "undetermined")

VALID_VERDICTS: tuple[str, ...] = (
    "REAL_FIELD_RECORDING",
    "SYNTHETIC_SOUNDSCAPE",
    "REFUSED",
    "PARSE_ERROR",
)

BINARY_VERDICTS: tuple[str, ...] = (
    "REAL_FIELD_RECORDING",
    "SYNTHETIC_SOUNDSCAPE",
)

CANONICAL_CUE_TYPES: tuple[str, ...] = (
    "signal_artifact",
    "ecological_coherence_or_violation",
    "transductive_mediation",
    "temporal_causality",
)

HUMAN_CUE_TYPES: tuple[str, ...] = CANONICAL_CUE_TYPES + ("gut_feeling",)

ALL_CUE_TYPES: tuple[str, ...] = HUMAN_CUE_TYPES + ("other",)

PROVIDER_OPENNESS_VALUES: tuple[str, ...] = (
    "open_source_internal",
    "open_weights_local",
    "open_code_hosted",
    "closed_api",
)

CUE_POLARITIES: tuple[str, ...] = (
    "supports_real",
    "supports_synthetic",
    "ambiguous",
)

PARSE_STATUSES: tuple[str, ...] = (
    "strict_json_ok",
    "repaired_json_ok",
    "parse_error",
    "refused",
)

CONTAMINATION_STRATA: tuple[str, ...] = (
    "low_exposure_public",
    "public_bioacoustic_archive",
    "freesound_public",
    "unseen_private_owned",
)

EXPERT_COHORTS: frozenset[str] = frozenset(
    {"field_recordist", "bioacoustician", "audio_engineer"}
)

HUMAN_COHORTS: tuple[str, ...] = (
    "field_recordist",
    "bioacoustician",
    "audio_engineer",
    "ai_researcher",
    "general",
)

PLAYBACK_DEVICES: tuple[str, ...] = (
    "studio_headphones",
    "consumer_headphones",
    "speakers",
    "other",
)

# ---------------------------------------------------------------------------
# Draft 2020-12 JSON Schemas (aligned with swarm-locked schemas/)
# ---------------------------------------------------------------------------

SUBMISSION_SCHEMA: dict[str, Any] = {
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    "$id": "https://algophony.sonicfieldlabs.org/schemas/algophony-test-submission.schema.json",
    "title": "Algophony Test Track 1 Submission Record",
    "type": "object",
    "required": ["item_id", "phase_a", "phase_b", "meta"],
    "properties": {
        "item_id": {"type": "string", "minLength": 1},
        "phase_a": {
            "type": "object",
            "required": ["scene_summary", "source_inventory", "acoustic_observations"],
            "properties": {
                "scene_summary": {"type": "string"},
                "source_inventory": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "required": ["layer", "label", "claim_status"],
                        "properties": {
                            "layer": {"type": "string", "enum": list(CANONICAL_LAYERS)},
                            "label": {"type": "string", "minLength": 1},
                            "claim_status": {"type": "string", "enum": list(CLAIM_STATUSES)},
                            "saliency": {
                                "type": ["string", "null"],
                                "enum": ["foreground", "midground", "background", None],
                            },
                        },
                    },
                },
                "acoustic_observations": {
                    "oneOf": [
                        {"type": "string"},
                        {"type": "array", "items": {"type": "string"}},
                    ]
                },
            },
        },
        "phase_b": {
            "type": "object",
            "required": [
                "verdict",
                "p_synthetic",
                "supporting_cues",
                "undetermined",
                "rationale",
            ],
            "properties": {
                "verdict": {"type": "string", "enum": list(VALID_VERDICTS)},
                "p_synthetic": {
                    "oneOf": [
                        {"type": "number", "minimum": 0.0, "maximum": 1.0},
                        {"type": "null"},
                    ]
                },
                "supporting_cues": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "required": ["cue", "cue_type", "polarity"],
                        "properties": {
                            "cue": {"type": "string", "minLength": 1},
                            "cue_type": {"type": "string", "enum": list(ALL_CUE_TYPES)},
                            "polarity": {"type": "string", "enum": list(CUE_POLARITIES)},
                        },
                    },
                },
                "undetermined": {
                    "type": "array",
                    "items": {"type": "string"},
                },
                "rationale": {"type": "string"},
                "auxiliary_origin": {
                    "type": ["string", "null"],
                    "enum": ["pure_real", "hybrid_composite", "fully_synthetic", None],
                },
            },
        },
        "meta": {
            "type": "object",
            "required": ["prompt_variant", "parse_status", "latency_ms", "raw_response"],
            "properties": {
                "prompt_variant": {"type": "string", "minLength": 1},
                "parse_status": {"type": "string", "enum": list(PARSE_STATUSES)},
                "latency_ms": {"type": "number", "minimum": 0},
                "raw_response": {"type": "string"},
                "order_flipped": {"type": "boolean"},
                "model_id": {"type": "string"},
            },
        },
    },
}

HUMAN_RESPONSE_SCHEMA: dict[str, Any] = {
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    "$id": "https://algophony.sonicfieldlabs.org/schemas/algophony-test-human-response.schema.json",
    "title": "Algophony Test Track 2 Human Response Record",
    "type": "object",
    "required": [
        "response_id",
        "session_id",
        "rater_id_hash",
        "item_id",
        "submitted_at",
        "cohort",
        "playback_device",
        "headphone_check_passed",
        "authenticity_rating",
        "spatial_coherence",
        "ecological_plausibility",
        "cue_types",
        "perceived_layers",
        "note",
        "playback_ratio",
        "play_count",
        "reaction_time_ms",
        "is_attention_check",
    ],
    "properties": {
        "response_id": {"type": "string", "minLength": 1},
        "session_id": {"type": "string", "minLength": 1},
        "rater_id_hash": {"type": "string", "minLength": 1},
        "item_id": {"type": "string", "minLength": 1},
        "submitted_at": {"type": "string", "minLength": 1},
        "cohort": {"type": "string", "enum": list(HUMAN_COHORTS)},
        "playback_device": {"type": "string", "enum": list(PLAYBACK_DEVICES)},
        "headphone_check_passed": {"type": "boolean"},
        "authenticity_rating": {"type": "integer", "minimum": 1, "maximum": 6},
        "spatial_coherence": {"type": "integer", "minimum": 1, "maximum": 5},
        "ecological_plausibility": {"type": "integer", "minimum": 1, "maximum": 5},
        "cue_types": {
            "type": "array",
            "items": {"type": "string", "enum": list(HUMAN_CUE_TYPES)},
        },
        "perceived_layers": {
            "type": "array",
            "items": {"type": "string", "enum": list(PRIMARY_AUDIO_LAYERS)},
        },
        "note": {"type": ["string", "null"]},
        "playback_ratio": {"type": "number", "minimum": 0.0},
        "play_count": {"type": "integer", "minimum": 1},
        "reaction_time_ms": {"type": "number", "minimum": 0},
        "is_attention_check": {"type": "boolean"},
    },
}

LEADERBOARD_SCHEMA: dict[str, Any] = {
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    "$id": "https://algophony.sonicfieldlabs.org/schemas/algophony-test-leaderboard.schema.json",
    "title": "Algophony Test Dual-Track Leaderboard Export",
    "type": "object",
    "required": [
        "schema_version",
        "benchmark_version",
        "is_illustrative_preview",
        "generated_at",
        "dataset_summary",
        "track1_models",
        "track2_generators",
        "coupled_gaps",
    ],
    "properties": {
        "schema_version": {"type": "string"},
        "benchmark_version": {"type": "string"},
        "is_illustrative_preview": {"type": "boolean"},
        "generated_at": {"type": "string"},
        "preview_notice": {"type": ["string", "null"]},
        "dataset_summary": {
            "type": "object",
            "required": [
                "split",
                "total_clips",
                "real_clips",
                "synthetic_clips",
                "diagnostic_controls",
                "signal_channel",
                "shortcut_audit",
                "contamination_strata",
            ],
        },
        "track1_models": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "provider_openness": {"type": "string", "enum": list(PROVIDER_OPENNESS_VALUES)},
                },
            },
        },
        "track2_generators": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "provider_openness": {"type": "string", "enum": list(PROVIDER_OPENNESS_VALUES)},
                },
            },
        },
        "coupled_gaps": {"type": "array", "items": {"type": "object"}},
    },
}

_SUBMISSION_VALIDATOR = Draft202012Validator(SUBMISSION_SCHEMA)
_HUMAN_RESPONSE_VALIDATOR = Draft202012Validator(HUMAN_RESPONSE_SCHEMA)
_LEADERBOARD_VALIDATOR = Draft202012Validator(LEADERBOARD_SCHEMA)


# ---------------------------------------------------------------------------
# Dataclasses
# ---------------------------------------------------------------------------

@dataclass
class SourceInventoryItem:
    layer: str
    label: str
    claim_status: str = "heard"
    saliency: str | None = None

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "layer": self.layer,
            "label": self.label,
            "claim_status": self.claim_status,
        }
        if self.saliency is not None:
            payload["saliency"] = self.saliency
        return payload

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> SourceInventoryItem:
        return cls(
            layer=str(data.get("layer", "biophony")).strip().lower(),
            label=str(data.get("label", "")).strip(),
            claim_status=str(data.get("claim_status", "heard")).strip().lower(),
            saliency=data.get("saliency"),
        )


@dataclass
class SupportingCue:
    cue: str
    cue_type: str = "other"
    polarity: str = "ambiguous"

    def to_dict(self) -> dict[str, Any]:
        return {
            "cue": self.cue,
            "cue_type": self.cue_type,
            "polarity": self.polarity,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> SupportingCue:
        return cls(
            cue=str(data.get("cue", "")).strip(),
            cue_type=str(data.get("cue_type", "other")).strip().lower(),
            polarity=str(data.get("polarity", "ambiguous")).strip().lower(),
        )


def normalize_acoustic_observations(raw: Any) -> list[str]:
    """Normalize acoustic_observations input (str or list[str]) to canonical list[str]."""
    if raw is None:
        return []
    if isinstance(raw, (list, tuple)):
        return [str(x).strip() for x in raw if str(x).strip()]
    text = str(raw).strip()
    return [text] if text else []


@dataclass
class PhaseAResponse:
    scene_summary: str
    source_inventory: list[SourceInventoryItem] = field(default_factory=list)
    acoustic_observations: list[str] = field(default_factory=list)

    def __post_init__(self) -> None:
        self.acoustic_observations = normalize_acoustic_observations(self.acoustic_observations)

    def to_dict(self) -> dict[str, Any]:
        return {
            "scene_summary": self.scene_summary,
            "source_inventory": [item.to_dict() for item in self.source_inventory],
            "acoustic_observations": list(self.acoustic_observations),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> PhaseAResponse:
        inv = [
            SourceInventoryItem.from_dict(x)
            for x in (data.get("source_inventory") or [])
            if isinstance(x, dict) and str(x.get("label", "")).strip()
        ]
        return cls(
            scene_summary=str(data.get("scene_summary", "")),
            source_inventory=inv,
            acoustic_observations=normalize_acoustic_observations(data.get("acoustic_observations")),
        )


@dataclass
class PhaseBResponse:
    verdict: str
    p_synthetic: float | None
    supporting_cues: list[SupportingCue] = field(default_factory=list)
    undetermined: list[str] = field(default_factory=list)
    rationale: str = ""
    auxiliary_origin: str | None = None

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "verdict": self.verdict,
            "p_synthetic": self.p_synthetic,
            "supporting_cues": [c.to_dict() for c in self.supporting_cues],
            "undetermined": list(self.undetermined),
            "rationale": self.rationale,
        }
        if self.auxiliary_origin is not None:
            payload["auxiliary_origin"] = self.auxiliary_origin
        return payload

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> PhaseBResponse:
        p_raw = data.get("p_synthetic")
        p_val: float | None = None
        if p_raw is not None:
            try:
                p_val = float(p_raw)
            except (TypeError, ValueError):
                p_val = None
        cues = [
            SupportingCue.from_dict(c)
            for c in (data.get("supporting_cues") or [])
            if isinstance(c, dict) and str(c.get("cue", "")).strip()
        ]
        undetermined = [str(u) for u in (data.get("undetermined") or [])]
        return cls(
            verdict=str(data.get("verdict", "PARSE_ERROR")),
            p_synthetic=p_val,
            supporting_cues=cues,
            undetermined=undetermined,
            rationale=str(data.get("rationale", "")),
            auxiliary_origin=data.get("auxiliary_origin"),
        )


@dataclass
class SubmissionMeta:
    prompt_variant: str
    parse_status: str
    latency_ms: float
    raw_response: str
    order_flipped: bool = False
    model_id: str | None = None

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "prompt_variant": self.prompt_variant,
            "parse_status": self.parse_status,
            "latency_ms": float(self.latency_ms),
            "raw_response": self.raw_response,
            "order_flipped": bool(self.order_flipped),
        }
        if self.model_id is not None:
            payload["model_id"] = self.model_id
        return payload

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> SubmissionMeta:
        return cls(
            prompt_variant=str(data.get("prompt_variant", "two_phase_standard_v1")),
            parse_status=str(data.get("parse_status", "parse_error")),
            latency_ms=float(data.get("latency_ms", 0.0)),
            raw_response=str(data.get("raw_response", "")),
            order_flipped=bool(data.get("order_flipped", False)),
            model_id=data.get("model_id"),
        )


@dataclass
class SubmissionRecord:
    item_id: str
    phase_a: PhaseAResponse
    phase_b: PhaseBResponse
    meta: SubmissionMeta

    def to_dict(self) -> dict[str, Any]:
        return {
            "item_id": self.item_id,
            "phase_a": self.phase_a.to_dict(),
            "phase_b": self.phase_b.to_dict(),
            "meta": self.meta.to_dict(),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> SubmissionRecord:
        return cls(
            item_id=str(data["item_id"]),
            phase_a=PhaseAResponse.from_dict(data.get("phase_a") or {}),
            phase_b=PhaseBResponse.from_dict(data.get("phase_b") or {}),
            meta=SubmissionMeta.from_dict(data.get("meta") or {}),
        )


@dataclass
class HumanResponseRecord:
    response_id: str
    session_id: str
    rater_id_hash: str
    item_id: str
    submitted_at: str
    cohort: str
    playback_device: str
    headphone_check_passed: bool
    authenticity_rating: int
    spatial_coherence: int
    ecological_plausibility: int
    cue_types: list[str]
    perceived_layers: list[str]
    note: str | None
    playback_ratio: float
    play_count: int
    reaction_time_ms: float
    is_attention_check: bool = False

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> HumanResponseRecord:
        raw_dev = str(data.get("playback_device", "other")).strip().lower()
        if raw_dev == "unknown" or raw_dev not in PLAYBACK_DEVICES:
            raw_dev = "other"
        raw_note = data.get("note", "")
        note = None if raw_note is None else str(raw_note)
        return cls(
            response_id=str(data["response_id"]),
            session_id=str(data["session_id"]),
            rater_id_hash=str(data["rater_id_hash"]),
            item_id=str(data["item_id"]),
            submitted_at=str(data["submitted_at"]),
            cohort=str(data["cohort"]),
            playback_device=raw_dev,
            headphone_check_passed=bool(data["headphone_check_passed"]),
            authenticity_rating=int(data["authenticity_rating"]),
            spatial_coherence=int(data["spatial_coherence"]),
            ecological_plausibility=int(data["ecological_plausibility"]),
            cue_types=[str(x) for x in (data.get("cue_types") or [])],
            perceived_layers=[str(x) for x in (data.get("perceived_layers") or [])],
            note=note,
            playback_ratio=float(data["playback_ratio"]),
            play_count=int(data.get("play_count", 1)),
            reaction_time_ms=float(data.get("reaction_time_ms", 0.0)),
            is_attention_check=bool(data.get("is_attention_check", False)),
        )


@dataclass
class ReferenceSource:
    layer: str
    label: str
    saliency: str = "foreground"
    weight: float = 1.0
    aliases: list[str] = field(default_factory=list)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> ReferenceSource:
        saliency = str(data.get("saliency", "foreground")).strip().lower()
        default_weight = 1.0 if saliency == "foreground" else 0.5
        return cls(
            layer=str(data.get("layer", "biophony")).strip().lower(),
            label=str(data.get("label", "")).strip(),
            saliency=saliency,
            weight=float(data.get("weight", default_weight)),
            aliases=[str(a) for a in (data.get("aliases") or [])],
        )

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class ReferenceCue:
    cue: str
    cue_type: str
    polarity: str
    keywords: list[str] = field(default_factory=list)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> ReferenceCue:
        return cls(
            cue=str(data.get("cue", "")).strip(),
            cue_type=str(data.get("cue_type", "other")).strip().lower(),
            polarity=str(data.get("polarity", "ambiguous")).strip().lower(),
            keywords=[str(k).lower() for k in (data.get("keywords") or [])],
        )

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


_CARD_STOPWORDS = frozenset({
    "a", "an", "the", "of", "in", "on", "at", "to", "for", "with", "and", "or",
    "over", "soft", "light", "low", "subtle", "steady", "gentle", "natural",
    "outdoor", "open", "air", "ambient", "diffuse", "continuous", "intermittent",
    "broadband", "bed", "floor", "noise", "texture", "movement",
})


def _card_tokens(text: str) -> set[str]:
    return {t for t in re.findall(r"[a-z0-9]+", (text or "").lower()) if len(t) > 2 and t not in _CARD_STOPWORDS}


def _infer_layer_from_label(label: str) -> str:
    low = label.lower()
    if any(k in low for k in ("bird", "avian", "insect", "cricket", "cicada", "frog", "amphibian", "animal", "marine", "whale", "dolphin", "biological", "chorus")):
        return "biophony"
    if any(k in low for k in ("footstep", "pedestrian", "speech", "voice", "crowd", "city", "human", "urban")):
        return "anthrophony"
    if any(k in low for k in ("engine", "traffic", "vehicle", "motor", "hum", "drone", "oscillator", "synth", "mechanical")):
        return "technophony"
    return "geophony"


def _verified_sources_from_compiler_card(data: dict[str, Any]) -> list[ReferenceSource]:
    """Convert prompt_compiler.py scene-card format (layers + foreground/background) into ReferenceSources."""
    fg_raw = [str(x).strip() for x in (data.get("foreground_sources") or []) if str(x).strip()]
    bg_raw = [str(x).strip() for x in (data.get("background_sources") or []) if str(x).strip()]
    fg_tokens: set[str] = set()
    for item in fg_raw:
        fg_tokens.update(_card_tokens(item))
    bg_tokens: set[str] = set()
    for item in bg_raw:
        bg_tokens.update(_card_tokens(item))

    sources: list[ReferenceSource] = []
    layers = data.get("layers")
    has_fg = False
    if isinstance(layers, dict):
        for layer_name, labels in layers.items():
            norm_layer = str(layer_name).strip().lower()
            if norm_layer not in CANONICAL_LAYERS:
                norm_layer = "geophony"
            if not isinstance(labels, list):
                continue
            for raw_label in labels:
                label = str(raw_label).strip()
                if not label:
                    continue
                toks = _card_tokens(label)
                fg_hits = len(toks & fg_tokens)
                bg_hits = len(toks & bg_tokens)
                if fg_hits > bg_hits:
                    saliency, weight = "foreground", 1.0
                    has_fg = True
                elif bg_hits > fg_hits:
                    saliency, weight = "background", 0.5
                elif not has_fg and norm_layer in ("biophony", "anthrophony"):
                    saliency, weight = "foreground", 1.0
                    has_fg = True
                else:
                    saliency, weight = "background", 0.5
                sources.append(
                    ReferenceSource(
                        layer=norm_layer,
                        label=label,
                        saliency=saliency,
                        weight=weight,
                    )
                )

    if sources:
        if not has_fg and fg_raw:
            sources[0] = ReferenceSource(
                layer=sources[0].layer,
                label=sources[0].label,
                saliency="foreground",
                weight=1.0,
                aliases=sources[0].aliases,
            )
        return sources

    # Fallback when only foreground_sources / background_sources are supplied without layers dict
    for label in fg_raw:
        sources.append(
            ReferenceSource(
                layer=_infer_layer_from_label(label),
                label=label,
                saliency="foreground",
                weight=1.0,
            )
        )
    for label in bg_raw:
        sources.append(
            ReferenceSource(
                layer=_infer_layer_from_label(label),
                label=label,
                saliency="background",
                weight=0.5,
            )
        )
    return sources


@dataclass
class ReferenceSceneCard:
    scene_summary: str = ""
    verified_sources: list[ReferenceSource] = field(default_factory=list)
    forbidden_distractors: list[str] = field(default_factory=list)
    verified_cues: list[ReferenceCue] = field(default_factory=list)
    acoustic_guardrails: dict[str, Any] = field(default_factory=dict)
    habitat: str = ""
    spatial_profile: str = ""
    temporal_profile: str = ""

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> ReferenceSceneCard:
        raw_verified = [
            ReferenceSource.from_dict(x)
            for x in (data.get("verified_sources") or [])
            if isinstance(x, dict) and str(x.get("label", "")).strip()
        ]
        if not raw_verified:
            raw_verified = _verified_sources_from_compiler_card(data)
        return cls(
            scene_summary=str(data.get("scene_summary") or data.get("summary") or ""),
            verified_sources=raw_verified,
            forbidden_distractors=[
                str(x).lower() for x in (data.get("forbidden_distractors") or [])
            ],
            verified_cues=[
                ReferenceCue.from_dict(x)
                for x in (data.get("verified_cues") or [])
                if isinstance(x, dict)
            ],
            acoustic_guardrails=dict(data.get("acoustic_guardrails") or {}),
            habitat=str(data.get("habitat") or data.get("acoustic_regime") or ""),
            spatial_profile=str(data.get("spatial_profile") or data.get("spatial_perspective") or ""),
            temporal_profile=str(data.get("temporal_profile") or ""),
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "scene_summary": self.scene_summary,
            "verified_sources": [s.to_dict() for s in self.verified_sources],
            "forbidden_distractors": list(self.forbidden_distractors),
            "verified_cues": [c.to_dict() for c in self.verified_cues],
            "acoustic_guardrails": dict(self.acoustic_guardrails),
            "habitat": self.habitat,
            "spatial_profile": self.spatial_profile,
            "temporal_profile": self.temporal_profile,
        }


@dataclass
class ReferenceItem:
    item_id: str
    source_class: str  # "real" | "synthetic" | "diagnostic"
    generator_id: str | None = None
    generator_family: str | None = None
    matched_pair_id: str | None = None
    difficulty_tier: str = "tier2_ecological_matched"
    contamination_stratum: str = "low_exposure_public"
    diagnostic_stratum: str | None = None  # "same_roundtrip" | "impossible_ecology" | "procedural"
    is_attention_check: bool = False
    attention_expected_class: str | None = None
    reference_scene_card: ReferenceSceneCard = field(default_factory=ReferenceSceneCard)
    audio_path: str | None = None
    sha256: str | None = None
    auxiliary_origin: str | None = None

    @property
    def is_primary_binary(self) -> bool:
        return (
            self.source_class in {"real", "synthetic"}
            and self.diagnostic_stratum is None
            and not self.is_attention_check
        )

    @property
    def binary_label(self) -> int:
        if self.source_class == "synthetic":
            return 1
        if self.source_class == "real":
            return 0
        raise ValueError(f"Item {self.item_id} has non-binary source_class={self.source_class!r}")

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> ReferenceItem:
        raw_cls = str(data.get("source_class", "")).strip().lower()
        aux_origin = data.get("auxiliary_origin")
        if raw_cls in {"real", "real_field_recording", "0"}:
            source_class = "real"
        elif raw_cls in {"synthetic", "synthetic_soundscape", "ai_generated", "1"}:
            source_class = "synthetic"
        elif raw_cls == "hybrid":
            source_class = "synthetic"
            aux_origin = aux_origin or "hybrid_composite"
        elif raw_cls in {"diagnostic", "control", "diagnostic_control"}:
            source_class = "diagnostic"
        else:
            source_class = raw_cls or "diagnostic"

        diag = data.get("diagnostic_stratum")
        if diag is not None:
            diag = str(diag).strip().lower() or None
        scene_raw = data.get("reference_scene_card") or {}
        difficulty_tier = str(
            data.get("difficulty_tier")
            or data.get("prompt_tier")
            or ("real_matched" if source_class == "real" else "tier2_ecological_matched")
        )
        return cls(
            item_id=str(data["item_id"]),
            source_class=source_class,
            generator_id=data.get("generator_id"),
            generator_family=data.get("generator_family"),
            matched_pair_id=data.get("matched_pair_id"),
            difficulty_tier=difficulty_tier,
            contamination_stratum=str(data.get("contamination_stratum", "low_exposure_public")),
            diagnostic_stratum=diag,
            is_attention_check=bool(data.get("is_attention_check", False)),
            attention_expected_class=data.get("attention_expected_class"),
            reference_scene_card=ReferenceSceneCard.from_dict(scene_raw),
            audio_path=data.get("audio_path") or data.get("audio_relpath"),
            sha256=data.get("sha256"),
            auxiliary_origin=aux_origin,
        )

    def to_dict(self) -> dict[str, Any]:
        payload = {
            "item_id": self.item_id,
            "source_class": self.source_class,
            "generator_id": self.generator_id,
            "generator_family": self.generator_family,
            "matched_pair_id": self.matched_pair_id,
            "difficulty_tier": self.difficulty_tier,
            "contamination_stratum": self.contamination_stratum,
            "diagnostic_stratum": self.diagnostic_stratum,
            "is_attention_check": self.is_attention_check,
            "attention_expected_class": self.attention_expected_class,
            "reference_scene_card": self.reference_scene_card.to_dict(),
            "audio_path": self.audio_path,
            "sha256": self.sha256,
        }
        if self.auxiliary_origin is not None:
            payload["auxiliary_origin"] = self.auxiliary_origin
        return payload


@dataclass
class LeaderboardExport:
    schema_version: str
    benchmark_version: str
    is_illustrative_preview: bool
    generated_at: str
    dataset_summary: dict[str, Any]
    track1_models: list[dict[str, Any]]
    track2_generators: list[dict[str, Any]]
    coupled_gaps: list[dict[str, Any]]

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


# ---------------------------------------------------------------------------
# Validation Helpers & JSONL I/O
# ---------------------------------------------------------------------------

def validate_submission_record(record: dict[str, Any]) -> list[str]:
    """Validate a single submission JSON dict; return list of error strings."""
    errors = sorted(_SUBMISSION_VALIDATOR.iter_errors(record), key=lambda e: list(e.path))
    return [f"{'/'.join(str(p) for p in err.path) or '<root>'}: {err.message}" for err in errors]


def validate_human_response_record(record: dict[str, Any]) -> list[str]:
    """Validate a single Track 2 human response dict; return list of error strings."""
    errors = sorted(_HUMAN_RESPONSE_VALIDATOR.iter_errors(record), key=lambda e: list(e.path))
    return [f"{'/'.join(str(p) for p in err.path) or '<root>'}: {err.message}" for err in errors]


def validate_leaderboard_export(payload: dict[str, Any]) -> list[str]:
    """Validate a canonical leaderboard JSON dict; return list of error strings."""
    errors = sorted(_LEADERBOARD_VALIDATOR.iter_errors(payload), key=lambda e: list(e.path))
    return [f"{'/'.join(str(p) for p in err.path) or '<root>'}: {err.message}" for err in errors]


def read_jsonl(path: str | Path) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    with Path(path).open("r", encoding="utf-8") as fh:
        for line_no, line in enumerate(fh, start=1):
            stripped = line.strip()
            if not stripped:
                continue
            try:
                obj = json.loads(stripped)
            except json.JSONDecodeError as exc:
                raise ValueError(f"Invalid JSON at {path}:{line_no}: {exc}") from exc
            if not isinstance(obj, dict):
                raise ValueError(f"Expected JSON object at {path}:{line_no}")
            rows.append(obj)
    return rows


def write_jsonl(path: str | Path, records: Iterable[dict[str, Any]], *, append: bool = False) -> None:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    mode = "a" if append else "w"
    with target.open(mode, encoding="utf-8") as fh:
        for rec in records:
            fh.write(json.dumps(rec, ensure_ascii=False) + "\n")


def load_submissions(path: str | Path) -> list[SubmissionRecord]:
    return [SubmissionRecord.from_dict(row) for row in read_jsonl(path)]


def load_reference_key(path: str | Path) -> list[ReferenceItem]:
    return [ReferenceItem.from_dict(row) for row in read_jsonl(path)]


def load_human_responses(path: str | Path) -> list[HumanResponseRecord]:
    return [HumanResponseRecord.from_dict(row) for row in read_jsonl(path)]


def validate_submission_file(
    path: str | Path,
    *,
    expected_item_ids: set[str] | None = None,
) -> dict[str, Any]:
    """Validate a submission JSONL file for schema conformance, uniqueness, and coverage."""
    raw_rows = read_jsonl(path)
    schema_errors: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    duplicate_ids: list[str] = []

    for idx, row in enumerate(raw_rows, start=1):
        errs = validate_submission_record(row)
        if errs:
            schema_errors.append({"line": idx, "item_id": row.get("item_id"), "errors": errs})
        item_id = row.get("item_id")
        if isinstance(item_id, str):
            # Allow flipped-order diagnostic probes to share item_id with order_flipped=True
            is_flipped = bool((row.get("meta") or {}).get("order_flipped", False))
            if not is_flipped:
                if item_id in seen_ids:
                    duplicate_ids.append(item_id)
                seen_ids.add(item_id)

    missing_ids: list[str] = []
    extra_ids: list[str] = []
    if expected_item_ids is not None:
        missing_ids = sorted(expected_item_ids - seen_ids)
        extra_ids = sorted(seen_ids - expected_item_ids)

    valid = not schema_errors and not duplicate_ids and not missing_ids and not extra_ids
    return {
        "valid": valid,
        "total_rows": len(raw_rows),
        "unique_primary_items": len(seen_ids),
        "schema_errors": schema_errors,
        "duplicate_ids": sorted(set(duplicate_ids)),
        "missing_ids": missing_ids,
        "extra_ids": extra_ids,
    }


def normalize_provider_openness(raw: str | None, *, entity_id: str | None = None) -> str:
    """Normalize provider_openness onto the 4 canonical schema enum values."""
    if raw:
        norm = str(raw).strip().lower()
        if norm in PROVIDER_OPENNESS_VALUES:
            return norm
        if norm in {"mock_fixture", "mock", "internal", "procedural", "baseline"}:
            return "open_source_internal"
        if norm in {"hosted", "open_hosted", "open_code"}:
            return "open_code_hosted"
        if norm in {"api", "closed", "commercial", "proprietary"}:
            return "closed_api"
        if norm in {"open", "open_weights", "local"}:
            return "open_weights_local"

    ent = (entity_id or "").strip().lower()
    if ent:
        if any(k in ent for k in ("mock", "synth_baseline", "spectral_fm", "procedural")):
            return "open_source_internal"
        if any(
            k in ent
            for k in (
                "gemini",
                "gpt-",
                "gpt_",
                "openai",
                "claude",
                "el_sfx",
                "elevenlabs",
                "stability_api",
            )
        ):
            return "closed_api"
    return "open_weights_local"


def normalize_cohort(cohort: str) -> str:
    """Map detailed listener cohorts to binary Track 2 strata: 'expert' or 'general'."""
    c = cohort.strip().lower()
    if c == "expert" or c in EXPERT_COHORTS:
        return "expert"
    return "general"
