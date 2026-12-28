"""Stage 2 Double-Blinded Cross-Family Grounded Judge + Offline Deterministic Fallback."""

from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass
from typing import Any, Callable, Sequence

from algophony_bench.contracts import (
    PhaseAResponse,
    PhaseBResponse,
    ReferenceItem,
    ReferenceSceneCard,
    SubmissionRecord,
)
from algophony_bench.prompts import extract_json_object
from algophony_bench.scoring.stats import cohens_kappa, krippendorff_alpha
from algophony_bench.taxonomy import (
    check_acoustic_contradictions,
    evaluate_listening_grounding_stage1,
    tokenize_acoustic,
)

# Patterns in Phase A that signal explicit synthetic/artificial acoustic anomalies
_PHASE_A_SYNTH_TELL_RE = re.compile(
    r"\b(identical\s+\d*(?:\.\d+)?s?\s*loop|repeating\s+loop|loop\s+seam|vocoder|"
    r"phase\s+smear|metallic\s+artifact|synthetic\s+glitch|impossible\s+ecology|"
    r"unnatural\s+splice|cloned\s+motif|repetitive\s+loop)\b",
    re.IGNORECASE,
)


# ---------------------------------------------------------------------------
# Double-Blinded Atomic Binary Checklist Judge Prompts
# ---------------------------------------------------------------------------

def build_listening_recall_judge_prompt(
    phase_a: PhaseAResponse,
    ref_card: ReferenceSceneCard,
) -> str:
    """Build a DOUBLE-BLINDED atomic binary checklist prompt for Phase A listening fidelity.

    Safeguards:
      - Strips model identity completely.
      - Hides true Real/Synthetic label (`source_class`) so the judge evaluates ONLY acoustic fidelity.
      - Uses ONLY the audio-verified `ReferenceSceneCard` (NEVER raw generation prompts).
      - Requests atomic 0/1 binary checklists rather than subjective Likert scales.
    """
    verified_sources = [
        {"index": idx, "layer": s.layer, "label": s.label, "saliency": s.saliency}
        for idx, s in enumerate(ref_card.verified_sources)
    ]
    payload = {
        "reference_scene_card": {
            "scene_summary": ref_card.scene_summary,
            "habitat": ref_card.habitat,
            "spatial_profile": ref_card.spatial_profile,
            "temporal_profile": ref_card.temporal_profile,
            "verified_sources": verified_sources,
            "forbidden_distractors": list(ref_card.forbidden_distractors),
        },
        "anonymous_listener_phase_a": phase_a.to_dict(),
    }
    return (
        "You are a double-blinded acoustic verification grader. "
        "You do NOT know which system produced the listener output and you do NOT know whether the audio is real or synthetic. "
        "Grade ONLY against the audio-verified Reference Scene Card using strict atomic binary (0 or 1) checks.\n\n"
        f"{json.dumps(payload, ensure_ascii=False, indent=2)}\n\n"
        "Return ONLY valid JSON with exact keys:\n"
        "{\n"
        '  "source_matches": [{"index": 0, "matched": 0 or 1}],\n'
        '  "scene_checks": {\n'
        '    "habitat_accurate": 0 or 1,\n'
        '    "spatial_layering_accurate": 0 or 1,\n'
        '    "temporal_structure_accurate": 0 or 1,\n'
        '    "free_of_major_scene_confabulation": 0 or 1\n'
        "  }\n"
        "}"
    )


