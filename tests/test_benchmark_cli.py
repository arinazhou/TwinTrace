import json
from concurrent.futures import ProcessPoolExecutor

from twintrace import benchmark, cli


def strip(rows):
    return benchmark._without_timing(rows)


def test_parallel_and_serial_accuracy_are_identical():
    args = ("jitter_s", [0.25, 1.0], [0, 1, 2], 30)
    with ProcessPoolExecutor(2) as pool:
        assert strip(benchmark.sweep(*args, mapper=pool.map)) == strip(benchmark.sweep(*args))


def test_markdown_blocks_are_replaced_in_place():
    results = json.loads(cli.RESULTS.read_text())
    text = "a\n<!-- bench:headline -->\nold\n<!-- /bench -->\nb"
    updated = benchmark.update_markdown(text, results)
    assert "old" not in updated and updated.startswith("a\n") and updated.endswith("\nb")
    assert benchmark.update_markdown(updated, results) == updated


def test_cli_round_trip(tmp_path, capsys):
    data = tmp_path / "demo"
    cli.main(["generate", "manufacturing", "--out", str(data)])
    cli.main(["align", str(data / "project.json"), "--out", str(tmp_path / "out.json")])
    export = json.loads((tmp_path / "out.json").read_text())
    assert export["associations"] and export["alignment"]["clocks"]["camera"]["status"] == "ok"
    assert "ground_truth" not in (data / "project.json").read_text()
    assert "matched" in capsys.readouterr().err
