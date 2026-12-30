import numpy as np
import pytest

from twintrace import StrategyConfig, align
from twintrace.matching import assign, candidate_pairs
from twintrace.schema import Status


def outcome(result, record_id):
    k = [e.record_id for e in result.events].index(record_id)
    return result.status[k], result.reason[k]


def pairs(result):
    return {(a.record_id, a.reference_record_id) for a in result.associations}


def test_candidate_join_equals_brute_force():
    rng = np.random.default_rng(1)
    src, ref = rng.uniform(0, 100, 80), np.sort(rng.uniform(0, 100, 60))
    i, j = candidate_pairs(src, ref, 2.0)
    brute = {(a, b) for a in range(80) for b in range(60) if abs(src[a] - ref[b]) <= 2.0}
    assert set(zip(i.tolist(), j.tolist(), strict=True)) == brute


def test_zero_margin_assignment_equals_greedy():
    rng = np.random.default_rng(2)
    src, ref = rng.uniform(0, 100, 80), np.sort(rng.uniform(0, 100, 60))
    i, j = candidate_pairs(src, ref, 3.0)
    cost = np.abs(src[i] - ref[j])
    greedy, used_i, used_j = set(), set(), set()
    for k in np.argsort(cost):
        if i[k] not in used_i and j[k] not in used_j:
            greedy.add(int(k)), used_i.add(i[k]), used_j.add(j[k])
    taken, _, contested = assign(i, j, cost, 0.0)
    assert set(taken.tolist()) == greedy and len(contested) == 0


def test_nearest_picks_closest_and_is_one_to_one(build, spec):
    far = build.add("ref", 0, "done", "A")
    near = build.add("ref", 3, "done", "B")
    x = build.add("obs", 2.5, "seen")
    y = build.add("obs", 2.0, "seen")
    r = align(build.events, spec, StrategyConfig(name="nearest", tolerance_s=3))
    assert pairs(r) == {(x, near), (y, far)}


@pytest.mark.parametrize(("tolerance", "expected"), [(0.9, 0), (1.0, 1)])
def test_tolerance_is_an_inclusive_bound(build, spec, tolerance, expected):
    build.add("ref", 0, "done", "A")
    build.add("obs", 1.0, "seen")
    r = align(build.events, spec, StrategyConfig(name="nearest", tolerance_s=tolerance))
    assert len(r.associations) == expected


def test_raw_requires_the_same_time_bucket(build, spec):
    a = build.add("ref", 0.1, "done", "A")
    build.add("ref", 4.95, "done", "B")
    x = build.add("obs", 0.9, "seen")
    build.add("obs", 5.05, "seen")  # 0.1 s away, but across a bucket boundary
    r = align(build.events, spec, StrategyConfig(name="raw"))
    assert pairs(r) == {(x, a)}


def test_offset_correction_changes_the_answer(build, spec):
    build.anchors([0, 100, 200], offset=6)
    a = build.add("ref", 50, "done", "A")
    b = build.add("ref", 56, "done", "B")
    x = build.add("obs", 56, "seen")  # really A, logged 6 s late
    assert pairs(align(build.events, spec, StrategyConfig(name="nearest"))) == {(x, b)}
    assert pairs(align(build.events, spec)) == {(x, a)}


def test_event_type_location_and_entity_constrain_matches(build, spec):
    build.anchors([0, 100, 200])
    build.add("ref", 50, "halt", "A")
    build.add("ref", 60, "done", "A", location="L2")
    build.add("ref", 70, "done", "A")
    kind = build.add("obs", 50, "seen", "A")
    place = build.add("obs", 60, "seen", "A")
    entity = build.add("obs", 70, "seen", "B")
    r = align(build.events, spec)
    assert r.associations == []
    assert outcome(r, kind) == (Status.UNMATCHED, "no_compatible_candidate")
    assert outcome(r, place) == (Status.UNMATCHED, "no_compatible_candidate")
    assert outcome(r, entity) == (Status.UNMATCHED, "entity_conflict")


