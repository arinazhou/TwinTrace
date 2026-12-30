"""Reproducible experiments. Every number in the README comes from this module's output.

Accuracy is averaged over seeds; all strategies see the same events for a given seed.
Accuracy runs are independent, so the suite spreads them over processes. Timing is measured
separately, afterwards and one run at a time, because contention would distort it. It covers
`align` only (dedupe + clock + matching), not generation or file parsing.
"""

from __future__ import annotations

import csv
import gc
import io
import os
import platform
import statistics
from collections.abc import Callable, Iterable
from concurrent.futures import ProcessPoolExecutor
from typing import Any

import numpy as np

from .engine import align
from .evaluation import evaluate, is_correct
from .schema import StrategyConfig
from .synth import (
    EnvironmentalConfig,
    ManufacturingConfig,
    NoiseConfig,
    generate_environmental,
    generate_manufacturing,
)

STRATEGIES = ["raw", "nearest", "constrained"]
ABLATIONS = ["clock_only", "constraints_only"]
ALL = [*STRATEGIES, *ABLATIONS]
AVERAGED = ["precision", "recall", "f1", "timestamp_mae_s", "unmatched_rate", "ambiguous_rate",
            "incorrect_association_rate", "execution_ms", "throughput_eps"]  # fmt: skip
TIMING = ("execution_ms", "throughput_eps")

NOISE_PARAMETERS = ["clock_offset_s", "jitter_s", "missing_rate", "duplicate_rate",
                    "out_of_order_rate", "id_error_rate", "anchor_count"]  # fmt: skip
SWEEPS: dict[str, list[float]] = {
    "clock_offset_s": [0, 0.5, 1, 2, 3, 5, 7, 10, 20, 40],
    "jitter_s": [0, 0.1, 0.25, 0.5, 1, 1.5, 2, 3],
    "missing_rate": [0, 0.05, 0.1, 0.2, 0.3, 0.4, 0.5],
    "id_read_rate": [0, 0.2, 0.4, 0.6, 0.8, 1.0],
    "anchor_count": [0, 1, 2, 3, 4, 6, 10, 20],
    "tolerance_s": [0.5, 1, 2, 3, 5, 8, 12],
}
# Sweeps of other factors hold the clocks synchronized, the best case for the baselines; at a
# large offset they score 0 everywhere and the sweep would say nothing about them. Anchors only
# matter when there is an offset, and a wider tolerance is the baselines' remedy for a small one.
SWEEP_BASE: dict[str, dict[str, Any]] = {
    "jitter_s": {"clock_offset_s": 0.0},
    "missing_rate": {"clock_offset_s": 0.0},
    "id_read_rate": {"clock_offset_s": 0.0},
    "anchor_count": {"clock_offset_s": 7.0},
    "tolerance_s": {"clock_offset_s": 2.0},
}

# Applies a function to many jobs: the builtin `map`, or a process pool's.
Mapper = Callable[[Callable, Iterable], Iterable]


def manufacturing_config(components: int, seed: int, **overrides: Any) -> ManufacturingConfig:
    noise = {k: v for k, v in overrides.items() if k in NoiseConfig.model_fields}
    rest = {k: v for k, v in overrides.items() if k not in noise}
    if "anchor_count" in noise:
        noise["anchor_count"] = int(noise["anchor_count"])
    return ManufacturingConfig(components=components, seed=seed, noise=NoiseConfig(**noise), **rest)


def _aggregate(rows: list[dict[str, Any]]) -> dict[str, Any]:
    out: dict[str, Any] = {"runs": len(rows)}
    for key in AVERAGED:
        # Precision is undefined in runs that predicted nothing; average the runs that did.
        values = [r[key] for r in rows if r[key] is not None]
        out[key] = statistics.fmean(values) if values else None
        out[f"{key}_sd"] = statistics.stdev(values) if len(values) > 1 else 0.0
    return out


def _generate(domain: str, settings: dict[str, Any], seed: int) -> tuple:
    if domain == "manufacturing":
        return generate_manufacturing(manufacturing_config(seed=seed, **settings))
    return generate_environmental(EnvironmentalConfig(seed=seed, **settings))


