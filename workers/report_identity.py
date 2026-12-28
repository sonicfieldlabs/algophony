"""Stable report references and opaque blind item identifiers."""

from __future__ import annotations

import hashlib
import re
import secrets


def report_id_for_audio(
    audio_id: str,
    assigned: str | None = None,
    *,
    salt: str | None = None,
) -> str:
    if not isinstance(audio_id, str) or not audio_id:
        raise ValueError("Report identity requires a non-empty audio ID")
    if assigned is not None:
        if not isinstance(assigned, str) or not re.fullmatch(r"AK-(?:[0-9]{4}|[0-9a-f]{64})", assigned):
            raise ValueError("Generation contains an invalid report identity")
        return assigned
    payload = f"{salt}:{audio_id}" if salt else audio_id
    return "AK-" + hashlib.sha256(payload.encode("utf-8")).hexdigest()


def build_blind_item_id(prefix: str = "alg_v1_eval", hex_length: int = 10) -> str:
    """Generate a CSPRNG opaque item identifier with zero provenance leakage."""
    clean_prefix = prefix.strip("_")
    if not re.fullmatch(r"[a-z0-9][a-z0-9_-]{1,32}", clean_prefix):
        raise ValueError(f"Invalid blind item prefix: {prefix!r}")
    if hex_length < 8 or hex_length > 32 or hex_length % 2 != 0:
        raise ValueError("hex_length must be an even integer between 8 and 32")
    return f"{clean_prefix}_{secrets.token_hex(hex_length // 2)}"