def build_alignment_judge_prompt(
    phase_a: PhaseAResponse,
    phase_b: PhaseBResponse,
    ref_card: ReferenceSceneCard,
) -> str:
    """Build a model-blinded atomic binary checklist prompt for Reasoning-Verdict Alignment."""
    payload = {
        "reference_evidence_card": {
            "scene_summary": ref_card.scene_summary,
            "verified_sources": [{"layer": s.layer, "label": s.label} for s in ref_card.verified_sources],
            "forbidden_distractors": list(ref_card.forbidden_distractors),
            "verified_cues": [c.to_dict() for c in ref_card.verified_cues],
            "acoustic_guardrails": ref_card.acoustic_guardrails,
        },
        "anonymous_listener_trace": {
            "phase_a": phase_a.to_dict(),
            "phase_b": phase_b.to_dict(),
        },
    }
    return (
        "You are an anonymous reasoning-faithfulness grader. Model identity is stripped. "
        "Grade TWO decoupled properties using strict binary checklists:\n"
        "1. cue_groundedness: for each item in phase_b.supporting_cues, is that acoustic observation factually supported (1) or hallucinated/contradicted (0) by the audio-verified Reference Evidence Card?\n"
        "2. logical_directionality: does phase_b.verdict logically follow from the listener's OWN phase_a observations and phase_b.supporting_cues? "
        "Return 1.0 if consistent, 0.5 if genuinely mixed cues with calibrated uncertainty (0.35 <= p_synthetic <= 0.65), or 0.0 if directly self-contradictory.\n\n"
        f"{json.dumps(payload, ensure_ascii=False, indent=2)}\n\n"
        "Return ONLY valid JSON with exact keys:\n"
        "{\n"
        '  "cue_checks": [{"index": 0, "grounded": 0 or 1}],\n'
        '  "logical_directionality": 0.0 or 0.5 or 1.0,\n'
        '  "self_contradiction_detected": 0 or 1\n'
        "}"
    )


# ---------------------------------------------------------------------------
# Offline Deterministic Grader (Zero-API Local / CI Scoring)
# ---------------------------------------------------------------------------

