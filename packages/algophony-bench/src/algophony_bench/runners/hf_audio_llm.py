"""Open-weights Hugging Face Audio LLM runner with Colab GPU/VRAM auto-configuration."""

from __future__ import annotations

from typing import Any

from algophony_bench.dataset import EvaluationClip
from algophony_bench.registry import ModelSpec, recommend_models_for_vram, resolve_model_spec
from algophony_bench.runners.base import BaseAudioRunner


def detect_gpu_tier() -> dict[str, Any]:
    """Detect available CUDA/MPS GPU VRAM and classify Colab tier (CPU / T4 / L4 / A100)."""
    try:
        import torch  # type: ignore[import-not-found]
    except ImportError:
        return {"device": "cpu", "gpu_name": None, "vram_gb": 0.0, "tier": "CPU", "recommended_quantization": "none"}

    if torch.cuda.is_available():
        props = torch.cuda.get_device_properties(0)
        vram_gb = round(props.total_memory / (1024**3), 2)
        name = props.name
        if vram_gb >= 36.0:
            tier, quant = "A100", "bf16"
        elif vram_gb >= 20.0:
            tier, quant = "L4", "bf16"
        elif vram_gb >= 12.0:
            tier, quant = "T4", "4bit"
        else:
            tier, quant = "LOW_VRAM", "4bit"
        return {
            "device": "cuda",
            "gpu_name": name,
            "vram_gb": vram_gb,
            "tier": tier,
            "recommended_quantization": quant,
        }

    if hasattr(torch.backends, "mps") and torch.backends.mps.is_available():
        return {"device": "mps", "gpu_name": "Apple Silicon MPS", "vram_gb": 16.0, "tier": "MPS", "recommended_quantization": "fp16"}

    return {"device": "cpu", "gpu_name": None, "vram_gb": 0.0, "tier": "CPU", "recommended_quantization": "none"}


