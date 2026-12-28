"""OpenAI native audio evaluation backend targeting gpt-audio-1.5."""

from __future__ import annotations

import base64
import os
import time
import warnings
from collections.abc import Sequence
from dataclasses import replace
from typing import Any
from urllib.parse import urlsplit

from algophony_bench.dataset import EvaluationClip
from algophony_bench.registry import resolve_model_spec
from algophony_bench.runners.base import BaseAudioRunner


class OpenAIAudioRunner(BaseAudioRunner):
    """Native WAV audio evaluation via OpenAI Chat Completions (`gpt-audio-1.5`).

    Note: `gpt-4o-audio-preview` is scheduled for sunset on January 20, 2027.
    Always default to `gpt-audio-1.5` for forward-compatible evaluation.
    """

    def __init__(
        self,
        model: str = "gpt-audio-1.5",
        *,
        api_key: str | None = None,
        base_url: str | None = None,
        api_key_env: str | None = None,
        max_retries: int = 4,
        retry_backoff_s: float = 2.0,
        audio_transform: str | None = None,
        openrouter_model: str | None = None,
        provider_order: Sequence[str] | None = None,
    ) -> None:
        super().__init__(audio_transform=audio_transform)
        self.provider: dict[str, Any] | None = None
        presets = {
            "qwen3.8-omni-flash": ("https://dashscope-intl.aliyuncs.com/compatible-mode/v1", "DASHSCOPE_API_KEY"),
            "openrouter-audio": ("https://openrouter.ai/api/v1", "OPENROUTER_API_KEY"),
        }
        preset = presets.get(model)
        self.base_url = base_url or (preset[0] if preset else os.environ.get("OPENAI_BASE_URL"))
        self.api_key_env = api_key_env
        if not base_url and not self.api_key_env:
            self.api_key_env = preset[1] if preset else "OPENAI_API_KEY"
        # An explicitly supplied gateway never inherits the default OpenAI key.
        self.api_key = api_key or (os.environ.get(self.api_key_env) if self.api_key_env else None)
        self._dashscope = False
        if self.base_url:
            endpoint = urlsplit(self.base_url)
            if endpoint.scheme not in ("http", "https") or not endpoint.hostname or endpoint.username:
                raise ValueError("Expected an HTTP(S) endpoint without embedded credentials.")
            self._dashscope = endpoint.hostname.endswith((".aliyuncs.com", ".aliyun.com"))
            if endpoint.hostname in {"127.0.0.1", "localhost", "::1"} and not self.api_key_env:
                self.api_key = self.api_key or "local"
        if preset or not self.base_url:
            spec = resolve_model_spec(model)
            if spec.backend != "openai":
                raise ValueError("An OpenAI-compatible gateway requires --base-url.")
        else:
            spec = replace(
                resolve_model_spec("gpt-audio-1.5"), model_id=model, hf_or_api_id=model,
                display_name=model, model_family="openai_compatible", loader_kind="openai_compatible",
                notes="OpenAI-compatible audio endpoint.",
            )
        if model == "openrouter-audio":
            routed = openrouter_model or os.environ.get("OPENROUTER_MODEL") or spec.hf_or_api_id
            if provider_order is None:
                default = "OpenAI" if routed == spec.hf_or_api_id else ""
                provider_order = os.environ.get("OPENROUTER_PROVIDER", default).split(",")
            spec = replace(spec, hf_or_api_id=routed)
        if provider_order is not None:
            if isinstance(provider_order, str):
                provider_order = provider_order.split(",")
            order = [p.strip() for p in provider_order if p.strip()]
            if not order:
                raise ValueError("Pin the OpenRouter provider with provider_order or OPENROUTER_PROVIDER.")
            self.provider = {"order": order, "allow_fallbacks": False, "require_parameters": True}
        if spec.sunset_warning:
            warnings.warn(spec.sunset_warning, DeprecationWarning, stacklevel=2)
        self.spec = spec
        self.model_id = spec.model_id
        self.model_name = spec.display_name
        self.model_family = spec.model_family
        self.provider_openness = spec.provider_openness
        self.max_retries = max_retries
        self.retry_backoff_s = retry_backoff_s
        self._client: Any = None

    def akouo_apparatus(self) -> dict[str, Any]:
        app = self.spec.akouo_apparatus()
        if self.provider is not None:
            app["provider"] = self.provider
        return app

    def _get_client(self) -> Any:
        if self._client is not None:
            return self._client
        try:
            from openai import OpenAI  # type: ignore[import-not-found]
        except ImportError as exc:
            raise RuntimeError(
                "OpenAIAudioRunner requires the `[api]` extra: `pip install \"algophony-bench[api]\"`"
            ) from exc
        if not self.api_key:
            if not self.api_key_env:
                raise RuntimeError("Set --api-key-env for the custom audio endpoint.")
            raise RuntimeError(f"Missing {self.api_key_env} environment variable.")
        kwargs: dict[str, Any] = {"api_key": self.api_key}
        if self.base_url:
            kwargs["base_url"] = self.base_url
        self._client = OpenAI(**kwargs)
        return self._client

    def generate_text(
        self,
        clip: EvaluationClip,
        *,
        system_prompt: str,
        user_prompt: str,
        phase: str,
        order_flipped: bool = False,
    ) -> str:
        return self.generate_multi_audio(
            [clip], system_prompt=system_prompt, user_prompt=user_prompt, phase=phase,
        )

    def generate_multi_audio(
        self, clips: Sequence[EvaluationClip], *, system_prompt: str, user_prompt: str, phase: str,
    ) -> str:
        client = self._get_client()
        content: list[dict[str, Any]] = [{"type": "text", "text": user_prompt}]
        for clip in clips:
            encoded = base64.b64encode(self.audio_bytes(clip)).decode("ascii")
            if self._dashscope:
                encoded = f"data:audio/wav;base64,{encoded}"
            content.append({"type": "input_audio", "input_audio": {"data": encoded, "format": "wav"}})
        extra = {"extra_body": {"provider": self.provider}} if self.provider else {}
        last_err: Exception | None = None
        for attempt in range(self.max_retries):
            try:
                completion = client.chat.completions.create(
                    model=self.spec.hf_or_api_id,
                    modalities=["text"],
                    stream=self._dashscope,
                    temperature=0.0,
                    messages=[
                        {"role": "system", "content": system_prompt},
                        {"role": "user", "content": content},
                    ],
                    **extra,
                )
                if self._dashscope:
                    return "".join(chunk.choices[0].delta.content or "" for chunk in completion if chunk.choices)
                return completion.choices[0].message.content or ""
            except Exception as exc:  # noqa: BLE001
                last_err = exc
                if attempt + 1 < self.max_retries:
                    time.sleep(self.retry_backoff_s * (2**attempt))
        raise RuntimeError(f"OpenAI audio request failed for {clips[0].item_id} ({phase}): {last_err}") from last_err
