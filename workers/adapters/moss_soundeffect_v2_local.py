"""MOSS-SoundEffect v2.0 local adapter (Flow-Matching Wan-Audio DiT + 48 kHz DAC-128d VAE).

Supports two benchmark workflows via an isolated Python environment (so
MOSS v2's pinned transformers/diffusers dependencies never conflict with
the core Algophony environment):
  1. ``text_to_audio``    — Flow-matching DiT generation (48 kHz DAC-128d VAE + Qwen3-1.7B)
  2. ``dac_48k_roundtrip`` — Pure 48 kHz DAC-128d VAE encode -> decode diagnostic control
"""

from __future__ import annotations

import json
import math
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
from typing import Any

import numpy as np
import soundfile as sf

from .base import GenerationAdapter, GenerationError


def validate_moss_v2_config(
    model_dir: str | None = None,
    repo_dir: str | None = None,
    python_bin: str | None = None,
) -> tuple[Path, Path, str]:
    """Validate MOSS SoundEffect v2.0 local paths & interpreter without coercing empty strings to '.'."""
    raw_model = (model_dir if model_dir is not None else os.getenv("ALGOPHONY_MOSS_V2_MODEL_DIR", "")).strip()
    raw_repo = (repo_dir if repo_dir is not None else os.getenv("ALGOPHONY_MOSS_V2_REPO_DIR", "")).strip()
    raw_python = (python_bin if python_bin is not None else os.getenv("ALGOPHONY_MOSS_V2_PYTHON", "")).strip()

    if not raw_model:
        raise GenerationError("config_error", "ALGOPHONY_MOSS_V2_MODEL_DIR is unset or empty.")
    if not raw_repo:
        raise GenerationError("config_error", "ALGOPHONY_MOSS_V2_REPO_DIR is unset or empty.")

    m_dir = Path(raw_model).expanduser()
    r_dir = Path(raw_repo).expanduser()
    if not m_dir.is_dir():
        raise GenerationError("config_error", "ALGOPHONY_MOSS_V2_MODEL_DIR must point to an existing MOSS v2 model directory.")
    has_model_files = any(
        (m_dir / marker).exists()
        for marker in ("config.json", "model_index.json", "dit", "vae", "text_encoder")
    ) or any(m_dir.glob("*.json")) or any(m_dir.glob("*.safetensors"))
    if not has_model_files:
        raise GenerationError("config_error", "ALGOPHONY_MOSS_V2_MODEL_DIR does not contain expected MOSS v2 model files.")
    if not (r_dir / "moss_soundeffect_v2").is_dir():
        raise GenerationError("config_error", "ALGOPHONY_MOSS_V2_REPO_DIR must contain moss_soundeffect_v2/.")

    resolved_python = raw_python or sys.executable
    py_path = Path(resolved_python).expanduser()
    if py_path.is_file():
        if not os.access(py_path, os.X_OK):
            raise GenerationError("config_error", "ALGOPHONY_MOSS_V2_PYTHON is not executable.")
        resolved_python = str(py_path)
    else:
        which_py = shutil.which(resolved_python)
        if not which_py:
            raise GenerationError("config_error", "ALGOPHONY_MOSS_V2_PYTHON executable not found.")
        resolved_python = which_py

    return m_dir, r_dir, resolved_python


def _redact_local_paths(text: str) -> str:
    return re.sub(r"(?:/Users/|/Volumes/|/home/|/private/var/|[A-Za-z]:\\)[^\s\"':;]+", "<redacted-path>", text)


