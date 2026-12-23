"""Every check once more in plain pandas, to compare the library's speed with.

Each function follows the same rule as the check of its name, at its default settings, and returns
the same table. They are written to be fast in pandas: whole columns at a time, texts that repeat
as categories, and the slow part of a rule only for the few rows that need it.

They do less than the library. They expect times in nanoseconds, no missing values, and bars
shorter than a day, and they don't check any of that.
"""

from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import exchange_calendars
import numpy as np
import pandas as pd

SECOND = 10**9
DAY = 86_400 * SECOND
SMALLEST, LARGEST = -(2**63), 2**63 - 1


@dataclass(frozen=True)
class Hours:
    """When New York is open, as arrays with one entry for each session."""

    opens: np.ndarray
    closes: np.ndarray


@dataclass(frozen=True)
class Loaded:
    """What every function here gets. The index of `rows` is the number of the row."""

    kind: str
    rows: pd.DataFrame
    hours: Hours


def load(path: Path, kind: str) -> Loaded:
    rows = pd.read_parquet(path)
    # Whole numbers, because differences and limits are then exact and need no conversion.
    rows.insert(0, "ts_ns", rows.pop("ts").dt.as_unit("ns").astype("int64"))
    for name in {"symbol", "side", "channel"} & set(rows.columns):
        rows[name] = rows[name].astype("category")
    return Loaded(kind, rows, _hours(rows["ts_ns"].min(), rows["ts_ns"].max()))


def _hours(first_ns: int, last_ns: int) -> Hours:
    first = pd.Timestamp(first_ns).normalize() - pd.Timedelta(days=21)
    last = pd.Timestamp(last_ns).normalize() + pd.Timedelta(days=35)
    days = exchange_calendars.get_calendar("XNYS", start=first, end=last).schedule
    opens, closes = (
        days[name].dt.as_unit("ns").astype("int64").to_numpy() for name in ("open", "close")
    )
    return Hours(opens, closes)


def _found(rows: pd.DataFrame, wrong: Any, **fields: Any) -> pd.DataFrame:
    """The rows where `wrong` is true, with these values next to them."""
    chosen = rows.loc[wrong, ["symbol", "ts_ns"]].rename_axis("row").reset_index()
    return chosen.assign(**{name: np.asarray(values[wrong]) for name, values in fields.items()})


# ---------------------------------------------------------------- ticks


def monotonic_timestamps(data: Loaded) -> pd.DataFrame:
    ts = data.rows["ts_ns"]
    # Without a fill value, pandas would turn the numbers into floats, which can't hold them.
    previous = ts.groupby(data.rows["symbol"], observed=True).shift(fill_value=SMALLEST)
    return _found(data.rows, ts < previous, previous_ts_ns=previous)


def duplicate_rows(data: Loaded) -> pd.DataFrame:
    same = data.rows[data.rows.duplicated(keep=False)].rename_axis("row").reset_index()
    first = same.groupby(list(data.rows.columns), observed=True)["row"].transform("min")
    found = same.assign(first_row=first)[["row", "symbol", "ts_ns", "first_row"]]
    return found[found["row"] > found["first_row"]]


def sequence_gaps(data: Loaded) -> pd.DataFrame:
    seq = data.rows["seq"]
    streams = data.rows.groupby(["symbol", "channel"], observed=True)["seq"]
    previous = streams.shift(fill_value=LARGEST)
    return _found(data.rows, seq - previous > 1, expected=previous + 1, received=seq)


def crossed_book(data: Loaded) -> pd.DataFrame:
    return _wrong_books(data, lambda best: best["bid"] > best["ask"])


def locked_book(data: Loaded) -> pd.DataFrame:
    return _wrong_books(data, lambda best: best["bid"] == best["ask"])


def _wrong_books(data: Loaded, is_wrong: Callable[[pd.DataFrame], pd.Series]) -> pd.DataFrame:
    rows = data.rows
    if data.kind == "quotes":
        wrong = is_wrong(rows) & (rows["bid_size"] > 0) & (rows["ask_size"] > 0)
        return _found(rows, wrong, bid=rows["bid"], ask=rows["ask"])
    book = ["symbol", "ts_ns"]
    levels = rows[rows["size"] > 0]
    bids = levels[levels["side"] == "bid"].groupby(book, observed=True)["price"].max()
    asks = levels[levels["side"] == "ask"].groupby(book, observed=True)["price"].min()
    best = pd.concat({"bid": bids, "ask": asks}, axis=1, join="inner")
    wrong = best[is_wrong(best)].reset_index()
    # A book is reported at its first row, which may be a level of size 0.
    near = rows.loc[rows["ts_ns"].isin(wrong["ts_ns"]), book].rename_axis("row").reset_index()
    found = near.drop_duplicates(book).merge(wrong, on=book)
    return found[["row", "symbol", "ts_ns", "bid", "ask"]]


