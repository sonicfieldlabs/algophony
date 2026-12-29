"""Akousmata source: batch access to the shared Sonic Field sonic-memory store.

The Listening Stack's shared store (the *akousmata*; see the earworm repo's
``akousma_spec_v1.md``) holds one memory record per sound across oída (listening),
germ (generation), and Algophony (evaluation). This module is Algophony's batch
surface over that store:

- ``load_akousmata(...)``            — query records for evaluation/organization runs
  (spec v1.1 stores add tag/text/since/until filters)
- ``akousma_to_prompt_record(...)``  — convert a record into an Algophony prompt/eval
  input, carrying summary, relations, consent, pipeline effects, spec v1.2
  ``location`` (where the sound was heard) and ``capture`` (past/future
  direction + window seconds), spec v1.6 ``subject``, ``schema_version``, and
  ``auditum`` metadata, and a schema-conformant ``earworm_trace`` bridge; reads
  raw (v1.0), enveloped (v1.1 ``{contract, created_at, summary, payload}``),
  and Oída ``oida.listen`` / ``oida.human`` listening entries
- ``write_eval(...)``                — append evaluation results as a non-destructive
  ``evaluation`` overlay (surfaced via ``effective_record()["extensions"]["algophony.eval"]``
  without rewriting the stored canonical record)
- ``ancestry(...)``                  — what's behind a sound (causal lineage ids)
- ``related(...)`` / ``add_relation(...)`` — typed kinship links (variants,
  recurrences, series, ``compares_with`` appended as a non-destructive ``relation``
  overlay, with optional sub-clip millisecond ranges)
- ``export_eval_auditum(...)``       — export an encounter plus its additive evaluation
  and relation overlays as a verified portable ``.auditum`` archive (defaulting
  to ``target_projection="redacted"``; also exposed via ``--export-auditum``)
- ``find_by_hash(...)``              — recurrence/dedupe lookup by audio content hash
- ``verify_store(...)``              — integrity report; absence is information

Use an overlay-capable Earworm checkout (``akousma >= 0.12.0``) for writes::

    pip install -e ../earworm/packages/py-akousma

Portable exports also require Akousmata's governed Auditum exporter
(``akousmata >= 0.11.0`` and ``auditum >= 0.2.0``).

The dependency is optional: without it, calls raise ``AkousmataUnavailable`` and the
rest of Algophony is unaffected. The store uses the platform application-data
directory by default and honors ``$AKOUSMATA_PATH``.
"""

from __future__ import annotations

import argparse
import json
import math
import re
import shutil
import sys
import tempfile
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any


class AkousmataUnavailable(RuntimeError):
    """The optional ``akousma`` reference package is not installed."""


def _akousma():
    try:
        import akousma
    except ModuleNotFoundError as exc:  # pragma: no cover - environment-dependent
        raise AkousmataUnavailable(
            "the 'akousma' package is not installed; "
            "install it from the earworm repository's packages/py-akousma directory"
        ) from exc
    return akousma


def open_store(root: str | None = None):
    """Open the shared akousmata store (defaults to $AKOUSMATA_PATH)."""
    return _akousma().AkousmataStore(root) if root else _akousma().AkousmataStore()


def _effective(store, record: dict[str, Any]) -> dict[str, Any]:
    """Return the overlay-folded effective view when supported, leaving canonical storage untouched."""
    if hasattr(store, "effective_record") and "akousma_id" in record:
        eff = store.effective_record(record["akousma_id"])
        if eff is not None:
            return eff
    return record


def load_akousmata(
    *,
    originating_app: str | None = None,
    source_type: str | None = None,
    origin: str | None = None,
    tag: str | None = None,
    text: str | None = None,
    since: str | None = None,
    until: str | None = None,
    limit: int = 500,
    store=None,
) -> list[dict[str, Any]]:
    """Query records from the shared store for a batch run. The tag/text/
    since/until filters require py-akousma >= 0.2 and are ignored (with the
    base filters still applied) on older stores. When py-akousma >= 0.12 is
    available, returned records reflect append-only overlays via
    ``effective_record()`` while canonical stored records remain immutable."""
    owns = store is None
    store = store or open_store()
    try:
        if hasattr(store, "effective_record") and (tag is not None or text is not None):
            # Page after folding: a changed tag or evaluation can introduce a
            # match that the canonical text index cannot find.
            found = []
            offset = 0
            while limit < 0 or len(found) < limit:
                rows = store.query(
                    originating_app=originating_app, source_type=source_type, origin=origin,
                    since=since, until=until, offset=offset, limit=200,
                )
                for base in rows:
                    record = _effective(store, base)
                    if tag is not None and tag not in record.get("tags", []):
                        continue
                    if text is not None and text.casefold() not in json.dumps(record, ensure_ascii=False).casefold():
                        continue
                    found.append(record)
                    if len(found) == limit:
                        break
                if len(rows) < 200:
                    break
                offset += len(rows)
            return found
        try:
            records = store.query(
                originating_app=originating_app,
                source_type=source_type,
                origin=origin,
                tag=tag,
                text=text,
                since=since,
                until=until,
                limit=limit,
            )
        except TypeError:
            # pre-v0.2 store: fall back to the base filters
            records = store.query(
                originating_app=originating_app,
                source_type=source_type,
                origin=origin,
                limit=limit,
            )
        return [_effective(store, r) for r in records]
    finally:
        if owns:
            store.close()


