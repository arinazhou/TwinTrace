"""Turn source-native CSV/JSON records into `Event`s using declarative field mappings."""

from __future__ import annotations

import csv
import json
import math
from collections.abc import Iterable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal
from zoneinfo import ZoneInfo

from pydantic import BaseModel, field_validator

from .schema import Event, Provenance

# Timestamps outside this range are almost always unit mistakes (ms read as s) or
# uninitialized device clocks reporting 1970.
MIN_EPOCH = datetime(2000, 1, 1, tzinfo=UTC).timestamp()
MAX_EPOCH = datetime(2100, 1, 1, tzinfo=UTC).timestamp()


class FieldMap(BaseModel):
    """Column names in the native record. Unmapped columns become payload."""

    event_id: str = "event_id"
    timestamp: str = "timestamp"
    event_type: str = "event_type"
    entity_id: str = "entity_id"
    location: str = "location"


class AdapterConfig(BaseModel):
    source_id: str
    source_type: str
    format: Literal["csv", "json", "jsonl"]
    fields: FieldMap = FieldMap()
    timestamp_format: str = "iso"  # "iso", "epoch_s", "epoch_ms" or a strptime pattern
    timezone: str = "UTC"  # applied only to timestamps that carry no offset
    event_type_map: dict[str, str] = {}

    @field_validator("timezone")
    @classmethod
    def _known_timezone(cls, v: str) -> str:
        try:
            ZoneInfo(v)
        except (KeyError, ValueError, OSError) as e:
            raise ValueError(f"unknown timezone {v!r}") from e
        return v


def normalize_timestamp(value: Any, fmt: str = "iso", timezone: str = "UTC") -> float | None:
    """Return UTC epoch seconds, or None if the value cannot be trusted as a time."""
    if value is None or isinstance(value, bool):
        return None
    try:
        if fmt in ("epoch_s", "epoch_ms"):
            t = float(value) / (1000.0 if fmt == "epoch_ms" else 1.0)
        else:
            text = str(value).strip()
            dt = datetime.fromisoformat(text) if fmt == "iso" else datetime.strptime(text, fmt)
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=ZoneInfo(timezone))
            t = dt.timestamp()
    except (ValueError, TypeError, OverflowError, OSError):
        return None
    return t if math.isfinite(t) and MIN_EPOCH <= t <= MAX_EPOCH else None


def _text(value: Any) -> str | None:
    text = "" if value is None else str(value).strip()
    return text or None


def _coerce(value: Any) -> Any:
    """CSV carries no types, so recover numbers. Non-finite values stay text (JSON-safe)."""
    if not isinstance(value, str):
        return value
    for cast in (int, float):
        try:
            number = cast(value)
        except ValueError:
            continue
        return number if math.isfinite(number) else value
    return value


def parse_records(
    records: Iterable[dict[str, Any]], cfg: AdapterConfig, origin: str = "memory"
) -> list[Event]:
    f = cfg.fields
    mapped = {f.event_id, f.timestamp, f.event_type, f.entity_id, f.location}
    events = []
    for row, raw in enumerate(records):
        if not isinstance(raw, dict):
            raise ValueError(f"{origin} row {row}: expected an object, got {type(raw).__name__}")
        notes = []
        native_type = _text(raw.get(f.event_type))
        if native_type is None:
            native_type = "unknown"
            notes.append("event type missing in source record")
        event_id = _text(raw.get(f.event_id))
        if event_id is None:
            event_id = f"{cfg.source_id}-row{row}"
            notes.append("event id missing in source record; synthesized from row number")
        original = raw.get(f.timestamp)
        if original is not None and not isinstance(original, (str, int, float)):
            original = json.dumps(original)
        t = normalize_timestamp(original, cfg.timestamp_format, cfg.timezone)
        # NaN/Infinity cannot be represented in strict JSON exports.
        if isinstance(original, float) and not math.isfinite(original):
            original = str(original)
        payload = {
            k: (_coerce(v) if cfg.format == "csv" else v)
            for k, v in raw.items()
            if k not in mapped and v not in ("", None)
        }
        events.append(
            Event(
                record_id=f"{cfg.source_id}#{row}",
                event_id=event_id,
                source_id=cfg.source_id,
                source_type=cfg.source_type,
                original_timestamp=original,
                event_time=t,
                entity_id=_text(raw.get(f.entity_id)),
                location=_text(raw.get(f.location)),
                event_type=cfg.event_type_map.get(native_type, native_type),
                payload=payload,
                provenance=Provenance(
                    adapter=cfg.format, origin=origin, row=row, raw=raw, notes=tuple(notes)
                ),
            )
        )
    return events


def read_file(path: str | Path, cfg: AdapterConfig) -> list[Event]:
    path = Path(path)
    with path.open(encoding="utf-8", newline="") as fh:
        if cfg.format == "csv":
            records: Any = list(csv.DictReader(fh))
        elif cfg.format == "jsonl":
            records = [json.loads(line) for line in fh if line.strip()]
        else:
            records = json.load(fh)
            if not isinstance(records, list):
                raise ValueError(f"{path}: expected a JSON array of records")
    return parse_records(records, cfg, origin=path.name)


def write_file(path: str | Path, records: list[dict[str, Any]], fmt: str) -> None:
    """Write native records in the format an adapter will read back."""
    with Path(path).open("w", encoding="utf-8", newline="") as fh:
        if fmt == "csv":
            columns = list(dict.fromkeys(k for r in records for k in r))
            writer = csv.DictWriter(fh, fieldnames=columns)
            writer.writeheader()
            writer.writerows(records)
        elif fmt == "jsonl":
            fh.writelines(json.dumps(r) + "\n" for r in records)
        else:
            json.dump(records, fh, indent=1)
