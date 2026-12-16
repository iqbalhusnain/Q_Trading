"""Assignment 2B: strategies A/B/C through the execution engine (Framework 1)
and over the full chronological signal history (Framework 2).

Framework 1 replays the 439 accepted V1 opportunities through
qtrading.execution.ExecutionEngine with unit starting capital and reconciles
all 1,317 A/B/C returns against results/entry_sequence_v1/matched_opportunities.csv.

Framework 2 runs each strategy independently over every eligible crossing of
each instrument's complete history. B becomes eligible again after its early
exit; C stays occupied through its momentum leg until the original scheduled
exit. Per-trade returns use the same all-in convention as the matched study.

Usage:
    python scripts/strategy_execution.py
"""
import math
import sys
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "src"))

from mr_alpha import causal_percentile, load_all
from qtrading.execution.engine import ExecutionEngine, Order
from regime_alpha import tercile

OUT = ROOT / "results" / "strategy_execution_v1"
MATCHED = ROOT / "results" / "entry_sequence_v1" / "matched_opportunities.csv"
EVENTS = ROOT / "results" / "entry_sequence_v1" / "events_corrected.csv"
HOLD = 20
TOL = 1e-8  # percentage points


def leg(o, sp, start, end, direction):
    if direction > 0:
        return o[end] / (o[start] + sp[start]) - 1
    return (o[start] - (o[end] + sp[end])) / o[start]


def f1_replay(data, matched, sign):
    """Replay every opportunity through the production engine, unit capital."""
    rows = []
    for row in matched.itertuples():
        d = data[row.symbol]
        o, sp = d["open"], d["spread"]
        b = int(row.bar)
        rb = row.repeat_bar
        s = sign[(row.symbol, b)]
        rev, mom = -s, s
        out = {}
        for name in ("A", "B", "C"):
            eng = ExecutionEngine(initial_capital=1.0, max_leverage=1e9)
            entry = b + 1
            px = o[entry] + sp[entry] if rev > 0 else o[entry]
            qty = 1.0 / px
            eng.submit(Order("o1", "XX", "buy" if rev > 0 else "sell", qty, submitted_at=0))
            eng.execute(1, o[entry], o[entry] + sp[entry])
            if name in ("B", "C") and pd.notna(rb):
                flip = int(rb) + 1
                eng.submit(Order("o2", "XX", "sell" if rev > 0 else "buy", qty, submitted_at=1))
                eng.execute(2, o[flip], o[flip] + sp[flip])
                if name == "C":
                    px2 = o[flip] + sp[flip] if mom > 0 else o[flip]
                    q2 = eng.state().equity / px2
                    eng.submit(Order("o3", "XX", "buy" if mom > 0 else "sell", q2, submitted_at=2))
                    eng.execute(3, o[flip], o[flip] + sp[flip])
            exit_bar = b + 21
            if eng.pos.quantity != 0:
                eng.submit(Order("o4", "XX", "sell" if eng.pos.quantity > 0 else "buy",
                                 abs(eng.pos.quantity), submitted_at=4))
                eng.execute(5, o[exit_bar], o[exit_bar] + sp[exit_bar])
            out[name] = (eng.state().equity - 1.0) * 100
        rows.append({"symbol": row.symbol, "bar": b, "repeat_bar": rb,
                     "A_engine": out["A"], "B_engine": out["B"], "C_engine": out["C"],
                     "A_saved": row.A_hold_pct, "B_saved": row.B_early_exit_pct,
                     "C_saved": row.C_flip_pct})
    return pd.DataFrame(rows)


def f2_history(data):
    """Chronological per-strategy execution: no future scans, C stays in momentum.

    Decisions at a completed close, execution at the next open, liquidation by
    instrument-bar count (b+21). B is eligible for a fresh signal right after its
    early exit (the repeat signal itself is consumed). C keeps its momentum state
    until the original scheduled exit.
    """
    parents, candidates = [], []
    for symbol, d in data.items():
        z, o, sp, dates = d["z"], d["open"], d["spread"], d["dates"]
        er_t, vol_t = tercile(causal_percentile(d["er"])), tercile(causal_percentile(d["vol"]))
        n = len(z)
        cross = {}
        for i in range(1, n):
            if np.isfinite(z[i - 1]) and np.isfinite(z[i]):
                if z[i - 1] > -2 >= z[i]:
                    cross[i] = -1
                elif z[i - 1] < 2 <= z[i]:
                    cross[i] = 1
        for strat in "ABC":
            state, entry, sched, rep, psign, flip = 0, None, None, None, 0, None
            consumed = set()
            pid = 0
            for i in range(1, n):
                if state and i == sched:  # scheduled liquidation executes first
                    if state == 1:
                        ret = leg(o, sp, entry, i, -psign)
                    else:
                        ret = ((1 + leg(o, sp, entry, flip, -psign))
                               * (1 + leg(o, sp, flip, i, psign)) - 1)
                    parents.append({"symbol": symbol, "strategy": strat, "parent": pid,
                                    "signal_bar": entry - 1, "entry_bar": entry,
                                    "scheduled_exit": sched, "actual_exit": i,
                                    "repeat_bar": rep, "flip_bar": flip,
                                    "return_pct": ret * 100, "exit_reason": "scheduled",
                                    "legs": 2 if state == 2 else 1})
                    state = 0
                sig = cross.get(i - 1)
                if sig is not None:
                    if state == 0:
                        if (i - 1) not in consumed and er_t[i - 1] == 2 and vol_t[i - 1] == 2:
                            pid += 1
                            entry, sched, psign, rep, flip = i, i + HOLD, sig, None, None
                            state = 1
                            candidates.append({"symbol": symbol, "strategy": strat,
                                               "signal_bar": i - 1,
                                               "signal_date": dates.iloc[i - 1],
                                               "disposition": "entered"})
                        else:
                            candidates.append({"symbol": symbol, "strategy": strat,
                                               "signal_bar": i - 1,
                                               "signal_date": dates.iloc[i - 1],
                                               "disposition": "skipped"})
                    elif state == 1:
                        if sig == psign and er_t[i - 1] == 2 and vol_t[i - 1] == 2 and i - 1 < sched - 1:
                            rep = i - 1
                            consumed.add(i - 1)
                            candidates.append({"symbol": symbol, "strategy": strat,
                                               "signal_bar": i - 1,
                                               "signal_date": dates.iloc[i - 1],
                                               "disposition": "repeat"})
                            if strat == "B":
                                parents.append({"symbol": symbol, "strategy": strat, "parent": pid,
                                                "signal_bar": entry - 1, "entry_bar": entry,
                                                "scheduled_exit": sched, "actual_exit": i,
                                                "repeat_bar": rep, "flip_bar": None,
                                                "return_pct": leg(o, sp, entry, i, -psign) * 100,
                                                "exit_reason": "early_exit", "legs": 1})
                                state = 0
                            elif strat == "C":
                                flip, state = i, 2
                        else:
                            candidates.append({"symbol": symbol, "strategy": strat,
                                               "signal_bar": i - 1,
                                               "signal_date": dates.iloc[i - 1],
                                               "disposition": "blocked_reversal"})
                    else:
                        candidates.append({"symbol": symbol, "strategy": strat,
                                           "signal_bar": i - 1,
                                           "signal_date": dates.iloc[i - 1],
                                           "disposition": "blocked_momentum"})
            if state:  # terminal liquidation at the last available bar
                last = n - 1
                if state == 1:
                    ret = leg(o, sp, entry, last, -psign)
                else:
                    ret = ((1 + leg(o, sp, entry, flip, -psign))
                           * (1 + leg(o, sp, flip, last, psign)) - 1)
                parents.append({"symbol": symbol, "strategy": strat, "parent": pid,
                                "signal_bar": entry - 1, "entry_bar": entry,
                                "scheduled_exit": sched, "actual_exit": last,
                                "repeat_bar": rep, "flip_bar": flip,
                                "return_pct": ret * 100, "exit_reason": "terminal",
                                "legs": 2 if state == 2 else 1})
    parents = pd.DataFrame(parents)
    stats = []
    for strat, g in parents.groupby("strategy"):
        r = g["return_pct"].to_numpy()
        stats.append({"strategy": strat, "parents": len(r), "mean_pct": r.mean(),
                      "median_pct": np.median(r), "win_pct": (r > 0).mean() * 100,
                      "worst_pct": r.min(),
                      "worst5_mean_pct": np.sort(r)[:max(1, int(round(0.05 * len(r))))].mean(),
                      "avg_hold": (g["actual_exit"] - g["entry_bar"]).mean(),
                      "early_exits": int((g["exit_reason"] == "early_exit").sum()),
                      "flips": int(g["flip_bar"].notna().sum()),
                      "terminal": int((g["exit_reason"] == "terminal").sum())})
    key = lambda df: sorted(zip(df["symbol"], df["entry_bar"]))
    a, cc = parents[parents.strategy == "A"], parents[parents.strategy == "C"]
    assert key(a) == key(cc), "A and C must share parent keys"
    return pd.DataFrame(stats), pd.DataFrame(candidates), parents


