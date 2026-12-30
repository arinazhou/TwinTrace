"""Shared fault injection: turns true occurrences into imperfect per-source recordings.

Every fault draws from its own random stream, and each event consumes a fixed number of
draws whatever the rates are. Raising one rate therefore only adds faults of that kind and
leaves everything else identical, so benchmark sweeps compare like with like.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

import numpy as np
from pydantic import BaseModel, Field

from ..adapters import AdapterConfig, parse_records
from ..schema import AlignmentSpec, Event

START = datetime(2026, 3, 2, 14, 0, 0, tzinfo=UTC).timestamp()


class NoiseConfig(BaseModel):
    clock_offset_s: float = Field(default=7.0, ge=-3600, le=3600)
    drift_ppm: float = Field(default=0.0, ge=-10_000, le=10_000)
    jitter_s: float = Field(default=0.25, ge=0, le=60)
    missing_rate: float = Field(default=0.05, ge=0, le=0.9)
    duplicate_rate: float = Field(default=0.03, ge=0, le=0.9)
    out_of_order_rate: float = Field(default=0.03, ge=0, le=0.9)
    id_error_rate: float = Field(default=0.01, ge=0, le=0.9)
    invalid_timestamp_rate: float = Field(default=0.005, ge=0, le=0.9)
    anchor_count: int = Field(default=6, ge=0, le=500)


@dataclass(frozen=True)
class SourceProfile:
    """How strongly the scenario-wide noise settings affect one source."""

    adapter: AdapterConfig
    encode: Callable[[dict[str, Any]], dict[str, Any]]  # canonical record -> native record
    offset_scale: float = 0.0
    drift_scale: float = 0.0
    jitter_scale: float = 1.0


@dataclass
class TrueEvent:
    source_id: str
    time: float
    event_type: str
    occurrence: str | None = None  # shared by all records of one physical occurrence
    entity_id: str | None = None  # None when the source did not read an ID
    true_entity: str | None = None
    location: str | None = None
    payload: dict[str, Any] = field(default_factory=dict)
    protected: bool = False  # exempt from random faults so the demo storyline survives


@dataclass(frozen=True)
class TruthRecord:
    occurrence: str | None
    time: float
    entity_id: str | None


@dataclass
class GroundTruth:
    """Held by the evaluator only. `align` has no parameter through which to receive it."""

    records: dict[str, TruthRecord]
    offsets_s: dict[str, float]


@dataclass
class Scenario:
    name: str
    native: dict[str, list[dict[str, Any]]]
    adapters: dict[str, AdapterConfig]
    spec: AlignmentSpec

    def events(self) -> list[Event]:
        """Ingest through the same adapters a user's files would go through."""
        return [
            event
            for source_id, records in self.native.items()
            for event in parse_records(records, self.adapters[source_id], origin="synthetic")
        ]


def format_time(t: float, fmt: str, tz: Any = UTC) -> Any:
    if fmt == "epoch_ms":
        return round(t * 1000)
    if fmt == "epoch_s":
        return round(t, 3)
    dt = datetime.fromtimestamp(round(t, 3), tz)
    if fmt == "iso":
        return dt.isoformat(timespec="milliseconds")
    return dt.strftime(fmt)


def record(
    true_events: list[TrueEvent],
    profiles: dict[str, SourceProfile],
    noise: NoiseConfig,
    seed: int,
) -> tuple[dict[str, list[dict[str, Any]]], GroundTruth]:
    """Simulate each source recording its events; return native records and ground truth."""
    native: dict[str, list[dict[str, Any]]] = {}
    truth: dict[str, TruthRecord] = {}
    offsets: dict[str, float] = {}
    entity_pool = sorted({e.true_entity for e in true_events if e.true_entity})
    streams = np.random.SeedSequence(seed).spawn(len(profiles))

    for (source_id, profile), stream in zip(profiles.items(), streams, strict=True):
        events = sorted(
            (e for e in true_events if e.source_id == source_id), key=lambda e: e.time
        )
        n = len(events)
        rng = [np.random.default_rng(s) for s in stream.spawn(7)]
        jitter = rng[0].standard_normal(n) * noise.jitter_s * profile.jitter_scale
        missing = rng[1].random(n) < noise.missing_rate
        duplicated = rng[2].random(n) < noise.duplicate_rate
        new_id_on_retry = rng[2].random(n) < 0.5
        late = rng[3].random(n) < noise.out_of_order_rate
        lateness = rng[3].uniform(5, 30, n)
        wrong_id = rng[4].random(n) < noise.id_error_rate
        id_pick = rng[4].integers(0, max(len(entity_pool), 1), n)
        invalid = rng[5].random(n) < noise.invalid_timestamp_rate

        offset = noise.clock_offset_s * profile.offset_scale
        drift = noise.drift_ppm * profile.drift_scale * 1e-6
        offsets[source_id] = offset

        # (arrival time, sequence, canonical record, truth)
        arrivals: list[tuple[float, int, dict[str, Any], TruthRecord]] = []
        for k, e in enumerate(events):
            if missing[k] and not e.protected:
                continue
            entity = e.entity_id
            if entity and wrong_id[k] and not e.protected and len(entity_pool) > 1:
                entity = entity_pool[id_pick[k]]
                if entity == e.entity_id:
                    entity = entity_pool[(id_pick[k] + 1) % len(entity_pool)]
            canonical = {
                "event_id": f"{source_id}-{k:06d}",
                "time": e.time + offset + drift * (e.time - START) + jitter[k],
                "event_type": e.event_type,
                "entity_id": entity,
                "location": e.location,
                "payload": e.payload,
            }
            if invalid[k] and not e.protected:
                canonical["time"] = None
            t = TruthRecord(e.occurrence, e.time, e.true_entity)
            arrival = e.time + (lateness[k] if late[k] else 0.0)
            arrivals.append((arrival, len(arrivals), canonical, t))
            if duplicated[k]:
                copy = dict(canonical)
                if new_id_on_retry[k]:
                    copy["event_id"] += "R"
                    if copy["time"] is not None:
                        copy["time"] += 0.05
                arrivals.append((arrival + 0.05, len(arrivals), copy, t))

        arrivals.sort(key=lambda a: a[:2])
        native[source_id] = [profile.encode(a[2]) for a in arrivals]
        for row, a in enumerate(arrivals):
            truth[f"{source_id}#{row}"] = a[3]
    return native, GroundTruth(records=truth, offsets_s=offsets)


def anchor_events(
    sources: list[str], count: int, start: float, end: float, *, protected: bool = False
) -> list[TrueEvent]:
    """Synchronization markers every source can observe, spread evenly over the run."""
    times = np.linspace(start, end, count) if count > 1 else np.full(count, (start + end) / 2)
    return [
        TrueEvent(s, float(t), "sync_marker", payload={"anchor_id": f"sync-{n:03d}"},
                  protected=protected)
        for n, t in enumerate(times)
        for s in sources
    ]  # fmt: skip
