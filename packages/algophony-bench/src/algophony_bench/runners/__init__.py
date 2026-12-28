"""Evaluation runners and model backends for The Algophony Test."""

from algophony_bench.runners.base import BaseAudioRunner, run_evaluation
from algophony_bench.runners.gemini import GeminiAudioRunner
from algophony_bench.runners.hf_audio_llm import HFAudioLLMRunner, detect_gpu_tier
from algophony_bench.runners.mlx_audio_llm import MLXAudioLLMRunner
from algophony_bench.runners.mock import MockAudioRunner
from algophony_bench.runners.openai_audio import OpenAIAudioRunner
from algophony_bench.runners.probes import AudioProbeRunner


def create_runner(
    backend: str,
    model: str | None = None,
    **kwargs,
) -> BaseAudioRunner:
    """Factory creating the requested runner backend."""
    b = backend.strip().lower()
    if b == "mock":
        return MockAudioRunner(archetype=model or "faithful_expert", **kwargs)
    if b == "gemini":
        return GeminiAudioRunner(model=model or "gemini-3.8-flash", **kwargs)
    if b == "openai":
        return OpenAIAudioRunner(model=model or "gpt-audio-1.5", **kwargs)
    if b in {"hf", "hf_audio_llm", "open"}:
        return HFAudioLLMRunner(model=model or "qwen2.5-omni-7b", **kwargs)
    if b in {"mlx", "mlx_audio_llm"}:
        return MLXAudioLLMRunner(model=model or "gemma-4-e4b-mlx", **kwargs)
    if b in {"probes", "probe"}:
        return AudioProbeRunner(model=model or "clap-htsat", **kwargs)
    raise ValueError(
        f"Unknown backend {backend!r}. Expected one of: mock, gemini, openai, hf_audio_llm, mlx_audio_llm, probes."
    )


__all__ = [
    "BaseAudioRunner",
    "run_evaluation",
    "create_runner",
    "MockAudioRunner",
    "GeminiAudioRunner",
    "OpenAIAudioRunner",
    "HFAudioLLMRunner",
    "MLXAudioLLMRunner",
    "AudioProbeRunner",
    "detect_gpu_tier",
]
