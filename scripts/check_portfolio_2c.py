"""Standalone verifier for 2C portfolio replay.

Reconstructs each daily USD account from exported fills + FX observations + daily marks,
without MT5 or production accounting imports. Also runs corruption detection tests.

Usage:
    python scripts/check_portfolio_2c.py
"""
from __future__ import annotations

import json
import math
import shutil
import tempfile
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "results" / "portfolio_2c"
START_EQUITY = 100_000.0
NAMED = [("XAGUSD", 3680), ("XAGUSD", 3651), ("AUDJPY", 4453)]


def load_daily(path):
    d = pd.read_csv(path)
    d["date"] = pd.to_datetime(d["date"]).dt.strftime("%Y-%m-%d")
    return d


def _load_market_for_verifier():
    # Independent data load (no replay accounting). Uses same local D1 bars.
    import sys
    sys.path.insert(0, str(ROOT / "scripts"))
    from mr_alpha import load_all
    data = load_all()
    market = {}
    for sym, d in data.items():
        m = {}
        dates = pd.to_datetime(d["dates"]).dt.strftime("%Y-%m-%d").tolist()
        c = d["close"].astype(float); sp = d["spread"].astype(float)
        for i, dt in enumerate(dates):
            m[dt] = {"bid": float(c[i]), "ask": float(c[i] + sp[i]), "close": float(c[i])}
        m["_dates"] = dates
        market[sym] = m
    return market


def _market_fx_rate(market, symbol, date, mode):
    quote = symbol[3:]
    if quote == 'USD':
        return 1.0, 'USD', date, 1.0, 'identity'
    if quote in ('CAD','CHF','JPY'):
        src, direction = f'USD{quote}', 'inverse'
    else:
        src, direction = f'{quote}USD', 'direct'
    m = market.get(src, {})
    if mode == 'mark':
        bar = m.get(date)
        if bar is not None and bar['close'] > 0:
            px = bar['close']; rate=(1.0/px) if direction=='inverse' else px
            return rate, src, date, px, direction
        dates = m.get('_dates', [])
        avail = [d for d in dates if d <= date]
    else:
        dates = m.get('_dates', [])
        avail = [d for d in dates if d < date]
    if avail:
        d2 = avail[-1]; bar=m.get(d2)
        if bar and bar['close']>0:
            px=bar['close']; rate=(1.0/px) if direction=='inverse' else px
            return rate, src, d2, px, direction
    return None, src, None, None, direction


def _fx_from_export(fx_rows, symbol, date, mode):
    # prefer exact mode, else any; last wins
    key = (symbol, date, mode)
    if key in fx_rows:
        return fx_rows[key]
    key2 = (symbol, date, None)
    if key2 in fx_rows:
        return fx_rows[key2]
    # fall back to any mode for symbol/date
    for (s,d,m),v in fx_rows.items():
        if s==symbol and d==date:
            return v
    return None


