"""Akousmata source adapter tests against an isolated temp store.

Skips cleanly when the optional ``akousma`` package is unavailable (public clones
without the earworm checkout); in the Sonic Field monorepo layout the sibling
``earworm/packages/py-akousma`` path is picked up automatically.
"""

from __future__ import annotations

import base64
import copy
import hashlib
import io
import json
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))

# One silent 48 kHz Opus frame in a streaming WebM container.
_WEBM = base64.b64decode(
    "GkXfo59ChoEBQveBAULygQRC84EIQoKEd2VibUKHgQRChYECGFOAZwH/////////FUmpZpUq17GDD0"
    "JATYCETGF2ZldBhExhdmYWVK5r7a4BAAAAAAAAZNeBAXPFiAAAAAAAAAABnIEAIrWcg3VuZIiBAIaG"
    "QV9PUFVTVqqDYy6gVruEBMS0AIOBAiPjg4QBMS0A4ZGfgQG1iEDncAAAAAAAYmSBEGOik09wdXNIZW"
    "FkAQE4AYC7AAAAAAAfQ7Z1oeeBAKOHgQAAgPj//qCToYeBABUA+P/+m4EIdaKEALmmCw=="
)

_SIBLING_PKG = REPO_ROOT.parent / "earworm" / "packages" / "py-akousma"
if _SIBLING_PKG.exists():
    sys.path.insert(0, str(_SIBLING_PKG))

_SIBLING_AUDITUM = REPO_ROOT.parent / "auditum-record" / "packages" / "auditum-py" / "src"
if _SIBLING_AUDITUM.exists():
    sys.path.insert(0, str(_SIBLING_AUDITUM))

try:
    import akousma
    HAVE_AKOUSMA = True
except ModuleNotFoundError:
    HAVE_AKOUSMA = False

try:
    import auditum
    HAVE_AUDITUM = True
except ModuleNotFoundError:
    HAVE_AUDITUM = False

try:
    from akousmata_app.auditum_io import import_auditum
    from akousmata_app.records import effective_record
    HAVE_GOVERNED_IO = True
except ImportError:
    HAVE_GOVERNED_IO = False

from workers import akousmata_source