def _entry_payload(block: dict[str, Any]) -> dict[str, Any]:
    """Unwrap the akousma spec v1.1 listening envelope
    (``{contract?, created_at, summary?, payload}``); raw pre-v1.1 entries
    pass through unchanged."""
    payload = block.get("payload")
    if isinstance(payload, dict) and ("created_at" in block or "contract" in block):
        return payload
    return block


_AUDITUM_LISTENER_TYPES = (
    "human",
    "agent",
    "hybrid",
    "community",
    "institution",
    "sensor",
    "habitat",
    "other_animal",
    "ensemble",
    "other",
)
_PRECAPTURE_STOP_GATES = frozenset({"input", "capture"})
_PRECAPTURE_STOP_OUTCOMES = frozenset({"pause", "defer", "abstain", "refuse", "withhold"})


def _listening_text(record: dict[str, Any]) -> str:
    summary = record.get("summary")
    if isinstance(summary, str) and summary.strip():
        return summary.strip()
    listening = record.get("listening") or {}
    for namespace in ("akouo.describe", "oida.listen", "oida.human", "oida.moss", "oida.signal"):
        block = listening.get(namespace)
        if isinstance(block, dict):
            envelope_summary = block.get("summary")
            if isinstance(envelope_summary, str) and envelope_summary.strip() and "payload" in block:
                return envelope_summary.strip()
            payload = _entry_payload(block)
            for key in ("summary", "caption", "description", "text", "note", "title"):
                value = payload.get(key)
                if isinstance(value, str) and value.strip():
                    return value.strip()
    prompt = (record.get("lineage") or {}).get("prompt")
    if isinstance(prompt, str) and prompt.strip():
        return prompt.strip()
    subject = record.get("subject")
    if isinstance(subject, str) and subject.strip():
        return subject.strip()
    return ", ".join(str(t) for t in record.get("tags") or [])


def _auditum_metadata(record: dict[str, Any]) -> dict[str, Any] | None:
    """Summarize spec v1.6 ``auditum`` metadata without relabelling listener types."""
    auditum_block = record.get("auditum")
    if not isinstance(auditum_block, dict):
        return None
    listenings = auditum_block.get("listenings")
    valid_listenings = listenings if isinstance(listenings, list) else []
    present_types = {
        item.get("listener_type")
        for item in valid_listenings
        if isinstance(item, dict) and item.get("listener_type") in _AUDITUM_LISTENER_TYPES
    }
    ordered_types = [t for t in _AUDITUM_LISTENER_TYPES if t in present_types]

    decisions = auditum_block.get("route_decisions")
    has_precapture_stop = isinstance(decisions, list) and any(
        isinstance(item, dict)
        and item.get("gate") in _PRECAPTURE_STOP_GATES
        and item.get("outcome") in _PRECAPTURE_STOP_OUTCOMES
        for item in decisions
    )

    if not isinstance(listenings, list):
        rec_class = "legacy"
    elif not valid_listenings:
        rec_class = "decision_only" if has_precapture_stop else "legacy"
    elif any(
        not isinstance(item, dict) or item.get("listener_type") not in _AUDITUM_LISTENER_TYPES
        for item in valid_listenings
    ):
        rec_class = "legacy"
    elif present_types == {"human"}:
        rec_class = "human"
    elif present_types == {"agent"}:
        rec_class = "agent"
    elif present_types and present_types.issubset({"human", "agent", "hybrid"}):
        rec_class = "hybrid"
    else:
        rec_class = "plural_other"

    meta: dict[str, Any] = {
        "record_class": rec_class,
        "listener_types": ordered_types,
    }
    if len(ordered_types) == 1:
        meta["listener_type"] = ordered_types[0]
    contract = auditum_block.get("contract")
    if isinstance(contract, str) and contract.strip():
        meta["contract"] = contract.strip()
    if isinstance(decisions, list):
        meta["route_decision_count"] = len(decisions)
    absences = auditum_block.get("honest_absences")
    if isinstance(absences, list):
        meta["honest_absence_count"] = len(absences)
    disagreements = auditum_block.get("disagreements")
    if isinstance(disagreements, list):
        meta["disagreement_count"] = len(disagreements)
    revision = auditum_block.get("revision")
    if isinstance(revision, dict):
        revises = revision.get("revises_akousma_id")
        if isinstance(revises, str) and revises.strip():
            meta["revises_akousma_id"] = revises.strip()
    return meta


