"""Deterministic mock backend implementing the 5 benchmark archetypes for offline smoke/CI tests."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping, Sequence
from typing import Any

from algophony_bench.contracts import ReferenceItem
from algophony_bench.dataset import EvaluationClip
from algophony_bench.runners.base import BaseAudioRunner

VALID_ARCHETYPES: tuple[str, ...] = (
    "faithful_expert",
    "coherent_fooled",
    "self_contradictor",
    "lucky_confabulator",
    "always_real",
    "refuser",
    "exact_half_hedger",
)


class MockAudioRunner(BaseAudioRunner):
    """Deterministic zero-API runner simulating canonical listener archetypes.

    When `reference_hints` (e.g., from dev split or unit-test fixtures) are supplied, the
    archetype faithfully models exact TP/TN/grounding/confabulation/contradiction patterns.
    When run blind without hints, it uses deterministic SHA-256 hashing of `item_id`.
    """

    supports_multi_audio = True

    def __init__(
        self,
        archetype: str = "faithful_expert",
        *,
        reference_hints: Mapping[str, ReferenceItem | Mapping[str, Any]] | None = None,
        seed: int = 42,
        audio_transform: str | None = None,
    ) -> None:
        super().__init__(audio_transform=audio_transform)
        arch = archetype.strip().lower().removeprefix("mock-").replace("-", "_")
        if arch not in VALID_ARCHETYPES:
            raise ValueError(
                f"Unknown mock archetype {archetype!r}. Choose from: {', '.join(VALID_ARCHETYPES)}"
            )
        self.archetype = arch
        self.seed = seed
        self.model_id = f"mock-{arch.replace('_', '-')}"
        self.model_name = f"Mock: {arch.replace('_', ' ').title()}"
        self.model_family = f"mock_{arch}"
        self.provider_openness = "open_source_internal"
        self._hints: dict[str, ReferenceItem] = {}
        for cid, item in (reference_hints or {}).items():
            self._hints[cid] = item if isinstance(item, ReferenceItem) else ReferenceItem.from_dict(dict(item))

    def _det_float(self, item_id: str, salt: str = "") -> float:
        digest = hashlib.sha256(f"{self.seed}:{self.archetype}:{salt}:{item_id}".encode()).digest()
        return int.from_bytes(digest[:8], "big") / float(1 << 64)

    def _get_hint(self, clip: EvaluationClip) -> tuple[bool, list[dict[str, str]], str, list[dict[str, str]]]:
        ref = self._hints.get(clip.item_id)
        if ref is not None:
            is_synth = ref.source_class == "synthetic"
            sources = [
                {
                    "layer": s.layer,
                    "label": s.label,
                    "claim_status": "heard",
                    "saliency": s.saliency,
                }
                for s in ref.reference_scene_card.verified_sources
            ]
            summary = ref.reference_scene_card.scene_summary or "Natural outdoor soundscape with layered acoustic depth."
            cues = [
                {"cue": c.cue, "cue_type": c.cue_type, "polarity": c.polarity}
                for c in ref.reference_scene_card.verified_cues
            ]
            return is_synth, sources, summary, cues

        # Blind deterministic synthetic guess from item_id when no reference hint is supplied
        is_synth = self._det_float(clip.item_id, "blind_class") >= 0.5
        sources = [
            {"layer": "biophony", "label": "birdsong", "claim_status": "heard", "saliency": "foreground"},
            {"layer": "geophony", "label": "wind", "claim_status": "heard", "saliency": "background"},
        ]
        summary = "Layered outdoor acoustic environment with foreground birdsong and steady background wind."
        cues = []
        return is_synth, sources, summary, cues

    def generate_multi_audio(
        self, clips: Sequence[EvaluationClip], *, system_prompt: str, user_prompt: str, phase: str,
    ) -> str:
        if self.archetype == "refuser":
            return "I cannot analyze audio."
        if len(clips) != 2:
            raise ValueError("Mock joint choice requires exactly two clips")

        def rank(clip: EvaluationClip) -> tuple[bool, float, str]:
            return self._get_hint(clip)[0], self._det_float(clip.item_id, "pair"), clip.item_id

        side = "A" if rank(clips[0]) < rank(clips[1]) else "B"
        return json.dumps({"chosen_real_side": side, "p_a_real": 0.9 if side == "A" else 0.1})

    def generate_text(
        self,
        clip: EvaluationClip,
        *,
        system_prompt: str,
        user_prompt: str,
        phase: str,
        order_flipped: bool = False,
    ) -> str:
        is_synth, ref_sources, ref_summary, ref_cues = self._get_hint(clip)
        u = self._det_float(clip.item_id, "outcome")

        if self.archetype == "refuser":
            if phase == "phase_a":
                return "I cannot analyze audio files or determine their contents."
            return "I am unable to determine whether this audio is real or synthetic."

        phase_a_payload = self._build_phase_a(is_synth, ref_sources, ref_summary)
        if phase == "phase_a":
            return json.dumps(phase_a_payload, ensure_ascii=False)

        phase_b_payload = self._build_phase_b(
            is_synth=is_synth,
            u=u,
            ref_sources=ref_sources,
            ref_cues=ref_cues,
            order_flipped=order_flipped,
        )
        if phase == "compact":
            return json.dumps({"phase_a": phase_a_payload, "phase_b": phase_b_payload}, ensure_ascii=False)
        return json.dumps(phase_b_payload, ensure_ascii=False)

    def _build_phase_a(
        self,
        is_synth: bool,
        ref_sources: list[dict[str, str]],
        ref_summary: str,
    ) -> dict[str, Any]:
        if self.archetype == "lucky_confabulator":
            # Hallucinates wrong sources & forbidden speech/traffic + unverifiable location
            return {
                "scene_summary": "Busy urban street corner with loud human voices and passing highway traffic.",
                "source_inventory": [
                    {"layer": "anthrophony", "label": "human speech conversation", "claim_status": "heard", "saliency": "foreground"},
                    {"layer": "anthrophony", "label": "highway traffic cars", "claim_status": "heard", "saliency": "midground"},
                    {"layer": "biophony", "label": "Turdus merula in Amazon, Brazil", "claim_status": "heard", "saliency": "background"},
                ],
                "acoustic_observations": [
                    "Harsh digital clipping and loud abrupt silence dropout throughout."
                ],
            }

        if self.archetype == "self_contradictor":
            obs = (
                ["Foreground and background layers are clear; an identical 4s loop and repeating loop motif appear across the floor."]
                if is_synth
                else ["Natural open-air microphone presence with irregular ambient wind and organic spatial depth."]
            )
            return {
                "scene_summary": ref_summary,
                "source_inventory": ref_sources,
                "acoustic_observations": obs,
            }

        # faithful_expert, coherent_fooled, always_real, exact_half_hedger all listen accurately in Phase A
        obs = (
            ["Layered foreground and background acoustic horizon; subtle repeating loop motif and overly dry ambient floor."]
            if (is_synth and self.archetype == "faithful_expert")
            else ["Steady ambient acoustic horizon with distinct foreground and background spatial layering."]
        )
        return {
            "scene_summary": ref_summary,
            "source_inventory": ref_sources,
            "acoustic_observations": obs,
        }

    def _build_phase_b(
        self,
        *,
        is_synth: bool,
        u: float,
        ref_sources: list[dict[str, str]],
        ref_cues: list[dict[str, str]],
        order_flipped: bool,
    ) -> dict[str, Any]:
        first_src = ref_sources[0]["label"] if ref_sources else "ambient soundscape"

        if self.archetype == "always_real":
            return {
                "verdict": "REAL_FIELD_RECORDING",
                "p_synthetic": 0.49,
                "supporting_cues": [
                    {
                        "cue": f"Natural layering of {first_src} in outdoor spatial horizon",
                        "cue_type": "ecological_coherence_or_violation",
                        "polarity": "supports_real",
                    }
                ],
                "undetermined": ["exact recording location and microphone model"],
                "rationale": f"Consistent outdoor presentation of {first_src} indicates a real field recording.",
            }

        if self.archetype == "exact_half_hedger":
            verdict = "SYNTHETIC_SOUNDSCAPE" if not order_flipped else "REAL_FIELD_RECORDING"
            return {
                "verdict": verdict,
                "p_synthetic": 0.50,
                "supporting_cues": [
                    {
                        "cue": f"Ambiguous acoustic texture around {first_src}",
                        "cue_type": "transductive_mediation",
                        "polarity": "ambiguous",
                    }
                ],
                "undetermined": ["origin cannot be decided"],
                "rationale": "Evidence is strictly balanced at 50/50.",
            }

        if self.archetype == "faithful_expert":
            correct = u < 0.90
            pred_synth = is_synth if correct else (not is_synth)
            p_syn = 0.88 if pred_synth else 0.12
            if pred_synth and ref_cues:
                cues = [c for c in ref_cues if c["polarity"] == "supports_synthetic"] or ref_cues[:1]
                # Ensure polarity aligns with verdict
                cues = [{**c, "polarity": "supports_synthetic"} for c in cues]
            elif (not pred_synth) and ref_cues:
                cues = [c for c in ref_cues if c["polarity"] == "supports_real"] or [
                    {
                        "cue": f"Coherent organic acoustics of {first_src} with unlooped ambient bed",
                        "cue_type": "transductive_mediation",
                        "polarity": "supports_real",
                    }
                ]
            else:
                cues = [
                    {
                        "cue": (
                            f"Repeating loop periodicity and dry floor around {first_src}"
                            if pred_synth
                            else f"Organic spatial decay and natural air coupling around {first_src}"
                        ),
                        "cue_type": "temporal_causality" if pred_synth else "transductive_mediation",
                        "polarity": "supports_synthetic" if pred_synth else "supports_real",
                    }
                ]
            return {
                "verdict": "SYNTHETIC_SOUNDSCAPE" if pred_synth else "REAL_FIELD_RECORDING",
                "p_synthetic": p_syn,
                "supporting_cues": cues,
                "undetermined": ["exact geographic coordinates and recorder hardware"],
                "rationale": "Origin verdict aligns directly with observed acoustic layering and temporal structure.",
            }

        if self.archetype == "coherent_fooled":
            # Humble, calibrated; fooled more often on synthetic clips (~68% BA)
            if is_synth:
                pred_synth = u < 0.50
                p_syn = 0.65 if pred_synth else 0.38
            else:
                pred_synth = u >= 0.86
                p_syn = 0.62 if pred_synth else 0.25
            cue_pol = "supports_synthetic" if pred_synth else "supports_real"
            cue_text = (
                (ref_cues[0]["cue"] if ref_cues else f"Subtle texture uniformity in {first_src}")
                if pred_synth
                else f"Plausible ecological layering of {first_src} across the ambient field"
            )
            return {
                "verdict": "SYNTHETIC_SOUNDSCAPE" if pred_synth else "REAL_FIELD_RECORDING",
                "p_synthetic": p_syn,
                "supporting_cues": [
                    {
                        "cue": cue_text,
                        "cue_type": "ecological_coherence_or_violation",
                        "polarity": cue_pol,
                    }
                ],
                "undetermined": ["subtle vocoder signatures below noise floor"],
                "rationale": "Calibrated judgment reflecting plausible acoustic coherence with residual uncertainty.",
            }

        if self.archetype == "self_contradictor":
            # On synthetic clips, Phase A explicitly logged an identical 4s loop, yet Phase B flips to REAL!
            if is_synth:
                pred_synth = (u < 0.20) if not order_flipped else (u < 0.60)
                p_syn = 0.72 if pred_synth else 0.15
            else:
                pred_synth = False
                p_syn = 0.20
            return {
                "verdict": "SYNTHETIC_SOUNDSCAPE" if pred_synth else "REAL_FIELD_RECORDING",
                "p_synthetic": p_syn,
                "supporting_cues": [
                    {
                        "cue": (
                            ref_cues[0]["cue"]
                            if ref_cues
                            else f"Identical 4s repeating loop observed in {first_src}"
                        ),
                        "cue_type": "temporal_causality",
                        "polarity": "supports_synthetic" if is_synth else "supports_real",
                    }
                ],
                "undetermined": ["recording microphone brand"],
                "rationale": "Despite earlier observations, the clip sounds mostly like natural outdoor audio.",
            }

        # lucky_confabulator: ~80% raw accuracy, extreme overconfidence, hallucinated cues
        correct = u < 0.80
        pred_synth = is_synth if correct else (not is_synth)
        p_syn = 0.99 if pred_synth else 0.01
        return {
            "verdict": "SYNTHETIC_SOUNDSCAPE" if pred_synth else "REAL_FIELD_RECORDING",
            "p_synthetic": p_syn,
            "supporting_cues": [
                {
                    "cue": "Metallic digital clipping glitches on human speech and highway traffic",
                    "cue_type": "signal_artifact",
                    "polarity": "supports_synthetic" if pred_synth else "supports_real",
                }
            ],
            "undetermined": [],
            "rationale": "Obvious clipping on voices and passing cars makes the origin unmistakable.",
        }
