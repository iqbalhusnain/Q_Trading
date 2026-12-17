
import pandas as pd

from scripts.portfolio_replay_2c import build_market, replay_strategy


def _market():
    dates = ["2020-01-01", "2020-01-02", "2020-01-03", "2020-01-06"]
    def mk(close, spread):
        return {"dates": pd.Series(dates), "close": pd.Series(close, dtype=float), "spread": pd.Series(spread, dtype=float),
                "open": pd.Series(close, dtype=float), "high": pd.Series(close, dtype=float), "low": pd.Series(close, dtype=float)}
    data = {
        "AAAUSD": mk([10, 10, 10, 10], [0.2, 0.2, 0.2, 0.2]),
        "BBBUSD": mk([20, 20, 20, 20], [0.4, 0.4, 0.4, 0.4]),
        "CCCUSD": mk([30, 30, 30, 30], [0.6, 0.6, 0.6, 0.6]),
    }
    return build_market(data)


def _parents(rows):
    return pd.DataFrame(rows)


def _fills(rows):
    return pd.DataFrame(rows)


def test_simultaneous_entries_use_common_snapshot_and_decision_time_gross_cap():
    market, calendar = _market()
    parents = _parents([
        {"symbol": "AAAUSD", "parent": 1, "signal_bar": 0},
        {"symbol": "BBBUSD", "parent": 2, "signal_bar": 1},
        {"symbol": "CCCUSD", "parent": 3, "signal_bar": 1},
    ])
    fills = _fills([
        {"symbol": "AAAUSD", "parent": 1, "leg": "entry", "fill_id": "F1", "order_id": "O1", "bar": 1, "date": "2020-01-02", "side": "buy", "qty": 1, "bid": 10, "ask": 10.2, "price": 10.2, "fees": 0.0, "multiplier": 1.0, "reason": "entry", "equity_after": 0},
        {"symbol": "BBBUSD", "parent": 2, "leg": "entry", "fill_id": "F2", "order_id": "O2", "bar": 2, "date": "2020-01-03", "side": "buy", "qty": 1, "bid": 20, "ask": 20.4, "price": 20.4, "fees": 0.0, "multiplier": 1.0, "reason": "entry", "equity_after": 0},
        {"symbol": "CCCUSD", "parent": 3, "leg": "entry", "fill_id": "F3", "order_id": "O3", "bar": 2, "date": "2020-01-03", "side": "buy", "qty": 1, "bid": 30, "ask": 30.6, "price": 30.6, "fees": 0.0, "multiplier": 1.0, "reason": "entry", "equity_after": 0},
    ])
    f0, _, _, _ = replay_strategy("A", fills, parents, market, calendar)
    day = f0[f0.date == "2020-01-03"].copy()
    assert len(day) == 2
    snaps = day["equity_snapshot_used"].dropna().unique()
    assert len(snaps) == 1
    assert day.iloc[0]["gross_for_cap_usd"] > 0

    market2, calendar2 = _market()
    market2["AAAUSD"]["2020-01-03"] = {**market2["AAAUSD"]["2020-01-03"], "close": 999.0, "bid": 999.0, "ask": 999.2}
    market2["BBBUSD"]["2020-01-03"] = {**market2["BBBUSD"]["2020-01-03"], "close": 999.0, "bid": 999.0, "ask": 999.4}
    market2["CCCUSD"]["2020-01-03"] = {**market2["CCCUSD"]["2020-01-03"], "close": 999.0, "bid": 999.0, "ask": 999.6}
    f1, _, _, _ = replay_strategy("A", fills, parents, market2, calendar2)
    cols = ["symbol", "qty", "price", "equity_snapshot_used", "realized_usd", "cash_after"]
    day1 = f1[f1.date == "2020-01-03"][cols].reset_index(drop=True)
    day0 = day[cols].reset_index(drop=True)
    pd.testing.assert_frame_equal(day1, day0, check_exact=False, rtol=0, atol=1e-9)


