# Historical Strategy C replay through SQLite

The replay reproduced the frozen historical portfolio from 28 local D1
exports. The input and accounting contract is in the
[preflight specification](docs/HISTORICAL_PAPER_REPLAY_3C4.md).
The reviewed starting commit was `cc6def454f65409acc6b6c7247c9c3fd841b4b11`.

## Data path

`scripts/replay_paper_account.py` creates a new `HISTORICAL_REPLAY` database
for run `history_c`, protocol `PAPER_TRADING_PROTOCOL_V1` and strategy
`C_v1_frozen`. It refuses to reuse an existing file without explicit resume.
It reads no reference ledger. Both account runs start with USD 100,000.

`src/qtrading/paper/history.py` loads only observed D1 bars. The adapter
indexes dates to build a sparse union and applies the original points table
and past-only median spread convention. It sends the opening bid, ask and
local index to the production coordinator. The active market cache contains
only completed observations. The opening path cannot access the current
close through that cache. The driver releases the completed local OHLC bars
to StrategyCInstrument after all opening transactions.

| Coverage | Observed |
|---|---:|
| First union date | 1971-01-03 |
| Last union date | 2026-12-08 |
| Instrument bars | 242,039 |
| Union dates | 15,912 |
| Missing symbol sessions within individual spans | 8,925 |
| Missing or nonpositive spread observations | 8,036 |
| Replaced from an available past median | 4,006 |
| Zero before first positive spread | 4,030 |
| Position marks | 8,871 |
| Position marks using a prior instrument observation | 91 |
| Marks using a prior FX observation | 39 |

Holidays and different inception dates do not create bars. Zero spreads
before the first available positive observation are a limitation inherited
from the historical study. The EURNZD zero low on 1999-08-18 was retained
as an audit field. No opening or closing price was fabricated. The
[data-quality table](results/paper_trading_3c4/data_quality_summary.csv)
reports each symbol separately.

## Production path

1. For symbols with an observed open, call PortfolioCoordinator.on_open.
   Resolve FX for held and pending symbols through production resolve_fx.
   Snapshot all pending intents and previous decision marks before execution.
2. Execute through PortfolioCoordinator.process_pending, production order
   staging and PortfolioAccount.apply_fill. Historical mode follows the two
   symbol-ordered phases in 2C. All closes precede all opens. Keep the
   common equity snapshot for fresh allocations and recompute prior-mark
   gross for each subsequent cap check. Synthetic mode keeps its existing
   ordering and capacity convention.
3. Feed completed bars to the production decision engine. Warm-up and
   eligibility use the existing formulas. Limit conversion of the close
   list to the last 97 prices required by the 96-lag calculation and prior
   z-score. The original 2,000-observation rank window is unchanged.
4. Mark through PortfolioAccount.record_daily_valuation on every union
   date, including 15,119 dates without fills. Both instruments and FX
   sources retain their own observation dates. Record local signal and
   transition deltas, observations, FX inputs and intents in the v4
   session journal. Signals are also in the final strategy snapshots.
5. Close the account and use a separate read-only standard-library
   verifier. Only the post-run reconciliation script opens the frozen
   CSVs. The original strategy, parameters and reference files are preserved.

## Durability and cost

Each date uses an outer SQLite transaction with FULL synchronization.
The fill hook checkpoints current strategy state in that transaction.
The daily valuation, compact state and checksummed raw journal commit
together. A failed date rolls back and the driver stops. The controlled
between-leg interruption uses a separate committed flip close plus a
temporary account-config marker with the original session inputs.
The marker is removed atomically when the date completes.

The compact state excludes growing buffers, event IDs and transition
histories. The journal holds incremental observations, ER and volatility
values, signals and transitions. A resume restores the current scalar
state, rehydrates the buffers in order, restores the bounded event history
and rebuilds last market observations. It does not replay old trades.
A completed run saves full strategy snapshots for comparison. The verifier
checks these against the journal and treats a compact unfinished snapshot
as UNVERIFIABLE. Daily valuation reloads financial state without repeatedly
deserializing all old parent sleeves. Fill-time reloads retain full accounting.

| Run | Elapsed seconds | Peak working set, MiB | Closed SQLite bytes |
|---|---:|---:|---:|
| Uninterrupted | 698.36 | 277.29 | 140,136,448 |
| Restarted | 702.71 | 279.00 | 140,136,448 |

Replay timing starts after CSV loading and covers account creation through
the final committed session. Peak process working set includes the market
data. Both runs shared the machine with other verification work. These
measurements describe this run and are not isolated speed benchmarks.
See [performance metrics](results/paper_trading_3c4/performance_metrics.csv)
for the raw measurements and verifier timings.

## Reproduction

Run from the repository root in PowerShell with the original private
`m15_data` directory in place. Use a fresh working directory outside Git.
The isolated synthetic run supplies the databases for the 3C.3 regression
matrix. The post-run command also checks the pytest XML and corruption CSV.

```powershell
$work = Join-Path $env:TEMP ([guid]::NewGuid().ToString())
python scripts/replay_paper_account.py --db "$work/uninterrupted.db"
python scripts/replay_paper_account.py --db "$work/restart.db" --restart
python scripts/check_paper_account.py --db "$work/uninterrupted.db" --account-run-id history_c
python scripts/check_paper_account.py --db "$work/restart.db" --account-run-id history_c
python -m pytest tests/test_paper_history.py -q --junitxml="$work/targeted.xml"
$env:PAPER_VERIFIER_DB_DIR = "$work/synthetic"
python scripts/demo_paper_portfolio.py --work-dir "$work/synthetic" --output-dir "$work/synthetic/out"
$env:PAPER_CORRUPTION_CSV = "$work/corruption.csv"
python -m pytest -q --junitxml="$work/full.xml"
python scripts/reconcile_paper_history.py --work-dir $work
```

Use `--stop N` for a controlled stop after N union dates and `--resume`
with the same database, inputs and restart mode to continue. Resume
assumes unchanged source files. Do not treat it as a crash or tamper
recovery mechanism. Both verified full runs started from fresh files.

This assignment establishes historical accounting parity only. D1 time
labels are ordering conventions, actual broker financing and commissions
remain unknown, and no broker or prospective runtime is involved. All
439 parents reached scheduled exits. An end-of-file forced liquidation was
therefore neither needed nor tested. A different history ending mid-trade
would require separate handling before claiming frozen terminal parity.
