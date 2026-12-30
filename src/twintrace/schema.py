"""Domain-agnostic data model.

`Event` is frozen: what a source reported is never modified. Everything the engine
derives lives in `AlignedEvent`, next to (not on top of) the original fields.
"""

from __future__ import annotations

from enum import StrEnum
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field


class Provenance(BaseModel):
    model_config = ConfigDict(frozen=True)

    adapter: str
    origin: str = Field(description="File name or generator the record came from")
    row: int = Field(ge=0, description="Zero-based arrival position within the source")
    raw: dict[str, Any] = Field(description="The record exactly as received")
    notes: tuple[str, ...] = ()


class Event(BaseModel):
    """One record from one source, normalized but not corrected."""

    model_config = ConfigDict(frozen=True)

    record_id: str = Field(min_length=1, description="Unique per ingested row, unlike event_id")
    event_id: str = Field(min_length=1, description="ID assigned by the source; may repeat")
    source_id: str = Field(min_length=1)
    source_type: str = Field(min_length=1)
    original_timestamp: str | int | float | None = Field(description="Verbatim source value")
    event_time: float | None = Field(
        allow_inf_nan=False,
        description="original_timestamp as UTC epoch seconds; None if unparseable",
    )
    entity_id: str | None = None
    location: str | None = None
    event_type: str = Field(min_length=1)
    payload: dict[str, Any] = Field(default_factory=dict)
    provenance: Provenance


class Status(StrEnum):
    REFERENCE = "reference"  # emitted by the reference source, can be matched against
    MATCHED = "matched"
    AMBIGUOUS = "ambiguous"
    UNMATCHED = "unmatched"
    ANCHOR = "anchor"  # synchronization marker
    CONTEXT = "context"  # no matching rule applies, e.g. periodic telemetry
    DUPLICATE = "duplicate"
    INVALID = "invalid"  # no usable timestamp


class AlignedEvent(Event):
    corrected_time: float | None = None
    time_uncertainty_s: float | None = Field(
        default=None, description="One-sigma clock-model residual; None if clock not estimated"
    )
    status: Status
    reason: str | None = None
    confidence: float | None = Field(default=None, ge=0, le=1)
    matched_record_id: str | None = None
    duplicate_of: str | None = None
    inferred_entity_id: str | None = Field(
        default=None, description="Entity taken from the matched reference, not observed here"
    )


class Association(BaseModel):
    """An inferred claim that two records describe the same physical occurrence."""

    record_id: str
    reference_record_id: str
    source_id: str
    delta_s: float = Field(description="Corrected source time minus reference time")
    confidence: float = Field(ge=0, le=1)
    basis: list[str]
    inferred_entity_id: str | None = None


class MatchRule(BaseModel):
    """Events of `event_type` from `source_type` may describe these reference event types."""

    source_type: str
    event_type: str
    reference_types: list[str] = Field(min_length=1)


class ExpectedObservation(BaseModel):
    """Every `reference_type` occurrence should also be reported by `source_id`."""

    reference_type: str
    source_id: str


class AlignmentSpec(BaseModel):
    """Everything the engine needs to know about a domain, expressed as data."""

    reference_source: str
    rules: list[MatchRule]
    anchor_event_type: str = "sync_marker"
    anchor_key: str = Field(default="anchor_id", description="Payload key shared across sources")
    expected: list[ExpectedObservation] = []
    sampled_types: list[str] = Field(
        default=[], description="Periodic event types, checked for gaps rather than matched"
    )


StrategyName = Literal["raw", "nearest", "constrained", "clock_only", "constraints_only"]


class StrategyConfig(BaseModel):
    name: StrategyName = "constrained"
    tolerance_s: float = Field(default=3.0, gt=0, le=3600)
    raw_resolution_s: float = Field(default=1.0, gt=0, description="Bucket width for `raw`")
    ambiguity_margin_s: float = Field(default=0.5, ge=0)
    min_anchors: int = Field(default=2, ge=1)
    clock_model: Literal["auto", "offset", "linear"] = "auto"
    duplicate_window_s: float = Field(default=0.25, ge=0)

    @property
    def corrects_clock(self) -> bool:
        return self.name in ("constrained", "clock_only")

    @property
    def uses_constraints(self) -> bool:
        return self.name in ("constrained", "constraints_only")
