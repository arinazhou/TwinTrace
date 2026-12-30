import numpy as np
import pytest

from twintrace.clock import estimate_clock


def anchors(times, offset=0.0, drift=0.0, noise=None):
    noise = np.zeros(len(times)) if noise is None else noise
    ref = {f"a{k}": float(t) for k, t in enumerate(times)}
    src = {f"a{k}": float(t + offset + drift * t + e)
           for k, (t, e) in enumerate(zip(times, noise, strict=True))}  # fmt: skip
    return src, ref


def test_recovers_constant_offset():
    src, ref = anchors([0, 60, 120], offset=-4.2)
    c = estimate_clock("s", src, ref)
    assert c.status == "ok" and c.model == "offset"
    assert c.offset_s == pytest.approx(-4.2)
    assert c.correct(np.array([55.8])) == pytest.approx([60.0])


def test_recovers_drift_and_corrects_between_anchors():
    src, ref = anchors(np.linspace(0, 86_400, 10), offset=20, drift=40e-6)
    c = estimate_clock("s", src, ref)
    assert c.model == "linear"
    assert c.drift_ppm == pytest.approx(40, rel=1e-3)
    true = np.array([1000.0, 50_000.0])
    assert c.correct(true + 20 + 40e-6 * true) == pytest.approx(true, abs=1e-3)


def test_one_bad_anchor_does_not_move_the_estimate():
    noise = np.array([0.1, -0.1, 0, 90, 0.05, 0, -0.05])
    src, ref = anchors(np.linspace(0, 600, 7), offset=5, noise=noise)
    c = estimate_clock("s", src, ref)
    assert c.anchors_rejected == 1
    assert c.offset_s == pytest.approx(5, abs=0.1)


@pytest.mark.parametrize("n", [0, 1])
def test_too_few_anchors_leaves_time_untouched(n):
    src, ref = anchors(range(n), offset=30)
    c = estimate_clock("s", src, ref)
    assert c.status == "insufficient_anchors"
    assert c.correct(np.array([100.0])) == [100.0]


def test_only_anchors_seen_by_both_sources_count():
    c = estimate_clock("s", {"a": 1.0, "b": 2.0}, {"b": 1.0, "c": 5.0})
    assert c.status == "insufficient_anchors" and c.anchors_used == 1


def test_contradictory_anchors_are_refused():
    c = estimate_clock("s", {"a": 5.0, "b": 170.0}, {"a": 0.0, "b": 100.0})
    assert c.status == "inconsistent_anchors"
    assert c.correct(np.array([100.0])) == [100.0]


def test_single_anchor_opt_in_reports_unknown_error():
    c = estimate_clock("s", {"a": 5.0}, {"a": 0.0}, min_anchors=1)
    assert c.status == "ok" and c.offset_s == 5 and c.standard_error_s is None


@pytest.mark.parametrize("n", [4, 6, 8, 12])
def test_jitter_is_rarely_mistaken_for_drift(n):
    """Regression: a MAD-based noise estimate reported drift in ~20% of these runs."""
    rng = np.random.default_rng(0)
    false_alarms = 0
    for _ in range(300):
        src, ref = anchors(np.linspace(0, 400, n), offset=5, noise=rng.normal(0, 0.25, n))
        false_alarms += estimate_clock("s", src, ref).model == "linear"
    assert false_alarms / 300 < 0.04
