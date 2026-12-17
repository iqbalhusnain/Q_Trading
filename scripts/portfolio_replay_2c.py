"""2C portfolio replay: resize verified A/B/C fills into USD accounts.

Reads verified fill/parent ledgers and local D1 data. No MT5, no production
accounting imports. Produces fills, daily marks/equity, FX observations and a
summary for each strategy under results/portfolio_2c/.
"""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
V2 = ROOT / "results" / "strategy_execution_v2"
OUT = ROOT / "results" / "portfolio_2c"
START_EQUITY = 100_000.0
N_INSTRUMENTS = 28
SLEEVE_FRAC = 1.0 / N_INSTRUMENTS
GROSS_LIMIT = 1.0
NAMED = [("XAGUSD", 3680), ("XAGUSD", 3651), ("AUDJPY", 4453)]


def load_data():
    import sys
    sys.path.insert(0, str(ROOT / "scripts"))
    from mr_alpha import load_all
    return load_all()


def build_market(data):
    market = {}
    calendar = set()
    for sym, d in data.items():
        m = {}
        dates = pd.to_datetime(d["dates"]).dt.strftime("%Y-%m-%d").tolist()
        c = d["close"].astype(float)
        sp = d["spread"].astype(float)
        for i, dt in enumerate(dates):
            bid = float(c[i])
            ask = float(c[i] + sp[i])
            m[dt] = {"bid": bid, "ask": ask, "spread": float(sp[i]), "close": bid}
            calendar.add(dt)
        m["_dates"] = dates
        market[sym] = m
    return market, sorted(calendar)


def _prev_available_date(market_sym, date):
    # strictly previous available bar date (decision-time / causal)
    dates = market_sym.get("_dates")
    if dates is None:
        return None
    # bisect
    import bisect
    j = bisect.bisect_left(dates, date) - 1
    if j >= 0:
        return dates[j]
    return None


def fx_rate(symbol, date, market, fx_obs, carried, mode="decision"):
    """mode='decision': use previous available close (causal; no same-session close).
    mode='mark': use same-date close for end-of-day valuation.
    """
    quote = symbol[3:]
    if quote == "USD":
        obs = {"date": date, "symbol": symbol, "quote": quote, "rate": 1.0,
               "source_symbol": "USD", "source_date": date, "source_close": 1.0,
               "direction": "identity", "carried": False, "mode": mode}
        fx_obs.append(obs)
        return 1.0, obs
    if quote in ("CAD", "CHF", "JPY"):
        candidates = [(f"USD{quote}", "inverse")]
    else:
        candidates = [(f"{quote}USD", "direct")]
    for src, direction in candidates:
        m = market.get(src)
        if m is None:
            continue
        if mode == "mark":
            bar = m.get(date)
            if bar is not None and bar["close"] > 0:
                px = bar["close"]
                rate = (1.0 / px) if direction == "inverse" else px
                obs = {"date": date, "symbol": symbol, "quote": quote, "rate": rate,
                       "source_symbol": src, "source_date": date, "source_close": px,
                       "direction": direction, "carried": False, "mode": mode}
                fx_obs.append(obs)
                return rate, obs
        # decision mode: strictly previous available close
        prev_dt = _prev_available_date(m, date)
        if prev_dt is not None:
            bar = m.get(prev_dt)
            if bar is not None and bar["close"] > 0:
                px = bar["close"]
                rate = (1.0 / px) if direction == "inverse" else px
                obs = {"date": date, "symbol": symbol, "quote": quote, "rate": rate,
                       "source_symbol": src, "source_date": prev_dt, "source_close": px,
                       "direction": direction, "carried": False, "mode": mode}
                fx_obs.append(obs)
                carried[(symbol, quote, mode)] = obs
                return rate, obs
    key = (symbol, quote, mode)
    if key in carried:
        prev = carried[key]
        obs = {**prev, "date": date, "carried": True}
        fx_obs.append(obs)
        return prev["rate"], obs
    # fallback: last available <= date-1 (decision) or <=date (mark)
    for src, direction in candidates:
        m = market.get(src, {})
        dates = m.get("_dates", [])
        if mode == "mark":
            avail = [d for d in dates if d <= date]
        else:
            avail = [d for d in dates if d < date]
        if avail:
            d2 = avail[-1]
            px = m[d2]["close"]
            rate = (1.0 / px) if direction == "inverse" else px
            obs = {"date": date, "symbol": symbol, "quote": quote, "rate": rate,
                   "source_symbol": src, "source_date": d2, "source_close": px,
                   "direction": direction, "carried": True, "mode": mode}
            fx_obs.append(obs)
            carried[key] = obs
            return rate, obs
    raise ValueError(f"No FX conversion for {symbol} on {date} mode={mode}")


