# Historical account reconciliation

The two production replays reached the same ending equity and identical
deterministic ledgers. The frozen 2C comparison met the USD 0.000001
tolerance on every date and fill. This is an engineering parity result
on previously studied historical data.

## Performance comparison

| Measure | Frozen 2C | Production SQLite |
|---|---:|---:|
| Starting equity, USD | 100000 | 100000 |
| Ending equity, USD | 112109.61805902963 | 112109.61805902966 |
| Net profit, USD | 12109.618059029628 | 12109.618059029657 |
| CAGR | 0.1812044442% | 0.1812044442% |
| Maximum drawdown | -1.44419418% | -1.44419418% |
| Maximum dollar drawdown | -1488.9250296372338 | -1488.9250296372338 |
| Daily ES95 | -0.0648729512% | -0.0648729512% |
| Daily valuations | 15912 | 15912 |
| Daily returns | 15911 | 15911 |
| Parents | 439 | 439 |
| Flipped / no flip | 163 / 276 | 163 / 276 |
| Fills / skipped | 1204 / 0 | 1204 / 0 |

The [machine-readable metrics](results/paper_trading_3c4/historical_summary.csv)
use fractions for percentage measures. Annualization uses 252 periods per
year. Daily ES95 averages returns at or below the fifth percentile.

![Historical paper equity and drawdown](results/paper_trading_3c4/equity_curve.png)

## Parent and fill agreement

All symbol and parent keys matched. The state signal history, local signal,
entry, repeat, flip decision, flip execution, scheduled exit and actual exit
bars were checked against the corresponding execution records. All 439
parents closed on schedule. There were seven shared-open exits and fresh
entries, and 39 dates combining momentum openings with fresh entries.
All 439 entries, 163 flip closes, 163 flip opens and 439 exits matched the
portfolio sequence, direction, date and local bar.

Production execution prices exactly matched all 1,204 original v2 prices
when parsed with round-trip precision. Reconstructing the v2 unit-capital
sleeves independently also produced zero quantity error. For the USD
portfolio comparison, multiply XAUUSD contract quantities by 100. Silver and
FX already use instrument units. The maximum resulting quantity difference
was 3.64e-12 economic units. All FX rates matched exactly.

The comparison retains both equity conventions. SQLite post-fill equity
uses the executable quote for the traded instrument and prior marks for
others. The independent verifier reproduces this causal value. The frozen
2C fill ledger additionally reports each intermediate position set using
end-of-day prices. The comparison script separately reconstructs this view
after the replay. Closing observations never fund an opening decision.

| Maximum absolute discrepancy | USD |
|---|---:|
| Daily cash | 4.3655745685100555e-11 |
| Daily equity | 5.820766091346741e-11 |
| Daily unrealized P&L | 1.6484591469634324e-12 |
| Daily gross exposure | 2.9103830456733704e-11 |
| Daily net exposure | 1.0913936421275139e-11 |
| Fill monetary fields in USD | 5.820766091346741e-11 |
| Independent daily equity against SQLite | 0 |
| Independent maximum monetary error against SQLite | 1.4551915228366852e-11 |
| Restart monetary difference | 0 |

The all-fields fill maximum of 9.276845958083868e-11 includes realized
amounts in quote currency. It is distinct from the USD maximum.

## First numerical difference

The first ten fills matched execution prices and USD economic quantities
exactly. The first rounding difference occurred on EURUSD parent 4.

| Event | Local bar | Date | Reconciliation |
|---|---:|---|---|
| Original signal | 2490 | 1980-11-16 | Qualified long reversal |
| Buy | 2491 | 1980-11-17 | Original v2 and production ask 1.0213999999999999. The 2C import parsed 1.0214. |
| Repeat | 2500 | 1980-12-01 | Qualified before expiry |
| Sell to close | 2501 | 1980-12-02 | Realized USD -44.823405306473106, difference 7.60e-13 |
| Sell momentum | 2501 | 1980-12-02 | Sized from USD 3576.767670314992 less the confirmed reversal loss |
| Buy to close | 2511 | 1980-12-16 | Momentum realized USD 70.03657079136471. Parent total USD 25.213165484891604. |

The first price difference was one binary floating-point step. Initial
quantities were 3501.8285395682324 versus 3501.8285395682315. The first
daily equity difference appeared on 1980-12-02 and was USD
1.4551915228366852e-11. Repeating the frozen pandas CSV import replicated
every 2C execution price, including all 65 that differed from the original
round-trip v2 value. This isolates serialization and parsing precision.
No reference price, parameter or historical file was changed.

## Independent replay and restart

Both standalone checks reconstructed 242,039 local bars and 8,871 position
marks. Each finished with zero open positions and verified the complete
daily equity series. The two databases agree on all deterministic fields
across 18 tables, including execution identifiers, complete final strategy
snapshots, session inputs and processed events. The comparator ignores
volatile wall-clock audit stamps.

| Checkpoint | Date |
|---|---|
| No-fill valuation | 1971-01-03 |
| Pending entry | 1973-06-03 |
| Active reversal | 1973-06-04 |
| Pending flip | 1973-06-14 |
| Confirmed reversal closure before momentum | 1973-06-17 |
| Active momentum | 1973-06-17 |
| Shared-open handover pending | 1981-06-10 |
| Missing observation after inception | 1990-04-12 |
| Multiple positions | 1995-03-27 |

These were controlled object and connection restarts. They do not prove
forced-process crash recovery. Independent accounting uses the journal of
observed inputs and pre-execution intents. It does not authenticate broker
data or independently rediscover the strategy.

## Acceptance

3C.4 PASS. All 13 targeted historical tests and all
373 repository tests passed with two dependency warnings from AnyIO
and Dash. All 294 original mutation cases were detected. The fresh
synthetic demonstration reproduced 26 fills and 860 daily valuations.

## Evidence

- [Acceptance and test counts](results/paper_trading_3c4/acceptance_summary.json)
- [Parent comparison](results/paper_trading_3c4/parent_reconciliation.csv)
- [Fill comparison](results/paper_trading_3c4/fill_reconciliation.csv)
- [Daily comparison](results/paper_trading_3c4/daily_reconciliation.csv)
- [Independent verification](results/paper_trading_3c4/independent_verification.json)
- [Restart comparison](results/paper_trading_3c4/restart_reconciliation.csv)
- [Implementation, performance and reproduction](PAPER_HISTORICAL_REPLAY_3C4.md)
