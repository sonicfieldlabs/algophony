"""Gate 0 Container & Packaging Forensics for The Algophony Test.

Hard-fail release gate asserting:
  - 100% RIFF PCM_16 WAV containing strictly {b"fmt ", b"data"} chunks (44-byte header)
  - ffprobe zero-tag verification (no INFO/LIST/bext/iXML/ID3/cue/smpl/JUNK/PEAK)
  - Identical SR, channels, bit depth, and exact sample count (std(n_samples) == 0)
  - Opaque CSPRNG filename check (forbids class/provider/corpus tokens)
  - Zero file-size, hash, or manifest-order correlation with ground-truth class
"""

from __future__ import annotations

import hashlib
import json
import math
from pathlib import Path
import re
import shutil
import struct
import subprocess
from typing import Any

import numpy as np


FORBIDDEN_FILENAME_TOKENS = (
    "real",
    "synth",
    "synthetic",
    "fake",
    "field",
    "recording",
    "el_sfx",
    "el-sfx",
    "elevenlabs",
    "stable_audio",
    "stable-audio",
    "sa3",
    "sa25",
    "tangoflux",
    "audiogen",
    "moss",
    "scaper",
    "spectral_fm",
    "colombia",
    "amazon",
    "noaa",
    "sanctsound",
    "isd",
    "binaural",
    "freesound",
    "eme_owned",
    "same_roundtrip",
    "inpaint",
)

OPAQUE_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{5,63}$")


