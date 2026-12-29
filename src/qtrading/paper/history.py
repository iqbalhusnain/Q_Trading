"""Chronological D1 inputs and compact, transaction-scoped historical checkpoints."""
from __future__ import annotations

import hashlib
import json
import math
from collections import defaultdict
from pathlib import Path

import numpy as np
import pandas as pd

from .database import utc_now
from .portfolio import PortfolioCoordinator
from .state import InstrumentState
from .valuation import resolve_fx


class Calendar:
    """Index observed dates only. Close data is released separately from opens."""

    def __init__(self, frames, points, spread_fn):
        self.sessions = defaultdict(dict)
        self.data = {}
        self.quality = []
        self.symbols = sorted(frames)
        for sym in self.symbols:
            frame = frames[sym]
            dates = pd.to_datetime(frame.datetime).dt.strftime("%Y-%m-%d").tolist()
            if not dates or len(set(dates)) != len(dates) or dates != sorted(dates):
                raise ValueError(f"{sym}: missing, duplicate or unordered history")
            prices = frame[["open", "high", "low", "close"]].to_numpy(float)
            if not np.isfinite(prices).all() or (prices[:, [0, 3]] <= 0).any():
                raise ValueError(f"{sym}: invalid OHLC")
            raw = frame.spread.to_numpy(float) * points[sym]
            spreads = spread_fn(raw)
            if not np.isfinite(spreads).all() or (spreads < 0).any():
                raise ValueError(f"{sym}: invalid spread")
            self.data[sym] = prices, spreads, raw
            for i, date in enumerate(dates):
                self.sessions[date][sym] = i
            o, h, l, c = prices.T
            self.quality.append(dict(symbol=sym, first=dates[0], last=dates[-1], bars=len(dates),
                                    invalid_spreads=int((~(raw > 0)).sum()),
                                    median_imputed=int(((~(raw > 0)) & (spreads > 0)).sum()),
                                    zero_before_first=int((spreads == 0).sum()),
                                    nonpositive_extremes=int(((h <= 0) | (l <= 0)).sum()),
                                    inconsistent_range=int(((h < np.maximum(o, c)) | (l > np.minimum(o, c))).sum())))
        self.dates = sorted(self.sessions)
        index = {date: i for i, date in enumerate(self.dates)}
        for row in self.quality:
            row["before_inception"] = index[row["first"]]
            row["missing_inside_span"] = index[row["last"]] - index[row["first"]] + 1 - row["bars"]
            row["after_last"] = len(index) - 1 - index[row["last"]]

    @classmethod
    def load(cls, directory: Path):
        from run_backtest import POINTS
        from tp_svr_replication import causal_spread
        return cls({s: pd.read_csv(directory / f"{s}_D1.csv") for s in POINTS}, POINTS, causal_spread)

    def opening(self, date):
        ts = date + "T00:00:00Z"
        quotes = {}
        for s, i in self.sessions[date].items():
            prices, spreads, raw = self.data[s]
            bid = float(prices[i, 0])
            quotes[s] = dict(bar=i, open=bid, bid=bid, ask=bid + float(spreads[i]),
                             raw_spread=float(raw[i]) if math.isfinite(raw[i]) else None,
                             spread=float(spreads[i]), ts_utc=ts, quote_ts_utc=ts)
        return quotes

    def closing(self, date):
        result = {}
        for s, i in self.sessions[date].items():
            prices, spreads, _ = self.data[s]
            _, high, low, close = map(float, prices[i])
            result[s] = dict(bid=close, ask=close + float(spreads[i]), high=high, low=low)
        return result


class LastMarket:
    """One latest observed bar per symbol, including the FX legs."""
    def __init__(self):
        self.last = {}
        self.market = {}

    def update(self, date, closes):
        for s, q in closes.items():
            self.last[s] = dict(bid=q["bid"], ask=q["ask"], instrument_obs_ts=date + "T23:59:59Z")
            self.market[s] = {date: {"close": q["bid"]}, "_dates": [date]}

    def decision(self, date, symbols):
        rates, sources, marks = {}, {}, {}
        for s in sorted(symbols):
            obs = resolve_fx(symbol=s, market=self.market, date=date, mode="decision", carried_cache={})
            rates[s] = obs.rate
            sources[s] = dict(source_symbol=obs.source_symbol, source_date=obs.source_date,
                              source_price=obs.source_price, direction=obs.direction)
            marks[s] = dict(self.last[s], quote_to_usd_rate=obs.rate, fx_source=sources[s])
        return rates, sources, marks


