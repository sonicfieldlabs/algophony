"""Open-weights Hugging Face Audio LLM runner with Colab GPU/VRAM auto-configuration."""

from __future__ import annotations

import math
import os
import time
from collections.abc import Sequence
from contextlib import ExitStack
from typing import Any

from algophony_bench.dataset import EvaluationClip
from algophony_bench.registry import (
    ModelSpec,
    recommend_models_for_vram,
    resolve_model_spec,
)
from algophony_bench.runners.base import (
    BaseAudioRunner,
    forced_ab_prompt,
    load_audio_for_runner,
)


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
        return {"device": "mps", "gpu_name": "Apple Silicon MPS", "vram_gb": 24.0, "tier": "MPS", "recommended_quantization": "bf16"}

    return {"device": "cpu", "gpu_name": None, "vram_gb": 0.0, "tier": "CPU", "recommended_quantization": "none"}


class HFAudioLLMRunner(BaseAudioRunner):
    """Transformers Audio LLMs and optional upstream research runtimes, loaded lazily."""

    def __init__(
        self,
        model: str = "qwen2.5-omni-7b",
        *,
        quantization: str = "auto",  # "auto" | "none" | "bf16" | "fp16" | "4bit" | "8bit"
        thinker_only: bool | None = None,
        max_new_tokens: int = 512,
        device_map: str | dict[str, str] = "auto",
        local_model_path: str | None = None,
        local_files_only: bool = False,
        token: str | None = None,
        revision: str | None = None,
        audio_transform: str | None = None,
    ) -> None:
        super().__init__(audio_transform=audio_transform)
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
        self.local_model_path = local_model_path
        self.local_files_only = local_files_only
        self._token = token or os.environ.get("HF_TOKEN")
        self.revision = revision or spec.revision
        self._tokenizer: Any = None
        self._model: Any = None
        self._processor: Any = None
        self._gpu_info = detect_gpu_tier()

    def akouo_apparatus(self) -> dict[str, Any]:
        app = self.spec.akouo_apparatus()
        app.update(
            {
                "quantization": self._resolved_quantization(),
                "revision": self.revision,
                "thinker_only": self.thinker_only,
                "gpu_tier": self._gpu_info.get("tier"),
                "gpu_name": self._gpu_info.get("gpu_name"),
            }
        )
        return app

    def _resolved_quantization(self) -> str:
        if self.quantization != "auto":
            return self.quantization
        if self._gpu_info.get("tier") == "MPS":
            return "bf16"
        vram = float(self._gpu_info.get("vram_gb", 0.0))
        if vram > 0 and vram < (self.spec.vram_gb_bf16 or self.spec.min_vram_gb):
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
            "revision": self.revision,
            "requires_hf_auth": self.spec.requires_hf_auth,
            "thinker_only": self.thinker_only,
            "target_sample_rate_hz": self.spec.sample_rate_hz,
            "loader_kind": self.spec.loader_kind,
            "audio_transform": self.audio_transform,
            "supports_multi_audio": self.supports_multi_audio,
            "supports_logprobs": self.supports_logprobs,
        }
        return cfg

    def _resolved_device_map(self) -> str | dict[str, str]:
        if self.device_map == "auto" and self._gpu_info.get("tier") == "MPS":
            return {"": "mps"}
        return self.device_map

    def _load_research_adapter(self) -> tuple[Any, Any]:
        from algophony_bench.runners.research import load_adapter

        return load_adapter(
            self.spec.loader_kind, self.local_model_path or self.spec.hf_or_api_id,
            token=self._token, revision=self.revision, local_files_only=self.local_files_only,
            device=self._gpu_info.get("device", "cpu"),
        )

    def _load_transformers(self, transformers: Any, load_kwargs: dict[str, Any]) -> tuple[Any, Any]:
        kind = self.spec.loader_kind
        source = self.local_model_path or self.spec.hf_or_api_id
        hub = {
            "token": self._token, "revision": self.revision, "local_files_only": self.local_files_only,
            "trust_remote_code": self.spec.trust_remote_code,
        }
        classes = {
            "voxtral": "VoxtralForConditionalGeneration",
            "midashenglm": "AutoModelForCausalLM",
            "phi4_multimodal": "AutoModelForCausalLM",
            "gemma3n": "AutoModelForImageTextToText",
            "audio_flamingo_3": "AudioFlamingo3ForConditionalGeneration",
            "qwen2_audio": "Qwen2AudioForConditionalGeneration",
            "qwen25_omni": "Qwen2_5OmniThinkerForConditionalGeneration" if self.thinker_only
                           else "Qwen2_5OmniForConditionalGeneration",
            "qwen3_omni": "Qwen3OmniMoeThinkerForConditionalGeneration" if self.thinker_only
                          else "Qwen3OmniMoeForConditionalGeneration",
        }
        name = classes[kind]
        cls = getattr(transformers, name, None)
        if cls is None:
            raise RuntimeError(f"Install a Transformers build with {name} for {self.model_id}.")
        processor = transformers.AutoProcessor.from_pretrained(source, **hub)
        if kind == "midashenglm":
            self._tokenizer = transformers.AutoTokenizer.from_pretrained(source, **hub)
        if kind == "phi4_multimodal":
            # Microsoft's custom speech adapter also works without FlashAttention.
            load_kwargs["_attn_implementation"] = "eager"
            if "dtype" in load_kwargs:
                load_kwargs["torch_dtype"] = load_kwargs.pop("dtype")
        model = cls.from_pretrained(source, **hub, **load_kwargs)
        if hasattr(model, "disable_talker") and self.thinker_only:
            model.disable_talker()
        model.eval()
        return model, processor

    def _ensure_loaded(self) -> tuple[Any, Any]:
        if self._model is not None and self._processor is not None:
            return self._model, self._processor
        if self.spec.loader_kind in ("naturelm", "kimi_audio", "desta"):
            self._model, self._processor = self._load_research_adapter()
            return self._model, self._processor

        try:
            import torch  # type: ignore[import-not-found]
            import transformers  # type: ignore[import-not-found]
        except ImportError as exc:
            raise RuntimeError(
                "HFAudioLLMRunner requires the `[hf]` extra: `pip install \"algophony-bench[hf]\"`"
            ) from exc

        quant = self._resolved_quantization()
        load_kwargs: dict[str, Any] = {"device_map": self._resolved_device_map()}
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
            load_kwargs["dtype"] = torch.bfloat16
        elif quant == "fp16":
            load_kwargs["dtype"] = torch.float16

        self._model, self._processor = self._load_transformers(transformers, load_kwargs)
        return self._model, self._processor

    def _resolve_eos_token_ids(self, model: Any, processor: Any) -> list[int] | None:
        ids: list[int] = []
        tok = getattr(processor, "tokenizer", None)
        if tok is not None:
            if getattr(tok, "eos_token_id", None) is not None:
                ids.append(int(tok.eos_token_id))
            for special in ("<|im_end|>", "<|endoftext|>", "<end_of_turn>"):
                if not hasattr(tok, "convert_tokens_to_ids"):
                    break
                if hasattr(tok, "all_special_tokens") and special not in tok.all_special_tokens:
                    continue
                tid = tok.convert_tokens_to_ids(special)
                if isinstance(tid, int) and tid >= 0 and tid != getattr(tok, "unk_token_id", -1):
                    ids.append(tid)
        gen_cfg = getattr(model, "generation_config", None)
        if gen_cfg is not None and getattr(gen_cfg, "eos_token_id", None) is not None:
            raw_eos = gen_cfg.eos_token_id
            if isinstance(raw_eos, int):
                ids.append(raw_eos)
            elif isinstance(raw_eos, (list, tuple)):
                ids.extend(int(x) for x in raw_eos if isinstance(x, int))
        dedup = list(dict.fromkeys(ids))
        return dedup or None

    def _load_audio_mono(self, clip: EvaluationClip) -> tuple[Any, int]:
        if clip.audio_path is None or not clip.audio_path.exists():
            raise FileNotFoundError(f"Audio clip missing for {clip.item_id}: {clip.audio_path}")
        return load_audio_for_runner(clip.audio_path, self.spec.sample_rate_hz, self.audio_transform)

    @staticmethod
    def _flamingo_pair(processor: Any, paths: list[str], prompt: str) -> dict[str, Any]:
        # AF3's chat template collapses two audio blocks into one <sound>. Batch the
        # encodings, then place both expanded spans into a single decoder sequence.
        batch = processor.apply_chat_template(
            [[{"role": "user", "content": [{"type": "audio", "path": p}]}] for p in paths],
            tokenize=True, add_generation_prompt=True, return_dict=True, return_tensors="pt",
        )
        counts = (batch["input_ids"] == processor.audio_token_id).sum(dim=-1).tolist()
        if len(counts) != 2 or min(counts) < 1:
            raise ValueError("Audio Flamingo did not encode both clips")
        content = "\n".join(
            f"Clip {side} {processor.audio_token * count}" for side, count in zip("AB", counts)
        )
        text = processor.apply_chat_template(
            [{"role": "user", "content": content + "\n" + prompt}],
            tokenize=False, add_generation_prompt=True,
        )
        tokens = processor.tokenizer(text, add_special_tokens=False, return_tensors="pt")
        return {**tokens, "input_features": batch["input_features"],
                "input_features_mask": batch["input_features_mask"]}

    def _prepare_inputs(
        self, processor: Any, clips: Sequence[EvaluationClip], system_prompt: str, user_prompt: str,
    ) -> Any:
        kind = self.spec.loader_kind
        combined = f"{system_prompt}\n\n{user_prompt}".strip()
        if kind in {"voxtral", "midashenglm", "audio_flamingo_3"}:
            with ExitStack() as stack:
                paths = [str(stack.enter_context(self.audio_path(c))) for c in clips]
                if kind == "audio_flamingo_3" and len(paths) == 2:
                    return self._flamingo_pair(processor, paths, combined)
                content = [{"type": "audio", "path": p} for p in paths]
                text = {"type": "text", "text": combined}
                if kind == "midashenglm":
                    content.insert(0, text)
                    options = {"add_special_tokens": True}
                else:
                    content.append(text)
                    options = {"return_tensors": "pt"}
                return processor.apply_chat_template(
                    [{"role": "user", "content": content}], tokenize=True,
                    add_generation_prompt=True, return_dict=True, **options,
                )

        audio = [self._load_audio_mono(c) for c in clips]
        if kind == "phi4_multimodal":
            markers = "".join(f"<|audio_{i + 1}|>" for i in range(len(audio)))
            prompt = f"<|user|>{markers}{combined}<|end|><|assistant|>"
            return processor(text=prompt, audios=audio, return_tensors="pt")

        # Pass arrays directly so that optional qwen_omni_utils cannot bypass the transform.
        waves = [wav for wav, _ in audio]
        messages = []
        if system_prompt and kind != "gemma3n":
            messages.append({"role": "system", "content": [{"type": "text", "text": system_prompt}]})
        content = [{"type": "audio", "audio": wav} for wav in waves]
        content.append({"type": "text", "text": combined if kind == "gemma3n" else user_prompt})
        messages.append({"role": "user", "content": content})
        text = processor.apply_chat_template(messages, add_generation_prompt=True, tokenize=False)
        return processor(
            text=text, audio=waves, sampling_rate=audio[0][1], return_tensors="pt", padding=True,
        )

    @staticmethod
    def _move_inputs(model: Any, inputs: Any) -> dict[str, Any]:
        moved = {}
        for name, value in inputs.items():
            if hasattr(value, "to"):
                if getattr(model, "dtype", None) is not None and value.is_floating_point():
                    value = value.to(device=model.device, dtype=model.dtype)
                else:
                    value = value.to(device=model.device)
            moved[name] = value
        return moved

    def generate_text(
        self, clip: EvaluationClip, *, system_prompt: str, user_prompt: str,
        phase: str, order_flipped: bool = False,
    ) -> str:
        return self.generate_multi_audio([clip], system_prompt=system_prompt, user_prompt=user_prompt, phase=phase)

    def generate_multi_audio(
        self, clips: Sequence[EvaluationClip], *, system_prompt: str, user_prompt: str, phase: str,
    ) -> str:
        if len(clips) != 1 and not self.supports_multi_audio:
            raise NotImplementedError(f"{self.model_id} does not support multi-audio input")
        model, processor = self._ensure_loaded()
        import torch

        if self.spec.loader_kind in {"naturelm", "kimi_audio", "desta"}:
            with self.audio_path(clips[0]) as path, torch.inference_mode():
                return processor(str(path), system_prompt, user_prompt, self.max_new_tokens)
        inputs = self._move_inputs(model, self._prepare_inputs(processor, clips, system_prompt, user_prompt))
        options: dict[str, Any] = {"max_new_tokens": self.max_new_tokens, "do_sample": False}
        eos = self._resolve_eos_token_ids(model, processor)
        if eos:
            options["eos_token_id"] = eos
        if self.spec.thinker_only and not self.thinker_only:
            options = {
                "return_audio": False, "thinker_max_new_tokens": self.max_new_tokens, "thinker_do_sample": False,
            }
        with torch.inference_mode():
            generated = model.generate(**inputs, **options)
        if str(model.device).startswith("mps") and hasattr(torch, "mps"):
            torch.mps.empty_cache()
        if isinstance(generated, tuple):
            generated = generated[0]
        ids = getattr(generated, "sequences", generated)
        if self._tokenizer is not None:
            # MiDashengLM's custom generate returns only the completion.
            return self._tokenizer.batch_decode(ids, skip_special_tokens=True)[0].strip()
        new_ids = ids[:, inputs["input_ids"].shape[-1]:] if "input_ids" in inputs else ids
        return processor.batch_decode(new_ids, skip_special_tokens=True)[0].strip()

    def evaluate_forced_ab_logprob(
        self, clip: EvaluationClip, reversed_labels: bool = False,
    ) -> dict[str, Any]:
        started = time.perf_counter()
        if not self.supports_logprobs:
            return super().evaluate_forced_ab_logprob(clip, reversed_labels)
        model, processor = self._ensure_loaded()
        tokenizer = self._tokenizer if self._tokenizer is not None else processor.tokenizer
        ids = []
        for label in ("A", "B"):
            encoded = tokenizer.encode(label, add_special_tokens=False)
            if (len(encoded) != 1 or encoded[0] == getattr(tokenizer, "unk_token_id", None)
                    or encoded[0] < 0 or encoded[0] in ids):
                raise ValueError(f"{self.model_id} requires distinct single-token A and B labels")
            ids.append(int(encoded[0]))

        import torch

        prompt = forced_ab_prompt(reversed_labels)
        inputs = self._move_inputs(model, self._prepare_inputs(processor, [clip], "", prompt))
        # Full Omni wrappers route generation options to a separate talker. Use the text head.
        decoder = model.thinker if self.spec.thinker_only and not self.thinker_only else model
        with torch.inference_mode():
            output = decoder.generate(
                **inputs, max_new_tokens=1, do_sample=False, return_dict_in_generate=True, output_scores=True,
            )
        if not getattr(output, "scores", None):
            raise RuntimeError(f"{self.model_id} did not return first-token scores")
        scores = output.scores[0][0]
        a, b = (float(scores[idx]) for idx in ids)
        if not math.isfinite(a) or not math.isfinite(b):
            raise ValueError("Expected finite A and B logits")
        synth, real = (a, b) if reversed_labels else (b, a)
        peak = max(synth, real)
        p_synth = math.exp(synth - peak) / (math.exp(synth - peak) + math.exp(real - peak))
        return {
            "item_id": clip.item_id, "model_id": self.model_id, "prompt_variant": "v3_forced_ab_logprob",
            "reversed_labels": reversed_labels, "audio_transform": self.audio_transform,
            "token_id_a": ids[0], "token_id_b": ids[1], "logit_a": a, "logit_b": b,
            "p_token_synthetic": p_synth, "latency_ms": round((time.perf_counter() - started) * 1000, 2),
        }


__all__ = ["HFAudioLLMRunner", "detect_gpu_tier", "recommend_models_for_vram"]
