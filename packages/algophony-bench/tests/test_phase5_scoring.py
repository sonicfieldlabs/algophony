"""Phase 5 elicitation, matched estimands, family uncertainty and checkpoint integrity."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import wave

import pytest
from algophony_bench import cli, prompts
from algophony_bench.contracts import (
    MachinePairwiseRecord,
    ReferenceItem,
    SubmissionRecord,
    load_submissions,
    read_jsonl,
    validate_leaderboard_export,
    validate_submission_file,
    write_jsonl,
)
from algophony_bench.runners import create_runner
from algophony_bench.scoring import (
    build_leaderboard_export,
    hautus_sdt,
    score_codec_subtraction,
    score_machine_2afc,
    score_track1_listen,
)
from algophony_bench.scoring.stats import family_bootstrap_indices


def refs(n=2):
    return [
        ReferenceItem(f"{prefix}_{i:05d}", cls, matched_pair_id=f"pair{i}", family_id=f"family{i}",
                      split="dev", generator_id=str(i % 2) if cls == "synthetic" else None)
        for i in range(n) for prefix, cls in (("r", "real"), ("s", "synthetic"))
    ]


def sub(ref, p, *, flip=False):
    verdict = "REFUSED" if p is None else ("SYNTHETIC_SOUNDSCAPE" if p > .5 else "REAL_FIELD_RECORDING")
    return SubmissionRecord.from_dict({
        "item_id": ref.item_id, "phase_a": {},
        "phase_b": {"p_synthetic": p, "verdict": verdict},
        "meta": {"order_flipped": flip, "parse_status": "refused" if p is None else "strict_json_ok"},
    })


def pair(a, b, chosen):
    tag = "RS" if a.source_class == "real" else "SR"
    return MachinePairwiseRecord(a.matched_pair_id, a.item_id, b.item_id, tag, chosen)


def test_variant_templates_cover_both_orders_and_roles(monkeypatch):
    hashes = {v: prompts.prompt_template_sha256(v) for v in prompts.PROMPT_VARIANTS}
    assert len(hashes) == len(set(hashes.values())) == 5
    assert prompts.prompt_template_sha256("two_phase_flipped_v1") == hashes["v0_canonical"]
    assert "A = Real" in prompts.build_forced_ab_prompt()
    assert "A = Synthetic" in prompts.build_forced_ab_prompt(reversed_labels=True)
    assert prompts.p_token_synthetic(1000, -1000) == 0
    assert prompts.p_token_synthetic(-999, -998) == pytest.approx(.73105858)
    assert prompts.p_token_synthetic(-999, -998, reversed_labels=True) == pytest.approx(.26894142)
    assert prompts.p_token_synthetic(-1000, -1000) == .5
    with pytest.raises(ValueError):
        prompts.p_token_synthetic(float("nan"), 1)
    assert prompts.build_joint_2afc_prompt() == prompts.build_joint_2afc_prompt(order_flipped=True)
    for variant, builder, flag in (
        ("v2_anchored", "build_anchored_prompt", "synthetic_first"),
        ("v3_forced_ab_logprob", "build_forced_ab_prompt", "reversed_labels"),
        ("v4_joint_2afc", "build_joint_2afc_prompt", "order_flipped"),
    ):
        original = getattr(prompts, builder)
        for flipped in (False, True):
            def changed(*args, original=original, flag=flag, flipped=flipped, **kwargs):
                return original(*args, **kwargs) + ("!" if kwargs[flag] == flipped else "")
            with monkeypatch.context() as patch:
                patch.setattr(prompts, builder, changed)
                assert prompts.prompt_template_sha256(variant) != hashes[variant]
    monkeypatch.setattr(prompts, "PHASE_A_USER_PROMPT", "different")
    assert prompts.prompt_template_sha256("v2_anchored") != hashes["v2_anchored"]
    monkeypatch.setattr(prompts, "JOINT_2AFC_SYSTEM_PROMPT", "different")
    assert prompts.prompt_template_sha256("v4_joint_2afc") != hashes["v4_joint_2afc"]


def test_anchor_rotation_is_balanced_blind_and_reproducible():
    pool = refs(6)
    foreign = refs(1)[0]
    foreign.split = "eval_public"
    foreign.item_id = "ignore"
    pool.append(foreign)
    orders = []
    for i in range(12):
        anchors = prompts.select_dev_anchors(pool, i, target_family_id="family0")
        assert anchors == prompts.select_dev_anchors(pool[::-1], i, target_family_id="family0")
        assert len({r.family_id for r in anchors} | {"family0"}) == 3
        assert all(r.split == "dev" for r in anchors)
        real, synthetic = sorted(anchors, key=lambda r: r.source_class)
        assert (real.source_class, synthetic.source_class) == ("real", "synthetic")
        orders.append((synthetic.generator_id, anchors[0].source_class))
    assert len(set(orders)) == 4 and all(orders.count(order) == 3 for order in orders)
    with pytest.raises(ValueError, match="three"):
        prompts.select_dev_anchors(refs(), 0)


def test_joint_accuracy_concordance_and_reversal():
    r, s, x, y = items = refs()
    rows = [pair(r, s, "A"), pair(s, r, "B"), pair(x, y, "A"), pair(y, x, "A")]
    rows[1].p_token_a_real = .125
    assert MachinePairwiseRecord.from_dict(rows[1].to_dict()) == rows[1]
    singles = [sub(r, .9), sub(s, .3), sub(x, .4), sub(y, .4), sub(r, .1, flip=True)]
    result = score_machine_2afc([row.to_dict() for row in rows], items, singles)
    assert result["a_joint_2afc"] == .75
    assert result["c_pair"] == .25 == score_track1_listen(singles, items)["C_pair"]
    assert result["g_pair_gain"] == .5
    assert result["position_bias"] == .25
    assert result["reversal_consistency"] == .5
    assert result["ci95_a_joint"] == [.5, 1.]
    rows[0].chosen_real_side, rows[1].chosen_real_side = "REFUSED", "PARSE_ERROR"
    result = score_machine_2afc(rows, items)
    assert result["a_joint_2afc"] == .25 and result["position_bias"] == .5
    assert result["c_pair"] is result["g_pair_gain"] is None
    assert result["n_refused"] == result["n_parse_error"] == 1
    assert result["reversal_consistency"] == 0
    assert score_machine_2afc([rows[0]], items)["position_bias"] is None
    assert score_machine_2afc([], items)["ci95_a_joint"] is None
    with pytest.raises(ValueError, match="Duplicate"):
        score_machine_2afc(rows * 2, items)
    with pytest.raises(ValueError, match="matched"):
        score_machine_2afc([pair(r, y, "B")], items)
    with pytest.raises(ValueError, match="chosen_real_side"):
        pair(r, s, "C")
    for value in (-.1, 1.1, True, float("nan")):
        with pytest.raises(ValueError, match="p_a_real"):
            MachinePairwiseRecord.from_dict(dict(rows[2].to_dict(), p_a_real=value))


def test_family_bootstrap_keeps_repeated_twins_together():
    for sample in family_bootstrap_indices(["f", "g", "f", "f", "g"], 50, 7):
        indices = sample.tolist()
        assert indices.count(0) == indices.count(2) == indices.count(3)
        assert indices.count(1) == indices.count(4)
        assert indices.count(0) + indices.count(1) == 2
    r, s, x, y = items = refs()
    # Family IDs are only supplied on the real halves and span multiple pairs.
    r.family_id = x.family_id = "one_recording"
    s.family_id = y.family_id = None
    singles = [sub(r, .1), sub(s, .9), sub(x, .9), sub(y, .1)]
    result = score_track1_listen(singles, [i.to_dict() for i in items])
    assert result["counts"]["n_recording_families"] == 1
    assert result["ci95_auroc"] == result["ci95_ba"] == result["ci95_c_pair"] == [.5, .5]
    assert score_machine_2afc([pair(r, s, "A"), pair(x, y, "B")], items)["ci95_a_joint"] == [.5, .5]
    disabled = score_track1_listen(singles, items, n_bootstrap=0)
    assert disabled["ci95_auroc"] is disabled["ci95_ba"] is disabled["ci95_c_pair"] is None
    for key in ("ALI", "EAI", "LGI", "s_cal", "s_disc", "s_faith", "s_listen", "failure_modes"):
        assert disabled[key] == result[key]


def test_probability_shifts_penalties_signed_sdt_and_leaderboard():
    r, s, x, y = items = refs()
    singles = [sub(r, .1), sub(s, .9), sub(x, .4), sub(y, None)]
    repeats = [sub(r, .3, flip=True), sub(s, .2, flip=True), sub(x, .4, flip=True), sub(y, .5, flip=True)]
    result = score_track1_listen(singles + repeats, items)
    assert result["order_flip_pairs"] == 3
    assert result["order_flip_rate"] == .333333 and result["prob_change_rate"] == .666667
    assert result["mean_abs_prob_shift"] == .3 and result["signed_prob_shift"] == -.166667
    assert result["valid_only_auroc"] == 1 and result["auroc"] == .5
    expected = hautus_sdt(1, 2, 0, 2)
    for key in ("d_prime", "criterion_c"):
        assert result[key] == pytest.approx(expected[key], abs=1e-6)
    invalid = score_track1_listen([], items)
    assert invalid["d_prime"] < 0 and invalid["valid_only_auroc"] is None
    assert invalid["mean_abs_prob_shift"] is invalid["signed_prob_shift"] is invalid["prob_change_rate"] is None
    result.update(score_machine_2afc([pair(r, s, "A")], items, singles))
    result.update(delta_codec=.2, delta_residual=-.3)
    export = build_leaderboard_export(track1_reports=[result])
    row = export["track1_models"][0]
    for key in ("signed_prob_shift", "d_prime", "ci95_c_pair", "valid_only_auroc", "a_joint_2afc",
                "g_pair_gain", "delta_codec", "delta_residual", "ci95_a_joint"):
        assert row[key] == result[key]
    assert not validate_leaderboard_export(export)
    row["ci95_ba"] = [-1, 1]
    assert validate_leaderboard_export(export)


def test_codec_requires_alignment_and_valid_controls():
    r, s, x, y = items = refs()
    r.source_entry_id = "source"
    r.sanitize_metrics = {"crop_start_s": 2, "crop_end_s": 12}
    control = ReferenceItem("control", "diagnostic", diagnostic_stratum="sa3_same_roundtrip",
                            family_id=r.family_id, source_entry_id="source",
                            sanitize_metrics={"crop_start_s": 2, "crop_end_s": 12})
    subs = [sub(r, .1), sub(s, .8), sub(x, .9), sub(y, .7), sub(control, .3), sub(control, .5, flip=True)]
    assert score_codec_subtraction(subs, items)["delta_codec"] is None
    items.append(control)
    report = score_codec_subtraction([s.to_dict() for s in subs], [r.to_dict() for r in items])
    assert report["delta_codec"] == .2 and report["delta_residual"] == .5
    assert report["n_aligned_controls"] == report["n_triples"] == 1
    assert score_codec_subtraction([sub(r, .1), sub(control, .2)], items)["delta_residual"] is None
    assert score_codec_subtraction(subs[:4] + [sub(control, None)], items)["delta_codec"] is None
    # Missing crop_end_s without sample_aligned=True MUST be rejected
    control.sanitize_metrics = {"crop_start_s": 2}
    assert score_codec_subtraction(subs, items)["delta_codec"] is None
    control.sanitize_metrics = {"crop_start_s": 0, "crop_end_s": 10}
    assert score_codec_subtraction(subs, items)["delta_codec"] is None
    control.sanitize_metrics = None
    control.sample_aligned = False
    assert score_codec_subtraction(subs, items)["delta_residual"] is None
    control.sample_aligned = True
    control.source_entry_id = None
    x.family_id = r.family_id
    assert score_codec_subtraction(subs, items)["delta_codec"] is None
    control.matched_pair_id = r.matched_pair_id
    assert score_codec_subtraction(subs, items)["delta_residual"] == .5

    # Missing alignment evidence (no crop bounds AND sample_aligned=None) MUST be rejected
    unverified = ReferenceItem(
        "ctrl_unverified", "diagnostic", diagnostic_stratum="dac_48k_roundtrip",
        matched_pair_id=r.matched_pair_id, family_id=r.family_id, source_entry_id="source",
        sanitize_metrics=None, sample_aligned=None,
    )
    assert score_codec_subtraction(subs + [sub(unverified, 0.4)], items[:4] + [unverified])["n_aligned_controls"] == 0

    # Separate SAME vs DAC reporting in by_codec + unique synthetic twin check
    dac = ReferenceItem(
        "ctrl_dac", "diagnostic", diagnostic_stratum="dac_48k_roundtrip",
        matched_pair_id=r.matched_pair_id, family_id=r.family_id, source_entry_id="source",
        sanitize_metrics={"crop_start_s": 2, "crop_end_s": 12},
    )
    both = score_codec_subtraction(subs + [sub(dac, 0.4)], items + [dac])
    assert set(both["by_codec"].keys()) == {"sa3_same_roundtrip", "dac_48k_roundtrip"}
    assert both["by_codec"]["sa3_same_roundtrip"]["delta_codec"] == pytest.approx(0.2, abs=1e-6)
    assert both["by_codec"]["dac_48k_roundtrip"]["delta_codec"] == pytest.approx(0.3, abs=1e-6)
    assert both["by_codec"]["dac_48k_roundtrip"]["delta_residual"] == pytest.approx(0.4, abs=1e-6)


def test_track2_attention_real_stratum_grading():
    from algophony_bench.contracts import HumanResponseRecord
    from algophony_bench.scoring.synth import filter_valid_human_responses

    r, s, _, _ = refs()
    attn = ReferenceItem(
        "attn_real_1", "diagnostic", diagnostic_stratum="attention_real",
        is_attention_check=True,
    )
    ref_map = {it.item_id: it for it in (r, s, attn)}

    def _hr(sid: str, item_id: str, rating: int, is_attn: bool = False) -> HumanResponseRecord:
        return HumanResponseRecord(
            response_id=f"{sid}_{item_id}", session_id=sid, rater_id_hash=f"rater_{sid}",
            item_id=item_id, submitted_at="2026-12-29T00:00:00Z", cohort="general",
            playback_device="studio_headphones", headphone_check_passed=True,
            authenticity_rating=rating, spatial_coherence=4, ecological_plausibility=4,
            cue_types=[], perceived_layers=["biophony"], note=None,
            playback_ratio=1.0, play_count=1, reaction_time_ms=4000.0,
            is_attention_check=is_attn,
        )

    # s1 passes attention_real (rating 2 <= 3), s2 fails attention_real (rating 5 >= 4)
    resps = [
        _hr("s1", r.item_id, 2),
        _hr("s1", attn.item_id, 2, is_attn=True),
        _hr("s2", r.item_id, 2),
        _hr("s2", attn.item_id, 5, is_attn=True),
    ]
    valid, rep = filter_valid_human_responses(resps, ref_map)
    assert rep["failed_attention_sessions"] == 1
    assert [v.session_id for v in valid] == ["s1"]


def test_cli_provenance_blocks_changed_or_missing_settings(tmp_path, temp_dataset_bundle):
    out = tmp_path / "single.jsonl"
    sidecar = out.with_suffix(".run_manifest.json")
    args = ["run", "--backend", "mock", "--manifest", str(temp_dataset_bundle["manifest"]),
            "--out", str(out), "--max-clips", "1", "--flip-fraction", "0"]
    assert cli.main(args) == 0
    data = json.loads(sidecar.read_text())
    assert data["manifest_sha256"] == data["dataset_manifest_sha256"]
    for key in ("model_id", "revision", "precision", "prompt_variant", "prompt_template_sha256",
                "audio_transform", "manifest_sha256"):
        altered = dict(data, **{key: "altered"})
        with pytest.raises(ValueError, match=key):
            cli.validate_resume_manifest(altered, data)
        assert key in cli.validate_resume_manifest(altered, data, force_resume=True)
        del altered[key]
        with pytest.raises(ValueError, match=key):
            cli.validate_resume_manifest(altered, data)
    before = (out.read_bytes(), sidecar.read_bytes())
    out.write_bytes(before[0] + b"\n")
    with pytest.raises(ValueError, match="submission_sha256"):
        cli.main(args + ["--resume"])
    out.write_bytes(before[0])
    for changed in (["--model", "always_real"], ["--resample-16k"], ["--compact"],
                    ["--prompt-variant", "v1_neutral_analyst"]):
        with pytest.raises(ValueError, match="Unsafe resume"):
            cli.main(args + ["--resume", *changed])
        assert before == (out.read_bytes(), sidecar.read_bytes())
    sidecar.unlink()
    with pytest.raises(ValueError, match="Unsafe resume"):
        cli.main(args + ["--resume"])
    sidecar.write_bytes(before[1])
    assert cli.main(args + ["--force-resume", "--resample-16k", "--max-clips", "2"]) == 0
    manifest = json.loads(sidecar.read_text())
    assert "audio_transform" in manifest["resume_overrides"]
    assert manifest["audio_transform"] == "resample_16k_mono"
    assert manifest["resumed_records"] == 1 and len(read_jsonl(out)) == 2
    assert cli.main(args + ["--force-resume", "--compact"]) == 0
    archive = json.loads(sidecar.read_text())["previous_checkpoint"]
    assert len(read_jsonl(tmp_path / archive / out.name)) == 2
    assert read_jsonl(out)[0]["meta"]["prompt_variant"] == "compact_v0_canonical"


def test_resume_after_interruption(tmp_path, temp_dataset_bundle, monkeypatch):
    out = tmp_path / "interrupted.jsonl"
    args = ["run", "--backend", "mock", "--manifest", str(temp_dataset_bundle["manifest"]),
            "--out", str(out), "--max-clips", "2", "--flip-fraction", "0"]
    mock = create_runner("mock")
    evaluate = mock.evaluate_clip

    def interrupt(clip, **kwargs):
        if out.exists():
            raise InterruptedError
        return evaluate(clip, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(mock, "evaluate_clip", interrupt)
        patch.setattr(cli, "create_runner", lambda *a, **kw: mock)
        with pytest.raises(InterruptedError):
            cli.main(args)
    assert len(read_jsonl(out)) == 1
    with pytest.raises(ValueError, match="model_id"):
        cli.main(args + ["--resume", "--model", "always_real"])
    assert cli.main(args + ["--resume"]) == 0
    assert len(read_jsonl(out)) == 2


def test_cli_v2_uses_dev_audio_only_for_phase_b(tmp_path, temp_dataset_bundle, monkeypatch):
    manifest = json.loads(temp_dataset_bundle["manifest"].read_text())["items"]
    dev = tmp_path / "dev.jsonl"
    rows = [dict(clip, source_class=ref.source_class, family_id=ref.family_id, generator_id=ref.generator_id)
            for clip, ref in zip(manifest, refs(6))]
    write_jsonl(dev, rows)
    out = tmp_path / "v2.jsonl"
    runner = create_runner("mock")
    generate = runner.generate_text
    calls = []

    def inspect(clip, **kwargs):
        with wave.open(str(clip.audio_path), "rb") as wav:
            calls.append((wav.getnframes(), kwargs["user_prompt"], clip.audio_path))
        return generate(clip, **kwargs)

    monkeypatch.setattr(runner, "generate_text", inspect)
    monkeypatch.setattr(cli, "create_runner", lambda *a, **kw: runner)
    assert cli.main(["run", "--backend", "mock", "--manifest", str(dev), "--anchors", str(dev),
                     "--prompt-variant", "v2_anchored", "--max-clips", "1", "--flip-fraction", "1",
                     "--out", str(out)]) == 0
    primary, repeat = load_submissions(out)
    assert primary.meta.anchor_ids == repeat.meta.anchor_ids
    assert len(set(primary.meta.anchor_ids)) == 2
    assert not set(primary.meta.anchor_ids) & {r["item_id"] for r in rows[:2]}
    assert calls[0][1] == prompts.PHASE_A_USER_PROMPT
    assert "Dev anchor 1" in calls[1][1]
    assert calls[1][0] == 3 * calls[0][0] and not calls[1][2].exists()
    assert validate_submission_file(out)["valid"]


def test_cli_forced_logprobs_and_pair_hooks(tmp_path, temp_dataset_bundle, monkeypatch, capsys):
    runner = create_runner("mock")
    monkeypatch.setattr(cli, "create_runner", lambda *a, **kw: runner)
    args = ["--backend", "mock", "--manifest", str(temp_dataset_bundle["manifest"])]
    key = str(temp_dataset_bundle["key"])
    out = tmp_path / "v3.jsonl"
    calls = []

    def forced(clip, reversed_labels):
        calls.append(reversed_labels)
        return {"p_token_synthetic": .7 if reversed_labels else .8}

    monkeypatch.setattr(type(runner), "supports_logprobs", True, raising=False)
    monkeypatch.setattr(runner, "evaluate_forced_ab_logprob", forced, raising=False)
    assert cli.main(["run", *args, "--out", str(out), "--prompt-variant", "v3_forced_ab_logprob",
                     "--max-clips", "2", "--flip-fraction", "1"]) == 0
    assert calls == [False, True] * 2
    assert validate_submission_file(out)["valid"]
    assert [s.meta.p_token_synthetic for s in load_submissions(out)] == [.8, .7] * 2

    joint = tmp_path / "v4.jsonl"
    report = tmp_path / "scores.json"
    joint_args = ["run-2afc", *args, "--key", key, "--max-pairs", "1", "--out", str(joint)]

    def unsupported(*a, **kw):
        raise NotImplementedError("Multi-audio unavailable")

    monkeypatch.setattr(runner, "evaluate_pair", unsupported, raising=False)
    assert cli.main(joint_args) == 2 and not joint.exists()
    assert "Multi-audio unavailable" in capsys.readouterr().err

    def evaluate(a, b, *, pair_id, order_tag, prompt_text):
        assert prompt_text == prompts.build_joint_2afc_prompt()
        assert a.metadata is b.metadata is None
        return MachinePairwiseRecord(pair_id, a.item_id, b.item_id, order_tag, "A").to_dict()

    monkeypatch.setattr(runner, "evaluate_pair", evaluate)
    assert cli.main(joint_args) == 0
    left, right = read_jsonl(joint)
    assert left["clip_a_id"] == right["clip_b_id"]
    assert cli.main(["score-2afc", str(joint), "--key", key, "--single-clip", str(out),
                     "--out", str(report)]) == 0
    scores = json.loads(report.read_text())
    assert scores["a_joint_2afc"] == scores["c_pair"] == .5 and scores["g_pair_gain"] == 0
    assert cli.main(["score-codec", str(out), "--key", key, "--out", str(report)]) == 0
    assert json.loads(report.read_text())["delta_codec"] is None
    assert cli.build_parser().parse_args(["download"]).repo == "sonicfield/algophony-bench"
    assert cli.build_parser().parse_args(["submit", "file"]).endpoint == "https://sonicfield-algophony-grader.hf.space"


def test_phase5_cross_process_bitwise_determinism():
    items = refs(6)
    singles = [sub(ref, (i % 5) / 4) for i, ref in enumerate(items)]
    pairs = [pair(r, s, "A" if i % 3 else "B") for i, (r, s) in enumerate(zip(items[::2], items[1::2]))]
    control = ReferenceItem("control", "diagnostic", diagnostic_stratum="sa3_same_roundtrip",
                            matched_pair_id=items[0].matched_pair_id)
    items.append(control)
    singles.append(sub(control, .1))
    data = json.dumps([[row.to_dict() for row in rows] for rows in (items, singles, pairs)]).encode()
    program = """
import json, sys
from algophony_bench import prompts
from algophony_bench.scoring import score_track1_listen, score_machine_2afc, score_codec_subtraction
items, singles, pairs = json.load(sys.stdin)
print(json.dumps([
    [prompts.prompt_template_sha256(v) for v in prompts.PROMPT_VARIANTS],
    [[a.item_id for a in prompts.select_dev_anchors(items, i)] for i in range(12)],
    score_track1_listen(singles, items),
    score_machine_2afc(pairs, items, singles),
    score_codec_subtraction(singles, items),
], allow_nan=False))
"""
    outputs = [subprocess.check_output([sys.executable, "-c", program], input=data,
                                       env={**os.environ, "PYTHONHASHSEED": seed}) for seed in ("1", "999")]
    assert outputs[0] == outputs[1]
