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
  direction + window seconds), and a schema-conformant ``earworm_trace``
  bridge; reads both raw (v1.0) and enveloped (v1.1
  ``{contract, created_at, summary, payload}``) listening entries
- ``write_eval(...)``                — append evaluation results as a non-destructive
  ``evaluation`` overlay (surfaced via ``effective_record()["extensions"]["algophony.eval"]``
  without rewriting the stored canonical record)
- ``ancestry(...)``                  — what's behind a sound (causal lineage ids)
- ``related(...)`` / ``add_relation(...)`` — typed kinship links (variants,
  recurrences, series, ``compares_with`` appended as a non-destructive ``relation`` overlay)
- ``export_eval_auditum(...)``       — export an encounter plus its additive evaluation
  and relation overlays as a verified portable ``.auditum`` archive
- ``find_by_hash(...)``              — recurrence/dedupe lookup by audio content hash
- ``verify_store(...)``              — integrity report; absence is information

Use an overlay-capable Earworm checkout (py-akousma >= 0.12) for writes::

    pip install -e ../earworm/packages/py-akousma

Portable exports also require Akousmata's governed Auditum exporter.

The dependency is optional: without it, calls raise ``AkousmataUnavailable`` and the
rest of Algophony is unaffected. The store uses the platform application-data
directory by default and honors ``$AKOUSMATA_PATH``.
"""

from __future__ import annotations

import argparse
import json
import math
import sys
import time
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


def _listening_text(record: dict[str, Any]) -> str:
    summary = record.get("summary")
    if isinstance(summary, str) and summary.strip():
        return summary.strip()
    listening = record.get("listening") or {}
    for namespace in ("akouo.describe", "oida.moss", "oida.signal"):
        block = listening.get(namespace)
        if isinstance(block, dict):
            envelope_summary = block.get("summary")
            if isinstance(envelope_summary, str) and envelope_summary.strip() and "payload" in block:
                return envelope_summary.strip()
            payload = _entry_payload(block)
            for key in ("summary", "caption", "description", "text"):
                value = payload.get(key)
                if isinstance(value, str) and value.strip():
                    return value.strip()
    prompt = (record.get("lineage") or {}).get("prompt")
    if isinstance(prompt, str) and prompt.strip():
        return prompt.strip()
    return ", ".join(str(t) for t in record.get("tags") or [])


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


def export_eval_auditum(
    akousma_id: str,
    output_path: str | Path | None = None,
    *,
    store=None,
    target_projection: str = "full",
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

    Returns ``Path(output_path)`` when ``output_path`` is provided, or packed
    ``.auditum`` bytes otherwise. Requires py-akousma >= 0.12.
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
        exported = export_auditum(
            store, akousma_id, output_path=output_path, projection=target_projection,
            include_audio=include_audio, local_only=False,
            media_release_audience=media_release_audience or "public",
            media_release_authority=media_release_authority,
            media_release_basis=media_release_basis, authority=authority,
            strip_audiences=sorted({"owner_local", *(strip_audiences or [])}),
            **extra_kwargs,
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
    args = parser.parse_args(argv)

    try:
        if args.verify:
            print(json.dumps(verify_store(), indent=2, ensure_ascii=False))
            return 0

        if args.related:
            print(json.dumps(related(args.related), indent=2, ensure_ascii=False))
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


if __name__ == "__main__":
    raise SystemExit(main())