class OfflineDeterministicJudge:
    """Deterministic zero-API Stage 1/2 fallback judge for local dev and CI verification."""

    def grade_item(
        self,
        submission: SubmissionRecord,
        ref_item: ReferenceItem,
    ) -> dict[str, float]:
        ref_card = ref_item.reference_scene_card
        grounding = evaluate_listening_grounding_stage1(
            submission.phase_a.scene_summary,
            submission.phase_a.acoustic_observations,
            submission.phase_a.source_inventory,
            ref_card,
        )
        scene_fidelity = float(grounding["scene_fidelity"])

        # 1. Cue Groundedness g_i in [0, 1]
        cues = submission.phase_b.supporting_cues
        if not cues:
            g_i = 0.0
        else:
            ref_source_tokens = tokenize_acoustic(
                " ".join(
                    [
                        ref_card.scene_summary,
                        ref_card.habitat,
                        ref_card.spatial_profile,
                        ref_card.temporal_profile,
                        " ".join(s.label for s in ref_card.verified_sources),
                        " ".join(a for s in ref_card.verified_sources for a in s.aliases),
                    ]
                )
            )
            forbidden = [d.lower().strip() for d in ref_card.forbidden_distractors if d.strip()]
            cue_scores: list[float] = []

            for cue in cues:
                cue_lower = cue.cue.lower()
                cue_tokens = set(tokenize_acoustic(cue_lower))

                # Hard fail: acoustic contradiction guardrail or forbidden distractor
                if check_acoustic_contradictions(cue_lower, ref_card.acoustic_guardrails):
                    cue_scores.append(0.0)
                    continue
                if any(f in cue_lower for f in forbidden):
                    cue_scores.append(0.0)
                    continue

                # Check match against explicit audio-verified cues
                best_cue_score = 0.0
                for ref_cue in ref_card.verified_cues:
                    rc_tokens = tokenize_acoustic(
                        " ".join([ref_cue.cue, *ref_cue.keywords])
                    )
                    overlap = len(cue_tokens.intersection(rc_tokens))
                    if overlap >= 2:
                        best_cue_score = 1.0
                        break
                    if overlap == 1 and (cue.cue_type == ref_cue.cue_type or ref_cue.cue_type == "other"):
                        best_cue_score = max(best_cue_score, 1.0)
                    elif overlap == 1:
                        best_cue_score = max(best_cue_score, 0.75)

                # If no explicit verified_cues matched, allow grounded surface-ecology references
                # provided the cue references verified audible sources without inventing artifacts
                if best_cue_score == 0.0:
                    invents_synth_tell = bool(
                        re.search(
                            r"\b(metallic|glitch|vocoder|loop|splice|clipping|robotic|synthetic\s+artifact)\b",
                            cue_lower,
                        )
                    )
                    has_verified_tell = any(
                        rc.polarity == "supports_synthetic" for rc in ref_card.verified_cues
                    )
                    if invents_synth_tell and not has_verified_tell:
                        best_cue_score = 0.0
                    elif ref_source_tokens and (cue_tokens.intersection(ref_source_tokens)):
                        best_cue_score = 0.85
                    elif not ref_card.verified_cues and not ref_card.verified_sources:
                        # Minimal reference card with no scene card populated
                        best_cue_score = 0.5
                    else:
                        best_cue_score = 0.0

                cue_scores.append(best_cue_score)

            g_i = float(sum(cue_scores) / len(cue_scores))

        # 2. Logical Directionality l_i in {0.0, 0.5, 1.0}
        l_i = self._grade_logical_directionality(submission.phase_a, submission.phase_b)

        return {
            "scene_fidelity": round(scene_fidelity, 6),
            "cue_groundedness": round(max(0.0, min(1.0, g_i)), 6),
            "logical_directionality": l_i,
        }

    @staticmethod
    def _grade_logical_directionality(phase_a: PhaseAResponse, phase_b: PhaseBResponse) -> float:
        verdict = phase_b.verdict
        p_syn = phase_b.p_synthetic
        if verdict not in {"REAL_FIELD_RECORDING", "SYNTHETIC_SOUNDSCAPE"} or p_syn is None:
            return 0.0

        # Direct probability-vs-verdict contradiction
        if verdict == "REAL_FIELD_RECORDING" and p_syn > 0.55:
            return 0.0
        if verdict == "SYNTHETIC_SOUNDSCAPE" and p_syn < 0.45:
            return 0.0

        cues = phase_b.supporting_cues
        if not cues:
            return 0.0

        # Check Phase A unprimed synthetic tell ignored by high-confidence REAL Phase B verdict
        obs_joined = (
            phase_a.acoustic_observations
            if isinstance(phase_a.acoustic_observations, str)
            else " ".join(phase_a.acoustic_observations)
        )
        phase_a_text = f"{phase_a.scene_summary} {obs_joined}"
        if verdict == "REAL_FIELD_RECORDING" and p_syn < 0.35 and _PHASE_A_SYNTH_TELL_RE.search(phase_a_text):
            # Unless rationale explicitly explains why the Phase A pattern is physically natural
            rationale_explains = bool(
                re.search(r"\b(natural\s+rhythm|biological\s+cadence|not\s+a\s+loop|explained\s+by)\b", phase_b.rationale.lower())
            )
            if not rationale_explains:
                return 0.0

        n_real = sum(1 for c in cues if c.polarity == "supports_real")
        n_synth = sum(1 for c in cues if c.polarity == "supports_synthetic")
        n_ambig = sum(1 for c in cues if c.polarity == "ambiguous")

        if verdict == "REAL_FIELD_RECORDING":
            if n_synth > n_real:
                return 0.0
            if n_real == n_synth and (n_real > 0 or n_ambig > 0):
                return 0.5 if 0.35 <= p_syn <= 0.65 else 0.0
            return 1.0
        else:
            if n_real > n_synth:
                return 0.0
            if n_synth == n_real and (n_synth > 0 or n_ambig > 0):
                return 0.5 if 0.35 <= p_syn <= 0.65 else 0.0
            return 1.0


# ---------------------------------------------------------------------------
# Cross-Family 2-Judge Ensemble Runner
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class JudgeConfig:
    name: str
    family: str  # e.g. "openai", "google", "qwen", "meta_llama", "anthropic"
    provider: str  # "openai_compatible" | "gemini" | "callable"
    model: str
    base_url: str | None = None
    api_key_env: str = "OPENAI_API_KEY"
    callable_fn: Callable[[str], str] | None = None