def reconstruct_from_fills(fills_path, fx_path, daily_path, market=None):
    fills = pd.read_csv(fills_path)
    fx = pd.read_csv(fx_path)
    daily = load_daily(daily_path)
    # fx lookup: (symbol,date,mode) -> rate (last wins)
    fx_rows = {}
    for r in fx.itertuples():
        mode = getattr(r, "mode", None)
        if isinstance(mode, float) and math.isnan(mode):
            mode = None
        fx_rows[(r.symbol, str(r.date), mode)] = float(r.rate)
        fx_rows[(r.symbol, str(r.date), None)] = float(r.rate)

    if market is None:
        market = _load_market_for_verifier()

    cash2 = START_EQUITY
    positions = {}  # (symbol,parent) -> {qty, avg, mult, symbol, last_bar}
    fills_by_date = {}
    for r in fills.itertuples():
        fills_by_date.setdefault(str(r.date), []).append(r)

    realized_total = 0.0
    fee_total = 0.0
    # replay fills in file order (already ordered) to reconstruct positions/cash
    for r in fills.itertuples():
        mode = getattr(r, "fx_mode", None)
        if isinstance(mode, float) and math.isnan(mode):
            mode = None
        if mode is None:
            mode = "decision" if str(r.leg) in ("entry","flip_open") else "mark"
        rate = _fx_from_export(fx_rows, r.symbol, str(r.date), mode)
        if rate is None:
            if str(r.symbol).endswith("USD"):
                rate = 1.0
            else:
                raise AssertionError(f"missing fx for {r.symbol} {r.date} mode={mode}")
        key = (r.symbol, int(r.parent))
        pos = positions.get(key)
        prev_qty = pos["qty"] if pos else 0.0
        avg = pos["avg"] if pos else 0.0
        qty = float(r.qty)
        px = float(r.price)
        mult = float(r.multiplier)
        fee_q = float(r.fee_quote)
        new_qty = prev_qty + qty
        realized_quote = 0.0
        if prev_qty != 0 and ((prev_qty > 0) != (new_qty > 0) or abs(new_qty) < abs(prev_qty)):
            closing = min(abs(prev_qty), abs(qty))
            realized_quote = (closing * (px - avg) if prev_qty > 0 else closing * (avg - px)) * mult
        realized_usd = realized_quote * rate
        fee_usd = fee_q * rate
        if abs(new_qty) < 1e-12:
            avg_new = 0.0
        elif prev_qty == 0 or (prev_qty > 0) != (new_qty > 0):
            avg_new = px
        elif abs(new_qty) > abs(prev_qty):
            avg_new = (avg * abs(prev_qty) + px * abs(qty)) / abs(new_qty)
        else:
            avg_new = avg
        cash2 = cash2 + realized_usd - fee_usd
        realized_total += realized_usd
        fee_total += fee_usd
        if abs(new_qty) < 1e-12:
            positions.pop(key, None)
        else:
            positions[key] = {"qty": new_qty, "avg": avg_new, "mult": mult, "symbol": r.symbol,
                              "last_bar": market.get(r.symbol, {}).get(str(r.date))}
        if abs(realized_usd - float(r.realized_usd)) > 1e-6:
            raise AssertionError(f"realized_usd mismatch {r.symbol} {r.parent} {r.leg} {realized_usd} {r.realized_usd}")
        if abs(cash2 - float(r.cash_after)) > 1e-4:
            raise AssertionError(f"cash mismatch {r.symbol} {r.parent} {r.leg} {cash2} {r.cash_after}")

    # Independent full daily equity reconstruction from positions + prices + FX rates (mark mode)
    # Rebuild day-by-day from fills.
    cash_d = START_EQUITY
    pos_d = {}
    fill_idx = 0
    fill_list = list(fills.itertuples())
    fills_grouped = {}
    for r in fill_list:
        fills_grouped.setdefault(str(r.date), []).append(r)
    max_abs = 0.0
    max_day = None
    daily_map = {str(r.date): float(r.equity_usd) for r in daily.itertuples()}
    for rday in daily.itertuples():
        date = str(rday.date)
        # apply fills for date in order
        for r in fills_grouped.get(date, []):
            mode = getattr(r, "fx_mode", None)
            if isinstance(mode, float) and math.isnan(mode):
                mode = None
            if mode is None:
                mode = "decision" if str(r.leg) in ("entry","flip_open") else "mark"
            rate = _fx_from_export(fx_rows, r.symbol, date, mode)
            key = (r.symbol, int(r.parent))
            pos = pos_d.get(key)
            prev_qty = pos["qty"] if pos else 0.0
            avg = pos["avg"] if pos else 0.0
            qty = float(r.qty); px=float(r.price); mult=float(r.multiplier); fee_q=float(r.fee_quote)
            new_qty = prev_qty + qty
            realized_quote = 0.0
            if prev_qty != 0 and ((prev_qty > 0) != (new_qty > 0) or abs(new_qty) < abs(prev_qty)):
                closing = min(abs(prev_qty), abs(qty))
                realized_quote = (closing * (px - avg) if prev_qty > 0 else closing * (avg - px)) * mult
            cash_d = cash_d + realized_quote * rate - fee_q * rate
            if abs(new_qty) < 1e-12:
                avg_new = 0.0
            elif prev_qty == 0 or (prev_qty > 0) != (new_qty > 0):
                avg_new = px
            elif abs(new_qty) > abs(prev_qty):
                avg_new = (avg * abs(prev_qty) + px * abs(qty)) / abs(new_qty)
            else:
                avg_new = avg
            if abs(new_qty) < 1e-12:
                pos_d.pop(key, None)
            else:
                pos_d[key] = {"qty": new_qty, "avg": avg_new, "mult": mult, "symbol": r.symbol,
                              "last_bar": market.get(r.symbol, {}).get(date)}
        # mark to market
        unreal = 0.0
        for ppos in pos_d.values():
            sym = ppos["symbol"]
            bar = market.get(sym, {}).get(date) or ppos.get("last_bar")
            if bar is None:
                continue
            ppos["last_bar"] = bar
            rate_m = _fx_from_export(fx_rows, sym, date, "mark")
            if rate_m is None:
                # compute from market (independent) - same-date close mark
                rate_m, _, _, _, _ = _market_fx_rate(market, sym, date, "mark")
            if rate_m is None:
                rate_m = _fx_from_export(fx_rows, sym, date, None)
            if rate_m is None:
                raise AssertionError(f"missing mark fx {sym} {date}")
            mark_px = bar["bid"] if ppos["qty"] > 0 else bar["ask"]
            unreal += ppos["qty"] * (mark_px - ppos["avg"]) * ppos["mult"] * rate_m
        eq = cash_d + unreal
        err = abs(eq - float(rday.equity_usd))
        if err > max_abs:
            max_abs = err
            max_day = date

    final_equity = cash2
    return {
        "cash_final": cash2,
        "realized_total": realized_total,
        "fee_total": fee_total,
        "final_equity": final_equity,
        "positions_open": len(positions),
        "max_abs_daily_equity_discrepancy": max_abs,
        "max_abs_daily_equity_discrepancy_day": max_day,
    }


