"""Fills two pages while the site is built.

`checks/index.md` gets the list of checks, from the pages that are there. A page under
`docs/checks/` needs no edit anywhere else: its heading is the name in the list, and the first
sentence under "What it finds" is the description.

`benchmarks.md` gets its tables from `benchmarks/results.json`, so it can't fall behind the last
measurement.
"""

import json
import re
from pathlib import Path
from typing import Any

_INDEX = "checks/index.md"
_ENGINES = {"polars": "Polars", "duckdb": "DuckDB", "pandas": "pandas"}


def on_page_markdown(markdown: str, *, page: Any, files: Any, config: Any = None, **_: Any) -> str:
    if page.file.src_uri == "benchmarks.md":
        results = Path(config.docs_dir).parent / "benchmarks" / "results.json"
        return benchmarks(markdown, json.loads(results.read_text(encoding="utf-8")))
    if page.file.src_uri != _INDEX:
        return markdown
    pages = sorted(
        (
            file
            for file in files.documentation_pages()
            if file.src_uri.startswith("checks/") and file.src_uri != _INDEX
        ),
        key=lambda file: file.src_uri.rsplit("/", 1)[-1],
    )
    if not pages:
        return f"{markdown}\n\nNo check has a page yet.\n"
    rows = ["| Check | What it finds |", "|---|---|"]
    for file in pages:
        source = file.content_string
        link = file.src_uri.removeprefix("checks/")
        rows.append(f"| [{_title(source, link)}]({link}) | {_summary(source)} |")
    return f"{markdown}\n\n" + "\n".join(rows) + "\n"


def _title(source: str, link: str) -> str:
    heading = re.search(r"^# +(.+)$", source, re.MULTILINE)
    return heading[1].strip() if heading else link.rsplit("/", 1)[-1].removesuffix(".md")


def _summary(source: str) -> str:
    """The first sentence under "What it finds", ready for a table cell."""
    section = re.search(r"^## What it finds\s*\n\s*(.+?)(?:\n\s*\n|\n#|\Z)", source, re.M | re.S)
    if section is None:
        return ""
    paragraph = " ".join(section[1].split())
    # Links are written from the page's own folder, so only their text can be used here.
    paragraph = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", paragraph)
    sentence = re.split(r"(?<=[.!?])\s+(?=[A-Z`])", paragraph)[0]
    # A bar outside code would start a new cell. Inside code it doesn't, and a backslash would show.
    parts = sentence.split("`")
    parts[::2] = [part.replace("|", r"\|") for part in parts[::2]]
    return "`".join(parts)


def benchmarks(markdown: str, results: dict[str, Any]) -> str:
    """The page with its results in place of the marker."""
    machine, versions, load = results["machine"], results["versions"], results["load_average"]
    whole = {(run["kind"], run["engine"]): run for run in results["whole_runs"]}
    single = {(run["kind"], run["check"], run["engine"]): run for run in results["checks"]}
    kinds = list(dict.fromkeys(run["kind"] for run in results["whole_runs"]))
    used = ", ".join(f"{name} {versions[name]}" for name in ("tickcheck", "polars", "duckdb"))
    names = " | ".join(_ENGINES.values())

    out = [
        f"Measured on {results['measured_at']} on an {machine['processor']} with "
        f"{machine['cores']} cores and {machine['memory_gb']} GB of memory, with Python "
        f"{versions['python']}, {used} and pandas {versions['pandas']}. The load average was "
        f"{load['before']} before the run and {load['after']} after it.",
        "",
        "## All checks, from a Parquet file",
        "",
        f"| Data | Checks | Rows | {names} |",
        "|---|---:|---:|---:|---:|---:|",
    ]
    for kind in kinds:
        one = whole[kind, "polars"]
        times = " | ".join(f"{whole[kind, engine]['seconds']:.2f} s" for engine in _ENGINES)
        out.append(f"| {kind} | {one['checks']} | {one['rows']:,} | {times} |")
    out += ["", "## Peak memory", "", f"| Data | {names} |", "|---|---:|---:|---:|"]
    for kind in kinds:
        used_by = (whole[kind, engine]["peak_memory_bytes"] / 1e9 for engine in _ENGINES)
        out.append(f"| {kind} | " + " | ".join(f"{size:.1f} GB" for size in used_by) + " |")
    out += ["", "## Each check", "", f"| Data | Check | {names} |", "|---|---|---:|---:|---:|"]
    for kind, check in dict.fromkeys((run["kind"], run["check"]) for run in results["checks"]):
        times = " | ".join(
            f"{single[kind, check, engine]['seconds'] * 1000:.1f} ms" for engine in _ENGINES
        )
        out.append(f"| {kind} | `{check}` | {times} |")
    out += ["", "## Where pandas is faster", "", *_where_pandas_wins(whole, single, kinds)]
    return markdown.replace("<!-- results -->", "\n".join(out))


def _where_pandas_wins(whole: Any, single: Any, kinds: list[str]) -> list[str]:
    """Said from the numbers, for every check that pandas wins on all kinds it was measured on."""

    def beats(engine: str) -> set[str]:
        lost: dict[str, bool] = {}
        for (kind, check, name), run in single.items():
            if name == "pandas":
                slower = run["seconds"] < single[kind, check, engine]["seconds"]
                lost[check] = lost.get(check, True) and slower
        return {check for check, always in lost.items() if always}

    polars, duckdb = beats("polars"), beats("duckdb")
    out = []
    for label, checks in (
        ("Faster than both engines", polars & duckdb),
        ("Faster than DuckDB only", duckdb - polars),
        ("Faster than Polars only", polars - duckdb),
    ):
        if checks:
            out.append(f"- {label}: " + ", ".join(f"`{check}`" for check in sorted(checks)) + ".")
    for kind in kinds:
        for engine in ("polars", "duckdb"):
            ours, theirs = whole[kind, engine]["seconds"], whole[kind, "pandas"]["seconds"]
            if theirs < ours:
                subject = f"- For all checks on {kind} together, {_ENGINES[engine]}"
                out.append(f"{subject} is slower than pandas ({ours:.2f} s and {theirs:.2f} s).")
    return out or ["In this measurement it is nowhere."]
