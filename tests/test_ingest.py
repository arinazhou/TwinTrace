"""Schema validation, timestamp normalization, adapters."""

import math

import pytest
from pydantic import ValidationError

from twintrace.adapters import (
    AdapterConfig,
    FieldMap,
    normalize_timestamp,
    parse_records,
    read_file,
    write_file,
)
from twintrace.schema import Event, Provenance

PROV = Provenance(adapter="json", origin="t", row=0, raw={})


def make(**kw):
    base = dict(record_id="r", event_id="e", source_id="s", source_type="t",
                original_timestamp="x", event_time=1.0, event_type="k",
                provenance=PROV)  # fmt: skip
    return Event(**(base | kw))


@pytest.mark.parametrize(
    "bad", [{"event_id": ""}, {"event_type": ""}, {"event_time": math.nan}, {"source_id": None}]
)
def test_schema_rejects_malformed_events(bad):
    with pytest.raises(ValidationError):
        make(**bad)


def test_events_are_immutable():
    with pytest.raises(ValidationError):
        make().original_timestamp = "y"


def test_equivalent_instants_normalize_to_the_same_time():
    expected = 1772460000.25  # 2026-03-02T14:00:00.250Z
    assert normalize_timestamp("2026-03-02T14:00:00.250Z") == expected
    assert normalize_timestamp("2026-03-02T08:00:00.250-06:00") == expected
    assert normalize_timestamp(1772460000250, "epoch_ms") == expected
    assert normalize_timestamp("1772460000.25", "epoch_s") == expected
    local = normalize_timestamp("02/03/2026 08:00:00.250", "%d/%m/%Y %H:%M:%S.%f",
                                "America/Chicago")  # fmt: skip
    assert local == expected


def test_naive_timestamps_respect_daylight_saving():
    winter = normalize_timestamp("2026-01-15T12:00:00", timezone="America/Chicago")
    summer = normalize_timestamp("2026-07-15T12:00:00", timezone="America/Chicago")
    assert winter == normalize_timestamp("2026-01-15T18:00:00Z")
    assert summer == normalize_timestamp("2026-07-15T17:00:00Z")


@pytest.mark.parametrize(
    ("value", "fmt"),
    [
        (None, "iso"), ("", "iso"), ("not a time", "iso"), ("2026-13-40", "iso"),
        (True, "epoch_s"), ("nan", "epoch_s"), ("inf", "epoch_s"),
        (0, "epoch_s"),  # device clock never set
        (1772460000250, "epoch_s"),  # milliseconds declared as seconds
    ],
)  # fmt: skip
def test_untrustworthy_timestamps_become_none(value, fmt):
    assert normalize_timestamp(value, fmt) is None


def test_adapter_maps_fields_and_keeps_the_raw_record():
    cfg = AdapterConfig(
        source_id="op", source_type="operator", format="csv", timezone="America/Chicago",
        fields=FieldMap(event_id="n", timestamp="when", event_type="act", entity_id="part",
                        location="cell"),
        event_type_map={"STOP": "stop_logged"},
    )  # fmt: skip
    raw = {"n": "1", "when": "2026-03-02 08:00:00", "act": "STOP", "part": " ", "cell": "W",
           "temp": "7.5", "serial": "nan"}  # fmt: skip
    (e,) = parse_records([raw], cfg)
    assert e.event_type == "stop_logged"
    assert e.entity_id is None
    assert e.payload == {"temp": 7.5, "serial": "nan"}
    assert e.original_timestamp == "2026-03-02 08:00:00"
    assert e.provenance.raw == raw


def test_incomplete_records_are_kept_and_annotated():
    cfg = AdapterConfig(source_id="s", source_type="t", format="json")
    (e,) = parse_records([{"timestamp": "garbage"}], cfg)
    assert e.event_time is None and e.original_timestamp == "garbage"
    assert e.event_type == "unknown" and len(e.provenance.notes) == 2


def test_unknown_timezone_is_rejected():
    with pytest.raises(ValidationError):
        AdapterConfig(source_id="s", source_type="t", format="csv", timezone="Mars/Olympus")


def test_files_and_memory_ingest_identically(demo, tmp_path):
    """Covers CSV, JSON and JSONL: the demo uses all three."""
    scenario, _ = demo
    in_memory = {e.record_id: e for e in scenario.events()}
    for source, cfg in scenario.adapters.items():
        path = tmp_path / f"{source}.{cfg.format}"
        write_file(path, scenario.native[source], cfg.format)
        for e in read_file(path, cfg):
            other = in_memory[e.record_id]
            assert e.model_dump(exclude={"provenance"}) == other.model_dump(exclude={"provenance"})
