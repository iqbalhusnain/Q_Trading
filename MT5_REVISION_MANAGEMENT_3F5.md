# Strategy C revision management | 31 December 2026

**Operator review only.** The existing revision policy and global readiness
requirements remain in force. This analysis has no authority to release a
hold, replace an accepted observation, change a research series or activate
an account. No production code or execution permissions changed.

## Dependency audit

Paths below are relative to `src/qtrading/paper` unless indicated. The
three contexts are historical replay, flat initialization and prospective
runtime. An observation that is harmless to one context can affect another.

| Input | Reader and downstream effects |
|---|---|
| D1 open | `market_data/market_cache.py` functions `_price`, `_daily`, `_aggregate`, `refresh` require a positive successor open and compare snapshots and the first minute open. `runtime/bridge.py:deliver` obtains a reference open. `runtime/engine.py:Runtime.opening` uses it for reference price, difference and slippage. A valid reference alone cannot execute. `history.py:Calendar.opening` uses it as the historical bid. |
| D1 high and low | `_price` checks OHLC consistency. `_aggregate` compares minute extrema. `Runtime.completed` and `advance_local` check the close lies in the reported range. `history.py:Calendar.closing` and `JournalCoordinator.complete` pass the range through. No intraday stop or range trigger exists in `strategy_c.py:StrategyCInstrument.on_bar_close`. Altering a valid range can still change integrity or conflict with a witness. |
| D1 close | `market_data/audit.py:indicators`, `runtime/engine.py:warm`, `strategy_c.py:on_bar_close`, `_regime_at`, `_decide_from_signal` and `indicators.py` use completed closes for z, efficiency, volatility, causal class and crossing. Close changes can change direction, eligibility, repeats, reversals, momentum, future scheduled exits and state. Holding time advances on local completed bars. Close is also the mark bid and FX input. |
| D1 spread | `_price` multiplies broker points by point size. `runtime/scheduler.py:initialization` preserves open, close and spread in the warm-up seed. `warm` and `bridge.deliver` form closing ask as close plus spread. `history.py:LastMarket.update` stores bid and ask. `valuation.py:liquidation_mark` selects bid for longs, ask for shorts. `account.py:unrealized_usd`, `equity_snapshot`, `record_daily_valuation` therefore propagate spread to short marks, unrealized P&L, equity, exposure, drawdown and potentially subsequent sizing. Live entry quotes come from a different source. |
| M1 spread | `market_cache._minutes` converts units and `_aggregate` takes the minimum across observed minutes in the instrument's session. A single zero can become the D1 minimum. `refresh` compares the entire rollup to D1. No separate M1 charge is posted to cash. A valid zero cannot be rejected solely on magnitude under the current policy. |
| Tick volume | `_daily`, `_minutes`, `_aggregate`, `refresh` require positive volume, compare sums and repeated D1 views, and compare retained finalized witnesses. `completed_d1` and `readiness.digest` bind five price/spread fields. The sixth field lives in the check journal. No quantity, regime or P&L formula consumes it. A missing tick may hide a price change. The GBPCHF minute open demonstrates this risk. |
| Observable bid and ask | `market_data/mt5_adapter.py:Adapter.sample/quote`, `bridge.deliver`, `engine.usable`, `Runtime.opening/overdue_quote`, `portfolio.py:PortfolioCoordinator.on_open` enforce validity and timing. Buys pay ask, sells receive bid. `process_pending` closes first, takes a common snapshot for simultaneous entries, applies capacity, and sizes flips from confirmed sleeve proceeds. `_execute_action` divides USD allocation by execution price, multiplier and FX. `account.py:apply_fill` posts realized P&L and fees. Never add a second spread cost. |
| FX | `market_data/readiness.py:conversion` and `audit.require_fx` distinguish prior decision conversion from same-date marks. `LastMarket.decision`, `valuation.py:resolve_fx/rate_from_source/validate_fx_observation` use the causal source close, direct or inverse. USD identity is explicit. A changed source spread does not numerically change its close, but a disputed source blocks conversions. USDCAD affects AUDCAD and NZDCAD, and NZDUSD affects AUDNZD, EURNZD and GBPNZD. |
| Persistence | `market_cache.refresh` appends conflicts, `readiness.record/decision` bind individual series versions, `scheduler.initialization` checks the accepted history and unresolved revisions. `runtime/bridge.py:eligible` checks the complete stable universe. `Runtime.completed` and `scripts/check_paper_account.py:verify` reconcile the committed information set. A later download cannot change prior receipts or prove their original availability. |
| Frozen replication | `history.py:Calendar.load/opening/closing`, `scripts/tp_svr_replication.py:causal_spread`, `strategy_c.py:feed_bar/on_session_open/force_close_terminal` and `scripts/portfolio_replay_2c.py:build_market/fx_rate/replay_strategy/_process_fill` use historical open and spread, previous available FX and liquidation-side marks. Historical missing/nonpositive spread uses the past median when available. Prospective execution cannot borrow that imputation or use an old open. |

