"""Regime-dependent mean reversion vs momentum on D1 (Phases 3-5).

Regimes (all causal, past-only percentile thresholds):
  * trend strength: Kaufman efficiency ratio (96), terciles of its trailing
    2,000-bar percentile;
  * volatility: 63-bar realized volatility, same percentile scheme;
  * trend direction: sign of the 96-bar MA slope;
  * structure: confirmed turning-point regime (k=12);
  * alignment: deviation (sign z) aligned with or opposed to the trend.

For every regime cell and horizon (1..40 bars) the script reports the Spearman
IC of z, direction-adjusted reversal/continuation returns, event counts and
bootstrap-adjusted significance. The controlled experiment (Phase 5) then
compares 12 strategy families on identical +-2 z crossing events with a fixed
20-bar hold, net of spread.

Outputs (results/regime_alpha_v1/): events.csv, regime_cells.csv,
families.csv, config.json.

Usage:
    python scripts/regime_alpha.py
"""
import json
import math
import sys
from pathlib import Path

import numpy as np
import pandas as pd
from scipy.stats import spearmanr
from statsmodels.stats.multitest import multipletests

sys.path.insert(0, str(Path(__file__).resolve().parent))
from mr_alpha import HORIZONS, PRIMARY_H, causal_percentile, forward_return, load_all

RESULTS = Path(__file__).resolve().parents[1] / "results" / "regime_alpha_v1"
CONFIG = {"z_window": 96, "er_window": 96, "vol_window": 63, "pct_window": 2000,
          "pct_min": 500, "entry_z": 2.0, "primary_h": PRIMARY_H,
          "horizons": HORIZONS, "hold_bars": 20, "tp_k": 12}


def tercile(pct):
    out = np.full(len(pct), -1)
    out[(pct >= 0) & (pct < 1 / 3)] = 0
    out[(pct >= 1 / 3) & (pct < 2 / 3)] = 1
    out[(pct >= 2 / 3) & (pct <= 1)] = 2
    return out


def build_panel(data):
    """Per-bar regime labels and event flags for every instrument."""
    panel = {}
    for symbol, d in data.items():
        z = d["z"]
        er_t = tercile(causal_percentile(d["er"]))
        vol_t = tercile(causal_percentile(d["vol"]))
        slope = pd.Series(d["close"]).rolling(96).apply(
            lambda x: np.polyfit(np.arange(len(x)), x, 1)[0], raw=True).to_numpy()
        direction = np.sign(slope)
        aligned = np.where(np.isfinite(z) & np.isfinite(direction) & (direction != 0),
                           np.sign(z) == direction, np.nan)
        down = np.zeros(len(z), bool)   # z crossing below -2
        up = np.zeros(len(z), bool)     # z crossing above +2
        for i in range(1, len(z)):
            if np.isfinite(z[i - 1]) and np.isfinite(z[i]):
                down[i] = z[i - 1] > -CONFIG["entry_z"] >= z[i]
                up[i] = z[i - 1] < CONFIG["entry_z"] <= z[i]
        panel[symbol] = {"down": down, "up": up, "er_t": er_t, "vol_t": vol_t,
                         "direction": direction,
                         "aligned": aligned, "regime": d["regime"],
                         "net_cost": d["spread"] / np.where(d["open"] > 0, d["open"], np.nan)}
    return panel


def event_returns(data, panel, hold=20):
    """Every +-2 crossing with its 20-bar executable return, direction-adjusted."""
    rows = []
    for symbol, d in data.items():
        p = panel[symbol]
        o = d["open"]
        n = len(o)
        for i in range(1, n - hold - 1):
            if not (p["down"][i] or p["up"][i]):
                continue
            sign = -1 if p["down"][i] else 1        # z extreme sign (down crossing: z<-2)
            entry, exit_ = o[i + 1], o[i + 1 + hold]
            if entry <= 0:
                continue
            gross = exit_ / entry - 1
            # bid/ask: a long pays the spread at entry (buy), a short at exit (cover)
            cost = p["net_cost"][i + 1] if sign < 0 else p["net_cost"][i + 1 + hold]
            rows.append({
                "symbol": symbol, "bar": i, "date": d["dates"].iloc[i],
                "signal_date": d["dates"].iloc[i],
                "entry_date": d["dates"].iloc[i + 1],
                "exit_date": d["dates"].iloc[i + 1 + hold],
                "extreme": "low" if sign < 0 else "high", "z": d["z"][i],
                "fwd20_pct": gross * 100,
                "reversal_pct": (-sign * gross - cost) * 100,
                "continuation_pct": (sign * gross - cost) * 100,
                "net_cost_pct": cost * 100,
                "er_t": p["er_t"][i], "vol_t": p["vol_t"][i],
                "aligned": p["aligned"][i], "tp_regime": p["regime"][i],
                "direction": p["direction"][i],
                "ma_state": float(np.sign(pd.Series(d["close"][:i + 1]).rolling(16).mean().iloc[-1]
                                          - pd.Series(d["close"][:i + 1]).rolling(64).mean().iloc[-1])),
            })
    return pd.DataFrame(rows)