def crossings(z):
    """Crossing close bars and extreme signs (sign of z at the crossing close).

    A crossing is detected by comparing z[b-1] with z[b] and is stored under
    key b: the close at which the condition first becomes true. The next open
    (b+1) is the earliest execution opportunity.
    """
    cross = {}
    for i in range(1, len(z)):
        if np.isfinite(z[i - 1]) and np.isfinite(z[i]):
            if z[i - 1] > -2 >= z[i]:
                cross[i] = -1
            elif z[i - 1] < 2 <= z[i]:
                cross[i] = 1
    return cross


def run_a_series(o, c, sp, dates, z, er_t, vol_t, symbol="XX"):
    """Strategy A through ExecutionEngine: enter open b+1, liquidate open b+21.

    At a shared open the scheduled liquidation is submitted and executed
    *before* a fresh entry from the previous close, so close-then-open is
    guaranteed regardless of order-ID spelling. Each parent has its own
    unit-capital engine.
    """
    cross = crossings(z)
    n = len(z)
    stamp = (lambda k: dates.iloc[k]) if dates is not None else (lambda k: k)
    fills, parents = [], []
    state, parent, entry_bar, sched = 0, 0, None, None
    eng = None
    for i in range(1, n):
        if state == 1 and i == sched:  # liquidation first
            side = "long" if eng.pos.quantity > 0 else "short"
            eng.submit(Order(f"P{parent}-L", symbol,
                             "sell" if eng.pos.quantity > 0 else "buy",
                             abs(eng.pos.quantity), submitted_at=i - 1))
            for f in eng.execute(i, o[i], o[i] + sp[i]):
                fills.append({"symbol": symbol, "parent": parent, "leg": "exit",
                              "fill_id": f.fill_id, "order_id": f.order_id,
                              "bar": i, "date": stamp(i),
                              "side": f.side, "qty": f.signed_qty_delta,
                              "bid": f.bid, "ask": f.ask, "price": f.price,
                              "fees": f.commission, "cash_after": f.cash_after,
                              "equity_after": f.equity_after, "reason": "scheduled"})
            parents.append({"symbol": symbol, "parent": parent,
                            "signal_bar": entry_bar - 1, "signal_date": stamp(entry_bar - 1),
                            "signal_z": z[entry_bar - 1], "side": side,
                            "entry_bar": entry_bar, "entry_date": stamp(entry_bar),
                            "scheduled_exit_bar": sched, "exit_bar": i, "exit_date": stamp(i),
                            "exit_reason": "scheduled",
                            "return_pct": (eng.state().equity - 1.0) * 100})
            state = 0
        if state == 0 and (i - 1) in cross and er_t[i - 1] == 2 and vol_t[i - 1] == 2:
            sg = cross[i - 1]  # fresh entry at this open, after any liquidation above
            parent += 1
            eng = ExecutionEngine(initial_capital=1.0, max_leverage=1e9)
            price = o[i] + sp[i] if -sg > 0 else o[i]
            eng.submit(Order(f"P{parent}-E", symbol, "buy" if -sg > 0 else "sell",
                             1.0 / price, submitted_at=i - 1))
            for f in eng.execute(i, o[i], o[i] + sp[i]):
                fills.append({"symbol": symbol, "parent": parent, "leg": "entry",
                              "fill_id": f.fill_id, "order_id": f.order_id,
                              "bar": i, "date": stamp(i),
                              "side": f.side, "qty": f.signed_qty_delta,
                              "bid": f.bid, "ask": f.ask, "price": f.price,
                              "fees": f.commission, "cash_after": f.cash_after,
                              "equity_after": f.equity_after, "reason": "entry"})
            state, entry_bar, sched = 1, i, i + HOLD
    if state == 1:  # terminal liquidation at the last available bar
        last = n - 1
        side = "long" if eng.pos.quantity > 0 else "short"
        eng.submit(Order(f"P{parent}-T", symbol, "sell" if eng.pos.quantity > 0 else "buy",
                         abs(eng.pos.quantity), submitted_at=last - 1))
        for f in eng.execute(last, o[last], o[last] + sp[last]):
            fills.append({"symbol": symbol, "parent": parent, "leg": "exit",
                          "fill_id": f.fill_id, "order_id": f.order_id, "bar": last,
                          "date": stamp(last),
                          "side": f.side, "qty": f.signed_qty_delta, "bid": f.bid,
                          "ask": f.ask, "price": f.price, "fees": f.commission,
                          "cash_after": f.cash_after, "equity_after": f.equity_after,
                          "reason": "terminal"})
        parents.append({"symbol": symbol, "parent": parent,
                        "signal_bar": entry_bar - 1, "signal_date": stamp(entry_bar - 1),
                        "signal_z": z[entry_bar - 1], "side": side,
                        "entry_bar": entry_bar, "entry_date": stamp(entry_bar),
                        "scheduled_exit_bar": sched, "exit_bar": last, "exit_date": stamp(last),
                        "exit_reason": "terminal",
                        "return_pct": (eng.state().equity - 1.0) * 100})
    return pd.DataFrame(fills), pd.DataFrame(parents)


