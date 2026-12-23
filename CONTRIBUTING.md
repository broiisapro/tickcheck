# Contributing

Thank you for helping. Bug reports, ideas and pull requests are all welcome. Please follow the
[code of conduct](CODE_OF_CONDUCT.md), and report security problems [privately](SECURITY.md).

## Set up

With [uv](https://docs.astral.sh/uv/):

```bash
git clone https://github.com/broiisapro/tickcheck
cd tickcheck
uv sync --frozen --all-extras
```

## Before you open a pull request

```bash
uv run ruff check .
uv run ruff format --check .
uv run mypy tickcheck
uv run pytest -q -n auto
uv run mkdocs build --strict
```

- Add a test that fails without your change.
- Start each commit message with `feat:`, `fix:`, `docs:`, `test:`, `perf:`, `refactor:`, `build:`,
  `ci:` or `chore:`. The changelog is made from them.
- Keep a pull request to one thing, and say how you checked it.
- For something large, open an issue first.

Issues labelled [good first issue](https://github.com/broiisapro/tickcheck/labels/good%20first%20issue)
are small and clear.

## Add a check in five steps

This adds `small_trades`, which finds trades below a minimum size. Do the steps as written to see
everything a check needs, then change it into yours. A check that only you need can live in a package
of its own instead: see
[your own checks](https://broiisapro.github.io/tickcheck/guide/plugins/).

### 1. Write the check

It has its rule twice, once for each engine, and both must find the same rows. tickcheck finds the
module by itself.

Save this as `tickcheck/checks/tick/small.py`:

```python
"""`small_trades`: trades below a minimum size."""

from collections.abc import Mapping
from typing import TYPE_CHECKING

import polars as pl
from pydantic import Field

from tickcheck.checks.base import Check, Context, Rows
from tickcheck.model import Scalar
from tickcheck.params import CheckParams

if TYPE_CHECKING:
    from duckdb import DuckDBPyConnection, DuckDBPyRelation


class SmallParams(CheckParams):
    min_size: float = Field(default=1, gt=0, description="The smallest size that is fine.")


class SmallTrades(Check[SmallParams]):
    """A trade is a violation when its size is below `min_size`."""

    name = "small_trades"
    kinds = frozenset({"trades"})
    # What a violation has besides its row, symbol and time.
    fields = {"size": pl.Float64()}
    Params = SmallParams

    def needs(self, params: SmallParams, ctx: Context) -> tuple[str, ...]:
        # Rows without a size are left out and counted as skipped.
        return ("size",)

    def lookback(self, params: SmallParams) -> Rows:
        # No other row decides about a row.
        return Rows(0)

    def polars(self, data: pl.LazyFrame, params: SmallParams, ctx: Context) -> pl.LazyFrame:
        return data.filter(pl.col("size") < params.min_size).select(
            "row", "symbol", "ts_ns", "size"
        )

    def duckdb(
        self, con: "DuckDBPyConnection", table: str, params: SmallParams, ctx: Context
    ) -> "DuckDBPyRelation":
        return con.sql(f"""
            SELECT row, symbol, ts_ns, size FROM {table}
            WHERE size < '{params.min_size!r}'::DOUBLE
        """)

    def describe(self, violation: Mapping[str, Scalar]) -> str:
        return f"size {violation['size']} is too small"


CHECKS = (SmallTrades(),)
```

### 2. Teach the generator the error

The test data generator puts known errors into clean data, which is how each check is scored.

Save this as `tickcheck/synth/inject_tick_small_trades.py`:

```python
"""Trades below a minimum size."""

from collections.abc import Sequence

import polars as pl

from tickcheck.synth.base import Injector, Marks, Tools, change


class Small(Injector):
    """A trade gets a size of half a unit."""

    name = "small_trades"
    kinds = frozenset({"trades"})

    def inject(
        self,
        data: pl.DataFrame,
        places: Sequence[int],
        tools: Tools,  # noqa: ARG002
    ) -> tuple[pl.DataFrame, Marks]:
        return change(data, places, size=[0.5] * len(places)), {self.name: places}


INJECTORS = (Small(),)
```

Name every check that a change trips, or it looks like a false alarm in the scores. The generator for
`nonpositive_values` also writes sizes of 0 and below, which are too small as well. In
`tickcheck/synth/inject_common.py`, add this line, with the same indentation, below the line
`marks["outlier_prints"] = prices`:

```python
marks["small_trades"] = sizes
```

### 3. State the rule twice more

A test makes up many small tables and compares what both engines find with this.

In `tests/tick/test_generated.py`, add this function above the line `CASES = {`:

```python
def small(rows: list[Row], params: dict[str, Any], _: Kind) -> Iterator[Row]:
    return (row for row in known(rows, "size") if row["size"] < params.get("min_size", 1))
```

Then add this line inside `CASES`, right after `CASES = {`:

```python
    "small_trades": Case(small, ("trades",)),
```

The tests of the generator list the names of the checks too. In `tests/core/test_synth.py`, add this
line inside `NAMES`, right after `NAMES = {`:

```text
    "small_trades",
```

The benchmark compares every check with the same rule in plain pandas, and a test makes sure that
both find the same. In `benchmarks/pandas_versions.py`, add this function above the line
`CHECKS: dict[str, Callable[[Loaded], pd.DataFrame]] = {`:

```python
def small_trades(data: Loaded) -> pd.DataFrame:
    size = data.rows["size"]
    return _found(data.rows, size < 1, size=size)
```

Then add this line inside `CHECKS`, right after `for function in (` in
`benchmarks/pandas_versions.py`:

```text
        small_trades,
```

### 4. Write its page

Every check has a page with these five sections.

Save this as `docs/checks/tick/small_trades.md`:

````markdown
# small_trades

## What it finds

Trades that are smaller than a minimum size.

Works on trades.

## Definition

A trade is a violation when its size < `min_size`. A missing size is never a violation.

## Parameters

| Name | Default | Meaning |
|---|---|---|
| `min_size` | 1 | The smallest size that is fine |

## Example that fails

```python
import polars as pl
import tickcheck

trades = pl.DataFrame(
    {"ts": ["2026-03-09T13:30:00Z"], "symbol": ["ACME"], "price": [101.5], "size": [0.5]}
)
report = tickcheck.run(trades, {"kind": "trades", "checks": {"small_trades": None}})
print(report.results[0].samples[0].message)
```

```text
size 0.5 is too small
```

## Limits

- Some markets trade fractions of a unit. Set `min_size` to suit yours.

How often it is right on injected errors is on the [scores page](../../scores.md).
````

### 5. Add it to the lists

Add this row to the table under "Checks" in `README.md`:

```text
| `small_trades` | a trade below a minimum size | trades |
```

Add this row to the table under "What stays in memory" in `docs/guide/streaming.md`:

```text
| `small_trades` | nothing |
```

Add this line at the end of `examples/trades_checks.yaml`:

```yaml
  small_trades:
```

Then measure it and write the scores pages:

```bash
uv run python docs/_scores.py
```

Now run the checks listed above; `uv run ruff format .` tidies up what you pasted.
`uv run tickcheck explain small_trades` shows your new check.
