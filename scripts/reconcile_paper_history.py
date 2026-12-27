"""Post-run reconciliation only. Never imported by the production replay."""
import argparse
from collections import defaultdict
import csv
import json
from pathlib import Path
import shutil
import subprocess
import sys
import time
import xml.etree.ElementTree as ET

import numpy as np
import pandas as pd

from demo_paper_portfolio import LEDGER_TABLES, compare_ledgers, extract_ledger
from replay_paper_account import CHECKS, ROOT, RUN

TOL = 1e-6
REF = ROOT / "results/portfolio_2c"
EXEC = ROOT / "results/strategy_execution_v2"


def read(path):
    with path.open(encoding="utf-8-sig", newline="") as stream:
        return list(csv.DictReader(stream))


def write(path, rows):
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=rows[0])
        writer.writeheader()
        writer.writerows(rows)


def status(ok):
    return "PASS" if ok else "FAIL"


def verify(db):
    start = time.perf_counter()
    proc = subprocess.run([sys.executable, str(ROOT / "scripts/check_paper_account.py"),
                           "--account-run-id", RUN, "--db", str(db)], capture_output=True, text=True)
    if not proc.stdout:
        raise RuntimeError(proc.stderr)
    return dict(json.loads(proc.stdout), seconds=time.perf_counter() - start, exit_code=proc.returncode)


def num(value):
    return int(float(value)) if value not in (None, "") else None


def parent_key(r):
    return r["symbol"], int(r.get("parent", r.get("parent_id")))


def leg(row):
    return json.loads(row["payload_json"])["meta"]["leg"]


def parents(ledger):
    frozen = read(EXEC / "c_parents.csv")
    reference = {parent_key(p): p for p in frozen}
    current = {parent_key(p): p for p in ledger["parents"]}
    if len(frozen) != len(reference) or len(current) != len(ledger["parents"]):
        raise ValueError("duplicate parent key")
    states = {r["symbol"]: json.loads(r["state_json"]) for r in ledger["states"]}
    rows = []
    for key in sorted(reference.keys() | current.keys()):
        s, pid = key
        truth, p = reference.get(key, {}), current.get(key, {})
        dates = states[s]["buffers"]["dates"]
        entry = p.get("entry_bar")
        flip = p.get("flip_execution_bar")
        exit_bar = p.get("exit_bar")
        actual = dict(signal_bar=entry - 1 if entry is not None else None, entry_bar=entry,
                      scheduled_exit_bar=entry + 20 if entry is not None else None,
                      flip_decision_bar=flip - 1 if flip is not None else None,
                      flip_execution_bar=flip, exit_bar=exit_bar)
        differences = [k for k, v in actual.items() if v != num(truth.get(k))]
        if not truth or not p:
            differences.append("key")
        else:
            for field, idx in (("entry_date", entry), ("signal_date", entry - 1),
                               ("exit_date", exit_bar), ("repeat_date", flip - 1 if flip else None)):
                if (dates[idx] if idx is not None else "") != truth[field]:
                    differences.append(field)
            if p["side"] != truth["initial_side"] or (flip is not None) != (truth["flipped"] == "True"):
                differences.append("side/flip")
            if flip and flip - 1 != num(truth["repeat_bar"]):
                differences.append("repeat_bar")
        rows.append(dict(symbol=s, parent=pid, **actual, mismatches="|".join(differences),
                         status=status(not differences)))
    return rows


def report_values(positions, marks, rates):
    unreal = gross = 0.
    for s, (qty, avg) in positions.items():
        price = marks[s]["bid" if qty > 0 else "ask"]
        unreal += qty * (price - avg) * rates[s]
        gross += abs(qty) * price * rates[s]
    return unreal, gross


