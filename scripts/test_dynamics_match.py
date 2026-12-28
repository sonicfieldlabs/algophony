"""Paired dynamics controls, blind release boundaries and Phase 5 score contracts."""

from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path

import numpy as np
import pytest
from jsonschema import Draft202012Validator

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from workers.analysis import (  # noqa: E402
    apply_symmetric_mastering_chain,
    audit_gate0,
    build_hard_ablation_release,
    compute_common_support_mask,
    parse_riff_chunks,
)
from workers.analysis.dynamics_match import SUPPORT_FEATURES, _pink_noise  # noqa: E402
from workers.analysis.sanitize import (  # noqa: E402
    measure_integrated_lufs,
    measure_true_peak_dbtp,
    write_minimal_pcm16_wav,
)
from workers.analysis.shortcut_audit import (  # noqa: E402
    _evaluate_probe_cv,
    extract_engineering_features_from_array,
)
from workers.curation.blind_packager import PUBLIC_BLIND_KEYS  # noqa: E402

SR = 32000
GENERATORS = ("el_sfx", "stable_audio_3_medium", "stable_audio_3_small_sfx")


def _row(pair, value, **meta):
    return {"matched_pair_id": pair, **dict.fromkeys(SUPPORT_FEATURES, value), **meta}


def test_support_dev_fit_is_symmetric_and_eval_mask_requires_both_twins():
    dev = [
        _row("d0", 0, source_class="real"),
        _row("d0", 2, source_class="synthetic"),
        _row("d1", 6, source_class="real"),
        _row("d1", 8, source_class="synthetic"),
    ]
    evaluation = [
        _row("e0", 2, reference_scene_card={"habitat": "forest"}),
        _row("e1", 5, habitat="shore"),
        _row("e0", 6, generator_id="el_sfx"),
        _row("e1", 5, noise_floor_p05_dbfs=7, generator_id="stable_audio_3_medium"),
    ]
    result = compute_common_support_mask(dev, evaluation)
    assert result["bounds"] == {k: [2, 6] for k in SUPPORT_FEATURES}
    assert result["pair_mask"] == {"e0": True, "e1": False}
    assert result["retained_pairs"] == 1 and result["total_pairs"] == 2
    assert (
        result["by_generator"]["el_sfx"]
        == result["by_habitat"]["forest"]
        == {
            "retained_pairs": 1,
            "total_pairs": 1,
        }
    )
    assert (
        result["by_generator"]["stable_audio_3_medium"]
        == result["by_habitat"]["shore"]
        == {
            "retained_pairs": 0,
            "total_pairs": 1,
        }
    )
    for row in dev:
        row["source_class"] = "real" if row["source_class"] == "synthetic" else "synthetic"
    assert compute_common_support_mask(dev, reversed(evaluation)) == result
    evaluation[-1]["noise_floor_p05_dbfs"] = 1e6
    assert compute_common_support_mask(dev, evaluation) == result
    assert compute_common_support_mask(dev, evaluation, trim=0.1)["retained_pairs"] == 0
    with pytest.raises(ValueError, match="two items"):
        compute_common_support_mask(dev, evaluation[:-1])
    with pytest.raises(ValueError, match="non-finite"):
        compute_common_support_mask(dev, [evaluation[0], _row("e0", np.nan)])
    with pytest.raises(ValueError, match="dev only"):
        compute_common_support_mask([{**r, "split": "eval_public"} for r in dev], evaluation)


