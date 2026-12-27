"""Standalone evaluation SDK and scoring engine for The Algophony Test."""

from __future__ import annotations

__version__ = "0.1.0"

from algophony_bench.contracts import (
    BENCHMARK_SCHEMA_VERSION,
    CANONICAL_CUE_TYPES,
    CANONICAL_LAYERS,
    VALID_VERDICTS,
    HumanResponseRecord,
    LeaderboardExport,
    ReferenceItem,
    SubmissionRecord,
    validate_human_response_record,
    validate_leaderboard_export,
    validate_submission_record,
)

__all__ = [
    "__version__",
    "BENCHMARK_SCHEMA_VERSION",
    "CANONICAL_CUE_TYPES",
    "CANONICAL_LAYERS",
    "VALID_VERDICTS",
    "SubmissionRecord",
    "HumanResponseRecord",
    "ReferenceItem",
    "LeaderboardExport",
    "validate_submission_record",
    "validate_human_response_record",
    "validate_leaderboard_export",
]
