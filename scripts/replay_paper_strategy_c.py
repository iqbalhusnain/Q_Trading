"""Replay Strategy C through the production paper engine over full 28-symbol history.

Uses raw market data only. Reference ledgers are NOT used for decisions.
Outputs written under results/paper_trading_3b/.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

from mr_alpha import load_all, causal_percentile
from regime_alpha import tercile
from qtrading.paper.strategy_c import run_strategy_c_on_series

OUT = ROOT / "results" / "paper_trading_3b"


def build_rows(symbol: str, d: dict) -> list[dict]:
    # causal precomputation (past-only rolling) for speed; same formulas as verified reference
    er_t = tercile(causal_percentile(d["er"]))
    vol_t = tercile(causal_percentile(d["vol"]))
    z = d["z"]
    rows = []
    n = len(d["close"])
    for i in range(n):
        rows.append({
            "bar_index": i,
            "date": str(pd.Timestamp(d["dates"].iloc[i]).date()),
            "open": float(d["open"][i]),
            "high": float(d["high"][i]),
            "low": float(d["low"][i]),
            "close": float(d["close"][i]),
            "spread": float(d["spread"][i]),
            "z": float(z[i]) if np.isfinite(z[i]) else np.nan,
            "er": float(d["er"][i]) if np.isfinite(d["er"][i]) else np.nan,
            "vol": float(d["vol"][i]) if np.isfinite(d["vol"][i]) else np.nan,
            "er_t": int(er_t[i]) if np.isfinite(er_t[i]) else -1,
            "vol_t": int(vol_t[i]) if np.isfinite(vol_t[i]) else -1,
        })
    return rows


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    data = load_all()
    all_parents = []
    all_fills = []
    all_signals = []
    summary = []
    for symbol in sorted(data.keys()):
        d = data[symbol]
        rows = build_rows(symbol, d)
        eng = run_strategy_c_on_series(symbol, rows, initial_capital=1.0)
        parents = pd.DataFrame(eng.parents)
        fills = pd.DataFrame(eng.fills)
        signals = pd.DataFrame(eng.signals)
        if len(parents):
            all_parents.append(parents)
            all_fills.append(fills)
            if len(signals):
                all_signals.append(signals)
            summary.append({
                "symbol": symbol,
                "parents": len(parents),
                "flipped": int(parents["flipped"].sum()) if "flipped" in parents else 0,
                "noflip": int((~parents["flipped"]).sum()) if "flipped" in parents else len(parents),
                "fills": len(fills),
                "mean_return_pct": float(parents["return_pct"].mean()),
            })
            print(f"{symbol}: parents={len(parents)} flipped={int(parents['flipped'].sum())} fills={len(fills)}")
        else:
            summary.append({"symbol": symbol, "parents": 0, "flipped": 0, "noflip": 0, "fills": 0, "mean_return_pct": np.nan})
            print(f"{symbol}: parents=0")
    P = pd.concat(all_parents, ignore_index=True) if all_parents else pd.DataFrame()
    F = pd.concat(all_fills, ignore_index=True) if all_fills else pd.DataFrame()
    S = pd.concat(all_signals, ignore_index=True) if all_signals else pd.DataFrame()
    P.to_csv(OUT / "paper_c_parents.csv", index=False)
    F.to_csv(OUT / "paper_c_fills.csv", index=False)
    S.to_csv(OUT / "paper_c_signals.csv", index=False)
    pd.DataFrame(summary).to_csv(OUT / "paper_c_by_symbol.csv", index=False)
    totals = {
        "symbols": len(data),
        "parents": int(len(P)),
        "flipped": int(P["flipped"].sum()) if len(P) else 0,
        "noflip": int((~P["flipped"]).sum()) if len(P) else 0,
        "fills": int(len(F)),
        "mean_return_pct": float(P["return_pct"].mean()) if len(P) else None,
        "median_return_pct": float(P["return_pct"].median()) if len(P) else None,
        "win_rate_pct": float((P["return_pct"] > 0).mean() * 100) if len(P) else None,
        "worst_return_pct": float(P["return_pct"].min()) if len(P) else None,
        "avg_hold_bars": float((P["exit_bar"] - P["entry_bar"]).mean()) if len(P) else None,
    }
    (OUT / "paper_c_summary.json").write_text(json.dumps(totals, indent=2))
    print("TOTALS", json.dumps(totals, indent=2))
    print(f"saved to {OUT}")


if __name__ == "__main__":
    main()
