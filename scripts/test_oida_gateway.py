#!/usr/bin/env python3
"""Contract tests for Algophony's explicit Oída gateway projections."""
from __future__ import annotations

import json
import os
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT))

from workers.oida_gateway import algophony_patch, server_url  # noqa: E402


def fixture() -> dict:
    event_id = "evt_algophony"
    session_id = "earworm_session_algophony"
    provenance_id = "prov_algophony"
    return {
        "contract": "oida/gateway/v0.5",
        "perception_path": "oida_owned",
        "listening_event": {
            "id": event_id,
            "created_at": "2026-07-10T12:00:00Z",
            "aggregate": {"title": "Generated harbor", "short_summary": "A synthetic harbor texture."},
            "routes": [{"route_id": "basic-listener", "structured": {"route_preset": "deep"}}],
            "raw_audio_policy": "external_ref",
        },
        "perception_report": {"apparatus": {"substrate": "hybrid_agent_stack", "known_blind_spots": []}},
        "command_output": {
            "akouo_version": "0.9",
            "claim_summary": {
                "heard": [],
                "measured": [],
                "inferred": [{"statement": "The model reports a low hum.", "confidence": "medium", "basis": "model", "source": "model"}],
                "interpreted": [],
                "speculative": [],
                "undetermined": [],
            },
            "routing_plan": None,
            "outputs": [{"apparatus": {"substrate": "hybrid_agent_stack", "known_blind_spots": []}}],
        },
        "earworm": {
            "protocol": "earworm",
            "version": "0.6.1",
            "persistence": "session_only",
            "session": {
                "session_id": session_id,
                "policy": {"mode": "ephemeral", "local_only": True, "redaction": {"sensitive_fields": [], "agent_safe_omissions": []}},
                "assets": [{"asset_id": "asset_algophony", "type": "audio", "uri": "/private/generated.wav", "duration_seconds": 3.0, "sample_rate": 48000, "channels": 2, "provenance_id": provenance_id}],
                "provenance": [{"provenance_id": provenance_id, "source_type": "generated", "provider": "oida", "consent_status": "owned", "usage_constraints": ["local_only"]}],
                "events": [
                    {
                        "event_id": "packet_algophony",
                        "type": "signal.packet.ingested",
                        "time": {"wall_clock": "2026-07-10T12:00:00Z"},
                        "source": {"actor": "system"},
                        "payload": {
                            "packet_id": "packet_algophony",
                            "signal_type": "audio",
                            "asset_ref": "asset_algophony",
                            "time_range": {"start": 0, "end": 3, "unit": "seconds"},
                            "context_refs": [event_id],
                            "provenance_id": provenance_id,
                            "tags": ["algophony"],
                        },
                        "parent_event_ids": [],
                        "provenance_id": provenance_id,
                        "event_hash": "abc",
                    }
                ],
            },
        },
        "trace": None,
    }