def test_ambiguous_is_reported_not_guessed(build, spec):
    build.anchors([0, 100, 200])
    build.add("ref", 50, "done", "A")
    build.add("ref", 52, "done", "B")
    x = build.add("obs", 51.1, "seen")
    r = align(build.events, spec)
    assert outcome(r, x) == (Status.AMBIGUOUS, "candidates_too_close")


def test_two_observations_competing_for_one_reference_are_ambiguous(build, spec):
    build.anchors([0, 100, 200])
    build.add("ref", 50, "done", "A")
    x = build.add("obs", 49.9, "seen", v=1)
    y = build.add("obs", 50.2, "seen", v=2)
    r = align(build.events, spec)
    assert outcome(r, x)[0] == outcome(r, y)[0] == Status.AMBIGUOUS


def test_an_identified_neighbor_resolves_ambiguity(build, spec):
    build.anchors([0, 100, 200])
    a = build.add("ref", 50, "done", "A")
    b = build.add("ref", 52, "done", "B")
    x = build.add("obs", 51.1, "seen")
    y = build.add("obs", 52.3, "seen", "B")
    r = align(build.events, spec)
    assert pairs(r) == {(x, a), (y, b)}
    assert r.by_record[x].inferred_entity_id == "A"
    assert r.by_record[y].inferred_entity_id is None  # B was observed, not inferred
    assert r.by_record[y].confidence > r.by_record[x].confidence


@pytest.mark.parametrize("new_id", [True, False])
def test_duplicates_are_excluded_but_kept(build, spec, new_id):
    build.anchors([0, 100, 200])
    a = build.add("ref", 50, "done", "A")
    x = build.add("obs", 50, "seen", "A", event_id="e1", score=1)
    d = build.add("obs", 50.05, "seen", "A", event_id="e1R" if new_id else "e1", score=1)
    r = align(build.events, spec)
    assert pairs(r) == {(x, a)}
    assert outcome(r, d)[0] == Status.DUPLICATE
    assert next(e for e in r.aligned_events() if e.record_id == d).duplicate_of == x


def test_same_id_with_different_content_is_a_conflict_not_a_duplicate(build, spec):
    build.add("ref", 50, "done", "A")
    build.add("obs", 50, "seen", "A", event_id="e1", score=1)
    build.add("obs", 50, "seen", "A", event_id="e1", score=9)
    r = align(build.events, spec)
    assert r.duplicates == {} and len(r.id_conflicts) == 1


def test_missing_reference_does_not_attract_a_wrong_match(build, spec):
    build.anchors([0, 100, 200])
    build.add("ref", 50, "done", "A")
    build.add("ref", 62, "done", "C")  # B, due at 56, was never recorded
    x = build.add("obs", 56, "seen")
    assert outcome(align(build.events, spec), x) == (Status.UNMATCHED, "no_candidate_in_window")


def test_arrival_order_does_not_affect_matching(demo):
    scenario, _ = demo
    events = scenario.events()
    shuffled = [events[k] for k in np.random.default_rng(0).permutation(len(events))]
    for name in ("raw", "nearest", "constrained"):
        config = StrategyConfig(name=name)
        assert pairs(align(events, scenario.spec, config)) == pairs(
            align(shuffled, scenario.spec, config)
        )


def test_without_anchors_the_result_is_flagged_and_discounted(build, spec):
    build.add("ref", 50, "done", "A")
    x = build.add("obs", 50, "seen", "A")
    r = align(build.events, spec)
    assert r.clocks["obs"].status == "insufficient_anchors"
    assert r.by_record[x].confidence == 0.5  # would be 1.0 with a calibrated clock


def test_invalid_timestamps_never_match_and_never_crash(build, spec):
    build.add("ref", None, "done", "A")
    x = build.add("obs", None, "seen", "A")
    r = align(build.events, spec)
    assert outcome(r, x)[0] == Status.INVALID and r.associations == []


def test_bad_input_is_rejected(build, spec):
    build.add("obs", 1, "seen")
    with pytest.raises(ValueError, match="reference source"):
        align(build.events, spec)
    build.add("ref", 1, "done")
    with pytest.raises(ValueError, match="record_id"):
        align(build.events + build.events[:1], spec)