def regime_cells(data, panel):
    """IC and event returns per 3x3 regime cell and horizon."""
    rows = []
    for symbol, d in data.items():
        p = panel[symbol]
        for h in HORIZONS:
            fwd = forward_return(d["open"], d["close"], h)
            base = np.isfinite(d["z"]) & np.isfinite(fwd)
            for tr in (0, 1, 2):
                for vt in (0, 1, 2):
                    m = base & (p["er_t"] == tr) & (p["vol_t"] == vt)
                    if m.sum() < 200:
                        continue
                    rows.append({"symbol": symbol, "horizon": h, "trend": tr, "vol": vt,
                                 "n": int(m.sum()),
                                 "ic": spearmanr(d["z"][m], fwd[m]).statistic})
    per = pd.DataFrame(rows)
    summ = (per.groupby(["trend", "vol", "horizon"])
              .agg(symbols=("symbol", "nunique"), bars=("n", "sum"),
                   mean_ic=("ic", "mean")).reset_index())
    # instrument bootstrap CI + BH per horizon
    ci_lo, ci_hi, p_vals = [], [], []
    rng = np.random.default_rng(7)
    for _, row in summ.iterrows():
        vals = per[(per["trend"] == row["trend"]) & (per["vol"] == row["vol"])
                   & (per["horizon"] == row["horizon"])]["ic"].dropna().to_numpy()
        boots = np.array([rng.choice(vals, len(vals)).mean() for _ in range(1000)]) \
            if len(vals) >= 6 else np.array([np.nan])
        ci_lo.append(np.nanquantile(boots, 0.025) if len(vals) >= 6 else np.nan)
        ci_hi.append(np.nanquantile(boots, 0.975) if len(vals) >= 6 else np.nan)
        p_vals.append(2 * min(np.nanmean(boots >= 0), np.nanmean(boots <= 0))
                      if len(vals) >= 6 else np.nan)
    summ["ci_low"], summ["ci_high"], summ["p_boot"] = ci_lo, ci_hi, p_vals
    summ["q_value"] = np.nan
    for h in HORIZONS:
        m = summ["horizon"] == h
        if m.any():
            summ.loc[m, "q_value"] = multipletests(summ.loc[m, "p_boot"].fillna(1),
                                                  method="fdr_bh")[1]
    return per, summ