def build_events(strategy, fills_df, parents_df):
    parents = parents_df.set_index(["symbol", "parent"])
    events = []
    for r in fills_df.itertuples():
        p = parents.loc[(r.symbol, r.parent)]
        events.append({
            "strategy": strategy, "symbol": r.symbol, "parent": int(r.parent),
            "signal_bar": int(p["signal_bar"]), "leg": r.leg,
            "fill_id": str(r.fill_id), "order_id": str(r.order_id),
            "bar": int(r.bar), "date": str(r.date), "side": r.side,
            "ledger_qty": float(r.qty), "bid": float(r.bid), "ask": float(r.ask),
            "price": float(r.price), "fees_quote": float(r.fees),
            "multiplier": float(r.multiplier), "reason": r.reason,
            "ledger_equity_after": float(r.equity_after),
        })

    def sort_key(e):
        leg_rank = {"exit": 0, "flip_close": 0, "entry": 1, "flip_open": 1}.get(e["leg"], 2)
        fid = int(e["fill_id"].lstrip("F")) if e["fill_id"].startswith("F") else 999999
        return (e["date"], leg_rank, e["symbol"], e["signal_bar"], fid)
    events.sort(key=sort_key)
    return events


def replay_strategy(strategy, fills_df, parents_df, market, calendar):
    events = build_events(strategy, fills_df, parents_df)
    fx_obs = []
    carried = {}
    cash = START_EQUITY
    positions = {}  # (symbol,parent) -> pos
    sleeves = {}    # (symbol,parent) -> sleeve accounting
    fill_rows = []
    skipped = []

    by_date = {}
    for e in events:
        by_date.setdefault(e["date"], []).append(e)

    def mtm(date, fx_mode="mark", update_last=True):
        unreal = 0.0
        gross = 0.0
        net = 0.0
        for pos in positions.values():
            sym = pos["symbol"]
            mkt = market.get(sym, {})
            if fx_mode == "decision":
                # causal valuation: use previous available bar, not same-session close
                prev_dt = _prev_available_date(mkt, date)
                bar = mkt.get(prev_dt) if prev_dt else pos.get("last_bar")
            else:
                bar = mkt.get(date)
                if bar is None:
                    bar = pos.get("last_bar")
                elif update_last:
                    pos["last_bar"] = bar
            rate, _ = fx_rate(sym, date, market, fx_obs, carried, mode=fx_mode)
            if bar is None:
                bar = pos.get("last_bar")
                if bar is None:
                    continue
            mark_px = bar["bid"] if pos["qty"] > 0 else bar["ask"]
            u = pos["qty"] * (mark_px - pos["avg_price"]) * pos["multiplier"] * rate
            g = abs(pos["qty"]) * mark_px * pos["multiplier"] * rate
            unreal += u
            gross += g
            net += pos["qty"] * mark_px * pos["multiplier"] * rate
        return unreal, gross, net

    daily_rows = []
    for date in calendar:
        day_events = by_date.get(date, [])
        exits = [e for e in day_events if e["leg"] in ("exit", "flip_close")]
        entries = [e for e in day_events if e["leg"] in ("entry", "flip_open")]

        for e in exits:
            row = _process_fill(e, date, None, strategy, cash, positions, sleeves,
                                market, fx_obs, carried, fill_rows, skipped, mode="exit")
            if row is not None:
                cash = row["cash_after"]

        if entries:
            # CAUSAL: sizing/equity snapshot uses prior available FX/marks (no same-session close)
            unreal, gross, _ = mtm(date, fx_mode="decision", update_last=False)
            eq_snapshot = cash + unreal
            gross_before = gross  # decision-time gross (mtm used fx_mode=decision and prev bars)
            for e in entries:
                row = _process_fill(e, date, eq_snapshot, strategy, cash, positions, sleeves,
                                    market, fx_obs, carried, fill_rows, skipped, mode="entry",
                                    gross_before=gross_before)
                if row is not None:
                    cash = row["cash_after"]
                    # use decision-time gross for subsequent cap checks (no same-session close/FX)
                    gross_before = row.get("gross_for_cap_usd", row["gross_exposure_usd"])

        unreal, gross, net = mtm(date, fx_mode="mark", update_last=True)
        daily_rows.append({
            "strategy": strategy, "date": date, "cash_usd": cash,
            "unrealized_usd": unreal, "equity_usd": cash + unreal,
            "gross_exposure_usd": gross, "net_exposure_usd": net,
            "n_positions": len(positions),
        })

    return pd.DataFrame(fill_rows), pd.DataFrame(daily_rows), pd.DataFrame(fx_obs), pd.DataFrame(skipped)