def run_b_series(o, c, sp, dates, z, er_t, vol_t, symbol="XX"):
    """Strategy B through ExecutionEngine: early exit and immediate re-entry.

    Same crossing convention, regime filter, execution prices and unit-capital
    sizing as A. The first subsequent same-direction strong/high crossing
    strictly before the scheduled exit closes the parent at the next open and
    consumes that repeat signal. The position is flat from that open, so a
    fresh crossing at the following close may enter at the open after it, with
    no extra cooldown. At the b+20 boundary the scheduled exit executes first
    and that crossing becomes a fresh parent at the same open.
    """
    cross = crossings(z)
    n = len(z)
    stamp = (lambda k: dates.iloc[k]) if dates is not None else (lambda k: k)
    fills, parents, signals, terminal = [], [], [], []
    state, parent = 0, 0
    entry_bar = sched = rep = None
    psign = 0
    consumed = set()
    eng = None

    def log_signal(bar, sig, disposition, parent_id=None):
        signals.append({"symbol": symbol, "signal_bar": bar,
                        "signal_date": stamp(bar), "sign": sig, "z": z[bar],
                        "er_t": er_t[bar], "vol_t": vol_t[bar],
                        "regime_ok": bool(er_t[bar] == 2 and vol_t[bar] == 2),
                        "disposition": disposition, "parent": parent_id})

    def open_position(i, sig):
        nonlocal parent, eng, state, entry_bar, sched, rep, psign
        parent += 1
        eng = ExecutionEngine(initial_capital=1.0, max_leverage=1e9)
        price = o[i] + sp[i] if -sig > 0 else o[i]
        eng.submit(Order(f"P{parent}-E", symbol, "buy" if -sig > 0 else "sell",
                         1.0 / price, submitted_at=i - 1))
        for f in eng.execute(i, o[i], o[i] + sp[i]):
            fills.append({"symbol": symbol, "parent": parent, "signal_bar": i - 1,
                          "leg": "entry", "fill_id": f.fill_id,
                          "order_id": f.order_id, "bar": i, "date": stamp(i),
                          "side": f.side, "qty": f.signed_qty_delta, "bid": f.bid,
                          "ask": f.ask, "price": f.price, "fees": f.commission,
                          "cash_after": f.cash_after, "equity_after": f.equity_after,
                          "reason": "entry"})
        state, entry_bar, sched, rep, psign = 1, i, i + HOLD, None, sig
        return parent

    def close_position(i, reason):
        nonlocal state
        side = "long" if eng.pos.quantity > 0 else "short"
        tag = {"scheduled": "L", "early_exit": "X", "terminal": "T"}[reason]
        eng.submit(Order(f"P{parent}-{tag}", symbol,
                         "sell" if eng.pos.quantity > 0 else "buy",
                         abs(eng.pos.quantity), submitted_at=i - 1))
        for f in eng.execute(i, o[i], o[i] + sp[i]):
            fills.append({"symbol": symbol, "parent": parent,
                          "signal_bar": entry_bar - 1, "leg": "exit",
                          "fill_id": f.fill_id, "order_id": f.order_id,
                          "bar": i, "date": stamp(i), "side": f.side,
                          "qty": f.signed_qty_delta, "bid": f.bid, "ask": f.ask,
                          "price": f.price, "fees": f.commission,
                          "cash_after": f.cash_after, "equity_after": f.equity_after,
                          "reason": reason})
        row = {"symbol": symbol, "parent": parent,
               "signal_bar": entry_bar - 1, "signal_date": stamp(entry_bar - 1),
               "signal_z": z[entry_bar - 1], "side": side,
               "entry_bar": entry_bar, "entry_date": stamp(entry_bar),
               "scheduled_exit_bar": sched,
               "repeat_bar": rep,
               "repeat_date": stamp(rep) if rep is not None else None,
               "repeat_signal_id": f"{symbol}:{rep}" if rep is not None else None,
               "exit_bar": i, "exit_date": stamp(i), "exit_reason": reason,
               "return_pct": (eng.state().equity - 1.0) * 100}
        parents.append(row)
        if reason == "terminal":
            terminal.append(row)
        state = 0

    for i in range(1, n):
        if state == 1 and i == sched:  # scheduled liquidation executes first
            close_position(i, "scheduled")
        sig = cross.get(i - 1)
        if sig is None:
            continue
        if state == 1:
            if sig == psign and er_t[i - 1] == 2 and vol_t[i - 1] == 2:
                consumed.add(i - 1)
                rep = i - 1
                log_signal(i - 1, sig, "repeat", parent)
                close_position(i, "early_exit")
            elif sig == psign:
                log_signal(i - 1, sig, "blocked_regime", parent)
            else:
                log_signal(i - 1, sig, "blocked_opposite", parent)
            continue
        if (i - 1) in consumed:
            log_signal(i - 1, sig, "consumed")
        elif er_t[i - 1] == 2 and vol_t[i - 1] == 2:
            pid = open_position(i, sig)
            log_signal(i - 1, sig, "entered", pid)
        else:
            log_signal(i - 1, sig, "skipped_regime")
    if state == 1:  # terminal liquidation at the last available bar
        close_position(n - 1, "terminal")
    return (pd.DataFrame(fills), pd.DataFrame(parents),
            pd.DataFrame(signals), pd.DataFrame(terminal))