def _run_seed(job: tuple) -> list[dict[str, Any]]:
    """All strategies on one seed's data. Module-level and picklable, for process pools."""
    domain, settings, seed, strategies, config = job
    scenario, truth = _generate(domain, settings, seed)
    events = scenario.events()
    return [
        evaluate(align(events, scenario.spec, StrategyConfig(name=s, **config)), truth).model_dump()
        for s in strategies
    ]


def compare(
    domain: str,
    settings: dict[str, Any],
    seeds: list[int],
    strategies: list[str] | None = None,
    mapper: Mapper = map,
    **config: Any,
) -> list[dict[str, Any]]:
    """Run each strategy on identical data for every seed and average the metrics."""
    strategies = strategies or ALL
    jobs = [(domain, settings, seed, strategies, config) for seed in seeds]
    per_seed = list(mapper(_run_seed, jobs))
    return [
        {"strategy": s, **_aggregate([rows[k] for rows in per_seed])}
        for k, s in enumerate(strategies)
    ]


def sweep(
    parameter: str,
    values: list[float],
    seeds: list[int],
    components: int = 200,
    strategies: list[str] | None = None,
    base: dict[str, Any] | None = None,
    mapper: Mapper = map,
) -> list[dict[str, Any]]:
    out = []
    for value in values:
        settings = {"components": components, **(base or {})}
        config = {}
        (config if parameter == "tolerance_s" else settings)[parameter] = value
        rows = compare("manufacturing", settings, seeds, strategies, mapper, **config)
        out += [{"parameter": parameter, "value": value, **row} for row in rows]
    return out


def _blame(job: tuple) -> dict[str, str]:
    settings, seed = job
    scenario, truth = _generate("manufacturing", settings, seed)
    events = scenario.events()
    target = f"inspect/C-{settings['components'] // 2 + 1:04d}"
    records = {r for r, t in truth.records.items()
               if t.occurrence == target and r.startswith("inspection#")}  # fmt: skip
    out = {}
    for name in ALL:
        result = align(events, scenario.spec, StrategyConfig(name=name))
        found = [a for a in result.associations if a.record_id in records]
        if not found:
            out[name] = "unattributed"
        elif is_correct(found[0].record_id, found[0].reference_record_id, truth):
            out[name] = "correct"
        else:
            out[name] = "wrong"
    return out


def incident_attribution(
    seeds: list[int], components: int, mapper: Mapper = map, **settings: Any
) -> list[dict]:
    """Which component does each strategy blame for the incident's inspection failure?"""
    jobs = [({"components": components, **settings}, seed) for seed in seeds]
    outcomes = list(mapper(_blame, jobs))
    return [
        {"strategy": s, **{kind: sum(o[s] == kind for o in outcomes)
                           for kind in ("correct", "wrong", "unattributed")}}
        for s in ALL
    ]  # fmt: skip


def drift_experiment(
    values: list[float], seeds: list[int], mapper: Mapper = map
) -> list[dict[str, Any]]:
    """Offset-only vs automatic drift model on 24 h recordings, where drift accumulates."""
    out = []
    for ppm in values:
        noise = NoiseConfig(clock_offset_s=20, drift_ppm=ppm, jitter_s=0.3, anchor_count=12)
        for model in ("offset", "auto"):
            (row,) = compare("environmental", {"noise": noise}, seeds, ["constrained"], mapper,
                             clock_model=model)  # fmt: skip
            out.append({"parameter": "drift_ppm", "value": ppm, **row, "clock_model": model})
    return out


