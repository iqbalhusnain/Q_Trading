"""Update candle CSVs in m15_data/ from MetaTrader 5.

For each symbol and the chosen timeframe:
  * append the candles missing after the last stored candle
  * download the full available history when the file is missing (or --full)
  * optionally re-fetch suspicious intraday holes inside the stored range (--repair)

Files are named <SYMBOL>_<TIMEFRAME>.csv, e.g. EURUSD_M15.csv or EURUSD_H4.csv.

Examples:
    python scripts/update_data.py
    python scripts/update_data.py --symbols EURUSD XAUUSD --timeframe H4
    python scripts/update_data.py --timeframe D1
    python scripts/update_data.py --full
    python scripts/update_data.py --repair
    python scripts/update_data.py --since 1990-01-01 --timeframe D1
"""
import argparse
import logging
import os
import sys
import time
from pathlib import Path

import MetaTrader5 as mt5
import pandas as pd

COLUMNS = ["datetime", "open", "high", "low", "close", "volume", "spread", "real_volume"]
DATE_FORMAT = "%Y-%m-%d %H:%M:%S"
PAGE = 50000                            # max bars per MT5 request
SERVER_OFFSET_WARN = 60                 # seconds

# Per-timeframe settings: MT5 constant, candle size, gap threshold for --repair,
# and the longest span one copy_rates_range request may cover (the terminal
# rejects huge ranges with 'Invalid params').
TIMEFRAMES = {
    "M15": {"mt5": mt5.TIMEFRAME_M15, "candle": pd.Timedelta(minutes=15),
            "hole": pd.Timedelta(hours=20), "span": pd.Timedelta(days=120)},
    "H1": {"mt5": mt5.TIMEFRAME_H1, "candle": pd.Timedelta(hours=1),
           "hole": pd.Timedelta(hours=20), "span": pd.Timedelta(days=730)},
    "H4": {"mt5": mt5.TIMEFRAME_H4, "candle": pd.Timedelta(hours=4),
           "hole": pd.Timedelta(hours=12), "span": pd.Timedelta(days=1826)},
    "D1": {"mt5": mt5.TIMEFRAME_D1, "candle": pd.Timedelta(days=1),
           "hole": pd.Timedelta(days=2, hours=12), "span": pd.Timedelta(days=18262)},
}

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
                        help="symbols to update (default: every file for --timeframe in --data-dir)")
    parser.add_argument("--timeframe", default="M15", choices=list(TIMEFRAMES),
                        help="candle timeframe to update (default: M15)")
    parser.add_argument("--full", action="store_true",
                        help="re-download the whole available history and overwrite the files")
    parser.add_argument("--repair", action="store_true",
                        help="re-fetch suspicious intraday holes inside the stored range")
    parser.add_argument("--since",
                        help="also fetch history from this date (e.g. 1990-01-01) and merge it "
                             "in; never shrinks the stored file")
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


def to_frame(rates, candle):
    df = pd.DataFrame(rates)
    df["datetime"] = pd.to_datetime(df["time"], unit="s")
    df = df.rename(columns={"tick_volume": "volume"})
    df = df[COLUMNS].astype({"volume": "int64", "spread": "int64", "real_volume": "int64"})
    # Drop the candle still being built: its OHLC will change and would break idempotency.
    return df[df["datetime"] + candle <= utc_now()]


def fetch_candles(symbol, start, end, timeframe):
    """MT5 candles in [start, end] (server time) as a CSV-shaped DataFrame."""
    cfg = TIMEFRAMES[timeframe]
    rates = mt5.copy_rates_range(symbol, cfg["mt5"], pd.Timestamp(start), pd.Timestamp(end))
    if rates is None:
        raise RuntimeError(f"copy_rates_range failed: {mt5.last_error()}")
    if len(rates) == 0:
        return pd.DataFrame(columns=COLUMNS)
    return to_frame(rates, cfg["candle"])


def rates_from_pos(symbol, timeframe, pos, count, attempts=3):
    """copy_rates_from_pos with retries: the first call can fail while the terminal builds history."""
    for i in range(attempts):
        rates = mt5.copy_rates_from_pos(symbol, TIMEFRAMES[timeframe]["mt5"], pos, count)
        if rates is not None:
            return rates
        if i < attempts - 1:
            time.sleep(2)
    return None


