"""The benchmark page shows what the last measurement says, and nothing else."""

import json
import runpy
from pathlib import Path
from types import SimpleNamespace
from typing import Any

ROOT = Path(__file__).parents[2]
PAGE = ROOT / "docs" / "benchmarks.md"
RESULTS = json.loads((ROOT / "benchmarks" / "results.json").read_text(encoding="utf-8"))
ENGINES = ("polars", "duckdb", "pandas")


def built(markdown: str, results: dict[str, Any] | None = None) -> str:
    """The page as the site shows it, from the results in the repository or from these."""
    hooks = runpy.run_path(str(ROOT / "docs" / "_hooks.py"))
    if results is not None:
        return str(hooks["benchmarks"](markdown, results))
    page = SimpleNamespace(file=SimpleNamespace(src_uri="benchmarks.md"))
    config = SimpleNamespace(docs_dir=str(ROOT / "docs"))
    return str(hooks["on_page_markdown"](markdown, page=page, files=None, config=config))


def rows(text: str, title: str) -> list[list[str]]:
    table = text.split(f"\n## {title}\n")[1].split("\n## ")[0]
    lines = [line for line in table.splitlines() if line.startswith("| ")]
    return [[cell.strip(" `") for cell in line.strip("|").split("|")] for line in lines[1:]]


def test_every_time_of_a_whole_run_is_the_one_measured() -> None:
    shown = {
        row[0]: row[3:]
        for row in rows(built(PAGE.read_text("utf-8")), "All checks, from a Parquet file")
    }

    assert len(shown) == 4
    for run in RESULTS["whole_runs"]:
        cell = shown[run["kind"]][ENGINES.index(run["engine"])]
        assert cell == f"{run['seconds']:.2f} s", run


def test_every_time_of_a_single_check_is_the_one_measured() -> None:
    shown = {
        (row[0], row[1]): row[2:] for row in rows(built(PAGE.read_text("utf-8")), "Each check")
    }

    assert len(shown) * len(ENGINES) == len(RESULTS["checks"])
    for run in RESULTS["checks"]:
        cell = shown[run["kind"], run["check"]][ENGINES.index(run["engine"])]
        # The file has tenths of a millisecond, so nothing is rounded away.
        assert cell == f"{run['seconds'] * 1000:.1f} ms", run


def test_what_the_page_says_about_pandas_follows_from_the_numbers() -> None:
    def run(engine: str, check: str, seconds: float) -> dict[str, Any]:
        return {"kind": "trades", "check": check, "engine": engine, "seconds": seconds}

    checks = [
        *(run(engine, "quick", at) for engine, at in zip(ENGINES, (0.3, 0.4, 0.1), strict=True)),
        *(run(engine, "middle", at) for engine, at in zip(ENGINES, (0.1, 0.4, 0.2), strict=True)),
        *(run(engine, "slow", at) for engine, at in zip(ENGINES, (0.1, 0.2, 0.9), strict=True)),
    ]
    whole = [
        {
            "kind": "trades",
            "engine": engine,
            "seconds": seconds,
            "checks": 3,
            "rows": 10,
            "peak_memory_bytes": 10**9,
        }
        for engine, seconds in zip(ENGINES, (1.0, 3.0, 2.0), strict=True)
    ]
    results = RESULTS | {"checks": checks, "whole_runs": whole}

    said = built("<!-- results -->", results)

    assert "Faster than both engines: `quick`." in said
    assert "Faster than DuckDB only: `middle`." in said
    assert "Faster than Polars only" not in said
    assert "all checks on trades together, DuckDB is slower than pandas (3.00 s and 2.00 s)" in said
    assert "`slow`." not in said


def test_the_page_says_where_and_when_it_was_measured() -> None:
    text = built(PAGE.read_text("utf-8"))

    assert RESULTS["measured_at"] in text
    assert RESULTS["machine"]["processor"] in text
    for name in ("tickcheck", "polars", "duckdb", "pandas"):
        assert RESULTS["versions"][name] in text
    assert "<!-- results -->" not in text


def test_the_page_is_linked_from_the_readme() -> None:
    readme = (ROOT / "README.md").read_text(encoding="utf-8")

    assert "https://broiisapro.github.io/tickcheck/benchmarks/" in readme
