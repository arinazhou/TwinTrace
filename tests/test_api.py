import json

import pytest
from fastapi.testclient import TestClient

from twintrace.api import app

client = TestClient(app)


def test_default_run_is_complete_and_consistent():
    body = client.post("/api/run", json={}).json()
    ids = {e["record_id"] for e in body["events"]}
    assert body["evaluation"]["association_correct"].keys() <= ids
    assert [c["strategy"] for c in body["comparison"]][:3] == ["raw", "nearest", "constrained"]
    matched = sum(e["status"] == "matched" for e in body["events"])
    assert matched == len(body["associations"]) == sum(
        s["matched"] for s in body["quality"]["sources"]
    )


def test_state_reports_the_incident():
    body = client.post("/api/run", json={}).json()
    end = max(e["corrected_time"] for e in body["events"] if e["corrected_time"])
    r = client.post("/api/state", json={"run": {}, "entity_id": "C-0021", "time": end}).json()
    assert r["fields"]["result"]["value"] == "FAIL"
    assert r["fields"]["result"]["inferred"] is True


def test_export_formats_and_no_ground_truth():
    for fmt in ("json", "jsonl"):
        r = client.post(f"/api/export?format={fmt}", json={})
        assert r.status_code == 200 and "occurrence" not in r.text.replace("occurrences", "")
    assert json.loads(client.post("/api/export", json={}).text)["schema_version"] == "1.0"


@pytest.mark.parametrize(
    "bad",
    [
        {"size": 1_000_000},
        {"noise": {"missing_rate": 2}},
        {"strategy": {"tolerance_s": 0}},
        {"scenario": "environmental", "size": 400},
    ],
)
def test_out_of_range_requests_are_rejected(bad):
    assert client.post("/api/run", json=bad).status_code == 422


def test_live_sweep():
    r = client.post(
        "/api/benchmark/sweep", json={"parameter": "jitter_s", "components": 10, "seeds": 1}
    )
    rows = r.json()
    assert r.status_code == 200 and {x["strategy"] for x in rows} >= {"raw", "constrained"}


def test_environmental_run():
    r = client.post("/api/run", json={"scenario": "environmental", "size": 6})
    assert r.status_code == 200 and r.json()["reference_source"] == "gateway"
