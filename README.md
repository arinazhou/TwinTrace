# TwinTrace

TwinTrace aligns event streams that describe the same activity but were recorded by different
systems on different clocks. It estimates each source's clock error, works out which records
describe the same occurrence, and says so when it cannot tell.

It works on any timestamped events: machine and sensor logs, robotics, environmental monitoring,
lab instruments or service logs. A new domain needs a configuration file, not new code.

![Timeline Explorer: raw and corrected timestamps for four sources, with one inspection record traced to its component](docs/timeline.png)

## The problem

When several systems observe the same thing, each records it with its own clock, sampling rate and
failure modes, and many records carry no shared ID. Joining them on timestamps goes wrong quietly:
with clocks a few seconds apart, a record attaches to the wrong event, and nothing looks broken.

TwinTrace treats this as an estimation and matching problem with measurable error:

- **Input:** several event streams, one of them chosen as the reference clock.
- **Output:** a clock model per source, one-to-one associations with confidence and evidence, and
  an explicit list of what could not be matched and why.

## Design principles

- **Unmatched is better than wrong.** A missing link is visible; a wrong one becomes a confident,
  false fact in everything built on it. When the evidence is unclear, TwinTrace does not guess.
- **Originals are never changed.** Corrected times are stored beside the raw ones, with the full
  source record.
- **Observed and inferred stay separate.** Every reconstructed value shows which record it came from
  and whether that link was recorded or inferred.
- **Order is not causation.** TwinTrace shows what happened when, not why.

## Quick start

Requires Python 3.11+ and Node 20.19+.

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -e '.[dev]'
(cd web && npm install && npm run build)
twintrace serve                 # http://127.0.0.1:8000
```

The dashboard opens on a preloaded example. For frontend development, run
`npm run dev` in `web/` next to `twintrace serve`.

Without the dashboard:

```bash
twintrace generate manufacturing --out data/demo     # CSV, JSON and JSONL files + project.json
twintrace align data/demo/project.json --out aligned.json
twintrace align data/demo/project.json --format jsonl --out aligned.jsonl
twintrace benchmark                                  # full experiment suite, under a minute on an M4
pytest && (cd web && npm test)
```

To align your own files, edit a `project.json`: it holds the field mappings, timestamp formats and
matching rules, so a new domain needs configuration rather than code.

As a library:

```python
from twintrace import StrategyConfig, align
from twintrace.synth import generate_manufacturing

scenario, _ = generate_manufacturing()
result = align(scenario.events(), scenario.spec, StrategyConfig(tolerance_s=3))
print(result.clocks["camera"].offset_s, len(result.associations))
```

## Architecture

```mermaid
flowchart LR
  F[CSV / JSON / JSONL] --> A[Adapters]
  S[Synthetic generator] --> A
  A --> E[Immutable events]
  subgraph core [Domain-agnostic engine]
    E --> D[Dedupe] --> C[Clock model] --> M[Constrained matching]
  end
  P[AlignmentSpec: rules, anchors] --> core
  M --> R[AlignmentResult]
  R --> V[Validation]
  R --> T[Timeline and replay]
  R --> X[JSON / JSONL export]
  S -. ground truth .-> B[Evaluation and benchmark]
  R --> B
  V & T & X & B --> API[FastAPI] --> UI[React dashboard]
