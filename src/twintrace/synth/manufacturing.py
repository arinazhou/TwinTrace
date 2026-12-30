"""Synthetic production line: PRESS-01 -> WELD-02 -> MILL-03 -> INSPECT-04.

Midway through the run WELD-02 overheats while processing one component. The camera then
sees a weld defect, the operator stops the line, and that component later fails inspection.
The defect and the failure are recorded *without* a component ID, so naming the right part
depends entirely on alignment.
"""

from __future__ import annotations

from typing import Any
from zoneinfo import ZoneInfo

import numpy as np
from pydantic import BaseModel, Field

from ..adapters import AdapterConfig, FieldMap
from ..schema import AlignmentSpec, ExpectedObservation, MatchRule
from .corruption import (
    START,
    GroundTruth,
    NoiseConfig,
    Scenario,
    SourceProfile,
    TrueEvent,
    anchor_events,
    format_time,
    record,
)

STATIONS = ["PRESS-01", "WELD-02", "MILL-03"]
INSPECT = "INSPECT-04"
OPERATOR_TZ = "America/Chicago"
OPERATOR_TIME_FORMAT = "%Y-%m-%d %H:%M:%S.%f"
OPERATOR_ACTIONS = {
    "LINE STOPPED": "stop_logged",
    "LINE RESUMED": "resume_logged",
    "MANUAL CHECK": "manual_check",
    "SYNC": "sync_marker",
}


class ManufacturingConfig(BaseModel):
    components: int = Field(default=40, ge=5, le=100_000)
    seed: int = Field(default=7, ge=0, le=2**31)
    id_read_rate: float = Field(
        default=0.6, ge=0, le=1, description="Share of camera/inspection records with a part ID"
    )
    noise: NoiseConfig = NoiseConfig()


SPEC = AlignmentSpec(
    reference_source="plc",
    rules=[
        MatchRule(source_type="camera", event_type="component_observed",
                  reference_types=["cycle_complete"]),
        MatchRule(source_type="operator", event_type="manual_check",
                  reference_types=["cycle_complete"]),
        MatchRule(source_type="operator", event_type="stop_logged",
                  reference_types=["machine_stop"]),
        MatchRule(source_type="operator", event_type="resume_logged",
                  reference_types=["machine_resume"]),
        MatchRule(source_type="inspection", event_type="inspection_result",
                  reference_types=["part_at_inspection"]),
    ],
    expected=[
        ExpectedObservation(reference_type="cycle_complete", source_id="camera"),
        ExpectedObservation(reference_type="part_at_inspection", source_id="inspection"),
    ],
    sampled_types=["telemetry_sample"],
)  # fmt: skip


def _encode_plc(r: dict[str, Any]) -> dict[str, Any]:
    out = {
        "id": r["event_id"],
        "ts": None if r["time"] is None else format_time(r["time"], "epoch_ms"),
        "signal": r["event_type"],
        "station": r["location"],
        "part": r["entity_id"],
    }
    return {k: v for k, v in (out | r["payload"]).items() if v is not None or k == "ts"}


def _encode_camera(r: dict[str, Any]) -> dict[str, Any]:
    return {
        "event_id": r["event_id"],
        "timestamp": "" if r["time"] is None else format_time(r["time"], "iso"),
        "event_type": r["event_type"],
        "entity_id": r["entity_id"],
        "location": r["location"],
    } | r["payload"]


def _csv(row: dict[str, Any]) -> dict[str, str]:
    """CSV cells are always text; match what reading the file back would give."""
    return {k: "" if v is None else str(v) for k, v in row.items()}


def _encode_operator(r: dict[str, Any]) -> dict[str, str]:
    action = {v: k for k, v in OPERATOR_ACTIONS.items()}[r["event_type"]]
    logged = (
        "??:??"
        if r["time"] is None
        else format_time(r["time"], OPERATOR_TIME_FORMAT, ZoneInfo(OPERATOR_TZ))
    )
    return _csv({
        "entry": r["event_id"], "logged_at": logged, "action": action, "station": r["location"],
        "part": r["entity_id"], "note": r["payload"].get("note"),
        "anchor_id": r["payload"].get("anchor_id"),
    })  # fmt: skip


def _encode_inspection(r: dict[str, Any]) -> dict[str, str]:
    p = r["payload"]
    return _csv({
        "record": r["event_id"],
        "time_utc": "N/A" if r["time"] is None else format_time(r["time"], "iso"),
        "kind": r["event_type"], "serial": r["entity_id"], "gate": r["location"],
        "deviation_mm": p.get("deviation_mm"), "result": p.get("result"),
        "anchor_id": p.get("anchor_id"),
    })  # fmt: skip


PROFILES = {
    "plc": SourceProfile(
        AdapterConfig(source_id="plc", source_type="machine", format="jsonl",
                      timestamp_format="epoch_ms",
                      fields=FieldMap(event_id="id", timestamp="ts", event_type="signal",
                                      entity_id="part", location="station")),
        _encode_plc, jitter_scale=0.1,
    ),
    "camera": SourceProfile(
        AdapterConfig(source_id="camera", source_type="camera", format="json"),
        _encode_camera, offset_scale=-0.6, drift_scale=-1.0,
    ),
    "operator": SourceProfile(
        AdapterConfig(source_id="operator", source_type="operator", format="csv",
                      timestamp_format=OPERATOR_TIME_FORMAT, timezone=OPERATOR_TZ,
                      event_type_map=OPERATOR_ACTIONS,
                      fields=FieldMap(event_id="entry", timestamp="logged_at",
                                      event_type="action", entity_id="part",
                                      location="station")),
        _encode_operator, offset_scale=1.5, drift_scale=0.5, jitter_scale=3.0,
    ),
    "inspection": SourceProfile(
        AdapterConfig(source_id="inspection", source_type="inspection", format="csv",
                      fields=FieldMap(event_id="record", timestamp="time_utc", event_type="kind",
                                      entity_id="serial", location="gate")),
        _encode_inspection, offset_scale=1.0, drift_scale=1.0,
    ),
}  # fmt: skip


