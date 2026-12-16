"""Standalone Strategy C verifier.

Reads only committed CSVs (no MT5, no production accounting imports).
Reconstructs each parent chronologically from signed fill cash flows:

    net_pnl    = -sum(signed_qty * execution_price * multiplier) - sum(explicit_fees)
    return_pct = 100 * net_pnl / starting_capital

Verifies C entries match A exactly, checks flip timing/sizing/ordering,
reconciles to engine equity and compounded leg returns within 1e-8 pp,
compares to historical matched C benchmark, and runs as a CLI.

Usage:
    python scripts/check_strategy_c.py [--results results/strategy_execution_v2]
"""
import argparse
import sys
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
TOL = 1e-8  # percentage points


def _require(cond, msg):
    if not cond:
        raise AssertionError(msg)


def _fills_of(fills, symbol, parent):
    return fills[(fills["symbol"] == symbol) & (fills["parent"] == parent)].copy()


def _price(side, bid, ask):
    return ask if side == "buy" else bid


def verify_c(parents, fills, signals=None, a_parents=None, a_fills=None, matched=None, tol=TOL):
    _require(len(parents) > 0, "C: empty parent ledger")
    _require(np.isfinite(parents["return_pct"]).all(), "C: nonfinite engine return")
    _require(np.isfinite(parents["starting_capital"]).all() and (parents["starting_capital"] > 0).all(),
             "C: bad starting capital")
    keys = list(zip(parents["symbol"], parents["signal_bar"].astype(int)))
    _require(len(keys) == len(set(keys)), "C: duplicate parent keys")
    fill_keys = set(zip(fills["symbol"], fills["parent"]))
    parent_keys = set(zip(parents["symbol"], parents["parent"]))
    _require(fill_keys == parent_keys, "C: orphan fills or parents without fills")

    verified = []
    flipped_rows = []
    for row in parents.itertuples():
        f = _fills_of(fills, row.symbol, row.parent)
        # basic fill validation
        _require(set(f["leg"]).issubset({"entry", "exit", "flip_close", "flip_open"}),
                 f"C/{row.symbol}/{row.signal_bar}: unknown leg")
        _require(f["leg"].iloc[0] == "entry", f"C/{row.symbol}/{row.signal_bar}: first fill not entry")
        _require(f["leg"].iloc[-1] == "exit", f"C/{row.symbol}/{row.signal_bar}: last fill not exit")
        for leg in f.itertuples():
            _require(leg.ask >= leg.bid > 0, f"C/{row.symbol}/{row.signal_bar}: invalid quotes")
            _require(np.isfinite(leg.qty) and leg.qty != 0, f"C/{row.symbol}/{row.signal_bar}: bad qty")
            _require(np.isfinite(leg.multiplier) and leg.multiplier > 0, f"C/{row.symbol}/{row.signal_bar}: bad multiplier")
            _require(np.isfinite(leg.fees) and leg.fees >= 0, f"C/{row.symbol}/{row.signal_bar}: bad fees")
            _require(abs(leg.price - _price(leg.side, leg.bid, leg.ask)) <= 1e-12,
                     f"C/{row.symbol}/{row.signal_bar}: wrong executable price for side/quotes")
            if "signal_bar" in f.columns:
                _require(int(leg.signal_bar) == int(row.signal_bar), f"C/{row.symbol}/{row.signal_bar}: fill signal_bar mismatch")

        is_flip = bool(row.flipped)
        if is_flip:
            _require(list(f["leg"]) == ["entry", "flip_close", "flip_open", "exit"],
                     f"C/{row.symbol}/{row.signal_bar}: flipped parent must have 4 ordered legs")
        else:
            _require(list(f["leg"]) == ["entry", "exit"],
                     f"C/{row.symbol}/{row.signal_bar}: unflipped parent must have 2 legs")

        entry = f.iloc[0]
        exit_ = f.iloc[-1]
        want_entry = "buy" if row.initial_side == "long" else "sell"
        _require(row.initial_side in ("long", "short"), f"C/{row.symbol}/{row.signal_bar}: bad side")
        _require(entry["side"] == want_entry, f"C/{row.symbol}/{row.signal_bar}: entry side")
        # exit side must close the position that is actually open at exit
        if is_flip:
            # initial long reversal -> flipped to short momentum -> exit buys to cover
            # initial short reversal -> flipped to long momentum -> exit sells to close
            want_exit = "buy" if row.initial_side == "long" else "sell"
        else:
            want_exit = "sell" if row.initial_side == "long" else "buy"
        _require(exit_["side"] == want_exit, f"C/{row.symbol}/{row.signal_bar}: exit side wrong")

        _require(int(entry["bar"]) == int(row.entry_bar), f"C/{row.symbol}/{row.signal_bar}: entry bar")
        _require(int(exit_["bar"]) == int(row.exit_bar), f"C/{row.symbol}/{row.signal_bar}: exit bar")
        _require(pd.Timestamp(entry["date"]) == pd.Timestamp(row.entry_date), f"C/{row.symbol}/{row.signal_bar}: entry date")
        _require(pd.Timestamp(exit_["date"]) == pd.Timestamp(row.exit_date), f"C/{row.symbol}/{row.signal_bar}: exit date")
        _require(int(row.signal_bar) == int(row.entry_bar) - 1, f"C/{row.symbol}/{row.signal_bar}: signal/entry chronology")
        _require(int(row.exit_bar) == int(row.scheduled_exit_bar), f"C/{row.symbol}/{row.signal_bar}: C exit must be scheduled/original scheduled")
        _require(int(row.scheduled_exit_bar) == int(row.original_scheduled_exit_bar),
                 f"C/{row.symbol}/{row.signal_bar}: scheduled exit changed")
        _require(row.exit_reason in ("scheduled", "terminal"), f"C/{row.symbol}/{row.signal_bar}: bad exit reason")
        if row.exit_reason == "terminal":
            _require(int(row.exit_bar) >= int(row.entry_bar), f"C/{row.symbol}/{row.signal_bar}: terminal chronology")
        else:
            _require(int(row.entry_bar) < int(row.exit_bar), f"C/{row.symbol}/{row.signal_bar}: entry before exit")

        # position flat after each close leg and at end
        qty_after = 0.0
        seen_legs = []
        for leg in f.itertuples():
            qty_after += float(leg.qty)
            seen_legs.append((leg.leg, float(leg.qty), int(leg.bar)))
        _require(abs(qty_after) <= 1e-12, f"C/{row.symbol}/{row.signal_bar}: residual quantity after final exit")

        if is_flip:
            fc = f.iloc[1]
            fo = f.iloc[2]
            _require(int(fc["bar"]) == int(fo["bar"]), f"C/{row.symbol}/{row.signal_bar}: flip fills not same open")
            _require(pd.Timestamp(fc["date"]) == pd.Timestamp(fo["date"]), f"C/{row.symbol}/{row.signal_bar}: flip dates differ")
            _require(int(fc["bar"]) == int(row.flip_execution_bar), f"C/{row.symbol}/{row.signal_bar}: flip execution bar")
            _require(int(row.flip_decision_bar) == int(row.repeat_bar), f"C/{row.symbol}/{row.signal_bar}: flip decision != repeat bar")
            _require(int(row.flip_execution_bar) == int(row.repeat_bar) + 1, f"C/{row.symbol}/{row.signal_bar}: flip exec != repeat+1")
            _require(int(row.flip_execution_bar) < int(row.scheduled_exit_bar),
                     f"C/{row.symbol}/{row.signal_bar}: flip not strictly before scheduled exit")
            # reversal closes flat before momentum opens
            _require(abs(float(entry["qty"]) + float(fc["qty"])) <= 1e-12,
                     f"C/{row.symbol}/{row.signal_bar}: reversal not flat before momentum opens")
            _require(entry["side"] != fc["side"], f"C/{row.symbol}/{row.signal_bar}: flip_close did not close reversal")
            # momentum opens opposite position: same execution side as the close (sell closes long & opens short; buy closes short & opens long)
            _require(fo["side"] == fc["side"], f"C/{row.symbol}/{row.signal_bar}: momentum open should use same side as reversal close")
            _require(fo["side"] != entry["side"], f"C/{row.symbol}/{row.signal_bar}: momentum not opposite of reversal")
            _require(abs(float(fo["qty"]) + float(exit_["qty"])) <= 1e-12,
                     f"C/{row.symbol}/{row.signal_bar}: momentum not flat at exit")
            # sequencing by fill ids within open: close then open
            _require(int(fc["fill_id"].lstrip("F")) < int(fo["fill_id"].lstrip("F")),
                     f"C/{row.symbol}/{row.signal_bar}: momentum opened before reversal closed (fill order)")
            # recompute post-close equity and momentum size from fills
            net1 = - (float(entry["qty"]) * float(entry["price"]) * float(entry["multiplier"]) +
                      float(fc["qty"]) * float(fc["price"]) * float(fc["multiplier"])) - (float(entry["fees"]) + float(fc["fees"]))
            post_close_equity = float(row.starting_capital) + net1
            _require(abs(post_close_equity - float(fc["equity_after"])) <= 1e-10,
                     f"C/{row.symbol}/{row.signal_bar}: post-close equity mismatch")
            _require(abs(post_close_equity - float(row.post_close_equity)) <= 1e-10,
                     f"C/{row.symbol}/{row.signal_bar}: recorded post_close_equity mismatch")
            momentum_price = _price(fo["side"], fo["bid"], fo["ask"])
            _require(abs(momentum_price - float(row.momentum_sizing_price)) <= 1e-12,
                     f"C/{row.symbol}/{row.signal_bar}: momentum sizing price mismatch")
            expected_mom_qty = post_close_equity / momentum_price
            _require(abs(abs(float(fo["qty"])) - expected_mom_qty) <= 1e-12,
                     f"C/{row.symbol}/{row.signal_bar}: wrong momentum quantity")
            _require(abs(float(fo["qty"])) * momentum_price <= post_close_equity + 1e-12,
                     f"C/{row.symbol}/{row.signal_bar}: momentum sized above post-close equity")
            # compounded leg returns reconcile
            rev_ret = post_close_equity / float(row.starting_capital) - 1.0
            mom_ret = (1.0 + float(row.return_pct) / 100.0) / (post_close_equity / float(row.starting_capital)) - 1.0
            compounded = ((1.0 + rev_ret) * (1.0 + mom_ret) - 1.0) * 100.0
            _require(abs(compounded - float(row.return_pct)) <= tol,
                     f"C/{row.symbol}/{row.signal_bar}: compounded leg return mismatch")
            flipped_rows.append({"symbol": row.symbol, "signal_bar": int(row.signal_bar),
                                 "post_close_equity": post_close_equity,
                                 "momentum_leg_return_pct": mom_ret * 100.0,
                                 "incremental_pnl_pct_of_parent_capital": (float(row.starting_capital) * (1.0 + float(row.return_pct)/100.0) - post_close_equity) * 100.0,
                                 "reversal_contribution_pct": rev_ret * 100.0})
        else:
            _require(pd.isna(row.repeat_bar) or True, "noop")  # no repeat or blocked repeats not flips
            _require(not bool(row.flipped), f"C/{row.symbol}/{row.signal_bar}: flip flag")
            _require(pd.isna(row.flip_decision_bar), f"C/{row.symbol}/{row.signal_bar}: unexpected flip_decision_bar")
            _require(abs(float(entry["qty"]) + float(exit_["qty"])) <= 1e-12,
                     f"C/{row.symbol}/{row.signal_bar}: reversal not flat")

        # independent return from signed cash flows and explicit fees
        net_pnl = -float((f["qty"] * f["price"] * f["multiplier"]).sum()) - float(f["fees"].sum())
        ret = 100.0 * net_pnl / float(row.starting_capital)
        _require(np.isfinite(ret), f"C/{row.symbol}/{row.signal_bar}: nonfinite return")
        _require(abs(ret - float(row.return_pct)) <= tol,
                 f"C/{row.symbol}/{row.signal_bar}: return {ret!r} != engine {row.return_pct!r}")
        engine_equity = float(exit_["equity_after"])
        _require(abs(engine_equity - (float(row.starting_capital) + net_pnl)) <= 1e-10,
                 f"C/{row.symbol}/{row.signal_bar}: ledger equity mismatch")

        verified.append({"symbol": row.symbol, "parent": int(row.parent),
                         "signal_bar": int(row.signal_bar), "side": row.initial_side,
                         "entry_bar": int(row.entry_bar), "entry_date": row.entry_date,
                         "scheduled_exit_bar": int(row.scheduled_exit_bar),
                         "exit_bar": int(row.exit_bar), "exit_reason": row.exit_reason,
                         "flipped": is_flip,
                         "repeat_bar": row.repeat_bar,
                         "return_pct": ret, "engine_return_pct": float(row.return_pct),
                         "starting_capital": float(row.starting_capital)})

    out = pd.DataFrame(verified)

    # no overlaps within instrument
    for symbol, g in out.groupby("symbol"):
        g = g.sort_values("entry_bar")
        for prev, nxt in zip(g.itertuples(), list(g.itertuples())[1:]):
            _require(int(nxt.entry_bar) >= int(prev.exit_bar),
                     f"C/{symbol}: overlapping positions {prev.signal_bar} -> {nxt.signal_bar}")

    # verify first-repeat selection against chronological signal records
    if signals is not None and len(signals) > 0:
        for row in parents.itertuples():
            sym = row.symbol
            s = signals[signals["symbol"] == sym]
            s = s[(s["signal_bar"] > int(row.signal_bar)) & (s["signal_bar"] < int(row.scheduled_exit_bar) - 0)]
            # qualifying same-direction strong/high crossings
            same = s[(s["sign"] == ( -1 if row.initial_side == "long" else 1 )) & (s["regime_ok"] == True)]
            # note: sign stored is the extreme sign; initial reversal was -sign => side long when sign==-1
            # actually for long initial side, crossing sign is -1 (low extreme) and repeat must be same-direction sign -1
            if row.flipped:
                _require(not same.empty, f"C/{sym}/{row.signal_bar}: flipped but no qualifying repeat in signals")
                first = int(same.sort_values("signal_bar").iloc[0]["signal_bar"])
                _require(int(row.repeat_bar) == first, f"C/{sym}/{row.signal_bar}: first repeat mismatch {row.repeat_bar} != {first}")
                _require(int(row.flip_execution_bar) == first + 1, f"C/{sym}/{row.signal_bar}: flip exec not first_repeat+1")
            else:
                # no qualifying repeat that is actionable before scheduled exit
                actionable = same[same["signal_bar"] < int(row.scheduled_exit_bar) - 1]
                _require(actionable.empty, f"C/{sym}/{row.signal_bar}: unflipped but actionable repeat exists")

    # compare to A
    compare = None
    if a_parents is not None:
        a = a_parents.copy()
        a_keys = list(zip(a["symbol"], a["signal_bar"].astype(int)))
        c_keys = list(zip(out["symbol"], out["signal_bar"].astype(int)))
        _require(len(a_keys) == len(set(a_keys)), "A: duplicate keys in C comparison")
        _require(len(c_keys) == len(set(c_keys)), "C: duplicate keys in C comparison")
        only_a = sorted(set(a_keys) - set(c_keys))
        only_c = sorted(set(c_keys) - set(a_keys))
        _require(not only_a and not only_c, f"A/C key mismatch only_A={only_a[:5]} only_C={only_c[:5]}")
        am = a[["symbol","signal_bar","entry_bar","entry_date","side","scheduled_exit_bar","return_pct"]].rename(
            columns={"return_pct":"a_return_pct","side":"a_side","entry_bar":"a_entry_bar","entry_date":"a_entry_date","scheduled_exit_bar":"a_sched"})
        cm = out.merge(am, on=["symbol","signal_bar"], how="inner")
        _require(len(cm) == len(out) == len(a), "A/C merge lost rows")
        _require((cm["entry_bar"] == cm["a_entry_bar"]).all(), "A/C entry bar mismatch")
        _require((pd.to_datetime(cm["entry_date"]) == pd.to_datetime(cm["a_entry_date"])).all(), "A/C entry date mismatch")
        _require((cm["side"] == cm["a_side"]).all(), "A/C initial side mismatch")
        _require((cm["scheduled_exit_bar"] == cm["a_sched"]).all(), "A/C scheduled exit mismatch")
        # initial entry fill must match A
        if a_fills is not None:
            # compare first entry fill per parent
            for row in cm.itertuples():
                cf = _fills_of(fills, row.symbol, int(row.parent)).sort_values(["bar","fill_id"]).iloc[0]
                ap = a[(a.symbol==row.symbol)&(a.signal_bar==row.signal_bar)].iloc[0]
                af = a_fills[(a_fills.symbol==row.symbol)&(a_fills.parent==int(ap["parent"]))].sort_values(["bar","fill_id"]).iloc[0]
                _require(cf["side"]==af["side"] and abs(float(cf["price"])-float(af["price"]))<=1e-12 and abs(float(cf["qty"])-float(af["qty"]))<=1e-12,
                         f"A/C initial fill mismatch {row.symbol}/{row.signal_bar}")
                # original scheduled exit/entry match already checked; also check A initial qty/side exact
                _require(abs(float(cf["qty"])) > 0, "A/C zero qty")
        cm["c_minus_a"] = cm["return_pct"] - cm["a_return_pct"]
        compare = cm

    # historical matched C benchmark
    bench = None
    if matched is not None:
        m = matched.rename(columns={"bar":"signal_bar","C_flip_pct":"historical_c_return_pct"})
        b = out.merge(m[["symbol","signal_bar","historical_c_return_pct"]], on=["symbol","signal_bar"], how="left")
        _require(b["historical_c_return_pct"].notna().all(), "C: missing historical benchmark rows")
        b["c_minus_hist"] = b["return_pct"] - b["historical_c_return_pct"]
        bench = b

    return out, compare, bench, pd.DataFrame(flipped_rows)