def _process_fill(e, date, equity_snapshot, strategy, cash, positions, sleeves,
                  market, fx_obs, carried, fill_rows, skipped, mode, gross_before=None):
    key = (e["symbol"], e["parent"])
    # Causal: all fills execute at decision time (open/bar) so use previous available FX close.
    # Mark-to-market valuation uses same-date close separately.
    fx_mode = "decision"
    rate, fx = fx_rate(e["symbol"], date, market, fx_obs, carried, mode=fx_mode)
    px = float(e["price"])
    mult = float(e["multiplier"])
    fee_q = float(e["fees_quote"])
    side = e["side"]

    pos = positions.get(key)
    prev_qty = pos["qty"] if pos else 0.0
    avg = pos["avg_price"] if pos else 0.0
    sleeve = sleeves.setdefault(key, {"initial_usd": 0.0, "realized_usd": 0.0, "fees_usd": 0.0})

    if mode == "exit":
        if pos is None:
            skipped.append({**e, "skip_reason": "no_position", "date": date})
            return None
        qty_signed = -pos["qty"]
    else:
        denom = px * mult * rate
        if denom <= 0:
            skipped.append({**e, "skip_reason": "bad_denom", "date": date, "rate": rate})
            return None
        if e["leg"] == "entry":
            sleeve_usd_target = equity_snapshot * SLEEVE_FRAC
            max_notional = max(0.0, GROSS_LIMIT * equity_snapshot - (gross_before if gross_before is not None else 0.0))
            allowed_usd = min(sleeve_usd_target, max_notional)
            sleeve["initial_usd"] = allowed_usd
        else:
            post_close_sleeve_usd = sleeve["initial_usd"] + sleeve["realized_usd"] - sleeve["fees_usd"]
            max_notional = max(0.0, GROSS_LIMIT * equity_snapshot - (gross_before if gross_before is not None else 0.0))
            allowed_usd = min(post_close_sleeve_usd, max_notional)
        if allowed_usd <= 0:
            skipped.append({**e, "skip_reason": "gross_limit_or_no_sleeve", "date": date,
                            "equity_snapshot": equity_snapshot, "allowed_usd": allowed_usd})
            return None
        qty_abs = allowed_usd / denom
        qty_signed = qty_abs if side == "buy" else -qty_abs

    new_qty = prev_qty + qty_signed
    realized_quote = 0.0
    if prev_qty != 0 and ((prev_qty > 0) != (new_qty > 0) or abs(new_qty) < abs(prev_qty)):
        closing = min(abs(prev_qty), abs(qty_signed))
        realized_quote = (closing * (px - avg) if prev_qty > 0 else closing * (avg - px)) * mult
    if abs(new_qty) < 1e-12:
        avg_new = 0.0
    elif prev_qty == 0 or (prev_qty > 0) != (new_qty > 0):
        avg_new = px
    elif abs(new_qty) > abs(prev_qty):
        avg_new = (avg * abs(prev_qty) + px * abs(qty_signed)) / abs(new_qty)
    else:
        avg_new = avg

    fee_usd = fee_q * rate
    realized_usd = realized_quote * rate
    cash = cash + realized_usd - fee_usd
    sleeve["realized_usd"] += realized_usd
    sleeve["fees_usd"] += fee_usd

    if abs(new_qty) < 1e-12:
        positions.pop(key, None)
        pos_after_qty = 0.0
        avg_new = 0.0
    else:
        positions[key] = {"symbol": e["symbol"], "parent": e["parent"], "qty": new_qty,
                          "avg_price": avg_new, "multiplier": mult,
                          "side": "long" if new_qty > 0 else "short",
                          "last_bar": market.get(e["symbol"], {}).get(date)}
        pos_after_qty = new_qty

    # Valuation for cap/entry sequencing must not use same-session close/FX.
    # For entry/fill processing we compute decision-time gross (prev available bar/FX).
    # End-of-day mark valuation is computed separately by replay loop.
    val_mode = "decision" if mode == "entry" else "mark"
    unreal = 0.0
    gross = 0.0
    gross_decision = 0.0
    for p in positions.values():
        sym = p["symbol"]
        mkt = market.get(sym, {})
        bar_mark = mkt.get(date) or p.get("last_bar")
        # decision valuation uses previous available bar
        prev_dt = _prev_available_date(mkt, date)
        bar_dec = mkt.get(prev_dt) if prev_dt else p.get("last_bar")
        if bar_mark is None and bar_dec is None:
            continue
        rate_mark, _ = fx_rate(sym, date, market, fx_obs, carried, mode="mark")
        rate_dec, _ = fx_rate(sym, date, market, fx_obs, carried, mode="decision")
        if bar_mark is not None:
            mark_px = bar_mark["bid"] if p["qty"] > 0 else bar_mark["ask"]
            unreal += p["qty"] * (mark_px - p["avg_price"]) * p["multiplier"] * rate_mark
            gross += abs(p["qty"]) * mark_px * p["multiplier"] * rate_mark
        if bar_dec is not None:
            dec_px = bar_dec["bid"] if p["qty"] > 0 else bar_dec["ask"]
            gross_decision += abs(p["qty"]) * dec_px * p["multiplier"] * rate_dec
        elif bar_mark is not None:
            dec_px = bar_mark["bid"] if p["qty"] > 0 else bar_mark["ask"]
            gross_decision += abs(p["qty"]) * dec_px * p["multiplier"] * rate_dec
    equity_after = cash + unreal
    sleeve_value_usd_after = sleeve["initial_usd"] + sleeve["realized_usd"] - sleeve["fees_usd"]
    gross_for_cap = gross_decision if mode == "entry" else gross

    row = {
        "strategy": strategy, "date": date, "bar": e["bar"], "symbol": e["symbol"],
        "parent": e["parent"], "signal_bar": e["signal_bar"], "leg": e["leg"],
        "fill_id": e["fill_id"], "order_id": e["order_id"], "side": side,
        "qty": qty_signed, "price": px, "bid": e["bid"], "ask": e["ask"],
        "multiplier": mult, "fee_quote": fee_q, "fee_usd": fee_usd,
        "fx_rate_quote_to_usd": rate, "fx_source": fx["source_symbol"],
        "fx_source_date": fx["source_date"], "fx_source_close": fx["source_close"],
        "fx_direction": fx["direction"], "fx_carried": fx["carried"], "fx_mode": fx.get("mode"),
        "realized_quote": realized_quote, "realized_usd": realized_usd,
        "cash_after": cash, "unrealized_after": unreal, "equity_after": equity_after,
        "gross_exposure_usd": gross, "gross_exposure_decision_usd": gross_decision, "gross_for_cap_usd": gross_for_cap, "position_qty_after": pos_after_qty, "reason": e["reason"],
        "ledger_qty": e["ledger_qty"], "ledger_equity_after": e["ledger_equity_after"],
        "equity_snapshot_used": equity_snapshot,
        "sleeve_value_usd_after": sleeve_value_usd_after,
    }
    fill_rows.append(row)
    return row


