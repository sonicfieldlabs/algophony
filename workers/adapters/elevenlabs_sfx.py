"""
ElevenLabs Sound Effects adapter.

API: POST https://api.elevenlabs.io/v1/sound-generation
Model: eleven_text_to_sound_v2
Max duration: 30 seconds
"""

from __future__ import annotations

import math
import os
import re
import struct

import requests

from .base import GenerationAdapter, GenerationError


def _wrap_pcm_s16le_as_wav(pcm_bytes: bytes, sample_rate: int = 44100, channels: int = 1) -> bytes:
    """Wrap raw signed 16-bit little-endian PCM bytes in a minimal 44-byte RIFF WAV container."""
    is_wav = pcm_bytes.startswith(b"RIFF") and pcm_bytes[8:12] == b"WAVE"
    if sample_rate <= 0 or channels not in (1, 2) or is_wav:
        raise GenerationError("invalid_audio", "Expected raw mono or stereo signed 16-bit PCM.")
    bits_per_sample = 16
    block_align = channels * (bits_per_sample // 8)
    byte_rate = sample_rate * block_align
    data_size = len(pcm_bytes)
    if not data_size or data_size % block_align:
        raise GenerationError("invalid_audio", "Empty or misaligned signed 16-bit PCM frames.")
    riff_size = 36 + data_size
    header = struct.pack(
        "<4sI4s4sIHHIIHH4sI",
        b"RIFF",
        riff_size,
        b"WAVE",
        b"fmt ",
        16,  # PCM fmt chunk size
        1,  # IEEE/PCM format tag = 1 (PCM)
        channels,
        sample_rate,
        byte_rate,
        block_align,
        bits_per_sample,
        b"data",
        data_size,
    )
    return header + pcm_bytes


def _parse_pcm_sample_rate(output_format: str) -> int:
    match = re.match(r"^pcm_(\d+)$", output_format.strip().lower())
    if match and int(match.group(1)) > 0:
        return int(match.group(1))
    raise GenerationError("config_error", f"Invalid PCM format: {output_format}")


class ElevenLabsSFXAdapter(GenerationAdapter):
    provider_id = "el_sfx"
    provider_name = "ElevenLabs Sound Effects"
    provider_type = "ml_model"
    model_version = "eleven_text_to_sound_v2"
    license_status = "ElevenLabs generated output - review account terms before publication"
    max_duration_seconds = 30

    API_URL = "https://api.elevenlabs.io/v1/sound-generation"
    MAX_DURATION = 30
    MIN_DURATION = 0.5
    MAX_PROMPT_CHARS = 450
    DEFAULT_OUTPUT_FORMAT = "pcm_44100"
    FALLBACK_OUTPUT_FORMAT = "mp3_44100_128"

    def __init__(
        self,
        api_key: str | None = None,
        storage_dir: str = "generations/audio",
        output_format: str | None = None,
        provider_config: dict | None = None,
        allow_mp3_fallback: bool = True,
        **kwargs: object,
    ):
        super().__init__(storage_dir=storage_dir, provider_config=provider_config, **kwargs)
        self.api_key = api_key or os.getenv("ALGOPHONY_ELEVENLABS_API_KEY", "")
        self.model_id = os.getenv("ALGOPHONY_ELEVENLABS_MODEL_ID", self.model_version)
        self.output_format = (
            output_format
            or os.getenv("ALGOPHONY_ELEVENLABS_OUTPUT_FORMAT", "").strip()
            or self.DEFAULT_OUTPUT_FORMAT
        )
        self.model_version = self.model_id
        env_fallback = os.getenv("ALGOPHONY_ELEVENLABS_ALLOW_MP3_FALLBACK", "true").strip().lower()
        self.allow_mp3_fallback = allow_mp3_fallback is True and env_fallback in ("1", "true", "yes", "on")
        if not self.api_key:
            raise GenerationError("config_error", "No ElevenLabs API key provided.")

    def _is_tier_error(self, resp) -> bool:
        if resp.status_code == 403:
            return True
        if resp.status_code in (400, 402, 422):
            body = (getattr(resp, "text", "") or "").lower()
            return any(tok in body for tok in ("tier", "subscription", "output_format", "pcm_", "plan"))
        return False

    def _request_sound(self, payload: dict, headers: dict, output_format: str):
        try:
            return requests.post(
                self.API_URL,
                params={"output_format": output_format},
                json=payload,
                headers=headers,
                timeout=120,
            )
        except requests.RequestException as e:
            raise GenerationError("network_error", str(e))

    def generate(self, prompt_record: dict, generation_params: dict) -> dict:
        """Generate soundscape via ElevenLabs Sound Effects API."""
        prompt_text = prompt_record["prompt_text"]
        if len(prompt_text) > self.MAX_PROMPT_CHARS:
            raise GenerationError(
                "prompt_too_long",
                f"ElevenLabs sound effects prompt is {len(prompt_text)} characters; maximum is {self.MAX_PROMPT_CHARS}.",
            )

        requested_duration = generation_params.get("duration_seconds", prompt_record.get("duration_target", 30))
        try:
            if not math.isfinite(float(requested_duration)):
                raise ValueError
            duration = max(self.MIN_DURATION, self.resolve_duration(prompt_record, generation_params, self.MAX_DURATION))
        except (TypeError, ValueError, OverflowError) as exc:
            raise GenerationError("config_error", "Expected finite audio duration.") from exc
        loop = generation_params.get("loop", prompt_record.get("loop_required", False))
        variant = generation_params.get("variant", "A")
        prompt_influence = generation_params.get("prompt_influence", 0.5)
        requested_format = str(generation_params.get("output_format") or self.output_format).strip().lower()
        allow_fallback = self.allow_mp3_fallback and generation_params.get("allow_mp3_fallback", True) is True
        pcm_sr = _parse_pcm_sample_rate(requested_format) if requested_format.startswith("pcm_") else None

        payload = {
            "text": prompt_text,
            "model_id": self.model_id,
            "duration_seconds": duration,
            "prompt_influence": prompt_influence,
        }
        if loop:
            payload["loop"] = True

        headers = {
            "xi-api-key": self.api_key,
            "Content-Type": "application/json",
        }

        effective_format = requested_format
        fallback_applied = False
        resp = self._request_sound(payload, headers, effective_format)

        if (
            resp.status_code != 200
            and allow_fallback
            and requested_format.startswith("pcm_")
            and self._is_tier_error(resp)
        ):
            effective_format = self.FALLBACK_OUTPUT_FORMAT
            fallback_applied = True
            resp = self._request_sound(payload, headers, effective_format)

        if resp.status_code == 429:
            raise GenerationError("quota_exceeded", "ElevenLabs rate limit reached.")
        if resp.status_code == 401:
            raise GenerationError("auth_error", "Invalid ElevenLabs API key.")
        if resp.status_code != 200:
            raise GenerationError("api_error", f"HTTP {resp.status_code}: {resp.text[:200]}")

        audio_id = self.build_audio_id(prompt_record["prompt_id"], variant)
        raw_bytes = resp.content
        pcm_channels: int | None = None
        if pcm_sr is not None and not fallback_applied:
            frames = round(duration * pcm_sr)
            mime = resp.headers.get("Content-Type", "").split(";", 1)[0].strip().lower()
            if mime in ("audio/mpeg", "audio/mp3", "audio/wav", "audio/x-wav", "application/json"):
                raise GenerationError("invalid_audio", f"Expected raw PCM16, received {mime}.")
            if frames <= 0 or len(raw_bytes) not in (frames * 2, frames * 4):
                raise GenerationError(
                    "invalid_audio",
                    f"Expected {frames} mono or stereo PCM16 frames at {pcm_sr} Hz, got {len(raw_bytes)} bytes.",
                )
            pcm_channels = len(raw_bytes) // (frames * 2)
            audio_bytes = _wrap_pcm_s16le_as_wav(raw_bytes, sample_rate=pcm_sr, channels=pcm_channels)
            ext = "wav"
        else:
            audio_bytes = raw_bytes
            ext = "mp3" if effective_format.startswith("mp3") else "wav"

        _, sha256 = self.write_bytes(audio_id, ext, audio_bytes)

        params_meta = {
            "model_id": self.model_id,
            "requested_duration_seconds": requested_duration,
            "duration_seconds": duration,
            "loop": loop,
            "prompt_influence": prompt_influence,
            "output_format": effective_format,
            "requested_output_format": requested_format,
            "output_format_fallback": fallback_applied,
        }
        if pcm_channels is not None:
            params_meta["channels"] = pcm_channels
        char_cost = getattr(resp, "headers", {}).get("character-cost")
        if char_cost is not None:
            params_meta["character_cost"] = char_cost

        return self.build_metadata(
            prompt_record=prompt_record,
            variant=variant,
            duration=duration,
            storage_uri=self.relative_storage_uri(audio_id, ext),
            parameters=params_meta,
            sha256=sha256,
            file_format=ext,
        )