def stale_quotes(data: Loaded) -> pd.DataFrame:
    ts, hours = data.rows["ts_ns"].to_numpy(), data.hours
    lengths = hours.closes - hours.opens
    before = lengths.cumsum() - lengths
    at = hours.opens.searchsorted(ts, side="right") - 1
    # How long the market has been open up to each quote, since the first session
    opened = before[at] + np.minimum(ts, hours.closes[at]) - hours.opens[at]
    opened = pd.Series(np.where(at < 0, 0, opened))
    previous = opened.groupby(data.rows["symbol"], observed=True).shift(fill_value=LARGEST)
    gap = opened - previous
    wrong = gap > 60 * SECOND
    return _found(data.rows, wrong, gap_ns=gap).assign(at_end=False)


def timestamp_resolution(data: Loaded) -> pd.DataFrame:
    earliest, latest = (pd.Timestamp(day).value for day in ("1971-01-01", "2100-01-01"))
    ts = data.rows["ts_ns"]
    found = _found(data.rows, ~ts.between(earliest, latest))
    # The same number may be a plausible time in another unit.
    fits, units = [], {"us": 10**3, "ms": 10**6, "s": SECOND, "d": DAY}
    for size in units.values():
        fits.append(found["ts_ns"].between(-(-earliest // size), latest // size))
    likely = np.select(fits, list(units), default="")
    return found.assign(
        likely_unit=pd.Series(likely, dtype=object).replace("", None), actual_unit=None
    )


def outlier_prints(data: Loaded) -> pd.DataFrame:
    window, limit, floor = 50, 12.0 * 1.4826, 0.0005
    price, symbol = data.rows["price"], data.rows["symbol"]
    # Closed on the left: the 50 trades before each one, without itself.
    past = price.groupby(symbol, observed=True).rolling(window, min_periods=20, closed="left")
    median = past.median().droplevel(0).sort_index()
    least = floor * median.abs()
    # The spread takes long, so only for prices that the floor alone doesn't settle.
    unsettled = (price - median).abs() > limit * least
    found = _found(data.rows, unsettled, price=price, median=median, least=least)
    spreads = pd.Series(0.0, index=found.index)
    for name, trades in found.groupby("symbol", observed=True):
        prices = price[symbol == name]
        for trade, at in zip(trades.index, prices.index.get_indexer(trades["row"]), strict=True):
            before = prices.iloc[max(at - window, 0) : at]
            spreads[trade] = np.median(np.abs(before - found["median"][trade]))
    found["allowed"] = limit * np.maximum(spreads, found.pop("least"))
    return found[(found["price"] - found["median"]).abs() > found["allowed"]]


# ---------------------------------------------------------------- values


def nonpositive_values(data: Loaded) -> pd.DataFrame:
    columns = {
        "trades": ["price", "size"],
        "quotes": ["bid", "bid_size", "ask", "ask_size"],
        "book_l2": ["price", "size"],
        "bars": ["open", "high", "low", "close"],
    }[data.kind]
    bad = pd.DataFrame({name: data.rows[name] <= 0 for name in columns}, copy=False)
    if data.kind == "book_l2":
        bad["size"] = data.rows["size"] < 0  # A size of 0 means that the level is empty.
    wrong = bad.any(axis=1)
    found = _found(data.rows, wrong)
    first = bad[wrong].to_numpy().argmax(axis=1) if len(found) else np.array([], dtype=int)
    values = data.rows.loc[wrong, columns].to_numpy()
    return found.assign(
        column=np.array(columns, dtype=object)[first], value=values[np.arange(len(found)), first]
    )


# ---------------------------------------------------------------- sessions and bars


def out_of_session(data: Loaded) -> pd.DataFrame:
    ts, hours = data.rows["ts_ns"].to_numpy(), data.hours
    at = hours.opens.searchsorted(ts, side="right") - 1
    closes = hours.closes[at]
    return _found(data.rows, (at < 0) | (ts >= closes), close_ns=closes)


def missing_bars(data: Loaded) -> pd.DataFrame:
    hours = data.hours
    bars = data.rows[["symbol", "ts_ns"]].sort_values("ts_ns", kind="stable", ignore_index=True)
    by_symbol = bars["symbol"]
    steps = bars["ts_ns"] - bars.groupby(by_symbol, observed=True)["ts_ns"].shift(
        fill_value=LARGEST
    )
    usual = steps[steps > 0].mode()  # In order, so the shortest is first when there are several.
    interval = min(int(usual.iloc[0]), DAY) if len(usual) else DAY

    in_session = -(-(hours.closes - hours.opens) // interval)
    before = in_session.cumsum() - in_session
    next_open = np.append(hours.opens[1:], LARGEST)
    ts = bars["ts_ns"].to_numpy()
    at = hours.closes.searchsorted(ts, side="right")
    known = at < len(hours.closes)
    known[known] = hours.opens[at[known]] <= ts[known]
    bars, ts, at = bars[known], ts[known], at[known]

    number = (ts - hours.opens[at]) // interval
    following = hours.opens[at] + (number + 1) * interval
    bars = bars.assign(
        place=before[at] + number,
        following=np.where(number + 1 < in_session[at], following, next_open[at]),
    )
    previous = bars.groupby("symbol", observed=True)[["place", "following"]].shift(
        fill_value=LARGEST
    )
    missing = bars["place"] - previous["place"] - 1
    wrong = missing > 0
    return pd.DataFrame(
        {
            "row": None,  # Nothing is there, so it has no row.
            "symbol": bars.loc[wrong, "symbol"],
            "ts_ns": previous.loc[wrong, "following"],
            "missing": missing[wrong],
            "interval_ns": interval,
            "next_ts_ns": bars.loc[wrong, "ts_ns"],
        }
    )


def ohlc_consistency(data: Loaded) -> pd.DataFrame:
    bars = data.rows
    rules = {
        f"{low} <= {high}": bars[low] > bars[high]
        for low, high in (
            ("low", "high"),
            ("low", "open"),
            ("low", "close"),
            ("open", "high"),
            ("close", "high"),
        )
    }
    rules["volume >= 0"] = bars["volume"] < 0
    broken = pd.DataFrame(rules, copy=False)
    wrong = broken.any(axis=1)
    names = [
        ", ".join(name for name, is_broken in zip(rules, row, strict=True) if is_broken)
        for row in broken[wrong].itertuples(index=False)
    ]
    prices = {name: bars[name] for name in ("open", "high", "low", "close", "volume")}
    found = _found(bars, wrong, **prices)
    found.insert(3, "rules", pd.Series(names, dtype=object))
    return found


def price_jump(data: Loaded) -> pd.DataFrame:
    close = data.rows["close"]
    previous = close.groupby(data.rows["symbol"], observed=True).shift()
    with np.errstate(divide="ignore", invalid="ignore"):
        jumped = np.log(close / previous).abs() > 0.2
    wrong = jumped & (close > 0) & (previous > 0)
    found = _found(data.rows, wrong, previous_close=previous, close=close)
    ratio = found["close"] / found["previous_close"]
    new_per_old = (2, 3, 4, 5, 6, 7, 8, 10, 15, 20, 25, 30, 40, 50, 100)
    splits = {"5:4": 4 / 5, "3:2": 2 / 3, "5:2": 2 / 5}
    splits |= {f"{n}:1": 1 / n for n in new_per_old} | {f"1:{n}": float(n) for n in new_per_old}
    near = [ratio.between(factor * 0.95, factor * 1.05) for factor in splits.values()]
    split = np.select(near, list(splits), default="")
    return found.assign(split=pd.Series(split, dtype=object).replace("", None))


CHECKS: dict[str, Callable[[Loaded], pd.DataFrame]] = {
    function.__name__: function
    for function in (
        monotonic_timestamps,
        duplicate_rows,
        sequence_gaps,
        crossed_book,
        locked_book,
        stale_quotes,
        timestamp_resolution,
        outlier_prints,
        nonpositive_values,
        out_of_session,
        missing_bars,
        ohlc_consistency,
        price_jump,
    )
}