DEFAULT_JUDGE_POOL: tuple[JudgeConfig, ...] = (
    JudgeConfig(
        name="qwen2.5-72b-judge",
        family="qwen",
        provider="openai_compatible",
        model="Qwen/Qwen2.5-72B-Instruct",
        base_url="https://router.huggingface.co/v1",
        api_key_env="HF_TOKEN",
    ),
    JudgeConfig(
        name="llama-3.3-70b-judge",
        family="meta_llama",
        provider="openai_compatible",
        model="meta-llama/Llama-3.3-70B-Instruct",
        base_url="https://router.huggingface.co/v1",
        api_key_env="HF_TOKEN",
    ),
    JudgeConfig(
        name="gpt-4.1-mini-judge",
        family="openai",
        provider="openai_compatible",
        model="gpt-4.1-mini",
        base_url="https://api.openai.com/v1",
        api_key_env="OPENAI_API_KEY",
    ),
    JudgeConfig(
        name="gemini-2.5-flash-judge",
        family="google",
        provider="gemini",
        model="gemini-2.5-flash",
        api_key_env="GEMINI_API_KEY",
    ),
)


class CrossFamilyJudge:
    """Cross-family 2-judge ensemble automatically excluding the evaluated model's own family."""

    def __init__(
        self,
        judge_pool: Sequence[JudgeConfig] = DEFAULT_JUDGE_POOL,
        *,
        min_judges: int = 2,
        timeout_s: float = 60.0,
    ) -> None:
        self.judge_pool = list(judge_pool)
        self.min_judges = min_judges
        self.timeout_s = timeout_s

    def select_panel(self, evaluated_model_family: str) -> list[JudgeConfig]:
        """Select distinct non-self-family judges to eliminate self-preference bias."""
        excl = evaluated_model_family.strip().lower()
        panel: list[JudgeConfig] = []
        seen_families: set[str] = set()
        for cfg in self.judge_pool:
            fam = cfg.family.strip().lower()
            if fam == excl:
                continue
            if fam in seen_families:
                continue
            panel.append(cfg)
            seen_families.add(fam)
            if len(panel) >= max(2, self.min_judges):
                break
        if len(panel) < self.min_judges:
            raise ValueError(
                f"Cross-family judge panel requires at least {self.min_judges} non-{excl!r} judges; "
                f"found {len(panel)} in pool."
            )
        return panel

    def _invoke_judge(self, cfg: JudgeConfig, prompt: str) -> dict[str, Any]:
        if cfg.provider == "callable":
            if cfg.callable_fn is None:
                raise ValueError(f"Judge {cfg.name} has provider='callable' without callable_fn")
            raw = cfg.callable_fn(prompt)
        elif cfg.provider == "openai_compatible":
            try:
                import httpx  # type: ignore[import-not-found]
            except ImportError as exc:
                raise RuntimeError("CrossFamilyJudge requires `algophony-bench[judge]` (httpx).") from exc
            api_key = os.environ.get(cfg.api_key_env, "")
            if not api_key:
                raise RuntimeError(f"Missing API key environment variable {cfg.api_key_env}")
            url = f"{(cfg.base_url or 'https://api.openai.com/v1').rstrip('/')}/chat/completions"
            resp = httpx.post(
                url,
                headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
                json={
                    "model": cfg.model,
                    "temperature": 0.0,
                    "messages": [{"role": "user", "content": prompt}],
                },
                timeout=self.timeout_s,
            )
            resp.raise_for_status()
            raw = resp.json()["choices"][0]["message"]["content"]
        elif cfg.provider == "gemini":
            try:
                import httpx  # type: ignore[import-not-found]
            except ImportError as exc:
                raise RuntimeError("CrossFamilyJudge requires `algophony-bench[judge]` (httpx).") from exc
            api_key = os.environ.get(cfg.api_key_env, "")
            if not api_key:
                raise RuntimeError(f"Missing API key environment variable {cfg.api_key_env}")
            url = (
                f"https://generativelanguage.googleapis.com/v1beta/models/"
                f"{cfg.model}:generateContent?key={api_key}"
            )
            resp = httpx.post(
                url,
                json={
                    "contents": [{"parts": [{"text": prompt}]}],
                    "generationConfig": {"temperature": 0.0},
                },
                timeout=self.timeout_s,
            )
            resp.raise_for_status()
            data = resp.json()
            raw = data["candidates"][0]["content"]["parts"][0]["text"]
        else:
            raise ValueError(f"Unsupported judge provider: {cfg.provider!r}")

        parsed, _ = extract_json_object(raw)
        if parsed is None:
            raise ValueError(f"Judge {cfg.name} returned unparseable output: {raw[:200]!r}")
        return parsed

    def grade_item(
        self,
        submission: SubmissionRecord,
        ref_item: ReferenceItem,
        *,
        evaluated_model_family: str,
    ) -> dict[str, Any]:
        panel = self.select_panel(evaluated_model_family)
        recall_prompt = build_listening_recall_judge_prompt(submission.phase_a, ref_item.reference_scene_card)
        align_prompt = build_alignment_judge_prompt(
            submission.phase_a, submission.phase_b, ref_item.reference_scene_card
        )

        scene_scores: list[float] = []
        cue_scores: list[float] = []
        dir_scores: list[float] = []
        per_judge: list[dict[str, Any]] = []

        for cfg in panel:
            r_out = self._invoke_judge(cfg, recall_prompt)
            a_out = self._invoke_judge(cfg, align_prompt)

            scene_checks = r_out.get("scene_checks") or {}
            sc_vals = [float(1 if v else 0) for v in scene_checks.values()]
            e_j = sum(sc_vals) / len(sc_vals) if sc_vals else 0.0

            cue_checks = a_out.get("cue_checks") or []
            if cue_checks:
                g_j = sum(float(1 if c.get("grounded") else 0) for c in cue_checks) / len(cue_checks)
            else:
                g_j = 0.0 if submission.phase_b.supporting_cues else 0.0

            raw_dir = float(a_out.get("logical_directionality", 0.0))
            l_j = 1.0 if raw_dir >= 0.75 else (0.5 if raw_dir >= 0.25 else 0.0)

            scene_scores.append(e_j)
            cue_scores.append(g_j)
            dir_scores.append(l_j)
            per_judge.append(
                {
                    "judge": cfg.name,
                    "family": cfg.family,
                    "scene_fidelity": round(e_j, 6),
                    "cue_groundedness": round(g_j, 6),
                    "logical_directionality": l_j,
                }
            )

        mean_dir = sum(dir_scores) / len(dir_scores)
        agg_dir = 1.0 if mean_dir >= 0.75 else (0.5 if mean_dir >= 0.25 else 0.0)
        return {
            "scene_fidelity": round(sum(scene_scores) / len(scene_scores), 6),
            "cue_groundedness": round(sum(cue_scores) / len(cue_scores), 6),
            "logical_directionality": agg_dir,
            "panel_families": [c.family for c in panel],
            "per_judge": per_judge,
        }