def hand_check_named(fills_path, fx_path):
    fills = pd.read_csv(fills_path)
    fx = pd.read_csv(fx_path)
    fx_map = {(r.symbol, str(r.date)): float(r.rate) for r in fx.itertuples()}
    out = []
    for sym, sb in NAMED:
        f = fills[(fills["symbol"] == sym) & (fills["signal_bar"] == sb)].copy()
        # manual recompute
        net = 0.0
        for r in f.itertuples():
            rate = fx_map.get((r.symbol, str(r.date)), 1.0 if sym.endswith("USD") else None)
            net += float(r.realized_usd) - float(r.fee_usd)
            # independent: realized_quote * rate
            # can't fully rederive realized_quote without position state here, but check identity
            assert abs(float(r.realized_quote) * rate - float(r.realized_usd)) < 1e-6
        out.append({"symbol": sym, "signal_bar": sb, "net_usd": net, "n_fills": len(f)})
    return out


def verify_daily_marks(daily_path):
    d = load_daily(daily_path)
    errs = []
    for r in d.itertuples():
        eq = float(r.cash_usd) + float(r.unrealized_usd)
        if abs(eq - float(r.equity_usd)) > 1e-4:
            errs.append((r.date, eq, float(r.equity_usd)))
    return errs


def corruption_test():
    # corrupt a conversion rate in a temp copy and ensure reconstruction detects mismatch
    tmp = Path(tempfile.mkdtemp())
    try:
        for name in ["c_fills_usd.csv", "c_fx.csv", "c_daily.csv"]:
            shutil.copy(OUT / name, tmp / name)
        fx = pd.read_csv(tmp / "c_fx.csv")
        # corrupt a used rate (last matching row wins in fx_map)
        idx = fx[fx["symbol"] == "AUDJPY"].index[-1]
        fx.loc[idx, "rate"] = float(fx.loc[idx, "rate"]) * 1.25
        fx.to_csv(tmp / "c_fx.csv", index=False)
        detected = False
        try:
            reconstruct_from_fills(tmp / "c_fills_usd.csv", tmp / "c_fx.csv", tmp / "c_daily.csv")
        except AssertionError:
            detected = True
        if not detected:
            raise SystemExit("corruption test FAILED: bad FX rate not detected")

        # corrupt a fill realized_usd
        shutil.copy(OUT / "c_fx.csv", tmp / "c_fx.csv")
        fills = pd.read_csv(tmp / "c_fills_usd.csv")
        fills.loc[10, "realized_usd"] = float(fills.loc[10, "realized_usd"]) + 999.0
        fills.to_csv(tmp / "c_fills_usd.csv", index=False)
        detected2 = False
        try:
            reconstruct_from_fills(tmp / "c_fills_usd.csv", tmp / "c_fx.csv", tmp / "c_daily.csv")
        except AssertionError:
            detected2 = True
        if not detected2:
            raise SystemExit("corruption test FAILED: bad fill not detected")
        return True
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def main():
    results = {}
    for strat in ["A", "B", "C"]:
        r = reconstruct_from_fills(OUT / f"{strat.lower()}_fills_usd.csv", OUT / f"{strat.lower()}_fx.csv", OUT / f"{strat.lower()}_daily.csv")
        daily_errs = verify_daily_marks(OUT / f"{strat.lower()}_daily.csv")
        r["daily_cash_plus_unreal_mismatches"] = len(daily_errs)
        r["max_daily_identity_err"] = max([abs(x[1]-x[2]) for x in daily_errs], default=0.0)
        named = hand_check_named(OUT / f"{strat.lower()}_fills_usd.csv", OUT / f"{strat.lower()}_fx.csv")
        r["named"] = named
        results[strat] = r
        print(f"{strat}: final_equity={r['final_equity']:.6f} cash={r['cash_final']:.6f} realized={r['realized_total']:.6f} fees={r['fee_total']:.6f} open={r['positions_open']}")
        print(f"  max daily fill-vs-daily equity discrepancy: {r['max_abs_daily_equity_discrepancy']:.6e} on {r['max_abs_daily_equity_discrepancy_day']}")
        print(f"  daily cash+unreal==equity mismatches: {r['daily_cash_plus_unreal_mismatches']} max_err={r['max_daily_identity_err']:.6e}")
        for n in named:
            print(f"  named {n['symbol']} {n['signal_bar']}: net_usd={n['net_usd']:.6f} fills={n['n_fills']}")

    # cross checks: non-USD cross, metal, simultaneous entry, flip
    # non-USD cross: EURCHF appears? check
    fills_a = pd.read_csv(OUT / "a_fills_usd.csv")
    cross = fills_a[fills_a["symbol"]=="EURCHF"].head(1)
    metal = fills_a[fills_a["symbol"].isin(["XAGUSD","XAUUSD"])].head(1)
    print("cross example:", cross[["symbol","date","side","qty","price","fx_rate_quote_to_usd","realized_usd"]].to_dict("records")[:1])
    print("metal example:", metal[["symbol","date","side","qty","price","fx_rate_quote_to_usd","realized_usd"]].to_dict("records")[:1])
    # simultaneous entry
    day_counts = fills_a[fills_a["leg"]=="entry"].groupby("date").size()
    sim_day = day_counts[day_counts>1].index[0]
    sim = fills_a[(fills_a["date"]==sim_day)&(fills_a["leg"]=="entry")][["symbol","signal_bar","equity_snapshot_used","qty","price","fx_rate_quote_to_usd"]]
    print("simultaneous entry day", sim_day)
    print(sim.to_string(index=False))
    snaps = sim["equity_snapshot_used"].dropna().unique()
    print("unique equity snapshots on simultaneous day:", snaps)

    # flip example
    fills_c = pd.read_csv(OUT / "c_fills_usd.csv")
    flip = fills_c[(fills_c["symbol"]=="AUDCAD")&(fills_c["signal_bar"]==1207)][["symbol","signal_bar","leg","side","qty","price","fx_rate_quote_to_usd","realized_usd","sleeve_value_usd_after"]]
    print("flip example AUDCAD 1207:")
    print(flip.to_string(index=False))

    corruption_test()
    print("CORRUPTION TEST: PASS (bad FX rate and bad fill detected)")

    # save
    (OUT / "verification.json").write_text(json.dumps(results, indent=2, default=str))
    # text report
    lines = []
    for strat, r in results.items():
        lines.append(f"{strat}: final_equity={r['final_equity']:.6f} max_daily_fill_vs_daily_discrepancy={r['max_abs_daily_equity_discrepancy']:.6e} ({r['max_abs_daily_equity_discrepancy_day']}) daily_identity_mismatches={r['daily_cash_plus_unreal_mismatches']}")
    lines.append("corruption_test=PASS")
    (OUT / "verification.txt").write_text("\n".join(lines) + "\n")
    print("saved verification")


if __name__ == "__main__":
    main()
