# Speed

Every check on 10 million rows, on Polars, on DuckDB and written by hand in pandas. The three give
the same findings, or the measurement is thrown away. tickcheck is not faster at everything.

<!-- results -->

## How it was measured

- The data is made by the generator of test data, with a few errors of every kind in it.
- **All checks, from a file** is the time to open a Parquet file, prepare it and run every check for
  that kind of data. **Each check** starts with the data already in memory.
- The fastest of several runs counts, after a first run on a small table.
- The pandas versions work on whole columns, with no loop over all rows. They do a little less than
  tickcheck: they expect clean input, and don't count rows with missing values.

## Reading the numbers

- Polars and DuckDB use all cores, and pandas uses one for nearly everything. On fewer cores, or a
  busy computer, tickcheck loses more speed than pandas does.
- DuckDB skips blocks of rows that can't have a violation, so a check such as `nonpositive_values`
  hardly reads anything when errors are rare. Data with many errors takes longer.
- Your data and computer are different. To measure them, see
  [how to run it](https://github.com/broiisapro/tickcheck/blob/main/benchmarks/README.md).