def compute_metrics(daily, fills, skipped, strategy):
    d = daily.copy()
    d["date"] = pd.to_datetime(d["date"])
    d = d.sort_values("date").reset_index(drop=True)
    eq = d["equity_usd"].astype(float)
    ret = eq.pct_change().fillna(0.0)
    n_days = len(ret) - 1
    ending = float(eq.iloc[-1])
    net = ending - START_EQUITY
    cagr = (ending / START_EQUITY) ** (252.0 / n_days) - 1.0 if n_days > 0 and ending > 0 else np.nan
    vol = float(ret.iloc[1:].std() * np.sqrt(252)) if n_days > 1 else np.nan
    peak = eq.cummax()
    dd = eq - peak
    dd_pct = dd / peak.replace(0, np.nan)
    max_dd_usd = float(dd.min())
    max_dd_pct = float(dd_pct.min())
    r = ret.iloc[1:]
    if len(r) > 0:
        var95 = float(np.quantile(r, 0.05))
        es95 = float(r[r <= var95].mean()) if (r <= var95).any() else float(r.min())
    else:
        var95 = es95 = np.nan
    d["dollar_ret"] = d["equity_usd"].diff()
    dr = d["dollar_ret"].iloc[1:]
    if len(dr) > 0:
        dvar = float(np.quantile(dr, 0.05))
        es95_usd = float(dr[dr <= dvar].mean()) if (dr <= dvar).any() else float(dr.min())
    else:
        es95_usd = np.nan
    d["month"] = d["date"].dt.to_period("M")
    month_end = d.groupby("month")["equity_usd"].last()
    month_ret = month_end.pct_change().dropna()
    worst_month = float(month_ret.min()) if len(month_ret) else np.nan
    worst_month_name = str(month_ret.idxmin()) if len(month_ret) else None
    avg_gross = float(d["gross_exposure_usd"].mean())
    pct_invested = float((d["gross_exposure_usd"] > 0).mean() * 100.0)
    turnover = float(fills["gross_notional_usd"].sum() / d["equity_usd"].mean()) if len(fills) else 0.0
    total_fees = float(fills["fee_usd"].sum()) if len(fills) else 0.0
    return {
        "strategy": strategy, "start_equity_usd": START_EQUITY, "ending_equity_usd": ending,
        "net_profit_usd": net, "cagr": cagr, "annualized_vol": vol,
        "max_drawdown_usd": max_dd_usd, "max_drawdown_pct": max_dd_pct,
        "daily_es95_pct": es95, "daily_es95_usd": es95_usd,
        "worst_month_pct": worst_month, "worst_month": worst_month_name,
        "avg_gross_exposure_usd": avg_gross, "pct_days_invested": pct_invested,
        "turnover": turnover, "execution_costs_usd": total_fees,
        "n_fills": len(fills), "n_skipped": len(skipped), "calendar_days": len(d), "return_days": n_days,
    }


