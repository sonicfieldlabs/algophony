"""Explicit Oída v0.5/v0.6 gateway projection for listening and evaluation."""
from __future__ import annotations

import copy
import json
import os
from pathlib import Path
from typing import Any
from urllib import request
from urllib.parse import urlparse

OIDA_GATEWAY_CONTRACT = "oida/gateway/v0.5"
SUPPORTED_GATEWAY_CONTRACTS = frozenset({OIDA_GATEWAY_CONTRACT, "oida/gateway/v0.6"})


def server_url() -> str:
    value = os.getenv("ALGOPHONY_OIDA_URL", os.getenv("OIDA_SERVER_URL", "http://127.0.0.1:8765")).rstrip("/")
    parsed = urlparse(value)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        raise ValueError("Oída gateway URL must be an http:// or https:// URL")
    return value


def listen_audio(
    path: str | Path,
    *,
    route_preset: str = "deep",
    remember: bool = False,
    privacy_mode: str = "session",
    tags: list[str] | None = None,
) -> dict[str, Any]:
    """Run an actual generated/recorded file through the unified gateway."""
    return _post(
        "/gateway/listen",
        {
            "path": str(Path(path).expanduser().resolve()),
            "route_preset": route_preset,
            "response_mode": "full",
            "remember": remember and privacy_mode != "incognito",
            "privacy_mode": privacy_mode,
            "raw_audio_policy": "not_stored" if privacy_mode == "incognito" else "external_ref",
            "ephemeral_delivery": privacy_mode == "incognito",
            "tags": tags or ["algophony"],
        },
    )


def harness_host(
    perception: dict[str, Any],
    *,
    route_preset: str = "deep",
    remember: bool = False,
) -> dict[str, Any]:
    """Use a host audio model while retaining Oída routing/provenance/memory."""
    return _post(
        "/gateway/harness",
        {
            "perception": perception,
            "route_preset": route_preset,
            "remember": remember,
            "privacy_mode": "session",
            "raw_audio_policy": "not_stored",
        },
    )


def _label(value: Any) -> str | None:
    return value.strip() if isinstance(value, str) and value.strip() else None