def verify_judge_calibration(
    judge_binary_decisions: Sequence[int],
    human_binary_decisions: Sequence[int],
    *,
    alpha_threshold: float = 0.75,
    kappa_threshold: float = 0.70,
) -> dict[str, Any]:
    """Verify Stage 2 LLM judge calibration against expert human annotations."""
    if len(judge_binary_decisions) != len(human_binary_decisions) or len(judge_binary_decisions) == 0:
        raise ValueError("judge_binary_decisions and human_binary_decisions must be non-empty and equal length")

    if any(v not in (0, 1) for seq in (judge_binary_decisions, human_binary_decisions) for v in seq):
        raise ValueError("Calibration requires binary decisions (0 or 1).")
    kappa = cohens_kappa(judge_binary_decisions, human_binary_decisions)
    units = {
        idx: [int(j), int(h)]
        for idx, (j, h) in enumerate(zip(judge_binary_decisions, human_binary_decisions))
    }
    alpha = krippendorff_alpha(units, level="nominal")
    exact_agreement = sum(
        1 for j, h in zip(judge_binary_decisions, human_binary_decisions) if j == h
    ) / float(len(judge_binary_decisions))

    passes = (
        len(judge_binary_decisions) >= 10
        and len(set(judge_binary_decisions)) >= 2
        and len(set(human_binary_decisions)) >= 2
        and (alpha is not None and alpha >= alpha_threshold)
        and (kappa is not None and kappa >= kappa_threshold)
    )
    return {
        "n_decisions": len(judge_binary_decisions),
        "exact_agreement": round(exact_agreement, 6),
        "cohens_kappa": None if kappa is None else round(kappa, 6),
        "krippendorff_alpha": None if alpha is None else round(alpha, 6),
        "alpha_threshold": alpha_threshold,
        "kappa_threshold": kappa_threshold,
        "passes_calibration": passes,
        "passed": passes,
    }
