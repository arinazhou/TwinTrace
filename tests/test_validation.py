from twintrace import align
from twintrace.validation import validate


def codes(report, source=None):
    return [i.code for i in report.issues if source in (None, i.source_id)]


def test_clean_stream_has_no_issues(build, spec):
    build.anchors([0, 50, 100])
    for t, part in ((10, "A"), (20, "B")):
        build.add("ref", t, "done", part)
        build.add("obs", t, "seen", part)
    # Keep arrival chronological per source: anchors above were written first.
    build.events.sort(key=lambda e: e.event_time)
    events = [
        e.model_copy(update={"provenance": e.provenance.model_copy(update={"row": k})})
        for k, e in enumerate(build.events)
    ]
    assert validate(align(events, spec)).issues == []


def test_each_fault_is_reported_with_its_records(build, spec):
    build.anchors([0, 1, 2], offset=4)
    lost = build.add("ref", 10, "done", "A")
    build.add("ref", 30, "done", "B")
    wrong = build.add("obs", 34, "seen", "Z")
    invalid = build.add("obs", None, "seen", "B")
    build.add("obs", 80, "seen", "B", v=1)
    copy = build.add("obs", 80, "seen", "B", v=1)
    late = build.add("obs", 60, "seen", "B")
    report = validate(align(build.events, spec))
    by_code = {}
    for issue in report.issues:
        by_code.setdefault(issue.code, []).append(issue)
        assert issue.message and issue.suggestion
    assert by_code["clock_offset"][0].source_id == "obs"
    assert by_code["entity_conflict"][0].record_ids == [wrong]
    assert by_code["unknown_entity"][0].record_ids == [wrong]
    assert by_code["invalid_timestamp"][0].record_ids == [invalid]
    assert by_code["duplicate"][0].record_ids[0] == copy
    assert by_code["out_of_order"][-1].record_ids == [late]
    assert lost in [i.record_ids[0] for i in by_code["missing_observation"]]
    obs = next(s for s in report.sources if s.source_id == "obs")
    assert (obs.duplicates, obs.invalid_timestamps, obs.out_of_order) == (1, 1, 1)
    assert obs.missing_observations == 2


def test_sampling_gap(build, spec):
    build.add("ref", 0, "done", "A")
    for t in (0, 5, 10, 15, 40, 45):
        build.add("ref", t, "sample", "M1", v=t)
    report = validate(align(build.events, spec))
    assert codes(report).count("sampling_gap") == 1


def test_missing_anchors_are_an_error(build, spec):
    build.add("ref", 0, "done", "A")
    build.add("obs", 0, "seen", "A")
    report = validate(align(build.events, spec))
    assert report.issues[0].code == "insufficient_anchors"
    assert report.issues[0].severity == "error"


def test_conflicting_metadata(build, spec):
    build.add("ref", 5, "done", "A")
    build.add("obs", 5, "seen", "A", event_id="dup", v=1)
    build.add("obs", 5, "seen", "A", event_id="dup", v=2)
    assert "conflicting_records" in codes(validate(align(build.events, spec)))
