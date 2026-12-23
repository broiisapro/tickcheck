"""Measure how fast every check is, on both engines and in plain pandas.

    uv run python benchmarks/run.py --rows 10000000 --out benchmarks/results.json

Prints a table and saves the numbers as JSON. Before that, it compares what the three found, value
by value. If anything differs, or a check found nothing to compare, it says so, saves nothing and
exits with 1. README.md in this folder says what is measured and how.
"""

import argparse
import json
import multiprocessing
import os
import platform
import subprocess
import sys
import tempfile
import time
from collections.abc import Callable, Iterable, Sequence
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass
from datetime import UTC, datetime
from importlib.metadata import version
from pathlib import Path
from typing import Any

import polars as pl

import tickcheck
from tickcheck.checks import registry
from tickcheck.config import Config, load_config
from tickcheck.model import KINDS, Kind
from tickcheck.runner import no_violations, open_data, plan_check
from tickcheck.synth import generate

ENGINES = ("polars", "duckdb", "pandas")
PACKAGES = ("polars", "duckdb", "pandas", "numpy")
SEED = 1
TOO_LONG = 5.0
"""After this many seconds a measurement isn't repeated again."""


@dataclass(frozen=True)
class Timed:
    seconds: float
    """The fastest run."""
    runs: int


@dataclass(frozen=True)
class Measured:
    """What one engine did with one kind of data, in a process of its own."""

    whole: Timed
    """All checks, from the file to the findings."""
    peak_bytes: int
    """The most memory the process had used by the end of the first whole run, which isn't timed."""
    checks: dict[str, Timed]
    """Each check alone, on data that is already in memory."""
    found: dict[str, pl.DataFrame]


# ---------------------------------------------------------------- measuring


def timed(work: Callable[[], Any]) -> tuple[Timed, Any]:
    """Three runs, up to 20 of something that takes only moments, and fewer of something slow."""
    seconds: list[float] = []
    while sum(seconds) < TOO_LONG and (
        len(seconds) < 3 or (len(seconds) < 20 and sum(seconds) < 0.5)
    ):
        result = None  # So that two results are never in memory at once
        start = time.perf_counter()
        result = work()
        seconds.append(time.perf_counter() - start)
    return Timed(min(seconds), len(seconds)), result


def checks_for(kind: Kind) -> list[str]:
    return [name for name, check in registry().items() if kind in check.kinds]


def config_for(kind: Kind) -> Config:
    checks = {name: {} for name in checks_for(kind)}
    return load_config({"kind": kind, "sessions": "XNYS", "checks": checks})


def measure(engine: str, kind: Kind, path: Path, warm_up: Path) -> Measured:
    """Run in a new process, so that no engine profits from memory or threads of another."""
    work = _pandas if engine == "pandas" else _library
    work(engine, kind, warm_up)  # Imports, thread pools and calendars are not what is compared.
    work(engine, kind, path)
    peak = peak_memory()
    whole, _ = timed(lambda: work(engine, kind, path))
    found, checks = {}, {}
    if engine == "pandas":
        from pandas_versions import CHECKS, load

        data = load(path, kind)
        for name in checks_for(kind):
            checks[name], result = timed(lambda name=name: CHECKS[name](data))
            found[name] = as_table(name, result)
    else:
        with open_data(pl.read_parquet(path), config_for(kind), engine) as opened:
            for name in checks_for(kind):
                planned = plan_check(name, {}, kind)
                checks[name], result = timed(lambda planned=planned: opened.find(*planned))
                found[name] = result.violations
    return Measured(whole, peak, checks, found)


def _library(engine: str, kind: Kind, path: Path) -> None:
    report = tickcheck.run(path, config_for(kind), backend=engine)
    for result in report.results:
        if result.error:
            raise RuntimeError(f"{result.check} on {engine}: {result.error}")


def _pandas(_: str, kind: Kind, path: Path) -> None:
    from pandas_versions import CHECKS, load

    data = load(path, kind)
    for name in checks_for(kind):
        CHECKS[name](data)


def as_table(check: str, found: Any) -> pl.DataFrame:
    """A pandas result with the types and the order of the library's."""
    schema = no_violations(registry()[check]).schema
    if list(found.columns) != list(schema):
        raise RuntimeError(f"{check} in pandas has the columns {list(found.columns)}")
    table = pl.DataFrame({name: found[name].to_list() for name in schema}, schema=schema)
    return table.sort(table.columns, nulls_last=True)


def peak_memory() -> int:
    import resource  # Not on Windows

    peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return peak if sys.platform == "darwin" else peak * 1024


def in_new_process(work: Callable[..., Any], *arguments: Any) -> Any:
    spawn = multiprocessing.get_context("spawn")
    with ProcessPoolExecutor(max_workers=1, mp_context=spawn) as pool:
        return pool.submit(work, *arguments).result()


def make_data(kind: Kind, rows: int, path: Path) -> int:
    """Clean data with every kind of error put in at a few places."""
    data, _ = generate(kind, rows, seed=SEED, inject="all")
    data.write_parquet(path)
    return data.height


# ---------------------------------------------------------------- comparing


def differences(kind: Kind, measured: dict[str, Measured]) -> Iterable[str]:
    """Every check for which the engines don't agree exactly, or that proves nothing."""
    for name in checks_for(kind):
        tables = {engine: measured[engine].found[name] for engine in ENGINES}
        if tables["polars"].is_empty():
            yield f"{name} on {kind}: found nothing, so there is nothing to compare"
        for engine in ENGINES[1:]:
            if not tables["polars"].equals(tables[engine]):
                yield (
                    f"{name} on {kind}: polars and {engine} differ\n"
                    f"{tables['polars']}\n{tables[engine]}"
                )


# ---------------------------------------------------------------- results


