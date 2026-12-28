# Windows read-only setup

Use the existing Python interpreter with MetaTrader5, pandas and numpy.
Open the intended terminal session manually and verify connectivity.
Leave algorithmic trading disabled. Never pass credentials to the scripts.
From the repository root in PowerShell run the following.

```powershell
$terminal = 'C:\Program Files\MetaTrader 5 EXNESS\terminal64.exe'
python scripts/check_mt5_connection.py --terminal $terminal
python scripts/check_mt5_universe.py --terminal $terminal
python scripts/sync_mt5_market_data.py --terminal $terminal
python scripts/check_market_data_readiness.py --terminal $terminal --age 300
```

Use --cache with a dedicated private SQLite filename per feed. Default
is .qtrading/mt5.sqlite under the Windows user home. The account database
is never a valid destination. Use --mapping with a private JSON dictionary
such as {"EURUSD":"EURUSD.a"} for ambiguous names. Exact names take priority.
Make required instruments visible manually if the terminal withholds quotes.

Add --audit to sync for the full recent window and local history comparison.
Use --report with a separate folder for aggregate CSVs. Console output
includes local observations. Keep it private. Zero exit denotes readiness
for the selected check. Exit one includes stale data, revisions, closed
markets and connectivity failures. Exit two indicates a diagnostic error.
Retry ordinary sync when terminal history is still loading. Preserve disputed
data for review. Do not clear a database to force readiness.

These commands do not start a scheduler, activate paper observation or
interact with broker trading state.
