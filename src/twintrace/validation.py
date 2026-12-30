"""Data quality checks. Each issue names the records involved and what to do about it."""

from __future__ import annotations

from collections import Counter
from typing import Literal

import numpy as np
from pydantic import BaseModel

from .engine import AlignmentResult
from .schema import Status

GAP_FACTOR = 2.5  # a sampled stream is missing data when a gap exceeds this many intervals


class Issue(BaseModel):
    code: str
    severity: Literal["error", "warning", "info"]
    source_id: str
    message: str
    suggestion: str
    record_ids: list[str] = []


class SourceSummary(BaseModel):
    source_id: str
    source_type: str
    events: int
    matchable: int
    matched: int
    ambiguous: int
    unmatched: int
    duplicates: int
    invalid_timestamps: int
    out_of_order: int
    missing_observations: int
    issues: int


class QualityReport(BaseModel):
    issues: list[Issue]
    counts: dict[str, int]
    sources: list[SourceSummary]


UNMATCHED_HELP = {
    "no_candidate_in_window": (
        "No reference event lies within the tolerance window.",
        "Check the source's clock estimate; the reference may also have missed this event.",
    ),
    "candidates_already_matched": (
        "Every nearby reference event was matched to a closer record.",
        "Look for an undetected duplicate or a missing reference event.",
    ),
    "no_compatible_candidate": (
        "Reference events are nearby, but none has a compatible type and location.",
        "Check the match rules and the location recorded by this source.",
    ),
    "entity_conflict": (
        "The only compatible reference event nearby names a different entity.",
        "Check for a misread ID. The record was not matched, to avoid a wrong association.",
    ),
}