def run_c_series(o, c, sp, dates, z, er_t, vol_t, symbol="XX"):
    """Strategy C through ExecutionEngine: flip to momentum, hold to scheduled exit.

    Same entry/occupancy as A. The first subsequent same-direction strong/high
    crossing at close r flips only if r+1 < scheduled exit: close the entire
    reversal at open r+1, capture equity immediately after that fill, then open
    the opposite momentum position at the same open (qty = equity / (M*P)).
    Momentum holds until the original scheduled exit. Further repeats and all
    crossings during momentum are ignored/recorded as blocked. No actionable
    repeat => identical to A.
    """
    cross = crossings(z)
    n = len(z)
    stamp = (lambda k: dates.iloc[k]) if dates is not None else (lambda k: k)
    fills, parents, signals, terminal = [], [], [], []
    state, parent = 0, 0  # 0 flat, 1 reversal, 2 momentum
    entry_bar = sched = rep = None
    psign = 0
    initial_side = None
    eng = None

    def log_signal(bar, sig, disposition, parent_id=None):
        signals.append({"symbol": symbol, "signal_bar": bar,
                        "signal_date": stamp(bar), "sign": sig, "z": z[bar],
                        "er_t": er_t[bar], "vol_t": vol_t[bar],
                        "regime_ok": bool(er_t[bar] == 2 and vol_t[bar] == 2),
                        "disposition": disposition, "parent": parent_id})

    def open_reversal(i, sig):
        nonlocal parent, eng, state, entry_bar, sched, rep, psign, initial_side
        parent += 1
        eng = ExecutionEngine(initial_capital=1.0, max_leverage=1e9)
        side0 = "long" if -sig > 0 else "short"
        price = o[i] + sp[i] if side0 == "long" else o[i]
        qty = 1.0 / price
        eng.submit(Order(f"P{parent}-E", symbol, "buy" if side0 == "long" else "sell",
                         qty, submitted_at=i - 1))
        for f in eng.execute(i, o[i], o[i] + sp[i]):
            fills.append({"symbol": symbol, "parent": parent, "signal_bar": i - 1,
                          "leg": "entry", "fill_id": f.fill_id,
                          "order_id": f.order_id, "bar": i, "date": stamp(i),
                          "side": f.side, "qty": f.signed_qty_delta, "bid": f.bid,
                          "ask": f.ask, "price": f.price, "fees": f.commission,
                          "multiplier": 1.0, "cash_after": f.cash_after,
                          "equity_after": f.equity_after, "reason": "entry",
                          "flip_decision_bar": None, "post_close_equity": None,
                          "momentum_sizing_price": None, "original_scheduled_exit_bar": i + HOLD})
        state, entry_bar, sched, rep, psign, initial_side = 1, i, i + HOLD, None, sig, side0
        return parent

    def close_parent(i, reason, flip_bar=None, post_close_equity=None, momentum_price=None):
        nonlocal state
        side_now = "long" if eng.pos.quantity > 0 else "short"
        tag = {"scheduled": "L", "terminal": "T"}[reason]
        eng.submit(Order(f"P{parent}-{tag}", symbol,
                         "sell" if side_now == "long" else "buy",
                         abs(eng.pos.quantity), submitted_at=i - 1))
        for f in eng.execute(i, o[i], o[i] + sp[i]):
            fills.append({"symbol": symbol, "parent": parent,
                          "signal_bar": entry_bar - 1, "leg": "exit",
                          "fill_id": f.fill_id, "order_id": f.order_id,
                          "bar": i, "date": stamp(i), "side": f.side,
                          "qty": f.signed_qty_delta, "bid": f.bid, "ask": f.ask,
                          "price": f.price, "fees": f.commission, "multiplier": 1.0,
                          "cash_after": f.cash_after, "equity_after": f.equity_after,
                          "reason": reason, "flip_decision_bar": flip_bar,
                          "post_close_equity": post_close_equity,
                          "momentum_sizing_price": momentum_price,
                          "original_scheduled_exit_bar": sched})
        row = {"symbol": symbol, "parent": parent,
               "signal_bar": entry_bar - 1, "signal_date": stamp(entry_bar - 1),
               "signal_z": z[entry_bar - 1], "initial_side": initial_side,
               "side": initial_side, "entry_bar": entry_bar, "entry_date": stamp(entry_bar),
               "scheduled_exit_bar": sched, "original_scheduled_exit_bar": sched,
               "repeat_bar": rep,
               "repeat_date": stamp(rep) if rep is not None else None,
               "repeat_signal_id": f"{symbol}:{rep}" if rep is not None else None,
               "flip_decision_bar": flip_bar, "flip_execution_bar": (flip_bar + 1) if flip_bar is not None else None,
               "post_close_equity": post_close_equity, "momentum_sizing_price": momentum_price,
               "exit_bar": i, "exit_date": stamp(i), "exit_reason": reason,
               "flipped": bool(flip_bar is not None),
               "return_pct": (eng.state().equity - 1.0) * 100, "starting_capital": 1.0}
        parents.append(row)
        if reason == "terminal":
            terminal.append(row)
        state = 0

    def do_flip(i, flip_bar):
        nonlocal state, rep
        # close reversal first
        side = "long" if eng.pos.quantity > 0 else "short"
        close_side = "sell" if eng.pos.quantity > 0 else "buy"
        eng.submit(Order(f"P{parent}-X", symbol, close_side, abs(eng.pos.quantity),
                         submitted_at=i - 1))
        close_fills = eng.execute(i, o[i], o[i] + sp[i])
        post_close_equity = eng.state().equity
        for f in close_fills:
            fills.append({"symbol": symbol, "parent": parent,
                          "signal_bar": entry_bar - 1, "leg": "flip_close",
                          "fill_id": f.fill_id, "order_id": f.order_id,
                          "bar": i, "date": stamp(i), "side": f.side,
                          "qty": f.signed_qty_delta, "bid": f.bid, "ask": f.ask,
                          "price": f.price, "fees": f.commission, "multiplier": 1.0,
                          "cash_after": f.cash_after, "equity_after": f.equity_after,
                          "reason": "flip_close", "flip_decision_bar": flip_bar,
                          "post_close_equity": post_close_equity,
                          "momentum_sizing_price": None,
                          "original_scheduled_exit_bar": sched})
        # open momentum at same open, sized from post-close equity
        mom_side = "buy" if side == "short" else "sell"  # opposite of reversal
        momentum_price = o[i] + sp[i] if mom_side == "buy" else o[i]
        mom_qty = post_close_equity / momentum_price
        eng.submit(Order(f"P{parent}-M", symbol, mom_side, mom_qty, submitted_at=i - 1))
        for f in eng.execute(i, o[i], o[i] + sp[i]):
            fills.append({"symbol": symbol, "parent": parent,
                          "signal_bar": entry_bar - 1, "leg": "flip_open",
                          "fill_id": f.fill_id, "order_id": f.order_id,
                          "bar": i, "date": stamp(i), "side": f.side,
                          "qty": f.signed_qty_delta, "bid": f.bid, "ask": f.ask,
                          "price": f.price, "fees": f.commission, "multiplier": 1.0,
                          "cash_after": f.cash_after, "equity_after": f.equity_after,
                          "reason": "flip_open", "flip_decision_bar": flip_bar,
                          "post_close_equity": post_close_equity,
                          "momentum_sizing_price": momentum_price,
                          "original_scheduled_exit_bar": sched})
        rep = flip_bar
        state = 2
        return post_close_equity, momentum_price

    for i in range(1, n):
        if state in (1, 2) and i == sched:  # scheduled liquidation executes first
            # need to capture flip info if flipped
            flip_bar = rep if state == 2 else None
            # for flipped parents, find post_close_equity/momentum_price from fills
            pce = mpe = None
            if flip_bar is not None:
                pf = [x for x in fills if x["parent"] == parent and x["leg"] == "flip_close"]
                mf = [x for x in fills if x["parent"] == parent and x["leg"] == "flip_open"]
                if pf: pce = pf[-1]["post_close_equity"]
                if mf: mpe = mf[-1]["momentum_sizing_price"]
            close_parent(i, "scheduled", flip_bar=flip_bar, post_close_equity=pce, momentum_price=mpe)
        sig = cross.get(i - 1)
        if sig is None:
            continue
        if state == 2:
            # in momentum: record crossings but never act
            if sig == psign and er_t[i - 1] == 2 and vol_t[i - 1] == 2:
                log_signal(i - 1, sig, "blocked_momentum_repeat", parent)
            elif sig == psign:
                log_signal(i - 1, sig, "blocked_momentum_regime", parent)
            else:
                log_signal(i - 1, sig, "blocked_momentum_opposite", parent)
            continue
        if state == 1:
            if sig == psign and er_t[i - 1] == 2 and vol_t[i - 1] == 2 and i < sched:
                # qualifying repeat: flip only if execution strictly before scheduled exit
                log_signal(i - 1, sig, "flip", parent)
                do_flip(i, i - 1)
            elif sig == psign and er_t[i - 1] == 2 and vol_t[i - 1] == 2:
                # b+20 case (i == sched): cannot flip expiring parent
                log_signal(i - 1, sig, "blocked_expiring", parent)
            elif sig == psign:
                log_signal(i - 1, sig, "blocked_regime", parent)
            else:
                log_signal(i - 1, sig, "blocked_opposite", parent)
            continue
        # state == 0
        if er_t[i - 1] == 2 and vol_t[i - 1] == 2:
            pid = open_reversal(i, sig)
            log_signal(i - 1, sig, "entered", pid)
        else:
            log_signal(i - 1, sig, "skipped_regime")
    if state in (1, 2):
        flip_bar = rep if state == 2 else None
        pce = mpe = None
        if flip_bar is not None:
            pf = [x for x in fills if x["parent"] == parent and x["leg"] == "flip_close"]
            mf = [x for x in fills if x["parent"] == parent and x["leg"] == "flip_open"]
            if pf: pce = pf[-1]["post_close_equity"]
            if mf: mpe = mf[-1]["momentum_sizing_price"]
        close_parent(n - 1, "terminal", flip_bar=flip_bar, post_close_equity=pce, momentum_price=mpe)
    return (pd.DataFrame(fills), pd.DataFrame(parents),
            pd.DataFrame(signals), pd.DataFrame(terminal))