def fill_views(ledger):
    """Retrospective 2C close-mark view for each intermediate position set."""
    by_date = defaultdict(list)
    for f in ledger["fills"]:
        by_date[f["execution_ts_utc"][:10]].append(f)
    holdings, latest, sleeves = {}, {}, {}
    for session in ledger["session_inputs"]:
        day = json.loads(session["inputs_json"])
        date = session["trading_date"]
        latest.update(day["closes"])
        if date not in by_date:
            continue
        marks = day["decision_marks"]
        rates = {s: m["quote_to_usd_rate"] for s, m in marks.items()}
        end_rates = {}
        for s in marks:
            fx = marks[s]["fx_source"]
            src = fx["source_symbol"]
            price = 1 if src == "USD" else latest[src]["bid"]
            end_rates[s] = 1 / price if fx["direction"] == "inverse" else price
        snapshot = None
        for f in by_date[date]:
            s, pid = parent_key(f)
            kind = leg(f)
            qty = f["qty"] * f["multiplier"]
            opening = kind in ("entry", "flip_open")
            if opening:
                if snapshot is None:
                    snapshot = f["cash_after_usd"] + report_values(holdings, marks, rates)[0]
                holdings[s] = (qty, f["price"])
                if kind == "entry":
                    sleeves[s, pid] = abs(qty) * f["price"] * rates[s]
            else:
                del holdings[s]
                sleeves[s, pid] += f["realized_pnl_usd"] - f["fees_usd"]
            unreal, gross = report_values(holdings, latest, end_rates)
            _, dec = report_values(holdings, marks, rates)
            op = day["opens"][s]
            yield f, dict(qty=qty, price=f["price"], bid=op["bid"], ask=op["ask"],
                          fee_usd=f["fees_usd"], fx_rate_quote_to_usd=f["quote_to_usd_rate"],
                          fx_source_close=f["fx_source_price"], realized_usd=f["realized_pnl_usd"],
                          realized_quote=f["realized_pnl_usd"] / rates[s], cash_after=f["cash_after_usd"],
                          unrealized_after=unreal, equity_after=f["cash_after_usd"] + unreal,
                          gross_exposure_usd=gross, gross_exposure_decision_usd=dec,
                          gross_for_cap_usd=dec if opening else gross, position_qty_after=qty if opening else 0.,
                          equity_snapshot_used=snapshot if opening else None,
                          sleeve_value_usd_after=sleeves[s, pid],
                          gross_notional_usd=abs(qty) * f["price"] * rates[s])


def fills(ledger):
    frozen = read(REF / "c_fills_usd.csv")
    executions = read(EXEC / "c_fills.csv")
    by_key = {(*parent_key(x), x["leg"]): x for x in executions}
    if len(executions) != len(by_key) or len(frozen) != len(executions):
        raise ValueError("reference ledger coverage")
    # Isolate the original execution price from pandas' 2C CSV parse.
    parsed = pd.read_csv(EXEC / "c_fills.csv")
    prices = {(r.symbol, r.parent, r.leg): r.price for r in parsed.itertuples()}
    units = {}
    result = []
    for i, ((f, view), ref) in enumerate(zip(fill_views(ledger), frozen, strict=True)):
        s, pid = parent_key(f)
        kind = leg(f)
        v2 = by_key.get((s, pid, kind), {})
        mismatches = []
        for name, value in dict(symbol=s, parent=str(pid), leg=kind, date=f["execution_ts_utc"][:10],
                                side=f["side"], bar=str(f["bar"])).items():
            if ref[name] != value or v2.get(name) != value:
                mismatches.append(name)
        for name, value in dict(fx_source=f["fx_source_symbol"], fx_direction=f["fx_direction"],
                                fx_source_date=f["fx_source_ts"]).items():
            if ref[name] != value:
                mismatches.append(name)
        for name in ("price", "bid", "ask"):
            if not v2 or abs(view[name] - float(v2[name])) > 1e-12:
                mismatches.append("v2_" + name)
        if v2 and float(v2["price"]) != f["price"]:
            mismatches.append("raw_execution_price")
        if prices.get((s, pid, kind)) != float(ref["price"]):
            mismatches.append("2c_price_parse")
        if not v2 or ref["signal_bar"] != v2["signal_bar"]:
            mismatches.append("signal_bar")
        # Independently recover the v2 one-unit-capital sleeve in quote units.
        px = f["price"]
        sign = 1 if f["side"] == "buy" else -1
        key = s, pid
        if kind in ("entry", "flip_open"):
            capital = 1.0 if kind == "entry" else units[key][2]
            unit_qty = sign * capital / px
            units[key] = unit_qty, px, capital
        else:
            prior, avg, capital = units[key]
            unit_qty = -prior
            units[key] = 0, 0, capital + prior * (px - avg)
        unit_error = abs(unit_qty - float(v2["qty"])) if v2 else float("inf")
        if not unit_error <= 1e-12:
            mismatches.append("unit_qty")
        errors = {}
        for name, value in view.items():
            if value is None:
                if ref[name]:
                    mismatches.append(name)
                continue
            target = float(ref[name])
            if name in ("qty", "position_qty_after"):
                target *= float(ref["multiplier"])
            err = abs(value - target)
            errors[name] = err
            if not err <= (1e-12 if name in ("bid", "ask", "price", "fx_rate_quote_to_usd") else TOL):
                mismatches.append(name)
        result.append(dict(sequence=i+1, date=f["execution_ts_utc"][:10], symbol=s, parent=pid, leg=kind,
                           bar=f["bar"], side=f["side"], fill_id=f["fill_id"], reference_id=ref["fill_id"],
                           economic_qty=view["qty"], qty_error=errors["qty"], unit_qty_error=unit_error,
                           price_error=errors["price"],
                           fx_error=errors["fx_rate_quote_to_usd"], realized_error=errors["realized_usd"],
                           cash_error=errors["cash_after"], close_view_equity_error=errors["equity_after"],
                           max_usd_error=max(value for field, value in errors.items()
                                             if field not in ("qty", "position_qty_after", "bid", "ask", "price",
                                                              "fx_rate_quote_to_usd", "fx_source_close", "realized_quote")),
                           max_error=max(errors.values()), mismatches="|".join(mismatches),
                           status=status(not mismatches)))
    return result


