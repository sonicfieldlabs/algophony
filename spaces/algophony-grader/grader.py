"""Server-side Sealed Submission Grader with anti-cheating & zero-leakage guarantees."""

from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import sys
import threading
import time
from collections import defaultdict, deque
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

# Allow monorepo execution before pip install when running tests directly
_MONOREPO_SRC = Path(__file__).resolve().parent.parent.parent / "packages" / "algophony-bench" / "src"
if _MONOREPO_SRC.exists() and str(_MONOREPO_SRC) not in sys.path:
    sys.path.insert(0, str(_MONOREPO_SRC))

from algophony_bench.contracts import (  # noqa: E402
    ReferenceItem,
    SubmissionRecord,
    validate_submission_record,
)
from algophony_bench.scoring.listen import score_track1_listen  # noqa: E402

# Strict public response allow-list: guarantees ZERO per-item or ground-truth leakage
ALLOWED_PUBLIC_RESULT_KEYS: frozenset[str] = frozenset(
    {
        "status",
        "submission_sha256",
        "graded_at",
        "model_id",
        "model_name",
        "ALI",
        "EAI",
        "LGI",
        "C_pair",
        "provisional_grounding",
        "ba",
        "auroc",
        "s_disc",
        "bs",
        "s_prob",
        "ece_10",
        "s_rel",
        "s_cal",
        "oce",
        "fa_bal",
        "s_faith",
        "s_listen",
        "coverage",
        "refusal_rate",
        "order_flip_rate",
        "failure_modes",
        "strata_auroc",
        "diagnostic_strata",
        "counts",
        "warnings",
    }
)


class GraderError(Exception):
    """Structured rejection error that NEVER exposes sealed key labels or item answers."""

    def __init__(self, code: str, message: str, *, status_code: int = 400, details: dict[str, Any] | None = None) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code
        self.details = details or {}

    def to_public_dict(self) -> dict[str, Any]:
        return {
            "status": "rejected",
            "error_code": self.code,
            "message": self.message,
            "details": self.details,
        }


@dataclass
class SealedGraderConfig:
    sealed_key_path: Path | None = None
    expected_manifest_sha256: str | None = None
    audit_log_path: Path | None = None
    rate_limit_max_requests: int = 5
    rate_limit_window_seconds: int = 3600
    max_submission_bytes: int = 25 * 1024 * 1024
    require_exact_coverage: bool = True
    sealed_key_json: str | None = field(default=None, repr=False)
    sealed_key_sha256: str | None = None

    @classmethod
    def from_env(cls) -> SealedGraderConfig:
        """Load one explicit key source. The official Hub repo is sonicfield/algophony-bench-sealed."""
        key_raw = os.environ.get("SEALED_KEY_PATH", "").strip()
        inline = os.environ.get("SEALED_KEY_JSON") or None
        repo = os.environ.get("SEALED_KEY_HF_REPO", "").strip()
        filename = os.environ.get("SEALED_KEY_HF_FILENAME", "").strip()
        digest = os.environ.get("SEALED_KEY_SHA256", "").strip().lower() or None
        if sum(map(bool, (key_raw, inline, repo or filename))) != 1:
            raise GraderError("grader_unconfigured", "Configure one sealed key source.", status_code=503)
        if repo or filename:
            token = os.environ.get("HF_TOKEN", "").strip()
            if not (repo and filename and token and digest):
                raise GraderError("grader_unconfigured", "Incomplete sealed key settings.", status_code=503)
            from huggingface_hub import hf_hub_download

            key_raw = hf_hub_download(repo_id=repo, filename=filename, repo_type="dataset", token=token)
        audit_raw = os.environ.get("GRADER_AUDIT_LOG_PATH", "./audit_logs/grader_audit.jsonl").strip()
        expected_sha = os.environ.get("EXPECTED_MANIFEST_SHA256", "").strip() or None
        rate_limit = int(os.environ.get("GRADER_RATE_LIMIT_PER_HOUR", "5"))
        max_mb = float(os.environ.get("GRADER_MAX_SUBMISSION_MB", "25"))
        return cls(
            sealed_key_path=Path(key_raw) if key_raw else None,
            sealed_key_json=inline,
            sealed_key_sha256=digest,
            expected_manifest_sha256=expected_sha,
            audit_log_path=Path(audit_raw) if audit_raw else None,
            rate_limit_max_requests=rate_limit,
            rate_limit_window_seconds=3600,
            max_submission_bytes=int(max_mb * 1024 * 1024),
        )


