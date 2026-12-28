"""Stable Audio via configurable Stability API endpoints."""

from __future__ import annotations

import math
import os
import time

import requests

from .base import GenerationAdapter, GenerationError
from .cloud_utils import save_audio_response


def _default_endpoint(path: str) -> str:
    base_url = os.getenv("ALGOPHONY_STABILITY_API_BASE_URL", "https://api.stability.ai").rstrip("/")
    return f"{base_url}{path}"


class StableAudioStabilityAdapter(GenerationAdapter):
    provider_id = "stable_audio_stability_api"
    provider_name = "Stable Audio Stability API"
    provider_type = "ml_model"
    model_version = "stable-audio"
    license_status = "Stability API generated output - review Stability API terms before publication"
    max_duration_seconds = 190
    default_endpoint_path = "/v2beta/audio/stable-audio-2/text-to-audio"
    default_results_path = "/v2beta/audio/results/{id}"
    endpoint_env = "ALGOPHONY_STABLE_AUDIO_ENDPOINT"
    model_parameter: str | None = None
    min_duration_seconds = 1.0
    max_prompt_chars = 10000
    supports_async_202 = False

    def __init__(
        self,
        api_key: str | None = None,
        endpoint: str | None = None,
        storage_dir: str = "generations/audio",
        poll_interval_seconds: float | None = None,
        poll_timeout_seconds: float | None = None,
        **kwargs,
    ):
        super().__init__(storage_dir=storage_dir, **kwargs)
        self.api_key = api_key or os.getenv("ALGOPHONY_STABILITY_API_KEY", "")
        self.endpoint = endpoint or os.getenv(self.endpoint_env, "") or _default_endpoint(self.default_endpoint_path)
        self.results_url_template = os.getenv(
            "ALGOPHONY_STABILITY_RESULTS_URL_TEMPLATE",
            _default_endpoint(self.default_results_path),
        )
        self.payload_mode = os.getenv("ALGOPHONY_STABILITY_PAYLOAD_MODE", "multipart").strip().lower()
        self.output_format = os.getenv("ALGOPHONY_STABLE_AUDIO_OUTPUT_FORMAT", "wav").strip().lower()
        self.poll_interval_seconds = (
            float(poll_interval_seconds)
            if poll_interval_seconds is not None
            else float(os.getenv("ALGOPHONY_STABILITY_POLL_INTERVAL_SECONDS", "2.0"))
        )
        self.poll_timeout_seconds = (
            float(poll_timeout_seconds)
            if poll_timeout_seconds is not None
            else float(os.getenv("ALGOPHONY_STABILITY_POLL_TIMEOUT_SECONDS", "600.0"))
        )
        if not self.api_key:
            raise GenerationError("config_error", "Missing ALGOPHONY_STABILITY_API_KEY.")

    def _poll_async_result(
        self,
        generation_id: str,
        headers: dict[str, str],
        poll_interval: float,
        poll_timeout: float,
        *,
        deadline: float | None = None,
    ) -> tuple[object, int]:
        """Poll GET /v2beta/audio/results/{id} until HTTP 200 or error/timeout."""
        results_url = self.results_url_template.format(id=generation_id)
        if not math.isfinite(poll_timeout) or not math.isfinite(poll_interval) or poll_interval < 0:
            raise GenerationError("config_error", "Invalid polling timeout or interval.")
        if deadline is None:
            deadline = time.monotonic() + poll_timeout
        polls = 0

        def remaining() -> float:
            seconds = deadline - time.monotonic()
            if seconds <= 0:
                raise GenerationError(
                    "timeout",
                    f"Stability async generation {generation_id} timed out after {poll_timeout:.1f}s ({polls} polls).",
                )
            return seconds

        while True:
            timeout = min(120.0, remaining())
            polls += 1
            try:
                poll_resp = requests.get(results_url, headers=headers, timeout=timeout)
            except requests.Timeout as e:
                raise GenerationError("timeout", f"Stability async poll timed out: {e}") from e
            except requests.RequestException as e:
                raise GenerationError("network_error", f"Stability async poll failed: {e}") from e

            budget = remaining()
            if poll_resp.status_code == 200:
                return poll_resp, polls
            if poll_resp.status_code == 202:
                if poll_interval > 0:
                    time.sleep(min(poll_interval, budget))
                continue
            if poll_resp.status_code in (401, 403):
                raise GenerationError("auth_error", f"Stability API poll auth failed: HTTP {poll_resp.status_code}")
            if poll_resp.status_code == 429:
                raise GenerationError("quota_exceeded", f"Stability API poll rate-limited: HTTP 429")
            raise GenerationError(
                "api_error",
                f"Stability async poll HTTP {poll_resp.status_code}: {poll_resp.text[:300]}",
            )

    def generate(self, prompt_record: dict, generation_params: dict) -> dict:
        prompt_text = prompt_record["prompt_text"]
        if len(prompt_text) > self.max_prompt_chars:
            raise GenerationError(
                "prompt_too_long",
                f"Stability prompt is {len(prompt_text)} characters; maximum is {self.max_prompt_chars}.",
            )

        variant = self.resolve_variant(generation_params)
        duration = max(self.min_duration_seconds, self.resolve_duration(prompt_record, generation_params))
        seed = generation_params.get("seed")
        audio_id = self.build_audio_id(prompt_record["prompt_id"], variant)
        output_format = str(generation_params.get("output_format", self.output_format)).lower()
        payload: dict[str, object] = {
            "prompt": prompt_text,
            "duration": duration,
            "output_format": output_format,
        }
        if self.model_parameter:
            payload["model"] = self.model_parameter
        if seed is not None:
            payload["seed"] = seed
        for key in ("steps", "cfg_scale", "negative_prompt"):
            if generation_params.get(key) is not None:
                payload[key] = generation_params[key]

        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Accept": "audio/*, application/json",
        }
        poll_interval = float(generation_params.get("poll_interval_seconds", self.poll_interval_seconds))
        poll_timeout = float(generation_params.get("timeout_seconds", self.poll_timeout_seconds))
        if not math.isfinite(poll_timeout) or poll_timeout <= 0 or not math.isfinite(poll_interval) or poll_interval < 0:
            raise GenerationError("config_error", "Expected a positive deadline and a non-negative poll interval.")
        deadline = time.monotonic() + poll_timeout
        try:
            if self.payload_mode == "json":
                response = requests.post(
                    self.endpoint,
                    json=payload,
                    headers={**headers, "Content-Type": "application/json"},
                    timeout=min(600.0, poll_timeout),
                )
            else:
                response = requests.post(
                    self.endpoint,
                    files={key: (None, str(value)) for key, value in payload.items() if value is not None},
                    headers=headers,
                    timeout=min(600.0, poll_timeout),
                )
        except requests.Timeout as e:
            raise GenerationError("timeout", f"Stability generation timed out: {e}") from e
        except requests.RequestException as e:
            raise GenerationError("network_error", str(e)) from e

        if response.status_code in (401, 403):
            raise GenerationError("auth_error", f"Stability API auth failed: HTTP {response.status_code}")
        if response.status_code == 429:
            raise GenerationError("quota_exceeded", "Stability API rate limit reached.")
        if response.status_code >= 400:
            raise GenerationError("api_error", f"HTTP {response.status_code}: {response.text[:300]}")

        generation_id: str | None = None
        async_polls = 0
        final_response = response
        if response.status_code == 202:
            try:
                accepted = response.json()
            except ValueError as e:
                raise GenerationError("api_error", "Stability API returned HTTP 202 without JSON payload.") from e
            generation_id = accepted.get("id") or accepted.get("generation_id")
            if not generation_id:
                raise GenerationError("api_error", f"Stability API HTTP 202 missing generation id: {accepted}")
            final_response, async_polls = self._poll_async_result(
                str(generation_id),
                headers=headers,
                poll_interval=poll_interval,
                poll_timeout=poll_timeout,
                deadline=deadline,
            )

        storage_uri, sha256, ext = save_audio_response(self, audio_id, final_response, default_ext=output_format)
        params_out: dict[str, object] = {
            "provider": "stability_api",
            "endpoint": self.endpoint,
            "payload_mode": self.payload_mode,
            "model": self.model_parameter or self.model_version,
            "duration_seconds": duration,
            "requested_duration_seconds": generation_params.get("duration_seconds", prompt_record.get("duration_target", 30)),
            "output_format": output_format,
            "seed": seed,
        }
        if generation_id is not None:
            params_out["generation_id"] = generation_id
            params_out["async_polls"] = async_polls

        return self.build_metadata(
            prompt_record=prompt_record,
            variant=variant,
            duration=duration,
            storage_uri=storage_uri,
            parameters=params_out,
            seed=seed,
            sha256=sha256,
            file_format=ext,
        )


class StableAudio25StabilityAdapter(StableAudioStabilityAdapter):
    provider_id = "stable_audio_25_stability_api"
    provider_name = "Stable Audio 2.5 Stability API"
    model_version = "stable-audio-2.5"
    max_duration_seconds = 190
    default_endpoint_path = "/v2beta/audio/stable-audio-2/text-to-audio"
    endpoint_env = "ALGOPHONY_STABLE_AUDIO_25_ENDPOINT"
    model_parameter = "stable-audio-2.5"


class StableAudio3StabilityAdapter(StableAudioStabilityAdapter):
    provider_id = "stable_audio_3_stability_api"
    provider_name = "Stable Audio 3.0 Stability API"
    model_version = "stable-audio-3.0"
    max_duration_seconds = 360
    default_endpoint_path = "/v2beta/audio/stable-audio-3.0/text-to-audio"
    default_results_path = "/v2beta/audio/results/{id}"
    endpoint_env = "ALGOPHONY_STABLE_AUDIO_3_ENDPOINT"
    model_parameter = "stable-audio-3.0"
    supports_async_202 = True
