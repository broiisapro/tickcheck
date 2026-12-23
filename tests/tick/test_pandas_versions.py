"""The pandas versions in `benchmarks/` follow the same rules as the library.

Otherwise the benchmark would compare the speed of different things.
"""

import json
import subprocess
import sys
from pathlib import Path

import polars as pl
import pytest
from conftest import MESSY, find_on_both

from tickcheck.checks import registry
from tickcheck.model import KINDS, Kind
from tickcheck.synth import generate

BENCHMARKS = Path(__file__).parents[2] / "benchmarks"
sys.path.append(str(BENCHMARKS))

import pandas_versions  # noqa: E402 (from the folder above)
import run  # noqa: E402

PAIRS = [(name, kind) for name, check in registry().items() for kind in sorted(check.kinds)]


def test_every_check_is_here() -> None:
    assert set(pandas_versions.CHECKS) == set(registry())


def in_both(name: str, kind: Kind, data: pl.DataFrame, path: Path) -> tuple[pl.DataFrame, ...]:
    """What the library finds, and what the pandas version does."""
    data.write_parquet(path)
    loaded = pandas_versions.load(path, kind)
    theirs = run.as_table(name, pandas_versions.CHECKS[name](loaded))
    return find_on_both(name, data, kind, "XNYS", {}).violations, theirs


@pytest.mark.parametrize(("name", "kind"), PAIRS)
@pytest.mark.parametrize("seed", [2, 3])
def test_same_findings_in_generated_data(name: str, kind: Kind, seed: int, tmp_path: Path) -> None:
    data, _ = generate(kind, 20_000, seed, inject="all")
    ours, theirs = in_both(name, kind, data, tmp_path / "data.parquet")
    assert not ours.is_empty()
    assert ours.equals(theirs), f"\n{ours}\n{theirs}"


@pytest.mark.parametrize(("name", "kind"), PAIRS)
def test_same_findings_in_messy_data(name: str, kind: Kind, tmp_path: Path) -> None:
    """With ties, repeats and steps back everywhere, but no missing values."""
    for (its_kind, title), messy in MESSY.items():
        data = messy.fill_nan(None).drop_nulls().with_columns(pl.col("ts").cast(pl.Datetime("ns")))
        daily = name == "missing_bars" and title == "days"  # The pandas version can't do those.
        if its_kind != kind or data.is_empty() or daily:
            continue
        ours, theirs = in_both(name, kind, data, tmp_path / "data.parquet")
        assert ours.equals(theirs), f"{title}\n{ours}\n{theirs}"


def test_the_command_prints_a_table_and_saves_the_numbers(tmp_path: Path) -> None:
    out = tmp_path / "results.json"
    command = [sys.executable, str(BENCHMARKS / "run.py"), "--rows", "20000", "--out", str(out)]
    done = subprocess.run(
        [*command, "--kinds", "bars"], capture_output=True, text=True, timeout=300
    )
    assert done.returncode == 0, done.stderr
    assert "All 7 checks found exactly the same in pandas and on both engines." in done.stdout
    results = json.loads(out.read_text(encoding="utf-8"))
    assert {(r["check"], r["engine"]) for r in results["checks"]} == {
        (name, engine) for name in run.checks_for("bars") for engine in run.ENGINES
    }
    assert all(r["found"] > 0 and r["rows_per_second"] > 0 for r in results["checks"])
    assert all(r["peak_memory_bytes"] > 0 for r in results["whole_runs"])


def test_a_difference_is_an_error(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    schema = run.no_violations(registry()["sequence_gaps"]).schema
    right = pl.DataFrame([[1, "A", 5, 7, 9]], schema=schema, orient="row")
    wrong = right.with_columns(expected=pl.lit(8, pl.Int64))
    monkeypatch.setattr(run, "checks_for", lambda _: ["sequence_gaps"])
    monkeypatch.setattr(run, "in_new_process", fake_measuring(right, wrong))
    out = tmp_path / "results.json"
    assert run.main(["--rows", "10", "--kinds", "trades", "--out", str(out)]) == 1
    assert "sequence_gaps on trades: polars and pandas differ" in capsys.readouterr().err
    assert not out.exists()

    monkeypatch.setattr(run, "in_new_process", fake_measuring(right.clear(), right.clear()))
    assert run.main(["--rows", "10", "--kinds", "trades", "--out", str(out)]) == 1
    assert "found nothing" in capsys.readouterr().err

    monkeypatch.setattr(run, "in_new_process", fake_measuring(right, right))
    assert run.main(["--rows", "10", "--kinds", "trades", "--out", str(out)]) == 0
    assert out.exists()


def fake_measuring(library: pl.DataFrame, pandas: pl.DataFrame):  # type: ignore[no-untyped-def]
    def work(function, *arguments):  # type: ignore[no-untyped-def]
        if function is run.make_data:
            arguments[-1].touch()
            return 10
        found = {"sequence_gaps": pandas if arguments[0] == "pandas" else library}
        time = run.Timed(1.0, 1)
        return run.Measured(time, 10**9, {"sequence_gaps": time}, found)

    return work


def test_kinds_are_all_measured_by_default() -> None:
    assert {kind for _, kind in PAIRS} == set(KINDS)
