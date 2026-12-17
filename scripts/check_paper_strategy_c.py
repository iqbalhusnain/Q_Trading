"""Strict independent checker for 3B/3B.1 paper Strategy C parity.

Compares paper engine outputs against verified reference ledgers.
Exits nonzero on ANY mandatory mismatch.
"""
from __future__ import annotations

import argparse
import json
import math
import sys
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]


def fail(msg: str, report: dict | None = None):
    print("FAIL:", msg)
    if report is not None:
        print(json.dumps(report, indent=2, default=str))
    raise SystemExit(1)


def is_bad_number_series(s: pd.Series) -> pd.Series:
    v = pd.to_numeric(s, errors='coerce')
    return ~np.isfinite(v.to_numpy(dtype=float))


def require_columns(df: pd.DataFrame, cols: list[str], name: str, problems: list[str]):
    missing = [c for c in cols if c not in df.columns]
    if missing:
        problems.append(f"{name} missing required columns: {missing}")


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument('--out-dir', default=str(ROOT / 'results' / 'paper_trading_3b'))
    ap.add_argument('--ref-dir', default=str(ROOT / 'results' / 'strategy_execution_v2'))
    ap.add_argument('--report-name', default='paper_c_parity_report.json')
    args = ap.parse_args(argv)

    out = Path(args.out_dir)
    ref = Path(args.ref_dir)
    p = pd.read_csv(out / 'paper_c_parents.csv')
    f = pd.read_csv(out / 'paper_c_fills.csv')
    rp = pd.read_csv(ref / 'c_parents.csv')
    rf = pd.read_csv(ref / 'c_fills.csv')

    problems: list[str] = []
    report: dict = {}

    parent_req = ['symbol','parent','signal_bar','entry_bar','scheduled_exit_bar','exit_bar','initial_side','flipped','return_pct','side','repeat_bar','flip_execution_bar','post_close_equity','momentum_sizing_price']
    fill_req = ['symbol','parent','signal_bar','leg','fill_id','order_id','bar','date','side','qty','bid','ask','price','cash_after','equity_after','reason','post_close_equity','momentum_sizing_price']
    require_columns(p, parent_req, 'paper_parents', problems)
    require_columns(rp, parent_req, 'ref_parents', problems)
    require_columns(f, fill_req, 'paper_fills', problems)
    require_columns(rf, fill_req, 'ref_fills', problems)
    if problems:
        report['problems'] = problems
        fail('missing required columns', report)

    # nonfinite checks
    for name, df, cols in [
        ('paper_parents', p, ['signal_bar','entry_bar','scheduled_exit_bar','exit_bar','return_pct','parent']),
        ('ref_parents', rp, ['signal_bar','entry_bar','scheduled_exit_bar','exit_bar','return_pct','parent']),
        ('paper_fills', f, ['signal_bar','bar','qty','bid','ask','price','cash_after','equity_after']),
        ('ref_fills', rf, ['signal_bar','bar','qty','bid','ask','price','cash_after','equity_after']),
    ]:
        for c in cols:
            if c in df.columns and bool(is_bad_number_series(df[c]).any()):
                problems.append(f'{name}.{c} contains NaN/inf/non-numeric')

    # uniqueness
    p_keys = list(zip(p.symbol.astype(str), p.signal_bar.astype(int)))
    r_keys = list(zip(rp.symbol.astype(str), rp.signal_bar.astype(int)))
    if len(p_keys) != len(set(p_keys)): problems.append('paper parent keys not unique')
    if len(r_keys) != len(set(r_keys)): problems.append('ref parent keys not unique')

    f_keys = list(zip(f.symbol.astype(str), f.signal_bar.astype(int), f.leg.astype(str), f.bar.astype(int), f.side.astype(str), f.order_id.astype(str)))
    rf_keys = list(zip(rf.symbol.astype(str), rf.signal_bar.astype(int), rf.leg.astype(str), rf.bar.astype(int), rf.side.astype(str), rf.order_id.astype(str)))
    if len(f_keys) != len(set(f_keys)): problems.append('paper fill keys not unique')
    if len(rf_keys) != len(set(rf_keys)): problems.append('ref fill keys not unique')

    # exact key agreement
    report['paper_parents'] = len(p)
    report['ref_parents'] = len(rp)
    report['paper_fills'] = len(f)
    report['ref_fills'] = len(rf)
    report['paper_flipped'] = int(p['flipped'].astype(bool).sum())
    report['ref_flipped'] = int(rp['flipped'].astype(bool).sum())
    report['paper_noflip'] = int((~p['flipped'].astype(bool)).sum())
    report['ref_noflip'] = int((~rp['flipped'].astype(bool)).sum())
    report['keys_match'] = (sorted(p_keys) == sorted(r_keys))
    report['fill_keys_match'] = (sorted(f_keys) == sorted(rf_keys))
    report['only_paper_keys'] = [list(x) for x in p_keys if x not in set(r_keys)][:20]
    report['only_ref_keys'] = [list(x) for x in r_keys if x not in set(p_keys)][:20]
    report['only_paper_fills'] = len([k for k in f_keys if k not in set(rf_keys)])
    report['only_ref_fills'] = len([k for k in rf_keys if k not in set(f_keys)])
    if not report['keys_match']: problems.append('parent keys mismatch')
    if not report['fill_keys_match']: problems.append('fill keys mismatch')

    # chronological fill ordering: exact row order must match reference
    paper_order = list(zip(f.symbol.astype(str), f.signal_bar.astype(int), f.leg.astype(str), f.bar.astype(int), f.side.astype(str), f.order_id.astype(str)))
    ref_order = list(zip(rf.symbol.astype(str), rf.signal_bar.astype(int), rf.leg.astype(str), rf.bar.astype(int), rf.side.astype(str), rf.order_id.astype(str)))
    report['fill_order_exact'] = (paper_order == ref_order)
    if not report['fill_order_exact']:
        problems.append('fill row order mismatch')
    # per-symbol chronological sanity
    for name, df in [('paper',f),('ref',rf)]:
        for sym, g in df.groupby('symbol', sort=False):
            if (g['bar'].astype(int).diff().fillna(0) < 0).any():
                problems.append(f'{name} fill bar goes backwards within symbol {sym}')
                break

    # merge parents
    m = rp.merge(p, on=['symbol','signal_bar'], how='outer', suffixes=('_ref','_paper'), indicator=True)
    report['merge_counts'] = {k:int(v) for k,v in m['_merge'].value_counts().to_dict().items()}
    both = m[m._merge=='both'].copy()
    if len(both) != len(rp) or len(both) != len(p):
        problems.append('parent merge not 1:1')

    checks = {}
    def exact(col, cast=float):
        a = both[col+'_ref'].astype(cast)
        b = both[col+'_paper'].astype(cast)
        ok = bool((a==b).all())
        checks[col+'_exact'] = ok
        if not ok:
            bad = both[a!=b][['symbol','signal_bar',col+'_ref',col+'_paper']].head(5)
            checks[col+'_mismatches'] = bad.to_dict('records')
            problems.append(f'parent field mismatch: {col}')
    def exact_str(col):
        a = both[col+'_ref'].astype(str)
        b = both[col+'_paper'].astype(str)
        ok = bool((a==b).all())
        checks[col+'_exact']=ok
        if not ok: problems.append(f'parent field mismatch: {col}')

    for col in ['entry_bar','scheduled_exit_bar','exit_bar','parent']:
        exact(col, float)
    exact_str('initial_side')
    exact_str('side')
    checks['flipped_exact'] = bool((both['flipped_ref'].astype(bool)==both['flipped_paper'].astype(bool)).all())
    if not checks['flipped_exact']: problems.append('parent field mismatch: flipped')

    both['ret_diff_pp'] = (both['return_pct_paper'].astype(float)-both['return_pct_ref'].astype(float)).abs()
    checks['max_return_diff_pp'] = float(both['ret_diff_pp'].max()) if len(both) else None
    checks['return_within_1e-8pp'] = bool((both['ret_diff_pp'] <= 1e-8).all()) if len(both) else False
    if not checks['return_within_1e-8pp']: problems.append('return diff exceeds tolerance')

    flipped = both[both['flipped_ref'].astype(bool)==True].copy()
    if len(flipped):
        for col in ['repeat_bar','flip_execution_bar']:
            ok = bool((flipped[col+'_ref'].astype(float)==flipped[col+'_paper'].astype(float)).all())
            checks[f'flipped_{col}_exact']=ok
            if not ok: problems.append(f'flipped {col} mismatch')
        for col in ['post_close_equity','momentum_sizing_price']:
            diff = (flipped[col+'_ref'].astype(float)-flipped[col+'_paper'].astype(float)).abs()
            checks[f'flipped_{col}_max_abs_diff']=float(diff.max())
            if float(diff.max()) > 1e-9: problems.append(f'flipped {col} numeric mismatch')
    else:
        problems.append('no flipped rows found')

    # fill merge
    fm = rf.merge(f, on=['symbol','signal_bar','leg','bar','side','order_id'], how='outer', suffixes=('_ref','_paper'), indicator=True)
    report['fill_merge_counts'] = {k:int(v) for k,v in fm['_merge'].value_counts().to_dict().items()}
    fb = fm[fm._merge=='both'].copy()
    if len(fb) != len(rf) or len(fb) != len(f):
        problems.append('fill merge not 1:1')
    fill_num = {}
    for col in ['qty','price','bid','ask','cash_after','equity_after']:
        diff = (fb[col+'_ref'].astype(float)-fb[col+'_paper'].astype(float)).abs()
        fill_num[col+'_max_abs_diff'] = float(diff.max()) if len(diff) else None
        tol = 1e-9
        if len(diff) and float(diff.max()) > tol:
            problems.append(f'fill numeric mismatch: {col}')
    # post_close/momentum sizing where present
    for col in ['post_close_equity','momentum_sizing_price']:
        a = pd.to_numeric(fb[col+'_ref'], errors='coerce')
        b = pd.to_numeric(fb[col+'_paper'], errors='coerce')
        # both nan ok
        both_nan = a.isna() & b.isna()
        diff = (a-b).abs()
        ok = bool(((diff <= 1e-9) | both_nan).all())
        fill_num[col+'_max_abs_diff'] = float(diff.fillna(0).max()) if len(diff) else None
        if not ok: problems.append(f'fill numeric mismatch: {col}')
    # direction consistency: side/bid/ask/price
    side_ok = True
    for _, row in f.iterrows():
        side = str(row['side'])
        bid = float(row['bid']); ask=float(row['ask']); price=float(row['price'])
        if side == 'buy' and abs(price-ask) > 1e-9: side_ok=False
        if side == 'sell' and abs(price-bid) > 1e-9: side_ok=False
        if ask < bid - 1e-9: side_ok=False
    fill_num['side_price_consistent'] = side_ok
    if not side_ok: problems.append('fill side/bid/ask/price inconsistency')

    report['checks'] = checks
    report['fill_numeric'] = fill_num
    report['problems'] = problems
    report['overall_pass'] = len(problems) == 0

    out.mkdir(parents=True, exist_ok=True)
    (out / args.report_name).write_text(json.dumps(report, indent=2, default=str))
    print(json.dumps({k:v for k,v in report.items() if k!='checks'}, indent=2, default=str))
    print('checks:', json.dumps(checks, indent=2, default=str))
    if problems:
        fail('parity mismatch: ' + '; '.join(problems[:10]), None)
    print('PASS')


if __name__ == '__main__':
    main()
