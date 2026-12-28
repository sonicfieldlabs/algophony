"""Dataset loading, SHA-256 integrity checks, and Hugging Face Hub download utilities."""

from __future__ import annotations

import hashlib
import json
import os
import re
import wave
from collections.abc import Sequence
from dataclasses import dataclass, replace
from pathlib import Path, PureWindowsPath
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


def prepend_dev_anchors(
    target: EvaluationClip, anchors: Sequence[EvaluationClip], path: Path,
) -> EvaluationClip:
    """Create a transient three-part PCM stimulus without altering any source WAV."""
    if len(anchors) != 2:
        raise ValueError("Expected exactly two dev anchors")
    segments = []
    for clip in [*anchors, target]:
        if clip.audio_path is None:
            raise ValueError(f"Missing WAV for {clip.item_id}")
        with wave.open(str(clip.audio_path), "rb") as wav:
            if not segments:
                params = wav.getparams()
            elif wav.getparams() != params:
                raise ValueError("V2 requires identical PCM format and duration for anchors and target")
            pcm = wav.readframes(params.nframes)
            if not pcm or len(pcm) != params.nframes * params.nchannels * params.sampwidth:
                raise ValueError(f"Empty or truncated anchor stimulus input for {clip.item_id}")
            segments.append(pcm)
    with path.open("xb") as handle, wave.open(handle, "wb") as output:
        output.setparams(params)
        output.writeframes(b"".join(segments))
    return replace(
        target, audio_path=path, duration_s=3 * params.nframes / params.framerate,
        sample_rate_hz=params.framerate, channels=params.nchannels, sha256=None, metadata=None,
    )


def _relative_path(value: Any) -> Path:
    if not isinstance(value, str) or not value.strip():
        raise ValueError("Missing relative audio or manifest path")
    path = Path(value)
    if PureWindowsPath(value).anchor or "\\" in value or ".." in path.parts or path.is_absolute():
        raise ValueError(f"Unsafe relative path: {value!r}")
    return path


def _inside(root: Path, path: Path) -> Path:
    if not path.resolve().is_relative_to(root.resolve()):
        raise ValueError(f"Path escapes split directory: {path}")
    return path


def load_evaluation_split(
    manifest_or_dir: str | Path,
    *,
    split: str | None = None,
    verify_checksums: bool = False,
) -> tuple[list[EvaluationClip], dict[str, Any]]:
    """Load blinded evaluation clips from a local manifest JSON, JSONL, or split directory."""
    if split is not None and len(_relative_path(split).parts) != 1:
        raise ValueError("Invalid split")
    source = Path(manifest_or_dir)
    manifest_meta: dict[str, Any] = {}

    if source.is_dir():
        candidates = []
        if split:
            candidates.append(source / split / "manifest.jsonl")
            candidates.append(source / split / "manifest.json")
            candidates.append(source / f"{split}.jsonl")
            candidates.append(source / f"{split}.json")
        candidates.append(source / "manifest.jsonl")
        candidates.append(source / "manifest.json")
        manifest_file = next((c for c in candidates if c.exists()), None)
        if manifest_file is None:
            # Fall back to scanning WAV files inside the split/audio directory
            wav_candidates = []
            if split:
                wav_candidates.append(source / split / "audio")
                wav_candidates.append(source / split)
            wav_candidates.append(source / "audio")
            wav_candidates.append(source)
            wav_dir = next((d for d in wav_candidates if d.is_dir() and any(d.glob("*.wav"))), wav_candidates[-1])
            wavs = [_inside(source, w) for w in sorted(wav_dir.glob("*.wav")) if w.is_file()]
            if not wavs:
                raise FileNotFoundError(f"No manifest or WAV files in {source}")
            clips = [
                EvaluationClip(
                    item_id=w.stem,
                    audio_path=w,
                    sha256=sha256_file(w),
                )
                for w in wavs
            ]
            contents = json.dumps([(c.item_id, c.sha256) for c in clips], separators=(",", ":"))
            return clips, {
                "source": str(wav_dir), "manifest_sha256": hashlib.sha256(contents.encode()).hexdigest(),
                "split": split or "local",
            }
        source = _inside(source, manifest_file)

    base_dir = source.parent
    manifest_meta["manifest_path"] = str(source)
    manifest_meta["manifest_sha256"] = compute_manifest_sha256(source)

    if source.suffix == ".jsonl":
        rows = read_jsonl(source)
        inferred_split = source.parent.name if source.stem == "manifest" else source.stem
        manifest_meta["split"] = split or inferred_split
    else:
        raw = json.loads(source.read_text(encoding="utf-8"))
        if isinstance(raw, dict):
            manifest_meta.update({k: v for k, v in raw.items() if k != "items" and k not in manifest_meta})
        if isinstance(raw, dict) and "items" in raw:
            rows = list(raw["items"])
        elif isinstance(raw, dict) and split and split in raw and isinstance(raw[split], list):
            rows = list(raw[split])
        elif isinstance(raw, list):
            rows = raw
        else:
            raise ValueError(f"Unrecognized manifest structure in {source}")

    seen: set[str] = set()
    clips: list[EvaluationClip] = []
    for row in rows:
        if split and row.get("split") and row.get("split") != split:
            continue
        item_id = row.get("item_id")
        if not isinstance(item_id, str) or not item_id.strip():
            raise ValueError("Missing item_id")
        if item_id in seen:
            raise ValueError(f"Duplicate item_id: {item_id}")
        seen.add(item_id)
        audio_rel = (
            row.get("audio_relpath")
            or row.get("audio_path")
            or row.get("audio")
            or row.get("file")
        )
        p = _relative_path(audio_rel)
        audio_path = _inside(base_dir, base_dir / p)
        if not audio_path.is_file() and split:
            audio_path = _inside(base_dir, base_dir / split / p)
        if not audio_path.is_file():
            raise FileNotFoundError(f"Missing audio for {item_id}: {p}")
        expected_sha = row.get("sha256")
        if verify_checksums and expected_sha:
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
                metadata={
                    k: v
                    for k, v in row.items()
                    if k not in {"audio_relpath", "audio_path", "audio", "file"}
                },
            )
        )

    return clips, manifest_meta


