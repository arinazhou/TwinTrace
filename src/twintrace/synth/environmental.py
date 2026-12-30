"""Synthetic acoustic monitoring network: gateway, field recorders and maintenance log.

Different sources, event types and time scale (a day rather than minutes), with recorder
clocks that drift. It runs on the same engine with only a different `AlignmentSpec`.
"""

from __future__ import annotations

import numpy as np
from pydantic import BaseModel, Field

from ..adapters import AdapterConfig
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


class EnvironmentalConfig(BaseModel):
    sites: int = Field(default=4, ge=1, le=100)
    hours: float = Field(default=24.0, gt=0, le=24 * 30)
    seed: int = Field(default=7, ge=0, le=2**31)
    noise: NoiseConfig = NoiseConfig(
        clock_offset_s=20.0, drift_ppm=40.0, jitter_s=0.3, anchor_count=12
    )


SPEC = AlignmentSpec(
    reference_source="gateway",
    rules=[
        MatchRule(source_type="recorder", event_type="detection",
                  reference_types=["acoustic_trigger"]),
        MatchRule(source_type="maintenance", event_type="battery_swap",
                  reference_types=["power_cycle"]),
    ],
    expected=[ExpectedObservation(reference_type="acoustic_trigger", source_id="recorder")],
    sampled_types=["sensor_sample"],
)  # fmt: skip


def _encode(fmt: str):
    def encode(r: dict) -> dict:
        t = r["time"]
        return {
            "event_id": r["event_id"],
            "timestamp": None if t is None else format_time(t, fmt),
            "event_type": r["event_type"],
            "entity_id": r["entity_id"],
            "location": r["location"],
        } | r["payload"]

    return encode


PROFILES = {
    "gateway": SourceProfile(
        AdapterConfig(source_id="gateway", source_type="gateway", format="jsonl",
                      timestamp_format="epoch_s"),
        _encode("epoch_s"), jitter_scale=0.1,
    ),
    "recorder": SourceProfile(
        AdapterConfig(source_id="recorder", source_type="recorder", format="json"),
        _encode("iso"), offset_scale=1.0, drift_scale=1.0,
    ),
    "maintenance": SourceProfile(
        AdapterConfig(source_id="maintenance", source_type="maintenance", format="json"),
        _encode("iso"), offset_scale=-1.5, jitter_scale=4.0,
    ),
}  # fmt: skip


def generate_environmental(
    config: EnvironmentalConfig | None = None,
) -> tuple[Scenario, GroundTruth]:
    config = config or EnvironmentalConfig()
    rng = np.random.default_rng([config.seed, 2])
    duration = config.hours * 3600
    out: list[TrueEvent] = []
    for s in range(config.sites):
        site, unit = f"SITE-{s + 1:02d}", f"REC-{s + 1:02d}"
        # Calls come in bouts: short gaps inside a bout make association non-trivial.
        t, k = START + rng.exponential(300), 0
        while t < START + duration:
            for _ in range(rng.integers(1, 6)):
                occ = f"{site}/call/{k}"
                level = round(float(rng.uniform(35, 80)), 1)
                out.append(TrueEvent("gateway", t, "acoustic_trigger", occ, unit, unit, site,
                                     {"level_db": level}))  # fmt: skip
                read = unit if rng.random() < 0.7 else None
                score = round(float(rng.uniform(0.5, 0.99)), 3)
                out.append(TrueEvent("recorder", t, "detection", occ, read, unit, site,
                                     {"label": "call_type_a", "score": score}))  # fmt: skip
                k += 1
                t += 2.0 + rng.exponential(8.0)
            t += rng.exponential(600)
        swap = START + duration * rng.uniform(0.2, 0.8)
        occ = f"{site}/swap"
        out.append(TrueEvent("gateway", swap, "power_cycle", occ, unit, unit, site))
        out.append(TrueEvent("maintenance", swap, "battery_swap", occ, None, unit, site,
                             {"technician_note": "battery replaced"}))  # fmt: skip
        for t in np.arange(START, START + duration, 900.0):
            volts = round(float(rng.normal(12.4, 0.05)), 2)
            out.append(TrueEvent("gateway", float(t), "sensor_sample", None, unit, unit, site,
                                 {"battery_v": volts}))  # fmt: skip
    out += anchor_events(list(PROFILES), config.noise.anchor_count, START, START + duration)
    native, truth = record(out, PROFILES, config.noise, config.seed)
    adapters = {s: p.adapter for s, p in PROFILES.items()}
    return Scenario("environmental", native, adapters, SPEC), truth