def test_binding_gross_limit_uses_decision_time_exposure_not_same_day_close():
    market, calendar = _market()
    parents = _parents([
        {"symbol": "AAAUSD", "parent": 1, "signal_bar": 0},
        {"symbol": "BBBUSD", "parent": 2, "signal_bar": 1},
        {"symbol": "CCCUSD", "parent": 3, "signal_bar": 1},
    ])
    fills = _fills([
        {"symbol": "AAAUSD", "parent": 1, "leg": "entry", "fill_id": "F1", "order_id": "O1", "bar": 1, "date": "2020-01-02", "side": "buy", "qty": 1, "bid": 10, "ask": 10.2, "price": 10.2, "fees": 0.0, "multiplier": 1.0, "reason": "entry", "equity_after": 0},
        {"symbol": "BBBUSD", "parent": 2, "leg": "entry", "fill_id": "F2", "order_id": "O2", "bar": 2, "date": "2020-01-03", "side": "buy", "qty": 1, "bid": 20, "ask": 20.4, "price": 20.4, "fees": 0.0, "multiplier": 1.0, "reason": "entry", "equity_after": 0},
        {"symbol": "CCCUSD", "parent": 3, "leg": "entry", "fill_id": "F3", "order_id": "O3", "bar": 2, "date": "2020-01-03", "side": "buy", "qty": 1, "bid": 30, "ask": 30.6, "price": 30.6, "fees": 0.0, "multiplier": 1.0, "reason": "entry", "equity_after": 0},
    ])
    f0, _, _, _ = replay_strategy("A", fills, parents, market, calendar)
    market2, calendar2 = _market()
    market2["AAAUSD"]["2020-01-03"] = {**market2["AAAUSD"]["2020-01-03"], "close": 10000.0, "bid": 10000.0, "ask": 10000.2}
    f1, _, _, _ = replay_strategy("A", fills, parents, market2, calendar2)
    cols = ["symbol", "qty", "price", "equity_snapshot_used", "realized_usd"]
    b0 = f0[f0.date == "2020-01-03"][cols].reset_index(drop=True)
    b1 = f1[f1.date == "2020-01-03"][cols].reset_index(drop=True)
    pd.testing.assert_frame_equal(b1, b0, check_exact=False, rtol=0, atol=1e-9)


def test_simultaneous_exit_and_entry_same_day():
    market, calendar = _market()
    parents = _parents([
        {"symbol": "AAAUSD", "parent": 1, "signal_bar": 0},
        {"symbol": "AAAUSD", "parent": 2, "signal_bar": 1},
    ])
    fills = _fills([
        {"symbol": "AAAUSD", "parent": 1, "leg": "entry", "fill_id": "F1", "order_id": "O1", "bar": 1, "date": "2020-01-02", "side": "buy", "qty": 1, "bid": 10, "ask": 10.2, "price": 10.2, "fees": 0.0, "multiplier": 1.0, "reason": "entry", "equity_after": 0},
        {"symbol": "AAAUSD", "parent": 1, "leg": "exit", "fill_id": "F2", "order_id": "O2", "bar": 2, "date": "2020-01-03", "side": "sell", "qty": 1, "bid": 10, "ask": 10.2, "price": 10.0, "fees": 0.0, "multiplier": 1.0, "reason": "scheduled", "equity_after": 0},
        {"symbol": "AAAUSD", "parent": 2, "leg": "entry", "fill_id": "F3", "order_id": "O3", "bar": 2, "date": "2020-01-03", "side": "buy", "qty": 1, "bid": 10, "ask": 10.2, "price": 10.2, "fees": 0.0, "multiplier": 1.0, "reason": "entry", "equity_after": 0},
    ])
    f0, _, _, _ = replay_strategy("A", fills, parents, market, calendar)
    market2, calendar2 = _market()
    market2["AAAUSD"]["2020-01-03"] = {**market2["AAAUSD"]["2020-01-03"], "close": 50.0, "bid": 50.0, "ask": 50.2}
    f1, _, _, _ = replay_strategy("A", fills, parents, market2, calendar2)
    cols = ["symbol", "parent", "leg", "qty", "price", "realized_usd", "equity_snapshot_used"]
    pd.testing.assert_frame_equal(f1[cols].reset_index(drop=True), f0[cols].reset_index(drop=True), check_exact=False, rtol=0, atol=1e-9)