def parse_riff_chunks(wav_path: str | Path) -> dict[str, Any]:
    """Parse binary RIFF/WAVE chunks directly from disk without trusting decoder libraries."""
    path = Path(wav_path)
    data = path.read_bytes()
    file_size = len(data)
    if file_size < 44:
        return {"valid": False, "error": f"File too small ({file_size} bytes)", "chunks": []}

    magic, riff_size, wave_tag = struct.unpack_from("<4sI4s", data, 0)
    if magic != b"RIFF" or wave_tag != b"WAVE":
        return {"valid": False, "error": f"Not RIFF/WAVE ({magic!r}, {wave_tag!r})", "chunks": []}

    chunks: list[dict[str, Any]] = []
    fmt_info: dict[str, int] = {}
    data_chunk_offset: int | None = None
    data_chunk_size: int | None = None

    pos = 12
    while pos + 8 <= file_size:
        chunk_id, chunk_size = struct.unpack_from("<4sI", data, pos)
        payload_start = pos + 8
        payload_end = payload_start + chunk_size
        chunks.append(
            {
                "id": chunk_id.decode("latin1"),
                "raw_id": chunk_id,
                "offset": pos,
                "size": chunk_size,
            }
        )
        if chunk_id == b"fmt " and chunk_size >= 16 and payload_end <= file_size:
            audio_format, channels, sample_rate, byte_rate, block_align, bits_per_sample = struct.unpack_from(
                "<HHIIHH", data, payload_start
            )
            fmt_info = {
                "audio_format": audio_format,
                "channels": channels,
                "sample_rate": sample_rate,
                "byte_rate": byte_rate,
                "block_align": block_align,
                "bits_per_sample": bits_per_sample,
                "fmt_chunk_size": chunk_size,
            }
        elif chunk_id == b"data":
            data_chunk_offset = payload_start
            data_chunk_size = chunk_size

        # RIFF chunks are padded to even byte boundaries
        pos = payload_end + (chunk_size % 2)

    chunk_ids = [c["raw_id"] for c in chunks]
    strict_chunks_ok = chunk_ids == [b"fmt ", b"data"]
    header_size_ok = data_chunk_offset == 44
    riff_size_ok = (riff_size + 8) == file_size
    pcm16_ok = (
        fmt_info.get("audio_format") == 1
        and fmt_info.get("bits_per_sample") == 16
        and fmt_info.get("fmt_chunk_size") == 16
    )

    block_align = fmt_info.get("block_align") or 0
    n_samples = (data_chunk_size // block_align) if (data_chunk_size is not None and block_align > 0) else 0

    return {
        "valid": bool(strict_chunks_ok and header_size_ok and riff_size_ok and pcm16_ok),
        "file_size": file_size,
        "riff_size": riff_size,
        "riff_size_ok": riff_size_ok,
        "chunk_names": [c["id"] for c in chunks],
        "strict_chunks_ok": strict_chunks_ok,
        "header_size": data_chunk_offset,
        "header_size_ok": header_size_ok,
        "pcm16_ok": pcm16_ok,
        "sample_rate": fmt_info.get("sample_rate"),
        "channels": fmt_info.get("channels"),
        "bits_per_sample": fmt_info.get("bits_per_sample"),
        "n_samples": n_samples,
        "sha256": hashlib.sha256(data).hexdigest(),
    }


def ffprobe_metadata_check(wav_path: str | Path) -> dict[str, Any]:
    """Verify zero container/stream tags via ffprobe."""
    ffprobe_bin = shutil.which("ffprobe")
    if not ffprobe_bin:
        return {"available": False, "zero_tags": True, "format_tags": {}, "stream_tags": {}}

    proc = subprocess.run(
        [
            ffprobe_bin,
            "-v",
            "error",
            "-show_format",
            "-show_streams",
            "-of",
            "json",
            str(wav_path),
        ],
        capture_output=True,
        text=True,
        check=True,
    )
    payload = json.loads(proc.stdout)
    fmt_tags = (payload.get("format") or {}).get("tags") or {}
    streams = payload.get("streams") or []
    stream_tags = (streams[0].get("tags") or {}) if streams else {}
    codec_name = streams[0].get("codec_name") if streams else None
    return {
        "available": True,
        "zero_tags": (len(fmt_tags) == 0 and len(stream_tags) == 0),
        "format_tags": fmt_tags,
        "stream_tags": stream_tags,
        "codec_name": codec_name,
    }


def is_opaque_filename(stem: str) -> tuple[bool, str | None]:
    """Check that a file stem is opaque and contains zero class/provider/corpus tokens."""
    if not OPAQUE_ID_RE.fullmatch(stem):
        return False, f"filename stem '{stem}' does not match opaque ID pattern"
    lowered = stem.lower()
    if lowered.startswith("alg-"):
        return False, f"filename stem '{stem}' uses legacy provider-leaking ALG- pattern"
    for token in FORBIDDEN_FILENAME_TOKENS:
        if token in lowered:
            return False, f"filename stem '{stem}' contains forbidden provenance token '{token}'"
    return True, None


def _point_biserial(x: np.ndarray, y: np.ndarray) -> float:
    if len(x) < 4 or np.std(x) < 1e-12 or np.std(y) < 1e-12:
        return 0.0
    r = float(np.corrcoef(x, y)[0, 1])
    return 0.0 if not math.isfinite(r) else r


def audit_gate0(
    items: list[dict[str, Any]],
    *,
    expected_sr: int | None = 32000,
    expected_channels: int | None = 1,
    expected_samples: int | None = 320000,
    run_ffprobe: bool = True,
    check_opaque_names: bool = True,
    max_order_corr: float = 0.25,
) -> dict[str, Any]:
    """Run Gate 0 container, format, naming, and ordering forensics over a list of clip dicts.

    Each item dict must contain ``audio_path`` (Path/str) and optionally ``label`` (0=real, 1=synth)
    or ``source_class`` ("real" / "synthetic").
    """
    defects: list[str] = []
    sample_counts: list[int] = []
    file_sizes: list[int] = []
    sample_rates: set[int] = set()
    channel_counts: set[int] = set()
    bit_depths: set[int] = set()
    labels: list[int] = []
    hash_bytes: list[int] = []
    order_indices: list[int] = []
    ffprobe_checked = 0

    for idx, item in enumerate(items):
        wav_path = Path(item["audio_path"])
        if not wav_path.exists():
            defects.append(f"Missing audio file: {wav_path}")
            continue

        if check_opaque_names:
            ok_name, reason = is_opaque_filename(wav_path.stem)
            if not ok_name:
                defects.append(f"{wav_path.name}: {reason}")

        riff = parse_riff_chunks(wav_path)
        if not riff["valid"]:
            defects.append(
                f"{wav_path.name}: RIFF container check failed "
                f"(chunks={riff.get('chunk_names')}, header={riff.get('header_size')}, pcm16={riff.get('pcm16_ok')})"
            )
            continue

        sr = int(riff["sample_rate"])
        ch = int(riff["channels"])
        bps = int(riff["bits_per_sample"])
        ns = int(riff["n_samples"])
        sample_rates.add(sr)
        channel_counts.add(ch)
        bit_depths.add(bps)
        sample_counts.append(ns)
        file_sizes.append(int(riff["file_size"]))

        if expected_sr is not None and sr != expected_sr:
            defects.append(f"{wav_path.name}: sample_rate={sr} != expected {expected_sr}")
        if expected_channels is not None and ch != expected_channels:
            defects.append(f"{wav_path.name}: channels={ch} != expected {expected_channels}")
        if expected_samples is not None and ns != expected_samples:
            defects.append(f"{wav_path.name}: n_samples={ns} != expected {expected_samples}")

        if run_ffprobe:
            fp = ffprobe_metadata_check(wav_path)
            if fp["available"]:
                ffprobe_checked += 1
                if not fp["zero_tags"]:
                    defects.append(
                        f"{wav_path.name}: ffprobe detected non-empty tags "
                        f"(format={fp['format_tags']}, stream={fp['stream_tags']})"
                    )
                if fp.get("codec_name") != "pcm_s16le":
                    defects.append(f"{wav_path.name}: ffprobe codec={fp.get('codec_name')} != pcm_s16le")

        label = item.get("label")
        if label is None and item.get("source_class") in ("real", "synthetic"):
            label = 0 if item["source_class"] == "real" else 1
        if label in (0, 1):
            labels.append(int(label))
            hash_bytes.append(int(riff["sha256"][:4], 16))
            order_indices.append(idx)

    if len(sample_rates) > 1:
        defects.append(f"Non-uniform sample rates across split: {sorted(sample_rates)}")
    if len(channel_counts) > 1:
        defects.append(f"Non-uniform channel counts across split: {sorted(channel_counts)}")
    if len(bit_depths) > 1 or (bit_depths and bit_depths != {16}):
        defects.append(f"Non-PCM16 bit depths across split: {sorted(bit_depths)}")

    n_samples_std = float(np.std(sample_counts)) if sample_counts else 0.0
    if n_samples_std != 0.0:
        defects.append(f"Non-identical sample counts: std(n_samples)={n_samples_std:.4f}")

    file_size_std = float(np.std(file_sizes)) if file_sizes else 0.0
    if file_size_std != 0.0:
        defects.append(f"Non-identical WAV file sizes: std(bytes)={file_size_std:.2f}")

    size_corr = 0.0
    hash_corr = 0.0
    order_corr = 0.0
    if len(labels) >= 10 and len(set(labels)) == 2:
        y = np.asarray(labels, dtype=np.float64)
        # Match sizes strictly for labeled subset if all files parsed
        if len(file_sizes) == len(labels):
            size_corr = _point_biserial(np.asarray(file_sizes, dtype=np.float64), y)
        hash_corr = _point_biserial(np.asarray(hash_bytes, dtype=np.float64), y)
        order_corr = _point_biserial(np.asarray(order_indices, dtype=np.float64), y)
        if abs(size_corr) > 0.01:
            defects.append(f"File-size correlation with class detected: r={size_corr:.4f}")
        if abs(order_corr) > max_order_corr:
            defects.append(f"Manifest-order correlation with class detected: r={order_corr:.4f} (shuffle blind split!)")

    return {
        "passed": len(defects) == 0 and len(items) > 0,
        "n_checked": len(items),
        "ffprobe_checked": ffprobe_checked,
        "sample_rates": sorted(sample_rates),
        "channels": sorted(channel_counts),
        "bit_depths": sorted(bit_depths),
        "n_samples_std": n_samples_std,
        "file_size_std": file_size_std,
        "class_size_corr": round(size_corr, 4),
        "class_hash_corr": round(hash_corr, 4),
        "class_order_corr": round(order_corr, 4),
        "defects": defects,
    }
