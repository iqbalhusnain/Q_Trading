from pathlib import Path

import pandas as pd


def read_csv(path):
    return pd.read_csv(path, parse_dates=["datetime"])


def gap_report(df: pd.DataFrame, datetime_col: str = "datetime") -> dict:

    s = pd.to_datetime(df[datetime_col]).sort_values().drop_duplicates()

    if len(s) < 2:
        raise ValueError("DataFrame must contain at least 2 unique timestamps.")

    # Auto-detect timeframe using the median gap
    gaps = s.diff().dropna()
    timeframe = gaps.median()

    # Calculate 24/7 continuous expectations
    duration = s.max() - s.min()
    expected = round(duration / timeframe) + 1
    actual = len(s)
    missing = expected - actual

    # Build a detailed DataFrame of all gaps larger than the detected timeframe
    gap_mask = gaps > timeframe
    missing_gaps = gaps[gap_mask]

    gaps_df = pd.DataFrame({
        "prev_candle": s.shift(1)[missing_gaps.index],
        "next_candle": s[missing_gaps.index],
        "gap_size": missing_gaps,
        "missing_bars": (missing_gaps / timeframe).round().astype(int) - 1,
    }).reset_index(drop=True)

    return {
        "timeframe": timeframe,
        "start": s.min(),
        "end": s.max(),
        "expected": expected,
        "actual": actual,
        "missing": missing,
        "completeness_pct": round((actual / expected) * 100, 2),
        "gaps": gaps_df,
    }


def last_candle_time(df):
    lst_time_stamp = df["datetime"].max()
    return lst_time_stamp


if __name__ == "__main__":
    file_path = Path(__file__).resolve().parents[1] / "m15_data" / "EURUSD_M15.csv"
    df = read_csv(file_path)

    report = gap_report(df)
    last_ts = last_candle_time(df)

    print("=== EURUSD M15 Data Summary ===")
    print(f"Duplicates         : {df['datetime'].duplicated().sum()}")
    print(f"Sorted             : {df['datetime'].is_monotonic_increasing}")
    print(f"Detected Timeframe : {report['timeframe']}")
    print(f"Start Date         : {report['start']}")
    print(f"End Date           : {report['end']}")
    print(f"Last Candle        : {last_ts}")
    print(f"Expected (24/7)    : {report['expected']:,}")
    print(f"Actual Candles     : {report['actual']:,}")
    print(f"Missing (24/7)     : {report['missing']:,} ({100 - report['completeness_pct']:.2f}%)")
    print(f"Total Gaps Found   : {len(report['gaps']):,}")

    # Gaps shorter than 20h are suspicious holes (weekends and holidays are longer)
    intraday_gaps = report["gaps"][report["gaps"]["gap_size"] < pd.Timedelta("20 hours")]
    print(f"Suspicious Holes   : {len(intraday_gaps)}")
    if not intraday_gaps.empty:
        print("\nTop 5 Holes:")
        print(intraday_gaps.sort_values("missing_bars", ascending=False).head(5).to_string(index=False))