def scaling(sizes: list[int], repeats: int = 5) -> list[dict[str, Any]]:
    """Median of `repeats` runs after one discarded warm-up run.

    The garbage collector is paused while timing, as `timeit` does: otherwise its passes over
    the (large, unrelated) list of input events land on arbitrary runs.
    """
    out = []
    for components in sizes:
        scenario, truth = generate_manufacturing(manufacturing_config(components, 0))
        events = scenario.events()
        for name in STRATEGIES:
            config = StrategyConfig(name=name)
            align(events, scenario.spec, config)
            gc.collect()
            gc.disable()
            try:
                results = [align(events, scenario.spec, config) for _ in range(repeats)]
            finally:
                gc.enable()
            timing = {
                stage: statistics.median(r.timings_ms[stage] for r in results)
                for stage in ("dedupe", "clock", "match", "total")
            }
            out.append(
                {
                    "strategy": name,
                    "components": components,
                    "events": len(events),
                    "f1": evaluate(results[0], truth).f1,
                    "execution_ms": timing["total"],
                    "stages_ms": timing,
                    "throughput_eps": len(events) / (timing["total"] / 1e3),
                }
            )
    return out


def _without_timing(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Drop timings taken while other processes were running; `scaling` has the valid ones."""
    return [{k: v for k, v in r.items() if not k.startswith(TIMING)} for r in rows]


def run_suite(
    quick: bool = False, workers: int | None = None, log: Callable[[str], None] = lambda _: None
) -> dict[str, Any]:
    seeds = list(range(3 if quick else 20))
    components = 60 if quick else 200
    sizes = [100, 1000] if quick else [100, 1000, 5000, 20_000]
    # Leave two cores free so the machine stays usable.
    workers = workers or max(1, min(8, (os.cpu_count() or 2) - 2))

    results: dict[str, Any] = {
        "meta": {
            "seeds": seeds,
            "components": components,
            "defaults": ManufacturingConfig().model_dump(exclude={"seed", "components"}),
            "sweep_base": SWEEP_BASE,
            "strategy_defaults": StrategyConfig().model_dump(exclude={"name"}),
            "python": platform.python_version(),
            "numpy": np.__version__,
            "machine": f"{platform.system()} {platform.machine()}, {os.cpu_count()} cores",
        }
    }
    with ProcessPoolExecutor(workers) as pool:
        log(f"accuracy experiments on {workers} processes")
        results["headline"] = [
            {"clock_offset_s": offset, **row}
            for offset in (0.0, 2.0, 7.0)
            for row in _without_timing(
                compare("manufacturing", {"components": components, "clock_offset_s": offset},
                        seeds, mapper=pool.map)
            )
        ]  # fmt: skip
        results["incident"] = incident_attribution(seeds, components, pool.map)
        results["sweeps"] = {
            p: _without_timing(
                sweep(p, values, seeds, components, base=SWEEP_BASE.get(p), mapper=pool.map)
            )
            for p, values in SWEEPS.items()
        }
        results["drift"] = _without_timing(
            drift_experiment([0, 10, 20, 50, 100, 200], seeds[: 3 if quick else 10], pool.map)
        )
        results["environmental"] = _without_timing(
            compare("environmental", {}, seeds, mapper=pool.map)
        )
    log("timing, single process")
    results["scaling"] = scaling(sizes)
    return results


def to_csv(rows: list[dict[str, Any]]) -> str:
    columns = list(dict.fromkeys(k for r in rows for k in r if not isinstance(r[k], dict)))
    buffer = io.StringIO()
    writer = csv.DictWriter(buffer, fieldnames=columns, extrasaction="ignore")
    writer.writeheader()
    writer.writerows(rows)
    return buffer.getvalue()


# --- README tables -----------------------------------------------------------------------

LABELS = {
    "raw": "1. Raw timestamp",
    "nearest": "2. Nearest neighbor",
    "constrained": "3. Clock + constraints",
    "clock_only": "ablation: clock only",
    "constraints_only": "ablation: constraints only",
}


def _pct(v: float | None) -> str:
    return "n/a" if v is None else f"{v:.3f}"


def _table(header: list[str], rows: list[list[str]]) -> str:
    lines = ["| " + " | ".join(header) + " |", "|" + "---|" * len(header)]
    return "\n".join(lines + ["| " + " | ".join(r) + " |" for r in rows])


def _f1_grid(rows: list[dict], label: str) -> str:
    values = list(dict.fromkeys(r["value"] for r in rows))
    f1 = {(r["strategy"], r["value"]): r["f1"] for r in rows}
    return _table(
        [label, *(f"{v:g}" for v in values)],
        [[LABELS[s], *(f"{f1[s, v]:.3f}" for v in values)] for s in ALL],
    )


def markdown_tables(r: dict[str, Any]) -> dict[str, str]:
    meta = r["meta"]
    headline = _table(
        ["Offset", "Strategy", "Precision", "Recall", "F1 (± sd)", "Time MAE (s)", "Unmatched",
         "Incorrect assoc."],
        [[f"{x['clock_offset_s']:g} s", LABELS[x["strategy"]], _pct(x["precision"]),
          _pct(x["recall"]), f"{x['f1']:.3f} ± {x['f1_sd']:.3f}", f"{x['timestamp_mae_s']:.3f}",
          _pct(x["unmatched_rate"]), _pct(x["incorrect_association_rate"])]
         for x in r["headline"]],
    )  # fmt: skip
    drift = {(x["clock_model"], x["value"]): x for x in r["drift"]}
    ppms = list(dict.fromkeys(x["value"] for x in r["drift"]))
    return {
        "setup": (
            f"{len(meta['seeds'])} seeds (0–{meta['seeds'][-1]}), {meta['components']} components "
            f"per run. Python {meta['python']}, NumPy {meta['numpy']}, {meta['machine']}."
        ),
        "headline": headline,
        "incident": _table(
            ["Strategy", "Correct component", "Wrong component", "Not attributed"],
            [[LABELS[x["strategy"]], str(x["correct"]), str(x["wrong"]), str(x["unattributed"])]
             for x in r["incident"]],
        ),  # fmt: skip
        "offset": _f1_grid(r["sweeps"]["clock_offset_s"], "F1 at clock offset (s)"),
        "jitter": _f1_grid(r["sweeps"]["jitter_s"], "F1 at jitter σ (s)"),
        "missing": _f1_grid(r["sweeps"]["missing_rate"], "F1 at missing rate"),
        "ids": _f1_grid(r["sweeps"]["id_read_rate"], "F1 at ID read rate"),
        "anchors": _f1_grid(r["sweeps"]["anchor_count"], "F1 at anchor count"),
        "tolerance": _f1_grid(r["sweeps"]["tolerance_s"], "F1 at tolerance (s)"),
        "drift": _table(
            ["Drift (ppm)", *(f"{p:g}" for p in ppms)],
            [[f"F1, {name}", *(f"{drift[m, p]['f1']:.3f}" for p in ppms)]
             for m, name in (("offset", "offset only"), ("auto", "automatic drift model"))]
            + [[f"Time MAE (s), {name}", *(f"{drift[m, p]['timestamp_mae_s']:.2f}" for p in ppms)]
               for m, name in (("offset", "offset only"), ("auto", "automatic drift model"))],
        ),  # fmt: skip
        "environmental": _table(
            ["Strategy", "Precision", "Recall", "F1", "Time MAE (s)"],
            [[LABELS[x["strategy"]], _pct(x["precision"]), _pct(x["recall"]), _pct(x["f1"]),
              f"{x['timestamp_mae_s']:.3f}"] for x in r["environmental"]],
        ),  # fmt: skip
        "scaling": _table(
            ["Events", "Strategy", "Time (ms)", "of which matching (ms)", "Events/s"],
            [[f"{x['events']:,}", LABELS[x["strategy"]], f"{x['execution_ms']:.1f}",
              f"{x['stages_ms']['match']:.1f}", f"{x['throughput_eps']:,.0f}"]
             for x in r["scaling"]],
        ),  # fmt: skip
    }


def update_markdown(text: str, results: dict[str, Any]) -> str:
    """Replace each `<!-- bench:NAME -->...<!-- /bench -->` block with generated content."""
    for name, table in markdown_tables(results).items():
        start, end = f"<!-- bench:{name} -->", "<!-- /bench -->"
        if start in text:
            head, rest = text.split(start, 1)
            _, tail = rest.split(end, 1)
            text = f"{head}{start}\n{table}\n{end}{tail}"
    return text