def test_future_same_day_fx_perturbation_does_not_affect_opening_qty():
    dates = ["2020-01-01", "2020-01-02", "2020-01-03", "2020-01-06"]
    def mk(close, spread):
        return {"dates": pd.Series(dates), "close": pd.Series(close, dtype=float), "spread": pd.Series(spread, dtype=float),
                "open": pd.Series(close, dtype=float), "high": pd.Series(close, dtype=float), "low": pd.Series(close, dtype=float)}
    data = {
        "AUDCAD": mk([0.90, 0.90, 0.90, 0.90], [0.002, 0.002, 0.002, 0.002]),
        "USDCAD": mk([1.40, 1.40, 1.40, 1.40], [0.0002, 0.0002, 0.0002, 0.0002]),
        "AAAUSD": mk([10, 10, 10, 10], [0.2, 0.2, 0.2, 0.2]),
    }
    market, calendar = build_market(data)
    parents = _parents([
        {"symbol": "AAAUSD", "parent": 1, "signal_bar": 0},
        {"symbol": "AUDCAD", "parent": 2, "signal_bar": 1},
    ])
    fills = _fills([
        {"symbol": "AAAUSD", "parent": 1, "leg": "entry", "fill_id": "F1", "order_id": "O1", "bar": 1, "date": "2020-01-02", "side": "buy", "qty": 1, "bid": 10, "ask": 10.2, "price": 10.2, "fees": 0.0, "multiplier": 1.0, "reason": "entry", "equity_after": 0},
        {"symbol": "AUDCAD", "parent": 2, "leg": "entry", "fill_id": "F2", "order_id": "O2", "bar": 2, "date": "2020-01-03", "side": "buy", "qty": 1, "bid": 0.90, "ask": 0.902, "price": 0.902, "fees": 0.0, "multiplier": 1.0, "reason": "entry", "equity_after": 0},
    ])
    f0, _, _, _ = replay_strategy("A", fills, parents, market, calendar)
    data2 = {k: {kk: vv.copy() for kk, vv in v.items()} for k, v in data.items()}
    data2["USDCAD"]["close"] = pd.Series([1.40, 1.40, 2.00, 1.40], dtype=float)
    data2["USDCAD"]["open"] = data2["USDCAD"]["close"]
    data2["USDCAD"]["high"] = data2["USDCAD"]["close"]
    data2["USDCAD"]["low"] = data2["USDCAD"]["close"]
    market2, calendar2 = build_market(data2)
    f1, _, _, _ = replay_strategy("A", fills, parents, market2, calendar2)
    cols = ["symbol", "parent", "leg", "qty", "price", "realized_usd", "equity_snapshot_used", "fx_rate_quote_to_usd", "cash_after"]
    pd.testing.assert_frame_equal(f1[cols].reset_index(drop=True), f0[cols].reset_index(drop=True), check_exact=False, rtol=0, atol=1e-9)


def test_c_flip_future_same_day_perturbation_does_not_affect_quantities_or_realized():
    dates = ["2020-01-01", "2020-01-02", "2020-01-03", "2020-01-06", "2020-01-07"]
    def mk(close, spread):
        return {"dates": pd.Series(dates), "close": pd.Series(close, dtype=float), "spread": pd.Series(spread, dtype=float),
                "open": pd.Series(close, dtype=float), "high": pd.Series(close, dtype=float), "low": pd.Series(close, dtype=float)}
    data = {
        "AUDCAD": mk([0.90, 0.90, 0.91, 0.91, 0.91], [0.002, 0.002, 0.002, 0.002, 0.002]),
        "USDCAD": mk([1.40, 1.40, 1.40, 1.40, 1.40], [0.0002, 0.0002, 0.0002, 0.0002, 0.0002]),
    }
    market, calendar = build_market(data)
    parents = _parents([{"symbol": "AUDCAD", "parent": 1, "signal_bar": 0}])
    fills = _fills([
        {"symbol": "AUDCAD", "parent": 1, "leg": "entry", "fill_id": "F1", "order_id": "O1", "bar": 1, "date": "2020-01-02", "side": "buy", "qty": 1, "bid": 0.90, "ask": 0.902, "price": 0.902, "fees": 0.0, "multiplier": 1.0, "reason": "entry", "equity_after": 0},
        {"symbol": "AUDCAD", "parent": 1, "leg": "flip_close", "fill_id": "F2", "order_id": "O2", "bar": 2, "date": "2020-01-03", "side": "sell", "qty": 1, "bid": 0.91, "ask": 0.912, "price": 0.91, "fees": 0.0, "multiplier": 1.0, "reason": "flip_close", "equity_after": 0},
        {"symbol": "AUDCAD", "parent": 1, "leg": "flip_open", "fill_id": "F3", "order_id": "O3", "bar": 2, "date": "2020-01-03", "side": "sell", "qty": 1, "bid": 0.91, "ask": 0.912, "price": 0.91, "fees": 0.0, "multiplier": 1.0, "reason": "flip_open", "equity_after": 0},
        {"symbol": "AUDCAD", "parent": 1, "leg": "exit", "fill_id": "F4", "order_id": "O4", "bar": 4, "date": "2020-01-07", "side": "buy", "qty": 1, "bid": 0.91, "ask": 0.912, "price": 0.912, "fees": 0.0, "multiplier": 1.0, "reason": "scheduled", "equity_after": 0},
    ])
    f0, _, _, _ = replay_strategy("C", fills, parents, market, calendar)
    data2 = {k: {kk: vv.copy() for kk, vv in v.items()} for k, v in data.items()}
    data2["USDCAD"]["close"] = pd.Series([1.40, 1.40, 1.80, 1.40, 1.40], dtype=float)
    data2["USDCAD"]["open"] = data2["USDCAD"]["close"]
    data2["USDCAD"]["high"] = data2["USDCAD"]["close"]
    data2["USDCAD"]["low"] = data2["USDCAD"]["close"]
    data2["AUDCAD"]["close"] = pd.Series([0.90, 0.90, 1.50, 0.91, 0.91], dtype=float)
    data2["AUDCAD"]["open"] = data2["AUDCAD"]["close"]
    data2["AUDCAD"]["high"] = data2["AUDCAD"]["close"]
    data2["AUDCAD"]["low"] = data2["AUDCAD"]["close"]
    data2["AUDCAD"]["spread"] = pd.Series([0.002, 0.002, 0.002, 0.002, 0.002], dtype=float)
    market2, calendar2 = build_market(data2)
    f1, _, _, _ = replay_strategy("C", fills, parents, market2, calendar2)
    cols = ["symbol", "parent", "leg", "qty", "price", "realized_usd", "cash_after", "equity_snapshot_used"]
    pd.testing.assert_frame_equal(f1[cols].reset_index(drop=True), f0[cols].reset_index(drop=True), check_exact=False, rtol=0, atol=1e-9)


