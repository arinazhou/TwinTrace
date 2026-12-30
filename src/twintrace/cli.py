"""Command line: generate a dataset, align files, run benchmarks, serve the dashboard."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from pydantic import BaseModel

from . import benchmark
from .adapters import AdapterConfig, read_file, write_file
from .engine import align
from .export import build_export, to_json, to_jsonl
from .schema import AlignmentSpec, StrategyConfig
from .synth import (
    EnvironmentalConfig,
    ManufacturingConfig,
    generate_environmental,
    generate_manufacturing,
)

ROOT = Path(__file__).resolve().parents[2]
RESULTS = ROOT / "benchmarks" / "results" / "latest.json"


class ProjectSource(BaseModel):
    path: str
    adapter: AdapterConfig


class Project(BaseModel):
    """An alignment job described entirely in a file: no code needed for a new domain."""

    sources: list[ProjectSource]
    spec: AlignmentSpec
    strategy: StrategyConfig = StrategyConfig()


def cmd_generate(args: argparse.Namespace) -> None:
    if args.scenario == "manufacturing":
        scenario, truth = generate_manufacturing(ManufacturingConfig(seed=args.seed))
    else:
        scenario, truth = generate_environmental(EnvironmentalConfig(seed=args.seed))
    out = Path(args.out)
    (out / "evaluation_only").mkdir(parents=True, exist_ok=True)
    sources = []
    for source, cfg in scenario.adapters.items():
        path = f"{source}.{cfg.format}"
        write_file(out / path, scenario.native[source], cfg.format)
        sources.append(ProjectSource(path=path, adapter=cfg))
    project = Project(sources=sources, spec=scenario.spec)
    (out / "project.json").write_text(project.model_dump_json(indent=2))
    (out / "evaluation_only" / "ground_truth.json").write_text(
        json.dumps({r: vars(t) for r, t in truth.records.items()}, indent=1)
    )
    print(f"Wrote {len(sources)} sources and project.json to {out}")


def cmd_align(args: argparse.Namespace) -> None:
    path = Path(args.project)
    project = Project.model_validate_json(path.read_text())
    if args.strategy:
        project.strategy.name = args.strategy
    events = [e for s in project.sources for e in read_file(path.parent / s.path, s.adapter)]
    result = align(events, project.spec, project.strategy)
    export = build_export(result)
    text = to_jsonl(export) if args.format == "jsonl" else to_json(export)
    if args.out:
        Path(args.out).write_text(text)
    else:
        print(text)
    log = sys.stderr
    print(f"{len(events)} events, {len(result.associations)} associations", file=log)
    for s in export["validation"]["sources"]:
        clock = result.clocks[s["source_id"]]
        print(f"  {s['source_id']:<12} clock {clock.status:<21} {clock.offset_s:+8.2f} s   "
              f"matched {s['matched']}/{s['matchable']}   ambiguous {s['ambiguous']}   "
              f"issues {s['issues']}", file=log)  # fmt: skip


def cmd_benchmark(args: argparse.Namespace) -> None:
    if args.render_only:
        results = json.loads(Path(args.out).read_text())
    else:
        results = benchmark.run_suite(
            args.quick, args.workers, log=lambda m: print(f"  {m}", file=sys.stderr)
        )
        Path(args.out).parent.mkdir(parents=True, exist_ok=True)
        Path(args.out).write_text(json.dumps(results, indent=1))
        print(f"Wrote {args.out}")
    for name in args.update:
        path = Path(name)
        path.write_text(benchmark.update_markdown(path.read_text(), results))
        print(f"Updated tables in {path}")
    print(benchmark.markdown_tables(results)["headline"])


def cmd_serve(args: argparse.Namespace) -> None:
    import uvicorn

    uvicorn.run("twintrace.api:app", host=args.host, port=args.port, log_level="warning")


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="twintrace", description=__doc__)
    sub = parser.add_subparsers(required=True)

    p = sub.add_parser("generate", help="write a synthetic dataset and its project.json")
    p.add_argument("scenario", choices=["manufacturing", "environmental"])
    p.add_argument("--out", default="data/demo")
    p.add_argument("--seed", type=int, default=7)
    p.set_defaults(run=cmd_generate)

    p = sub.add_parser("align", help="align the files listed in a project.json")
    p.add_argument("project")
    p.add_argument("--strategy", choices=benchmark.ALL)
    p.add_argument("--format", choices=["json", "jsonl"], default="json")
    p.add_argument("--out")
    p.set_defaults(run=cmd_align)

    p = sub.add_parser("benchmark", help="run the experiment suite")
    p.add_argument("--quick", action="store_true", help="few seeds, small sizes")
    p.add_argument("--workers", type=int, help="processes for accuracy runs (default: cores - 2)")
    p.add_argument("--out", default=str(RESULTS))
    p.add_argument("--update", nargs="*", default=[], metavar="FILE.md")
    p.add_argument("--render-only", action="store_true", help="reuse the saved results")
    p.set_defaults(run=cmd_benchmark)

    p = sub.add_parser("serve", help="run the API and dashboard")
    p.add_argument("--host", default="127.0.0.1")
    p.add_argument("--port", type=int, default=8000)
    p.set_defaults(run=cmd_serve)

    args = parser.parse_args(argv)
    args.run(args)


if __name__ == "__main__":
    main()
