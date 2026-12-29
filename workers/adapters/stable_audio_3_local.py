"""Stable Audio 3 local adapter supporting Python/CUDA and Apple Silicon MLX.

Supports three benchmark-critical workflows:
  1. ``text_to_audio``  — open-weights Stable Audio 3 generation (medium / small-sfx / small-music)
  2. ``same_roundtrip`` — encode->decode real audio via the SAME autoencoder (diagnostic codec control)
  3. ``inpaint_hybrid`` — inpaint/splice synthetic events into a real ambient field recording
"""

from __future__ import annotations

import math
import os
import random
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Any

import numpy as np
import soundfile as sf

from .base import GenerationAdapter, GenerationError


def _inpaint_ranges(params: dict, duration: float) -> list[tuple[float, float]]:
    """Validate both mask syntaxes before loading a backend or launching a process."""
    try:
        starts = params.get("inpaint_mask_start_seconds")
        ends = params.get("inpaint_mask_end_seconds")
        raw = params.get("inpaint_ranges")
        if starts is not None or ends is not None:
            if raw is not None or not isinstance(starts, (list, tuple)) or not isinstance(ends, (list, tuple)):
                raise ValueError
            raw = list(zip(starts, ends, strict=True))
        if raw is None:
            raw = [(min(2.0, duration / 3), min(duration, 6.0))]
        if not isinstance(raw, (list, tuple)) or not raw or any(not isinstance(r, (list, tuple)) for r in raw):
            raise ValueError
        ranges = [(float(start), float(end)) for start, end in raw]
        if any(not 0 <= start < end <= duration for start, end in ranges):
            raise ValueError
        return ranges
    except (TypeError, ValueError, OverflowError) as exc:
        raise GenerationError("config_error", "Inpainting requires paired ranges with 0 <= start < end <= duration.") from exc


def _validate_mlx_wav(path: Path) -> None:
    try:
        info = sf.info(path)
    except (OSError, RuntimeError) as exc:
        raise GenerationError("invalid_audio", "Could not decode MLX init audio.") from exc
    if (info.format, info.subtype, info.samplerate, info.channels) != ("WAV", "PCM_16", 44100, 2) or info.frames <= 0:
        raise GenerationError("invalid_audio", "MLX init audio requires nonempty 44.1 kHz stereo PCM16 WAV. Check ffmpeg.")


