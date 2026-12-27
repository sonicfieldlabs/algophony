"""Dataset loading, SHA-256 integrity checks, and Hugging Face Hub download utilities."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from algophony_bench.contracts import read_jsonl


@dataclass
class EvaluationClip:
    item_id: str
    audio_path: Path | None
    sha256: str | None = None
    duration_s: float = 10.0
    sample_rate_hz: int = 32000
    channels: int = 1
    metadata: dict[str, Any] | None = None


def sha256_file(path: str | Path) -> str:
    h = hashlib.sha256()
    with Path(path).open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def compute_manifest_sha256(manifest_path: str | Path) -> str:
    return sha256_file(manifest_path)


def load_evaluation_split(
    manifest_or_dir: str | Path,
    *,
    split: str | None = None,
    verify_checksums: bool = False,
) -> tuple[list[EvaluationClip], dict[str, Any]]:
    """Load blinded evaluation clips from a local manifest JSON, JSONL, or split directory."""
    source = Path(manifest_or_dir)
    manifest_meta: dict[str, Any] = {}

    if source.is_dir():
        candidates = []
        if split:
            candidates.append(source / split / "manifest.json")
            candidates.append(source / f"{split}.jsonl")
        candidates.append(source / "manifest.json")
        manifest_file = next((c for c in candidates if c.exists()), None)
        if manifest_file is None:
            # Fall back to scanning WAV files inside the directory
            wav_dir = source / split if (split and (source / split).is_dir()) else source
            wavs = sorted(wav_dir.glob("*.wav"))
            clips = [
                EvaluationClip(
                    item_id=w.stem,
                    audio_path=w,
                    sha256=sha256_file(w) if verify_checksums else None,
                )
                for w in wavs
            ]
            return clips, {"source": str(wav_dir), "manifest_sha256": None, "split": split or "local"}
        source = manifest_file

    base_dir = source.parent
    manifest_meta["manifest_path"] = str(source)
    manifest_meta["manifest_sha256"] = compute_manifest_sha256(source)

    if source.suffix == ".jsonl":
        rows = read_jsonl(source)
        manifest_meta["split"] = split or source.stem
    else:
        raw = json.loads(source.read_text(encoding="utf-8"))
        manifest_meta.update({k: v for k, v in raw.items() if k != "items"})
        if isinstance(raw, dict) and "items" in raw:
            rows = list(raw["items"])
        elif isinstance(raw, dict) and split and split in raw and isinstance(raw[split], list):
            rows = list(raw[split])
        elif isinstance(raw, list):
            rows = raw
        else:
            raise ValueError(f"Unrecognized manifest structure in {source}")

    clips: list[EvaluationClip] = []
    for row in rows:
        if split and row.get("split") and row.get("split") != split:
            continue
        item_id = str(row["item_id"])
        audio_rel = row.get("audio_path") or row.get("audio") or row.get("file")
        audio_path: Path | None = None
        if audio_rel:
            p = Path(str(audio_rel))
            audio_path = p if p.is_absolute() else (base_dir / p)
        expected_sha = row.get("sha256")
        if verify_checksums and expected_sha and audio_path is not None and audio_path.exists():
            actual = sha256_file(audio_path)
            if actual != expected_sha:
                raise ValueError(
                    f"Checksum mismatch for {item_id}: expected {expected_sha}, got {actual}"
                )
        clips.append(
            EvaluationClip(
                item_id=item_id,
                audio_path=audio_path,
                sha256=expected_sha,
                duration_s=float(row.get("duration_s", 10.0)),
                sample_rate_hz=int(row.get("sample_rate_hz", 32000)),
                channels=int(row.get("channels", 1)),
                metadata={k: v for k, v in row.items() if k not in {"audio_path", "audio", "file"}},
            )
        )

    return clips, manifest_meta


def download_hf_dataset(
    repo_id: str = "sonicfieldlabs/algophony-bench",
    *,
    config_name: str = "v0.1",
    split: str = "eval_public",
    out_dir: str | Path = "./algophony_data",
    token: str | None = None,
) -> Path:
    """Download a split from Hugging Face Datasets (Parquet) and export local WAVs + manifest.json."""
    try:
        from datasets import load_dataset  # type: ignore[import-not-found]
        import soundfile as sf  # type: ignore[import-not-found]
    except ImportError as exc:
        raise RuntimeError(
            "Downloading from Hugging Face requires the `[hf]` extra: "
            "`pip install \"algophony-bench[hf]\"`"
        ) from exc

    ds = load_dataset(repo_id, name=config_name, split=split, token=token)
    target_dir = Path(out_dir) / config_name / split
    audio_dir = target_dir / "audio"
    audio_dir.mkdir(parents=True, exist_ok=True)

    items: list[dict[str, Any]] = []
    for row in ds:
        item_id = str(row["item_id"])
        audio_info = row["audio"]
        wav_path = audio_dir / f"{item_id}.wav"
        sf.write(wav_path, audio_info["array"], int(audio_info["sampling_rate"]), subtype="PCM_16")
        file_sha = sha256_file(wav_path)
        items.append(
            {
                "item_id": item_id,
                "split": split,
                "audio_path": str(wav_path.relative_to(target_dir)),
                "sample_rate_hz": int(audio_info["sampling_rate"]),
                "duration_s": round(len(audio_info["array"]) / float(audio_info["sampling_rate"]), 3),
                "channels": 1 if audio_info["array"].ndim == 1 else int(audio_info["array"].shape[1]),
                "sha256": file_sha,
            }
        )

    manifest = {
        "repo_id": repo_id,
        "benchmark_version": config_name,
        "split": split,
        "count": len(items),
        "items": items,
    }
    manifest_path = target_dir / "manifest.json"
    manifest_path.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    return manifest_path