def machine() -> dict[str, Any]:
    """What the numbers depend on. Nothing here says whose computer it is."""
    name = platform.processor() or platform.machine()
    if sys.platform == "darwin":
        command = ["/usr/sbin/sysctl", "-n", "machdep.cpu.brand_string"]
        done = subprocess.run(command, capture_output=True, text=True, check=True)  # noqa: S603 (fixed)
        name = done.stdout.strip()
    elif Path("/proc/cpuinfo").exists():
        lines = Path("/proc/cpuinfo").read_text(encoding="utf-8").splitlines()
        name = next((line.split(": ")[1] for line in lines if line.startswith("model name")), name)
    return {
        "processor": name,
        "architecture": platform.machine(),
        "cores": os.cpu_count(),
        "memory_gb": round(os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES") / 2**30),
        "system": f"{platform.system()} {platform.release()}",
    }


def summary(
    rows: dict[Kind, int], measured: dict[Kind, dict[str, Measured]], load_before: float
) -> dict[str, Any]:
    checks, whole = [], []
    for kind, engines in measured.items():
        for engine in ENGINES:
            result = engines[engine]
            whole.append(
                {
                    "kind": kind,
                    "engine": engine,
                    "checks": len(result.checks),
                    "rows": rows[kind],
                    "seconds": round(result.whole.seconds, 4),
                    "rows_per_second": round(rows[kind] / result.whole.seconds),
                    "peak_memory_bytes": result.peak_bytes,
                    "runs": result.whole.runs,
                }
            )
        for name in checks_for(kind):
            for engine in ENGINES:
                time_taken = engines[engine].checks[name]
                checks.append(
                    {
                        "kind": kind,
                        "check": name,
                        "engine": engine,
                        "rows": rows[kind],
                        "seconds": round(time_taken.seconds, 4),
                        "rows_per_second": round(rows[kind] / time_taken.seconds),
                        "runs": time_taken.runs,
                        "found": engines[engine].found[name].height,
                    }
                )
    return {
        "measured_at": datetime.now(UTC).strftime("%Y-%m-%d"),
        "machine": machine(),
        "load_average": {"before": round(load_before, 1), "after": round(os.getloadavg()[0], 1)},
        "versions": {
            "python": platform.python_version(),
            "tickcheck": tickcheck.__version__,
            **{name: version(name) for name in PACKAGES},
        },
        "data": {"seed": SEED, "sessions": "XNYS", "rows": rows},
        "same_findings": True,  # Otherwise nothing is saved.
        "whole_runs": whole,
        "checks": checks,
    }


def table(results: dict[str, Any]) -> str:
    """The same numbers for people."""
    lines = [f"{'Each check, million rows a second':<34}{'polars':>9}{'duckdb':>9}{'pandas':>9}"]
    speed = {
        (r["kind"], r["check"], r["engine"]): r["rows_per_second"] / 1e6 for r in results["checks"]
    }
    for kind, check in dict.fromkeys((r["kind"], r["check"]) for r in results["checks"]):
        numbers = "".join(f"{speed[kind, check, engine]:>9.1f}" for engine in ENGINES)
        lines.append(f"{kind:<9}{check:<25}{numbers}")
    lines += ["", f"{'All checks, from the file':<34}{'seconds':>9}{'M rows/s':>9}{'peak GB':>9}"]
    for run in results["whole_runs"]:
        name = f"{run['kind']:<9}{run['engine']} ({run['checks']} checks)"
        lines.append(
            f"{name:<34}{run['seconds']:>9.2f}{run['rows_per_second'] / 1e6:>9.1f}"
            f"{run['peak_memory_bytes'] / 1e9:>9.1f}"
        )
    computer, versions = results["machine"], results["versions"]
    lines += [
        "",
        f"{computer['processor']}, {computer['cores']} cores, {computer['memory_gb']} GB, "
        f"{computer['system']}",
        ", ".join(f"{name} {number}" for name, number in versions.items()),
        "Load average {before} before and {after} after".format(**results["load_average"]),
    ]
    return "\n".join(lines)


def main(arguments: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Measure every check against plain pandas.")
    parser.add_argument("--rows", type=int, default=10_000_000, help="rows of each kind of data")
    parser.add_argument("--out", type=Path, help="where to save the numbers, as JSON")
    parser.add_argument("--kinds", nargs="+", choices=KINDS, default=KINDS)
    options = parser.parse_args(arguments)

    load = os.getloadavg()[0]
    if load > (os.cpu_count() or 1) / 4:
        print(f"Other programs want {load:.0f} cores, so the times will be too long.")
    rows: dict[Kind, int] = {}
    measured: dict[Kind, dict[str, Measured]] = {}
    wrong: list[str] = []
    with tempfile.TemporaryDirectory() as folder:
        for kind in options.kinds:
            path, warm_up = (Path(folder) / f"{kind}{end}.parquet" for end in ("", "-small"))
            print(f"{kind}: making {options.rows:,} rows", file=sys.stderr)
            in_new_process(make_data, kind, min(options.rows, 20_000), warm_up)
            rows[kind] = in_new_process(make_data, kind, options.rows, path)
            measured[kind] = {}
            for engine in ENGINES:
                print(f"{kind}: measuring {engine}", file=sys.stderr)
                measured[kind][engine] = in_new_process(measure, engine, kind, path, warm_up)
            path.unlink()
            wrong += differences(kind, measured[kind])
    if wrong:
        print("\n".join(wrong), file=sys.stderr)
        return 1
    results = summary(rows, measured, load)
    print(table(results))
    checks = len({r["check"] for r in results["checks"]})
    print(f"All {checks} checks found exactly the same in pandas and on both engines.")
    if options.out:
        options.out.write_text(json.dumps(results, indent=1) + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