def fetch_all(symbol, timeframe):
    """Download the whole history the terminal keeps, paging backwards from the newest candle."""
    cfg = TIMEFRAMES[timeframe]
    frames = []
    pos = 0
    for _ in range(10):  # safety cap: 10 pages x 50k bars
        rates = rates_from_pos(symbol, timeframe, pos, PAGE)
        if rates is None:
            if pos == 0:
                raise RuntimeError(f"copy_rates_from_pos failed: {mt5.last_error()}")
            break  # no older pages available
        if len(rates) == 0:
            break
        frames.append(to_frame(rates, cfg["candle"]))
        if len(rates) < PAGE:
            break
        pos += len(rates)
    return merge(*frames)


def fetch_history(symbol, start, timeframe):
    """Fetch [start, now] in bounded windows, retrying busy windows.

    One huge range request is rejected by the terminal ('Invalid params'), so
    the span is sliced per timeframe. Every window advances the cursor, so the
    loop always terminates; gaps stay visible to --repair / the next run.
    """
    cfg = TIMEFRAMES[timeframe]
    frames = []
    cursor = pd.Timestamp(start)
    now = utc_now()
    while cursor < now:
        end = min(now, cursor + cfg["span"])
        chunk = None
        for attempt in range(4):
            try:
                chunk = fetch_candles(symbol, cursor, end, timeframe)
                break
            except RuntimeError:
                if attempt == 3:
                    raise
                time.sleep(1.5)
        if chunk is not None and not chunk.empty:
            frames.append(chunk)
        cursor = end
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


def find_holes(df, candle, threshold):
    """Suspicious gaps: bigger than one candle, shorter than a weekend/holiday."""
    gaps = df["datetime"].diff()
    mask = (gaps > candle) & (gaps < threshold)
    return list(zip(df["datetime"].shift(1)[mask], df["datetime"][mask]))


def update_symbol(symbol, data_dir, timeframe, full=False, repair=False, since=None):
    cfg = TIMEFRAMES[timeframe]
    path = data_dir / f"{symbol}_{timeframe}.csv"
    existing = None if full else read_csv(path)

    if existing is None:
        log.info("%s %s: no local data, downloading full history", symbol, timeframe)
        merged = fetch_all(symbol, timeframe)
        if merged.empty:
            raise RuntimeError("no history returned by the terminal")
        # The terminal may still be syncing: retry for whatever is newer than its cache.
        merged = merge(merged, fetch_history(symbol, merged["datetime"].max(), timeframe))
    else:
        last = existing["datetime"].max()
        new = fetch_history(symbol, last, timeframe)
        warn_on_revision(existing, new, symbol)
        merged = merge(existing, new)
        added = len(merged) - len(existing)
        if added:
            log.info("%s %s: OK, %d new candles (up to %s)", symbol, timeframe, added,
                     merged["datetime"].max())
        else:
            log.info("%s %s: up to date (%s)", symbol, timeframe, merged["datetime"].max())

    if repair:
        holes = find_holes(merged, cfg["candle"], cfg["hole"])
        for start, end in holes:
            merged = merge(merged, fetch_candles(symbol, start, end, timeframe))
        if holes:
            remaining = len(find_holes(merged, cfg["candle"], cfg["hole"]))
            log.info("%s %s: repaired %d of %d hole(s)", symbol, timeframe,
                     len(holes) - remaining, len(holes))

    if since is not None:
        before = len(merged)
        earlier = fetch_history(symbol, pd.Timestamp(since), timeframe)
        merged = merge(earlier, merged)  # stored candles win on overlap
        if len(merged) > before:
            log.info("%s %s: deepened %d -> %d candles (now from %s)", symbol, timeframe,
                     before, len(merged), merged["datetime"].min())
        else:
            log.info("%s %s: no older history available before %s", symbol, timeframe,
                     merged["datetime"].min())

    if changed(existing, merged):
        write_csv(merged, path)


def main(argv=None):
    args = parse_args(argv)
    logging.basicConfig(level=logging.DEBUG if args.verbose else logging.INFO,
                        format="%(levelname)-7s %(message)s")

    suffix = f"_{args.timeframe}.csv"
    symbols = args.symbols
    if not symbols:
        symbols = sorted(p.name[:-len(suffix)] for p in args.data_dir.glob(f"*{suffix}"))
    if not symbols:
        log.error("no symbols to update: pass --symbols or put *%s files in %s",
                  suffix, args.data_dir)
        return 1

    failures = 0
    try:
        connect(symbols)
        for symbol in symbols:
            try:
                update_symbol(symbol, args.data_dir, args.timeframe,
                              full=args.full, repair=args.repair, since=args.since)
            except Exception as exc:  # keep going with the remaining symbols
                failures += 1
                log.error("%s: FAILED - %s", symbol, exc)
    finally:
        mt5.shutdown()
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