def daily(ledger):
    result = []
    for r, ref in zip(ledger["daily"], read(REF / "c_daily.csv"), strict=True):
        values = dict(r, **json.loads(r["payload_json"]), unrealized_usd=r["unrealized_pnl_usd"])
        errors = {k + "_error": abs(values[k] - float(ref[k])) for k in
                  ("cash_usd", "equity_usd", "unrealized_usd", "gross_exposure_usd", "net_exposure_usd")}
        ok = (r["trading_date"] == ref["date"] and values["n_positions"] == int(ref["n_positions"])
              and all(x <= TOL for x in errors.values()))
        result.append(dict(date=r["trading_date"], equity_usd=r["equity_usd"],
                           reference_equity_usd=ref["equity_usd"], **errors, status=status(ok)))
    return result


def metrics(ledger):
    eq = np.array([r["equity_usd"] for r in ledger["daily"]])
    peak = np.maximum.accumulate(eq)
    r = eq[1:] / eq[:-1] - 1
    values = dict(start_equity_usd=eq[0], ending_equity_usd=eq[-1], net_profit_usd=eq[-1]-eq[0],
                  cagr=(eq[-1]/eq[0])**(252/len(r))-1, max_drawdown_usd=min(eq-peak),
                  max_drawdown_pct=min((eq-peak)/peak), daily_es95_pct=r[r <= np.quantile(r, .05)].mean(),
                  n_fills=len(ledger["fills"]), n_skipped=len(ledger["incidents"]),
                  calendar_days=len(eq), return_days=len(r))
    ref = next(r for r in read(REF / "summary.csv") if r["strategy"] == "C")
    return [dict(metric=k, actual=v, expected=ref[k], absolute_error=abs(v-float(ref[k])),
                 status=status(abs(v-float(ref[k])) <= (TOL if k.endswith("usd") else 1e-12)))
            for k, v in values.items()]


def chart(rows, out):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    import matplotlib.ticker as ticker
    from datetime import date
    x = [date.fromisoformat(r["date"]) for r in rows]
    y = np.array([r["equity_usd"] for r in rows])
    peak = np.maximum.accumulate(y)
    dd = (y / peak - 1) * 100
    fig, (ax, lower) = plt.subplots(2, 1, figsize=(12, 6), sharex=True,
                                     gridspec_kw={"height_ratios": [3, 1]})
    fig.subplots_adjust(left=.11, right=.95, top=.82, bottom=.12, hspace=.15)
    fig.text(.11, .92, "Strategy C   /   Historical paper account", fontsize=19, weight="bold", color="#152d45")
    fig.text(.11, .865, f"{len(x):,} daily observations   |   {x[0]} to {x[-1]}   |   "
             f"Ending equity  USD {y[-1]:,.2f}", color="#456177")
    ax.plot(x, y, color="#006f77", lw=1.35, label="SQLite replay")
    ax.plot(x, [float(r["reference_equity_usd"]) for r in rows], linestyle="none", marker="o",
            markevery=500, ms=4, markerfacecolor="white", color="#22456d", label="Frozen 2C sample")
    ax.legend(loc="upper left", frameon=False)
    ax.yaxis.set_major_formatter(ticker.StrMethodFormatter("{x:,.0f}"))
    ax.set_ylabel("Equity (USD)")
    lower.fill_between(x, dd, 0, color="#b74b33", alpha=.72)
    lower.set_ylabel("Drawdown (%)")
    for panel in (ax, lower):
        panel.spines[:].set_visible(False)
        panel.grid(axis="y", color="#dfe6eb")
        panel.tick_params(length=0, pad=7, colors="#314e62")
        panel.set_axisbelow(True)
        panel.margins(x=0)
    fig.savefig(out / "equity_curve.png", dpi=145)
    plt.close(fig)


def tests(work):
    stats = {}
    for name in ("targeted", "full"):
        xml = work / (name + ".xml")
        if xml.exists():
            cases = ET.parse(xml).findall(".//testcase")
            stats[name] = dict(total=len(cases), passed=sum(
                not any(c.find(t) is not None for t in ("failure", "error", "skipped")) for c in cases))
    if (work / "corruption.csv").exists():
        records = read(work / "corruption.csv")
        stats["corruption"] = dict(total=len(records), passed=sum(
            r["status"] == "PASS" and int(r["exit_code"]) != 0 for r in records))
    return stats


