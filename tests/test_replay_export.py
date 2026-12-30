import json

import pytest

from twintrace import align
from twintrace.export import build_export, to_json, to_jsonl
from twintrace.replay import Timeline


@pytest.fixture(scope="module")
def result(demo):
    scenario, _ = demo
    return align(scenario.events(), scenario.spec)


def test_timeline_is_chronological_and_excludes_duplicates(result):
    timeline = Timeline(result.aligned_events())
    times = [e.corrected_time for e in timeline.events]
    assert times == sorted(times)
    assert not any(e.duplicate_of for e in timeline.events)


def test_stepping_forward_then_back_returns_the_same_events(result):
    timeline = Timeline(result.aligned_events())
    forward = []
    while e := timeline.step_forward():
        forward.append(e.record_id)
    backward = []
    while e := timeline.step_backward():
        backward.append(e.record_id)
    assert len(forward) == len(timeline) and forward == backward[::-1]
    assert timeline.cursor == 0


def test_seek_matches_stepping(result):
    timeline = Timeline(result.aligned_events())
    for _ in range(25):
        last = timeline.step_forward()
    assert timeline.seek(last.corrected_time) == 25
    assert timeline.seek(last.corrected_time - 1e9) == 0


def test_filters(result):
    events = result.aligned_events()
    t = Timeline(events, sources={"camera"}, entities={"C-0021"})
    assert t.events and all(e.source_id == "camera" for e in t.events)
    assert "C-0021" in {e.inferred_entity_id for e in t.events}


def test_state_separates_observed_from_inferred(build, spec):
    build.anchors([0, 100, 200])
    ref = build.add("ref", 50, "done", "A", state="idle")
    obs = build.add("obs", 50.5, "seen", defect=0.9)
    timeline = Timeline(align(build.events, spec).aligned_events())
    t = timeline.events[0].corrected_time

    before = timeline.state_at("A", t + 50.2)
    assert before.contributing_records == [ref] and "defect" not in before.fields
    after = timeline.state_at("A", t + 51)
    assert after.contributing_records == [ref, obs]
    assert after.fields["defect"].value == 0.9 and after.fields["defect"].inferred
    assert not after.fields["state"].inferred and after.fields["state"].confidence is None


def test_originals_survive_alignment(demo, result):
    scenario, _ = demo
    before = {e.record_id: e for e in scenario.events()}
    for e in result.aligned_events():
        assert e.original_timestamp == before[e.record_id].original_timestamp
        assert e.event_time == before[e.record_id].event_time
        assert e.provenance == before[e.record_id].provenance


def test_exports_are_consistent_and_deterministic(demo, result):
    scenario, _ = demo
    export = build_export(result)
    again = build_export(align(scenario.events(), scenario.spec))
    assert to_json(export) == to_json(again)

    parsed = json.loads(to_json(export))
    ids = {e["record_id"] for e in parsed["events"]}
    assert len(ids) == len(result.events)
    for a in parsed["associations"]:
        assert {a["record_id"], a["reference_record_id"]} <= ids
    matched = {e["record_id"] for e in parsed["events"] if e["status"] == "matched"}
    assert matched == {a["record_id"] for a in parsed["associations"]}

    lines = [json.loads(line) for line in to_jsonl(export).splitlines()]
    assert lines[0]["record"] == "header"
    for kind, expected in (("event", parsed["events"]), ("association", parsed["associations"]),
                           ("issue", parsed["validation"]["issues"])):  # fmt: skip
        got = [{k: v for k, v in x.items() if k != "record"} for x in lines if x["record"] == kind]
        assert got == expected