def algophony_patch(result: dict[str, Any]) -> dict[str, Any]:
    """Translate one gateway result into optional Algophony report fields."""
    if not isinstance(result.get("contract"), str) or result["contract"] not in SUPPORTED_GATEWAY_CONTRACTS:
        raise ValueError(f"unsupported Oída gateway contract: {result.get('contract')!r}")
    event = result.get("listening_event") if isinstance(result.get("listening_event"), dict) else {}
    if (
        result.get("outcome", "listened") != "listened"
        or result.get("status", "complete") not in ("complete", "partial")
        or not _label(event.get("id"))
        or event.get("representation") not in (None, "summary", "bounded_excerpt")
        or not isinstance(event.get("aggregate"), dict)
        or not event["aggregate"]
    ):
        raise ValueError("Oída returned no admitted listening event; retain the refusal separately")
    command = result.get("command_output") if isinstance(result.get("command_output"), dict) else {}
    perception = result.get("perception_report") if isinstance(result.get("perception_report"), dict) else {}
    earworm = result.get("earworm") if isinstance(result.get("earworm"), dict) else {}
    trace = result.get("trace") if isinstance(result.get("trace"), dict) else {}
    outputs = command.get("outputs") if isinstance(command.get("outputs"), list) else []
    first_output = outputs[0] if outputs and isinstance(outputs[0], dict) else {}
    routes = event.get("routes") if isinstance(event.get("routes"), list) else []
    plan = event.get("listening_plan") if isinstance(event.get("listening_plan"), dict) else {}
    route_preset = _label(plan.get("resolved_preset")) or _label(event.get("route_preset")) or _label(result.get("route_preset"))
    for route in routes:
        if isinstance(route, dict) and isinstance(route.get("structured"), dict):
            route_preset = route_preset or _label(route["structured"].get("route_preset"))
    segment = event.get("segment") if isinstance(event.get("segment"), dict) else {}
    metadata = segment.get("metadata") if isinstance(segment.get("metadata"), dict) else {}
    raw_policy = _label(event.get("raw_audio_policy")) or _label(metadata.get("raw_audio_policy"))
    memory = event.get("memory") if isinstance(event.get("memory"), dict) else {}
    trace_id = _label(result.get("trace_id")) or _label(trace.get("id")) or _label(memory.get("saved_trace_id"))
    if trace.get("listeningEventId", event["id"]) != event["id"]:
        raise ValueError("Oída trace belongs to another listening event")
    memory_status = _label(result.get("memory_status"))
    persistence = None
    record_id = _label(result.get("akousma_id")) or _label(memory.get("akousma_id"))
    if trace_id or record_id or memory_status == "saved":
        persistence = "remembered"
    elif earworm.get("persistence") == "session_only":
        persistence = "session_only"
    version = _label(command.get("akouo_version"))
    session = earworm.get("session") if isinstance(earworm.get("session"), dict) else {}
    return {
        "claim_taxonomy": copy.deepcopy(command.get("claim_summary") or _empty_claims()),
        "akouo_routing_plan": copy.deepcopy(command.get("routing_plan")),
        "akouo_mode_outputs": copy.deepcopy(outputs),
        "akouo_contract_version": f"akouo/v{version}" if version else None,
        "earworm_trace": _compact_earworm(earworm, persistence=persistence, event=event) if session else None,
        "oida_gateway": {
            "contract": result["contract"],
            "perception_path": _label(result.get("perception_path")),
            "listening_event_id": event["id"],
            "route_preset": route_preset,
            "requested_preset": _label(plan.get("requested_preset")),
            "retention_allowed": result.get("retention_allowed") if isinstance(result.get("retention_allowed"), bool) else None,
            "earworm_session_id": session.get("session_id"),
            "akousmata_trace_id": trace_id,
            "akousma_id": record_id,
            "apparatus": copy.deepcopy(first_output.get("apparatus") or perception.get("apparatus") or event.get("apparatus") or {}),
            "host": copy.deepcopy(perception.get("host")) if isinstance(perception.get("host"), dict) else None,
            "raw_audio_policy": raw_policy,
            "memory_persistence": persistence,
            "memory_status": memory_status,
        },
    }


def apply_to_report(report: dict[str, Any], result: dict[str, Any]) -> dict[str, Any]:
    """Return a copy of an Algophony report with real gateway fields attached."""
    patch = algophony_patch(result)
    if (
        result.get("retention_allowed") is not True
        or result["listening_event"].get("privacy_mode") == "incognito"
        or result.get("memory_status") == "withheld"
    ):
        raise ValueError("Oída did not authorize attaching this listening to a report")
    updated = copy.deepcopy(report)
    updated.update(patch)
    return updated


