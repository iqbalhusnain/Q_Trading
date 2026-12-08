"""Update the M15 candle CSVs in m15_data/ from MetaTrader 5.

For each symbol:
  * append the candles missing after the last stored candle
  * download the full available history when the file is missing (or --full)
  * optionally re-fetch suspicious intraday holes inside the stored range (--repair)

Examples:
    python scripts/update_data.py
    python scripts/update_data.py --symbols EURUSD XAUUSD
    python scripts/update_data.py --full
    python scripts/update_data.py --repair
"""
import argparse
import logging
import os
import sys
import time
from pathlib import Path

import MetaTrader5 as mt5
import pandas as pd

TIMEFRAME = mt5.TIMEFRAME_M15
CANDLE = pd.Timedelta(minutes=15)
COLUMNS = ["datetime", "open", "high", "low", "close", "volume", "spread", "real_volume"]
DATE_FORMAT = "%Y-%m-%d %H:%M:%S"
FILE_SUFFIX = "_M15.csv"
PAGE = 50000                             # max bars per MT5 request
HOLE_THRESHOLD = pd.Timedelta(hours=20)   # gaps below this are suspicious, not weekends/holidays
SERVER_OFFSET_WARN = 60                  # seconds

log = logging.getLogger("update_data")


def utc_now():
    """UTC 'now' as a naive pd.Timestamp.

    The MetaTrader5 package interprets plain datetime arguments as LOCAL time
    but pd.Timestamp as UTC, so always pass pd.Timestamp to MT5 calls.
    """
    return pd.Timestamp.now(tz="UTC").tz_localize(None)


def parse_args(argv=None):
    default_dir = Path(__file__).resolve().parents[1] / "m15_data"
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--symbols", nargs="+",
                        help="symbols to update (default: every *_M15.csv file in --data-dir)")
    parser.add_argument("--full", action="store_true",
                        help="re-download the whole available history and overwrite the files")
    parser.add_argument("--repair", action="store_true",
                        help="re-fetch suspicious intraday holes inside the stored range")
    parser.add_argument("--data-dir", type=Path, default=default_dir,
                        help=f"where the CSVs live (default: {default_dir})")
    parser.add_argument("-v", "--verbose", action="store_true")
    return parser.parse_args(argv)


def connect(symbols):
    if not mt5.initialize():
        raise SystemExit(f"MetaTrader5 initialize() failed: {mt5.last_error()}")
    for symbol in symbols:
        if not mt5.symbol_select(symbol, True):
            log.warning("%s: cannot select in Market Watch (%s)", symbol, mt5.last_error())
    time.sleep(1)  # give the terminal a moment to sync history

    # Warn when the broker clock drifts away from UTC: CSV timestamps are server time.
    tick = next((t for t in (mt5.symbol_info_tick(s) for s in symbols) if t), None)
    if tick is not None and time.time() - tick.time < 300:
        offset = tick.time - time.time()
        if abs(offset) > SERVER_OFFSET_WARN:
            log.warning("MT5 server time is %+.0f min away from UTC; CSV timestamps may shift",
                        offset / 60)


def to_frame(rates):
    df = pd.DataFrame(rates)
    df["datetime"] = pd.to_datetime(df["time"], unit="s")
    df = df.rename(columns={"tick_volume": "volume"})
    df = df[COLUMNS].astype({"volume": "int64", "spread": "int64", "real_volume": "int64"})
    # Drop the candle still being built: its OHLC will change and would break idempotency.
    return df[df["datetime"] + CANDLE <= utc_now()]


def fetch_candles(symbol, start, end):
    """MT5 candles in [start, end] (server time) as a CSV-shaped DataFrame."""
    rates = mt5.copy_rates_range(symbol, TIMEFRAME, pd.Timestamp(start), pd.Timestamp(end))
    if rates is None:
        raise RuntimeError(f"copy_rates_range failed: {mt5.last_error()}")
    if len(rates) == 0:
        return pd.DataFrame(columns=COLUMNS)
    return to_frame(rates)


def fetch_all(symbol):
    """Download the whole history the terminal keeps, paging backwards from the newest candle."""
    frames = []
    pos = 0
    for _ in range(10):  # safety cap: 10 pages x 50k bars
        rates = mt5.copy_rates_from_pos(symbol, TIMEFRAME, pos, PAGE)
        if rates is None:
            if pos == 0:
                raise RuntimeError(f"copy_rates_from_pos failed: {mt5.last_error()}")
            break  # no older pages available
        if len(rates) == 0:
            break
        frames.append(to_frame(rates))
        if len(rates) < PAGE:
            break
        pos += len(rates)
    return merge(*frames)


