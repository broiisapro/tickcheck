# Benchmarks

How fast every check is on Polars, on DuckDB and in plain pandas.

```
uv run python benchmarks/run.py --rows 10000000 --out benchmarks/results.json
```

It needs the `duckdb` extra, macOS or Linux, about 8 GB of free memory and a few minutes in which
the computer does little else. `--kinds trades` measures only one kind of data. The numbers of the
last run are in [`results.json`](results.json).

## What is measured

The data is made up by `tickcheck.synth`: 10 million rows each of trades, quotes, order books and
bars, with a few errors of every kind put in. Every check runs with its default settings and with
the sessions of the New York Stock Exchange.

- **Each check:** the time from data in memory to the finished table of violations. The library
  starts with a Polars DataFrame or a DuckDB table, pandas with its own DataFrame.
- **All checks, from the file:** the time to open a Parquet file, prepare it and run every check
  for that kind of data. This is what a user waits for.
- **Peak memory:** the most memory the process had used after the first of those whole runs,
  including Python and the packages.

Every combination of engine and kind of data has a new process to itself, one after the other. It
first does everything once on 20,000 rows, so that imports and other one-time work don't count.
Everything is measured three times, up to 20 times if it takes only moments, and not again once five
seconds have passed. The fastest run counts.

## Why the comparison is fair

- **The same findings.** The command compares every violation and every value in it, and saves
  nothing unless pandas and both engines agree exactly. The tests do the same on other data, with
  ties, repeats and times that step back.
- **pandas as it should be written.** [`pandas_versions.py`](pandas_versions.py) works on whole
  columns, stores texts that repeat as categories and has no loop over all rows. Where the library
  saves work, as with the spread in `outlier_prints`, pandas does too.
- **pandas does a little less.** The library also counts and skips rows with missing values, takes
  other time units, and checks the types of the columns. The pandas versions expect clean input.

## How to read the numbers

- The library isn't faster at everything. Comparing each row with the one before it, as
  `monotonic_timestamps` and `price_jump` do, is one short pass, and pandas is faster at that than
  both engines. It also beats DuckDB at `missing_bars`, `out_of_session`, `sequence_gaps` and
  `stale_quotes`. The
  library gains most where there is more to work out: `duplicate_rows`, order books and, on Polars,
  `outlier_prints`.
- Polars and DuckDB use all cores, and pandas uses one for nearly everything. With fewer cores, or
  when other programs need them, the library loses more speed than pandas does.
- DuckDB first copies the data into a table of its own, which is part of the time from the file.
- DuckDB keeps the lowest and highest value of every block of rows. A check such as
  `nonpositive_values` skips the blocks that can't have a violation, so with few errors in the
  data it hardly reads anything. Data with errors everywhere takes longer.
- `load_average` in the results is how many cores all programs wanted, before the run and at its
  end. On a computer with 10 cores, use the times only when it was below 5 before and below 20 after:
  the run itself leaves it at about 10. When another program started halfway, some times tripled.