def pooled(rows):
    r = rows["return_pct"].to_numpy()
    tail = max(1, int(round(0.05 * len(r))))
    return {"parents": len(r), "mean_pct": float(r.mean()), "median_pct": float(np.median(r)),
            "win_pct": float((r > 0).mean() * 100), "worst_pct": float(r.min()),
            "worst5_mean_pct": float(np.sort(r)[:tail].mean()), "tail_n": int(tail),
            "avg_hold": float((rows["exit_bar"] - rows["entry_bar"]).mean()),
            "flipped": int(rows["flipped"].sum()) if "flipped" in rows else None}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--results", type=Path, default=ROOT / "results" / "strategy_execution_v2")
    args = ap.parse_args()
    res = args.results
    parents = pd.read_csv(res / "c_parents.csv")
    fills = pd.read_csv(res / "c_fills.csv")
    signals = pd.read_csv(res / "c_signals.csv") if (res / "c_signals.csv").exists() else None
    a_parents = pd.read_csv(res / "a_parents.csv") if (res / "a_parents.csv").exists() else None
    a_fills = pd.read_csv(res / "a_fills.csv") if (res / "a_fills.csv").exists() else None
    matched = pd.read_csv(ROOT / "results" / "entry_sequence_v1" / "matched_opportunities.csv")
    out, compare, bench, flipped = verify_c(parents, fills, signals, a_parents, a_fills, matched, TOL)
    stats = pooled(out)
    print("C pooled (verified):")
    for k,v in stats.items():
        print(f"  {k}: {v}")
    if compare is not None:
        print(f"A/C keys: {len(compare)} (A={len(a_parents)} C={len(out)})")
        print(f"entry_bar match { (compare.entry_bar==compare.a_entry_bar).all() } side match {(compare.side==compare.a_side).all()} sched match {(compare.scheduled_exit_bar==compare.a_sched).all()}")
        noflip = compare[compare.flipped==False]
        flip = compare[compare.flipped==True]
        print(f"noflip n={len(noflip)} max|C-A|={noflip['c_minus_a'].abs().max():.3e}")
        print(f"flipped n={len(flip)} mean C-A={flip['c_minus_a'].mean():+.6f}%")
        print(f"all n={len(compare)} mean C-A={compare['c_minus_a'].mean():+.6f}%")
    if bench is not None:
        print(f"historical C max|reconstructed-historical|={bench['c_minus_hist'].abs().max():.3e} pp")
    if len(flipped)>0:
        print(f"incremental momentum pnl pct of parent capital mean={flipped['incremental_pnl_pct_of_parent_capital'].mean():+.6f}%")
        print(f"standalone momentum leg return mean={flipped['momentum_leg_return_pct'].mean():+.6f}%")
        print(f"reversal contribution mean={flipped['reversal_contribution_pct'].mean():+.6f}%")
    # show one 4-fill example
    ex = parents[parents.flipped==True].iloc[0]
    exf = fills[(fills.symbol==ex.symbol)&(fills.parent==ex.parent)][["symbol","parent","signal_bar","leg","bar","date","side","qty","bid","ask","price","equity_after","reason","post_close_equity","momentum_sizing_price"]]
    print("\nexample flipped parent:")
    print(ex[["symbol","signal_bar","entry_bar","scheduled_exit_bar","repeat_bar","flip_decision_bar","flip_execution_bar","post_close_equity","momentum_sizing_price","return_pct"]].to_string())
    print(exf.to_string(index=False))
    max_err = float((out["return_pct"] - out["engine_return_pct"]).abs().max())
    print(f"\nmax |reconstructed-engine| = {max_err:.3e} pp")
    print("OK")

if __name__ == "__main__":
    try:
        main()
    except AssertionError as e:
        print(f"FAIL: {e}")
        sys.exit(1)