class OidaGatewayTests(unittest.TestCase):
    def test_summary_omissions_remain_unknown_and_retained_ids_are_preserved(self):
        import jsonschema

        schema = json.loads((REPO_ROOT / "schemas/oida-gateway.schema.json").read_text())
        result = {
            "contract": "oida/gateway/v0.6", "outcome": "listened", "response_mode": "summary",
            "listening_event": {"id": "evt1", "aggregate": {"title": "Pulse"},
                                "routes": [{"route_id": "signal-health"}]},
        }
        projected = algophony_patch(result)
        gateway = projected["oida_gateway"]
        jsonschema.validate(gateway, schema)
        for field in ("route_preset", "raw_audio_policy", "memory_persistence", "perception_path"):
            self.assertIsNone(gateway[field])
        self.assertIsNone(projected["earworm_trace"])
        self.assertIsNone(projected["akouo_contract_version"])
        result.update(trace_id="trace-1", memory_status="saved")
        result["listening_event"].update(route_preset="deep", segment={"metadata": {"raw_audio_policy": "temp"}})
        gateway = algophony_patch(result)["oida_gateway"]
        jsonschema.validate(gateway, schema)
        self.assertEqual(gateway["route_preset"], "deep")
        self.assertEqual(gateway["raw_audio_policy"], "temp")
        self.assertEqual(gateway["memory_persistence"], "remembered")
        self.assertEqual(gateway["akousmata_trace_id"], "trace-1")
        result.update(trace_id=None, memory_status="withheld", trace={})
        gateway = algophony_patch(result)["oida_gateway"]
        self.assertIsNone(gateway["memory_persistence"])
        self.assertEqual(gateway["memory_status"], "withheld")

    def test_references_and_unrecognized_results_are_not_listenings(self):
        for change in (
            {"contract": None}, {"contract": []}, {"contract": "oida/gateway/v0.99"},
            {"outcome": "withheld"}, {"outcome": "unknown"},
            {"listening_event": {"id": "evt1", "representation": "retained_reference"}},
            {"listening_event": {"id": "evt1"}}, {"trace": {"id": "t", "listeningEventId": "other"}},
        ):
            with self.subTest(change=change), self.assertRaises(ValueError):
                algophony_patch({**fixture(), **change})

    def test_inline_readings_show_actual_route_and_need_owner_permission_for_reports(self):
        from workers.oida_gateway import apply_to_report

        for representation in ("summary", "bounded_excerpt"):
            result = fixture()
            result["listening_event"].update(
                representation=representation, routes=[],
                listening_plan={"requested_preset": "auto", "resolved_preset": "music"},
            )
            gateway = algophony_patch(result)["oida_gateway"]
            self.assertEqual((gateway["requested_preset"], gateway["route_preset"]), ("auto", "music"))
            for change in ({}, {"retention_allowed": False}, {"retention_allowed": 1}):
                with self.assertRaises(ValueError):
                    apply_to_report({}, {**result, **change})
            result["retention_allowed"] = True
            self.assertTrue(apply_to_report({}, result)["oida_gateway"]["retention_allowed"])

    def test_full_gateway_request_never_asks_to_save_incognito(self):
        from workers.oida_gateway import listen_audio
        with patch("workers.oida_gateway._post") as post:
            listen_audio("synthetic.wav", privacy_mode="incognito", remember=True)
        request = post.call_args.args[1]
        self.assertEqual(request["route_preset"], "deep")
        self.assertEqual(request["response_mode"], "full")
        self.assertFalse(request["remember"])

    def test_patch_is_schema_valid_and_omits_private_paths(self):
        try:
            import jsonschema
            from referencing import Registry, Resource
            from referencing.jsonschema import DRAFT202012
        except ModuleNotFoundError:
            self.skipTest("jsonschema/referencing not installed")
        patch = algophony_patch(fixture())
        resources = []
        schemas = {}
        for path in (REPO_ROOT / "schemas").glob("*.schema.json"):
            schema = json.loads(path.read_text(encoding="utf-8"))
            schemas[path.name] = schema
            resource = Resource.from_contents(schema, default_specification=DRAFT202012)
            resources.append((path.name, resource))
            if schema.get("$id"):
                resources.append((schema["$id"], resource))
        registry = Registry().with_resources(resources)
        jsonschema.Draft202012Validator(schemas["oida-gateway.schema.json"], registry=registry).validate(patch["oida_gateway"])
        jsonschema.Draft202012Validator(schemas["earworm-trace.schema.json"], registry=registry).validate(patch["earworm_trace"])
        self.assertNotIn("/private/generated.wav", json.dumps(patch))
        self.assertEqual(patch["oida_gateway"]["memory_persistence"], "session_only")
        self.assertEqual(patch["earworm_trace"]["retention_policy"]["retention_class"], "session")

    def test_remembered_result_carries_trace_id(self):
        result = fixture()
        result["trace"] = {"id": "trace_algophony"}
        result["earworm"]["session"]["policy"]["mode"] = "project_lifetime"
        patch = algophony_patch(result)
        self.assertEqual(patch["oida_gateway"]["akousmata_trace_id"], "trace_algophony")
        self.assertEqual(patch["oida_gateway"]["memory_persistence"], "remembered")
        self.assertEqual(patch["earworm_trace"]["retention_policy"]["retention_class"], "project")
        result["earworm"]["session"].pop("policy")
        policy = algophony_patch(result)["earworm_trace"]["retention_policy"]
        self.assertEqual(policy["retention_class"], "unknown")
        self.assertIsNone(policy["local_only"])
        self.assertIsNone(policy["deletion_supported"])

    def test_wrong_contract_is_rejected(self):
        result = fixture()
        result["contract"] = "oida/gateway/v0.1"
        with self.assertRaises(ValueError):
            algophony_patch(result)

    def test_modern_result_retains_actual_contract_and_original_claims(self):
        import copy
        result = fixture()
        result["contract"] = "oida/gateway/v0.6"
        before = copy.deepcopy(result)
        projected = algophony_patch(result)
        self.assertEqual(projected["oida_gateway"]["contract"], result["contract"])
        self.assertEqual(projected["claim_taxonomy"], result["command_output"]["claim_summary"])
        self.assertEqual(projected["akouo_contract_version"], "akouo/v0.9")
        self.assertEqual(result, before)
        import jsonschema
        schema = json.loads((REPO_ROOT / "schemas/oida-gateway.schema.json").read_text())
        jsonschema.validate(projected["oida_gateway"], schema)

    def test_refusal_and_absent_event_never_become_a_listening_trace(self):
        for event in [None, {}, {"id": ""}]:
            result = fixture()
            result.update(contract="oida/gateway/v0.6", outcome="refused", listening_event=event)
            with self.assertRaisesRegex(ValueError, "no admitted listening event"):
                algophony_patch(result)
        result = fixture()
        result["listening_event"] = None
        with self.assertRaisesRegex(ValueError, "no admitted listening event"):
            algophony_patch(result)

    def test_lifecycle_event_references_survive_the_compact_projection(self):
        import jsonschema
        result = fixture()
        result["contract"] = "oida/gateway/v0.6"
        kinds = ["listening.disagreement.recorded", "listening.action.proposed",
                 "listening.action.authorized", "listening.action.refused",
                 "listening.action.executed", "listening.revision.created", "memory.forgotten"]
        for index, kind in enumerate(kinds):
            result["earworm"]["session"]["events"].append(dict(
                event_id=f"fixture-lifecycle-{index}", type=kind,
                source={"actor": "system"}, time={"wall_clock": "2026-10-21T00:00:00Z"}))
        trace = algophony_patch(result)["earworm_trace"]
        schema = json.loads((REPO_ROOT / "schemas/earworm-trace.schema.json").read_text())
        jsonschema.validate(trace, schema)
        self.assertEqual([event["type"] for event in trace["event_chain"]][-len(kinds):], kinds)
        trace["event_chain"][-1]["type"] = "unknown.event"
        with self.assertRaises(jsonschema.ValidationError):
            jsonschema.validate(trace, schema)

    def test_gateway_url_rejects_non_http_schemes(self):
        with patch.dict(os.environ, {"ALGOPHONY_OIDA_URL": "file:///private/store"}):
            with self.assertRaisesRegex(ValueError, "http"):
                server_url()

    def test_workspace_headers_passthrough_and_conflict(self):
        from http.server import BaseHTTPRequestHandler, HTTPServer
        import threading
        from workers.oida_gateway import _workspace_headers

        clean_env = {
            k: v
            for k, v in os.environ.items()
            if not k.startswith(("KHIPU_WORKSPACE_", "TELAR_WORKSPACE_", "LISTENINGSTACK_WORKSPACE_"))
        }
        with patch.dict(os.environ, clean_env, clear=True):
            self.assertEqual(_workspace_headers("http://127.0.0.1:1"), {})

        with patch.dict(
            os.environ,
            {**clean_env, "KHIPU_WORKSPACE_ID": "ws_a", "LISTENINGSTACK_WORKSPACE_ID": "ws_b"},
            clear=True,
        ):
            with self.assertRaisesRegex(ValueError, "conflicts with legacy"):
                _workspace_headers("http://127.0.0.1:1")

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                body = json.dumps(
                    {
                        "contract": "centaur/owner-identity/v1",
                        "owner": "oida",
                        "workspace_id": "ws_khipu_1",
                        "generation": "gen_1",
                        "binding": "b" * 64,
                    }
                ).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *_args):
                pass

        with HTTPServer(("127.0.0.1", 0), Handler) as srv:
            thread = threading.Thread(target=srv.serve_forever, daemon=True)
            thread.start()
            try:
                with patch.dict(
                    os.environ,
                    {**clean_env, "KHIPU_WORKSPACE_ID": "ws_khipu_1", "KHIPU_WORKSPACE_GENERATION": "gen_1"},
                    clear=True,
                ):
                    headers = _workspace_headers(f"http://127.0.0.1:{srv.server_port}")
                    self.assertEqual(headers["X-Khipu-Workspace"], "ws_khipu_1")
                    self.assertEqual(headers["X-Khipu-Generation"], "gen_1")
                    self.assertEqual(headers["X-Khipu-Binding"], "b" * 64)
                    self.assertEqual(headers["X-Centaur-Workspace"], "ws_khipu_1")
            finally:
                srv.shutdown()
                thread.join(timeout=2)


if __name__ == "__main__":
    unittest.main()