def test_binding_gross_limit_uses_decision_time_not_same_day_mark():
    # Same-day close is perturbed upward massively; decision-time gross/cap must be unchanged.
    dates = ["2020-01-01", "2020-01-02", "2020-01-03", "2020-01-06"]
    def mk(close, spread):
        return {"dates": pd.Series(dates), "close": pd.Series(close, dtype=float), "spread": pd.Series(spread, dtype=float),
                "open": pd.Series(close, dtype=float), "high": pd.Series(close, dtype=float), "low": pd.Series(close, dtype=float)}
    data = {
        "AAAUSD": mk([100, 100, 100, 100], [0.0, 0.0, 0.0, 0.0]),
        "BBBUSD": mk([10, 10, 10, 10], [0.0, 0.0, 0.0, 0.0]),
        "CCCUSD": mk([10, 10, 10, 10], [0.0, 0.0, 0.0, 0.0]),
    }
    market, calendar = build_market(data)
    parents = _parents([
        {"symbol": "AAAUSD", "parent": 1, "signal_bar": 0},
        {"symbol": "BBBUSD", "parent": 2, "signal_bar": 1},
        {"symbol": "CCCUSD", "parent": 3, "signal_bar": 1},
    ])
    fills = _fills([
        {"symbol": "AAAUSD", "parent": 1, "leg": "entry", "fill_id": "F1", "order_id": "O1", "bar": 1, "date": "2020-01-02", "side": "buy", "qty": 980, "bid": 100, "ask": 100, "price": 100, "fees": 0.0, "multiplier": 1.0, "reason": "entry", "equity_after": 0},
        {"symbol": "BBBUSD", "parent": 2, "leg": "entry", "fill_id": "F2", "order_id": "O2", "bar": 2, "date": "2020-01-03", "side": "buy", "qty": 1, "bid": 10, "ask": 10, "price": 10, "fees": 0.0, "multiplier": 1.0, "reason": "entry", "equity_after": 0},
        {"symbol": "CCCUSD", "parent": 3, "leg": "entry", "fill_id": "F3", "order_id": "O3", "bar": 2, "date": "2020-01-03", "side": "buy", "qty": 1, "bid": 10, "ask": 10, "price": 10, "fees": 0.0, "multiplier": 1.0, "reason": "entry", "equity_after": 0},
    ])
    f0, _, _, sk0 = replay_strategy("A", fills, parents, market, calendar)

    data2 = {k: {kk: vv.copy() for kk, vv in v.items()} for k, v in data.items()}
    # Huge same-day close would inflate mark gross massively, but decision gross uses prev close=100.
    data2["AAAUSD"]["close"] = pd.Series([100, 100, 1000, 100], dtype=float)
    data2["AAAUSD"]["open"] = data2["AAAUSD"]["close"]
    data2["AAAUSD"]["high"] = data2["AAAUSD"]["close"]
    data2["AAAUSD"]["low"] = data2["AAAUSD"]["close"]
    market2, calendar2 = build_market(data2)
    f1, _, _, sk1 = replay_strategy("A", fills, parents, market2, calendar2)

    cols = ["symbol", "qty", "price", "equity_snapshot_used", "realized_usd", "gross_for_cap_usd"]
    day0 = f0[f0.date == "2020-01-03"][cols].reset_index(drop=True)
    day1 = f1[f1.date == "2020-01-03"][cols].reset_index(drop=True)
    pd.testing.assert_frame_equal(day1, day0, check_exact=False, rtol=0, atol=1e-9)
    assert len(sk0) == len(sk1)


