from __future__ import annotations

import pytest

from twintrace.schema import AlignmentSpec, Event, ExpectedObservation, MatchRule, Provenance
from twintrace.synth import generate_manufacturing

T0 = 1_772_460_000.0

SPEC = AlignmentSpec(
    reference_source="ref",
    rules=[
        MatchRule(source_type="obs", event_type="seen", reference_types=["done"]),
        MatchRule(source_type="obs", event_type="halt_seen", reference_types=["halt"]),
    ],
    expected=[ExpectedObservation(reference_type="done", source_id="obs")],
    sampled_types=["sample"],
)


class Builder:
    """Small hand-written streams. Times are seconds after T0."""

    def __init__(self) -> None:
        self.events: list[Event] = []
        self.rows: dict[str, int] = {}

    def add(self, source, t, kind, entity=None, location="L1", event_id=None, **payload) -> str:
        row = self.rows.get(source, 0)
        self.rows[source] = row + 1
        record_id = f"{source}#{row}"
        self.events.append(
            Event(
                record_id=record_id,
                event_id=event_id or f"{source}-{row}",
                source_id=source,
                source_type=source,
                original_timestamp=None if t is None else T0 + t,
                event_time=None if t is None else T0 + t,
                entity_id=entity,
                location=location,
                event_type=kind,
                payload=payload,
                provenance=Provenance(adapter="json", origin="test", row=row, raw={}),
            )
        )
        return record_id

    def anchors(self, times, offset=0.0, source="obs") -> None:
        for n, t in enumerate(times):
            self.add("ref", t, "sync_marker", anchor_id=f"a{n}")
            self.add(source, t + offset, "sync_marker", anchor_id=f"a{n}")


@pytest.fixture
def build() -> Builder:
    return Builder()


@pytest.fixture
def spec() -> AlignmentSpec:
    return SPEC


@pytest.fixture(scope="session")
def demo():
    return generate_manufacturing()
