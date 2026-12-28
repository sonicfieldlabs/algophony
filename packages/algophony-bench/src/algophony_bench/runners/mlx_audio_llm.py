"""Apple Silicon MLX native Audio LLM runner (`mlx-vlm`) for Gemma 4 & MiniCPM-o."""

from __future__ import annotations

from contextlib import suppress
from typing import Any

from algophony_bench.dataset import EvaluationClip
from algophony_bench.registry import ModelSpec, resolve_model_spec
from algophony_bench.runners.base import BaseAudioRunner


class MLXAudioLLMRunner(BaseAudioRunner):
    """Native Apple Silicon MLX runner backed by `mlx-vlm` (4-bit unified memory).

    Supports locally cached MLX audio-capable multimodal models in `MODEL_REGISTRY`:
      - mlx-community/gemma-4-e4b-it-4bit (`gemma-4-e4b-mlx`)
      - mlx-community/gemma-4-e2b-it-4bit (`gemma-4-e2b-mlx`)
      - mlx-community/MiniCPM-o-4_5-4bit (`minicpm-o-4.5-mlx`)
    """

    def __init__(
        self,
        model: str = "gemma-4-e4b-mlx",
        *,
        max_new_tokens: int = 512,
        temperature: float = 0.0,
        local_model_path: str | None = None,
        audio_transform: str | None = None,
    ) -> None:
        super().__init__(audio_transform=audio_transform)
        spec = resolve_model_spec(model)
        if spec.backend != "mlx_audio_llm":
            raise ValueError(
                f"Model {model!r} belongs to backend {spec.backend!r}, not 'mlx_audio_llm'."
            )
        self.spec: ModelSpec = spec
        self.model_id = spec.model_id
        self.model_name = spec.display_name
        self.model_family = spec.model_family
        self.provider_openness = spec.provider_openness
        self.max_new_tokens = int(max_new_tokens)
        self.temperature = float(temperature)
        self.local_model_path = local_model_path
        self._model: Any = None
        self._processor: Any = None

    def akouo_apparatus(self) -> dict[str, Any]:
        app = self.spec.akouo_apparatus()
        app.update(
            {
                "runtime": "mlx_vlm",
                "quantization": self.spec.precision,
                "temperature": self.temperature,
                "max_new_tokens": self.max_new_tokens,
            }
        )
        return app

    def _ensure_loaded(self) -> tuple[Any, Any]:
        if self._model is not None and self._processor is not None:
            return self._model, self._processor
        try:
            import mlx_vlm  # type: ignore[import-not-found]
        except ImportError as exc:
            raise RuntimeError(
                "MLXAudioLLMRunner requires `mlx-vlm` on Apple Silicon (`pip install mlx-vlm`)."
            ) from exc

        source = self.local_model_path or self.spec.hf_or_api_id
        load_kwargs: dict[str, Any] = {}
        if self.spec.trust_remote_code:
            load_kwargs["trust_remote_code"] = True
        self._model, self._processor = mlx_vlm.load(source, **load_kwargs)
        return self._model, self._processor

    def generate_text(
        self,
        clip: EvaluationClip,
        *,
        system_prompt: str,
        user_prompt: str,
        phase: str,
        order_flipped: bool = False,
    ) -> str:
        if clip.audio_path is None or not clip.audio_path.exists():
            raise FileNotFoundError(f"Audio clip missing for {clip.item_id}: {clip.audio_path}")

        import mlx_vlm  # type: ignore[import-not-found]
        from mlx_vlm.prompt_utils import apply_chat_template  # type: ignore[import-not-found]

        model, processor = self._ensure_loaded()
        combined_prompt = f"{system_prompt}\n\n{user_prompt}" if system_prompt else user_prompt
        formatted_prompt = apply_chat_template(
            processor,
            model.config,
            combined_prompt,
            num_audios=1,
        )
        with self.audio_path(clip) as path:
            result = mlx_vlm.generate(
                model,
                processor,
                formatted_prompt,
                audio=str(path),
                max_tokens=self.max_new_tokens,
                temperature=self.temperature,
                verbose=False,
            )
        with suppress(ImportError, RuntimeError):
            import mlx.core as mx  # type: ignore[import-not-found]

            if hasattr(mx, "clear_cache"):
                mx.clear_cache()
        text = result.text if hasattr(result, "text") else str(result)
        return text.strip()


__all__ = ["MLXAudioLLMRunner"]
