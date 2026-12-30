"""HTTP API for the dashboard. Stateless: a run is fully described by its request."""

from __future__ import annotations

import json
from functools import lru_cache
from typing import Annotated, Any, Literal

from fastapi import FastAPI, HTTPException, Query, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, model_validator

from . import benchmark
from .cli import RESULTS, ROOT
from .engine import AlignmentResult, align
from .evaluation import evaluate, is_correct
from .export import build_export, to_json, to_jsonl
from .replay import EntityState, Timeline
from .schema import StrategyConfig
from .synth import (
    EnvironmentalConfig,
    GroundTruth,
    ManufacturingConfig,
    NoiseConfig,
    generate_environmental,
    generate_manufacturing,
)
from .validation import validate

app = FastAPI(title="TwinTrace", version="0.1.0")


class RunRequest(BaseModel):
    scenario: Literal["manufacturing", "environmental"] = "manufacturing"
    size: int = Field(default=40, ge=5, le=500, description="Components, or hours of recording")
    seed: int = Field(default=7, ge=0, le=2**31)
    noise: NoiseConfig = NoiseConfig()
    strategy: StrategyConfig = StrategyConfig()

    @model_validator(mode="after")
    def _limit_environmental_size(self) -> RunRequest:
        if self.scenario == "environmental" and self.size > 72:
            raise ValueError("environmental runs are limited to 72 hours")
        return self


@lru_cache(maxsize=32)
def _run(request_json: str) -> tuple[AlignmentResult, GroundTruth]:
    r = RunRequest.model_validate_json(request_json)
    if r.scenario == "manufacturing":
        scenario, truth = generate_manufacturing(
            ManufacturingConfig(components=r.size, seed=r.seed, noise=r.noise)
        )
    else:
        scenario, truth = generate_environmental(
            EnvironmentalConfig(hours=r.size, seed=r.seed, noise=r.noise)
        )
    return align(scenario.events(), scenario.spec, r.strategy), truth


def run(request: RunRequest) -> tuple[AlignmentResult, GroundTruth]:
    return _run(request.model_dump_json())


@app.get("/api/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@app.post("/api/run")
def run_scenario(request: RunRequest) -> dict[str, Any]:
    result, truth = run(request)
    comparison = []
    for name in benchmark.ALL:
        other, _ = run(
            request.model_copy(
                update={"strategy": request.strategy.model_copy(update={"name": name})}
            )
        )
        comparison.append(evaluate(other, truth).model_dump())
    # Synthetic data has an answer key, so the dashboard can mark wrong associations.
    correct = {
        a.record_id: is_correct(a.record_id, a.reference_record_id, truth)
        for a in result.associations
    }
    return {
        "events": [e.model_dump(mode="json") for e in result.aligned_events()],
        "associations": [a.model_dump() for a in result.associations],
        "clocks": [c.model_dump() for c in result.clocks.values()],
        "quality": validate(result).model_dump(),
        "reference_source": result.spec.reference_source,
        "comparison": comparison,
        "evaluation": {
            "association_correct": correct,
            "true_entity": {r: t.entity_id for r, t in truth.records.items()},
            "injected_offsets_s": truth.offsets_s,
        },
    }


class StateRequest(BaseModel):
    run: RunRequest
    entity_id: str
    time: float


@app.post("/api/state")
def state(request: StateRequest) -> EntityState:
    result, _ = run(request.run)
    return Timeline(result.aligned_events()).state_at(request.entity_id, request.time)


@app.post("/api/export")
def export(
    request: RunRequest, format: Annotated[Literal["json", "jsonl"], Query()] = "json"
) -> Response:
    result, _ = run(request)
    data = build_export(result)
    if format == "jsonl":
        return Response(to_jsonl(data), media_type="application/x-ndjson")
    return Response(to_json(data), media_type="application/json")


class SweepRequest(BaseModel):
    parameter: Literal[tuple(benchmark.SWEEPS)]  # type: ignore[valid-type]
    components: int = Field(default=60, ge=5, le=300)
    seeds: int = Field(default=3, ge=1, le=10)


@app.post("/api/benchmark/sweep")
def live_sweep(request: SweepRequest) -> list[dict[str, Any]]:
    return benchmark.sweep(
        request.parameter,
        benchmark.SWEEPS[request.parameter],
        list(range(request.seeds)),
        request.components,
        base=benchmark.SWEEP_BASE.get(request.parameter),
    )


@app.get("/api/benchmark/results")
def saved_results() -> dict[str, Any]:
    if not RESULTS.exists():
        raise HTTPException(404, "No saved results. Run `twintrace benchmark` first.")
    return json.loads(RESULTS.read_text())


# Mounted last so it cannot shadow the API. Absent until the frontend has been built.
if (ROOT / "web" / "dist").is_dir():
    app.mount("/", StaticFiles(directory=ROOT / "web" / "dist", html=True))
