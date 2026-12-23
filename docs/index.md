# tickcheck

tickcheck finds errors in market data: trades, quotes, order books and bars. Each check has a
written definition, reports the rows that break it, and is meant to give the same answer on
[Polars](https://pola.rs) and on [DuckDB](https://duckdb.org). It never changes your data.

The [checks page](checks/index.md) lists what it looks for.

## Install

tickcheck needs Python 3.11 or newer:

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install tickcheck
```

On Windows, the second line is `.venv\Scripts\activate`.

To run checks on DuckDB as well, install the extra:

```bash
pip install "tickcheck[duckdb]"
```

## Quick start

Say which data you have and which checks to run, in a file called `checks.yaml`:

```yaml
kind: trades
checks:
  nonpositive_values:
```

Then run them on your data. This example makes three trades, two of them wrong:

```python
import polars as pl

import tickcheck

trades = pl.DataFrame(
    {
        "ts": ["2026-03-09T13:30:00Z", "2026-03-09T13:30:01Z", "2026-03-09T13:30:02Z"],
        "symbol": ["ACME", "ACME", "ACME"],
        "price": [101.5, 0.0, 101.6],
        "size": [200, 100, -50],
    }
)
report = tickcheck.run(trades, "checks.yaml")

print("ok:", report.summary.ok)
for result in report.results:
    print(result.check, result.status, result.violations)
    for sample in result.samples:
        print(f"  row {sample.row}: {sample.message}")
```

It prints:

```text
ok: False
nonpositive_values fail 2
  row 1: price is 0.0
  row 2: size is -50.0
```

`report.summary.ok` is false when a check of severity `error` found something, or when a check
could not finish, so a pipeline can stop on it. `report.model_dump_json()` gives the whole report
as JSON.

Instead of a DataFrame you can pass the path of a Parquet or CSV file. See
[Configuration](guide/configuration.md) for the data tickcheck reads and every setting, and
[Command line and reports](guide/reports.md) to check files without writing Python.

If you use [Dagster](integrations/dagster.md) or [Pandera](integrations/pandera.md), the same config
works there.