def _compact_earworm(earworm: dict[str, Any], *, persistence: str | None, event: dict[str, Any]) -> dict[str, Any]:
    session = earworm.get("session") if isinstance(earworm.get("session"), dict) else {}
    session_id = session.get("session_id")
    events = session.get("events") if isinstance(session.get("events"), list) else []
    assets = session.get("assets") if isinstance(session.get("assets"), list) else []
    provenance = session.get("provenance") if isinstance(session.get("provenance"), list) else []
    policy = session.get("policy") if isinstance(session.get("policy"), dict) else {}
    retention_class = "unknown"
    if persistence == "session_only":
        retention_class = "session"
    elif policy.get("mode") == "project_lifetime":
        retention_class = "project"
    elif policy.get("mode") == "ephemeral":
        retention_class = "ephemeral"

    event_chain = []
    signal_packets = []
    for item in events:
        if not isinstance(item, dict):
            continue
        source = item.get("source") if isinstance(item.get("source"), dict) else {}
        time_block = item.get("time") if isinstance(item.get("time"), dict) else {}
        payload = item.get("payload") if isinstance(item.get("payload"), dict) else {}
        event_chain.append(
            {
                "event_id": str(item.get("event_id") or "unknown-event"),
                "type": str(item.get("type") or "analysis.frame"),
                "actor": str(source.get("actor") or "agent"),
                "wall_clock": str(time_block.get("wall_clock") or event.get("created_at") or "unknown"),
                "parent_event_ids": [str(value) for value in item.get("parent_event_ids") or []],
                **({"provenance_id": str(item["provenance_id"])} if item.get("provenance_id") else {}),
                **({"event_hash": str(item["event_hash"])} if item.get("event_hash") else {}),
            }
        )
        if item.get("type") == "signal.packet.ingested":
            time_range = payload.get("time_range") if isinstance(payload.get("time_range"), dict) else {}
            signal_packets.append(
                {
                    "packet_id": str(payload.get("packet_id") or item.get("event_id") or "packet"),
                    "signal_type": "audio",
                    **({"asset_ref": str(payload["asset_ref"])} if payload.get("asset_ref") else {}),
                    **({"segment_id": str(payload["segment_id"])} if payload.get("segment_id") else {}),
                    "time_range": {
                        "start": float(time_range.get("start") or 0),
                        "end": float(time_range.get("end") or 0),
                        "unit": str(time_range.get("unit") or "seconds"),
                    },
                    "context_refs": [str(value) for value in payload.get("context_refs") or []],
                    **({"provenance_id": str(payload["provenance_id"])} if payload.get("provenance_id") else {}),
                    "tags": [str(value) for value in payload.get("tags") or []],
                }
            )

    asset_refs = []
    for asset in assets:
        if not isinstance(asset, dict) or not asset.get("asset_id"):
            continue
        clean = {key: copy.deepcopy(value) for key, value in asset.items() if key in {"asset_id", "type", "duration_seconds", "sample_rate", "channels", "provenance_id"}}
        if isinstance(clean.get("sample_rate"), int) and clean["sample_rate"] < 1:
            clean.pop("sample_rate")
        if isinstance(clean.get("channels"), int) and clean["channels"] < 1:
            clean.pop("channels")
        asset_refs.append(clean)

    provenance_refs = []
    for item in provenance:
        if not isinstance(item, dict) or not item.get("provenance_id"):
            continue
        provenance_refs.append(
            {
                "provenance_id": str(item["provenance_id"]),
                "source_type": str(item.get("source_type") or "unknown"),
                **({"provider": str(item["provider"])} if item.get("provider") else {}),
                **({"model_id": str(item["model_id"])} if item.get("model_id") else {}),
                **({"asset_hash": str(item["asset_hash"])} if item.get("asset_hash") else {}),
                "consent_status": str(item.get("consent_status") or "unknown"),
                "usage_constraints": [str(value) for value in item.get("usage_constraints") or []],
            }
        )

    consent = provenance_refs[0]["consent_status"] if provenance_refs else "unknown"
    aggregate = event.get("aggregate") if isinstance(event.get("aggregate"), dict) else {}
    bundle_id = f"bundle_{session_id or event.get('id') or 'oida'}"
    return {
        "trace_status": "active" if session_id else "unknown",
        "session_id": str(session_id) if session_id else None,
        "app_id": "algophony.oida",
        "akousmata_operations": [],
        "event_chain": event_chain,
        "asset_refs": asset_refs,
        "provenance_refs": provenance_refs,
        "signal_packets": signal_packets,
        "context_bundle_refs": [
            {
                "bundle_id": bundle_id,
                "selector": {"listening_event_id": event.get("id"), "agent_safe": True},
                "summary": str(aggregate.get("short_summary") or aggregate.get("title") or "Oída listening context"),
                "event_ids": [item["event_id"] for item in event_chain],
                "asset_ids": [item["asset_id"] for item in asset_refs],
                "provenance_ids": [item["provenance_id"] for item in provenance_refs],
            }
        ],
        "retention_policy": {
            "retention_class": retention_class,
            "consent_status": consent,
            "local_only": policy.get("local_only") if isinstance(policy.get("local_only"), bool) else None,
            "deletion_supported": policy.get("deletion_supported") if isinstance(policy.get("deletion_supported"), bool) else None,
            "expires_at": _label(policy.get("expires_at")),
        },
        "notes": [
            "A listening event alone does not confirm durable memory.",
            "Raw local paths are omitted from the Algophony trace reference.",
        ],
    }


