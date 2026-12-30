"""Duplicate detection, applied identically before every alignment strategy."""

from __future__ import annotations

from .schema import Event


def _signature(e: Event) -> tuple:
    return (e.source_id, e.event_type, e.entity_id, e.location, repr(sorted(e.payload.items())))


def find_duplicates(events: list[Event], window_s: float) -> tuple[dict[int, int], list[list[int]]]:
    """Return ({duplicate index: kept index}, [groups reusing an event_id with other content]).

    A duplicate has the same source and content within `window_s`, whether the retry kept
    its event_id or was given a new one. Reusing an event_id for *different* content is a
    conflict: there is no basis for picking a winner, so all copies stay and are reported.
    """
    order = sorted(
        (i for i, e in enumerate(events) if e.event_time is not None),
        # Tie-break on the source's own row so the input list's order cannot affect the outcome.
        key=lambda i: (events[i].event_time, events[i].provenance.row, events[i].record_id),
    )
    kept_by_signature: dict[tuple, int] = {}
    kept_by_id: dict[tuple[str, str], list[int]] = {}
    duplicates: dict[int, int] = {}
    for i in order:
        e = events[i]
        signature = _signature(e)
        kept = kept_by_signature.get(signature)
        if kept is not None and e.event_time - events[kept].event_time <= window_s:
            duplicates[i] = kept
            continue
        kept_by_signature[signature] = i
        kept_by_id.setdefault((e.source_id, e.event_id), []).append(i)
    return duplicates, [group for group in kept_by_id.values() if len(group) > 1]