def read_csv(path):
    if not path.exists():
        return None
    df = pd.read_csv(path, parse_dates=["datetime"])
    return df if not df.empty else None


def write_csv(df, path):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    df.to_csv(tmp, index=False, date_format=DATE_FORMAT)
    os.replace(tmp, path)  # atomic: a crash never leaves a half-written CSV


def merge(*frames):
    frames = [f for f in frames if f is not None and not f.empty]
    if not frames:
        return pd.DataFrame(columns=COLUMNS)
    merged = pd.concat(frames, ignore_index=True)
    return (merged.drop_duplicates(subset="datetime", keep="last")
                  .sort_values("datetime")
                  .reset_index(drop=True))


def changed(old, new):
    """True when new differs from old (None counts as changed)."""
    if old is None:
        return True
    old = old[COLUMNS].reset_index(drop=True)
    return not old.equals(new[COLUMNS].reset_index(drop=True))


def fetch_history(symbol, start):
    """Fetch [start, now], retrying while the terminal is still syncing older data."""
    frames = []
    cursor = start
    stale = 0
    for _ in range(12):
        chunk = fetch_candles(symbol, cursor, utc_now())
        if chunk.empty:
            break
        frames.append(chunk)
        new_last = chunk["datetime"].max()
        if new_last > cursor:
            cursor = new_last
            stale = 0
            continue
        # No progress: the terminal may still be downloading, wait and retry.
        stale += 1
        if stale > 3:
            break
        time.sleep(1.5)
    return merge(*frames)


def warn_on_revision(existing, new, symbol):
    """The re-fetched last candle can differ if it was saved while still forming."""
    if existing is None or existing.empty or new.empty:
        return
    stored = existing.iloc[-1]
    broker = new[new["datetime"] == stored["datetime"]]
    if broker.empty:
        return
    broker = broker.iloc[-1]
    for col in ("open", "high", "low", "close"):
        if abs(float(stored[col]) - float(broker[col])) > 1e-9:
            log.warning("%s: broker history differs from stored candle %s (keeping broker version)",
                        symbol, stored["datetime"])
            return


def find_holes(df):
    """Suspicious gaps: bigger than one candle, shorter than a weekend/holiday."""
    gaps = df["datetime"].diff()
    mask = (gaps > CANDLE) & (gaps < HOLE_THRESHOLD)
    return list(zip(df["datetime"].shift(1)[mask], df["datetime"][mask]))


def update_symbol(symbol, data_dir, full=False, repair=False):
    path = data_dir / f"{symbol}{FILE_SUFFIX}"
    existing = None if full else read_csv(path)

    if existing is None:
        log.info("%s: no local data, downloading full history", symbol)
        merged = fetch_all(symbol)
        if merged.empty:
            raise RuntimeError("no history returned by the terminal")
        # The terminal may still be syncing: retry for whatever is newer than its cache.
        merged = merge(merged, fetch_history(symbol, merged["datetime"].max()))
    else:
        last = existing["datetime"].max()
        new = fetch_history(symbol, last)
        warn_on_revision(existing, new, symbol)
        merged = merge(existing, new)
        added = len(merged) - len(existing)
        if added:
            log.info("%s: OK, %d new candles (up to %s)", symbol, added, merged["datetime"].max())
        else:
            log.info("%s: up to date (%s)", symbol, merged["datetime"].max())

    if repair:
        holes = find_holes(merged)
        for start, end in holes:
            merged = merge(merged, fetch_candles(symbol, start, end))
        if holes:
            remaining = len(find_holes(merged))
            log.info("%s: repaired %d of %d hole(s)", symbol, len(holes) - remaining, len(holes))

    if changed(existing, merged):
        write_csv(merged, path)


def main(argv=None):
    args = parse_args(argv)
    logging.basicConfig(level=logging.DEBUG if args.verbose else logging.INFO,
                        format="%(levelname)-7s %(message)s")

    symbols = args.symbols
    if not symbols:
        symbols = sorted(p.name[:-len(FILE_SUFFIX)] for p in args.data_dir.glob(f"*{FILE_SUFFIX}"))
    if not symbols:
        log.error("no symbols to update: pass --symbols or put *%s files in %s",
                  FILE_SUFFIX, args.data_dir)
        return 1

    failures = 0
    try:
        connect(symbols)
        for symbol in symbols:
            try:
                update_symbol(symbol, args.data_dir, full=args.full, repair=args.repair)
            except Exception as exc:  # keep going with the remaining symbols
                failures += 1
                log.error("%s: FAILED - %s", symbol, exc)
    finally:
        mt5.shutdown()
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
