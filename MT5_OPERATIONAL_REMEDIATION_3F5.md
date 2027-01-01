# 3F.5 operational handoff

## Operator review

For **one confirmation for a selection**, double-click
`REVIEW_ALL_CORRECTIONS.cmd`. The numbered table shows the changed fields
and values. A regime change is flagged separately. Recommendations do not
select rows.

1. Enter the record numbers you want to review, for example
   `1-10,12,15-28`. Use `1-28` only if you intend to review all pending
   items. Press Enter with no selection to cancel.
2. Enter numbers to exclude or defer, or press Enter for none. Signed items
   stay signed. Deferred items stay pending on the next run.
3. Review the proposed reasons. Enter the numbers whose reasons you want
   to edit, or press Enter to keep them. References are generated for you.
4. Read the complete selection, including GBPCHF's volume and minute
   hashes if selected. Scroll up as needed. Type the exact final phrase
   once, or press Enter to cancel the whole selection. Allow the second
   evidence check and receipt verification to finish.
5. Check the verified count and the unresolved list. To resume, reopen the
   same launcher. Unconfirmed selections are never saved as consent.

For **one confirmation per correction**, use the original launcher below.

Double-click `REVIEW_PAPER_CORRECTIONS.cmd` in the repository. It checks
the pinned 28 packages, verifies saved receipts and skips verified decisions.
The order is CADJPY on December 28, the 17 December 29 prefixes, then
the 10 December 30 corrections. Approval for one date does not cover another.
If an earlier correction is uncertain, defer later corrections for that
symbol too.

- A opens the approval prompt. Supply your own reference, reason and the
  exact displayed symbol/date phrase. A alone never approves anything.
- D leaves the item unresolved and moves on. Deferred items reappear next run.
- C or an empty choice stops the review and lists unresolved corrections.
  An empty reference, empty reason or incorrect phrase also cancels.

Allow the evidence checks to finish before closing the window. Each confirmed
item is checked again before writing and verified after reopening the receipt
store. The final check revalidates the inventory. If interrupted, run the same
launcher again. If verification fails, preserve all files and investigate.
Do not remove an existing key, database or receipt to clear an error.
The launcher checks the saved evidence. It does not refresh MT5, grant
approval for later disagreements, promote a cache or create an account.

For a read-only count and remaining list from the repository root, run

```powershell
& "$HOME\.qtrading\venv-3f\Scripts\python.exe" validation\operator_review.py --status
```

Open `%USERPROFILE%\.qtrading\review-3f5\remediation\individual-review.csv`
locally. Its 28 rows cover 21 symbols. There are 18 earlier issues, nine
December 30 spread changes and one December 30 volume change. The table shows
original and candidate OHLC, price spread, volume where captured, impact,
and the exact series and evidence hashes. The table is a viewing aid only.
Compare each row with the live review prompt. The downloads share a provider.
They cannot independently certify broker completeness.

In PowerShell from the repository root, these commands only verify evidence.

```powershell
$py = "$HOME\.qtrading\venv-3f\Scripts\python.exe"
& $py validation/check_revision_packages.py
& $py scripts/review_paper_corrections.py
```

Only after deciding on one item, use its exact symbol and date. Example for
the volume witness, which is invisible in a five-field price digest

```powershell
& $py scripts/review_paper_corrections.py --decide GBPCHF 2026-12-30
```

Check the displayed fields, enter a traceable individual reference and
reason, then type the exact confirmation shown. Press Enter to cancel.
There is no batch consent. Re-run the listing to verify. Review earlier
prefixes first. A new disagreement remains on hold even after agreement
on an older prefix. No command above promotes data or starts observation.

The local receipt store under review-3f5 uses a private key file and
append-only SQLite records. Back up both securely together with the original
review evidence when the utility is closed. Never regenerate a missing half.
HMAC detects edits without the key. Anyone controlling both the key and
store is inside the trust boundary. This is local integrity protection, not
independent proof of who was at the keyboard.

The v1 receipt covers broker, server, mapping, date, observations, prefix,
pinned evidence and decision. Six-field records bind both full M1 hashes.
The earlier five-field series format remains unchanged. Binding requires
the complete set on an isolated reviewed candidate with no outstanding
revision rows. Reopening verifies all prefixes, even those under later
approvals. LAB binding only accepts memory databases. A real reviewed
working copy must be prepared separately after authorization. Retain the
original feed, journal and a consistent SQLite backup. Never delete holds
or copy a lab database into service.

## Reconnection behavior

The installed Python reads the repository at startup. Gracefully stop and
restart the console before relying on this version. It reads terminal Network
loss and synchronization events, poll gaps, failed connections and Windows
sleep-counter changes. Delayed journal entries rewind the scan. The monitor
compares closed minutes and UTC ticks, aligns completed D1 sessions by
observed successor and checks rollups. Evidence and conflicts are append-only
in the separate feed database. No fixed wait was added. Long recovery
downloads still consume execution time. Never backdate an entry.

