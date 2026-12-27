"""Stable Audio 3 local adapter supporting Python/CUDA and Apple Silicon MLX.

Supports three benchmark-critical workflows:
  1. ``text_to_audio``  — open-weights Stable Audio 3 generation (medium / small-sfx / small-music)
  2. ``same_roundtrip`` — encode->decode real audio via the SAME autoencoder (diagnostic codec control)
  3. ``inpaint_hybrid`` — inpaint/splice synthetic events into a real ambient field recording
"""

from __future__ import annotations

import os
import random
import subprocess
from pathlib import Path
from typing import Any

import numpy as np

from .base import GenerationAdapter, GenerationError


def _seed_everything(seed: int, torch_module: Any | None = None) -> None:
    random.seed(seed)
    np.random.seed(seed % (2**32))
    if torch_module is not None:
        torch_module.manual_seed(seed)
        if hasattr(torch_module, "cuda") and torch_module.cuda.is_available():
            torch_module.cuda.manual_seed_all(seed)


class StableAudio3LocalAdapter(GenerationAdapter):
    provider_id = "stable_audio_3_local"
    provider_name = "Stable Audio 3 Local"
    provider_type = "ml_model"
    model_version = "stabilityai/stable-audio-3-medium"
    license_status = "Stable Audio 3 open-weights output - Stability AI Community License; verify upstream terms"
    max_duration_seconds = 380

    MLX_DIT_MAP = {
        "medium": "medium",
        "stabilityai/stable-audio-3-medium": "medium",
        "small-sfx": "sm-sfx",
        "sm-sfx": "sm-sfx",
        "stabilityai/stable-audio-3-small-sfx": "sm-sfx",
        "small-music": "sm-music",
        "sm-music": "sm-music",
        "stabilityai/stable-audio-3-small-music": "sm-music",
    }

    def __init__(
        self,
        model_variant: str | None = None,
        backend: str | None = None,
        mlx_bin: str | None = None,
        storage_dir: str = "generations/audio",
        provider_config: dict | None = None,
        **kwargs: Any,
    ):
        super().__init__(storage_dir=storage_dir, provider_config=provider_config, **kwargs)
        self.model_variant = (
            model_variant
            or os.getenv("ALGOPHONY_SA3_LOCAL_MODEL", "medium").strip()
            or "medium"
        )
        self.decoder_variant = os.getenv("ALGOPHONY_SA3_DECODER", "same-l").strip() or "same-l"
        self.mlx_bin = (
            mlx_bin
            or os.getenv("ALGOPHONY_SA3_MLX_BIN", "").strip()
            or None
        )
        self.device = os.getenv("ALGOPHONY_SA3_DEVICE", "auto").strip() or "auto"
        self.backend = (backend or os.getenv("ALGOPHONY_SA3_BACKEND", "auto")).strip().lower()
        self.steps = int(os.getenv("ALGOPHONY_SA3_STEPS", "8"))
        self.cfg_scale = float(os.getenv("ALGOPHONY_SA3_CFG_SCALE", "1.0"))
        self.max_duration_seconds = int(
            os.getenv("ALGOPHONY_SA3_MAX_DURATION", str(self.max_duration_seconds))
        )
        self.model_version = (
            self.model_variant
            if "/" in self.model_variant
            else f"stabilityai/stable-audio-3-{self.model_variant}"
        )
        self._model = None
        self._autoencoder = None

    def _select_backend(self) -> str:
        if self.backend in ("mlx", "cuda", "python"):
            return "mlx" if self.backend == "mlx" else "python"
        if self.mlx_bin and Path(self.mlx_bin).expanduser().exists():
            return "mlx"
        return "python"

    def _resolve_device(self, torch_module: Any) -> str:
        if self.device != "auto":
            return self.device
        if torch_module.cuda.is_available():
            return "cuda"
        if hasattr(torch_module.backends, "mps") and torch_module.backends.mps.is_available():
            return "mps"
        return "cpu"

    def _load_python_model(self):
        if self._model is not None:
            return self._model
        try:
            import torch
            from stable_audio_3 import StableAudioModel
        except ImportError as e:
            raise GenerationError(
                "not_installed",
                "Stable Audio 3 Python backend requires stable-audio-3 and torch (or set ALGOPHONY_SA3_MLX_BIN for Apple Silicon MLX).",
            ) from e
        try:
            device = self._resolve_device(torch)
            model = StableAudioModel.from_pretrained(self.model_variant)
            if hasattr(model, "to"):
                model = model.to(device)
            self._model = model
            self.device = device
        except Exception as e:
            raise GenerationError("model_access_error", f"Could not load Stable Audio 3 model {self.model_variant}: {e}") from e
        return self._model

    def _load_autoencoder(self, decoder_variant: str | None = None):
        target = decoder_variant or self.decoder_variant
        if self._autoencoder is not None and getattr(self, "_loaded_decoder", None) == target:
            return self._autoencoder
        try:
            import torch
            from stable_audio_3 import AutoencoderModel
        except ImportError as e:
            raise GenerationError(
                "not_installed",
                "SAME roundtrip requires stable-audio-3 AutoencoderModel and torch.",
            ) from e
        try:
            device = self._resolve_device(torch)
            ae = AutoencoderModel.from_pretrained(target)
            if hasattr(ae, "to"):
                ae = ae.to(device)
            self._autoencoder = ae
            self._loaded_decoder = target
            self.device = device
        except Exception as e:
            raise GenerationError("model_access_error", f"Could not load SAME autoencoder {target}: {e}") from e
        return self._autoencoder

    def _run_mlx(
        self,
        *,
        mode: str,
        prompt_text: str,
        negative_prompt: str | None,
        duration: float,
        steps: int,
        cfg_scale: float,
        seed: int | None,
        out_path: Path,
        init_audio_path: str | None = None,
        init_noise_level: float | None = None,
        inpaint_ranges: list[tuple[float, float]] | None = None,
    ) -> dict[str, Any]:
        if not self.mlx_bin:
            raise GenerationError("config_error", "Missing ALGOPHONY_SA3_MLX_BIN for MLX backend.")
        binary = Path(self.mlx_bin).expanduser()
        if not binary.exists():
            raise GenerationError("config_error", f"Stable Audio 3 MLX binary does not exist: {binary}")

        dit_name = self.MLX_DIT_MAP.get(self.model_variant, self.model_variant)
        cmd = [
            str(binary),
            "--prompt",
            prompt_text,
            "--dit",
            dit_name,
            "--decoder",
            self.decoder_variant,
            "--seconds",
            str(duration),
            "--steps",
            str(steps),
            "--cfg",
            str(cfg_scale),
            "--out",
            str(out_path),
        ]
        if negative_prompt:
            cmd.extend(["--negative-prompt", negative_prompt])
        if seed is not None:
            cmd.extend(["--seed", str(int(seed))])

        if mode == "same_roundtrip":
            if not init_audio_path:
                raise GenerationError("config_error", "same_roundtrip mode requires init_audio_path.")
            cmd.extend(["--init-audio", str(init_audio_path), "--init-noise-level", "0.0"])
        elif mode == "inpaint_hybrid":
            if not init_audio_path:
                raise GenerationError("config_error", "inpaint_hybrid mode requires init_audio_path.")
            cmd.extend(["--init-audio", str(init_audio_path)])
            ranges = inpaint_ranges or [(2.0, min(duration, 6.0))]
            for start_s, end_s in ranges:
                cmd.extend(["--inpaint-range", f"{float(start_s)},{float(end_s)}"])
        elif init_audio_path:
            cmd.extend(["--init-audio", str(init_audio_path)])
            if init_noise_level is not None:
                cmd.extend(["--init-noise-level", str(float(init_noise_level))])

        try:
            proc = subprocess.run(cmd, capture_output=True, text=True, timeout=600)
        except (OSError, subprocess.SubprocessError) as e:
            raise GenerationError("resource_error", f"Stable Audio 3 MLX execution failed: {e}") from e

        if proc.returncode != 0:
            raise GenerationError(
                "api_error",
                f"Stable Audio 3 MLX exited {proc.returncode}: {(proc.stderr or proc.stdout)[:400]}",
            )
        if not out_path.exists() or out_path.stat().st_size < 100:
            raise GenerationError("empty_response", f"Stable Audio 3 MLX did not write audio at {out_path}")

        return {
            "backend": "mlx",
            "dit": dit_name,
            "decoder": self.decoder_variant,
        }

    def _run_python(
        self,
        *,
        mode: str,
        prompt_text: str,
        negative_prompt: str | None,
        duration: float,
        steps: int,
        cfg_scale: float,
        seed: int | None,
        out_path: Path,
        init_audio_path: str | None = None,
        init_noise_level: float | None = None,
        inpaint_ranges: list[tuple[float, float]] | None = None,
    ) -> dict[str, Any]:
        try:
            import torch
            import torchaudio
        except ImportError as e:
            raise GenerationError(
                "not_installed",
                "Stable Audio 3 Python backend requires torch and torchaudio.",
            ) from e

        if seed is not None:
            _seed_everything(int(seed), torch)

        if mode == "same_roundtrip":
            if not init_audio_path:
                raise GenerationError("config_error", "same_roundtrip mode requires init_audio_path.")
            ae = self._load_autoencoder()
            waveform, sr = torchaudio.load(str(init_audio_path))
            with torch.no_grad():
                latents = ae.encode(waveform, sr)
                reconstructed = ae.decode(latents)
            audio = reconstructed[0] if getattr(reconstructed, "ndim", 0) == 3 else reconstructed
            if hasattr(audio, "detach"):
                audio = audio.detach().cpu()
            sample_rate = int(getattr(ae, "sample_rate", 44100))
            torchaudio.save(str(out_path), audio, sample_rate)
            return {
                "backend": "python",
                "device": self.device,
                "decoder": self.decoder_variant,
                "sample_rate": sample_rate,
            }

        model = self._load_python_model()
        gen_kwargs: dict[str, Any] = {
            "prompt": prompt_text,
            "duration": duration,
            "steps": steps,
            "cfg_scale": cfg_scale,
        }
        if negative_prompt:
            gen_kwargs["negative_prompt"] = negative_prompt
        if seed is not None:
            gen_kwargs["seed"] = int(seed)

        if mode == "inpaint_hybrid":
            if not init_audio_path:
                raise GenerationError("config_error", "inpaint_hybrid mode requires init_audio_path.")
            source = torchaudio.load(str(init_audio_path))
            ranges = inpaint_ranges or [(2.0, min(duration, 6.0))]
            gen_kwargs["inpaint_audio"] = source
            gen_kwargs["inpaint_mask_start_seconds"] = [float(r[0]) for r in ranges]
            gen_kwargs["inpaint_mask_end_seconds"] = [float(r[1]) for r in ranges]
        elif init_audio_path:
            gen_kwargs["init_audio"] = torchaudio.load(str(init_audio_path))
            if init_noise_level is not None:
                gen_kwargs["init_noise_level"] = float(init_noise_level)

        try:
            with torch.no_grad():
                audio = model.generate(**gen_kwargs)
        except RuntimeError as e:
            raise GenerationError("resource_error", f"Stable Audio 3 generation failed: {e}") from e
        except Exception as e:
            raise GenerationError("api_error", f"Stable Audio 3 generation failed: {e}") from e

        if hasattr(audio, "detach"):
            audio = audio.detach().cpu()
        if getattr(audio, "ndim", 0) == 3:
            audio = audio[0]
        if getattr(audio, "ndim", 0) == 1:
            audio = audio.unsqueeze(0)
        sample_rate = int(getattr(model, "sample_rate", 44100))
        torchaudio.save(str(out_path), audio, sample_rate)
        return {
            "backend": "python",
            "device": self.device,
            "decoder": self.decoder_variant,
            "sample_rate": sample_rate,
        }

    def generate(self, prompt_record: dict, generation_params: dict) -> dict:
        mode = str(generation_params.get("mode", "text_to_audio")).strip().lower()
        if mode not in ("text_to_audio", "same_roundtrip", "inpaint_hybrid"):
            raise GenerationError("config_error", f"Unsupported Stable Audio 3 mode: {mode}")

        prompt_text = str(prompt_record.get("prompt_text") or "")
        if mode != "same_roundtrip" and not prompt_text:
            raise GenerationError("config_error", f"Mode {mode} requires prompt_text.")

        variant = self.resolve_variant(generation_params)
        duration = self.resolve_duration(prompt_record, generation_params)
        seed = generation_params.get("seed")
        if seed is not None:
            seed = int(seed)
        steps = int(generation_params.get("steps", self.steps))
        cfg_scale = float(generation_params.get("cfg_scale", self.cfg_scale))
        negative_prompt = generation_params.get("negative_prompt")
        init_audio_path = generation_params.get("init_audio_path") or prompt_record.get("init_audio_path")
        init_noise_level = generation_params.get("init_noise_level")

        inpaint_ranges: list[tuple[float, float]] | None = None
        if generation_params.get("inpaint_ranges"):
            inpaint_ranges = [(float(a), float(b)) for a, b in generation_params["inpaint_ranges"]]
        elif generation_params.get("inpaint_mask_start_seconds") and generation_params.get("inpaint_mask_end_seconds"):
            starts = generation_params["inpaint_mask_start_seconds"]
            ends = generation_params["inpaint_mask_end_seconds"]
            inpaint_ranges = [(float(a), float(b)) for a, b in zip(starts, ends)]

        audio_id = self.build_audio_id(prompt_record["prompt_id"], variant)
        out_path = self.output_path(audio_id, "wav")

        backend = self._select_backend()
        runner = self._run_mlx if backend == "mlx" else self._run_python
        backend_meta = runner(
            mode=mode,
            prompt_text=prompt_text,
            negative_prompt=negative_prompt,
            duration=duration,
            steps=steps,
            cfg_scale=cfg_scale,
            seed=seed,
            out_path=out_path,
            init_audio_path=init_audio_path,
            init_noise_level=init_noise_level,
            inpaint_ranges=inpaint_ranges,
        )

        sha256 = self.sha256_file(out_path)
        params_out: dict[str, Any] = {
            "mode": mode,
            "model_variant": self.model_variant,
            "duration_seconds": duration,
            "steps": steps,
            "cfg_scale": cfg_scale,
            "seed": seed,
            **backend_meta,
        }
        if negative_prompt:
            params_out["negative_prompt"] = negative_prompt
        if inpaint_ranges:
            params_out["inpaint_ranges"] = [[a, b] for a, b in inpaint_ranges]
        if init_audio_path:
            params_out["has_init_audio"] = True

        record = self.build_metadata(
            prompt_record=prompt_record,
            variant=variant,
            duration=duration,
            storage_uri=self.relative_storage_uri(audio_id, "wav"),
            parameters=params_out,
            seed=seed,
            sha256=sha256,
            file_format="wav",
        )
        if mode == "inpaint_hybrid":
            record["source_type"] = "hybrid"
        return record


class StableAudio3MLXAdapter(StableAudio3LocalAdapter):
    provider_id = "stable_audio_3_mlx"
    provider_name = "Stable Audio 3 MLX"

    def __init__(self, **kwargs: Any):
        kwargs.setdefault("backend", "mlx")
        super().__init__(**kwargs)
