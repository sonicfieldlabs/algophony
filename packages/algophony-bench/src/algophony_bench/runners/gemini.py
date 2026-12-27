"""Google Gemini 2.5 Flash / Pro audio evaluation backend (google-genai SDK)."""

from __future__ import annotations

import os
import time
from typing import Any

from algophony_bench.dataset import EvaluationClip
from algophony_bench.registry import resolve_model_spec
from algophony_bench.runners.base import BaseAudioRunner


class GeminiAudioRunner(BaseAudioRunner):
    """Native WAV audio evaluation runner via Google GenAI (`gemini-2.5-flash`, `gemini-2.5-pro`)."""

    def __init__(
        self,
        model: str = "gemini-2.5-flash",
        *,
        api_key: str | None = None,
        max_retries: int = 4,
        retry_backoff_s: float = 2.0,
    ) -> None:
        spec = resolve_model_spec(model)
        self.spec = spec
        self.model_id = spec.model_id
        self.model_name = spec.display_name
        self.model_family = spec.model_family
        self.provider_openness = spec.provider_openness
        self.api_key = api_key or os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY")
        self.max_retries = max_retries
        self.retry_backoff_s = retry_backoff_s
        self._client: Any = None

    def akouo_apparatus(self) -> dict[str, Any]:
        return self.spec.akouo_apparatus()

    def _get_client(self) -> Any:
        if self._client is not None:
            return self._client
        try:
            from google import genai  # type: ignore[import-not-found]
        except ImportError as exc:
            raise RuntimeError(
                "GeminiAudioRunner requires the `[api]` extra: `pip install \"algophony-bench[api]\"`"
            ) from exc
        if not self.api_key:
            raise RuntimeError("Missing GEMINI_API_KEY (or GOOGLE_API_KEY) environment variable.")
        self._client = genai.Client(api_key=self.api_key)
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

        from google.genai import types  # type: ignore[import-not-found]

        client = self._get_client()
        audio_bytes = clip.audio_path.read_bytes()
        audio_part = types.Part.from_bytes(data=audio_bytes, mime_type="audio/wav")

        last_err: Exception | None = None
        for attempt in range(self.max_retries):
            try:
                response = client.models.generate_content(
                    model=self.spec.hf_or_api_id,
                    contents=[audio_part, user_prompt],
                    config=types.GenerateContentConfig(
                        system_instruction=system_prompt,
                        temperature=0.0,
                        response_mime_type="application/json",
                    ),
                )
                return response.text or ""
            except Exception as exc:  # noqa: BLE001
                last_err = exc
                if attempt + 1 < self.max_retries:
                    time.sleep(self.retry_backoff_s * (2**attempt))
        raise RuntimeError(f"Gemini request failed for {clip.item_id} ({phase}): {last_err}") from last_err
