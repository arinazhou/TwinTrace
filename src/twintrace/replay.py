"""Chronological timeline, stepping, and state reconstruction with provenance."""

from __future__ import annotations

from bisect import bisect_right
from typing import Any

from pydantic import BaseModel

from .schema import AlignedEvent, Status


class StateField(BaseModel):
    value: Any
    record_id: str
    source_id: str
    time: float
    inferred: bool  # True if this record was tied to the entity by matching, not by its own ID
    confidence: float | None = None


class EntityState(BaseModel):
    entity_id: str
    time: float
    fields: dict[str, StateField]
    contributing_records: list[str]


class Timeline:
    """Events ordered by corrected time, with a cursor.

    The cursor counts applied events: 0 is before the first event, len(self) after the last.
    Duplicates and events without a usable time are excluded; they remain in the exports.
    """

    def __init__(
        self,
        events: list[AlignedEvent],
        *,
        sources: set[str] | None = None,
        entities: set[str] | None = None,
        event_types: set[str] | None = None,
    ) -> None:
        def keep(e: AlignedEvent) -> bool:
            return (
                e.corrected_time is not None
                and e.status not in (Status.DUPLICATE, Status.INVALID)
                and (not sources or e.source_id in sources)
                and (not entities or (e.entity_id or e.inferred_entity_id) in entities)
                and (not event_types or e.event_type in event_types)
            )

        # record_id breaks ties, so equal timestamps always replay in the same order.
        self.events = sorted(
            (e for e in events if keep(e)), key=lambda e: (e.corrected_time, e.record_id)
        )
        self._times = [e.corrected_time for e in self.events]
        self.cursor = 0

    def __len__(self) -> int:
        return len(self.events)

    def step_forward(self) -> AlignedEvent | None:
        if self.cursor >= len(self.events):
            return None
        self.cursor += 1
        return self.events[self.cursor - 1]

    def step_backward(self) -> AlignedEvent | None:
        """Undo the last applied event and return it."""
        if self.cursor == 0:
            return None
        self.cursor -= 1
        return self.events[self.cursor]

    def seek(self, time: float) -> int:
        """Apply everything up to and including `time`."""
        self.cursor = bisect_right(self._times, time)
        return self.cursor

    def state_at(self, entity_id: str, time: float) -> EntityState:
        """Fold the entity's events up to `time`; the latest write to each field wins.

        Recomputed from the log each time: stepping backward then needs no undo logic and
        cannot disagree with stepping forward.
        """
        fields: dict[str, StateField] = {}
        contributing = []
        for e in self.events[: bisect_right(self._times, time)]:
            if (e.entity_id or e.inferred_entity_id) != entity_id:
                continue
            contributing.append(e.record_id)
            inferred = e.entity_id is None
            written = {"location": e.location, "last_event": e.event_type, **e.payload}
            for name, value in written.items():
                if value is not None:
                    fields[name] = StateField(
                        value=value,
                        record_id=e.record_id,
                        source_id=e.source_id,
                        time=e.corrected_time,
                        inferred=inferred,
                        confidence=e.confidence if inferred else None,
                    )
        return EntityState(
            entity_id=entity_id, time=time, fields=fields, contributing_records=contributing
        )