class PromptRecordShapeTests(unittest.TestCase):
    """Pure-dict conversion tests: run even without the akousma package."""

    def test_spec_v12_location_and_capture_are_carried(self):
        record = {
            "akousma_id": "akm_test1",
            "summary": "river under the bridge",
            "tags": ["river"],
            "audio": {"asset_id": "a1", "duration_seconds": 30.0},
            "provenance": {"originating_app": "oida", "origin": "live-input"},
            "lineage": {"parent_akousma_ids": []},
            "location": {"lat": 6.2442, "lon": -75.5812, "label": "río Medellín", "source": "gps"},
            "capture": {"direction": "past", "seconds": 30, "trigger": "remote-ear"},
            "weather": "light rain",  # spec v1.2 open record: unknown fields exist
        }
        prompt = akousmata_source.akousma_to_prompt_record(record)
        self.assertEqual(prompt["location"]["lat"], 6.2442)
        self.assertEqual(prompt["location"]["label"], "río Medellín")
        self.assertEqual(prompt["capture"]["seconds"], 30)
        self.assertEqual(prompt["capture_direction"], "past")

    def test_records_without_v12_blocks_read_as_before(self):
        record = {
            "akousma_id": "akm_test2",
            "audio": {"asset_id": "a2"},
            "provenance": {"originating_app": "germ"},
            "lineage": {"parent_akousma_ids": []},
        }
        prompt = akousmata_source.akousma_to_prompt_record(record)
        self.assertNotIn("location", prompt)
        self.assertNotIn("capture", prompt)
        self.assertNotIn("capture_direction", prompt)

    def test_non_akousma_record_raises_clearly(self):
        with self.assertRaises(KeyError):
            akousmata_source.akousma_to_prompt_record({"audio": {"asset_id": "x"}})

    def test_spec_v13_covenant_is_carried_not_reconstructed(self):
        record = {
            "akousma_id": "akm_test3",
            "audio": {"asset_id": "a3"},
            "provenance": {"originating_app": "oida"},
            "lineage": {"parent_akousma_ids": []},
            "covenant": {
                "id": "river-covenant/2",
                "contract": "akouo/v0.7",
                "withheld": [{"rule": "do_not_reveal", "subject": "transcript", "count": 1}],
                "commitments": 1,
            },
        }
        prompt = akousmata_source.akousma_to_prompt_record(record)
        self.assertEqual(prompt["covenant_id"], "river-covenant/2")
        self.assertEqual(prompt["covenant"]["withheld"][0]["subject"], "transcript")
        # withheld content never exists anywhere in the prompt record
        self.assertNotIn("hello", str(prompt))

    def test_nonfinite_overflow_negative_and_bool_duration_sanitized(self):
        for bad_duration in (10**500, float("inf"), float("-inf"), float("nan"), -5.0, True, False, "12.0"):
            with self.subTest(duration=bad_duration):
                record = {
                    "akousma_id": "akm_dur_bad",
                    "audio": {
                        "asset_id": "a_bad",
                        "duration_seconds": bad_duration,
                        "sample_rate": True,
                        "channels": True,
                    },
                    "provenance": {"originating_app": "oida"},
                    "lineage": {"parent_akousma_ids": []},
                }
                prompt = akousmata_source.akousma_to_prompt_record(record)
                self.assertIsNone(prompt["duration_target"])
                asset = prompt["earworm_trace"]["asset_refs"][0]
                self.assertNotIn("duration_seconds", asset)
                self.assertNotIn("sample_rate", asset)
                self.assertNotIn("channels", asset)

        valid_record = {
            "akousma_id": "akm_dur_ok",
            "audio": {"asset_id": "a_ok", "duration_seconds": 4.5, "sample_rate": 48000, "channels": 2},
            "provenance": {"originating_app": "oida"},
            "lineage": {"parent_akousma_ids": []},
        }
        prompt_ok = akousmata_source.akousma_to_prompt_record(valid_record)
        self.assertEqual(prompt_ok["duration_target"], 4.5)
        asset_ok = prompt_ok["earworm_trace"]["asset_refs"][0]
        self.assertEqual(asset_ok["duration_seconds"], 4.5)
        self.assertEqual(asset_ok["sample_rate"], 48000)
        self.assertEqual(asset_ok["channels"], 2)

    def test_v16_decision_only_subject_and_auditum_metadata(self):
        record = {
            "akousma_id": "akm_refusal_1",
            "schema_version": "1.6.0",
            "created_at": "2026-12-28T00:00:00Z",
            "subject": "restricted indoor speech",
            "provenance": {
                "originating_app": "oida",
                "source_type": "recorded",
                "origin": "live-input",
            },
            "lineage": {"parent_akousma_ids": []},
            "auditum": {
                "contract": "earworm/auditum/v2",
                "listenings": [],
                "disagreements": [],
                "honest_absences": [
                    {
                        "id": "abs_1",
                        "kind": "refused",
                        "subject": "raw audio",
                        "attributed_to": "covenant",
                    }
                ],
                "actions": [],
                "route_decisions": [
                    {
                        "decision_id": "dec_1",
                        "gate": "capture",
                        "outcome": "refuse",
                        "subject": "restricted indoor speech",
                        "reason": "covenant prohibits capture",
                        "decided_at": "2026-12-28T00:00:00Z",
                        "authority": {
                            "mode": "observe_only",
                            "actor": "oida",
                            "requires_confirmation": False,
                            "reversible": True,
                        },
                    }
                ],
            },
        }
        prompt = akousmata_source.akousma_to_prompt_record(record)
        self.assertEqual(prompt["prompt_text"], "restricted indoor speech")
        self.assertEqual(prompt["subject"], "restricted indoor speech")
        self.assertEqual(prompt["schema_version"], "1.6.0")
        self.assertEqual(prompt["record_class"], "decision_only")
        self.assertNotIn("listener_type", prompt)
        self.assertEqual(
            prompt["auditum"],
            {
                "record_class": "decision_only",
                "listener_types": [],
                "contract": "earworm/auditum/v2",
                "route_decision_count": 1,
                "honest_absence_count": 1,
                "disagreement_count": 0,
            },
        )

    def test_oida_listen_oida_human_and_plural_auditum_metadata(self):
        oida_listen_rec = {
            "akousma_id": "akm_listen_1",
            "schema_version": "1.6.0",
            "audio": {"asset_id": "a_l1"},
            "provenance": {"originating_app": "oida"},
            "lineage": {"parent_akousma_ids": []},
            "listening": {
                "oida.listen": {
                    "contract": "oida/listening-event/v0.3",
                    "summary": "distant rain against metal roof",
                    "title": "rain roof",
                }
            },
            "auditum": {
                "contract": "earworm/auditum/v2",
                "listenings": [
                    {
                        "listening_id": "lsn_1",
                        "listener_id": "oida-moss",
                        "listener_type": "agent",
                        "created_at": "2026-12-28T00:00:00Z",
                        "report_namespace": "oida.listen",
                        "contract": "oida/listening-event/v0.3",
                    }
                ],
                "disagreements": [],
                "honest_absences": [],
                "actions": [],
                "route_decisions": [],
            },
        }
        prompt_listen = akousmata_source.akousma_to_prompt_record(oida_listen_rec)
        self.assertEqual(prompt_listen["prompt_text"], "distant rain against metal roof")
        self.assertEqual(prompt_listen["record_class"], "agent")
        self.assertEqual(prompt_listen["listener_type"], "agent")
        self.assertEqual(prompt_listen["auditum"]["listener_types"], ["agent"])

        # Fallback to oida.listen title when summary is omitted
        oida_listen_rec["listening"]["oida.listen"].pop("summary")
        self.assertEqual(
            akousmata_source.akousma_to_prompt_record(oida_listen_rec)["prompt_text"],
            "rain roof",
        )

        # oida.human note extraction (enveloped without top-level summary) + revision ref
        human_rec = {
            "akousma_id": "akm_human_1",
            "schema_version": "1.6.0",
            "subject": "harbor foghorn",
            "provenance": {"originating_app": "oida"},
            "lineage": {"parent_akousma_ids": []},
            "listening": {
                "oida.human": {
                    "contract": "oida/human-listening/v1",
                    "created_at": "2026-12-28T00:01:00Z",
                    "payload": {"note": "two low horn blasts from the west pier"},
                }
            },
            "auditum": {
                "contract": "earworm/auditum/v2",
                "listenings": [
                    {
                        "listening_id": "lsn_h1",
                        "listener_id": "listener-1",
                        "listener_type": "human",
                        "created_at": "2026-12-28T00:01:00Z",
                        "report_namespace": "oida.human",
                        "contract": "oida/human-listening/v1",
                    }
                ],
                "disagreements": [],
                "honest_absences": [],
                "actions": [],
                "route_decisions": [],
                "revision": {"revises_akousma_id": "akm_human_0"},
            },
        }
        prompt_human = akousmata_source.akousma_to_prompt_record(human_rec)
        self.assertEqual(prompt_human["prompt_text"], "two low horn blasts from the west pier")
        self.assertEqual(prompt_human["subject"], "harbor foghorn")
        self.assertEqual(prompt_human["record_class"], "human")
        self.assertEqual(prompt_human["listener_type"], "human")
        self.assertEqual(prompt_human["auditum"]["revises_akousma_id"], "akm_human_0")

        # Plural listeners preserve all canonical types without collapsing to one
        plural_rec = {
            "akousma_id": "akm_plural_1",
            "schema_version": "1.6.0",
            "audio": {"asset_id": "a_p1"},
            "provenance": {"originating_app": "oida"},
            "lineage": {"parent_akousma_ids": []},
            "auditum": {
                "contract": "earworm/auditum/v2",
                "listenings": [
                    {"listener_type": "sensor"},
                    {"listener_type": "community"},
                ],
                "disagreements": [{"id": "d1"}],
                "honest_absences": [],
                "actions": [],
                "route_decisions": [],
            },
        }
        prompt_plural = akousmata_source.akousma_to_prompt_record(plural_rec)
        self.assertEqual(prompt_plural["record_class"], "plural_other")
        self.assertNotIn("listener_type", prompt_plural)
        self.assertEqual(prompt_plural["auditum"]["listener_types"], ["community", "sensor"])
        self.assertEqual(prompt_plural["auditum"]["disagreement_count"], 1)


