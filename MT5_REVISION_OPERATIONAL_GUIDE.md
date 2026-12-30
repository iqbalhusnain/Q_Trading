# MT5 revision operations | 3F.3

Keep observation inactive. No administrator privilege is required for
the recorder. There is no startup registration.

## Inspect the next rollover

1. Open the existing logged-in terminal. Keep the PC awake and connected.
   Launch RECORD_MT5_ROLLOVER.cmd from the project directory before the
   next D1 session change. The installed application environment is used.
   Run only one recorder. It does not open the financial account.
2. Leave the window running. The default duration is 30 hours. Ctrl+C
   stops it. The optional single-cycle diagnostic is
   ~~~powershell
   & "$HOME\.qtrading\venv-3f\Scripts\python.exe" scripts/record_mt5_rollover.py --once
   ~~~
3. Keep the timestamped JSONL under the private .qtrading/rollover directory.
   Each record contains the observed broker opening, two source rows,
   tick and acquisition timestamps, quote status, clock check time, connection
   state and a fingerprint. No personal account fields are requested.
4. Median recent opening cadence estimates when to poll more often. Actual
   successor transitions come from the terminal. Sampling is roughly every
   five minutes away from rollover, 30 seconds near the estimate, five
   seconds around the transition and one minute through the later checks.
   Requests are sequential. Clock checks are cached for five minutes.
   Compare the nearest actual samples to -5m, -1m, -10s, first witness,
   +10s, +30s, +1m, +5m, +15m, +30m and +60m. Report missing samples
   explicitly. Holidays, DST, disconnection or sleep can shift coverage.
   A one-shot capture succeeded on 28 symbols. An attended live rollover
   has not yet been recorded. Do not deliberately interrupt the live feed.

## Clock and technical holds

In Windows PowerShell check the following without modifying configuration.

~~~powershell
Get-Service W32Time | Format-List Status,StartType
w32tm /query /status /verbose
w32tm /query /peers
w32tm /stripchart /computer:time.windows.com /samples:5 /dataonly
~~~

If time data is unavailable, ask the Windows administrator to diagnose
the configured trusted peer and time-service events, including network
reachability for NTP. A small stripchart offset alone does not clear
the gate. Recheck for synchronized status, a valid source, nonzero stratum,
a recent successful sync and the application's own clock check. Do not
change time offsets or tolerances in this project.

## Review procedure

The private folder is %USERPROFILE%\.qtrading\forensics-3f3. Preserve
preserved, fresh0/1, validated0/1 and all other candidates. The preferred
review pair is prefix-review-0.sqlite and prefix-review-1.sqlite. Both
were built on disposable copies of the earlier approved initialization
history. They preserve the three previously approved prefixes. The first
has 17 pending replacement records. CADJPY retains its earlier pending
decision. The earlier initialization-review-0 staging attempt stopped
before migration and is not a review candidate.

Use MT5_REVISION_POLICY.md. Compare full replacement histories, the
companion retrieval and the old working feed. Keep the operator's exact
digest, rationale and decision reference private. The CADJPY pending
record binds an earlier prefix. An appended successor changes the full
series digest. Do not apply an earlier digest to the extended series.
Review an exact original candidate on a copy, or record a fresh pending
decision for the exact extended series and obtain explicit approval.
Do not copy approval rows across different histories. Nothing was approved
in 3F.3. Scores or unchanged signals are not authorization.

Never clear a live revision journal or swap a database underneath a
running process. There is no automatic promotion. Keep all reviewed
archives separate. Any future installation of a newly approved working
copy requires an explicit controlled cutover while inactive with the
console stopped, backups retained and fresh verification afterward.
Prospective decisions must retain their original data version forever.
Record later information separately. Do not rewrite financial history.

After installing the repair, use STOP_PAPER_TRADING.cmd, wait for a
graceful stop, then START_PAPER_TRADING.cmd. Leave the console inactive.
Require three consecutive fresh 28/28 polls, verified clock and every
other existing operational gate. No startup automation or simulated
activation is authorized by this guide.

## Sustainability

No operator decision is required for an ordinary new candle that passes
all checks. A provisional mismatch is retried on subsequent refreshes.
An accepted revision requires real review. Approving dozens of changes
each morning would be unsustainable. If this persists, retain the hold
and investigate terminal/feed provenance using the recorder. A second
independent source or a different approval policy would require separate
operator review. Neither is enabled here.
