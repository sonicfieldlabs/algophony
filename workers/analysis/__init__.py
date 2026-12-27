"""DSP sanitization, container forensics (Gate 0), and Clever-Hans shortcut auditing (Gate 1/2)."""

from .forensics import audit_gate0, ffprobe_metadata_check, parse_riff_chunks
from .sanitize import (
    CORE_MONO_CONFIG,
    STEREO_COMPANION_CONFIG,
    DualMonoRejectionError,
    SanitizeReport,
    SanitizeTrackConfig,
    sanitize_file,
    sanitize_pair,
)
from .shortcut_audit import (
    extract_engineering_features,
    extract_mfcc_features,
    run_full_shortcut_audit,
    run_gate1_audit,
    run_gate2_audit,
)

__all__ = [
    "CORE_MONO_CONFIG",
    "STEREO_COMPANION_CONFIG",
    "DualMonoRejectionError",
    "SanitizeReport",
    "SanitizeTrackConfig",
    "sanitize_file",
    "sanitize_pair",
    "parse_riff_chunks",
    "ffprobe_metadata_check",
    "audit_gate0",
    "extract_engineering_features",
    "extract_mfcc_features",
    "run_gate1_audit",
    "run_gate2_audit",
    "run_full_shortcut_audit",
]