@unittest.skipUnless(HAVE_AKOUSMA, "akousma package not available")
class AkousmataSourceTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store = akousma.AkousmataStore(self.tmp.name)
        parent = akousma.new_akousma(
            audio={"asset_id": "cap_1", "uri": "akousmata://objects/x.wav", "duration_seconds": 8.0},
            originating_app="oida",
            source_type="recorded",
            origin="live-input",
            listening={"akouo.describe": {"summary": "gravel underfoot, distant traffic"}},
            tags=["field"],
        )
        self.store.put(parent)
        child = akousma.new_akousma(
            audio={"asset_id": "gen_1"},
            originating_app="germ",
            source_type="generated",
            origin="generated",
            parent_akousma_ids=[parent["akousma_id"]],
            operation="transform",
            prompt="make it metallic",
            model="stable-audio-3",
        )
        child["provenance"]["consent_status"] = "owned"
        self.store.put(child)
        self.parent, self.child = parent, child

    def tearDown(self):
        self.store.close()
        self.tmp.cleanup()

    def test_load_filters_by_app(self):
        oida = akousmata_source.load_akousmata(originating_app="oida", store=self.store)
        germ = akousmata_source.load_akousmata(originating_app="germ", store=self.store)
        self.assertEqual([r["akousma_id"] for r in oida], [self.parent["akousma_id"]])
        self.assertEqual([r["akousma_id"] for r in germ], [self.child["akousma_id"]])

    def test_prompt_record_shape_and_trace(self):
        rec = akousmata_source.akousma_to_prompt_record(self.parent)
        self.assertEqual(rec["prompt_id"], self.parent["akousma_id"])
        self.assertEqual(rec["prompt_text"], "gravel underfoot, distant traffic")
        self.assertEqual(rec["originating_app"], "oida")

        trace = rec["earworm_trace"]
        required = [
            "trace_status", "session_id", "akousmata_operations", "event_chain",
            "asset_refs", "provenance_refs", "signal_packets", "context_bundle_refs",
            "retention_policy",
        ]
        for key in required:
            self.assertIn(key, trace)
        self.assertEqual(trace["trace_status"], "active")
        self.assertEqual(len(trace["asset_refs"]), 1)
        self.assertEqual(trace["asset_refs"][0]["asset_id"], "cap_1")
        self.assertIsInstance(trace["notes"], list)
        policy = trace["retention_policy"]
        for key in ("retention_class", "consent_status", "local_only", "deletion_supported"):
            self.assertIn(key, policy)
        self.assertTrue(policy["local_only"])

    def test_prompt_record_falls_back_to_generation_prompt(self):
        rec = akousmata_source.akousma_to_prompt_record(self.child)
        self.assertEqual(rec["prompt_text"], "make it metallic")
        self.assertEqual(rec["parent_akousma_ids"], [self.parent["akousma_id"]])
        self.assertEqual(rec["generation_model"], "stable-audio-3")

    def test_ancestry(self):
        self.assertEqual(
            akousmata_source.ancestry(self.child["akousma_id"], store=self.store),
            [self.parent["akousma_id"]],
        )

    def test_write_eval_stamps_extension(self):
        cid = self.child["akousma_id"]
        sha_before = self.store.record_sha256(cid)
        canonical_before = copy.deepcopy(self.store.get(cid))

        updated = akousmata_source.write_eval(
            cid,
            {"suite": "disclosure_integrity", "score": 0.82},
            store=self.store,
        )
        # Immutability: canonical stored record and digest MUST be unchanged
        self.assertEqual(self.store.record_sha256(cid), sha_before)
        self.assertEqual(self.store.get(cid), canonical_before)
        self.assertNotIn("algophony.eval", (self.store.get(cid) or {}).get("extensions") or {})

        # Effective view and overlay history reflect the evaluation
        stamped = updated["extensions"]["algophony.eval"]
        self.assertEqual(stamped["suite"], "disclosure_integrity")
        self.assertEqual(stamped["score"], 0.82)
        self.assertIn("evaluated_at", stamped)

        effective = self.store.effective_record(cid)
        self.assertEqual(effective["extensions"]["algophony.eval"], stamped)

        overlays = self.store.list_overlays(cid, kind="evaluation")
        self.assertEqual(len(overlays), 1)
        self.assertEqual(overlays[0]["actor"], "algophony")
        self.assertEqual(overlays[0]["payload"]["namespace"], "algophony.eval")
        self.assertEqual(overlays[0]["payload"]["value"]["score"], 0.82)

        # Read paths surface the overlaid effective record
        loaded = akousmata_source.load_akousmata(originating_app="germ", store=self.store)
        self.assertEqual(len(loaded), 1)
        self.assertEqual(loaded[0]["extensions"]["algophony.eval"]["score"], 0.82)

    def test_retry_and_effective_filter_before_limit(self):
        cid = self.child["akousma_id"]
        original = akousmata_source.write_eval(cid, {"score": 0.5, "suite": "my-eval"}, store=self.store)
        retry = akousmata_source.write_eval(cid, {"score": 0.5, "suite": "my-eval"}, store=self.store)
        self.assertEqual(original, retry)
        self.assertEqual(len(self.store.list_overlays(cid)), 1)
        self.assertEqual(akousmata_source.load_akousmata(text="my-eval", limit=1, store=self.store), [retry])
        akousmata_source.write_eval(cid, {"score": 0.7}, store=self.store)
        self.assertEqual(len(self.store.list_overlays(cid)), 2)
        self.assertEqual(akousmata_source.load_akousmata(text="my-eval", store=self.store), [])
        self.store.append_overlay(cid, kind="annotation", payload={"akousmata_curation": {"tags_set": ["changed"]}})
        found = akousmata_source.load_akousmata(tag="changed", limit=1, store=self.store)
        self.assertEqual([r["akousma_id"] for r in found], [cid])

    def test_evaluation_retries_preserve_nested_json_types(self):
        rid = self.child["akousma_id"]
        initial = self.store.record_sha256(rid)
        for count, value in enumerate((True, 1, False, 0), start=1):
            akousmata_source.write_eval(rid, {"score": [{"result": value}], "suite": "x"}, store=self.store)
            result = akousmata_source.write_eval(
                rid, {"suite": "x", "score": [{"result": value}]}, store=self.store,
            )
            stored = result["extensions"]["algophony.eval"]["score"][0]["result"]
            self.assertIs(type(stored), type(value))
            self.assertEqual(stored, value)
            self.assertEqual(len(self.store.list_overlays(rid, kind="evaluation")), count)
        self.assertEqual(self.store.record_sha256(rid), initial)

    @unittest.skipUnless(HAVE_GOVERNED_IO, "governed Auditum IO not available")
    def test_metadata_excludes_inline_audio_before_and_after_audience_revocation(self):
        root = Path(self.tmp.name)
        audio = b"retained clip"
        digest = hashlib.sha256(audio).hexdigest()
        rec = akousma.new_akousma(
            audio={"asset_id": "clip", "uri": self.store.put_audio(audio), "content_hash": "sha256:" + digest},
            originating_app="oida",
        )
        rec["created_at"] = "2020-01-01T00:00:00Z"
        rec["provenance"]["consent_status"] = "owned"
        capture = {
            "wav_base64": base64.b64encode(audio).decode(),
            "audio_base64": base64.b64encode(b"second private clip").decode(),
            "webm_base64": base64.b64encode(_WEBM).decode(),
            "attachment": base64.urlsafe_b64encode(_WEBM).decode(),
        }
        rec["extensions"]["capture"] = capture
        rid = self.store.put(rec)
        opts = {
            "store": self.store, "target_projection": "redacted", "include_audio": True,
            "media_release_audience": "research", "media_release_authority": "steward",
        }

        def check_metadata():
            path = root / "metadata.auditum"
            path.write_bytes(akousmata_source.export_eval_auditum(rid, **{**opts, "include_audio": False}))
            archive = auditum.load_container(path)
            self.assertFalse(any(m["status"] == "embedded" for m in archive.manifest["media"]))
            contents = archive.manifest_raw + b"".join(archive.payloads.values())
            for key, encoded in capture.items():
                self.assertNotIn(key.encode(), contents)
                self.assertNotIn(encoded.encode(), contents)
                self.assertNotIn(base64.urlsafe_b64decode(encoded), contents)
            self.assertEqual(self.store.get(rid)["extensions"]["capture"], capture)

        check_metadata()
        sent = akousmata_source.export_eval_auditum(rid, **opts)
        grant = root / "grant.auditum"
        grant.write_bytes(sent)
        bundle = root / "unpacked"
        auditum.unpack(grant, bundle)
        summary = import_auditum(self.store, sent)["summary"]
        self.assertEqual(summary["media"][0]["status"], "embedded")
        auditum.append_layer(bundle, {
            "kind": "governance", "subtype": "media_release", "authority": "steward",
            "media_releases": [{
                "genesis_id": summary["genesis_id"], "media_sha256": digest, "audience": "research",
                "authorized_by": "steward", "basis": "withdrawn", "revoked": True,
            }],
        }, created_at="2020-01-02T00:00:00Z")
        withdrawal = auditum.pack(bundle, root / "withdrawal.auditum").read_bytes()
        import_auditum(self.store, withdrawal)
        check_metadata()
        with self.assertRaisesRegex(ValueError, "revoked"):
            akousmata_source.export_eval_auditum(rid, **opts)
        self.assertTrue(akousmata_source.export_eval_auditum(
            rid, **{**opts, "media_release_audience": "another-recipient"},
        ))

    def test_relation_targets_and_effective_removal(self):
        cid, pid = self.child["akousma_id"], self.parent["akousma_id"]
        with self.assertRaises(KeyError):
            akousmata_source.add_relation(cid, "compares_with", "unknown", store=self.store)
        with self.assertRaises(ValueError):
            akousmata_source.add_relation(cid, "compares_with", cid, store=self.store)
        self.assertFalse(self.store.list_overlays(cid))
        akousmata_source.add_relation(cid, "compares_with", pid, store=self.store)
        self.assertEqual(akousmata_source.related(pid, "compares_with", store=self.store), [
            {"type": "compares_with", "akousma_id": cid, "direction": "incoming"}
        ])
        self.assertFalse(akousmata_source.related(pid, "series_with", store=self.store))
        self.store.append_overlay(cid, kind="annotation", payload={"akousmata_curation": {
            "relation_remove": {"type": "compares_with", "target_akousma_id": pid}
        }})
        self.assertFalse(akousmata_source.related(pid, store=self.store))
        self.assertFalse(akousmata_source.related(cid, store=self.store))

    def test_no_governed_exporter_no_audio(self):
        with (
            patch.dict(sys.modules, {"akousmata_app.auditum_io": None}),
            self.assertRaises(akousmata_source.AkousmataUnavailable),
        ):
            akousmata_source.export_eval_auditum(
                self.child["akousma_id"], store=self.store, include_audio=True, media_release_audience="public",
            )

    @unittest.skipUnless(HAVE_GOVERNED_IO, "governed Auditum IO not available")
    def test_spectral_export_and_owner_local_denied(self):
        uri = self.store.put_audio(b"test audio", ext="wav")
        rec = akousma.new_akousma(
            audio={"asset_id": "spec", "uri": uri}, originating_app="oida",
            extensions={"oida.spectral": {"bundle_id": "missing"}},
        )
        rec["provenance"]["consent_status"] = "owned"
        rid = self.store.put(rec)
        with self.assertRaisesRegex(ValueError, "derivative grant"):
            akousmata_source.export_eval_auditum(
                rid, store=self.store, include_audio=True, media_release_audience="public",
            )
        with self.assertRaises(ValueError):
            akousmata_source.export_eval_auditum(rid, store=self.store, media_release_audience="owner_local")
        akousmata_source.write_eval(rid, {"location": {"label": "private-area"}}, store=self.store)
        raw = akousmata_source.export_eval_auditum(
            rid, store=self.store, target_projection="redacted", strip_audiences=[],
        )
        path = Path(self.tmp.name) / "public.auditum"
        path.write_bytes(raw)
        container = auditum.load_container(path)
        self.assertFalse(any(p.startswith(("media/", "disclosures/")) for p in container.payloads))
        self.assertNotIn(b"private-area", b"".join(container.payloads.values()))

    def test_write_eval_unknown_id(self):
        with self.assertRaises(KeyError):
            akousmata_source.write_eval("akm_missing", {"score": 0}, store=self.store)

    def test_reads_v11_enveloped_listening_and_summary(self):
        record = akousma.new_akousma(
            audio={"asset_id": "cap_2"},
            originating_app="oida",
            summary="harbor at dusk, machinery keynote",
            listening={
                "oida.signal": {
                    "contract": None,
                    "created_at": "2026-07-10T00:00:00Z",
                    "payload": {"caption": "low machinery tone with sparse calls"},
                }
            },
        )
        # top-level summary wins
        rec = akousmata_source.akousma_to_prompt_record(record)
        self.assertEqual(rec["prompt_text"], "harbor at dusk, machinery keynote")
        self.assertEqual(rec["summary"], "harbor at dusk, machinery keynote")
        # without the summary, the enveloped payload caption is unwrapped
        record.pop("summary")
        record["listening"]["oida.signal"].pop("contract")
        rec = akousmata_source.akousma_to_prompt_record(record)
        self.assertEqual(rec["prompt_text"], "low machinery tone with sparse calls")

    def test_relations_surface(self):
        sibling = akousma.new_akousma(
            audio={"asset_id": "cap_3", "content_hash": "sha256:samehash"},
            originating_app="oida",
            relations=[akousma.relation("series_with", self.parent["akousma_id"], "later take")],
        )
        self.store.put(sibling)
        rec = akousmata_source.akousma_to_prompt_record(sibling)
        self.assertEqual(rec["relations"], [
            {"type": "series_with", "target_akousma_id": self.parent["akousma_id"], "note": "later take"}
        ])
        incoming = akousmata_source.related(self.parent["akousma_id"], store=self.store)
        self.assertEqual(incoming, [
            {"type": "series_with", "akousma_id": sibling["akousma_id"], "direction": "incoming"}
        ])

    def test_add_relation_compares_with(self):
        cid = self.child["akousma_id"]
        pid = self.parent["akousma_id"]
        sha_before = self.store.record_sha256(cid)
        canonical_before = copy.deepcopy(self.store.get(cid))

        updated = akousmata_source.add_relation(
            cid, "compares_with", pid,
            note="evaluation batch pairing", store=self.store,
        )
        # Immutability: canonical stored record and digest MUST be unchanged
        self.assertEqual(self.store.record_sha256(cid), sha_before)
        self.assertEqual(self.store.get(cid), canonical_before)

        # Effective view, overlays, prompt record, and related() carry the relation
        effective = self.store.effective_record(cid)
        relations = effective["lineage"]["relations"]
        self.assertEqual(len(relations), 1)
        self.assertEqual(relations[0]["type"], "compares_with")
        self.assertEqual(relations[0]["target_akousma_id"], pid)
        self.assertEqual(updated["lineage"]["relations"], relations)
        self.assertEqual(len(self.store.list_overlays(cid, kind="relation")), 1)
        self.assertEqual(
            akousmata_source.related(cid, "compares_with", store=self.store),
            [{"type": "compares_with", "akousma_id": pid, "direction": "outgoing"}],
        )
        prompt = akousmata_source.akousma_to_prompt_record(effective)
        self.assertEqual(prompt["relations"][0]["type"], "compares_with")

        # Idempotent: adding the same link twice keeps one edge and one overlay
        akousmata_source.add_relation(cid, "compares_with", pid, store=self.store)
        self.assertEqual(len(self.store.effective_record(cid)["lineage"]["relations"]), 1)
        self.assertEqual(len(self.store.list_overlays(cid, kind="relation")), 1)
        self.assertEqual(self.store.record_sha256(cid), sha_before)

    def test_add_relation_and_export_unknown_id(self):
        with self.assertRaises(KeyError):
            akousmata_source.add_relation("akm_missing", "compares_with", self.parent["akousma_id"], store=self.store)
        with self.assertRaises(KeyError):
            akousmata_source.export_eval_auditum("akm_missing", store=self.store)

    def test_legacy_store_without_overlays_refuses_in_place_mutation(self):
        class LegacyStore:
            def __init__(self, rec):
                self._rec = copy.deepcopy(rec)
                self.put_called = False

            def get(self, akousma_id):
                return copy.deepcopy(self._rec) if akousma_id == self._rec["akousma_id"] else None

            def put(self, rec):
                self.put_called = True

        legacy = LegacyStore(self.child)
        with self.assertRaises(akousmata_source.AkousmataUnavailable):
            akousmata_source.write_eval(self.child["akousma_id"], {"score": 0.5}, store=legacy)
        with self.assertRaises(akousmata_source.AkousmataUnavailable):
            akousmata_source.add_relation(
                self.child["akousma_id"], "compares_with", self.parent["akousma_id"], store=legacy,
            )
        with self.assertRaises(akousmata_source.AkousmataUnavailable):
            akousmata_source.export_eval_auditum(self.child["akousma_id"], store=legacy)
        self.assertFalse(legacy.put_called)

    @unittest.skipUnless(HAVE_AUDITUM and HAVE_GOVERNED_IO, "governed Auditum IO not available")
    def test_export_eval_auditum_produces_verified_archive_with_overlays(self):
        cid = self.child["akousma_id"]
        pid = self.parent["akousma_id"]
        sha_before = self.store.record_sha256(cid)

        akousmata_source.write_eval(
            cid,
            {"suite": "disclosure_integrity", "score": 0.91},
            store=self.store,
        )
        akousmata_source.add_relation(
            cid, "compares_with", pid, note="batch comparison", store=self.store,
        )

        out_path = Path(self.tmp.name) / f"{cid}.auditum"
        written = akousmata_source.export_eval_auditum(
            cid,
            output_path=out_path,
            store=self.store,
            target_projection="full",
            include_audio=False,
        )
        self.assertEqual(written, out_path)
        self.assertTrue(out_path.is_file())

        report = auditum.verify(out_path, verify_signatures=False)
        self.assertTrue(report.ok, f"auditum.verify failed: {report}")
        self.assertIn(f"urn:sfl:akousma:{cid}", report.manifest["logical_ids"])

        # Inspect exported layers: genesis encounter + evaluation & relation annotation overlays
        unpacked = Path(self.tmp.name) / "unpacked.auditum.d"
        auditum.unpack(out_path, unpacked)
        layers = [
            json.loads(p.read_text("utf-8"))
            for p in sorted((unpacked / "layers" / "sha256").glob("*.json"))
        ]
        ann_types = [layer.get("annotation_type") for layer in layers if layer.get("kind") == "annotation"]
        self.assertIn("evaluation", ann_types)
        self.assertIn("relation", ann_types)

        # In-memory bytes mode also returns a verified, deterministic archive
        raw_bytes = akousmata_source.export_eval_auditum(
            cid, store=self.store, target_projection="full",
        )
        self.assertIsInstance(raw_bytes, bytes)
        self.assertEqual(raw_bytes, out_path.read_bytes())
        mem_path = Path(self.tmp.name) / f"{cid}-mem.auditum"
        mem_path.write_bytes(raw_bytes)
        report_mem = auditum.verify(mem_path, verify_signatures=False)
        self.assertTrue(report_mem.ok)

        with akousma.AkousmataStore(Path(self.tmp.name) / "restore") as target:
            import_auditum(target, raw_bytes, import_akousma=True)
            self.assertEqual(self.store.list_overlays(cid), target.list_overlays(cid))
            self.assertEqual(self.store.effective_record(cid), effective_record(target, cid))
            self.assertEqual(target.effective_record(cid), effective_record(target, cid))

        # Canonical stored record remained immutable throughout
        self.assertEqual(self.store.record_sha256(cid), sha_before)

    @unittest.skipUnless(HAVE_AUDITUM and HAVE_GOVERNED_IO, "governed Auditum IO not available")
    def test_draft2_subclip_relation_overlay_and_embedding_export(self):
        space = {
            "model": "clap-laion-htsat",
            "revision": "a" * 40,
            "preprocessing_sha256": "d" * 64,
            "dimensions": 4,
            "pooling": "mean",
            "metric": "cosine",
        }
        vec = [0.5, 0.5, 0.5, 0.5]
        rec = akousma.new_akousma(
            audio={"asset_id": "emb_eval_1", "duration_seconds": 5.0},
            originating_app="germ",
            summary="metallic resonance take",
            location={"lat": 6.2442, "lon": -75.5812, "label": "private-studio", "source": "gps"},
            extensions={"akousmata.app": {"embedding": {"space": space, "vector": vec}}},
        )
        rec["provenance"]["consent_status"] = "owned"
        rid = self.store.put(rec)
        pid = self.parent["akousma_id"]
        sha_before = self.store.record_sha256(rid)

        with self.assertRaises(ValueError):
            akousmata_source.add_relation(
                rid, "compares_with", pid, source_time_range_ms=[500.0, 100.0], store=self.store,
            )

        akousmata_source.add_relation(
            rid,
            "compares_with",
            pid,
            note="onset comparison",
            source_time_range_ms=[100.0, 2500.0],
            target_time_range_ms=[500.0, 2900.0],
            store=self.store,
        )
        # Idempotent retry with identical sub-clip ranges keeps a single overlay.
        akousmata_source.add_relation(
            rid,
            "compares_with",
            pid,
            note="duplicate note ignored",
            source_time_range_ms=[100.0, 2500.0],
            target_time_range_ms=[500.0, 2900.0],
            store=self.store,
        )
        self.assertEqual(len(self.store.list_overlays(rid, kind="relation")), 1)
        self.assertEqual(
            akousmata_source.related(rid, "compares_with", store=self.store),
            [{
                "type": "compares_with",
                "akousma_id": pid,
                "direction": "outgoing",
                "source_time_range_ms": [100.0, 2500.0],
                "target_time_range_ms": [500.0, 2900.0],
            }],
        )

        # Redacted governed export without approved_features strips private fields AND unapproved .f32 blobs,
        # while preserving the sub-clip relation ranges on the annotation layer.
        redacted_path = Path(self.tmp.name) / "redacted.auditum"
        akousmata_source.export_eval_auditum(
            rid, output_path=redacted_path, store=self.store, target_projection="redacted", include_audio=False,
        )
        self.assertTrue(auditum.verify(redacted_path, verify_signatures=False).ok)
        self.assertEqual(auditum.extract_embeddings(redacted_path), [])
        red_container = auditum.load_container(redacted_path)
        self.assertNotIn(b"private-studio", red_container.manifest_raw + b"".join(red_container.payloads.values()))
        rel_layers = [
            json.loads(red_container.payloads[p])
            for p, e in red_container.manifest["entries"].items()
            if e["role"] == "layer" and json.loads(red_container.payloads[p]).get("annotation_type") == "relation"
        ]
        self.assertEqual(len(rel_layers), 1)
        self.assertEqual(rel_layers[0]["relations"][0]["source_time_range_ms"], [100.0, 2500.0])
        self.assertEqual(rel_layers[0]["relations"][0]["target_time_range_ms"], [500.0, 2900.0])

        # With explicit host-approved embedding SHA-256, redacted export preserves the float32 vector
        # while still stripping private disclosures.
        ref, _, _ = auditum.build_embedding_feature(vec, space, reidentification_risk="medium")
        approved_path = Path(self.tmp.name) / "approved-emb.auditum"
        akousmata_source.export_eval_auditum(
            rid,
            output_path=approved_path,
            store=self.store,
            target_projection="redacted",
            include_audio=False,
            approved_features=[ref["sha256"]],
        )
        self.assertTrue(auditum.verify(approved_path, verify_signatures=False).ok)
        extracted = auditum.extract_embeddings(approved_path)
        self.assertEqual(len(extracted), 1)
        self.assertEqual(extracted[0].space, space)
        self.assertEqual(list(extracted[0].vector), vec)
        app_container = auditum.load_container(approved_path)
        self.assertNotIn(b"private-studio", app_container.manifest_raw + b"".join(app_container.payloads.values()))
        self.assertEqual(self.store.record_sha256(rid), sha_before)

    def test_related_omits_malformed_and_null_time_ranges_and_add_relation_rejects_them(self):
        cid, pid = self.child["akousma_id"], self.parent["akousma_id"]
        for bad_range in (
            [-1.0, 100.0],
            [500.0, 100.0],
            [True, 100.0],
            [0.0, False],
            [float("nan"), 100.0],
            [0.0, float("inf")],
            [0, 10**400],
            [10**400, 10**401],
            [100.0],
            [100.0, 200.0, 300.0],
            "100-200",
        ):
            with self.assertRaises(ValueError):
                akousmata_source.add_relation(
                    cid, "compares_with", pid, source_time_range_ms=bad_range, store=self.store,
                )
            with self.assertRaises(ValueError):
                akousmata_source.add_relation(
                    cid, "compares_with", pid, target_time_range_ms=bad_range, store=self.store,
                )
        self.assertFalse(self.store.list_overlays(cid))

        # Simulate malformed/null ranges already present in a stored record or overlay read path.
        malformed_relations = [
            {
                "type": "compares_with",
                "target_akousma_id": pid,
                "source_time_range_ms": None,
                "target_time_range_ms": None,
            },
            {
                "type": "series_with",
                "target_akousma_id": pid,
                "source_time_range_ms": [-10.0, 50.0],
                "target_time_range_ms": [500.0, 100.0],
            },
            {
                "type": "variant_of",
                "target_akousma_id": pid,
                "source_time_range_ms": [True, 200.0],
                "target_time_range_ms": [50.0, 250.0],
            },
            {
                "type": "recurs_with",
                "target_akousma_id": pid,
                "source_time_range_ms": [0, 10**400],
                "target_time_range_ms": [10**400, 10**401],
            },
        ]
        orig_effective = self.store.effective_record

        def fake_effective(akousma_id):
            rec = orig_effective(akousma_id)
            if rec is not None and akousma_id == cid:
                rec = copy.deepcopy(rec)
                rec.setdefault("lineage", {"parent_akousma_ids": []})["relations"] = copy.deepcopy(malformed_relations)
            return rec

        # Ensure the incoming scan considers cid as an overlay-modified source too.
        self.store.append_overlay(cid, kind="annotation", payload={"note": "trigger-overlay-scan"}, actor="algophony")
        with patch.object(self.store, "effective_record", side_effect=fake_effective):
            outgoing = akousmata_source.related(cid, store=self.store)
            incoming = akousmata_source.related(pid, store=self.store)
        self.assertEqual(
            outgoing,
            [
                {"type": "compares_with", "akousma_id": pid, "direction": "outgoing"},
                {"type": "series_with", "akousma_id": pid, "direction": "outgoing"},
                {
                    "type": "variant_of",
                    "akousma_id": pid,
                    "direction": "outgoing",
                    "target_time_range_ms": [50.0, 250.0],
                },
                {"type": "recurs_with", "akousma_id": pid, "direction": "outgoing"},
            ],
        )
        self.assertEqual(
            incoming,
            [
                {"type": "compares_with", "akousma_id": cid, "direction": "incoming"},
                {"type": "series_with", "akousma_id": cid, "direction": "incoming"},
                {
                    "type": "variant_of",
                    "akousma_id": cid,
                    "direction": "incoming",
                    "target_time_range_ms": [50.0, 250.0],
                },
                {"type": "recurs_with", "akousma_id": cid, "direction": "incoming"},
            ],
        )

    @unittest.skipUnless(HAVE_AUDITUM and HAVE_GOVERNED_IO, "governed Auditum IO not available")
    def test_export_eval_auditum_strips_inline_wav_when_include_audio_false(self):
        import wave

        buf = io.BytesIO()
        with wave.open(buf, "wb") as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)
            wf.setframerate(8000)
            wf.writeframes(bytes((i % 251) for i in range(640)))
        wav_bytes = buf.getvalue()
        wav_b64 = base64.b64encode(wav_bytes).decode("ascii")

        rec = akousma.new_akousma(
            audio={
                "asset_id": "inline_wav_clip",
                "uri": self.store.put_audio(wav_bytes, ext="wav"),
                "content_hash": "sha256:" + hashlib.sha256(wav_bytes).hexdigest(),
            },
            originating_app="oida",
            summary="inline wav guard",
            extensions={"capture": {"wav_base64": wav_b64, "inline_blob": "data:audio/wav;base64," + wav_b64}},
        )
        rec["provenance"]["consent_status"] = "owned"
        rid = self.store.put(rec)
        akousmata_source.write_eval(rid, {"suite": "audio_hygiene", "score": 1.0}, store=self.store)

        out = Path(self.tmp.name) / "no-inline-wav.auditum"
        akousmata_source.export_eval_auditum(
            rid, output_path=out, store=self.store, target_projection="redacted", include_audio=False,
        )
        self.assertTrue(auditum.verify(out, verify_signatures=False).ok)
        container = auditum.load_container(out)
        self.assertFalse(any(m["status"] == "embedded" for m in container.manifest["media"]))
        all_bytes = container.manifest_raw + b"".join(container.payloads.values())
        self.assertNotIn(b"RIFF", all_bytes)
        self.assertNotIn(wav_bytes, all_bytes)
        self.assertNotIn(wav_b64.encode("ascii"), all_bytes)

    @unittest.skipUnless(HAVE_AUDITUM and HAVE_GOVERNED_IO, "governed Auditum IO not available")
    def test_export_eval_auditum_defaults_to_redacted_with_private_location(self):
        rec = akousma.new_akousma(
            audio={"asset_id": "loc_clip_1", "duration_seconds": 6.0},
            originating_app="oida",
            summary="river bend at dusk",
            location={"lat": 6.2442, "lon": -75.5812, "label": "secret-field-site", "source": "gps"},
        )
        rec["provenance"]["consent_status"] = "owned"
        rid = self.store.put(rec)
        sha_before = self.store.record_sha256(rid)
        akousmata_source.write_eval(rid, {"suite": "spatial_eval", "score": 0.88}, store=self.store)

        # Calling export_eval_auditum(rid) with default arguments succeeds on a
        # record carrying private location by projecting to "redacted".
        raw_bytes = akousmata_source.export_eval_auditum(rid, store=self.store)
        self.assertIsInstance(raw_bytes, bytes)
        out_path = Path(self.tmp.name) / "default-redacted.auditum"
        out_path.write_bytes(raw_bytes)
        report = auditum.verify(out_path, verify_signatures=False)
        self.assertTrue(report.ok, f"auditum.verify failed: {report}")
        self.assertEqual(report.manifest["projection"], "redacted")

        container = auditum.load_container(out_path)
        self.assertFalse(any(p.startswith("disclosures/") for p in container.payloads))
        all_bytes = container.manifest_raw + b"".join(container.payloads.values())
        self.assertNotIn(b"secret-field-site", all_bytes)
        eval_layers = [
            json.loads(container.payloads[p])
            for p, e in container.manifest["entries"].items()
            if e["role"] == "layer" and json.loads(container.payloads[p]).get("annotation_type") == "evaluation"
        ]
        self.assertEqual(len(eval_layers), 1)
        self.assertEqual(self.store.record_sha256(rid), sha_before)

    @unittest.skipUnless(HAVE_AUDITUM and HAVE_GOVERNED_IO, "governed Auditum IO not available")
    def test_cli_export_auditum(self):
        audio_bytes = b"cli audio payload"
        uri = self.store.put_audio(audio_bytes, ext="wav")
        rec = akousma.new_akousma(
            audio={
                "asset_id": "cli_clip_1",
                "uri": uri,
                "content_hash": "sha256:" + hashlib.sha256(audio_bytes).hexdigest(),
                "duration_seconds": 2.0,
            },
            originating_app="oida",
            summary="cli export encounter",
            location={"lat": 6.2442, "lon": -75.5812, "label": "cli-private-site", "source": "gps"},
        )
        rec["provenance"]["consent_status"] = "owned"
        rid = self.store.put(rec)
        akousmata_source.write_eval(rid, {"suite": "cli_suite", "score": 0.95}, store=self.store)

        out_path = Path(self.tmp.name) / "cli-redacted.auditum"
        with patch.dict(os.environ, {"AKOUSMATA_PATH": self.tmp.name}):
            stdout = io.StringIO()
            stderr = io.StringIO()
            with redirect_stdout(stdout), redirect_stderr(stderr):
                code = akousmata_source.main(["--export-auditum", rid, "--output", str(out_path)])
            self.assertEqual(code, 0, stderr.getvalue())
            meta = json.loads(stdout.getvalue())
            self.assertEqual(meta["akousma_id"], rid)
            self.assertEqual(meta["output"], str(out_path))
            self.assertEqual(meta["projection"], "redacted")
            self.assertFalse(meta["include_audio"])
            self.assertTrue(out_path.is_file())
            self.assertEqual(meta["bytes"], out_path.stat().st_size)

            report = auditum.verify(out_path, verify_signatures=False)
            self.assertTrue(report.ok)
            self.assertEqual(report.manifest["projection"], "redacted")
            container = auditum.load_container(out_path)
            all_bytes = container.manifest_raw + b"".join(container.payloads.values())
            self.assertNotIn(b"cli-private-site", all_bytes)
            self.assertFalse(any(m["status"] == "embedded" for m in container.manifest["media"]))

            # --include-audio without --audience fails cleanly with exit code 1
            err_buf = io.StringIO()
            with redirect_stdout(io.StringIO()), redirect_stderr(err_buf):
                bad_code = akousmata_source.main([
                    "--export-auditum", rid,
                    "--output", str(Path(self.tmp.name) / "no-aud.auditum"),
                    "--include-audio",
                ])
            self.assertEqual(bad_code, 1)
            self.assertIn("audience", err_buf.getvalue().lower())

            # --include-audio with explicit --audience succeeds and embeds audio
            audio_out = Path(self.tmp.name) / "cli-audio.auditum"
            stdout_aud = io.StringIO()
            stderr_aud = io.StringIO()
            with redirect_stdout(stdout_aud), redirect_stderr(stderr_aud):
                aud_code = akousmata_source.main([
                    "--export-auditum", rid,
                    "--output", str(audio_out),
                    "--projection", "redacted",
                    "--include-audio",
                    "--audience", "research",
                ])
            self.assertEqual(aud_code, 0, stderr_aud.getvalue())
            aud_report = auditum.verify(audio_out, verify_signatures=False)
            self.assertTrue(aud_report.ok)
            self.assertTrue(any(m["status"] == "embedded" for m in aud_report.manifest["media"]))

            # Explicit --projection full works on a disclosure-free record
            full_out = Path(self.tmp.name) / "cli-full.auditum"
            stdout_full = io.StringIO()
            with redirect_stdout(stdout_full), redirect_stderr(io.StringIO()):
                full_code = akousmata_source.main([
                    "--export-auditum", self.child["akousma_id"],
                    "--output", str(full_out),
                    "--projection", "full",
                ])
            self.assertEqual(full_code, 0)
            self.assertEqual(auditum.verify(full_out, verify_signatures=False).manifest["projection"], "full")

            # Omitting --output defaults to <AKOUSMA_ID>.auditum in current directory
            prev_cwd = os.getcwd()
            try:
                os.chdir(self.tmp.name)
                stdout_def = io.StringIO()
                with redirect_stdout(stdout_def), redirect_stderr(io.StringIO()):
                    def_code = akousmata_source.main(["--export-auditum", rid])
                self.assertEqual(def_code, 0)
                def_meta = json.loads(stdout_def.getvalue())
                default_out = Path(self.tmp.name) / f"{rid}.auditum"
                self.assertEqual(Path(def_meta["output"]).resolve(), default_out.resolve())
                self.assertTrue(default_out.is_file())
                self.assertTrue(auditum.verify(default_out, verify_signatures=False).ok)
            finally:
                os.chdir(prev_cwd)

            # Missing record returns exit code 1 cleanly
            miss_err = io.StringIO()
            with redirect_stdout(io.StringIO()), redirect_stderr(miss_err):
                miss_code = akousmata_source.main([
                    "--export-auditum", "akm_does_not_exist",
                    "--output", str(Path(self.tmp.name) / "missing.auditum"),
                ])
            self.assertEqual(miss_code, 1)

            # --projection thin is rejected by CLI (cannot invoke thin export without resolvers)
            thin_err = io.StringIO()
            with (
                redirect_stdout(io.StringIO()),
                redirect_stderr(thin_err),
                self.assertRaises(SystemExit) as thin_ctx,
            ):
                akousmata_source.main([
                    "--export-auditum", rid,
                    "--output", str(Path(self.tmp.name) / "thin.auditum"),
                    "--projection", "thin",
                ])
            self.assertEqual(thin_ctx.exception.code, 2)
            self.assertIn("invalid choice: 'thin'", thin_err.getvalue())

            # Existing file (FileExistsError) and existing directory (IsADirectoryError) return exit code 1
            exists_err = io.StringIO()
            with redirect_stdout(io.StringIO()), redirect_stderr(exists_err):
                exists_code = akousmata_source.main([
                    "--export-auditum", rid,
                    "--output", str(out_path),
                ])
            self.assertEqual(exists_code, 1)
            self.assertIn("error:", exists_err.getvalue())

            dir_out = Path(self.tmp.name) / "existing-dir.auditum"
            dir_out.mkdir()
            dir_err = io.StringIO()
            with redirect_stdout(io.StringIO()), redirect_stderr(dir_err):
                dir_code = akousmata_source.main([
                    "--export-auditum", rid,
                    "--output", str(dir_out),
                ])
            self.assertEqual(dir_code, 1)
            self.assertIn("error:", dir_err.getvalue())

    @unittest.skipUnless(HAVE_AUDITUM and HAVE_GOVERNED_IO, "governed Auditum IO not available")
    def test_export_eval_auditum_full_without_audio_sanitizes_duration_absence(self):
        from datetime import UTC, datetime

        rec = akousma.new_akousma(
            audio={"asset_id": "dur_full_1", "duration_seconds": 8.0},
            originating_app="oida",
            summary="disclosure-free duration-bearing take",
        )
        rec["provenance"]["consent_status"] = "owned"
        rid = self.store.put(rec)
        sha_before = self.store.record_sha256(rid)
        akousmata_source.write_eval(rid, {"suite": "full_absence", "score": 0.93}, store=self.store)

        out_path = Path(self.tmp.name) / "full-duration-sanitized.auditum"
        written = akousmata_source.export_eval_auditum(
            rid,
            output_path=out_path,
            store=self.store,
            target_projection="full",
            include_audio=False,
        )
        self.assertEqual(written, out_path)
        self.assertTrue(out_path.is_file())

        report = auditum.verify(out_path, verify_signatures=False)
        self.assertTrue(report.ok, f"auditum.verify failed: {report}")
        self.assertEqual(report.manifest["projection"], "full")
        self.assertEqual(
            report.manifest["media"],
            [{"absence_kind": "refused", "attributed_to": "oida", "id": "m0", "status": "withheld"}],
        )

        # Must pass auditum.authorize_export() with NO approved_absence_metadata waiver.
        ctx = {
            "destination_audience": "public",
            "evaluation_time": datetime.now(UTC).isoformat().replace("+00:00", "Z"),
            "public_fields_reviewed": True,
            "reviewed_profiles": ["org.sonicfieldlabs.akousma/1"],
        }
        self.assertTrue(auditum.authorize_export(out_path, ctx))

        # Bytes mode matches file output deterministically and restores losslessly with duration intact.
        raw_bytes = akousmata_source.export_eval_auditum(
            rid, store=self.store, target_projection="full", include_audio=False,
        )
        self.assertEqual(raw_bytes, out_path.read_bytes())
        with akousma.AkousmataStore(Path(self.tmp.name) / "restore-full-dur") as target:
            import_auditum(target, raw_bytes, import_akousma=True)
            self.assertEqual(target.get(rid)["audio"]["duration_seconds"], 8.0)
            self.assertEqual(target.effective_record(rid), effective_record(self.store, rid))
        self.assertEqual(self.store.record_sha256(rid), sha_before)

    def test_find_by_hash_and_verify(self):
        first = akousma.new_akousma(
            audio={"asset_id": "h1", "content_hash": "sha256:dupe"}, originating_app="oida",
        )
        second = akousma.new_akousma(
            audio={"asset_id": "h2", "content_hash": "sha256:dupe"}, originating_app="germ",
        )
        self.store.put(first)
        self.store.put(second)
        found = akousmata_source.find_by_hash("sha256:dupe", store=self.store)
        self.assertEqual({r["akousma_id"] for r in found}, {first["akousma_id"], second["akousma_id"]})
        report = akousmata_source.verify_store(store=self.store)
        self.assertIn("dangling_parents", report)

    def test_query_filters_v02(self):
        tagged = akousma.new_akousma(
            audio={"asset_id": "t1"}, originating_app="algophony", tags=["eval-batch"],
        )
        self.store.put(tagged)
        found = akousmata_source.load_akousmata(tag="eval-batch", store=self.store)
        self.assertEqual([r["akousma_id"] for r in found], [tagged["akousma_id"]])


if __name__ == "__main__":
    unittest.main()
