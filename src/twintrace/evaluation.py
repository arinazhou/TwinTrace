"""Score an alignment against ground truth. The only module that sees both."""

from __future__ import annotations

import numpy as np
from pydantic import BaseModel

from .engine import AlignmentResult
from .schema import Status
from .synth.corruption import GroundTruth


class Metrics(BaseModel):
    strategy: str
    true_pairs: int
    predicted_pairs: int
    correct_pairs: int
    precision: float | None  # None when nothing was predicted: 0/0, not 0
    recall: float
    f1: float
    timestamp_mae_s: float
    unmatched_rate: float
    ambiguous_rate: float
    incorrect_association_rate: float
    execution_ms: float
    throughput_eps: float


def evaluate(result: AlignmentResult, truth: GroundTruth) -> Metrics:
    """
    precision = correct / predicted pairs
    recall    = correct / true pairs, a true pair being a non-reference observation whose
                occurrence was also recorded by the reference. Records with destroyed
                timestamps still count, so no strategy can reach 1.0 when some exist.
    unmatched_rate = matchable non-reference events left without a partner
    incorrect_association_rate = matchable non-reference events given a WRONG partner
    timestamp_mae_s = |corrected - true| over all valid non-reference events
    """
    reference = result.spec.reference_source
    ruled = {(r.source_type, r.event_type) for r in result.spec.rules}
    reference_types = {t for r in result.spec.rules for t in r.reference_types}

    at_reference = {
        truth.records[e.record_id].occurrence
        for e in result.events
        if e.source_id == reference and e.event_type in reference_types
    } - {None}
    # Sets of (source, occurrence): duplicate copies count once and either copy is correct.
    true_pairs = {
        (e.source_id, truth.records[e.record_id].occurrence)
        for e in result.events
        if e.source_id != reference
        and (e.source_type, e.event_type) in ruled
        and truth.records[e.record_id].occurrence in at_reference
    }
    correct = {
        (a.source_id, truth.records[a.record_id].occurrence)
        for a in result.associations
        if is_correct(a.record_id, a.reference_record_id, truth)
    }
    predicted = len(result.associations)
    wrong = predicted - sum(
        is_correct(a.record_id, a.reference_record_id, truth) for a in result.associations
    )
    outcomes = [
        s
        for e, s in zip(result.events, result.status, strict=True)
        if s in (Status.MATCHED, Status.UNMATCHED, Status.AMBIGUOUS) and e.source_id != reference
    ]
    n = max(len(outcomes), 1)
    errors = [
        abs(t - truth.records[e.record_id].time)
        for e, t in zip(result.events, result.corrected, strict=True)
        if e.source_id != reference and not np.isnan(t)
    ]
    precision = (predicted - wrong) / predicted if predicted else None
    recall = len(correct) / len(true_pairs) if true_pairs else 0.0
    f1 = 2 * precision * recall / (precision + recall) if precision and recall else 0.0
    total_ms = result.timings_ms["total"]
    return Metrics(
        strategy=result.config.name,
        true_pairs=len(true_pairs),
        predicted_pairs=predicted,
        correct_pairs=len(correct),
        precision=precision,
        recall=recall,
        f1=f1,
        timestamp_mae_s=float(np.mean(errors)) if errors else 0.0,
        unmatched_rate=sum(s != Status.MATCHED for s in outcomes) / n,
        ambiguous_rate=sum(s == Status.AMBIGUOUS for s in outcomes) / n,
        incorrect_association_rate=wrong / n,
        execution_ms=total_ms,
        throughput_eps=len(result.events) / (total_ms / 1e3),
    )


def is_correct(record_id: str, reference_record_id: str, truth: GroundTruth) -> bool:
    occurrence = truth.records[record_id].occurrence
    return occurrence is not None and occurrence == truth.records[reference_record_id].occurrence