_SAME_MLX_ROUNDTRIP_SCRIPT = """
import math, sys
import numpy as np
import mlx.core as mx

mlx_dir, init_wav, out_wav, decoder_name, seconds_str = sys.argv[1:6]
sys.path.insert(0, mlx_dir)
sys.path.insert(0, mlx_dir + "/scripts")
import sa3_mlx as sa3
from models.defs.sa3_pipeline import patched_decode

audio_np = sa3.read_wav(init_wav)
n_in = audio_np.shape[-1]
req_samples = int(round(float(seconds_str) * sa3.SAMPLE_RATE)) if float(seconds_str) > 0 else n_in
target_out = min(n_in, req_samples)
T_lat = max(1, math.ceil(target_out / sa3.SAMPLES_PER_LATENT))
if decoder_name == "same-s" and T_lat % 2 != 0:
    T_lat += 1
target_samples = T_lat * sa3.SAMPLES_PER_LATENT
if n_in < target_samples:
    audio_np = np.pad(audio_np, ((0, 0), (0, target_samples - n_in)), mode="constant")
else:
    audio_np = audio_np[:, :target_samples]

enc_model, pad_mod = sa3.load_encoder(decoder_name, mx.float32)
patches_in = sa3.patch_audio(audio_np[None, ...], patch_size=256)
assert patches_in.shape[-1] % pad_mod == 0, f"T_audio_patches={patches_in.shape[-1]} not divisible by {pad_mod}"
latents = enc_model(mx.array(patches_in))
mx.eval(latents)
del enc_model

decoder, chunk_fn, (chunk, ovl) = sa3.load_decoder(decoder_name, mx.float32)
kernel = chunk + 2 * ovl
if T_lat > kernel:
    patches_out = chunk_fn(decoder, latents.astype(mx.float32), chunk, ovl)
elif T_lat % 2 == 0:
    patches_out = decoder(latents.astype(mx.float32))
else:
    patches_out = chunk_fn(decoder, latents.astype(mx.float32), 2, 2)
mx.eval(patches_out)
rec = patched_decode(patches_out, patch_size=256, channels=2)
mx.eval(rec)
rec_np = np.array(rec.astype(mx.float32))[0, :, :target_out]
sa3.save_wav(out_wav, rec_np)
"""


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
        decoder_variant: str | None = None,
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
        dit_key = self.MLX_DIT_MAP.get(self.model_variant, self.model_variant)
        default_dec = "same-s" if dit_key in ("sm-sfx", "sm-music") else "same-l"
        env_dec = os.getenv("ALGOPHONY_SA3_DECODER", "").strip()
        self.decoder_variant = (decoder_variant or env_dec or default_dec).strip()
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

    def _prepare_mlx_init_wav(self, init_audio_path: str, tmp_dir: Path, duration: float) -> Path:
        """Ensure init_audio is a 44.1 kHz 16-bit PCM stereo WAV expected by sa3_mlx.py."""
        src = Path(init_audio_path).expanduser().resolve()
        if not src.is_file():
            raise GenerationError("config_error", f"init_audio_path does not exist: {src}")
        ffmpeg_bin = shutil.which("ffmpeg")
        if not ffmpeg_bin:
            _validate_mlx_wav(src)
            return src
        converted = tmp_dir / "init_44k1_s16.wav"
        cmd = [
            ffmpeg_bin,
            "-v",
            "error",
            "-xerror",
            "-y",
            "-i",
            str(src),
            "-t",
            f"{float(duration):.4f}",
            "-ar",
            "44100",
            "-ac",
            "2",
            "-sample_fmt",
            "s16",
            str(converted),
        ]
        try:
            subprocess.run(cmd, check=True, capture_output=True, text=True, timeout=120)
        except (OSError, subprocess.SubprocessError) as e:
            raise GenerationError("resource_error", f"Failed converting init audio for SA3 MLX: {e}") from e
        _validate_mlx_wav(converted)
        return converted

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
        model_variant: str | None = None,
        decoder_variant: str | None = None,
    ) -> dict[str, Any]:
        if not self.mlx_bin:
            raise GenerationError("config_error", "Missing ALGOPHONY_SA3_MLX_BIN for MLX backend.")
        binary = Path(self.mlx_bin).expanduser().resolve()
        if not binary.exists():
            raise GenerationError("config_error", f"Stable Audio 3 MLX binary does not exist: {binary}")

        active_variant = model_variant or self.model_variant
        dit_name = self.MLX_DIT_MAP.get(active_variant, active_variant)
        if decoder_variant:
            active_decoder = decoder_variant
        elif model_variant:
            active_decoder = "same-s" if dit_name in ("sm-sfx", "sm-music") else "same-l"
        else:
            active_decoder = self.decoder_variant

        mlx_dir = binary.parent
        mlx_script = mlx_dir / "scripts" / "sa3_mlx.py"
        mlx_python = mlx_dir / ".venv" / "bin" / "python"
        is_real_mlx_repo = mlx_script.is_file() and mlx_python.is_file()
        abs_out = out_path.resolve()
        sub_env = {
            **os.environ,
            "HF_HUB_OFFLINE": os.getenv("HF_HUB_OFFLINE", "1"),
            "TRANSFORMERS_OFFLINE": os.getenv("TRANSFORMERS_OFFLINE", "1"),
        }

        with tempfile.TemporaryDirectory(prefix="algophony-sa3-mlx-") as tmp_str:
            tmp_dir = Path(tmp_str)
            effective_init: str | None = None
            if init_audio_path:
                effective_init = str(self._prepare_mlx_init_wav(str(init_audio_path), tmp_dir, duration))

            if mode == "same_roundtrip":
                if not effective_init:
                    raise GenerationError("config_error", "same_roundtrip mode requires init_audio_path.")
                if is_real_mlx_repo:
                    try:
                        proc = subprocess.run(
                            [
                                str(mlx_python),
                                "-c",
                                _SAME_MLX_ROUNDTRIP_SCRIPT,
                                str(mlx_dir),
                                effective_init,
                                str(abs_out),
                                active_decoder,
                                str(duration),
                            ],
                            cwd=str(mlx_dir),
                            env=sub_env,
                            capture_output=True,
                            text=True,
                            timeout=600,
                        )
                    except (OSError, subprocess.SubprocessError) as e:
                        raise GenerationError("resource_error", f"Stable Audio 3 MLX SAME roundtrip failed: {e}") from e
                    if proc.returncode != 0:
                        raise GenerationError(
                            "api_error",
                            f"Stable Audio 3 MLX SAME roundtrip exited {proc.returncode}: {(proc.stderr or proc.stdout)[:400]}",
                        )
                    if not abs_out.exists() or abs_out.stat().st_size < 100:
                        raise GenerationError("empty_response", f"Stable Audio 3 MLX SAME roundtrip did not write audio at {abs_out}")
                    return {
                        "backend": "mlx_same_autoencoder",
                        "dit": None,
                        "decoder": active_decoder,
                    }

            cmd = [
                str(binary),
                "--prompt",
                prompt_text,
                "--dit",
                dit_name,
                "--decoder",
                active_decoder,
                "--seconds",
                str(duration),
                "--steps",
                str(steps),
                "--cfg",
                str(cfg_scale),
                "--out",
                str(abs_out),
            ]
            if negative_prompt:
                cmd.extend(["--negative-prompt", negative_prompt])
            if seed is not None:
                cmd.extend(["--seed", str(int(seed))])

            if mode == "same_roundtrip":
                cmd.extend(["--init-audio", str(effective_init), "--init-noise-level", "0.0"])
            elif mode == "inpaint_hybrid":
                if not effective_init or not inpaint_ranges:
                    raise GenerationError("config_error", "inpaint_hybrid mode requires audio and mask ranges.")
                cmd.extend(["--init-audio", str(effective_init)])
                for start_s, end_s in inpaint_ranges:
                    cmd.extend(["--inpaint-range", f"{float(start_s)},{float(end_s)}"])
            elif effective_init:
                cmd.extend(["--init-audio", str(effective_init)])
                if init_noise_level is not None:
                    cmd.extend(["--init-noise-level", str(float(init_noise_level))])

            try:
                proc = subprocess.run(cmd, env=sub_env, capture_output=True, text=True, timeout=600)
            except (OSError, subprocess.SubprocessError) as e:
                raise GenerationError("resource_error", f"Stable Audio 3 MLX execution failed: {e}") from e

            if proc.returncode != 0:
                raise GenerationError(
                    "api_error",
                    f"Stable Audio 3 MLX exited {proc.returncode}: {(proc.stderr or proc.stdout)[:400]}",
                )
            if not abs_out.exists() or abs_out.stat().st_size < 100:
                raise GenerationError("empty_response", f"Stable Audio 3 MLX did not write audio at {abs_out}")

        return {
            "backend": "mlx",
            "dit": dit_name,
            "decoder": active_decoder,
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

        source = None
        if init_audio_path:
            try:
                waveform, sr = torchaudio.load(str(init_audio_path))
                if sr <= 0 or waveform.ndim != 2 or not waveform.numel() or not torch.isfinite(waveform).all():
                    raise ValueError("Expected a finite, nonempty channel-by-time waveform.")
                source = waveform, sr
            except (OSError, RuntimeError, ValueError, TypeError) as exc:
                raise GenerationError("invalid_audio", f"Could not load Stable Audio init audio: {exc}") from exc

        if mode == "same_roundtrip":
            if source is None:
                raise GenerationError("config_error", "same_roundtrip mode requires init_audio_path.")
            ae = self._load_autoencoder()
            with torch.no_grad():
                latents = ae.encode(*source)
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
            if source is None or not inpaint_ranges:
                raise GenerationError("config_error", "inpaint_hybrid mode requires audio and mask ranges.")
            gen_kwargs["inpaint_audio"] = source
            gen_kwargs["inpaint_mask_start_seconds"] = [r[0] for r in inpaint_ranges]
            gen_kwargs["inpaint_mask_end_seconds"] = [r[1] for r in inpaint_ranges]
        elif init_audio_path:
            gen_kwargs["init_audio"] = source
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
        if mode not in ("text_to_audio", "a2a_hybrid", "audio_to_audio", "same_roundtrip", "inpaint_hybrid"):
            raise GenerationError("config_error", f"Unsupported Stable Audio 3 mode: {mode}")

        prompt_text = str(prompt_record.get("prompt_text") or "")
        if mode != "same_roundtrip" and not prompt_text:
            raise GenerationError("config_error", f"Mode {mode} requires prompt_text.")

        variant = self.resolve_variant(generation_params)
        try:
            requested = float(generation_params.get("duration_seconds", prompt_record.get("duration_target", 30)))
            duration = self.resolve_duration(prompt_record, generation_params)
            if not math.isfinite(requested) or duration <= 0:
                raise ValueError
        except (ValueError, TypeError, OverflowError) as exc:
            raise GenerationError("config_error", "Stable Audio duration must be finite and positive.") from exc
        seed = generation_params.get("seed")
        if seed is not None:
            seed = int(seed)
        steps = int(generation_params.get("steps", self.steps))
        cfg_scale = float(generation_params.get("cfg_scale", self.cfg_scale))
        negative_prompt = generation_params.get("negative_prompt")
        init_audio_path = generation_params.get("init_audio_path") or prompt_record.get("init_audio_path")
        init_noise_level = generation_params.get("init_noise_level")
        if init_noise_level is None and mode in ("a2a_hybrid", "audio_to_audio"):
            init_noise_level = float(generation_params.get("strength", 0.65))

        inpaint_ranges = _inpaint_ranges(generation_params, duration) if mode == "inpaint_hybrid" else None
        if mode in ("a2a_hybrid", "audio_to_audio", "inpaint_hybrid", "same_roundtrip") and not init_audio_path:
            raise GenerationError("config_error", f"{mode} requires init_audio_path.")
        if init_audio_path:
            if not isinstance(init_audio_path, (str, Path)) or not Path(init_audio_path).expanduser().is_file():
                raise GenerationError("config_error", "init_audio_path must be an existing audio file.")
            init_audio_path = str(Path(init_audio_path).expanduser())

        audio_id = self.build_audio_id(prompt_record["prompt_id"], variant)
        out_path = self.output_path(audio_id, "wav")
        model_override = generation_params.get("model_variant")
        decoder_override = generation_params.get("decoder_variant")

        backend = self._select_backend()
        if backend == "mlx":
            backend_meta = self._run_mlx(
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
                model_variant=model_override,
                decoder_variant=decoder_override,
            )
        else:
            backend_meta = self._run_python(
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
            "model_variant": model_override or self.model_variant,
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
        if mode in ("a2a_hybrid", "audio_to_audio", "inpaint_hybrid"):
            record["source_type"] = "hybrid"
        return record


class StableAudio3MLXAdapter(StableAudio3LocalAdapter):
    provider_id = "stable_audio_3_mlx"
    provider_name = "Stable Audio 3 MLX"

    def __init__(self, **kwargs: Any):
        kwargs.setdefault("backend", "mlx")
        super().__init__(**kwargs)