PUBLIC_SPLITS = ("dev", "eval_public", "diagnostic")


def _verify_snapshot(root: Path, split: str) -> Path:
    """Check the selected split against the release-wide checksum index."""
    manifest = _inside(root, root / split / "manifest.jsonl")
    sums = _inside(root, root / "SHA256SUMS")
    checksums: dict[Path, str] = {}
    for line in sums.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        match = re.fullmatch(r"([0-9a-fA-F]{64}) [ *](.+)", line)
        if not match:
            raise ValueError("Malformed SHA256SUMS entry")
        relative = _relative_path(match[2])
        if relative.parts[:1] != (split,):
            continue
        path = _inside(root, root / relative)
        if path in checksums:
            raise ValueError(f"Duplicate SHA256SUMS entry for {relative}")
        checksums[path] = match[1].lower()

    if manifest not in checksums:
        raise ValueError("Split manifest missing from SHA256SUMS")
    for path, digest in checksums.items():
        if (path == manifest or path.suffix == ".wav") and sha256_file(path) != digest:
            raise ValueError(f"SHA256SUMS mismatch for {path.name}")

    clips, _ = load_evaluation_split(manifest, verify_checksums=True)
    if not clips:
        raise ValueError("Empty split manifest")
    for clip in clips:
        if (clip.audio_path not in checksums or clip.audio_path.suffix != ".wav"
                or (clip.metadata or {}).get("split", split) != split):
            raise ValueError(f"Missing or invalid split WAV in SHA256SUMS for {clip.item_id}")
    return manifest


def download_from_hf(
    repo_id: str = "sonicfield/algophony-bench",
    *,
    revision: str | None = None,
    split: str = "eval_public",
    out_dir: str | Path = "./algophony_data",
    token: str | None = None,
) -> Path:
    """Fetch original public WAVs and JSONL at a single immutable Hub commit."""
    if split not in PUBLIC_SPLITS:
        raise ValueError(f"Expected a public split in {PUBLIC_SPLITS}")
    try:
        from huggingface_hub import HfApi, snapshot_download
    except ImportError as exc:
        raise RuntimeError("Downloading requires huggingface-hub or algophony-bench[hf]") from exc

    token = token or os.environ.get("HF_TOKEN")
    revision = revision or os.environ.get("ALGOPHONY_HF_REVISION") or "main"
    if not re.fullmatch(r"[a-fA-F0-9]{40}", revision):
        revision = HfApi().dataset_info(repo_id, revision=revision, token=token).sha
    if not revision or not re.fullmatch(r"[a-fA-F0-9]{40}", revision):
        raise ValueError("Hub did not resolve the dataset revision to a commit SHA")
    root = snapshot_download(
        repo_id=repo_id,
        repo_type="dataset",
        token=token,
        revision=revision,
        allow_patterns=["SHA256SUMS", f"{split}/manifest.jsonl", f"{split}/audio/*.wav"],
        local_dir=Path(out_dir) / revision,
    )
    return _verify_snapshot(Path(root), split)


# Keep the original SDK entry point for existing callers.
download_hf_dataset = download_from_hf