_MOSS_V2_RUNNER_SCRIPT = r"""
import json, os, sys
from pathlib import Path
import numpy as np
import soundfile as sf
import torch

os.environ.setdefault("TORCHDYNAMO_DISABLE", "1")
if not hasattr(torch.jit, "script"):
    torch.jit.script = lambda fn, *a, **kw: fn

cfg = json.loads(sys.argv[1])
repo_dir = cfg["repo_dir"]
model_dir = cfg["model_dir"]
mode = cfg["mode"]
device = cfg["device"]
out_path = cfg["output_path"]

sys.path.insert(0, repo_dir)
from moss_soundeffect_v2 import MossSoundEffectPipeline
import moss_soundeffect_v2.diffsynth.pipelines.wan_audio as wan_audio_mod
import moss_soundeffect_v2.diffsynth.models.wan_video_dit as wan_video_mod
import moss_soundeffect_v2.diffsynth.models.wan_audio_dit as wan_audio_dit_mod

if device == "auto":
    if torch.cuda.is_available():
        device = "cuda"
    elif hasattr(torch.backends, "mps") and torch.backends.mps.is_available():
        device = "mps"
    else:
        device = "cpu"

if device == "mps":
    _orig_sin = wan_video_mod.sinusoidal_embedding_1d
    def _mps_safe_sin(dim, position):
        dev = position.device
        return _orig_sin(dim, position.detach().cpu()).to(device=dev, dtype=torch.float32)
    wan_video_mod.sinusoidal_embedding_1d = _mps_safe_sin
    wan_audio_dit_mod.sinusoidal_embedding_1d = _mps_safe_sin
    wan_audio_mod.sinusoidal_embedding_1d = _mps_safe_sin

pipe = MossSoundEffectPipeline.from_pretrained(model_dir, torch_dtype=torch.bfloat16, device="cpu")

def _move(mod, target_dev, target_dtype):
    if mod is None:
        return
    for m in mod.modules():
        for k, buf in list(m._buffers.items()):
            if isinstance(buf, torch.Tensor):
                if buf.is_complex():
                    dt = torch.complex64 if target_dev == "mps" else buf.dtype
                    m._buffers[k] = buf.to(device=target_dev, dtype=dt)
                elif buf.is_floating_point():
                    m._buffers[k] = buf.to(device=target_dev, dtype=target_dtype)
                else:
                    m._buffers[k] = buf.to(device=target_dev)
        for k, p in list(m._parameters.items()):
            if isinstance(p, torch.Tensor):
                p.data = p.data.to(device=target_dev, dtype=target_dtype if p.is_floating_point() else p.dtype)

pipe.engine.device = device
_move(pipe.engine.text_encoder, device, torch.bfloat16 if device != "cpu" else torch.float32)
_move(pipe.engine.dit, device, torch.bfloat16 if device != "cpu" else torch.float32)
_move(pipe.engine.vae, device, torch.float32)

if mode == "dac_48k_roundtrip":
    from scipy import signal
    import math
    init_path = Path(cfg["init_audio_path"])
    wav_in, sr_in = sf.read(str(init_path), dtype="float64", always_2d=True)
    mono = wav_in.mean(axis=1)
    if sr_in != pipe.sample_rate:
        g = math.gcd(sr_in, pipe.sample_rate)
        mono = signal.resample_poly(mono, pipe.sample_rate // g, sr_in // g)
    target_n = int(round(float(cfg["seconds"]) * pipe.sample_rate))
    crop_start_s = cfg.get("crop_start_s")
    crop_end_s = cfg.get("crop_end_s")
    if crop_start_s is not None and crop_end_s is not None:
        s0 = max(0, int(round(float(crop_start_s) * pipe.sample_rate)))
        s1 = min(len(mono), max(s0 + 1, int(round(float(crop_end_s) * pipe.sample_rate))))
        mono = mono[s0:s1]
    elif len(mono) > target_n:
        # Center interior crop matching Sanitizer v2 role-independent cropping
        start = max(0, (len(mono) - target_n) // 2)
        mono = mono[start : start + target_n]
    if len(mono) >= target_n:
        mono = mono[:target_n]
    else:
        mono = np.pad(mono, (0, target_n - len(mono)))
    with torch.no_grad():
        x_in = torch.from_numpy(mono.astype(np.float32)).unsqueeze(0).unsqueeze(0).to(device)
        enc = pipe.vae.encode(x_in)
        z = enc.mode() if hasattr(enc, "mode") else (enc[0].mode() if isinstance(enc, (tuple, list)) and hasattr(enc[0], "mode") else enc)
        rec = pipe.vae.decode(z)
        rec_np = rec[0, 0].detach().cpu().to(torch.float32).numpy()[:target_n]
    sf.write(out_path, rec_np, pipe.sample_rate, subtype="PCM_24")
else:
    audio = pipe(
        prompt=cfg["prompt"],
        seconds=float(cfg["seconds"]),
        max_inference_seconds=int(cfg["max_inference_seconds"]),
        num_inference_steps=int(cfg["steps"]),
        cfg_scale=float(cfg["cfg_scale"]),
        sigma_shift=float(cfg["sigma_shift"]),
        seed=int(cfg["seed"]),
    )
    wav = audio[0].detach().cpu().to(torch.float32).numpy()
    if wav.ndim == 2:
        wav = wav.T
    sf.write(out_path, wav, pipe.sample_rate, subtype="PCM_24")
"""