def family_table(events):
    """Controlled experiment: 12 families on identical entry events, 20-bar hold."""
    fams = {
        "A_reversal_all": lambda e: e["extreme"].map({"low": 1, "high": -1}),
        "B_momentum_all": lambda e: e["extreme"].map({"low": -1, "high": 1}),
        "C_highvol_rev": lambda e: np.where(e["vol_t"] == 2, e["extreme"].map({"low": 1, "high": -1}), 0),
        "D_strongtrend_rev": lambda e: np.where(e["er_t"] == 2, e["extreme"].map({"low": 1, "high": -1}), 0),
        "E_strong_high_rev": lambda e: np.where((e["er_t"] == 2) & (e["vol_t"] == 2),
                                                e["extreme"].map({"low": 1, "high": -1}), 0),
        "F_weak_low_rev": lambda e: np.where((e["er_t"] == 0) & (e["vol_t"] == 0),
                                             e["extreme"].map({"low": 1, "high": -1}), 0),
        "G_strongtrend_mom": lambda e: np.where(e["er_t"] == 2, e["extreme"].map({"low": -1, "high": 1}), 0),
        "H_highvol_mom": lambda e: np.where(e["vol_t"] == 2, e["extreme"].map({"low": -1, "high": 1}), 0),
        "I_strong_high_mom": lambda e: np.where((e["er_t"] == 2) & (e["vol_t"] == 2),
                                                e["extreme"].map({"low": -1, "high": 1}), 0),
        "J_trend_aligned_mom": lambda e: np.where(e["aligned"] == 1,
                                                  e["extreme"].map({"low": -1, "high": 1}), 0),
        "K_trend_exhaustion_rev": lambda e: np.where(e["aligned"] == 1,
                                                     e["extreme"].map({"low": 1, "high": -1}), 0),
        "L_ma_momentum": lambda e: e["ma_state"].fillna(0),
    }
    rows = []
    for name, fn in fams.items():
        direction = fn(events)
        take = direction != 0
        gross = events["fwd20_pct"] / 100
        net = (direction * gross - events["net_cost_pct"] / 100)[take]
        per_inst = pd.DataFrame({"symbol": events.loc[take, "symbol"], "net": net}) \
            .groupby("symbol")["net"].mean()
        k = len(per_inst)
        t = per_inst.mean() / (per_inst.std(ddof=1) / math.sqrt(k)) if k > 2 and per_inst.std() > 0 else np.nan
        rows.append({"family": name, "events": int(take.sum()),
                     "instruments": int(events.loc[take, "symbol"].nunique()),
                     "mean_net_pct": net.mean() * 100 if len(net) else np.nan,
                     "median_net_pct": net.median() * 100 if len(net) else np.nan,
                     "win_rate_pct": (net > 0).mean() * 100 if len(net) else np.nan,
                     "mean_gross_pct": (direction * gross)[take].mean() * 100,
                     "cost_pct": events.loc[take, "net_cost_pct"].mean(),
                     "cross_instrument_t": t,
                     "instruments_positive": int((per_inst > 0).sum())})
    fam = pd.DataFrame(rows).sort_values("mean_net_pct", ascending=False)
    p = fam["cross_instrument_t"].apply(
        lambda t: 2 * (1 - __import__("scipy.stats", fromlist=["t"]).t.cdf(abs(t), 27)) if np.isfinite(t) else np.nan)
    fam["p_value"] = p
    fam["q_value"] = multipletests(fam["p_value"].fillna(1.0), method="fdr_bh")[1]
    return fam


def main():
    data = load_all()
    panel = build_panel(data)
    events = event_returns(data, panel)
    per_cell, cells = regime_cells(data, panel)
    families = family_table(events)

    RESULTS.mkdir(parents=True, exist_ok=True)
    events.drop(columns=["date"]).to_csv(RESULTS / "events.csv", index=False)
    cells.to_csv(RESULTS / "regime_cells.csv", index=False)
    families.to_csv(RESULTS / "families.csv", index=False)
    (RESULTS / "config.json").write_text(json.dumps(CONFIG, indent=2))

    pd.set_option("display.width", 200)
    print(f"events: {len(events)} (+-2 crossings), instruments {events['symbol'].nunique()}\n")
    print("=== regime matrix IC at the primary horizon (20 bars) ===")
    m20 = cells[cells["horizon"] == PRIMARY_H].pivot(index="trend", columns="vol",
                                                     values="mean_ic").round(3)
    print(m20.rename(index={0: "weak", 1: "medium", 2: "strong"},
                     columns={0: "low vol", 1: "med vol", 2: "high vol"}).to_string())
    print("\ncell detail h=20 (q from instrument bootstrap, BH per horizon):")
    print(cells[cells["horizon"] == PRIMARY_H].round(3).to_string(index=False))

    print("\n=== reversal vs continuation event returns by extreme (net, 20 bars) ===")
    print(events.groupby("extreme")[["reversal_pct", "continuation_pct", "net_cost_pct"]]
          .mean().round(3).to_string())

    print("\n=== controlled families (identical +-2 events, fixed 20-bar hold, net) ===")
    print(families.round(3).to_string(index=False))
    print(f"\nsaved to {RESULTS}")


if __name__ == "__main__":
    main()
