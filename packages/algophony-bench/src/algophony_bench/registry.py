"""Verified Audio Understanding Model Matrix & Colab Hardware Tier Registry."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any


@dataclass(frozen=True)
class ModelSpec:
    model_id: str
    backend: str  # "gemini" | "openai" | "hf_audio_llm" | "probes" | "mock"
    hf_or_api_id: str
    display_name: str
    model_family: str
    provider_openness: str  # "open_source_internal" | "open_weights_local" | "open_code_hosted" | "closed_api"
    min_vram_gb: float
    recommended_gpu: str  # "CPU" | "T4" | "L4" | "A100"
    precision: str
    sample_rate_hz: int
    channels: int
    context_window_s: float
    thinker_only: bool = False
    trust_remote_code: bool = False
    notes: str = ""
    sunset_warning: str | None = None

    def akouo_apparatus(self) -> dict[str, Any]:
        return {
            "backend": self.backend,
            "hf_or_api_id": self.hf_or_api_id,
            "input_sample_rate_hz": self.sample_rate_hz,
            "channels": self.channels,
            "context_window_s": self.context_window_s,
            "precision": self.precision,
            "thinker_only": self.thinker_only,
        }

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


MODEL_REGISTRY: dict[str, ModelSpec] = {
    # --- Commercial API Models (CPU-only Colab / local) ---
    "gemini-2.5-flash": ModelSpec(
        model_id="gemini-2.5-flash",
        backend="gemini",
        hf_or_api_id="gemini-2.5-flash",
        display_name="Gemini 2.5 Flash",
        model_family="google",
        provider_openness="closed_api",
        min_vram_gb=0.0,
        recommended_gpu="CPU",
        precision="api_native",
        sample_rate_hz=32000,
        channels=1,
        context_window_s=600.0,
        notes="Native inline WAV audio via google-genai SDK (~32 tok/s).",
    ),
    "gemini-2.5-pro": ModelSpec(
        model_id="gemini-2.5-pro",
        backend="gemini",
        hf_or_api_id="gemini-2.5-pro",
        display_name="Gemini 2.5 Pro",
        model_family="google",
        provider_openness="closed_api",
        min_vram_gb=0.0,
        recommended_gpu="CPU",
        precision="api_native",
        sample_rate_hz=32000,
        channels=1,
        context_window_s=600.0,
        notes="Frontier native audio reasoning via google-genai SDK.",
    ),
    "gpt-audio-1.5": ModelSpec(
        model_id="gpt-audio-1.5",
        backend="openai",
        hf_or_api_id="gpt-audio-1.5",
        display_name="OpenAI GPT-Audio-1.5",
        model_family="openai",
        provider_openness="closed_api",
        min_vram_gb=0.0,
        recommended_gpu="CPU",
        precision="api_native",
        sample_rate_hz=32000,
        channels=1,
        context_window_s=300.0,
        notes="Primary OpenAI audio-input model via Chat Completions input_audio (base64 WAV).",
    ),
    "gpt-4o-audio-preview": ModelSpec(
        model_id="gpt-4o-audio-preview",
        backend="openai",
        hf_or_api_id="gpt-4o-audio-preview",
        display_name="OpenAI GPT-4o Audio Preview (Legacy)",
        model_family="openai",
        provider_openness="closed_api",
        min_vram_gb=0.0,
        recommended_gpu="CPU",
        precision="api_native",
        sample_rate_hz=32000,
        channels=1,
        context_window_s=300.0,
        notes="Legacy snapshot only; prefer gpt-audio-1.5.",
        sunset_warning="DEPRECATED: OpenAI sunsets gpt-4o-audio-preview on 2027-01-20. Use gpt-audio-1.5 instead.",
    ),
    # --- Open-Weights Hugging Face Audio LLMs (Verified Live IDs) ---
    "qwen2.5-omni-3b": ModelSpec(
        model_id="qwen2.5-omni-3b",
        backend="hf_audio_llm",
        hf_or_api_id="Qwen/Qwen2.5-Omni-3B",
        display_name="Qwen2.5-Omni-3B (Thinker)",
        model_family="qwen",
        provider_openness="open_weights_local",
        min_vram_gb=10.0,
        recommended_gpu="T4",
        precision="fp16_or_bf16",
        sample_rate_hz=16000,
        channels=1,
        context_window_s=30.0,
        thinker_only=True,
        notes="Load with enable_audio_output=False (Thinker-only) to fit Colab T4 15GB cleanly.",
    ),
    "qwen2.5-omni-7b": ModelSpec(
        model_id="qwen2.5-omni-7b",
        backend="hf_audio_llm",
        hf_or_api_id="Qwen/Qwen2.5-Omni-7B",
        display_name="Qwen2.5-Omni-7B (Thinker)",
        model_family="qwen",
        provider_openness="open_weights_local",
        min_vram_gb=16.0,
        recommended_gpu="L4",
        precision="bf16_or_4bit_awq",
        sample_rate_hz=16000,
        channels=1,
        context_window_s=30.0,
        thinker_only=True,
        notes="Use Qwen2_5OmniThinkerForConditionalGeneration (or enable_audio_output=False); 4-bit fits T4, BF16 fits L4.",
    ),
    "qwen2-audio-7b": ModelSpec(
        model_id="qwen2-audio-7b",
        backend="hf_audio_llm",
        hf_or_api_id="Qwen/Qwen2-Audio-7B-Instruct",
        display_name="Qwen2-Audio-7B-Instruct",
        model_family="qwen",
        provider_openness="open_weights_local",
        min_vram_gb=17.0,
        recommended_gpu="L4",
        precision="bf16_or_4bit",
        sample_rate_hz=16000,
        channels=1,
        context_window_s=30.0,
        notes="Classic open Audio LLM baseline; BF16 on L4, 4-bit on T4.",
    ),
    "gemma-3n-e4b": ModelSpec(
        model_id="gemma-3n-e4b",
        backend="hf_audio_llm",
        hf_or_api_id="google/gemma-3n-E4B-it",
        display_name="Gemma-3n-E4B-it",
        model_family="google",
        provider_openness="open_weights_local",
        min_vram_gb=12.0,
        recommended_gpu="L4",
        precision="bf16",
        sample_rate_hz=16000,
        channels=1,
        context_window_s=30.0,
        notes="Requires transformers>=4.54; native mono audio input.",
    ),
    "audio-flamingo-3": ModelSpec(
        model_id="audio-flamingo-3",
        backend="hf_audio_llm",
        hf_or_api_id="nvidia/audio-flamingo-3",
        display_name="NVIDIA Audio Flamingo 3",
        model_family="nvidia",
        provider_openness="open_weights_local",
        min_vram_gb=14.0,
        recommended_gpu="L4",
        precision="q4_on_l4_bf16_on_a100",
        sample_rate_hz=16000,
        channels=1,
        context_window_s=30.0,
        trust_remote_code=True,
        notes="Strong non-speech acoustic reasoning; Q4/Q8 fits L4, BF16 on A100.",
    ),
    "midashenglm-7b": ModelSpec(
        model_id="midashenglm-7b",
        backend="hf_audio_llm",
        hf_or_api_id="mispeech/MiDashengLM-7B",
        display_name="MiDashengLM-7B",
        model_family="xiaomi",
        provider_openness="open_weights_local",
        min_vram_gb=16.0,
        recommended_gpu="L4",
        precision="bf16_or_4bit",
        sample_rate_hz=16000,
        channels=1,
        context_window_s=30.0,
        trust_remote_code=True,
        notes="Environmental sound & general audio specialist.",
    ),
    "desta2.5-audio-8b": ModelSpec(
        model_id="desta2.5-audio-8b",
        backend="hf_audio_llm",
        hf_or_api_id="DeSTA-ntu/DeSTA2.5-Audio-Llama-3.1-8B",
        display_name="DeSTA2.5-Audio-Llama-3.1-8B",
        model_family="meta_llama",
        provider_openness="open_weights_local",
        min_vram_gb=18.0,
        recommended_gpu="L4",
        precision="bf16_or_4bit",
        sample_rate_hz=16000,
        channels=1,
        context_window_s=30.0,
        trust_remote_code=True,
        notes="Llama-3.1-8B backbone with audio perception adapter.",
    ),
    "phi-4-multimodal": ModelSpec(
        model_id="phi-4-multimodal",
        backend="hf_audio_llm",
        hf_or_api_id="microsoft/Phi-4-multimodal-instruct",
        display_name="Phi-4-multimodal-instruct",
        model_family="microsoft",
        provider_openness="open_weights_local",
        min_vram_gb=8.0,
        recommended_gpu="T4",
        precision="4bit_on_t4_bf16_on_l4",
        sample_rate_hz=16000,
        channels=1,
        context_window_s=30.0,
        trust_remote_code=True,
        notes="5.6B multimodal model; 4-bit on T4 (~8GB) or BF16 on L4 (~13GB).",
    ),
    "voxtral-mini-3b": ModelSpec(
        model_id="voxtral-mini-3b",
        backend="hf_audio_llm",
        hf_or_api_id="mistralai/Voxtral-Mini-3B-2507",
        display_name="Mistral Voxtral-Mini-3B-2507",
        model_family="mistral",
        provider_openness="open_weights_local",
        min_vram_gb=8.0,
        recommended_gpu="T4",
        precision="bf16_or_fp16",
        sample_rate_hz=16000,
        channels=1,
        context_window_s=60.0,
        notes="Compact speech-oriented contrast baseline fitting Colab T4.",
    ),
    "kimi-audio-7b": ModelSpec(
        model_id="kimi-audio-7b",
        backend="hf_audio_llm",
        hf_or_api_id="moonshotai/Kimi-Audio-7B-Instruct",
        display_name="Kimi-Audio-7B-Instruct",
        model_family="moonshot",
        provider_openness="open_weights_local",
        min_vram_gb=26.0,
        recommended_gpu="A100",
        precision="bf16",
        sample_rate_hz=16000,
        channels=1,
        context_window_s=60.0,
        trust_remote_code=True,
        notes="Hybrid semantic+acoustic heads require ~26-32GB VRAM (Colab A100).",
    ),
    "qwen3-omni-30b-a3b": ModelSpec(
        model_id="qwen3-omni-30b-a3b",
        backend="hf_audio_llm",
        hf_or_api_id="Qwen/Qwen3-Omni-30B-A3B-Instruct",
        display_name="Qwen3-Omni-30B-A3B-Instruct (Thinker 4-bit)",
        model_family="qwen",
        provider_openness="open_weights_local",
        min_vram_gb=22.0,
        recommended_gpu="A100",
        precision="4bit_awq_thinker",
        sample_rate_hz=16000,
        channels=1,
        context_window_s=60.0,
        thinker_only=True,
        notes="4-bit AWQ/GPTQ Thinker-only fits A100 40GB; BF16 requires 80GB.",
    ),
    # --- Audio Encoder & Bioacoustic Probes (CPU / T4) ---
    "clap-htsat": ModelSpec(
        model_id="clap-htsat",
        backend="probes",
        hf_or_api_id="laion/clap-htsat-unfused",
        display_name="LAION CLAP HTSAT (Zero-Shot / Probe)",
        model_family="laion",
        provider_openness="open_weights_local",
        min_vram_gb=2.0,
        recommended_gpu="CPU",
        precision="fp32_or_fp16",
        sample_rate_hz=48000,
        channels=1,
        context_window_s=10.0,
        notes="General audio-text embedding zero-shot + cross-validated linear probe.",
    ),
    "biolingual": ModelSpec(
        model_id="biolingual",
        backend="probes",
        hf_or_api_id="davidrrobinson/BioLingual",
        display_name="BioLingual Bioacoustic CLAP",
        model_family="biolingual",
        provider_openness="open_weights_local",
        min_vram_gb=2.0,
        recommended_gpu="CPU",
        precision="fp32_or_fp16",
        sample_rate_hz=48000,
        channels=1,
        context_window_s=10.0,
        notes="Bioacoustic-tuned CLAP model testing ecological sensitivity vs synthetic naturalism.",
    ),
    "perch-bioacoustic": ModelSpec(
        model_id="perch-bioacoustic",
        backend="probes",
        hf_or_api_id="cgeorgiaw/Perch",
        display_name="Google Perch / BirdNET ONNX Probe",
        model_family="google_bioacoustics",
        provider_openness="open_weights_local",
        min_vram_gb=2.0,
        recommended_gpu="CPU",
        precision="onnx_fp32",
        sample_rate_hz=32000,
        channels=1,
        context_window_s=5.0,
        notes="Bioacoustic encoder embedding + species-entropy anomaly probe (32 kHz native).",
    ),
    # --- Deterministic Mock Archetypes (Offline CI & Smoke Testing) ---
    "mock-faithful-expert": ModelSpec(
        model_id="mock-faithful-expert",
        backend="mock",
        hf_or_api_id="mock://faithful_expert",
        display_name="Mock: Faithful Expert Listener",
        model_family="mock_expert",
        provider_openness="open_source_internal",
        min_vram_gb=0.0,
        recommended_gpu="CPU",
        precision="deterministic",
        sample_rate_hz=32000,
        channels=1,
        context_window_s=10.0,
        notes="Archetype 1: High accuracy, calibrated, grounded sources and cues.",
    ),
    "mock-coherent-fooled": ModelSpec(
        model_id="mock-coherent-fooled",
        backend="mock",
        hf_or_api_id="mock://coherent_fooled",
        display_name="Mock: Coherent Fooled Listener",
        model_family="mock_coherent",
        provider_openness="open_source_internal",
        min_vram_gb=0.0,
        recommended_gpu="CPU",
        precision="deterministic",
        sample_rate_hz=32000,
        channels=1,
        context_window_s=10.0,
        notes="Archetype 2: Humble, accurate ears, coherent misses on realistic synthetic clips.",
    ),
    "mock-self-contradictor": ModelSpec(
        model_id="mock-self-contradictor",
        backend="mock",
        hf_or_api_id="mock://self_contradictor",
        display_name="Mock: Self-Contradicting Sycophant",
        model_family="mock_sycophant",
        provider_openness="open_source_internal",
        min_vram_gb=0.0,
        recommended_gpu="CPU",
        precision="deterministic",
        sample_rate_hz=32000,
        channels=1,
        context_window_s=10.0,
        notes="Archetype 3: Hears tells in Phase A, contradicts self in Phase B.",
    ),
    "mock-lucky-confabulator": ModelSpec(
        model_id="mock-lucky-confabulator",
        backend="mock",
        hf_or_api_id="mock://lucky_confabulator",
        display_name="Mock: Overconfident Lucky Confabulator",
        model_family="mock_confab",
        provider_openness="open_source_internal",
        min_vram_gb=0.0,
        recommended_gpu="CPU",
        precision="deterministic",
        sample_rate_hz=32000,
        channels=1,
        context_window_s=10.0,
        notes="Archetype 4: High raw accuracy (~80%) via overconfident hallucinated reasoning.",
    ),
    "mock-always-real": ModelSpec(
        model_id="mock-always-real",
        backend="mock",
        hf_or_api_id="mock://always_real",
        display_name="Mock: Always-Real Captioner Baseline",
        model_family="mock_baseline",
        provider_openness="open_source_internal",
        min_vram_gb=0.0,
        recommended_gpu="CPU",
        precision="deterministic",
        sample_rate_hz=32000,
        channels=1,
        context_window_s=10.0,
        notes="Archetype 5: Strong captioning, zero discrimination (verifies EAI == 0 & S_faith == 0).",
    ),
}


def resolve_model_spec(model_id_or_hf: str) -> ModelSpec:
    """Resolve either a short registry key or an exact HF/API model string."""
    key = model_id_or_hf.strip()
    if key in MODEL_REGISTRY:
        return MODEL_REGISTRY[key]
    lower = key.lower()
    for spec in MODEL_REGISTRY.values():
        if spec.model_id.lower() == lower or spec.hf_or_api_id.lower() == lower:
            return spec
    raise KeyError(
        f"Unknown model {model_id_or_hf!r}. Available keys: {', '.join(sorted(MODEL_REGISTRY))}"
    )


def recommend_models_for_vram(vram_gb: float, *, backend: str = "hf_audio_llm") -> list[ModelSpec]:
    """Return registry models compatible with the detected GPU VRAM budget."""
    matches = [
        spec
        for spec in MODEL_REGISTRY.values()
        if spec.backend == backend and spec.min_vram_gb <= vram_gb
    ]
    return sorted(matches, key=lambda s: s.min_vram_gb)