def v1_selection_keys(events):
    """Independent V1 selection: strong/high crossings with the 20-bar lockout."""
    ev = events[(events["er_t"] == 2) & (events["vol_t"] == 2)].sort_values(["symbol", "bar"])
    keys = []
    for symbol, g in ev.groupby("symbol"):
        last = -10 ** 9
        for b in g["bar"]:
            if b - last >= HOLD:
                keys.append((symbol, int(b)))
                last = b
    return keys


def key_block(name, keys):
    keys = set(keys)
    print(f"  {name}: {len(keys)} unique (symbol, signal_bar) keys")
    return keys


def f2a_engine(data):
    """Strategy A over the full history, engine-executed, exported."""
    all_f, all_p = [], []
    for symbol, d in data.items():
        er_t = tercile(causal_percentile(d["er"]))
        vol_t = tercile(causal_percentile(d["vol"]))
        f, p = run_a_series(d["open"], d["close"], d["spread"], d["dates"], d["z"],
                            er_t, vol_t, symbol)
        all_f.append(f); all_p.append(p)
    fills = pd.concat(all_f, ignore_index=True)
    parents = pd.concat(all_p, ignore_index=True)
    parents["starting_capital"] = 1.0
    fills["multiplier"] = 1.0
    v2 = ROOT / "results" / "strategy_execution_v2"
    v2.mkdir(parents=True, exist_ok=True)
    fills.to_csv(v2 / "a_fills.csv", index=False)
    parents.to_csv(v2 / "a_parents.csv", index=False)
    matched = pd.read_csv(MATCHED)
    events = pd.read_csv(EVENTS)
    hist = matched[["symbol", "bar", "A_hold_pct"]].rename(
        columns={"bar": "signal_bar", "A_hold_pct": "historical_A_pct"})
    rec = parents.merge(hist, on=["symbol", "signal_bar"], how="outer", indicator=True)
    rec["engine_minus_hist"] = rec["return_pct"] - rec["historical_A_pct"]
    rec.to_csv(v2 / "a_reconciliation.csv", index=False)
    print(f"\nFramework 2 A via engine: {len(parents)} parents, {len(fills)} fills")
    print("  key comparison (H=committed history, R=independent V1, E=engine):")
    H = key_block("H", zip(matched["symbol"], matched["bar"].astype(int)))
    R = key_block("R", v1_selection_keys(events))
    E = key_block("E", zip(parents["symbol"], parents["signal_bar"].astype(int)))
    for name, diff in (("H-R", H - R), ("R-H", R - H), ("H-E", H - E), ("E-H", E - H)):
        print(f"  {name}: {len(diff)}")
        if diff:
            print(f"    first: {sorted(diff)[:5]}")
    assert H == R == E, "H, R and E parent keys must agree before return errors are compared"
    assert np.isfinite(parents["return_pct"]).all(), "nonfinite engine return"
    print(f"  mean {parents['return_pct'].mean():+.6f}%  (historical +0.362895%)")
    print(f"  max abs error vs historical: {rec['engine_minus_hist'].abs().max():.3e} pp")
    print(f"  key agreement: {(rec['_merge'] == 'both').all()}")
    return parents


