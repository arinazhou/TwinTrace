import json

import pytest

from twintrace import StrategyConfig, align
from twintrace.evaluation import evaluate, is_correct
from twintrace.synth import (
    EnvironmentalConfig,
    ManufacturingConfig,
    NoiseConfig,
    generate_environmental,
    generate_manufacturing,
)

GENERATORS = [
    (generate_manufacturing, ManufacturingConfig),
    (generate_environmental, EnvironmentalConfig),
]
CLEAN = NoiseConfig(clock_offset_s=0, jitter_s=0, missing_rate=0, duplicate_rate=0,
                    out_of_order_rate=0, id_error_rate=0, invalid_timestamp_rate=0)  # fmt: skip


@pytest.mark.parametrize(("generate", "config"), GENERATORS)
def test_generation_is_deterministic(generate, config):
    a, truth_a = generate(config(seed=3))
    b, truth_b = generate(config(seed=3))
    c, _ = generate(config(seed=4))
    assert a.native == b.native and truth_a == truth_b
    assert a.native != c.native


def test_native_records_do_not_leak_ground_truth(demo):
    scenario, truth = demo
    text = json.dumps(scenario.native)
    assert not any(t.occurrence in text for t in truth.records.values() if t.occurrence)


def test_truth_covers_every_record(demo):
    scenario, truth = demo
    assert {e.record_id for e in scenario.events()} == truth.records.keys()


def test_raising_one_fault_rate_leaves_the_others_alone():
    def ids(rate):
        noise = NoiseConfig(missing_rate=rate, duplicate_rate=0, out_of_order_rate=0)
        scenario, _ = generate_manufacturing(ManufacturingConfig(noise=noise))
        return {r["event_id"]: r for r in scenario.native["camera"]}

    low, high = ids(0.1), ids(0.4)
    assert high.keys() < low.keys()
    assert all(low[k] == high[k] for k in high)


def test_clean_data_is_reconstructed_perfectly():
    scenario, truth = generate_manufacturing(ManufacturingConfig(noise=CLEAN))
    m = evaluate(align(scenario.events(), scenario.spec), truth)
    assert m.precision == m.recall == m.f1 == 1.0
    assert m.timestamp_mae_s < 0.001  # millisecond rounding in the native formats


def failed_inspection(scenario, truth, strategy):
    events = {e.record_id: e for e in scenario.events()}
    record = next(r for r, t in truth.records.items()
                  if t.occurrence == "inspect/C-0021" and r.startswith("inspection"))  # fmt: skip
    assert events[record].entity_id is None and events[record].payload["result"] == "FAIL"
    result = align(list(events.values()), scenario.spec, StrategyConfig(name=strategy))
    return record, result.by_record.get(record), events


def test_demo_story_wrong_component_without_correction_right_one_with_it(demo):
    scenario, truth = demo
    record, a, events = failed_inspection(scenario, truth, "nearest")
    assert events[a.reference_record_id].entity_id != "C-0021"
    record, a, events = failed_inspection(scenario, truth, "constrained")
    assert a.inferred_entity_id == "C-0021"
    assert is_correct(record, a.reference_record_id, truth)


def test_constrained_never_does_worse_than_nearest_under_offset():
    for seed in range(5):
        scenario, truth = generate_manufacturing(ManufacturingConfig(seed=seed))
        events = scenario.events()
        f1 = {n: evaluate(align(events, scenario.spec, StrategyConfig(name=n)), truth).f1
              for n in ("nearest", "constrained")}  # fmt: skip
        assert f1["constrained"] > 0.9 > f1["nearest"]


def test_no_anchors_and_large_offset_is_a_known_failure():
    """Documents a limitation: without anchors the constrained strategy cannot recover."""
    config = ManufacturingConfig(noise=NoiseConfig(anchor_count=0))
    scenario, truth = generate_manufacturing(config)
    result = align(scenario.events(), scenario.spec)
    assert evaluate(result, truth).f1 < 0.1
    assert result.clocks["camera"].status == "insufficient_anchors"


def test_precision_is_undefined_when_nothing_is_predicted(demo):
    scenario, truth = demo
    result = align(scenario.events(), scenario.spec, StrategyConfig(name="constrained"))
    result.associations = []
    m = evaluate(result, truth)
    assert m.precision is None and m.recall == 0 and m.f1 == 0


def test_same_engine_handles_the_second_domain_with_drift():
    scenario, truth = generate_environmental()
    result = align(scenario.events(), scenario.spec)
    assert result.clocks["recorder"].drift_ppm == pytest.approx(40, abs=5)
    assert evaluate(result, truth).f1 > 0.95
