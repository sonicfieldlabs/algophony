"""Acoulogy Foundry curation, leakage-free prompt compilation, matched-pair generation, and blind release packaging."""

from .blind_packager import (
    ShortcutAuditBlockerError,
    decrypt_sealed_key,
    encrypt_sealed_key,
    package_blind_release,
)
from .foundry_curate import (
    ALLOWED_PUBLIC_DATASETS,
    CONTAMINATION_STRATUM_BY_DATASET,
    EXCLUDED_DATASETS,
    curate_from_foundry,
)
from .generate_pairs import run_pair_generation
from .prompt_compiler import (
    build_diagnostic_specs,
    compile_pair_specs,
    compile_scene_and_prompts,
    scrub_prompt_text,
    verify_prompt_scrubbed,
)

__all__ = [
    "ALLOWED_PUBLIC_DATASETS",
    "CONTAMINATION_STRATUM_BY_DATASET",
    "EXCLUDED_DATASETS",
    "curate_from_foundry",
    "scrub_prompt_text",
    "verify_prompt_scrubbed",
    "compile_scene_and_prompts",
    "compile_pair_specs",
    "build_diagnostic_specs",
    "run_pair_generation",
    "ShortcutAuditBlockerError",
    "encrypt_sealed_key",
    "decrypt_sealed_key",
    "package_blind_release",
]