def generate_manufacturing(
    config: ManufacturingConfig | None = None,
) -> tuple[Scenario, GroundTruth]:
    config = config or ManufacturingConfig()
    flow_rng, read_rng, value_rng = (
        np.random.default_rng(s) for s in np.random.SeedSequence([config.seed, 1]).spawn(3)
    )
    n = config.components
    bad = n // 2  # index of the component hit by the incident
    parts = [f"C-{k + 1:04d}" for k in range(n)]
    process = np.clip(flow_rng.normal(5.5, 0.4, (n, len(STATIONS))), 4.0, 7.0)
    reads = read_rng.random((n, len(STATIONS) + 1)) < config.id_read_rate
    checked = read_rng.random(n) < 0.25
    values = value_rng.random((n, 8))

    out: list[TrueEvent] = []

    def add(source: str, t: float, kind: str, occ: str | None, part: str | None, where: str,
            payload: dict[str, Any] | None = None, *, id_read: bool = True,
            protected: bool = False) -> None:  # fmt: skip
        out.append(TrueEvent(source, float(t), kind, occ, part if id_read else None, part, where,
                             payload or {}, protected))  # fmt: skip

    free_at = [START + 5.0] * len(STATIONS)  # when each station can take its next component
    incident_window = (0.0, 0.0)
    for c, part in enumerate(parts):
        ready = START + 5.0
        for s, station in enumerate(STATIONS):
            begin = max(ready, free_at[s])
            end = begin + process[c, s]
            hit = c == bad and station == "WELD-02"
            occ = f"cycle/{part}/{station}"
            add("plc", begin, "cycle_start", None, part, station, {"state": "running"})
            add("plc", end, "cycle_complete", occ, part, station, {"state": "idle"},
                protected=hit)  # fmt: skip
            score = 0.93 if hit else round(0.02 + 0.25 * values[c, s], 3)
            seen = {"defect_score": score}
            if hit:
                seen["defect_type"] = "weld_spatter"
            add("camera", end, "component_observed", occ, part, station, seen,
                id_read=bool(reads[c, s]) and not hit, protected=hit)  # fmt: skip
            if station == "MILL-03" and checked[c]:
                add("operator", end, "manual_check", occ, part, station,
                    {"note": "routine check"}, id_read=False)  # fmt: skip
            leaves = end
            if hit:
                stop, resume = end + 2.0, end + 42.0
                add("plc", begin + 2.0, "anomaly_alarm", None, part, station,
                    {"alarm": "over_temperature"}, protected=True)  # fmt: skip
                add("plc", stop, "machine_stop", "stop/1", part, station, {"state": "stopped"},
                    protected=True)  # fmt: skip
                add("operator", stop, "stop_logged", "stop/1", part, station,
                    {"note": "stopped weld cell, inspecting torch"}, id_read=False,
                    protected=True)  # fmt: skip
                add("plc", resume, "machine_resume", "resume/1", part, station, {"state": "idle"},
                    protected=True)  # fmt: skip
                add("operator", resume, "resume_logged", "resume/1", part, station,
                    {"note": "torch cleaned"}, id_read=False, protected=True)  # fmt: skip
                incident_window = (begin - 5.0, stop)
                leaves = resume  # held in the fixture while the operator looks at it
            free_at[s] = leaves
            ready = leaves + 1.0
        arrive = ready + 1.0
        occ = f"inspect/{part}"
        fails = c == bad or values[c, 6] < 0.03
        deviation = round((0.55 + 0.2 * values[c, 7]) if fails else 0.3 * values[c, 7], 3)
        add("plc", arrive, "part_at_inspection", occ, part, INSPECT, protected=c == bad)
        add("inspection", arrive, "inspection_result", occ, part, INSPECT,
            {"deviation_mm": deviation, "result": "FAIL" if fails else "PASS"},
            id_read=bool(reads[c, 3]) and c != bad, protected=c == bad)  # fmt: skip

    end_of_run = max(e.time for e in out)
    sample_times = np.arange(START + 1.0, end_of_run, 5.0)
    noise = value_rng.standard_normal((len(sample_times), len(STATIONS), 2))
    for k, t in enumerate(sample_times):
        for s, station in enumerate(STATIONS):
            temperature = 60.0 + 25 * s + 1.2 * noise[k, s, 0]
            if station == "WELD-02" and incident_window[0] <= t <= incident_window[1]:
                temperature += 45.0
            payload = {
                "temperature_c": round(temperature, 2),
                "pressure_bar": round(6.0 - s + 0.05 * noise[k, s, 1], 3),
            }
            out.append(TrueEvent("plc", float(t), "telemetry_sample", None, station, None,
                                 station, payload))  # fmt: skip
    out += anchor_events(list(PROFILES), config.noise.anchor_count, START, end_of_run)

    native, truth = record(out, PROFILES, config.noise, config.seed)
    adapters = {s: p.adapter for s, p in PROFILES.items()}
    return Scenario("manufacturing", native, adapters, SPEC), truth