## Controlled evidence

The [six synthetic runs](results/paper_trading_3f5/financial_perturbations.csv)
span 23 sessions each. Run `python validation/revision_financial_probe.py`.
The verifier independently reconstructed every ledger with zero maximum
error. Widening the closing ask at bar 601 lowered equity by USD 3.603631
and raised gross exposure by the same amount. Cash and both entry quantities
were unchanged at that instant. With no intervening new allocation, this
particular difference disappeared by the final valuation. A different
allocation date could lock in a quantity difference.

Changing the executable ask reduced the USDJPY quantity and ending equity.
Changing the exit bid reduced realized P&L. Changing the signal close reversed
EURUSD direction. Changing only the reference open and widening a valid range
left the financial results unchanged. None of these artificial price changes
is a proposed tolerance or trading rule.

`tests/test_revision_dependencies.py` also verifies prior-close FX sensitivity,
historical spread imputation, missing volume, the five-field digest limitation,
inconsistent corroboration, coherent bad spreads, crossed data and four
synthetic reconnect times. Frozen historical benchmark artifacts were
preserved. The paired experiments use synthetic data, with no rewrite of the
439-parent research series.

## Proposed treatment for operator consideration

These are proposals only. All current genuine conflicts remain held. Technical
deduplication and evidence gathering can run without a new decision. Any
change in what the production gate accepts requires separate authorization.

| Category | Risk and historical comparison | Proposed handling and required evidence |
|---|---|---|
| A. Prices | Close can reverse the signal. Open changes historical fills. Even unchanged extrema can conceal missed prices. | Keep unresolved price changes held. Compare session identity, exact changes, minute and tick evidence, indicators, FX, decisions and ledger dependencies. Require a named decision per initialization replacement. Preserve the original information set. |
| B. Spread | Affects historical costs and prospective short valuation. An old spread in flat warm-up may have no remaining financial consumer, but a stale mark or FX hold could still matter. | Keep material spread changes held. Record both versions and demonstrate the actual account state and every affected valuation. Do not exempt zero spreads or use a points threshold. |
| C. Volume | No direct numerical use. A changed count can hide a missed executable tick. Five-field equality misses this. | Preserve the full six-field witness, minute fingerprint and evidence digest. Require independent review of the original and corrected minute. Do not infer exact bar volume from total raw tick counts. |
| D. Metadata | A retrieval time or identical refresh can be harmless. Mapping, timestamp, precision, contract and availability are not harmless by default. | Continue idempotent identical refreshes. Proposed future handling would append demonstrably nonfinancial annotations separately without changing accepted fields. Any ambiguous field remains held. |
| E. Executable quotes | Replacing an observed ask or bid changes sizing, cash and realized returns. No historical bar can establish a missed live quote. | Preserve source, observation and execution timestamps and both sides. Reject stale/future quotes. Escalate any conflict in an executed quote. No retrospective execution. |
| F. Committed decisions | Recomputing from corrected inputs introduces hindsight and can change the entire path. | Keep receipts immutable. Append a linked incident and separate counterfactual assessment. Reconcile the original ledger. Require operator review before new risk if affected. Never restate prospective equity automatically. |
| G. Incomplete data | A disconnected cache can present mutually consistent but incomplete D1 and M1. Historical price imputation cannot repair missing live evidence. | Retry uncommitted observations within the original window. Proposed reconnect checks would require independent coverage for the interruption and surrounding minutes. Hold missing evidence, retain expired entries and overdue exits under frozen timing. No new wait or backdating. |

There is no evidence that changing the portfolio-wide gate to a partial universe
is safe. A local error may change FX, the available common equity snapshot or
capacity for other instruments. Keep the full-universe activation rule.
For an already running account preserve the existing risk-reduction policy.

## Reconnect mechanism and limits

`validation/reconnect_review.py` reads local UTF-16 terminal Network events
and emits only UTC loss and synchronization times. Supply the correct local
offset for the recorded interval. A missing, unreadable or incomplete journal
must not be interpreted as proof of continuity. This is offline validation,
not an additional production MT5 permission.

