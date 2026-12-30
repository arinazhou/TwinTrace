"""JSON and JSONL export. Output is deterministic: no wall-clock times or timings."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import Any

from .engine import AlignmentResult
from .validation import QualityReport, validate

SCHEMA_VERSION = "1.0"


def _iso(t: float | None) -> str | None:
    if t is None:
        return None
    return datetime.fromtimestamp(t, UTC).isoformat(timespec="microseconds")


def build_export(result: AlignmentResult, report: QualityReport | None = None) -> dict[str, Any]:
    report = report or validate(result)
    events = sorted(
        result.aligned_events(),
        key=lambda e: (e.corrected_time is None, e.corrected_time or 0.0, e.record_id),
    )
    return {
        "schema_version": SCHEMA_VERSION,
        "alignment": {
            "strategy": result.config.model_dump(),
            "spec": result.spec.model_dump(),
            "clocks": {k: c.model_dump() for k, c in result.clocks.items()},
            "time_reference": f"clock of source {result.spec.reference_source!r}, as UTC",
            "confidence_note": "heuristic ranking score, not a calibrated probability",
        },
        "events": [
            e.model_dump(mode="json") | {"corrected_time_iso": _iso(e.corrected_time)}
            for e in events
        ],
        "associations": [a.model_dump() for a in result.associations],
        "validation": report.model_dump(),
    }


def to_json(export: dict[str, Any]) -> str:
    return json.dumps(export, indent=2, allow_nan=False)


def to_jsonl(export: dict[str, Any]) -> str:
    """One self-describing record per line: header, events in time order, associations, issues."""
    lines = [
        {"record": "header", "schema_version": export["schema_version"], **export["alignment"]},
        *({"record": "event", **e} for e in export["events"]),
        *({"record": "association", **a} for a in export["associations"]),
        *({"record": "issue", **i} for i in export["validation"]["issues"]),
        *({"record": "source_summary", **s} for s in export["validation"]["sources"]),
    ]
    return "".join(json.dumps(line, allow_nan=False) + "\n" for line in lines)
