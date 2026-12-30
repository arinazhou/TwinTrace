"""Alignment engine: dedupe -> clock correction -> candidate join -> assignment.

Contains no domain knowledge; that arrives through `AlignmentSpec`.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass, field
from time import perf_counter

import numpy as np

from .clock import ClockEstimate, estimate_clock
from .dedupe import find_duplicates
from .matching import assign, candidate_pairs
from .schema import AlignedEvent, AlignmentSpec, Association, Event, Status, StrategyConfig


@dataclass
class AlignmentResult:
    events: list[Event]
    spec: AlignmentSpec
    config: StrategyConfig
    corrected: np.ndarray  # epoch seconds, NaN where the timestamp is invalid
    status: list[Status]
    reason: list[str | None]
    clocks: dict[str, ClockEstimate]
    associations: list[Association]
    duplicates: dict[int, int]
    id_conflicts: list[list[int]]
    timings_ms: dict[str, float] = field(default_factory=dict)

    def __post_init__(self) -> None:
        self.by_record = {a.record_id: a for a in self.associations}

    def aligned_events(self) -> list[AlignedEvent]:
        """Materialize full records. Kept out of `align` because matching does not need it."""
        out = []
        for k, e in enumerate(self.events):
            a = self.by_record.get(e.record_id)
            clock = self.clocks[e.source_id]
            t = float(self.corrected[k])
            out.append(
                AlignedEvent(
                    **{name: getattr(e, name) for name in Event.model_fields},
                    corrected_time=None if np.isnan(t) else t,
                    time_uncertainty_s=clock.residual_sigma_s if clock.status == "ok" else None,
                    status=self.status[k],
                    reason=self.reason[k],
                    confidence=a.confidence if a else None,
                    matched_record_id=a.reference_record_id if a else None,
                    duplicate_of=(
                        self.events[self.duplicates[k]].record_id if k in self.duplicates else None
                    ),
                    inferred_entity_id=a.inferred_entity_id if a else None,
                )
            )
        return out


def _codes(values: Sequence[str | None], table: dict[str, int]) -> np.ndarray:
    """Integer-encode strings so constraints become vectorized comparisons. None -> -1."""
    return np.array([-1 if v is None else table.setdefault(v, len(table)) for v in values], int)


def _anchor_times(events: list[Event], idx: list[int], key: str) -> dict[str, float]:
    times: dict[str, list[float]] = {}
    for k in idx:
        anchor = events[k].payload.get(key)
        if anchor is not None:
            times.setdefault(str(anchor), []).append(events[k].event_time)
    # A source reporting one anchor at several times gets the median; if that is still wrong,
    # the anchor is an outlier relative to the others and is rejected in the clock fit.
    return {a: float(np.median(ts)) for a, ts in times.items()}


def _confidence(
    delta: float, tolerance: float, by_entity: bool, gap: float, trusted: bool
) -> float:
    """Heuristic score for ranking and triage. It is NOT a calibrated probability.

    Starts at 1 and is reduced for: distance from the reference (down to 0.5 at the edge of
    the window), no entity ID to corroborate (x0.8, further reduced if a runner-up was near),
    and a clock that was never calibrated (x0.5).
    """
    score = 1 - 0.5 * abs(delta) / tolerance
    if not by_entity:
        score *= 0.8 * (0.5 + 0.5 * min(gap / tolerance, 1.0))
    return round(score * (1.0 if trusted else 0.5), 4)


def align(
    events: list[Event], spec: AlignmentSpec, config: StrategyConfig | None = None
) -> AlignmentResult:
    config = config or StrategyConfig()
    sources = {e.source_id for e in events}
    if spec.reference_source not in sources:
        raise ValueError(f"reference source {spec.reference_source!r} has no events")
    repeated = [r for r, n in Counter(e.record_id for e in events).items() if n > 1]
    if repeated:
        raise ValueError(f"record_id must be unique; repeated: {repeated[:3]}")

    started = perf_counter()
    duplicates, id_conflicts = find_duplicates(events, config.duplicate_window_s)
    after_dedupe = perf_counter()

    # Decide each record's role. The pool of matchable events is the same for all strategies.
    ruled_types = {(r.source_type, r.event_type) for r in spec.rules}
    reference_types = {t for r in spec.rules for t in r.reference_types}
    status: list[Status] = []
    reason: list[str | None] = [None] * len(events)
    anchors: dict[str, list[int]] = {s: [] for s in sources}
    pool: dict[str, list[int]] = {s: [] for s in sources}
    for k, e in enumerate(events):
        if e.event_time is None:
            status.append(Status.INVALID)
        elif k in duplicates:
            status.append(Status.DUPLICATE)
        elif e.event_type == spec.anchor_event_type:
            status.append(Status.ANCHOR)
            anchors[e.source_id].append(k)
        elif e.source_id == spec.reference_source and e.event_type in reference_types:
            status.append(Status.REFERENCE)
            pool[e.source_id].append(k)
        elif e.source_id != spec.reference_source and (e.source_type, e.event_type) in ruled_types:
            status.append(Status.UNMATCHED)
            pool[e.source_id].append(k)
        else:
            status.append(Status.CONTEXT)

    # Equal-cost ties resolve by position, so make position independent of input order.
    for rows in pool.values():
        rows.sort(key=lambda k: (events[k].provenance.row, events[k].record_id))

    original = np.array([np.nan if e.event_time is None else e.event_time for e in events], float)
    corrected = original.copy()
    rows_by_source: dict[str, list[int]] = {s: [] for s in sources}
    for k, e in enumerate(events):
        rows_by_source[e.source_id].append(k)

    reference_anchors = _anchor_times(events, anchors[spec.reference_source], spec.anchor_key)
    clocks: dict[str, ClockEstimate] = {}
    for s in sorted(sources):
        if s == spec.reference_source:
            clocks[s] = ClockEstimate(source_id=s, status="reference")
        elif not config.corrects_clock:
            clocks[s] = ClockEstimate(source_id=s, status="disabled")
        else:
            clocks[s] = estimate_clock(
                s,
                _anchor_times(events, anchors[s], spec.anchor_key),
                reference_anchors,
                min_anchors=config.min_anchors,
                model=config.clock_model,
                max_standard_error_s=config.tolerance_s / 2,
            )
            rows = np.array(rows_by_source[s], int)
            corrected[rows] = clocks[s].correct(original[rows])
    after_clock = perf_counter()

    ref_idx = np.array(pool[spec.reference_source], int)
    ref_idx = ref_idx[np.argsort(corrected[ref_idx], kind="stable")]
    associations: list[Association] = []
    for s in sorted(sources - {spec.reference_source}):
        if pool[s] and len(ref_idx):
            associations += _match_source(
                events, np.array(pool[s], int), ref_idx, corrected, clocks[s], spec, config,
                status, reason,
            )  # fmt: skip
        else:
            for k in pool[s]:
                reason[k] = "no_candidate_in_window"
    finished = perf_counter()

    return AlignmentResult(
        events=events,
        spec=spec,
        config=config,
        corrected=corrected,
        status=status,
        reason=reason,
        clocks=clocks,
        associations=associations,
        duplicates=duplicates,
        id_conflicts=id_conflicts,
        timings_ms={
            "dedupe": (after_dedupe - started) * 1e3,
            "clock": (after_clock - after_dedupe) * 1e3,
            "match": (finished - after_clock) * 1e3,
            "total": (finished - started) * 1e3,
        },
    )


def _match_source(
    events: list[Event],
    src_idx: np.ndarray,
    ref_idx: np.ndarray,
    corrected: np.ndarray,
    clock: ClockEstimate,
    spec: AlignmentSpec,
    config: StrategyConfig,
    status: list[Status],
    reason: list[str | None],
) -> list[Association]:
    """Match one source against the reference; writes outcomes into `status` and `reason`."""
    ts, tr = corrected[src_idx], corrected[ref_idx]
    window = config.raw_resolution_s if config.name == "raw" else config.tolerance_s
    i, j = candidate_pairs(ts, tr, window)
    delta = ts[i] - tr[j]
    cost = np.abs(delta)
    in_window = np.zeros(len(src_idx), bool)
    in_window[i] = True

    compatible_any = conflict_any = np.zeros(len(src_idx), bool)
    if config.uses_constraints:
        types: dict[str, int] = {}
        entities: dict[str, int] = {}
        places: dict[str, int] = {}
        src = [events[k] for k in src_idx]
        ref = [events[k] for k in ref_idx]
        s_type, r_type = (_codes([e.event_type for e in x], types) for x in (src, ref))
        s_ent, r_ent = (_codes([e.entity_id for e in x], entities) for x in (src, ref))
        s_loc, r_loc = (_codes([e.location for e in x], places) for x in (src, ref))
        allowed = np.zeros((len(types), len(types)), bool)
        for rule in spec.rules:
            if rule.source_type == src[0].source_type and rule.event_type in types:
                for t in rule.reference_types:
                    if t in types:
                        allowed[types[rule.event_type], types[t]] = True

        # A missing entity or location is compatible with anything; a contradiction is not.
        same_place = (s_loc[i] == r_loc[j]) | (s_loc[i] < 0) | (r_loc[j] < 0)
        ok = allowed[s_type[i], r_type[j]] & same_place
        ids_known = (s_ent[i] >= 0) & (r_ent[j] >= 0)
        ids_equal = ids_known & (s_ent[i] == r_ent[j])
        conflict_any = np.zeros(len(src_idx), bool)
        conflict_any[i[ok & ids_known & ~ids_equal]] = True
        compatible_any = np.zeros(len(src_idx), bool)
        compatible_any[i[ok & (~ids_known | ids_equal)]] = True

        # ID-confirmed pairs first. They consume reference events, which narrows the options
        # left for records that carry no ID.
        confirmed = np.flatnonzero(ok & ids_equal)
        take1, gap1, contested1 = assign(i[confirmed], j[confirmed], cost[confirmed],
                                         config.ambiguity_margin_s)  # fmt: skip
        take1 = confirmed[take1]
        free = ~np.isin(i, i[take1]) & ~np.isin(j, j[take1]) & ~np.isin(i, contested1)
        anonymous = np.flatnonzero(ok & ~ids_known & free)
        take2, gap2, contested2 = assign(i[anonymous], j[anonymous], cost[anonymous],
                                         config.ambiguity_margin_s)  # fmt: skip
        take = np.concatenate([take1, anonymous[take2]])
        gaps = np.concatenate([gap1, gap2])
        contested = np.concatenate([contested1, contested2])
        by_entity = np.r_[np.ones(len(take1), bool), np.zeros(len(take2), bool)]
    else:
        if config.name == "raw":
            res = config.raw_resolution_s
            pairs = np.flatnonzero(np.floor(ts[i] / res) == np.floor(tr[j] / res))
        else:
            pairs = np.arange(len(i))
        take, gaps, contested = assign(i[pairs], j[pairs], cost[pairs], margin=0.0)
        take = pairs[take]
        by_entity = np.zeros(len(take), bool)

    trusted = clock.status == "ok"
    out = []
    for p, gap, entity_confirmed in zip(take, gaps, by_entity, strict=True):
        k, r = int(src_idx[i[p]]), int(ref_idx[j[p]])
        e, ref_event = events[k], events[r]
        basis = ["time"]
        if config.uses_constraints:
            basis.append("event_type")
            if e.location is not None and e.location == ref_event.location:
                basis.append("location")
            if entity_confirmed:
                basis.append("entity_id")
        status[k] = Status.MATCHED
        out.append(
            Association(
                record_id=e.record_id,
                reference_record_id=ref_event.record_id,
                source_id=e.source_id,
                delta_s=float(delta[p]),
                confidence=_confidence(
                    float(delta[p]), window, bool(entity_confirmed), float(gap), trusted
                ),
                basis=basis,
                inferred_entity_id=ref_event.entity_id if e.entity_id is None else None,
            )
        )

    contested_set = set(contested.tolist())
    for n, k in enumerate(src_idx):
        if status[k] == Status.MATCHED:
            continue
        if n in contested_set:
            status[k], reason[k] = Status.AMBIGUOUS, "candidates_too_close"
        elif not in_window[n]:
            reason[k] = "no_candidate_in_window"
        elif not config.uses_constraints or compatible_any[n]:
            reason[k] = "candidates_already_matched"
        elif conflict_any[n]:
            reason[k] = "entity_conflict"
        else:
            reason[k] = "no_compatible_candidate"
    return out
