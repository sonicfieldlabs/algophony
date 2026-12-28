"""Offline Hub release fixtures preserve the original manifest and audio bytes."""

import hashlib
import json
from types import SimpleNamespace

import huggingface_hub
import pytest
from algophony_bench.contracts import load_reference_key
from algophony_bench.dataset import download_from_hf, load_evaluation_split
from conftest import write_minimal_wav


@pytest.mark.parametrize(
    "relative",
    ["../outside.wav", "/absolute.wav", "audio/../clip.wav", "C:\\absolute.wav", "..\\bad.wav", None],
)
def test_unsafe_audio_path_rejected(tmp_path, relative):
    manifest = tmp_path / "manifest.jsonl"
    manifest.write_text(json.dumps({"item_id": "sample", "audio_relpath": relative}))
    with pytest.raises(ValueError):
        load_evaluation_split(manifest)


def test_missing_duplicate_symlink_and_split_escape(tmp_path):
    split = tmp_path / "dev"
    split.mkdir()
    manifest = split / "manifest.json"
    row = {"item_id": "sample", "audio_path": "a.wav"}
    manifest.write_text(json.dumps([row, row]))
    with pytest.raises(FileNotFoundError):
        load_evaluation_split(manifest)
    write_minimal_wav(tmp_path / "out.wav")
    (split / "a.wav").symlink_to(tmp_path / "out.wav")
    with pytest.raises(ValueError, match="escapes"):
        load_evaluation_split(manifest)
    (split / "a.wav").unlink()
    write_minimal_wav(split / "a.wav")
    with pytest.raises(ValueError, match="Duplicate"):
        load_evaluation_split(manifest)
    with pytest.raises(ValueError):
        load_evaluation_split(split, split="../dev")


@pytest.mark.parametrize("split", ["dev", "eval_public", "diagnostic"])
def test_hub_snapshot_verified_and_pinned(tmp_path, monkeypatch, split):
    sha = "c" * 40
    root = tmp_path / sha
    wav = root / split / "audio/clip.wav"
    write_minimal_wav(wav)
    expected_audio = wav.read_bytes()
    manifest = root / split / "manifest.jsonl"
    row = {"item_id": "clip_id", "audio_relpath": "audio/clip.wav", "split": split}
    if split == "dev":
        row.update(source_class="real", reference_scene_card={"scene_summary": "Forest"})
    content = json.dumps(row) + "\n"
    manifest.write_text(content)
    index = root / "SHA256SUMS"
    entries = [
        f"{hashlib.sha256(path.read_bytes()).hexdigest()}  {path.relative_to(root)}\n"
        for path in (manifest, wav)
    ]
    index.write_text("".join(entries) + "0" * 64 + "  parquet/other.parquet\n")
    calls = []

    def snapshot(**kwargs):
        calls.append(kwargs)
        return root

    def resolve(self, repo, revision, token):
        assert repo == "sonicfield/algophony-bench"
        assert revision == "pilot" and token == "from-env"
        return SimpleNamespace(sha=sha)

    monkeypatch.setattr(huggingface_hub.HfApi, "dataset_info", resolve)
    monkeypatch.setattr(huggingface_hub, "snapshot_download", snapshot)
    monkeypatch.setenv("HF_TOKEN", "from-env")
    path = download_from_hf(split=split, out_dir=tmp_path, revision="pilot")
    assert path == manifest and path.read_text() == content
    assert calls[0]["token"] == "from-env" and calls[0]["revision"] == sha
    assert calls[0]["repo_id"] == "sonicfield/algophony-bench"
    assert calls[0]["repo_type"] == "dataset" and calls[0]["local_dir"] == root
    assert calls[0]["allow_patterns"] == ["SHA256SUMS", f"{split}/manifest.jsonl", f"{split}/audio/*.wav"]
    clips, meta = load_evaluation_split(path)
    assert meta["manifest_sha256"] == hashlib.sha256(content.encode()).hexdigest()
    assert clips[0].audio_path.read_bytes() == expected_audio
    if split == "dev":
        assert clips[0].metadata["source_class"] == "real"
        assert load_reference_key(path)[0].reference_scene_card.scene_summary == "Forest"
    index.write_text(entries[0])
    with pytest.raises(ValueError, match="SHA256SUMS"):
        download_from_hf(split=split, out_dir=tmp_path, revision=sha, token="explicit")
    assert calls[-1]["token"] == "explicit"
    index.write_text("".join(entries))
    wav.write_bytes(b"tampered")
    with pytest.raises(ValueError, match="mismatch"):
        download_from_hf(split=split, out_dir=tmp_path, revision=sha)
    with pytest.raises(ValueError, match="public split"):
        download_from_hf(split="test_hidden")