```

| Module | Responsibility |
|---|---|
| `schema.py`, `adapters.py` | Event model; field mapping, timestamp and timezone normalization |
| `dedupe.py`, `clock.py`, `matching.py`, `engine.py` | The alignment engine |
| `validation.py`, `replay.py`, `export.py` | Diagnostics, state reconstruction, output |
| `synth/` | Production-line and acoustic-monitoring scenarios, fault injection |
| `evaluation.py`, `benchmark.py` | The only code that reads ground truth |
| `api.py`, `cli.py`, `web/` | Interfaces |

## Alignment method

| | Strategy | Rule |
|---|---|---|
| 1 | Raw timestamp | Same one-second bucket |
| 2 | Nearest neighbor | Closest reference event within a tolerance, one-to-one |
| 3 | Clock + constraints | Correct the clock, then match only compatible events |

Two ablations, *clock only* and *constraints only*, show what each half of strategy 3 contributes.

**Clock model.** Sources share synchronization markers. The offset is the median difference between
source and reference marker times, after rejecting outliers. A linear drift term (Theil–Sen slope)
is added only if it exceeds four standard errors, because a slope fitted to noise makes corrections
worse. If anchors are too few, or disagree by more than matching can tolerate, the clock is left
alone and the source is flagged.

**Matching.** Reference events are sorted and candidates within the tolerance found by binary
search. Candidates must agree on event type, and must not contradict each other on location or
entity ID. A missing ID is compatible with anything. Pairs confirmed by ID are settled first, which
narrows the choices for records without one.

**Ambiguity.** A pair is accepted only if it is the best option for both events and beats each
side's runner-up by a margin (0.5 s by default). Accepting a pair removes both events and may
resolve others, so this repeats until nothing changes. What remains is reported as ambiguous.

**Confidence** is a heuristic score for triage, not a calibrated probability.

[docs/design.md](docs/design.md) covers the reasoning and rejected alternatives in more depth.

## Example: tracing a failure on a production line

This example uses simulated data, so the right answer is known. Components move through `PRESS-01 → WELD-02 → MILL-03 → INSPECT-04`. The controller (PLC) is the
reference. The camera, operator log and inspection station have offsets of −0.6×, 1.5× and 1× the
configured value, plus jitter, dropped records, duplicates, late arrivals, misread IDs and broken
timestamps.

Midway, WELD-02 overheats while processing component C-0021. The camera sees a defect, the operator
stops the line, and the part fails inspection. The failing inspection record has no component ID.
At the default 7 s offset, nearest-neighbor matching assigns that failure to **C-0033**; clock
correction with constraints assigns it to **C-0021**, which is right.

Across all benchmark seeds, the incident's failed inspection was attributed as follows:

<!-- bench:incident -->
| Strategy | Correct component | Wrong component | Not attributed |
|---|---|---|---|
| 1. Raw timestamp | 0 | 9 | 11 |
| 2. Nearest neighbor | 0 | 20 | 0 |
| 3. Clock + constraints | 20 | 0 | 0 |
| ablation: clock only | 20 | 0 | 0 |
| ablation: constraints only | 0 | 19 | 1 |
<!-- /bench -->

## Experiments

Setup: <!-- bench:setup -->
20 seeds (0–19), 200 components per run. Python 3.13.7, NumPy 2.6.0, Darwin arm64, 10 cores.
<!-- /bench -->

Unless a table varies them: jitter σ 0.25 s (×3 for the operator, ×0.1 for the PLC), 5% missing, 3% duplicated, 3% late,
1% misread IDs, 0.5% unreadable timestamps, 60% of camera and inspection records carrying an ID,
6 anchors, 3 s tolerance. All strategies receive the same events after the same deduplication.
Ground truth is held in a separate object that `align()` has no parameter for. Tables are written
by `twintrace benchmark --update README.md`, from
[`benchmarks/results/latest.json`](benchmarks/results/latest.json).

Definitions: *recall* counts records with unreadable timestamps as misses. *Unmatched* and
*incorrect assoc.* are shares of all matchable non-reference events. *Time MAE* compares corrected
time with true time, so it includes irreducible jitter.

### Accuracy

<!-- bench:headline -->
| Offset | Strategy | Precision | Recall | F1 (± sd) | Time MAE (s) | Unmatched | Incorrect assoc. |
|---|---|---|---|---|---|---|---|
| 0 s | 1. Raw timestamp | 0.815 | 0.678 | 0.740 ± 0.017 | 0.228 | 0.203 | 0.148 |
| 0 s | 2. Nearest neighbor | 0.800 | 0.833 | 0.816 ± 0.020 | 0.228 | 0.004 | 0.199 |
| 0 s | 3. Clock + constraints | 1.000 | 0.978 | 0.989 ± 0.003 | 0.265 | 0.063 | 0.000 |
| 0 s | ablation: clock only | 0.771 | 0.802 | 0.786 ± 0.034 | 0.265 | 0.004 | 0.228 |
| 0 s | ablation: constraints only | 1.000 | 0.978 | 0.989 ± 0.003 | 0.228 | 0.063 | 0.000 |
| 2 s | 1. Raw timestamp | 0.025 | 0.010 | 0.015 ± 0.005 | 1.515 | 0.599 | 0.391 |
| 2 s | 2. Nearest neighbor | 0.096 | 0.100 | 0.098 ± 0.012 | 1.515 | 0.006 | 0.899 |
| 2 s | 3. Clock + constraints | 1.000 | 0.978 | 0.989 ± 0.003 | 0.265 | 0.063 | 0.000 |
| 2 s | ablation: clock only | 0.771 | 0.802 | 0.786 ± 0.034 | 0.265 | 0.004 | 0.228 |
| 2 s | ablation: constraints only | 0.968 | 0.930 | 0.948 ± 0.006 | 1.515 | 0.080 | 0.030 |
| 7 s | 1. Raw timestamp | 0.000 | 0.000 | 0.000 ± 0.000 | 5.295 | 0.549 | 0.451 |
| 7 s | 2. Nearest neighbor | 0.000 | 0.000 | 0.000 ± 0.000 | 5.295 | 0.011 | 0.989 |
| 7 s | 3. Clock + constraints | 1.000 | 0.978 | 0.989 ± 0.003 | 0.265 | 0.063 | 0.000 |
| 7 s | ablation: clock only | 0.771 | 0.802 | 0.786 ± 0.034 | 0.265 | 0.004 | 0.228 |
| 7 s | ablation: constraints only | 0.000 | 0.000 | 0.000 ± 0.000 | 5.295 | 0.588 | 0.412 |
<!-- /bench -->

### Clock offset

<!-- bench:offset -->
| F1 at clock offset (s) | 0 | 0.5 | 1 | 2 | 3 | 5 | 7 | 10 | 20 | 40 |
|---|---|---|---|---|---|---|---|---|---|---|
| 1. Raw timestamp | 0.740 | 0.551 | 0.258 | 0.015 | 0.000 | 0.000 | 0.000 | 0.000 | 0.000 | 0.000 |
| 2. Nearest neighbor | 0.816 | 0.669 | 0.395 | 0.098 | 0.074 | 0.006 | 0.000 | 0.000 | 0.000 | 0.000 |
| 3. Clock + constraints | 0.989 | 0.989 | 0.989 | 0.989 | 0.989 | 0.989 | 0.989 | 0.989 | 0.989 | 0.989 |
| ablation: clock only | 0.786 | 0.786 | 0.786 | 0.786 | 0.786 | 0.786 | 0.786 | 0.786 | 0.786 | 0.786 |
| ablation: constraints only | 0.989 | 0.989 | 0.986 | 0.948 | 0.826 | 0.331 | 0.000 | 0.000 | 0.000 | 0.000 |
<!-- /bench -->

### Jitter, clocks synchronized

<!-- bench:jitter -->
| F1 at jitter σ (s) | 0 | 0.1 | 0.25 | 0.5 | 1 | 1.5 | 2 | 3 |
|---|---|---|---|---|---|---|---|---|
| 1. Raw timestamp | 0.990 | 0.884 | 0.740 | 0.557 | 0.334 | 0.230 | 0.179 | 0.117 |
| 2. Nearest neighbor | 0.970 | 0.910 | 0.816 | 0.677 | 0.455 | 0.336 | 0.259 | 0.182 |
| 3. Clock + constraints | 0.989 | 0.989 | 0.989 | 0.984 | 0.959 | 0.899 | 0.808 | 0.668 |
| ablation: clock only | 0.970 | 0.896 | 0.786 | 0.618 | 0.402 | 0.291 | 0.226 | 0.167 |
| ablation: constraints only | 0.989 | 0.989 | 0.989 | 0.986 | 0.967 | 0.930 | 0.865 | 0.711 |
<!-- /bench -->

### Missing data, clocks synchronized

<!-- bench:missing -->
| F1 at missing rate | 0 | 0.05 | 0.1 | 0.2 | 0.3 | 0.4 | 0.5 |
|---|---|---|---|---|---|---|---|
| 1. Raw timestamp | 0.741 | 0.740 | 0.738 | 0.738 | 0.738 | 0.732 | 0.730 |
| 2. Nearest neighbor | 0.832 | 0.816 | 0.801 | 0.775 | 0.744 | 0.707 | 0.672 |
| 3. Clock + constraints | 0.989 | 0.989 | 0.989 | 0.989 | 0.989 | 0.989 | 0.989 |
| ablation: clock only | 0.803 | 0.786 | 0.779 | 0.748 | 0.716 | 0.692 | 0.663 |
| ablation: constraints only | 0.989 | 0.989 | 0.989 | 0.989 | 0.989 | 0.989 | 0.990 |
<!-- /bench -->

### Synchronization anchors, 7 s offset

<!-- bench:anchors -->
| F1 at anchor count | 0 | 1 | 2 | 3 | 4 | 6 | 10 | 20 |
|---|---|---|---|---|---|---|---|---|
| 1. Raw timestamp | 0.000 | 0.000 | 0.000 | 0.000 | 0.000 | 0.000 | 0.000 | 0.000 |
| 2. Nearest neighbor | 0.000 | 0.000 | 0.000 | 0.000 | 0.000 | 0.000 | 0.000 | 0.000 |
| 3. Clock + constraints | 0.000 | 0.000 | 0.801 | 0.980 | 0.990 | 0.989 | 0.989 | 0.989 |
| ablation: clock only | 0.000 | 0.000 | 0.624 | 0.745 | 0.797 | 0.786 | 0.808 | 0.813 |
| ablation: constraints only | 0.000 | 0.000 | 0.000 | 0.000 | 0.000 | 0.000 | 0.000 | 0.000 |
<!-- /bench -->

### Tolerance, 2 s offset

<!-- bench:tolerance -->
| F1 at tolerance (s) | 0.5 | 1 | 2 | 3 | 5 | 8 | 12 |
|---|---|---|---|---|---|---|---|
| 1. Raw timestamp | 0.015 | 0.015 | 0.015 | 0.015 | 0.015 | 0.015 | 0.015 |
| 2. Nearest neighbor | 0.002 | 0.037 | 0.098 | 0.098 | 0.098 | 0.098 | 0.098 |
| 3. Clock + constraints | 0.912 | 0.980 | 0.988 | 0.989 | 0.988 | 0.986 | 0.985 |
| ablation: clock only | 0.762 | 0.798 | 0.790 | 0.786 | 0.785 | 0.785 | 0.785 |
| ablation: constraints only | 0.004 | 0.255 | 0.882 | 0.948 | 0.948 | 0.947 | 0.946 |
<!-- /bench -->

### ID coverage, clocks synchronized

<!-- bench:ids -->
| F1 at ID read rate | 0 | 0.2 | 0.4 | 0.6 | 0.8 | 1 |
|---|---|---|---|---|---|---|
| 1. Raw timestamp | 0.740 | 0.740 | 0.740 | 0.740 | 0.740 | 0.740 |
| 2. Nearest neighbor | 0.816 | 0.816 | 0.816 | 0.816 | 0.816 | 0.816 |
| 3. Clock + constraints | 0.995 | 0.993 | 0.991 | 0.989 | 0.987 | 0.985 |
| ablation: clock only | 0.786 | 0.786 | 0.786 | 0.786 | 0.786 | 0.786 |
| ablation: constraints only | 0.995 | 0.993 | 0.991 | 0.989 | 0.987 | 0.985 |
<!-- /bench -->

### Clock drift: 24-hour acoustic monitoring scenario, 10 seeds

<!-- bench:drift -->
| Drift (ppm) | 0 | 10 | 20 | 50 | 100 | 200 |
|---|---|---|---|---|---|---|
| F1, offset only | 0.985 | 0.985 | 0.982 | 0.926 | 0.679 | 0.004 |
| F1, automatic drift model | 0.985 | 0.985 | 0.985 | 0.985 | 0.985 | 0.985 |
| Time MAE (s), offset only | 0.27 | 0.33 | 0.50 | 1.13 | 2.20 | 28.34 |
| Time MAE (s), automatic drift model | 0.27 | 0.32 | 0.32 | 0.27 | 0.27 | 0.27 |
<!-- /bench -->

### A different domain, same engine: acoustic monitoring at its defaults (20 s offset, 40 ppm drift)

<!-- bench:environmental -->
| Strategy | Precision | Recall | F1 | Time MAE (s) |
|---|---|---|---|---|
| 1. Raw timestamp | 0.000 | 0.000 | 0.000 | 21.788 |
| 2. Nearest neighbor | 0.000 | 0.000 | 0.000 | 21.788 |
| 3. Clock + constraints | 0.997 | 0.974 | 0.985 | 0.269 |
| ablation: clock only | 0.991 | 0.982 | 0.987 | 0.269 |
| ablation: constraints only | 0.000 | 0.000 | 0.000 | 21.788 |
<!-- /bench -->

### Execution time

Median of five runs of `align()` in one process, garbage collection paused. Generation, file parsing
and building export records are excluded.

<!-- bench:scaling -->
| Events | Strategy | Time (ms) | of which matching (ms) | Events/s |
|---|---|---|---|---|
| 1,480 | 1. Raw timestamp | 2.1 | 0.5 | 688,893 |
| 1,480 | 2. Nearest neighbor | 2.7 | 1.1 | 553,970 |
| 1,480 | 3. Clock + constraints | 3.3 | 1.4 | 448,587 |
| 14,286 | 1. Raw timestamp | 20.5 | 4.1 | 697,508 |
| 14,286 | 2. Nearest neighbor | 27.1 | 10.2 | 527,976 |
| 14,286 | 3. Clock + constraints | 29.3 | 11.2 | 487,979 |
| 71,236 | 1. Raw timestamp | 129.0 | 23.7 | 552,145 |
| 71,236 | 2. Nearest neighbor | 165.9 | 59.7 | 429,507 |
| 71,236 | 3. Clock + constraints | 177.1 | 69.6 | 402,174 |
| 284,626 | 1. Raw timestamp | 540.5 | 95.0 | 526,564 |
| 284,626 | 2. Nearest neighbor | 700.0 | 249.9 | 406,608 |
| 284,626 | 3. Clock + constraints | 776.6 | 321.9 | 366,524 |
<!-- /bench -->

### What the results show

- **Clock correction and constraints solve different problems.** Constraints alone match strategy 3
  while clocks agree, then collapse once the offset passes the tolerance. Clock correction alone is
  unaffected by offset but confuses stations that finish at similar times.
- **A wider tolerance does not rescue the baselines.** The nearest event in time is still the wrong
  one.
- **Correcting a good clock costs a little.** With no real offset, correction adds its own
  estimation error: time MAE rises slightly, and clock-only does worse than plain nearest-neighbor.
- **Refusing contradictions costs recall.** On the acoustic data, clock-only slightly beats strategy
  3 on F1, because strategy 3 rejects records whose misread ID contradicts the reference. For the
  same reason, reading *more* IDs slightly lowers F1 on the production line: each ID read is another
  chance of a misread.
- **The precision of 1.000 describes this scenario, not the method.** Components pass each station
  several seconds apart, so correct location and type leave little to confuse. It falls as jitter
  approaches that spacing.

## Where it fails

- **No anchors.** With fewer than two shared markers there is no correction, and at a 7 s offset F1
  is zero. The source is flagged and its confidence halved, but the matches are still wrong.
- **Few anchors.** Two or three often work, but one bad marker cannot be told from a good one.
- **Jitter close to event spacing.** Order becomes unrecoverable from time alone.
- **Clock resets.** A reset mid-recording fits neither an offset nor a line. In simulation (6 or 10
  anchors, 0.25 s jitter), resets of 20 s or more were always flagged and 10 s ones usually, but
  **resets of 5 s or less went unnoticed**, leaving a wrong correction reported as good.
- **Missing reference events.** Everything is matched to the reference, so two other sources cannot
  be linked to each other when the reference missed the occurrence.
- **Constant reporting delay.** An operator who always logs four seconds late looks the same as an
  offset only if anchors share that delay. If not, matches are biased.

## Design trade-offs

| Choice | Gain | Cost |
|---|---|---|
| One reference source | Simple, explainable, one matching problem per source | Depends on reference coverage |
| Mutual-best matching, not optimal assignment | Fast, and gives a natural definition of ambiguous | Can miss the globally cheapest assignment |
| ID contradictions are never matched | No false link through a misread ID | Lower recall |
| Batch, in memory | No infrastructure | Not for live streams or data larger than memory |
| Synthetic data | Exact ground truth, controlled faults | Real faults are messier and correlated |

## Future directions

- Piecewise clock models that detect resets.
- Estimating offsets from ID-confirmed events when anchors are missing.
- Calibrating confidence against ground truth, so it can be read as a probability.
- Linking non-reference sources directly when the reference has a gap.
- Incremental alignment with bounded lateness.
- Evaluation on public recordings with independently verified timing.

## License

[MIT](LICENSE)