def attribution_tables(a_parents, b_parents, b_signals=None):
    """Union of A/B parent keys grouped into shared, B-only gained, A-only displaced."""
    a = a_parents[["symbol", "signal_bar", "return_pct"]].rename(
        columns={"return_pct": "a_return_pct"})
    b = b_parents[["symbol", "signal_bar", "return_pct"]].rename(
        columns={"return_pct": "b_return_pct"})
    u = a.merge(b, on=["symbol", "signal_bar"], how="outer", indicator=True)
    u["group"] = np.select(
        [u["_merge"] == "both", u["_merge"] == "left_only", u["_merge"] == "right_only"],
        ["shared", "displaced", "gained"], default="?")
    u["b_minus_a_pct"] = u["b_return_pct"] - u["a_return_pct"]
    u = u.drop(columns="_merge")
    if b_signals is not None:
        s = b_signals[["symbol", "signal_bar", "disposition"]].rename(
            columns={"disposition": "b_signal_disposition"})
        u = u.merge(s, on=["symbol", "signal_bar"], how="left")
    u = u.sort_values(["group", "symbol", "signal_bar"])
    rows = []
    for group in ("shared", "gained", "displaced"):
        g = u[u["group"] == group]
        rows.append({"group": group, "count": len(g),
                     "a_sum_pct": g["a_return_pct"].sum(min_count=1),
                     "a_mean_pct": g["a_return_pct"].mean(),
                     "b_sum_pct": g["b_return_pct"].sum(min_count=1),
                     "b_mean_pct": g["b_return_pct"].mean(),
                     "b_minus_a_mean_pct": g["b_minus_a_pct"].mean()})
    return u, pd.DataFrame(rows)


def build_timeline(parents, signals, fills):
    """First actual early exit followed by a fresh entry, as an event ledger."""
    for row in parents[parents.exit_reason == "early_exit"].sort_values(
            ["symbol", "exit_bar"]).itertuples():
        later = parents[(parents.symbol == row.symbol)
                        & (parents.entry_bar > row.exit_bar)].sort_values("entry_bar")
        if later.empty:
            continue
        nxt = later.iloc[0]
        ef = fills[(fills.symbol == row.symbol) & (fills.parent == row.parent)
                   & (fills.leg == "exit")].iloc[0]
        nf = fills[(fills.symbol == nxt.symbol) & (fills.parent == nxt.parent)
                   & (fills.leg == "entry")].iloc[0]
        rs = signals[(signals.symbol == row.symbol)
                     & (signals.signal_bar == row.repeat_bar)].iloc[0]
        fs = signals[(signals.symbol == nxt.symbol)
                     & (signals.signal_bar == nxt.signal_bar)].iloc[0]
        return pd.DataFrame([
            {"symbol": row.symbol, "event": "repeat_signal", "parent": row.parent,
             "signal_bar": rs.signal_bar, "bar": rs.signal_bar, "date": rs.signal_date,
             "side": None, "qty": None, "price": None, "equity_after": None,
             "note": f"same-direction strong/high crossing consumed by parent {row.parent}"},
            {"symbol": row.symbol, "event": "early_exit", "parent": row.parent,
             "signal_bar": row.signal_bar, "bar": ef.bar, "date": ef.date,
             "side": ef.side, "qty": ef.qty, "price": ef.price,
             "equity_after": ef.equity_after,
             "note": f"exit strictly before scheduled bar {row.scheduled_exit_bar}"},
            {"symbol": nxt.symbol, "event": "fresh_signal", "parent": nxt.parent,
             "signal_bar": fs.signal_bar, "bar": fs.signal_bar, "date": fs.signal_date,
             "side": None, "qty": None, "price": None, "equity_after": None,
             "note": f"fresh crossing at the close after the early exit"},
            {"symbol": nxt.symbol, "event": "reentry", "parent": nxt.parent,
             "signal_bar": nxt.signal_bar, "bar": nf.bar, "date": nf.date,
             "side": nf.side, "qty": nf.qty, "price": nf.price,
             "equity_after": nf.equity_after,
             "note": f"no cooldown: entry at open {nxt.entry_bar}"},
        ])
    return pd.DataFrame()


def f2b_engine(data):
    """Strategy B over the full history, engine-executed and exported."""
    all_f, all_p, all_s, all_t = [], [], [], []
    for symbol, d in data.items():
        er_t = tercile(causal_percentile(d["er"]))
        vol_t = tercile(causal_percentile(d["vol"]))
        f, p, s, t = run_b_series(d["open"], d["close"], d["spread"], d["dates"],
                                  d["z"], er_t, vol_t, symbol)
        all_f.append(f); all_p.append(p); all_s.append(s); all_t.append(t)
    fills = pd.concat(all_f, ignore_index=True)
    parents = pd.concat(all_p, ignore_index=True)
    signals = pd.concat(all_s, ignore_index=True)
    parents["starting_capital"] = 1.0
    fills["multiplier"] = 1.0
    v2 = ROOT / "results" / "strategy_execution_v2"
    v2.mkdir(parents=True, exist_ok=True)
    fills.to_csv(v2 / "b_fills.csv", index=False)
    parents.to_csv(v2 / "b_parents.csv", index=False)
    signals.to_csv(v2 / "b_signals.csv", index=False)
    terminal = pd.concat(all_t, ignore_index=True)
    terminal.reindex(columns=parents.columns).to_csv(v2 / "b_terminal.csv", index=False)

    a_parents = pd.read_csv(v2 / "a_parents.csv")
    attribution, summary = attribution_tables(a_parents, parents, signals)
    attribution.to_csv(v2 / "b_attribution.csv", index=False)
    summary.to_csv(v2 / "b_attribution_summary.csv", index=False)
    timeline = build_timeline(parents, signals, fills)
    timeline.to_csv(v2 / "b_timeline.csv", index=False)

    r = parents["return_pct"].to_numpy()
    tail = max(1, int(round(0.05 * len(r))))
    early = int((parents["exit_reason"] == "early_exit").sum())
    print(f"\nFramework 2 B via engine: {len(parents)} parents, {len(fills)} fills,"
          f" {early} early exits, {len(terminal)} terminal")
    print(f"  mean {r.mean():+.6f}%  median {np.median(r):+.6f}%"
          f"  worst {r.min():+.6f}%  worst5 {np.sort(r)[:tail].mean():+.6f}%"
          f"  (tail {tail})  win {(r > 0).mean() * 100:.3f}%"
          f"  avg hold {(parents['exit_bar'] - parents['entry_bar']).mean():.3f}")
    print("  attribution:")
    print(summary.round(4).to_string(index=False))
    n_a, n_b = len(a_parents), len(parents)
    sm = summary.set_index("group")
    assert n_b - n_a == sm.loc["gained", "count"] - sm.loc["displaced", "count"]
    a_recon = (sm.loc["shared", "a_sum_pct"] + sm.loc["displaced", "a_sum_pct"]) / n_a
    b_recon = (sm.loc["shared", "b_sum_pct"] + sm.loc["gained", "b_sum_pct"]) / n_b
    assert abs(a_recon - a_parents["return_pct"].mean()) <= 1e-12
    assert abs(b_recon - parents["return_pct"].mean()) <= 1e-12
    print(f"  identities: N_B-N_A={n_b - n_a} gained-displaced={sm.loc['gained', 'count'] - sm.loc['displaced', 'count']}"
          f"  A recon {a_recon:+.6f}%  B recon {b_recon:+.6f}%"
          f"  shared paired B-A {sm.loc['shared', 'b_minus_a_mean_pct']:+.6f}%"
          f"  overall B-A {parents['return_pct'].mean() - a_parents['return_pct'].mean():+.6f}%")

    old = pd.read_csv(OUT / "framework2_parents.csv")
    old_b = old[old.strategy == "B"].sort_values(["symbol", "signal_bar"])
    old_keys = list(zip(old_b.symbol, old_b.signal_bar.astype(int)))
    new_keys = list(zip(parents.sort_values(["symbol", "signal_bar"]).symbol,
                       parents.sort_values(["symbol", "signal_bar"]).signal_bar.astype(int)))
    if old_keys != new_keys:
        only_old = [k for k in old_keys if k not in set(new_keys)]
        only_new = [k for k in new_keys if k not in set(old_keys)]
        print(f"  target key comparison: old {len(old_keys)}, new {len(new_keys)},"
              f" only_old {len(only_old)}, only_new {len(only_new)}")
        if only_old or only_new:
            print(f"    first only_old {only_old[:3]}  first only_new {only_new[:3]}")
    return parents, fills, signals