The two December 30–31 terminal losses were invisible to recorder polls.
The first synchronization fell in the 16:24 UTC minute. Reconstructing the
saved M1 input from later data and checking the entire original minute digest
reproduced all 28 witnesses. The production D1 and M1 checks finalized all
28 in isolated replay, including the ten originally inconsistent histories.
This demonstrates why another call to the same cached source is insufficient.

Retrospective tick corroboration of that minute identified nine spread
differences and one GBPCHF open/count difference. The [replay](results/paper_trading_3f5/reconnect_replay.csv)
retains both raw and display-grid comparisons. Six raw series contain binary
representations off the decimal grid. The secondary diagnostic uses the same
one-ULP display check as the existing review procedure. It changes no recorded
data, digest, admission rule or quote. Both raw disagreement and missing
corroboration require investigation. No automatic approval follows.

The local 28-minute comparison took about 40 ms with data in memory. This
measurement excludes acquisition, journal flush delays and network recovery.
Later ticks cannot establish what was downloadable within the 300 seconds.
An independent stream retained at reconnect could catch a mismatch before
the next open. If it is unavailable, waiting for the observed corrections
at +442 to +689 seconds cannot satisfy the window. Never extend it.

## Decision register

All 28 completed symbol/date issues are individually listed in
[disputes.csv](results/paper_trading_3f5/disputes.csv). The two fresh retrieval
windows used the same terminal and server. Both matched the 58,716-bar prefix
and the 28 December 30 additions. Reaggregated minutes matched each daily
OHLC, minimum spread and volume. The available ticks matched all 28 proposed
daily bid OHLC and minimum spreads. This is independent computation and
repeated acquisition from a single provider, not independent feed consensus.

| Scope | Individual symbols | Recommendation |
|---|---|---|
| Dec 28 CADJPY, Dec 29 others | AUDCAD, AUDJPY, AUDNZD, CADCHF, CADJPY, EURAUD, GBPNZD, NZDCAD, NZDCHF, NZDUSD, XAUUSD | Review each exact original prefix through Dec 29. CADJPY has two later completed sessions. AUDNZD changed one trend class. No eligible decision change. |
| Dec 29 previously deferred | AUDCHF, EURCHF, EURGBP, EURNZD, GBPCHF, NZDJPY, USDCAD | All seven original prefixes remain supported. Decide on these independently of the Dec 30 evidence. No decision here clears the later hold. |
| Dec 30 spread | AUDCHF, CHFJPY, EURCHF, EURGBP, EURJPY, EURNZD, GBPJPY, NZDJPY, USDCAD | Support individual initialization review of corrected positive spreads. There is a successor witness but no subsequent completed session in this capture. Recheck before application. |
| Dec 30 volume | GBPCHF | Support review of the corrected 30,438 witness in place of 30,437 for initialization only. Require separate evidence binding. The series digest alone cannot express this decision. |

The seven overlapping instruments each need two independent decisions. A
later digest must never implicitly authorize its earlier dispute. Preserve
the old decision-time snapshots even if all 28 decisions are favorable.

Private package files are under `%USERPROFILE%\.qtrading\review-3f5\decisions-for-review`.
Run `python validation/check_revision_packages.py` from the repository for a
read-only recheck. Compare the displayed manifest fingerprint with the one
delivered privately. It does not authenticate an operator. Review each file,
its date, changes and scope. For any authorized item provide the symbol,
date, candidate series SHA-256, evidence file SHA-256, an individual decision
reference and the reason. Reject or defer by item if uncertain. Do not
authorize a batch by its manifest checksum alone. This validator has no
write or authorization operation. A changed input requires fresh review.
The original decisions database cannot encode volume-only evidence. Require
an independently retained, verified evidence receipt before promoting that
case. Do not treat a five-field record as resolving a six-field conflict.

## Isolated rehearsal versus actual observations

The experiment copied the pending initialization candidate into SQLite
memory, used synthetic decisions there only, appended corroborated December
30 bars, and exercised the ten newer cases separately. No synthetic
decision database was published. The five-field test records exercise the
gate but cannot certify the additional volume receipt. All three live
read-only retrievals against this memory-only simulation had 28 compatible,
warm, complete instruments, valid decision and mark FX, and passed the
production eligibility predicate. This was before standby. The independent
verifier reconciled a separate disposable synthetic seed at USD 100,000
with zero positions or fills and zero discrepancy. No prospective account
was created. These observations cannot be reused for activation.

