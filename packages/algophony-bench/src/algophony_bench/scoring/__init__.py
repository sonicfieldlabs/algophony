"""Dual-track scoring engines for The Algophony Test."""

from algophony_bench.scoring.gap import compute_coupled_gap
from algophony_bench.scoring.judge import (
    CrossFamilyJudge,
    JudgeConfig,
    OfflineDeterministicJudge,
    verify_judge_calibration,
)
from algophony_bench.scoring.leaderboard import build_leaderboard_export
from algophony_bench.scoring.listen import score_codec_subtraction, score_track1_listen
from algophony_bench.scoring.pairwise import score_machine_2afc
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
    "CrossFamilyJudge",
    "JudgeConfig",
    "OfflineDeterministicJudge",
    "bradley_terry_elo",
    "build_leaderboard_export",
    "cohens_kappa",
    "compute_auroc",
    "compute_coupled_gap",
    "hautus_sdt",
    "jensen_shannon_divergence",
    "krippendorff_alpha",
    "score_codec_subtraction",
    "score_machine_2afc",
    "score_track1_listen",
    "score_track2_synth",
    "verify_judge_calibration",
]