def f2c_engine(data):
    """Strategy C over the full history, engine-executed and exported."""
    all_f, all_p, all_s, all_t = [], [], [], []
    for symbol, d in data.items():
        er_t = tercile(causal_percentile(d["er"]))
        vol_t = tercile(causal_percentile(d["vol"]))
        f, p, s, t = run_c_series(d["open"], d["close"], d["spread"], d["dates"],
                                  d["z"], er_t, vol_t, symbol)
        all_f.append(f); all_p.append(p); all_s.append(s); all_t.append(t)
    fills = pd.concat(all_f, ignore_index=True)
    parents = pd.concat(all_p, ignore_index=True)
    signals = pd.concat(all_s, ignore_index=True)
    v2 = ROOT / "results" / "strategy_execution_v2"
    v2.mkdir(parents=True, exist_ok=True)
    fills.to_csv(v2 / "c_fills.csv", index=False)
    parents.to_csv(v2 / "c_parents.csv", index=False)
    signals.to_csv(v2 / "c_signals.csv", index=False)
    terminal = pd.concat(all_t, ignore_index=True)
    terminal.reindex(columns=parents.columns).to_csv(v2 / "c_terminal.csv", index=False)

    a_parents = pd.read_csv(v2 / "a_parents.csv")
    # key comparison A vs C
    a_keys = list(zip(a_parents.symbol, a_parents.signal_bar.astype(int)))
    c_keys = list(zip(parents.symbol, parents.signal_bar.astype(int)))
    print(f"\nFramework 2 C via engine: {len(parents)} parents, {len(fills)} fills")
    print(f"  A keys {len(a_keys)} unique={len(set(a_keys))}  C keys {len(c_keys)} unique={len(set(c_keys))}")
    print(f"  A-C key diffs: only_A={len(set(a_keys)-set(c_keys))} only_C={len(set(c_keys)-set(a_keys))}")
    # merge for comparison
    m = a_parents[["symbol","signal_bar","entry_bar","entry_date","side","scheduled_exit_bar","return_pct"]].rename(
        columns={"return_pct":"a_return_pct","side":"a_side","entry_bar":"a_entry_bar","scheduled_exit_bar":"a_sched"})
    m = m.merge(parents[["symbol","signal_bar","entry_bar","entry_date","initial_side","scheduled_exit_bar","return_pct","flipped",
                         "repeat_bar","post_close_equity","momentum_sizing_price"]].rename(
        columns={"return_pct":"c_return_pct","initial_side":"c_side","entry_bar":"c_entry_bar","scheduled_exit_bar":"c_sched"}),
        on=["symbol","signal_bar"], how="outer", indicator=True)
    print(f"  merge: {m['_merge'].value_counts().to_dict()}")
    both = m[m._merge=="both"].copy()
    both["c_minus_a"] = both.c_return_pct - both.a_return_pct
    print(f"  entry bar match: {(both.a_entry_bar==both.c_entry_bar).all()}  initial side match: {(both.a_side==both.c_side).all()}  sched match: {(both.a_sched==both.c_sched).all()}")
    flipped = parents[parents.flipped==True]
    noflip = parents[parents.flipped==False]
    r = parents["return_pct"].to_numpy()
    tail = max(1, int(round(0.05 * len(r))))
    print(f"  flipped {len(flipped)} noflip {len(noflip)}  fills expected {len(flipped)*4 + len(noflip)*2} actual {len(fills)}")
    print(f"  mean {r.mean():+.6f}%  median {np.median(r):+.6f}%  worst {r.min():+.6f}%  worst5 {np.sort(r)[:tail].mean():+.6f}% (tail {tail})  win {(r>0).mean()*100:.3f}%  avg hold {(parents['exit_bar']-parents['entry_bar']).mean():.3f}")
    print(f"  paired C-A all439 mean {both['c_minus_a'].mean():+.6f}%")
    print(f"  paired C-A flipped mean {both.loc[both.flipped==True,'c_minus_a'].mean():+.6f}%  n={int((both.flipped==True).sum())}")
    noflip_b = both[both.flipped==False]
    print(f"  noflip C-A maxabs {noflip_b['c_minus_a'].abs().max():.3e}  n={len(noflip_b)}")

    # incremental momentum P&L on flipped parents (relative to original parent capital)
    if len(flipped) > 0:
        # final equity minus equity immediately after closing reversal, relative to starting capital (1.0)
        inc = []
        for row in flipped.itertuples():
            # post_close_equity is equity after reversal close at flip open
            # final parent equity = 1 + return_pct/100
            final_eq = 1.0 + row.return_pct/100.0
            inc.append({"symbol": row.symbol, "signal_bar": row.signal_bar,
                        "post_close_equity": row.post_close_equity,
                        "final_equity": final_eq,
                        "incremental_pnl_pct_of_parent_capital": (final_eq - row.post_close_equity) * 100.0,
                        "momentum_leg_return_pct": (final_eq / row.post_close_equity - 1.0) * 100.0,
                        "reversal_leg_contribution_pct": (row.post_close_equity - 1.0) * 100.0})
        inc = pd.DataFrame(inc)
        print(f"  incremental momentum P&L (final-post_close_equity)/starting_capital*100: mean {inc['incremental_pnl_pct_of_parent_capital'].mean():+.6f}%")
        print(f"  standalone momentum-leg return mean {inc['momentum_leg_return_pct'].mean():+.6f}% (denom=post_close_equity)")
        print(f"  reversal-leg contribution mean {inc['reversal_leg_contribution_pct'].mean():+.6f}%")
        inc.to_csv(v2 / "c_flip_incremental.csv", index=False)

    # one readable historical four-fill example
    if len(flipped) > 0:
        ex = flipped.iloc[0]
        exf = fills[(fills.symbol==ex.symbol)&(fills.parent==ex.parent)]
        cols = ["symbol","parent","signal_bar","leg","fill_id","order_id","bar","date","side","qty","bid","ask","price","multiplier","fees","equity_after","reason","flip_decision_bar","post_close_equity","momentum_sizing_price","original_scheduled_exit_bar"]
        exf[cols].to_csv(v2 / "c_example_flip.csv", index=False)
        print(f"  example flip: {ex.symbol} signal_bar={ex.signal_bar} repeat={ex.repeat_bar} return={ex.return_pct:+.6f}%")
    return parents, fills, signals