def validate(result: AlignmentResult, offset_warning_s: float = 1.0) -> QualityReport:
    events, spec = result.events, result.spec
    issues: list[Issue] = []

    def report(code, severity, source, message, suggestion, *rows: int) -> None:
        issues.append(
            Issue(code=code, severity=severity, source_id=source, message=message,
                  suggestion=suggestion, record_ids=[events[k].record_id for k in rows])
        )  # fmt: skip

    by_source: dict[str, list[int]] = {}
    for k, e in enumerate(events):
        by_source.setdefault(e.source_id, []).append(k)

    # Clocks
    for source, clock in result.clocks.items():
        if clock.status == "insufficient_anchors":
            report("insufficient_anchors", "error", source,
                   f"Only {clock.anchors_used} shared sync anchor(s); clock left uncorrected.",
                   "Record more sync markers. Treat its matches as low confidence.")  # fmt: skip
        elif clock.status == "inconsistent_anchors":
            report("inconsistent_anchors", "error", source,
                   f"Sync anchors disagree (standard error {clock.standard_error_s:.2f} s); "
                   "clock left uncorrected.",
                   "Check for clock resets, swapped anchor IDs or very high jitter.")  # fmt: skip
        elif clock.status == "ok":
            error = clock.standard_error_s
            precision = "unverified: one anchor" if error is None else f"±{error:.2f} s std. error"
            if abs(clock.offset_s) > offset_warning_s:
                report("clock_offset", "warning", source,
                       f"Clock runs {clock.offset_s:+.2f} s from the reference ({precision}).",
                       "Corrected here. Enable NTP/PTP at the source to fix it.")  # fmt: skip
            if clock.model == "linear":
                report("clock_drift", "warning", source,
                       f"Clock drifts {clock.drift_ppm:+.1f} ppm "
                       f"({clock.drift_ppm * 0.0864:+.2f} s/day).",
                       "Corrected here. Resynchronize the device more often.")  # fmt: skip
            if clock.anchors_rejected:
                report("anchor_outlier", "warning", source,
                       f"{clock.anchors_rejected} sync anchor(s) contradict the rest and were "
                       "ignored.",
                       "Check whether those anchors were logged late or mislabeled.")  # fmt: skip

    # Record-level problems
    for k, status in enumerate(result.status):
        e = events[k]
        if status == Status.INVALID:
            report("invalid_timestamp", "error", e.source_id,
                   f"Timestamp {e.original_timestamp!r} could not be interpreted.",
                   "Check the adapter's timestamp format, or the device clock.", k)  # fmt: skip
        elif status == Status.DUPLICATE:
            kept = result.duplicates[k]
            report("duplicate", "info", e.source_id,
                   f"{e.event_id} repeats {events[kept].event_id}; excluded from matching.",
                   "Expected with at-least-once delivery; otherwise check retry logic.",
                   k, kept)  # fmt: skip
        elif status == Status.AMBIGUOUS:
            report("ambiguous", "warning", e.source_id,
                   f"{e.event_id} fits several reference events about equally well.",
                   "Left unmatched on purpose. An entity ID would resolve it.", k)  # fmt: skip
        elif status == Status.UNMATCHED:
            message, suggestion = UNMATCHED_HELP[result.reason[k]]
            code = "entity_conflict" if result.reason[k] == "entity_conflict" else "unmatched"
            report(code, "warning", e.source_id, f"{e.event_id}: {message}", suggestion, k)
        if e.provenance.notes:
            report("incomplete_record", "warning", e.source_id, "; ".join(e.provenance.notes),
                   "Check the adapter's field mapping.", k)  # fmt: skip
    for group in result.id_conflicts:
        e = events[group[0]]
        report("conflicting_records", "error", e.source_id,
               f"event_id {e.event_id} is used by {len(group)} records with different content.",
               "All were kept. Find out which writer reuses IDs.", *group)  # fmt: skip

    # Entity IDs the reference has never heard of
    known = {events[k].entity_id for k in by_source[spec.reference_source]} - {None}
    for k, e in enumerate(events):
        if e.source_id != spec.reference_source and e.entity_id and e.entity_id not in known:
            report("unknown_entity", "warning", e.source_id,
                   f"Entity {e.entity_id!r} never appears in {spec.reference_source}.",
                   "Check for a misread or differently formatted ID.", k)  # fmt: skip

    # Arrival order
    out_of_order: Counter[str] = Counter()
    for source, rows in by_source.items():
        rows = sorted(
            (k for k in rows if events[k].event_time is not None),
            key=lambda k: events[k].provenance.row,
        )
        t = np.array([events[k].event_time for k in rows])
        if len(t) == 0:
            continue
        late = t < np.maximum.accumulate(t)
        out_of_order[source] = int(late.sum())
        if late.any():
            worst = float((np.maximum.accumulate(t) - t).max())
            report("out_of_order", "info", source,
                   f"{late.sum()} record(s) arrived after a later one (up to {worst:.1f} s late).",
                   "Harmless here because events are sorted; buffer by this much if streaming.",
                   *(rows[n] for n in np.flatnonzero(late)))  # fmt: skip

    # Occurrences the reference saw and another source should have
    missing: Counter[str] = Counter()
    matched = {(a.source_id, a.reference_record_id) for a in result.associations}
    for rule in spec.expected:
        for k, e in enumerate(events):
            if result.status[k] != Status.REFERENCE or e.event_type != rule.reference_type:
                continue
            if (rule.source_id, e.record_id) not in matched:
                missing[rule.source_id] += 1
                report("missing_observation", "warning", rule.source_id,
                       f"No {rule.source_id} record matched to {e.event_type} of "
                       f"{e.entity_id or 'unknown entity'} at {e.location or 'unknown location'}.",
                       "Either it was not recorded, or it is among this source's unmatched events.",
                       k)  # fmt: skip

    # Gaps in periodic streams
    streams: dict[tuple, list[int]] = {}
    for k, e in enumerate(events):
        if e.event_type in spec.sampled_types and result.status[k] == Status.CONTEXT:
            streams.setdefault((e.source_id, e.event_type, e.entity_id, e.location), []).append(k)
    for (source, kind, entity, _), rows in streams.items():
        rows.sort(key=lambda k: events[k].event_time)
        gaps = np.diff([events[k].event_time for k in rows])
        if len(gaps) < 3:
            continue
        interval = float(np.median(gaps))
        for n in np.flatnonzero(gaps > GAP_FACTOR * interval):
            missing[source] += 1
            report("sampling_gap", "warning", source,
                   f"{gaps[n]:.1f} s gap in {kind} for {entity} (usual interval "
                   f"{interval:.1f} s).",
                   "Treat state in this interval as unknown.", rows[n], rows[n + 1])  # fmt: skip

    order = {"error": 0, "warning": 1, "info": 2}
    issues.sort(key=lambda x: order[x.severity])
    per_source = Counter(x.source_id for x in issues)
    summaries = []
    for source in sorted(by_source):
        rows = by_source[source]
        s = Counter(result.status[k] for k in rows)
        summaries.append(
            SourceSummary(
                source_id=source,
                source_type=events[rows[0]].source_type,
                events=len(rows),
                matchable=s[Status.MATCHED] + s[Status.AMBIGUOUS] + s[Status.UNMATCHED],
                matched=s[Status.MATCHED],
                ambiguous=s[Status.AMBIGUOUS],
                unmatched=s[Status.UNMATCHED],
                duplicates=s[Status.DUPLICATE],
                invalid_timestamps=s[Status.INVALID],
                out_of_order=out_of_order[source],
                missing_observations=missing[source],
                issues=per_source[source],
            )
        )
    return QualityReport(
        issues=issues, counts=dict(Counter(x.code for x in issues)), sources=summaries
    )