def reconcile(work, out):
    out.mkdir(parents=True, exist_ok=True)
    names = ("uninterrupted", "restart")
    paths = [work / (name + ".db") for name in names]
    runtime = {name: json.loads((work / (name + ".json")).read_text()) for name in names}
    for name in names:
        if "sqlite_bytes" not in runtime[name]:
            raise RuntimeError(f"{name} incomplete")
    checks = {name: verify(db) for name, db in zip(names, paths)}
    (out / "independent_verification.json").write_text(json.dumps(checks, indent=2) + "\n")
    left, right = [extract_ledger(db, RUN) for db in paths]
    mismatches, diff = compare_ledgers(left, right)
    restart_rows = []
    for section, table in LEDGER_TABLES.items():
        errors = [r for r in mismatches if r["section"] == section and r["status"] == "FAIL"]
        restart_rows.append(dict(table=table, uninterrupted=len(left[section]), restarted=len(right[section]),
                                 mismatches=len(errors), status=status(not errors)))
    write(out / "restart_reconciliation.csv", restart_rows)
    del right
    shutil.copyfile(work / "uninterrupted.quality.csv", out / "data_quality_summary.csv")
    details = {"parent_reconciliation": parents(left), "fill_reconciliation": fills(left),
               "daily_reconciliation": daily(left), "historical_summary": metrics(left)}
    for key, rows in details.items():
        write(out / (key + ".csv"), rows)
        failures = [r for r in rows if r["status"] != "PASS"]
        if failures:
            print(key, "mismatches", len(failures), "first", failures[0])
    chart(details["daily_reconciliation"], out)
    write(out / "performance_metrics.csv", [
        dict(run=name, replay_seconds=r["seconds"], peak_rss_bytes=r["peak_rss_bytes"],
             sqlite_bytes=r["sqlite_bytes"], verification_seconds=checks[name]["seconds"])
        for name, r in runtime.items()])
    counts = tests(work)
    flags = {k: all(r["status"] == "PASS" for r in v) and bool(v) for k, v in details.items()}
    flags.update(independent=all(r["exit_code"] == 0 and r["status"] == "PASS" for r in checks.values()),
                 checkpoints=set(runtime["restart"]["checkpoints"]) == CHECKS,
                 restart=all(r["status"] == "PASS" for r in mismatches),
                 tests=len(counts) == 3 and all(t["total"] == t["passed"] > 0 for t in counts.values()))
    dr = details["daily_reconciliation"]
    fm = details["fill_reconciliation"]
    reference = read(EXEC / "c_parents.csv")
    flipped = sum(p["flip_execution_bar"] is not None for p in left["parents"])
    flags["coverage"] = (len(left["instruments"]) == len(read(out / "data_quality_summary.csv")) and
                         len(left["parents"]) == len(reference) and
                         flipped == sum(p["flipped"] == "True" for p in reference) and
                         all(p["state"] == "CLOSED" for p in left["parents"]) and
                         all(p["quantity"] == 0 for p in left["positions"]))
    summary = dict(status=status(all(flags.values())), checks=flags, tests=counts,
                   instruments=len(left["instruments"]), parents=len(left["parents"]), flipped=flipped,
                   no_flip=len(left["parents"]) - flipped, fills=len(fm), daily=len(dr),
                   skipped=len(left["incidents"]), returns=len(dr)-1, ending_equity_usd=dr[-1]["equity_usd"],
                   max_daily_errors={k: max(d[k] for d in dr) for k in dr[0] if k.endswith("_error")},
                   max_fill_error=max(f["max_error"] for f in fm),
                   max_fill_usd_error=max(f["max_usd_error"] for f in fm),
                   max_economic_qty_error=max(f["qty_error"] for f in fm),
                   max_unit_qty_error=max(f["unit_qty_error"] for f in fm),
                   csv_price_rounding_count=sum(f["price_error"] != 0 for f in fm),
                   restart_max_usd=diff,
                   checkpoints=runtime["restart"]["checkpoints"], tolerance_usd=TOL)
    (out / "acceptance_summary.json").write_text(json.dumps(summary, indent=2) + "\n")
    print(json.dumps(summary, indent=2))
    return int(not all(flags.values()))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--work-dir", type=Path, required=True)
    parser.add_argument("--output-dir", type=Path, default=ROOT / "results/paper_trading_3c4")
    args = parser.parse_args()
    raise SystemExit(reconcile(args.work_dir, args.output_dir))