class HFAudioLLMRunner(BaseAudioRunner):
    """Unified Hugging Face Transformers Audio LLM runner.

    Covers all verified open Audio LLMs in `MODEL_REGISTRY`:
      - Qwen/Qwen2.5-Omni-3B & 7B (Thinker-only via `enable_audio_output=False` / Thinker class)
      - Qwen/Qwen2-Audio-7B-Instruct
      - google/gemma-3n-E4B-it
      - nvidia/audio-flamingo-3
      - mispeech/MiDashengLM-7B
      - DeSTA-ntu/DeSTA2.5-Audio-Llama-3.1-8B
      - microsoft/Phi-4-multimodal-instruct
      - mistralai/Voxtral-Mini-3B-2507
      - moonshotai/Kimi-Audio-7B-Instruct
      - Qwen/Qwen3-Omni-30B-A3B-Instruct
    """

    def __init__(
        self,
        model: str = "qwen2.5-omni-7b",
        *,
        quantization: str = "auto",  # "auto" | "none" | "bf16" | "fp16" | "4bit" | "8bit"
        thinker_only: bool | None = None,
        max_new_tokens: int = 768,
        device_map: str = "auto",
    ) -> None:
        spec = resolve_model_spec(model)
        if spec.backend != "hf_audio_llm":
            raise ValueError(f"Model {model!r} belongs to backend {spec.backend!r}, not 'hf_audio_llm'.")
        self.spec: ModelSpec = spec
        self.model_id = spec.model_id
        self.model_name = spec.display_name
        self.model_family = spec.model_family
        self.provider_openness = spec.provider_openness
        self.quantization = quantization
        self.thinker_only = spec.thinker_only if thinker_only is None else thinker_only
        self.max_new_tokens = max_new_tokens
        self.device_map = device_map
        self._model: Any = None
        self._processor: Any = None
        self._gpu_info = detect_gpu_tier()

    def akouo_apparatus(self) -> dict[str, Any]:
        app = self.spec.akouo_apparatus()
        app.update(
            {
                "quantization": self._resolved_quantization(),
                "thinker_only": self.thinker_only,
                "gpu_tier": self._gpu_info.get("tier"),
                "gpu_name": self._gpu_info.get("gpu_name"),
            }
        )
        return app

    def _resolved_quantization(self) -> str:
        if self.quantization != "auto":
            return self.quantization
        vram = float(self._gpu_info.get("vram_gb", 0.0))
        if vram > 0 and vram < self.spec.min_vram_gb:
            return "4bit"
        return str(self._gpu_info.get("recommended_quantization", "bf16"))

    def build_load_config(self) -> dict[str, Any]:
        """Return deterministic Hugging Face model loading kwargs for inspection or Colab display."""
        quant = self._resolved_quantization()
        cfg: dict[str, Any] = {
            "pretrained_model_name_or_path": self.spec.hf_or_api_id,
            "device_map": self.device_map,
            "trust_remote_code": self.spec.trust_remote_code,
            "quantization": quant,
            "thinker_only": self.thinker_only,
            "target_sample_rate_hz": self.spec.sample_rate_hz,
        }
        return cfg

    def _ensure_loaded(self) -> tuple[Any, Any]:
        if self._model is not None and self._processor is not None:
            return self._model, self._processor

        try:
            import torch  # type: ignore[import-not-found]
            import transformers  # type: ignore[import-not-found]
            from transformers import AutoModelForCausalLM, AutoProcessor  # type: ignore[import-not-found]
        except ImportError as exc:
            raise RuntimeError(
                "HFAudioLLMRunner requires the `[hf]` extra: `pip install \"algophony-bench[hf]\"`"
            ) from exc

        quant = self._resolved_quantization()
        load_kwargs: dict[str, Any] = {
            "device_map": self.device_map,
            "trust_remote_code": self.spec.trust_remote_code,
        }
        if quant == "4bit":
            from transformers import BitsAndBytesConfig  # type: ignore[import-not-found]

            load_kwargs["quantization_config"] = BitsAndBytesConfig(
                load_in_4bit=True,
                bnb_4bit_compute_dtype=torch.bfloat16 if torch.cuda.is_bf16_supported() else torch.float16,
                bnb_4bit_quant_type="nf4",
            )
        elif quant == "8bit":
            from transformers import BitsAndBytesConfig  # type: ignore[import-not-found]

            load_kwargs["quantization_config"] = BitsAndBytesConfig(load_in_8bit=True)
        elif quant == "bf16":
            load_kwargs["torch_dtype"] = torch.bfloat16
        elif quant == "fp16":
            load_kwargs["torch_dtype"] = torch.float16

        hf_id = self.spec.hf_or_api_id
        self._processor = AutoProcessor.from_pretrained(hf_id, trust_remote_code=self.spec.trust_remote_code)

        # Model-family specific loaders (Thinker-only saves ~2-4 GB VRAM on Omni models)
        if "Qwen2.5-Omni" in hf_id and self.thinker_only and hasattr(transformers, "Qwen2_5OmniThinkerForConditionalGeneration"):
            cls = getattr(transformers, "Qwen2_5OmniThinkerForConditionalGeneration")
            self._model = cls.from_pretrained(hf_id, **load_kwargs)
        elif "Qwen2-Audio" in hf_id and hasattr(transformers, "Qwen2AudioForConditionalGeneration"):
            cls = getattr(transformers, "Qwen2AudioForConditionalGeneration")
            self._model = cls.from_pretrained(hf_id, **load_kwargs)
        elif "gemma-3n" in hf_id.lower() and hasattr(transformers, "AutoModelForImageTextToText"):
            cls = getattr(transformers, "AutoModelForImageTextToText")
            self._model = cls.from_pretrained(hf_id, **load_kwargs)
        else:
            try:
                self._model = AutoModelForCausalLM.from_pretrained(hf_id, **load_kwargs)
            except ValueError:
                from transformers import AutoModelForSeq2SeqLM  # type: ignore[import-not-found]

                self._model = AutoModelForSeq2SeqLM.from_pretrained(hf_id, **load_kwargs)

        if hasattr(self._model, "disable_talker") and self.thinker_only:
            self._model.disable_talker()
        self._model.eval()
        return self._model, self._processor

    def _load_audio_mono(self, clip: EvaluationClip) -> tuple[Any, int]:
        if clip.audio_path is None or not clip.audio_path.exists():
            raise FileNotFoundError(f"Audio clip missing for {clip.item_id}: {clip.audio_path}")
        try:
            import librosa  # type: ignore[import-not-found]
        except ImportError as exc:
            raise RuntimeError("HFAudioLLMRunner requires `librosa` (`algophony-bench[hf]`).") from exc

        wav, sr = librosa.load(str(clip.audio_path), sr=self.spec.sample_rate_hz, mono=True)
        return wav, int(sr)

    def generate_text(
        self,
        clip: EvaluationClip,
        *,
        system_prompt: str,
        user_prompt: str,
        phase: str,
        order_flipped: bool = False,
    ) -> str:
        import torch  # type: ignore[import-not-found]

        model, processor = self._ensure_loaded()
        wav, sr = self._load_audio_mono(clip)

        conversation = [
            {"role": "system", "content": [{"type": "text", "text": system_prompt}]},
            {
                "role": "user",
                "content": [
                    {"type": "audio", "audio": wav},
                    {"type": "text", "text": user_prompt},
                ],
            },
        ]

        if hasattr(processor, "apply_chat_template"):
            prompt_text = processor.apply_chat_template(
                conversation, add_generation_prompt=True, tokenize=False
            )
            inputs = processor(
                text=prompt_text,
                audios=[wav],
                sampling_rate=sr,
                return_tensors="pt",
                padding=True,
            )
        else:
            inputs = processor(
                text=f"{system_prompt}\n\n{user_prompt}",
                audios=[wav],
                sampling_rate=sr,
                return_tensors="pt",
            )

        inputs = {k: v.to(model.device) if hasattr(v, "to") else v for k, v in inputs.items()}
        with torch.no_grad():
            gen_ids = model.generate(
                **inputs,
                max_new_tokens=self.max_new_tokens,
                do_sample=False,
            )
        input_len = inputs["input_ids"].shape[-1] if "input_ids" in inputs else 0
        out_tokens = gen_ids[:, input_len:] if input_len else gen_ids
        return processor.batch_decode(out_tokens, skip_special_tokens=True)[0].strip()


__all__ = ["HFAudioLLMRunner", "detect_gpu_tier", "recommend_models_for_vram"]