class MOSSSoundEffectV2LocalAdapter(GenerationAdapter):
    provider_id = "moss_sfx_v2_local"
    provider_name = "MOSS SoundEffect v2.0 Local"
    provider_type = "ml_model"
    model_version = "OpenMOSS-Team/MOSS-SoundEffect-v2.0"
    license_status = "OpenMOSS SoundEffect v2.0 generated output - Apache-2.0 model; verify upstream terms"
    max_duration_seconds = 30

    def __init__(
        self,
        model_dir: str | None = None,
        repo_dir: str | None = None,
        python_bin: str | None = None,
        storage_dir: str = "generations/audio",
        **kwargs: Any,
    ):
        super().__init__(storage_dir=storage_dir, **kwargs)
        self.model_dir, self.repo_dir, self.python_bin = validate_moss_v2_config(
            model_dir=model_dir,
            repo_dir=repo_dir,
            python_bin=python_bin,
        )
        self.device = os.getenv("ALGOPHONY_MOSS_V2_DEVICE", "auto").strip() or "auto"
        self.steps = int(os.getenv("ALGOPHONY_MOSS_V2_STEPS", "25"))
        self.cfg_scale = float(os.getenv("ALGOPHONY_MOSS_V2_CFG_SCALE", "4.0"))
        self.sigma_shift = float(os.getenv("ALGOPHONY_MOSS_V2_SIGMA_SHIFT", "5.0"))

    def generate(self, prompt_record: dict, generation_params: dict) -> dict:
        prompt_text = prompt_record.get("prompt_text", "")
        variant = self.resolve_variant(generation_params)
        duration = self.resolve_duration(prompt_record, generation_params)
        mode = str(generation_params.get("mode", "text_to_audio")).strip().lower()
        if mode not in ("text_to_audio", "dac_48k_roundtrip"):
            raise GenerationError("config_error", f"Unsupported MOSS v2 mode: {mode!r}")

        init_audio = generation_params.get("init_audio_path") or prompt_record.get("init_audio_path")
        if mode == "dac_48k_roundtrip" and (not init_audio or not Path(init_audio).is_file()):
            raise GenerationError("config_error", "dac_48k_roundtrip requires an existing init_audio_path.")

        seed = int(generation_params.get("seed") if generation_params.get("seed") is not None else 0)
        steps = int(generation_params.get("steps", self.steps))
        cfg_scale = float(generation_params.get("cfg_scale", self.cfg_scale))
        sigma_shift = float(generation_params.get("sigma_shift", self.sigma_shift))
        dur_ceil = int(math.ceil(float(duration)))
        requested_max_inf = int(generation_params.get("max_inference_seconds", max(15, dur_ceil + 1)))
        max_inf_s = min(self.max_duration_seconds, max(dur_ceil, requested_max_inf))

        audio_id = self.build_audio_id(prompt_record["prompt_id"], variant)
        out_path = self.output_path(audio_id, "wav")
        payload = {
            "repo_dir": str(self.repo_dir.resolve()),
            "model_dir": str(self.model_dir.resolve()),
            "mode": mode,
            "device": self.device,
            "output_path": str(out_path.resolve()),
            "prompt": prompt_text,
            "seconds": duration,
            "max_inference_seconds": max_inf_s,
            "steps": steps,
            "cfg_scale": cfg_scale,
            "sigma_shift": sigma_shift,
            "seed": seed,
            "init_audio_path": str(Path(init_audio).resolve()) if init_audio else None,
            "crop_start_s": generation_params.get("crop_start_s"),
            "crop_end_s": generation_params.get("crop_end_s"),
        }
        try:
            proc = subprocess.run(
                [self.python_bin, "-c", _MOSS_V2_RUNNER_SCRIPT, json.dumps(payload)],
                capture_output=True,
                text=True,
                timeout=float(generation_params.get("timeout_seconds", 600)),
            )
        except subprocess.TimeoutExpired as exc:
            raise GenerationError("timeout", f"MOSS SoundEffect v2 timed out after {exc.timeout}s.") from exc
        if proc.returncode != 0:
            detail = _redact_local_paths((proc.stderr or proc.stdout or "")[-1000:])
            raise GenerationError("api_error", f"MOSS SoundEffect v2 failed: {detail}")
        if not out_path.is_file() or out_path.stat().st_size == 0:
            raise GenerationError("empty_response", "MOSS SoundEffect v2 completed without writing output WAV.")

        try:
            wav_check, sr_check = sf.read(str(out_path), dtype="float64", always_2d=True)
        except Exception as exc:
            raise GenerationError("invalid_output", f"MOSS SoundEffect v2 wrote unreadable WAV: {type(exc).__name__}") from exc
        if wav_check.size == 0 or not np.all(np.isfinite(wav_check)) or sr_check <= 0:
            raise GenerationError("invalid_output", "MOSS SoundEffect v2 wrote empty or non-finite audio.")
        out_dur = wav_check.shape[0] / float(sr_check)
        if out_dur < max(0.5, float(duration) * 0.5):
            raise GenerationError("invalid_output", f"MOSS SoundEffect v2 output duration too short ({out_dur:.2f}s < {duration}s).")
        if float(np.sqrt(np.mean(wav_check**2))) < 1e-6:
            raise GenerationError("invalid_output", "MOSS SoundEffect v2 output is near-silent.")

        sha256 = self.sha256_file(out_path)
        return self.build_metadata(
            prompt_record=prompt_record,
            variant=variant,
            duration=round(out_dur, 4),
            storage_uri=self.relative_storage_uri(audio_id, "wav"),
            parameters={
                "model_id": self.model_version,
                "mode": mode,
                "duration_seconds": duration,
                "max_inference_seconds": max_inf_s,
                "steps": steps,
                "cfg_scale": cfg_scale,
                "sigma_shift": sigma_shift,
                "sample_rate": int(sr_check),
                "channels": int(wav_check.shape[1]),
                "seed": seed,
            },
            seed=seed,
            sha256=sha256,
            file_format="wav",
        )