def annual_table(daily):
    d = daily.copy()
    d["date"] = pd.to_datetime(d["date"])
    d["year"] = d["date"].dt.year
    rows = []
    for year, g in d.groupby("year"):
        g = g.sort_values("date")
        rows.append({"year": int(year), "end_equity_usd": float(g["equity_usd"].iloc[-1])})
    out = pd.DataFrame(rows)
    if len(out):
        out["return_pct"] = out["end_equity_usd"].pct_change() * 100
        out.loc[out.index[0], "return_pct"] = (out.loc[out.index[0], "end_equity_usd"] / START_EQUITY - 1) * 100
    return out


def named_contributions(fills, strategy):
    rows = []
    for sym, sb in NAMED:
        f = fills[(fills["symbol"] == sym) & (fills["signal_bar"] == sb)].copy()
        if len(f) == 0:
            rows.append({"strategy": strategy, "symbol": sym, "signal_bar": sb, "realized_usd": 0.0, "fees_usd": 0.0, "net_usd": 0.0, "n_fills": 0})
            continue
        realized = float(f["realized_usd"].sum())
        fees = float(f["fee_usd"].sum())
        rows.append({"strategy": strategy, "symbol": sym, "signal_bar": sb, "realized_usd": realized, "fees_usd": fees, "net_usd": realized - fees, "n_fills": len(f)})
    return pd.DataFrame(rows)


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    data = load_data()
    market, calendar = build_market(data)
    (OUT / "calendar.json").write_text(json.dumps({"start": calendar[0], "end": calendar[-1], "n_days": len(calendar)}, indent=2))

    summaries = []
    annuals = []
    named_all = []
    all_fills = {}
    for strat in ["A", "B", "C"]:
        fills_df = pd.read_csv(V2 / f"{strat.lower()}_fills.csv")
        parents_df = pd.read_csv(V2 / f"{strat.lower()}_parents.csv")
        fills, daily, fx, skipped = replay_strategy(strat, fills_df, parents_df, market, calendar)
        if len(fills):
            fills["gross_notional_usd"] = (fills["qty"].abs() * fills["price"] * fills["multiplier"] * fills["fx_rate_quote_to_usd"])
        else:
            fills["gross_notional_usd"] = pd.Series(dtype=float)
        fills.to_csv(OUT / f"{strat.lower()}_fills_usd.csv", index=False)
        daily.to_csv(OUT / f"{strat.lower()}_daily.csv", index=False)
        fx.to_csv(OUT / f"{strat.lower()}_fx.csv", index=False)
        skipped.to_csv(OUT / f"{strat.lower()}_skipped.csv", index=False)
        all_fills[strat] = fills

        summ = compute_metrics(daily, fills, skipped, strat)
        summaries.append(summ)
        ann = annual_table(daily)
        ann["strategy"] = strat
        annuals.append(ann)
        named = named_contributions(fills, strat)
        named_all.append(named)
        print(f'{strat}: end={summ["ending_equity_usd"]:.2f} net={summ["net_profit_usd"]:.2f} cagr={summ["cagr"]*100:.4f}% dd={summ["max_drawdown_pct"]*100:.2f}% es95={summ["daily_es95_pct"]*100:.4f}% fills={summ["n_fills"]} skipped={summ["n_skipped"]}')

    summary_df = pd.DataFrame(summaries)
    summary_df.to_csv(OUT / "summary.csv", index=False)
    pd.concat(annuals, ignore_index=True).to_csv(OUT / "annual_returns.csv", index=False)
    named_df = pd.concat(named_all, ignore_index=True)
    named_df.to_csv(OUT / "named_contributions.csv", index=False)

    piv = named_df.pivot_table(index=["symbol", "signal_bar"], columns="strategy", values="net_usd", aggfunc="first").reset_index()
    for col in ["A", "B", "C"]:
        if col not in piv:
            piv[col] = 0.0
    piv["C_minus_A"] = piv["C"] - piv["A"]
    piv["C_minus_B"] = piv["C"] - piv["B"]
    piv["B_minus_A"] = piv["B"] - piv["A"]
    piv.to_csv(OUT / "named_contribution_diffs.csv", index=False)

    totals = {s: float(all_fills[s]["realized_usd"].sum() - all_fills[s]["fee_usd"].sum()) for s in ["A", "B", "C"]}
    named_totals = {s: float(named_df[named_df.strategy == s]["net_usd"].sum()) for s in ["A", "B", "C"]}
    residual = []
    for s in ["A", "B", "C"]:
        residual.append({"strategy": s, "total_net_usd": totals[s], "named_3_net_usd": named_totals[s], "residual_net_usd": totals[s] - named_totals[s]})
    for a, b in [("C", "A"), ("C", "B"), ("B", "A")]:
        residual.append({"strategy": f"{a}-{b}", "total_net_usd": totals[a]-totals[b], "named_3_net_usd": named_totals[a]-named_totals[b], "residual_net_usd": (totals[a]-totals[b])-(named_totals[a]-named_totals[b])})
    pd.DataFrame(residual).to_csv(OUT / "named_residuals.csv", index=False)

    try:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
        fig, ax = plt.subplots(figsize=(10, 5))
        for strat in ["A", "B", "C"]:
            d = pd.read_csv(OUT / f"{strat.lower()}_daily.csv", parse_dates=["date"])
            ax.plot(d["date"], d["equity_usd"], label=strat, linewidth=1)
        ax.axhline(START_EQUITY, color="gray", linewidth=0.7, linestyle="--")
        ax.set_title("2C USD Portfolio Equity (frozen config)")
        ax.set_ylabel("Equity USD")
        ax.legend()
        fig.tight_layout()
        fig.savefig(OUT / "equity_curve.png", dpi=150)
        plt.close(fig)
    except Exception as e:
        (OUT / "equity_curve_error.txt").write_text(str(e))

    print("saved to", OUT)


if __name__ == "__main__":
    main()