The unapproved clone recorded 10, 9 and 10 ready across a long interruption.
The first series sampled clock health before each poll. Reject that series
as a whole. Windows Kernel-Power events 506 and 507 showed standby from
08:21:44 to 09:12:04 Pakistan time. The terminal logged loss at 04:12:04.398
UTC and synchronization at 04:12:09.074. XAGUSD was about 2,993 seconds
stale on return. Three subsequent connected polls recorded 10/28 each and
failed the clock gate. The clone has the earlier 18 holds. Its readiness
count does not incorporate every separate recorder hold. The seven previously
clear symbols are not a substitute trading universe.

Immediately after resume, 04:11 to 04:13 UTC matched on the display grid for
all 28. Looking only at the reconnect minute would have missed the problem.
Three later reads showed a zero 04:14 M1 spread on EURUSD and GBPCHF despite
positive tick minima. The EURUSD forming D1 also showed zero. The GBPCHF
forming D1 spread differed from the M1 minimum. These are provisional
observations, not two new completed-candle disputes. No forming candle was
published. Across 7,280 closed minutes through 04:19 UTC there were also
71 raw-count-only differences. Tick count alone is not a safe correction
rule. See [summary](results/paper_trading_3f5/forming_summary.csv).

**Same-day follow-up.** A later retrieval stopped with a connection error
after 13 symbols. That partial set was retained and excluded. A separate
complete download after further terminal reconnects corroborated the two
earlier warnings. EURUSD's 04:14 spread changed from 0 to 5 broker points
and GBPCHF's from 0 to 10. Among 7,280 matching M1 rows these were the only
changes in OHLC, volume or spread. The prior 14 completed D1 rows per
symbol stayed identical. The 71 count-only discrepancies remained. See
[follow-up](results/paper_trading_3f5/later_comparison.csv). The minute
check detected two real discrepancies before D1 publication. We cannot
attribute the subsequent correction to a particular reconnect. A fixed
one-minute check around synchronization would have missed both. Recheck
the entire suspect interval until it agrees or the session must remain held.

The final three production monitor polls of an unapproved feed clone at
07:38:47, 07:40:45 and 07:42:54 UTC were connected and returned 10/28
each. All three clock checks and production eligibility failed. The
earlier simulation used a valid clock and different review state. Its
successful result cannot substitute for real authorization or current
readiness. See [all polls](results/paper_trading_3f5/readiness.csv).

To reproduce the private historical diagnostics from the repository, use
the installed Python interpreter and the saved private files. Run the
minute audit from PowerShell.

```powershell
python validation/reconnect_review.py --snapshots "$HOME\.qtrading\review-3f5\forming" --start 2026-12-31T00:00:00Z --end 2026-12-31T04:20:00Z
```

Redirect the detailed output to a private location. Status 2 means raw
differences require inspection. For the journal, supply the corresponding
terminal log filenames instead of `--snapshots`, in date order, along with
`--offset-minutes 300` for this particular workstation interval. The utility
does not certify that an absence of log entries means no outage occurred.

## Operator recommendation

No blanket daily approval and no partial-universe activation. Automate
evidence capture, exact duplicate recognition, independent recomputation,
incident grouping and quarantine. Keep decisions on genuine accepted-data
conflicts with the operator under the current rules. Consider a separate
authorization for a read-only production reconnect monitor that records
connection losses and independently checks all suspect closed minutes
through the next confirmed stable observation. The proposed check has
only been exercised offline. No authority to discard, replace or accept
records is requested for that monitor. A second provider should be evaluated
for time-sensitive corroboration if the existing provider cannot supply
reliable, sufficiently independent observations. A new feed would need its
own session, spread and contract validation. It cannot silently replace
the frozen universe.

## Windows Time

The automatic service was running. The earlier active peer showed stale
time error 2 despite leap 0 and a recent valid sample. After standby the
peer was pending, leap 3, stratum 0, error 1. Last successful sync remained
06:05:24 PKT. The later reference samples were 280–320 ms positive.
Reference replies show basic reachability, not service synchronization.
The configured special poll interval was 32,768 seconds. At 12:36 PKT the
peer reported 9,283 seconds remaining. This can delay recovery but does
not establish why the stale sample was rejected. No persistent firewall
failure was demonstrated. See [measurements](results/paper_trading_3f5/clock.csv).

When the network is stable, run these commands in an elevated Command Prompt.

```cmd
w32tm /resync /rediscover
w32tm /query /status /verbose
w32tm /query /peers
```

Require a new successful sync, no outstanding error, valid source, leap 0,
nonzero synchronized stratum and passing application checks after resume.
If still pending, retain the output for administrator review. No automatic
clock change, artificial offset or startup task was installed.