def _compat_env(canonical: str, *legacy: str) -> str | None:
    current = os.getenv(canonical)
    source = canonical
    for name in legacy:
        former = os.getenv(name)
        if former is None:
            continue
        if current is None:
            current, source = former, name
        elif current != former:
            raise ValueError(f"{source} conflicts with legacy {name}")
    return current


class _NoRedirect(request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def _workspace_headers(base_url: str, *, timeout: int = 5) -> dict[str, str]:
    ws_id = _compat_env("KHIPU_WORKSPACE_ID", "TELAR_WORKSPACE_ID", "LISTENINGSTACK_WORKSPACE_ID")
    generation = _compat_env(
        "KHIPU_WORKSPACE_GENERATION",
        "TELAR_WORKSPACE_GENERATION",
        "LISTENINGSTACK_WORKSPACE_GENERATION",
    )
    if not ws_id or not generation:
        return {}
    req = request.Request(f"{base_url.rstrip('/')}/owner/identity", method="GET")
    opener = request.build_opener(request.ProxyHandler({}), _NoRedirect())
    with opener.open(req, timeout=timeout) as response:
        raw = response.read(16385)
    if len(raw) > 16384:
        raise RuntimeError("Oída owner identity response is too large")
    identity = json.loads(raw.decode("utf-8"))
    if (
        not isinstance(identity, dict)
        or identity.get("contract") != "centaur/owner-identity/v1"
        or identity.get("owner") != "oida"
        or identity.get("workspace_id") != ws_id
        or identity.get("generation") != generation
        or not isinstance(identity.get("binding"), str)
    ):
        raise RuntimeError("Oída workspace binding does not match environment")
    binding = identity["binding"]
    return {
        "X-Khipu-Workspace": ws_id,
        "X-Khipu-Generation": generation,
        "X-Khipu-Binding": binding,
        "X-Centaur-Workspace": ws_id,
        "X-Centaur-Generation": generation,
        "X-Centaur-Binding": binding,
    }


def _post(endpoint: str, payload: dict[str, Any], *, timeout: int = 600) -> dict[str, Any]:
    base = server_url()
    url = f"{base}/{endpoint.lstrip('/')}"
    headers = {"Content-Type": "application/json", **_workspace_headers(base)}
    token = os.getenv("OIDA_AUTH_TOKEN")
    if token:
        headers["Authorization"] = f"Bearer {token}"
    req = request.Request(url, data=json.dumps(payload).encode("utf-8"), headers=headers, method="POST")
    # server_url() rejects every scheme except HTTP(S) before this request is built.
    with request.urlopen(req, timeout=timeout) as response:  # nosemgrep: python.lang.security.audit.dynamic-urllib-use-detected.dynamic-urllib-use-detected
        value = json.loads(response.read().decode("utf-8"))
    if not isinstance(value, dict):
        raise RuntimeError("Oída gateway returned a non-object response")
    return value


def _empty_claims() -> dict[str, list[Any]]:
    return {category: [] for category in ("heard", "measured", "inferred", "interpreted", "speculative", "undetermined")}


__all__ = ["OIDA_GATEWAY_CONTRACT", "SUPPORTED_GATEWAY_CONTRACTS", "algophony_patch", "apply_to_report", "harness_host", "listen_audio", "server_url"]
