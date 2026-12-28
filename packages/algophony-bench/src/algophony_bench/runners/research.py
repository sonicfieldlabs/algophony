"""Adapters for audio LLMs whose upstream inference APIs are not Transformers processors."""

from __future__ import annotations

import re
from collections.abc import Callable
from pathlib import Path
from typing import Any


def load_adapter(
    kind: str, source: str, *, token: str | None, revision: str | None,
    local_files_only: bool, device: str,
) -> tuple[Any, Callable[[str, str, str, int], str]]:
    hub = {"token": token, "revision": revision, "local_files_only": local_files_only}
    if kind == "naturelm":
        try:
            from NatureLM.infer import Pipeline
            from NatureLM.models import NatureLM
        except ImportError as exc:
            raise RuntimeError(
                "Install the NatureLM runtime from https://github.com/earthspecies/NatureLM-audio "
                "and its inference dependencies in a separate environment."
            ) from exc
        model = NatureLM.from_pretrained(source, **hub).eval().to(device)
        pipeline = Pipeline(model=model)

        def naturelm(path: str, system: str, prompt: str, limit: int) -> str:
            outputs = pipeline(
                [path], [f"{system}\n\n{prompt}"], window_length_seconds=10.0, hop_length_seconds=10.0,
            )
            return re.sub(r"^#[\d.]+s - [\d.]+s#:\s*", "", outputs[0]).strip()

        return model, naturelm

    if kind == "kimi_audio":
        try:
            from kimia_infer.api.kimia import KimiAudio
        except ImportError as exc:
            raise RuntimeError(
                "Install Kimi-Audio and its submodules from https://github.com/MoonshotAI/Kimi-Audio "
                "in a separate environment with transformers<5."
            ) from exc
        if not Path(source).is_dir():
            from huggingface_hub import snapshot_download

            source = snapshot_download(repo_id=source, **hub)
        model = KimiAudio(model_path=source, load_detokenizer=False)

        def kimi(path: str, system: str, prompt: str, limit: int) -> str:
            messages = [
                {"role": "user", "message_type": "text", "content": f"{system}\n\n{prompt}"},
                {"role": "user", "message_type": "audio", "content": path},
            ]
            _, text = model.generate(messages, text_temperature=0.0, output_type="text", max_new_tokens=limit)
            return text.strip()

        return model, kimi

    if kind == "desta":
        try:
            from desta import DeSTA25AudioModel
        except ImportError as exc:
            raise RuntimeError(
                "Install DeSTA from https://github.com/kehanlu/DeSTA2.5-Audio (pip install -e .)."
            ) from exc
        model = DeSTA25AudioModel.from_pretrained(source, **hub).eval().to(device)

        def desta(path: str, system: str, prompt: str, limit: int) -> str:
            messages = [
                {"role": "system", "content": system},
                {"role": "user", "content": f"<|AUDIO|>\n{prompt}", "audios": [{"audio": path, "text": None}]},
            ]
            output = model.generate(messages=messages, do_sample=False, max_new_tokens=limit)
            return output.text.strip()

        return model, desta
    raise ValueError(f"Unknown research adapter {kind!r}")