_PROVENANCE_SOURCE_TYPES = {"generated", "recorded", "imported", "cloned", "designed", "unknown"}
_PROVENANCE_CONSENT_STATUSES = {"owned", "licensed", "public_domain", "unknown", "restricted"}
_PRIVATE_URI_PREFIXES = ("/Users/", "/home/")


def _is_private_local_uri(uri: str) -> bool:
    if uri.startswith(_PRIVATE_URI_PREFIXES):
        return True
    return len(uri) >= 3 and uri[1:3] == ":\\"


def _finite_non_negative_float(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    try:
        out = float(value)
    except (OverflowError, ValueError, TypeError):
        return None
    return out if math.isfinite(out) and out >= 0.0 else None


def build_earworm_trace(record: dict[str, Any]) -> dict[str, Any]:
    """A compact, schema-conformant ``earworm_trace`` bridge for one akousma."""
    provenance = record.get("provenance") or {}
    audio = record.get("audio") or {}
    lineage = record.get("lineage") or {}
    consent = provenance.get("consent_status") or "unknown"
    retention_consent = consent if consent in (*_PROVENANCE_CONSENT_STATUSES, "not_applicable") else "unknown"
    prov_consent = consent if consent in _PROVENANCE_CONSENT_STATUSES else "unknown"
    wall_clock = str(
        record.get("created_at")
        or record.get("updated_at")
        or time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    )

    event_chain: list[dict[str, Any]] = []
    for raw_ev in lineage.get("event_ids") or []:
        if isinstance(raw_ev, dict) and raw_ev.get("event_id"):
            event_chain.append(raw_ev)
        elif raw_ev:
            event_chain.append(
                {
                    "event_id": str(raw_ev),
                    "type": "akousmata.operation.applied",
                    "actor": "system",
                    "wall_clock": wall_clock,
                    "parent_event_ids": [],
                }
            )

    asset_refs: list[dict[str, Any]] = []
    if audio.get("asset_id"):
        asset_entry: dict[str, Any] = {
            "asset_id": str(audio["asset_id"]),
            "type": "audio",
        }
        uri = audio.get("uri")
        if isinstance(uri, str) and uri and not _is_private_local_uri(uri):
            asset_entry["uri"] = uri
        duration = _finite_non_negative_float(audio.get("duration_seconds"))
        if duration is not None:
            asset_entry["duration_seconds"] = duration
        sample_rate = audio.get("sample_rate")
        if isinstance(sample_rate, int) and not isinstance(sample_rate, bool) and sample_rate >= 1:
            asset_entry["sample_rate"] = sample_rate
        channels = audio.get("channels")
        if isinstance(channels, int) and not isinstance(channels, bool) and channels >= 1:
            asset_entry["channels"] = channels
        if provenance.get("provenance_id"):
            asset_entry["provenance_id"] = str(provenance["provenance_id"])
        asset_refs.append(asset_entry)

    provenance_refs: list[dict[str, Any]] = []
    if provenance.get("provenance_id"):
        raw_source_type = str(provenance.get("source_type") or "unknown")
        prov_entry: dict[str, Any] = {
            "provenance_id": str(provenance["provenance_id"]),
            "source_type": raw_source_type if raw_source_type in _PROVENANCE_SOURCE_TYPES else "unknown",
            "consent_status": prov_consent,
            "usage_constraints": [],
        }
        if provenance.get("originating_app"):
            prov_entry["provider"] = str(provenance["originating_app"])
        if lineage.get("model"):
            prov_entry["model_id"] = str(lineage["model"])
        if audio.get("content_hash"):
            prov_entry["asset_hash"] = str(audio["content_hash"])
        provenance_refs.append(prov_entry)

    return {
        "trace_status": "active",
        "session_id": record.get("session_id") or None,
        "app_id": f"{provenance.get('originating_app', 'unknown')}.akousmata",
        "akousmata_operations": ["remember"],
        "event_chain": event_chain,
        "asset_refs": asset_refs,
        "provenance_refs": provenance_refs,
        "signal_packets": [],
        "context_bundle_refs": [],
        "retention_policy": {
            "retention_class": "project",
            "consent_status": retention_consent,
            "local_only": True,
            "deletion_supported": True,
        },
        "notes": [f"bridged from akousma {record.get('akousma_id', '?')}"],
    }


def akousma_to_prompt_record(record: dict[str, Any]) -> dict[str, Any]:
    """Convert one akousma into an Algophony prompt/eval input record.

    Raises ``KeyError`` on a record without ``akousma_id`` — such a record is
    not an akousma at all, and skipping it silently would hide store damage.
    """
    if "akousma_id" not in record:
        raise KeyError("record has no akousma_id — not an akousma record")
    audio = record.get("audio") or {}
    provenance = record.get("provenance") or {}
    lineage = record.get("lineage") or {}
    location = record.get("location") if isinstance(record.get("location"), dict) else None
    capture = record.get("capture") if isinstance(record.get("capture"), dict) else None
    out = {
        "prompt_id": record["akousma_id"],
        "prompt_text": _listening_text(record),
        "summary": record.get("summary"),
        "category": (record.get("tags") or ["uncategorized"])[0],
        "duration_target": _finite_non_negative_float(audio.get("duration_seconds")),
        "audio_uri": audio.get("uri"),
        "content_hash": audio.get("content_hash"),
        "originating_app": provenance.get("originating_app"),
        "origin": provenance.get("origin"),
        "consent_status": provenance.get("consent_status"),
        "pipeline_effects": list(provenance.get("pipeline_effects") or []),
        "parent_akousma_ids": list(lineage.get("parent_akousma_ids") or []),
        "relations": [dict(rel) for rel in lineage.get("relations") or []],
        "generation_model": lineage.get("model"),
        "earworm_trace": build_earworm_trace(record),
    }
    # Spec v1.2 optional blocks, carried when present. location is
    # consent-scoped — it feeds local organization/evaluation only and is
    # stripped by the navigator's open-research exports, never shipped.
    if location is not None:
        out["location"] = dict(location)
    if capture is not None:
        out["capture"] = dict(capture)
        if capture.get("direction"):
            out["capture_direction"] = capture.get("direction")
    # Spec v1.3: under which ethics the record was listened. Identity and
    # attributed absence only — evaluation must never reconstruct or score
    # what a covenant withheld.
    covenant = record.get("covenant") if isinstance(record.get("covenant"), dict) else None
    if covenant is not None:
        out["covenant"] = dict(covenant)
        if covenant.get("id"):
            out["covenant_id"] = covenant.get("id")
    # Spec v1.6+: schema_version, decision/listening-only subject, and lossless
    # auditum metadata (record_class, listener_types / listener_type, counts).
    schema_version = record.get("schema_version")
    if isinstance(schema_version, str) and schema_version.strip():
        out["schema_version"] = schema_version.strip()
    subject = record.get("subject")
    if isinstance(subject, str) and subject.strip():
        out["subject"] = subject.strip()
    auditum_meta = _auditum_metadata(record)
    if auditum_meta is not None:
        out["auditum"] = auditum_meta
        out["record_class"] = auditum_meta["record_class"]
        if "listener_type" in auditum_meta:
            out["listener_type"] = auditum_meta["listener_type"]
    return out


def ancestry(akousma_id: str, *, store=None) -> list[str]:
    """Everything behind a sound: ancestor akousma ids, nearest first."""
    owns = store is None
    store = store or open_store()
    try:
        return store.ancestors(akousma_id)
    finally:
        if owns:
            store.close()


def _evaluation_json(payload: dict[str, Any]) -> str:
    # Python equality conflates true with 1 and false with 0, including
    # inside lists and objects. Compare the serialized JSON values instead.
    return json.dumps(payload, sort_keys=True, separators=(",", ":"), allow_nan=False)


def write_eval(akousma_id: str, payload: dict[str, Any], *, store=None) -> dict[str, Any]:
    """Append evaluation results as a non-destructive ``evaluation`` overlay
    surfaced under ``effective_record()["extensions"]["algophony.eval"]``.

    Repeating the current evaluation preserves its original timestamp and
    overlay. A changed result appends a new evaluation, even if an older
    result was identical. Requires py-akousma >= 0.12
    with ``append_overlay`` / ``effective_record``.
    """
    owns = store is None
    store = store or open_store()
    try:
        if not hasattr(store, "append_overlay") or not hasattr(store, "effective_record"):
            raise AkousmataUnavailable(
                "py-akousma >= 0.12 (with append_overlay) is required for non-destructive evaluation overlays"
            )
        current = store.effective_record(akousma_id)
        if current is None:
            raise KeyError(f"akousma not found: {akousma_id}")
        previous = (current.get("extensions") or {}).get("algophony.eval")
        values = {k: v for k, v in payload.items() if k != "evaluated_at"}
        if isinstance(previous, dict) and "evaluated_at" in previous:
            prior_values = {k: v for k, v in previous.items() if k != "evaluated_at"}
            if _evaluation_json(prior_values) == _evaluation_json(values):
                return current
        stamped = {
            **values,
            "evaluated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        }
        store.append_overlay(
            akousma_id,
            kind="evaluation",
            payload={"namespace": "algophony.eval", "value": stamped},
            actor="algophony",
        )
        effective = store.effective_record(akousma_id)
        if effective is None:  # pragma: no cover - defensive
            raise KeyError(f"akousma not found: {akousma_id}")
        return effective
    finally:
        if owns:
            store.close()


def _coerce_valid_time_range_ms(value: Any) -> list[float] | None:
    if not isinstance(value, (list, tuple)) or len(value) != 2:
        return None
    s = _finite_non_negative_float(value[0])
    e = _finite_non_negative_float(value[1])
    if s is None or e is None or s > e:
        return None
    return [s, e]


def _validate_time_range_ms(name: str, value: list[float] | tuple[float, float] | None) -> list[float] | None:
    if value is None:
        return None
    parsed = _coerce_valid_time_range_ms(value)
    if parsed is None:
        raise ValueError(f"{name} must be a [start_ms, end_ms] pair of non-negative finite numbers with start <= end")
    return parsed


def related(akousma_id: str, rel_type: str | None = None, *, store=None) -> list[dict[str, Any]]:
    """Typed kinship links (spec v1.1 relations + append-only relation overlays)
    around a record, both directions. Empty on pre-v0.2 stores."""
    owns = store is None
    store = store or open_store()
    try:
        if not hasattr(store, "related"):
            return []
        if not hasattr(store, "effective_record"):
            return list(store.related(akousma_id, rel_type))
        if store.get(akousma_id) is None:
            return []
        # The base relation index has no overlay-only incoming edges. Rebuild
        # both directions for modified sources and keep untouched indexed links.
        sources = {akousma_id}
        sources.update(row[0] for row in store.conn.execute(
            "SELECT DISTINCT target_akousma_id FROM record_overlays"
        ))
        edges = [
            edge for edge in store.related(akousma_id, rel_type)
            if edge["direction"] == "incoming" and edge["akousma_id"] not in sources
        ]
        for source in sorted(sources):
            record = store.effective_record(source)
            if record is None:
                continue
            for rel in (record.get("lineage") or {}).get("relations") or []:
                kind, target = rel.get("type"), rel.get("target_akousma_id")
                if not kind or not target or (rel_type is not None and rel_type != kind):
                    continue
                if source == akousma_id:
                    edge: dict[str, Any] = {"type": kind, "akousma_id": target, "direction": "outgoing"}
                elif target == akousma_id:
                    edge = {"type": kind, "akousma_id": source, "direction": "incoming"}
                else:
                    continue
                for rng_key in ("source_time_range_ms", "target_time_range_ms"):
                    valid_range = _coerce_valid_time_range_ms(rel.get(rng_key))
                    if valid_range is not None:
                        edge[rng_key] = valid_range
                edges.append(edge)
        return edges
    finally:
        if owns:
            store.close()


def add_relation(
    akousma_id: str,
    rel_type: str,
    target_akousma_id: str,
    note: str | None = None,
    *,
    source_time_range_ms: list[float] | tuple[float, float] | None = None,
    target_time_range_ms: list[float] | tuple[float, float] | None = None,
    store=None,
) -> dict[str, Any]:
    """Append a typed kinship link as a non-destructive ``relation`` overlay
    (e.g. ``compares_with`` between the members of an evaluation batch,
    optionally scoped to sub-clip millisecond ranges for Auditum v1.0-draft2).

    Both records must exist and be distinct. Retrying the same type, target,
    and time ranges preserves the original note. Requires py-akousma >= 0.12.
    """
    src_range = _validate_time_range_ms("source_time_range_ms", source_time_range_ms)
    tgt_range = _validate_time_range_ms("target_time_range_ms", target_time_range_ms)
    lib = _akousma()
    if not hasattr(lib, "relation"):
        raise AkousmataUnavailable("py-akousma >= 0.2 is required for typed relations")
    owns = store is None
    store = store or open_store()
    try:
        if not hasattr(store, "append_overlay") or not hasattr(store, "effective_record"):
            raise AkousmataUnavailable(
                "py-akousma >= 0.12 (with append_overlay) is required for non-destructive relation overlays"
            )
        if store.get(akousma_id) is None:
            raise KeyError(f"akousma not found: {akousma_id}")
        if target_akousma_id == akousma_id:
            raise ValueError("A relation requires two distinct records")
        if store.get(target_akousma_id) is None:
            raise KeyError(f"relation target not found: {target_akousma_id}")
        effective = store.effective_record(akousma_id)
        if effective is None:  # pragma: no cover - defensive
            raise KeyError(f"akousma not found: {akousma_id}")
        relations = (effective.get("lineage") or {}).get("relations") or []
        if not any(
            rel.get("target_akousma_id") == target_akousma_id
            and rel.get("type") == rel_type
            and _coerce_valid_time_range_ms(rel.get("source_time_range_ms")) == src_range
            and _coerce_valid_time_range_ms(rel.get("target_time_range_ms")) == tgt_range
            for rel in relations
        ):
            rel_obj = lib.relation(rel_type, target_akousma_id, note)
            if src_range is not None:
                rel_obj["source_time_range_ms"] = src_range
            if tgt_range is not None:
                rel_obj["target_time_range_ms"] = tgt_range
            store.append_overlay(
                akousma_id,
                kind="relation",
                payload={"relation": rel_obj},
                actor="algophony",
            )
            effective = store.effective_record(akousma_id)
            if effective is None:  # pragma: no cover - defensive
                raise KeyError(f"akousma not found: {akousma_id}")
        return effective
    finally:
        if owns:
            store.close()


_SANITIZED_ABSENCE_KEYS = frozenset({"id", "status", "absence_kind", "attributed_to"})


class _FullAbsenceExportProxy:
    """Forward governed export while transiently allowing absence metadata prior to sanitization."""

    def __init__(self, store: Any):
        self._store = store

    def __getattr__(self, name: str) -> Any:
        return getattr(self._store, name)

    def export_record_as_auditum(
        self,
        akousma_id: str,
        output_path: Path | str | None = None,
        **kwargs: Any,
    ):
        ctx = dict(kwargs.get("export_context") or {})
        approved = list(ctx.get("approved_absence_metadata") or [])
        if "m0" not in approved:
            approved.append("m0")
        ctx["approved_absence_metadata"] = approved
        kwargs["export_context"] = ctx
        return self._store.export_record_as_auditum(akousma_id, output_path=output_path, **kwargs)


def _sanitize_full_withheld_media(
    raw_bytes: bytes,
    output_path: str | Path | None,
    *,
    audience: str,
    approved_features: list[str] | None,
) -> Path | bytes:
    """Strip unsanitized absence fields from non-embedded media entries on full+no-audio exports."""
    import auditum
    from auditum.jcs import canonicalize_bytes

    auth_ctx: dict[str, Any] = {
        "destination_audience": audience,
        "evaluation_time": datetime.now(UTC).isoformat().replace("+00:00", "Z"),
        "public_fields_reviewed": True,
        "reviewed_profiles": ["org.sonicfieldlabs.akousma/1"],
    }
    if approved_features is not None:
        auth_ctx["approved_feature"] = approved_features

    with tempfile.TemporaryDirectory(prefix="algophony-auditum-") as tmp_dir:
        tmp_root = Path(tmp_dir)
        in_archive = tmp_root / "in.auditum"
        in_archive.write_bytes(raw_bytes)
        work_dir = tmp_root / "unpacked.auditum.d"
        auditum.unpack(in_archive, work_dir)
        manifest_path = work_dir / "manifest.json"
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        changed = False
        sanitized_media = []
        for entry in manifest.get("media") or []:
            if isinstance(entry, dict) and entry.get("status") not in ("embedded", "external"):
                cleaned = {k: v for k, v in entry.items() if k in _SANITIZED_ABSENCE_KEYS}
                if cleaned != entry:
                    changed = True
                sanitized_media.append(cleaned)
            else:
                sanitized_media.append(entry)
        if changed:
            manifest["media"] = sanitized_media
            manifest_path.write_bytes(canonicalize_bytes(manifest))

        auditum.verify(work_dir, verify_signatures=False).raise_if_invalid()
        auditum.authorize_export(work_dir, auth_ctx)

        if output_path is None:
            if not changed:
                return raw_bytes
            out_tmp = tmp_root / "out.auditum"
            auditum.pack(work_dir, out_tmp, overwrite=True)
            return out_tmp.read_bytes()

        dst = Path(output_path)
        if dst.suffix == ".auditum":
            if dst.is_dir():
                raise IsADirectoryError(f"Output path is a directory: {dst}")
            if dst.exists():
                raise FileExistsError(f"Destination bundle already exists: {dst}")
            if not changed:
                dst.parent.mkdir(parents=True, exist_ok=True)
                with dst.open("xb") as fp:
                    fp.write(raw_bytes)
                return dst
            try:
                return auditum.pack(work_dir, dst, overwrite=False)
            except auditum.AuditumError as exc:
                if getattr(exc, "code", None) == "AUDITUM_E_TARGET_EXISTS":
                    raise FileExistsError(f"Destination bundle already exists: {dst}") from exc
                raise

        if dst.exists():
            raise FileExistsError(f"Destination bundle already exists: {dst}")
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copytree(work_dir, dst, symlinks=False)
        return dst


def export_eval_auditum(
    akousma_id: str,
    output_path: str | Path | None = None,
    *,
    store=None,
    target_projection: str = "redacted",
    include_audio: bool = False,
    media_release_audience: str | None = None,
    media_release_authority: str | None = None,
    media_release_basis: str | None = None,
    strip_audiences: list[str] | None = None,
    approved_features: list[str] | None = None,
    authority: str | None = None,
) -> Path | bytes:
    """Export an akousma encounter and its additive evaluation/relation
    overlays as a verified portable ``.auditum`` archive.

    Defaults to ``target_projection="redacted"`` (matching Oída's
    cross-boundary exporters) so records carrying ``owner_local`` disclosures
    such as ``location`` export safely out of the box. Pass
    ``target_projection="full"`` explicitly when exporting disclosure-free
    records as full archives.

    Returns ``Path(output_path)`` when ``output_path`` is provided, or packed
    ``.auditum`` bytes otherwise. Requires ``akousma >= 0.12.0``,
    ``akousmata >= 0.11.0``, and ``auditum >= 0.2.0``.
    """
    owns = store is None
    store = store or open_store()
    try:
        if not hasattr(store, "export_record_as_auditum"):
            raise AkousmataUnavailable(
                "py-akousma >= 0.12 (with export_record_as_auditum) is required for Auditum export"
            )
        if store.get(akousma_id) is None:
            raise KeyError(f"akousma not found: {akousma_id}")
        try:
            from akousmata_app.auditum_io import export_auditum
        except ImportError as exc:
            raise AkousmataUnavailable("Governed Auditum export requires Akousmata") from exc
        if not isinstance(include_audio, bool):
            raise TypeError("include_audio must be boolean")
        if (include_audio and not media_release_audience) or (
            media_release_audience is not None and (
                not media_release_audience.strip() or media_release_audience != media_release_audience.strip()
                or media_release_audience == "owner_local" or len(media_release_audience) > 256
            )
        ):
            raise ValueError("Audio export requires an explicit non-local audience")
        extra_kwargs: dict[str, Any] = {}
        if approved_features is not None:
            extra_kwargs["approved_features"] = approved_features
        audience = media_release_audience or "public"
        sanitize_full_absence = target_projection == "full" and not include_audio
        exported = export_auditum(
            _FullAbsenceExportProxy(store) if sanitize_full_absence else store,
            akousma_id,
            output_path=None if sanitize_full_absence else output_path,
            projection=target_projection,
            include_audio=include_audio,
            local_only=False,
            media_release_audience=audience,
            media_release_authority=media_release_authority,
            media_release_basis=media_release_basis,
            authority=authority,
            strip_audiences=sorted({"owner_local", *(strip_audiences or [])}),
            **extra_kwargs,
        )
        if sanitize_full_absence:
            return _sanitize_full_withheld_media(
                exported["archive_bytes"],
                output_path,
                audience=audience,
                approved_features=approved_features,
            )
        return Path(output_path) if output_path is not None else exported["archive_bytes"]
    finally:
        if owns:
            store.close()


def find_by_hash(content_hash: str, *, store=None) -> list[dict[str, Any]]:
    """All records carrying this audio content hash (dedupe / recurrence
    lookup before evaluating the 'same' sound twice)."""
    owns = store is None
    store = store or open_store()
    try:
        if hasattr(store, "find_by_hash"):
            records = store.find_by_hash(content_hash)
        else:
            records = [
                r for r in store.query(limit=1000)
                if (r.get("audio") or {}).get("content_hash") == content_hash
            ]
        return [_effective(store, r) for r in records]
    finally:
        if owns:
            store.close()


def verify_store(*, store=None) -> dict[str, list[str]]:
    """Integrity report over the shared store (dangling parents/relations,
    missing audio, invalid records). Absence is information: run before batch
    evaluation so dead records are named, not silently skipped."""
    owns = store is None
    store = store or open_store()
    try:
        if not hasattr(store, "verify"):
            return {"unsupported": ["py-akousma >= 0.2 is required for verify()"]}
        return store.verify()
    finally:
        if owns:
            store.close()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Batch access to the shared akousmata store.")
    parser.add_argument("--app", help="filter by originating app (oida|germ|algophony)")
    parser.add_argument("--origin", help="filter by capture origin")
    parser.add_argument("--limit", type=int, default=50)
    parser.add_argument("--show", metavar="AKOUSMA_ID", help="print one full record")
    parser.add_argument(
        "--prompt-records", action="store_true",
        help="emit Algophony prompt records instead of raw akousmata",
    )
    parser.add_argument("--related", metavar="AKOUSMA_ID", help="print typed kinship links around one record")
    parser.add_argument("--verify", action="store_true", help="print a store integrity report")
    parser.add_argument(
        "--export-auditum",
        metavar="AKOUSMA_ID",
        help="export one record and its overlays as a verified .auditum archive",
    )
    parser.add_argument(
        "--output",
        metavar="PATH",
        help="output path for --export-auditum (default: <AKOUSMA_ID>.auditum)",
    )
    parser.add_argument(
        "--projection",
        choices=("full", "redacted", "absent"),
        default="redacted",
        help="target Auditum projection for --export-auditum (default: redacted; thin requires external resolvers via API)",
    )
    parser.add_argument(
        "--include-audio",
        action="store_true",
        help="embed audio in --export-auditum (requires --audience)",
    )
    parser.add_argument(
        "--audience",
        metavar="STR",
        help="explicit non-local media release audience for --export-auditum",
    )
    args = parser.parse_args(argv)

    try:
        if args.verify:
            print(json.dumps(verify_store(), indent=2, ensure_ascii=False))
            return 0

        if args.related:
            print(json.dumps(related(args.related), indent=2, ensure_ascii=False))
            return 0

        if args.export_auditum:
            if args.output:
                out_path = Path(args.output)
            else:
                safe_name = re.sub(r"[^A-Za-z0-9._-]", "_", args.export_auditum)
                out_path = Path(f"{safe_name}.auditum")
            written = export_eval_auditum(
                args.export_auditum,
                output_path=out_path,
                target_projection=args.projection,
                include_audio=args.include_audio,
                media_release_audience=args.audience,
            )
            written_path = Path(written)
            print(
                json.dumps(
                    {
                        "akousma_id": args.export_auditum,
                        "output": str(written_path),
                        "projection": args.projection,
                        "include_audio": args.include_audio,
                        "bytes": written_path.stat().st_size if written_path.is_file() else None,
                    },
                    indent=2,
                    ensure_ascii=False,
                )
            )
            return 0

        if args.show:
            with open_store() as store:
                record = (
                    store.effective_record(args.show)
                    if hasattr(store, "effective_record")
                    else store.get(args.show)
                )
            if record is None:
                print(f"not found: {args.show}", file=sys.stderr)
                return 1
            print(json.dumps(record, indent=2, ensure_ascii=False))
            return 0

        records = load_akousmata(originating_app=args.app, origin=args.origin, limit=args.limit)
        if args.prompt_records:
            records = [akousma_to_prompt_record(r) for r in records]
        print(json.dumps(records, indent=2, ensure_ascii=False))
        return 0
    except AkousmataUnavailable as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    except (KeyError, ValueError, OSError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    except Exception as exc:
        if type(exc).__name__ == "AuditumError":
            print(f"error: {exc}", file=sys.stderr)
            return 1
        raise


if __name__ == "__main__":
    raise SystemExit(main())