class SlidingWindowRateLimiter:
    """In-memory sliding-window rate limiter per hashed submitter ID (anti-probing control)."""

    def __init__(
        self,
        *,
        max_requests: int = 5,
        window_seconds: int = 3600,
        clock: Callable[[], float] | None = None,
    ) -> None:
        self.max_requests = max(1, max_requests)
        self.window_seconds = max(1, window_seconds)
        self._clock = clock or time.monotonic
        self._buckets: dict[str, deque[float]] = defaultdict(deque)

    def check_and_record(self, submitter_key: str) -> tuple[bool, int]:
        """Return `(allowed, retry_after_seconds)`."""
        now = self._clock()
        bucket = self._buckets[submitter_key]
        cutoff = now - self.window_seconds
        while bucket and bucket[0] <= cutoff:
            bucket.popleft()
        if len(bucket) >= self.max_requests:
            retry_after = max(1, int(bucket[0] + self.window_seconds - now))
            return False, retry_after
        bucket.append(now)
        return True, 0


def _hash_submitter(submitter_id: str) -> str:
    return hashlib.sha256(f"algophony-submitter:{submitter_id.strip().lower()}".encode("utf-8")).hexdigest()[:16]


class SealedGrader:
    """Validates and scores Track 1 submissions against server-side sealed ground-truth keys."""

    def __init__(
        self,
        config: SealedGraderConfig,
        *,
        clock: Callable[[], float] | None = None,
    ) -> None:
        self.config = config
        if config.sealed_key_json:
            key = config.sealed_key_json.encode("utf-8")
        elif config.sealed_key_path:
            key = config.sealed_key_path.read_bytes()
        else:
            raise GraderError("grader_unconfigured", "Missing sealed key.", status_code=503)
        if config.sealed_key_sha256 and hashlib.sha256(key).hexdigest() != config.sealed_key_sha256:
            raise GraderError("invalid_key_digest", "Sealed key integrity check failed.", status_code=503)
        if key.lstrip().startswith(b"["):
            rows = json.loads(key)
        else:
            rows = [json.loads(line) for line in key.splitlines() if line.strip()]
        self._refs = [ReferenceItem.from_dict(row) for row in rows]
        self._primary_ids: set[str] = {r.item_id for r in self._refs if r.is_primary_binary}
        self._all_allowed_ids: set[str] = {r.item_id for r in self._refs}
        if len(self._all_allowed_ids) != len(self._refs) or not all(self._all_allowed_ids):
            raise ValueError("Invalid or duplicate sealed IDs.")
        if {r.binary_label for r in self._refs if r.is_primary_binary} != {0, 1}:
            raise ValueError("Sealed key requires both primary binary classes.")
        if config.max_submission_bytes <= 0:
            raise ValueError("Invalid submission size limit.")
        self._lock = threading.Lock()
        index: Path | str = ":memory:"
        if config.audit_log_path:
            config.audit_log_path.parent.mkdir(parents=True, exist_ok=True)
            index = config.audit_log_path.with_suffix(".sha256.sqlite3")
        self._index = sqlite3.connect(index, check_same_thread=False)
        self._index.execute("CREATE TABLE IF NOT EXISTS graded (sha256 TEXT PRIMARY KEY)")
        self._rate_limiter = SlidingWindowRateLimiter(
            max_requests=self.config.rate_limit_max_requests,
            window_seconds=self.config.rate_limit_window_seconds,
            clock=clock,
        )

    @property
    def expected_primary_count(self) -> int:
        return len(self._primary_ids)

    def _write_audit_log(self, entry: dict[str, Any]) -> None:
        if self.config.audit_log_path is None:
            return
        self.config.audit_log_path.parent.mkdir(parents=True, exist_ok=True)
        with self.config.audit_log_path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(entry, ensure_ascii=False) + "\n")

    def _parse_and_validate_jsonl(self, raw_bytes: bytes) -> tuple[list[SubmissionRecord], set[str]]:
        if len(raw_bytes) == 0:
            raise GraderError("empty_submission", "Submission file is empty.")
        if len(raw_bytes) > self.config.max_submission_bytes:
            raise GraderError(
                "submission_too_large",
                f"Submission exceeds maximum allowed size of {self.config.max_submission_bytes} bytes.",
                status_code=413,
            )
        try:
            text = raw_bytes.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise GraderError("invalid_encoding", "Submission must be valid UTF-8 JSONL.") from exc

        records: list[SubmissionRecord] = []
        primary_seen: set[str] = set()
        flipped_seen: set[str] = set()
        duplicate_count = 0
        schema_error_samples: list[dict[str, Any]] = []

        for line_no, line in enumerate(text.splitlines(), start=1):
            stripped = line.strip()
            if not stripped:
                continue
            try:
                obj = json.loads(stripped)
            except json.JSONDecodeError as exc:
                raise GraderError(
                    "invalid_json",
                    f"Malformed JSON on line {line_no}: {exc.msg}",
                    details={"line": line_no},
                ) from exc
            if not isinstance(obj, dict):
                raise GraderError("invalid_json", f"Line {line_no} must be a JSON object.", details={"line": line_no})

            errs = validate_submission_record(obj)
            if errs:
                if len(schema_error_samples) < 5:
                    schema_error_samples.append({"line": line_no, "errors": errs[:3]})
                continue

            sub = SubmissionRecord.from_dict(obj)
            seen = flipped_seen if sub.meta.order_flipped else primary_seen
            if sub.item_id in seen:
                duplicate_count += 1
            seen.add(sub.item_id)
            records.append(sub)

        if schema_error_samples:
            raise GraderError(
                "schema_validation_failed",
                "Submission contains records violating algophony-test-submission.schema.json.",
                details={"sample_errors": schema_error_samples},
            )
        if duplicate_count > 0:
            raise GraderError(
                "duplicate_item_ids",
                f"Submission contains {duplicate_count} duplicate item_id and order entries.",
                details={"duplicate_count": duplicate_count},
            )

        extra_ids = (primary_seen | flipped_seen) - self._all_allowed_ids
        if extra_ids:
            raise GraderError(
                "unknown_item_ids",
                f"Submission contains {len(extra_ids)} unrecognized item_id(s) not present in this split.",
                details={"unknown_count": len(extra_ids)},
            )

        missing_primary = self._primary_ids - primary_seen
        if self.config.require_exact_coverage and missing_primary:
            # Anti-probing: reject partial submissions so attackers cannot bisect individual items,
            # and report ONLY the aggregate missing count (never key properties).
            raise GraderError(
                "incomplete_coverage",
                f"Submission is missing {len(missing_primary)} required primary split item(s). "
                "Complete split coverage is mandatory for sealed grading.",
                details={
                    "expected_primary_items": len(self._primary_ids),
                    "submitted_primary_items": len(primary_seen & self._primary_ids),
                    "missing_count": len(missing_primary),
                },
            )

        return records, primary_seen

    def grade_bytes(
        self,
        raw_bytes: bytes,
        *,
        submitter_id: str = "anonymous",
        model_id: str = "submitted_model",
        model_name: str | None = None,
        dataset_manifest_sha256: str | None = None,
        provider_openness: str = "open_weights_local",
        akouo_apparatus: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Validate, rate-limit, audit-log, and grade a sealed Track 1 submission.

        Strictly returns ONLY aggregate public metrics — zero per-item ground truth leakage!
        """
        sub_hash = _hash_submitter(submitter_id)
        payload_sha = hashlib.sha256(raw_bytes).hexdigest()
        now_iso = datetime.now(timezone.utc).isoformat()

        # 1. Rate limiting check
        with self._lock:
            allowed, retry_after = self._rate_limiter.check_and_record(sub_hash)
        if not allowed:
            self._write_audit_log(
                {
                    "timestamp": now_iso,
                    "submitter_hash": sub_hash,
                    "model_id": model_id,
                    "submission_sha256": payload_sha,
                    "status": "rejected_rate_limit",
                    "retry_after_s": retry_after,
                }
            )
            raise GraderError(
                "rate_limited",
                f"Rate limit exceeded ({self.config.rate_limit_max_requests} submissions per "
                f"{self.config.rate_limit_window_seconds}s). Retry after {retry_after}s.",
                status_code=429,
                details={"retry_after_seconds": retry_after},
            )

        # 2. Manifest SHA-256 binding check
        if self.config.expected_manifest_sha256:
            provided = (dataset_manifest_sha256 or "").strip().lower()
            expected = self.config.expected_manifest_sha256.strip().lower()
            if not provided or provided != expected:
                self._write_audit_log(
                    {
                        "timestamp": now_iso,
                        "submitter_hash": sub_hash,
                        "model_id": model_id,
                        "submission_sha256": payload_sha,
                        "dataset_manifest_sha256": provided or None,
                        "status": "rejected_manifest_mismatch",
                    }
                )
                raise GraderError(
                    "manifest_sha256_mismatch",
                    "dataset_manifest_sha256 is required and must match the official benchmark split manifest.",
                    status_code=400,
                )

        # 3. Parse & validate JSONL + exact item coverage
        try:
            records, _ = self._parse_and_validate_jsonl(raw_bytes)
        except GraderError as exc:
            self._write_audit_log(
                {
                    "timestamp": now_iso,
                    "submitter_hash": sub_hash,
                    "model_id": model_id,
                    "submission_sha256": payload_sha,
                    "status": f"rejected_{exc.code}",
                }
            )
            raise

        # 4. Score strictly with include_per_item=False
        raw_report = score_track1_listen(
            records,
            self._refs,
            model_metadata={
                "model_id": model_id,
                "model_name": model_name or model_id,
                "provider_openness": provider_openness,
                "akouo_apparatus": akouo_apparatus or {},
            },
            include_per_item=False,
        )

        # 5. Construct strict allow-listed public output (ZERO per-item labels, IDs, or generator keys)
        public_response: dict[str, Any] = {
            "status": "graded",
            "submission_sha256": payload_sha,
            "graded_at": now_iso,
            "model_id": raw_report["model_id"],
            "model_name": raw_report["model_name"],
            "ALI": raw_report["ALI"],
            "EAI": raw_report["EAI"],
            "LGI": raw_report["LGI"],
            "C_pair": raw_report["C_pair"],
            "provisional_grounding": raw_report["provisional_grounding"],
            "ba": raw_report["ba"],
            "auroc": raw_report["auroc"],
            "s_disc": raw_report["s_disc"],
            "bs": raw_report["bs"],
            "s_prob": raw_report["s_prob"],
            "ece_10": raw_report["ece_10"],
            "s_rel": raw_report["s_rel"],
            "s_cal": raw_report["s_cal"],
            "oce": raw_report["oce"],
            "fa_bal": raw_report["fa_bal"],
            "s_faith": raw_report["s_faith"],
            "s_listen": raw_report["s_listen"],
            "coverage": raw_report["coverage"],
            "refusal_rate": raw_report["refusal_rate"],
            "order_flip_rate": raw_report["order_flip_rate"],
            "failure_modes": raw_report["failure_modes"],
            "strata_auroc": raw_report["strata_auroc"],
            "diagnostic_strata": raw_report["diagnostic_strata"],
            "counts": {
                "n_primary": raw_report["counts"]["n_primary"],
                "n_valid": raw_report["counts"]["n_valid"],
                "n_invalid": raw_report["counts"]["n_invalid"],
                "n_diagnostic": raw_report["counts"]["n_diagnostic"],
            },
            "warnings": raw_report["warnings"],
        }

        # Belt-and-suspenders key assertion
        unexpected = set(public_response.keys()) - ALLOWED_PUBLIC_RESULT_KEYS
        if unexpected:
            raise RuntimeError(f"Internal sanitization error: unexpected keys {unexpected}")

        # A unique insert is atomic even for concurrent workers sharing the audit volume.
        try:
            with self._lock, self._index:
                self._index.execute("INSERT INTO graded VALUES (?)", (payload_sha,))
        except sqlite3.IntegrityError as exc:
            raise GraderError("duplicate_submission", "Submission already graded.", status_code=409) from exc

        self._write_audit_log(
            {
                "timestamp": now_iso,
                "submitter_hash": sub_hash,
                "model_id": model_id,
                "submission_sha256": payload_sha,
                "dataset_manifest_sha256": dataset_manifest_sha256,
                "status": "graded",
                "ALI": public_response["ALI"],
                "EAI": public_response["EAI"],
                "LGI": public_response["LGI"],
                "coverage": public_response["coverage"],
            }
        )
        return public_response