The observed feed uses bid flags for volume. Ask updates while bid count
is one replace the initial spread. Later updates contribute to the minimum.
The exact rule matched 156,259 minutes on December 21–24. See holdout.csv.
This is empirical. Missing or inconsistent evidence is not an exemption.
No terminal-only approach can see a loss absent from the journal and all
three price views, prove trades during a common data gap or rule out later
provider changes. Gaps beyond 30 days need separate review. Monitor private
disk space as compressed tick evidence accumulates.

## After standby

On December 31 the service was automatic and running. At 13:05:14 PKT it
synchronized to time.windows.com. It later reported stale data (error 2)
despite leap 0 and stratum 5. Power events 506 and 507 bracketed standby
15:41:39–19:23:28. At 19:29 the peer was pending, leap 3, stratum 0,
error 1. Stripchart returned +0.2249954, +0.2236471, +0.2224579,
+0.2216766 and +0.2218280 seconds. The application rejected the clock.
This rules out a stopped service and demonstrates reachable reference
samples. It does not prove the service's own network path works. The
special-poll peer (0x9, observed interval 32,768 seconds) can delay
recovery. No permanent firewall diagnosis follows from these observations.

Reconnect the network first. Keep observation inactive. In Administrator
PowerShell, only if recovery is needed, run

```powershell
if ((Get-Service W32Time).Status -ne 'Running') { Start-Service W32Time }
w32tm /resync /rediscover
w32tm /query /peers
w32tm /query /status /verbose
```

Require a fresh successful sync, active trusted peer, leap 0, valid stratum
and last error 0. In ordinary PowerShell at the repository root verify

```powershell
& "$HOME\.qtrading\venv-3f\Scripts\python.exe" -c "import sys; sys.path.insert(0,'scripts'); import paper_app; print(paper_app.synchronized())"
```

Require True. If rediscovery still returns stale or unavailable data, leave
the gate closed. Have the administrator check the approved NTP peer,
service UDP 123 path and polling policy on that network. Recheck after
each wake. No OS change or permanent wake recovery is claimed here.

## Verification on December 31

Two fresh windows before standby and two after matched the 28 completed
series. The independent package checker verified all 28 bindings. The
earlier AUDNZD regime difference remains visible. No eligible crossing
changed. No signed operator decision exists.

Replay used the production minute comparator. December 30 predecessor
reconstructions reproduced the full archived M1 hashes, including nine
zero spread discrepancies and GBPCHF's opening bid and volume discrepancy
at 16:24 UTC. The fresh versions all matched. December 31 through 04:20
UTC reproduced the two temporary EURUSD and GBPCHF spread differences
and the later matches. This identifies disagreements when independent
views differ. It cannot prove which upstream layer caused them.

The live unapproved clone returned 10 ready, 16 revised and 2 reconnect
holds each time. CADJPY at 08:22 UTC and GBPNZD at 08:18 UTC had 54 vs
55 and 79 vs 80 ticks against M1. An immediate repeat agreed. After wake
each M1 was identical and each tick history contained all earlier
timestamp/bid/ask tuples plus one. Flags changed on the retained ticks.
Both later comparisons passed. These are intraday evidence changes, not
two new D1 approvals. Preserve the conflicts and later evidence. Check
the December 31 final D1 and the complete affected intervals again before
using that session. Do not apply a decision for December 28 or 29 to it.

A separate memory cache started with an SQLite backup of the private
candidate. Dec 30 was appended using production refresh. A 27-receipt
attempt rolled back without changing the decisions. After reopening the
temporary book, 28 LAB receipts bound twice idempotently, including
GBPCHF. A second memory copy verified the signed prefixes again. Playback
used the later retained Dec 31 tick and minute view at 04:15, 04:16 and
04:17 UTC. This tests consistency after synchronization, not the real
availability of those corrected views at those times. All three production
inspection results were 28/28 including both FX checks. Production
eligibility accepted simulated healthy clock and release inputs, rejected
a failed clock. No activation function was called. An injected USDCAD
spread change blocked that source and dependent FX. The independent
verifier reconciled the synthetic flat initialization to USD 100,000 with
58,744 local bars and zero error. No trades were needed for this check.

The 636-test full run and subsequent 184-test focused run overlap by 154
cases. The latter includes the 30 new tests and final monitor and clock
edits. A sandbox temp-folder permission failure was rerun with access
to normal disposable folders. All 294 corruption cases and 52 isolated
browser checks passed. The installed interpreter verified the release
fingerprint. Historical replay was not regenerated. The retained 3F.3
verification remains 439 parents, 163 flips, 1,204 fills, 15,912 days
and USD 112,109.618059 ending equity. No research files were changed.
