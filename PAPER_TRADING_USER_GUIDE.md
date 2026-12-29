# Q Trading | paper console

Start with PAPER_TRADING_INSTALLATION.md. This application simulates a USD
100,000 Strategy C account. MT5 provides observations only. No broker
positions, trades, account balances or credentials enter this application.

## Daily inspection

1. On Overview check the account label. PAPER_INACTIVE is the uninitialized
   state. SYNTHETIC is a disposable exercise. Observation dates and
   simulated results belong only to the selected account. Starting capital
   is a protocol value until initialization.
2. Check System Health and Market Readiness. The instrument count describes
   the most recent poll. Quote age continues increasing after each poll.
   A symbol can have valid indicators while its quote is unusable.
   Operational eligibility additionally requires independent checks, a
   verified software build, trusted clock and approved history.
3. Use Refresh data or Check readiness to request another read-only
   synchronization. Switching themes is local to this browser. Tables sort
   by their column headings. Hover over a chart to inspect a date and value.
4. Strategy Signals uses completed instrument-local D1 bars. Select a symbol
   for its price, z-score and regime history. Classes 0, 1 and 2 denote
   low, middle and high. Pending actions include the local due bar.
   A crossing is not an executed position.
5. Open Positions and Trade History show simulated positions and parent
   trades. The USD exposure and equity charts use completed accounting
   marks. Position marks can be unavailable while the first close is pending.
   Search filters rows on screen. CSV and Excel download all closed parents.
6. Portfolio Analytics groups returns by month and contribution by symbol
   and entry regime. Ratios use zero benchmark, daily observations and
   annualization by 252. Interpret small samples cautiously. Drawdown in
   the ledger is a positive dollar distance below the peak.
7. Execution Quality compares decision, scheduled open, observable tick
   and actual fill. Slippage is signed against the reference opening bid.
   A positive cost on purchases can include spread.
8. Accounting and Recovery shows independent reconciliation and backup
   checks. Settings and Audit contains paper controls. Pause permits
   eligible risk reduction. Emergency suspension stops processing and
   requires reconciliation. Do not use it for a normal stop.

Do not initiate observation during review. The application has no real
trading control. The synthetic screenshots in the evidence folder
illustrate artificial price movements and are not forecasts.