def trace_event(data, symbol, signal_bar):
    """Print the production path of one known event end to end."""
    d = data[symbol]
    er_t = tercile(causal_percentile(d["er"]))
    vol_t = tercile(causal_percentile(d["vol"]))
    cross = crossings(d["z"])
    fills, parents = run_a_series(d["open"], d["close"], d["spread"], d["dates"], d["z"],
                                  er_t, vol_t, symbol)
    row = parents[parents["signal_bar"] == signal_bar].iloc[0]
    fr = fills[fills["parent"] == row["parent"]]
    print(f"\nTrace {symbol} signal_bar={signal_bar} ({row['signal_date']}):")
    print(f"  observed signal key {signal_bar}: sign {cross.get(signal_bar)}"
          f"  (z[{signal_bar - 1}]={d['z'][signal_bar - 1]:+.6f},"
          f" z[{signal_bar}]={d['z'][signal_bar]:+.6f})")
    print(f"  regime bar {signal_bar}: er_t={er_t[signal_bar]} vol_t={vol_t[signal_bar]}"
          f"  (previous close: er_t={er_t[signal_bar - 1]} vol_t={vol_t[signal_bar - 1]})")
    print(f"  side {row['side']}  signal_z={row['signal_z']:+.6f}")
    print(f"  execution bars: entry {row['entry_bar']}, scheduled_exit"
          f" {row['scheduled_exit_bar']}, exit {row['exit_bar']}")
    for f in fr.itertuples():
        print(f"  fill {f.fill_id} {f.leg:5s} bar {f.bar} {f.side:4s} qty {f.qty:+.10f}"
              f"  bid {f.bid:.6f} ask {f.ask:.6f} price {f.price:.6f}"
              f"  fees {f.fees:.6f} equity_after {f.equity_after:.10f}")
    print(f"  ending equity {1 + row['return_pct'] / 100:.10f}"
          f"  return {row['return_pct']:+.10f}%")


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    data = load_all()
    matched = pd.read_csv(MATCHED)
    events = pd.read_csv(EVENTS)
    sign = {(r.symbol, r.bar): np.sign(r.z) for r in events.itertuples()}

    f1 = f1_replay(data, matched, sign)
    assert list(zip(f1.symbol, f1.bar)) == list(zip(matched.symbol, matched.bar)), "event keys differ"
    errs = {}
    for k in "ABC":
        errs[k] = (f1[f"{k}_engine"] - f1[f"{k}_saved"]).abs()
    f1["max_error"] = pd.concat(errs, axis=1).max(axis=1)
    f1.to_csv(OUT / "matched_replay.csv", index=False)
    print(f"Framework 1: {len(f1)} opportunities x 3 = {3 * len(f1)} returns")
    for k in "ABC":
        print(f"  {k}: max error {errs[k].max():.3e} pp | mean saved {f1[f'{k}_saved'].mean():+.6f}"
              f" | mean engine {f1[f'{k}_engine'].mean():+.6f}")
    fails = f1[f1["max_error"] > TOL]
    print(f"  mismatches above {TOL}: {len(fails)}")
    no_rep = f1[f1["repeat_bar"].isna()]
    print(f"  no-repeat A=B=C: {np.allclose(no_rep[['A_saved','B_saved','C_saved']], no_rep[['A_engine','B_engine','C_engine']])}")

    f2a_engine(data)
    trace_event(data, "AUDCAD", 1171)
    f2b_engine(data)
    timeline = pd.read_csv(ROOT / "results" / "strategy_execution_v2" / "b_timeline.csv")
    if not timeline.empty:
        print("\n  B timeline:")
        print(timeline[["event", "parent", "signal_bar", "bar", "side", "qty",
                        "price", "equity_after", "note"]].to_string(index=False))
    f2c_engine(data)
    agg, cand, parents = f2_history(data)
    parents.to_csv(OUT / "framework2_parents.csv", index=False)
    cand.to_csv(OUT / "candidate_dispositions.csv", index=False)
    agg.to_csv(OUT / "framework2_aggregate.csv", index=False)
    print("\nFramework 2 (chronological, full history):")
    print(agg.round(3).to_string(index=False))
    print("\ncandidate dispositions:")
    print(cand.groupby(["strategy", "disposition"]).size().to_string())

    config = {"hold": HOLD, "entry_z": 2.0, "policy": "V1",
              "reconciliation_tolerance_pp": TOL,
              "matched_events": len(f1), "reconciled_returns": 3 * len(f1)}
    (OUT / "config.json").write_text(str(config))
    print(f"\nsaved to {OUT}")


if __name__ == "__main__":
    main()
