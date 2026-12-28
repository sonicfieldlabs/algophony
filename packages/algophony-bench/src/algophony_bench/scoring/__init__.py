"""Dual-track scoring engines for The Algophony Test."""

from algophony_bench.scoring.gap import compute_coupled_gap
from algophony_bench.scoring.judge import (
    CrossFamilyJudge,
    JudgeConfig,
    OfflineDeterministicJudge,
    verify_judge_calibration,
)
from algophony_bench.scoring.leaderboard import build_leaderboard_export
from algophony_bench.scoring.listen import score_track1_listen
from algophony_bench.scoring.stats import (
    bradley_terry_elo,
    cohens_kappa,
    compute_auroc,
    hautus_sdt,
    jensen_shannon_divergence,
    krippendorff_alpha,
)
from algophony_bench.scoring.synth import score_track2_synth

__all__ = [
    "score_track1_listen",
    "score_track2_synth",
    "compute_coupled_gap",
    "build_leaderboard_export",
    "CrossFamilyJudge",
    "OfflineDeterministicJudge",
    "JudgeConfig",
    "verify_judge_calibration",
    "compute_auroc",
    "hautus_sdt",
    "krippendorff_alpha",
    "cohens_kappa",
    "jensen_shannon_divergence",
    "bradley_terry_elo",
]
