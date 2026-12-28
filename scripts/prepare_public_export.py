#!/usr/bin/env python3
"""
Create a sanitized code-only Algophony snapshot.

The public repository contains full local-mode code and empty data directories,
but excludes the local benchmark corpus, generated metadata, reports, audio,
uploads, secrets, caches, and private machine paths.
"""

from __future__ import annotations

import argparse
import fnmatch
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path


INCLUDE_ROOTS = [
    ".github",
    "apps",
    "atlas/taxonomies",
    "docs",
    "notebooks",
    "packages",
    "schemas",
    "scripts",
    "spaces",
    "studio",
    "workers",
]

INCLUDE_FILES = [
    ".env.example",
    ".gitignore",
    "CHANGELOG.md",
    "LICENSE",
    "README.md",
    "requirements.txt",
    "requirements-cloud.txt",
    "requirements-local-audio.txt",
    "requirements-local-macos-mlx.txt",
    "benchmark/DATASET_CARD.md",
    "benchmark/exports/algophony-test-leaderboard.json",
    "benchmark/exports/algophony-test-leaderboard.preview.json",
    "benchmark/exports/provider-status.json",
]

EXCLUDE_PATTERNS = [
    ".git/**",
    "**/.DS_Store",
    "**/.env",
    "**/.env.local",
    "**/.next/**",
    "**/.turbo/**",
    "**/__pycache__/**",
    "**/.pytest_cache/**",
    "**/.ruff_cache/**",
    "**/.mypy_cache/**",
    "**/node_modules/**",
    "**/dist/**",
    "**/build/**",
    "**/*.egg-info/**",
    "**/*.log",
    ".algophony/**",
    "apps/blind-listen/.blind-listen-data/**",
    "apps/blind-listen/.demo-bundle/**",
    "apps/web/.algophony-bench/**",
    "studio/.algophony-studio/**",
    "studio/ref/**",
    "**/*.pyc",
    "**/*.tsbuildinfo",
    "**/next-env.d.ts",
    "apps/web/package-lock.json.bak",
    "atlas/prompts/algophony-atlas-v0.1.jsonl",
    "benchmark/exports/model-comparison-v0.1.*",
    "benchmark/scores/**",
    "benchmark/suites/algophony-benchmark-lite-v0.1.json",
    "generations/metadata/*.jsonl",
    "generations/audio/*",
    "reports/json/**",
    "reports/markdown/**",
    "uploads/**",
    "**/*.wav",
    "**/*.mp3",
    "**/*.flac",
    "**/*.aiff",
    "**/*.aif",
    "**/*.ogg",
]

EMPTY_DIRS = [
    "atlas/prompts",
    "benchmark/exports",
    "benchmark/scores",
    "benchmark/suites",
    "generations/audio",
    "generations/metadata",
    "reports/json",
    "reports/markdown",
    "uploads/audio",
    "uploads/metadata",
]

README_TEXT = {
    "atlas/prompts/README.md": "# Public Prompt Data\n\nThe full local Atlas prompt corpus is not included in the public code export. Add schema-valid JSONL data here or mount local data with `ALGOPHONY_DATA_ROOT`.\n",
    "benchmark/README.md": "# Public Benchmark Data\n\nBenchmark machinery is included, but local benchmark result data is excluded from the public code export.\n",
    "generations/README.md": "# Public Generation Data\n\nGenerated metadata and audio files are local research data and are excluded from the public code export.\n",
    "reports/README.md": "# Public Reports\n\nListening report corpora are local research data and are excluded from the public code export.\n",
    "uploads/README.md": "# Uploads\n\nUploads are local-only and gitignored. Public exports include only empty directories.\n",
}

PRIVATE_PATH_PATTERNS = [
    re.compile(re.escape("/" + "Users" + "/") + r"\w+/"),
    re.compile(re.escape("/" + "home" + "/") + r"\w+/"),
    re.compile(re.escape("C:" + "\\Users\\") + r"\w+\\"),
]


def runtime_artifact(rel_path: str) -> bool:
    """Deny private runtime data even when accidentally committed or in a source archive."""
    parts = rel_path.replace("\\", "/").casefold().split("/")
    name = parts[-1]
    return (
        any(p in {".data", ".algophony", ".algophony-studio", ".blind-listen-data", "sealed", ".sealed", "test_hidden"}
            for p in parts)
        or (name.startswith(".env") and name != ".env.example")
        or fnmatch.fnmatch(name, "*.env*.local*")
        or ".jsonl" in name
        or name.startswith(("key_eval", "key_test", "answer_key", "answer-key", "sealed_key", "sealed-key",
                            "shortcut_audit_report."))
        or name.endswith((".key", ".pem", ".enc"))
    )


def excluded(rel_path: str) -> bool:
    return runtime_artifact(rel_path) or any(fnmatch.fnmatch(rel_path, pattern) for pattern in EXCLUDE_PATTERNS)


