"""OpenAI native audio evaluation backend targeting gpt-audio-1.5."""

from __future__ import annotations

import base64
import os
import time
import warnings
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
    ) -> None:
        self.base_url = base_url or os.environ.get("OPENAI_BASE_URL")
        self._dashscope = False
        if self.base_url:
            endpoint = urlsplit(self.base_url)
            if endpoint.scheme not in ("http", "https") or not endpoint.hostname or endpoint.username:
                raise ValueError("Expected an HTTP(S) endpoint without embedded credentials.")
            self._dashscope = endpoint.hostname.endswith((".aliyuncs.com", ".aliyun.com"))
            self.api_key_env = api_key_env or ("OPENAI_API_KEY" if not base_url else None)
            # Never forward a default OpenAI secret to a user-specified gateway.
            self.api_key = api_key or (os.environ.get(self.api_key_env) if self.api_key_env else None)
            if endpoint.hostname in {"127.0.0.1", "localhost", "::1"} and not self.api_key_env:
                self.api_key = self.api_key or "local"
            spec = replace(
                resolve_model_spec("gpt-audio-1.5"), model_id=model, hf_or_api_id=model,
                display_name=model, model_family="openai_compatible",
                notes="OpenAI-compatible audio endpoint.",
            )
        else:
            spec = resolve_model_spec(model)
            if spec.backend != "openai":
                raise ValueError("An OpenAI-compatible gateway requires --base-url.")
            self.api_key_env = api_key_env or "OPENAI_API_KEY"
            self.api_key = api_key or os.environ.get(self.api_key_env)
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
        return self.spec.akouo_apparatus()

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
        if clip.audio_path is None or not clip.audio_path.exists():
            raise FileNotFoundError(f"Audio clip missing for {clip.item_id}: {clip.audio_path}")

        client = self._get_client()
        encoded = base64.b64encode(clip.audio_path.read_bytes()).decode("ascii")

        # Alibaba's compatible-mode endpoint expects a data URI and streamed deltas.
        if self._dashscope:
            encoded = f"data:audio/wav;base64,{encoded}"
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
                        {
                            "role": "user",
                            "content": [
                                {"type": "text", "text": user_prompt},
                                {
                                    "type": "input_audio",
                                    "input_audio": {
                                        "data": encoded,
                                        "format": "wav",
                                    },
                                },
                            ],
                        },
                    ],
                )
                if self._dashscope:
                    return "".join(chunk.choices[0].delta.content or "" for chunk in completion if chunk.choices)
                return completion.choices[0].message.content or ""
            except Exception as exc:  # noqa: BLE001
                last_err = exc
                if attempt + 1 < self.max_retries:
                    time.sleep(self.retry_backoff_s * (2**attempt))
        raise RuntimeError(f"OpenAI audio request failed for {clip.item_id} ({phase}): {last_err}") from last_err