class JournalCoordinator(PortfolioCoordinator):
    """Each session commits current scalar state and append-only buffer deltas together."""

    def __init__(self, account, symbols):
        super().__init__(account, instruments=symbols)
        self.historical_sessions = True

    def persist_strategy_states(self, *, manage_tx=True):
        if not self.account.conn.in_transaction:
            raise RuntimeError("historical coordinator requires a session transaction")
        # process_pending and on_completed_bar share the caller's transaction.
        # Fill hooks also checkpoint before returning to the session driver.
        if not manage_tx:
            self.checkpoint(self.instruments)

    def checkpoint(self, symbols):
        rows = []
        now = utc_now()
        for s in symbols:
            st = self.instruments[s].st
            state = {k: v for k, v in vars(st).items() if k not in ("processed_event_ids", "transition_history")}
            rows.append((self.account.account_run_id, s, st.last_processed_completed_bar,
                         json.dumps(dict(state=state, journal=True), sort_keys=True), now))
        self.account.conn.executemany(
            "INSERT OR REPLACE INTO strategy_states(account_run_id,symbol,bar_index,state_json,updated_at_utc)"
            " VALUES (?,?,?,?,?)", rows)

    def complete(self, date, audit):
        deltas = {}
        for s, q in audit["closes"].items():
            inst = self.instruments[s]
            before = len(inst.signals), len(inst.st.transition_history)
            op = audit["opens"][s]
            result = self.on_completed_bar(s, dict(bar_index=op["bar"], date=date, open=op["open"],
                high=q["high"], low=q["low"], close=q["bid"], spread=op["spread"]))
            if result["status"] != "ok":
                raise ValueError((s, date, result))
            er, vol = inst.er[-1], inst.vol[-1]
            deltas[s] = [er if math.isfinite(er) else None, vol if math.isfinite(vol) else None,
                         inst.signals[before[0]:], inst.st.transition_history[before[1]:]]
        audit["deltas"] = deltas
        self.checkpoint(audit["closes"])
        self._seen_open_events.clear()

    def restore_history(self, market, deferred=()):
        run = self.account.account_run_id
        for s, raw in self.account.conn.execute(
                "SELECT symbol,state_json FROM strategy_states WHERE account_run_id=?", (run,)):
            self.instruments[s].st = InstrumentState.from_dict(json.loads(raw)["state"])
        count = 0
        for date, raw, checksum in self.account.conn.execute(
                "SELECT trading_date,inputs_json,checksum FROM session_inputs WHERE account_run_id=? ORDER BY bar",
                (run,)):
            if hashlib.sha256(raw.encode()).hexdigest() != checksum:
                raise ValueError(f"corrupt history on {date}")
            day = json.loads(raw)
            self.restore_bars(market,date,day)
            count += 1
        for day in deferred:
            self.restore_bars(market,day["date"],day)
        for s, inst in self.instruments.items():
            if len(inst.close) != inst.st.last_processed_completed_bar + 1:
                raise ValueError(f"{s}: inconsistent checkpoint")
        return count

    def restore_bars(self,market,date,day):
        market.update(date, day["closes"])
        for s, q in day["closes"].items():
            inst = self.instruments[s]
            op = day["opens"][s]
            er, vol, signals, transitions = day["deltas"][s]
            inst.dates.append(date)
            inst.open.append(op["open"])
            inst.close.append(q["bid"])
            inst.spread.append(op["spread"])
            inst.er.append(math.nan if er is None else er)
            inst.vol.append(math.nan if vol is None else vol)
            inst.signals.extend(signals)
            inst.st.transition_history.extend(transitions)
            inst._max_seen_bar = op["bar"]
            ids = inst.st.processed_event_ids
            ids.append(f"{s}|bar_close|{op['bar']}|0")
            if len(ids) > 5000:
                del ids[:-2000]

    def finish(self):
        super().persist_strategy_states(manage_tx=False)


class HistoricalCoordinator(JournalCoordinator):
    def __init__(self, account, symbols):
        if account.environment != "HISTORICAL_REPLAY":
            raise ValueError("historical account required")
        super().__init__(account, symbols)