def export_paths(root: Path) -> list[str]:
    """Use the index as the allowlist. Archives may reuse a prior export inventory."""
    root = root.resolve()
    if (root / ".git").exists():
        result = subprocess.run(
            ["git", "ls-files", "--cached", "-z", "--", *INCLUDE_ROOTS, *INCLUDE_FILES],
            cwd=root, capture_output=True, check=True,
        )
        names = {os.fsdecode(p) for p in result.stdout.split(b"\0") if p}
    else:
        inventory = root / ".algophony-export-files"
        if not inventory.is_file() or inventory.is_symlink():
            raise ValueError("No Git index or export inventory. Refusing to sweep untracked files.")
        names = set(inventory.read_text(encoding="utf-8").splitlines())

    paths = []
    for name in sorted(names):
        if name not in INCLUDE_FILES and not any(name.startswith(folder + "/") for folder in INCLUDE_ROOTS):
            continue
        src = root / name
        if excluded(name) or ".." in Path(name).parts or len(name.splitlines()) != 1 or not name.isprintable():
            continue
        if not src.is_file() or src.resolve() != src:
            continue
        paths.append(name)
    return paths


def sanitize_text_files(out_dir: Path, dry_run: bool) -> list[str]:
    changed = []
    text_suffixes = {".md", ".mdx", ".txt", ".json", ".jsonl", ".csv", ".ts", ".tsx", ".py", ".js", ".mjs", ".yml", ".yaml"}
    for path in out_dir.rglob("*"):
        if path.is_dir() or path.suffix not in text_suffixes:
            continue
        try:
            text = path.read_text(errors="ignore")
        except Exception:
            continue
        updated = text
        # A regex alternation between home-directory prefixes is not a username.
        updated = re.sub(r"/U[s]ers/(?!\|/)[^/\s]+/", "$HOME/", updated)
        if updated != text:
            changed.append(path.relative_to(out_dir).as_posix())
            if not dry_run:
                path.write_text(updated)
    return changed


def validate_no_private_paths(out_dir: Path) -> list[str]:
    errors = []
    text_suffixes = {".md", ".mdx", ".txt", ".json", ".jsonl", ".csv", ".ts", ".tsx", ".py", ".js", ".mjs", ".yml", ".yaml"}
    for path in out_dir.rglob("*"):
        if path.is_dir() or path.suffix not in text_suffixes:
            continue
        text = path.read_text(errors="ignore")
        for pattern in PRIVATE_PATH_PATTERNS:
            if pattern.search(text):
                errors.append(path.relative_to(out_dir).as_posix())
                break
    return errors


def write_public_markers(out_dir: Path, dry_run: bool) -> None:
    if dry_run:
        return
    (out_dir / ".algophony-public-export").write_text("This tree was generated by scripts/prepare_public_export.py.\n")
    for directory in EMPTY_DIRS:
        target = out_dir / directory
        target.mkdir(parents=True, exist_ok=True)
        (target / ".gitkeep").touch()
    for rel_path, text in README_TEXT.items():
        path = out_dir / rel_path
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)


def run_hygiene(out_dir: Path) -> int:
    result = subprocess.run(
        [sys.executable, "scripts/export_release.py", "--dry-run"],
        cwd=out_dir,
        text=True,
        capture_output=True,
    )
    sys.stdout.write(result.stdout)
    sys.stderr.write(result.stderr)
    return result.returncode


def main() -> int:
    parser = argparse.ArgumentParser(description="Prepare sanitized Algophony public export.")
    parser.add_argument("--out", default=None, help="Output directory for export.")
    parser.add_argument("--dry-run", action="store_true", help="List export plan without writing files.")
    parser.add_argument("--force", action="store_true", help="Delete existing output directory first.")
    args = parser.parse_args()

    root = Path(__file__).resolve().parent.parent
    out_dir = Path(args.out).resolve() if args.out else root.parent / "algophony-public-release"

    if out_dir == root or out_dir in root.parents:
        parser.error("Output directory cannot contain the source tree.")
    try:
        copied = export_paths(root)
    except (OSError, ValueError, subprocess.CalledProcessError) as exc:
        parser.error(str(exc))
    if not args.dry_run:
        if out_dir.exists():
            if not args.force:
                print(f"Output exists: {out_dir}. Use --force to replace it.", file=sys.stderr)
                return 2
            shutil.rmtree(out_dir)
        out_dir.mkdir(parents=True)

    if args.dry_run:
        print(f"Would export {len(copied)} files to {out_dir}")
        for item in copied[:200]:
            print(f"  {item}")
        if len(copied) > 200:
            print(f"  ... {len(copied) - 200} more")
        return 0

    for name in copied:
        target = out_dir / name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(root / name, target)
    (out_dir / ".algophony-export-files").write_text("\n".join(copied) + "\n", encoding="utf-8")
    write_public_markers(out_dir, args.dry_run)
    changed = sanitize_text_files(out_dir, args.dry_run)
    private_path_errors = validate_no_private_paths(out_dir)
    if private_path_errors:
        print("Private paths remain in public export:", file=sys.stderr)
        for item in private_path_errors:
            print(f"  {item}", file=sys.stderr)
        return 1

    hygiene_code = run_hygiene(out_dir)
    if hygiene_code != 0:
        return hygiene_code

    print(f"\nExported {len(copied)} files to {out_dir}")
    if changed:
        print(f"Sanitized private paths in {len(changed)} file(s).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
