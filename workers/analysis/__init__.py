"""DSP sanitization, container forensics (Gate 0), and Clever-Hans shortcut auditing (Gate 1/2)."""

from .dynamics_match import (
    apply_symmetric_mastering_chain,
    build_hard_ablation_release,
    compute_common_support_mask,
)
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
    "apply_symmetric_mastering_chain",
    "audit_gate0",
    "build_hard_ablation_release",
    "compute_common_support_mask",
    "extract_engineering_features",
    "extract_mfcc_features",
    "ffprobe_metadata_check",
    "parse_riff_chunks",
    "run_full_shortcut_audit",
    "run_gate1_audit",
    "run_gate2_audit",
    "sanitize_file",
    "sanitize_pair",
]