def _twins(i):
    # Same carrier and level, only a few transient peaks differ.
    rng = np.random.default_rng(i)
    carrier = rng.normal(size=SR)
    carrier /= np.sqrt(np.mean(carrier**2))
    field = carrier.copy()
    field[SR // 2] = rng.uniform(6.5, 8.5)
    synth = np.clip(carrier, -3.9, 3.9)
    return field * 0.05, synth * 0.05


@pytest.mark.parametrize("pink_noise", [False, True])
def test_pair_mastering_pcm_loudness_crest_and_forensics(tmp_path, pink_noise):
    clips = _twins(7)
    rendered, items = [], []
    for i, x in enumerate(clips):
        path = tmp_path / f"clip_00{i}.wav"
        original = x.copy()
        y = apply_symmetric_mastering_chain(x, SR, 93, output_path=path, pink_noise=pink_noise)
        np.testing.assert_array_equal(x, original)
        assert y.shape == x.shape
        assert abs(measure_integrated_lufs(y[:, None], SR) + 23) < 0.05
        assert measure_true_peak_dbtp(y) <= -1.5
        header = parse_riff_chunks(path)
        assert header["valid"] and header["header_size"] == 44
        assert header["chunk_names"] == ["fmt ", "data"]
        assert header["file_size"] == 44 + SR * 2
        first = path.read_bytes()
        apply_symmetric_mastering_chain(x[:, None], SR, 93, output_path=path, pink_noise=pink_noise)
        assert path.read_bytes() == first
        items.append({"audio_path": path, "label": i})
        rendered.append(y)

    def gap(pair):
        a, b = [extract_engineering_features_from_array(x, SR)["crest_factor_db"] for x in pair]
        return abs(a - b)

    assert gap(clips) > 4
    assert gap(rendered) < 0.25
    assert audit_gate0(items, expected_samples=SR)["passed"]


def test_pink_noise_and_shared_seed():
    bed = _pink_noise(SR, 17)
    assert np.sqrt(np.mean(bed**2)) == pytest.approx(1)
    power = abs(np.fft.rfft(bed)) ** 2
    # Pink noise has equal mean energy per octave.
    assert 0.8 < power[500:1000].sum() / power[1000:2000].sum() < 1.2
    x, _ = _twins(20)
    stereo = np.column_stack((x, x))
    clean = apply_symmetric_mastering_chain(stereo, SR, 17)
    noisy = apply_symmetric_mastering_chain(stereo, SR, 17, pink_noise=True)
    np.testing.assert_array_equal(noisy[:, 0], noisy[:, 1])
    assert 20 * np.log10(np.sqrt(np.mean((clean - noisy) ** 2))) == pytest.approx(-54, abs=0.1)
    assert not np.array_equal(clean, apply_symmetric_mastering_chain(stereo, SR, 18))
    with pytest.raises(ValueError):
        apply_symmetric_mastering_chain(np.zeros(SR), SR, 17, pink_noise=True)


def test_gate1a_grouped_crest_only_probe_loses_separation():
    native, hard, labels, groups = [], [], [], []
    for pair in range(16):
        for label, x in enumerate(_twins(pair)):
            y = apply_symmetric_mastering_chain(x, SR, pair)
            for values, wave in ((native, x), (hard, y)):
                values.append([extract_engineering_features_from_array(wave, SR)["crest_factor_db"]])
            labels.append(label)
            groups.append(pair)

    def auroc(x):
        return _evaluate_probe_cv(
            np.asarray(x),
            np.asarray(labels),
            np.asarray(groups),
            ["crest_factor_db"],
            n_splits=4,
            n_permutations=0,
        )["max_auroc"]

    assert auroc(native) > 0.95
    assert auroc(hard) < 0.65


def _release(root):
    public, sealed = root / "public", root / "sealed"
    sealed.mkdir(parents=True)
    for split, indexes in (("dev", range(3)), ("eval_public", range(3, 6))):
        rows = []
        for i in indexes:
            for j, x in enumerate(_twins(i)):
                item = f"alg_v1_{i:04x}{j:04x}"
                audio = f"audio/{item}.wav"
                sha = write_minimal_pcm16_wav(public / split / audio, x, SR)
                rows.append(
                    {
                        "item_id": item,
                        "split": split,
                        "track": "core_mono",
                        "duration_s": 1,
                        "sample_rate_hz": SR,
                        "channels": 1,
                        "bit_depth": 16,
                        "n_samples": SR,
                        "sha256": sha,
                        "audio_relpath": audio,
                        "matched_pair_id": f"pair_{i}",
                        "source_class": ("real", "synthetic")[j],
                        "raw_audio_redistributed": True,
                        "family_id": f"family_{i}",
                        "generator_id": GENERATORS[i % 3] if j else None,
                        "reference_scene_card": {"habitat": "shore"},
                    }
                )
        if split == "eval_public":
            # Sealed key order is deliberately different from the public order.
            (sealed / "key_eval_public.jsonl").write_text("".join(json.dumps(r) + "\n" for r in reversed(rows)))
            rows = [{k: r[k] for k in PUBLIC_BLIND_KEYS} for r in rows]
        (public / split / "manifest.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows))
    (public / "manifest.json").write_text(json.dumps({"benchmark_version": "0.1.0", "exports": {"old": "stale"}}))
    (sealed / "key_test_hidden.jsonl").write_text("private")
    return root


def _snapshot(root):
    return {
        p.relative_to(root): hashlib.sha256(p.read_bytes()).hexdigest() for p in root.rglob("*") if p.is_file()
    }


def _read(path):
    return [json.loads(line) for line in path.read_text().splitlines()]


def test_build_produces_paired_blind_companion_and_two_complete_audits(tmp_path):
    src = _release(tmp_path / "native")
    before = _snapshot(src)
    dest = tmp_path / "hard"
    result = build_hard_ablation_release(src, dest, audit_permutations=0)
    assert before == _snapshot(src)
    assert json.loads((dest / "hard_ablation_report.json").read_text()) == result
    assert result["common_support"]["total_pairs"] == 3
    for audit in (result["native"], result["hard"]):
        assert audit["gate0"]["passed"] and audit["gate0"]["n_checked"] == 12
        assert not audit["gate1"]["gate1b_pooled"]["skipped"]
        assert audit["gate2"]["ablation_16k_mono"]["degraded_16k_mono"]
    drops = result["gate1a_auroc_drop"]
    assert set(drops["per_generator"]) == set(GENERATORS)
    for gen, metrics in [(None, drops["pooled"]), *drops["per_generator"].items()]:
        for name in ("native", "hard"):
            gate1 = result[name]["gate1"]
            group = gate1["gate1a_pooled"] if gen is None else gate1["per_generator"][gen]["gate1a"]
            assert metrics[name] == group["max_auroc"]
        assert metrics["drop"] == round(metrics["native"] - metrics["hard"], 4)
    assert not (dest / "sealed/key_test_hidden.jsonl").exists()
    assert "exports" not in json.loads((dest / "public/manifest.json").read_text())
    sealed = _read(dest / "sealed/key_eval_public.jsonl")
    for split in ("dev", "eval_public"):
        rel = Path("public") / split / "manifest.jsonl"
        native, hard = _read(src / rel), _read(dest / rel)
        assert [r["item_id"] for r in native] == [r["item_id"] for r in hard]
        for i, row in enumerate(hard):
            path = dest / rel.parent / row["audio_relpath"]
            assert row["sha256"] == hashlib.sha256(path.read_bytes()).hexdigest() != native[i]["sha256"]
            if split == "eval_public":
                assert set(row) == set(PUBLIC_BLIND_KEYS)
                assert row == {k: sealed[i][k] for k in PUBLIC_BLIND_KEYS}
                assert sealed[i]["sanitize_metrics"]["pair_lufs_delta_lu"] <= 0.25
    sums = (dest / "public/SHA256SUMS").read_text().splitlines()
    assert {Path(line[66:]): line[:64] for line in sums} == {
        p: v for p, v in _snapshot(dest / "public").items() if p.name != "SHA256SUMS"
    }

    # Stage the same waveforms with exchanged class labels and a reversed
    # evaluation order. Neither label nor iteration order may change a byte.
    for split in ("dev", "eval_public"):
        manifest = src / "public" / split / "manifest.jsonl"
        rows = _read(manifest if split == "dev" else src / "sealed/key_eval_public.jsonl")
        for r in rows:
            r["source_class"] = "real" if r["source_class"] == "synthetic" else "synthetic"
            r["generator_id"] = "other_generator" if r["source_class"] == "synthetic" else None
        manifest.write_text("".join(json.dumps(r) + "\n" for r in rows))
    swapped = tmp_path / "swapped"
    build_hard_ablation_release(src / "public", swapped, audit_permutations=0)
    for split in ("dev", "eval_public"):
        directory = Path("public") / split / "audio"
        assert _snapshot(dest / directory) == _snapshot(swapped / directory)
    assert all(set(r) == set(PUBLIC_BLIND_KEYS) for r in _read(swapped / "public/eval_public/manifest.jsonl"))


def test_reject_overlap_stale_key_and_corrupt_wav_without_partial_output(tmp_path):
    src = _release(tmp_path / "native")
    dest = tmp_path / "hard"
    alias = tmp_path / "alias"
    alias.symlink_to(src, target_is_directory=True)
    for bad in (src, src / "hard", alias / "hard", tmp_path):
        with pytest.raises(ValueError, match="disjoint"):
            build_hard_ablation_release(src, bad)
    key = src / "sealed/key_eval_public.jsonl"
    original = key.read_text()
    key.write_text(original.splitlines()[0])
    with pytest.raises(ValueError, match="coverage"):
        build_hard_ablation_release(src, dest)
    key.write_text(original)
    next((src / "public/dev/audio").glob("*.wav")).write_bytes(b"bad")
    with pytest.raises(ValueError, match="SHA-256 mismatch"):
        build_hard_ablation_release(src, dest)
    assert not dest.exists()


@pytest.mark.parametrize("suffix", ["", ".preview"])
def test_legacy_exports_and_nullable_phase5_fields(suffix):
    validator = Draft202012Validator(
        json.loads((ROOT / "schemas/algophony-test-leaderboard.schema.json").read_text())
    )
    obj = json.loads((ROOT / f"benchmark/exports/algophony-test-leaderboard{suffix}.json").read_text())
    validator.validate(obj)
    row = obj["track1_models"][0]
    fields = [
        "c_pair",
        "a_joint_2afc",
        "g_pair_gain",
        "position_bias",
        "reversal_consistency",
        "mean_abs_prob_shift",
        "signed_prob_shift",
        "prob_change_rate",
        "d_prime",
        "criterion_c",
        "valid_only_auroc",
        "ci95_auroc",
        "ci95_ba",
        "delta_codec",
        "delta_dynamics",
        "audio_transform",
        "prompt_variant",
    ]
    row.update(dict.fromkeys(fields))
    validator.validate(obj)
    row.update(c_pair=0.5, position_bias=-0.07, d_prime=-1.7, ci95_auroc=[0.45, 0.78], delta_codec=-0.4)
    validator.validate(obj)
    for field, invalid in (("ci95_ba", [0.5]), ("c_pair", 1.1), ("delta_dynamics", -1.1), ("prompt_variant", "")):
        old = row[field]
        row[field] = invalid
        assert not validator.is_valid(obj)
        row[field] = old
