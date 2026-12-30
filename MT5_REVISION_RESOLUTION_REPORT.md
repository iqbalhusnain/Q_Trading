# Initialization review | 30 December 2026

**18 verified replacements, zero new decisions, 18 holds.** This is a pre-activation
review. The original console database and the frozen historical benchmark remain
unchanged. No prospective account exists.

## Evidence

Two new connections to the same terminal used separate private cold caches
and D1 windows of 2,200 and 2,300 rows. The production reader also compared
its own two windows and minute rollups. The terminal authorization journals
for December 28-30 indicated one consistent server. Mapping and contract
metadata matched the earlier snapshots. Historical bars do not themselves
authenticate the server. These are independent requests to one feed.

[Independent check](validation/review_3f4.py) opens SQLite read-only.
All 58,716 candidate observations matched both longer histories exactly.
All 28 symbols had an observed December 30 successor. The verifier checked
strict timestamps, positive volume, OHLC bounds, quote precision, identical
overlapping keys, approved prefixes and the original dispute payloads.
The decimal display check accounts for a binary representation step.
No rounding or tolerance applies to data equality or digests. For each
affected session and available successor completion, grouping M1 within
observed D1 openings reproduced OHLC, minimum point spread and total tick
volume. No new disagreements were found. Agreement cannot exclude a session
omitted by the entire feed.

* December 29 had 17 partial closes, six lows, one high and four spreads.
  Earlier OHLC matches the common 17:53:22.311 UTC cutoff using retained
  ticks and fresh minutes. Ten other symbols were unaffected on both dates.
* CADJPY on December 28 changed close and spread. Its original OHLC and
  spread also matched an earlier partial session around 17:01 UTC. A single
  symbol is weaker evidence for a common failure mechanism. The completed
  December 29 session was verified separately. Its old review digest did
  not cover that extension. A new pending decision binds the extended history
  only on the isolated review copy.
* All 18 qualify for individual class A review. The [table](results/paper_trading_3f4/validation.csv)
  lists the fields and subsequent completions. The 17 have a successor
  opening but no later completed D1 yet. No claim of permanent finality.

## Decision impact

[Independent metrics](results/paper_trading_3f4/impact.csv) include both
CADJPY dates. AUDNZD trend moved from low to middle. CADJPY gained a raw
+2 crossing in an ineligible regime. [Frozen engine diagnostics](results/paper_trading_3f4/initialization.csv)
matched eligible crossing histories across all 28 and found no current entry.
No eligible repeat, flip or scheduled liquidation changed. Flat warm-up
imports no positions or pending orders. Exposure remains zero by construction.
USDCAD inverse affects AUDCAD, NZDCAD and USDCAD. NZDUSD direct affects
AUDNZD, EURNZD and GBPNZD. Both conversion types remain held for those six.
A hypothetical nonflat portfolio could value differently. Research history
and prospective decision records are outside this migration.

## Operator checkpoint and rollback

Private folder %USERPROFILE%\.qtrading\review-3f4 contains original.sqlite
(online backup), candidate.sqlite (prior pending version), review-candidate.sqlite,
download0 and download1, operator_table.csv and review.json. Preserve the
separate forensics-3f3 backups including the original CADJPY journal.
The manifest SHA-256 is
11105d8432a56e8de063a83f576f0821bb28273dc07756b4523f3768982dcfc1.

1. Review each row privately. Provide symbol, session, full digest and a
   decision reference for each authorized initialization replacement.
   Silence, omitted rows and future corrections grant no permission.
2. Before applying any decision repeat current source, server, contract,
   original and history checks. Save explicit decisions as a private JSON list
   with keys symbol, session, digest, reference. Run
   python validation/review_3f4.py --check PATH_TO_LIST with the installed
   interpreter. This only verifies retained bindings. Reject drift and require
   fresh review. No approval is written by this tool.
3. Only after authorization stop the console, check both locks and make new
   integrity-checked online backups. On a separate staging clone recheck
   each prefix and use scripts/approve_mt5_revision.py per MT5_REVISION_POLICY.md
   with its individual reference and reason. Never edit the active feed.
   Reopen, compare every decision and repeat audit before making a separate
   operational copy. Incomplete staging must remain isolated.
4. Cutover requires a stopped console and sealed, checkpointed stores with
   no orphan WAL files. Preserve the old directory intact. If interrupted,
   leave startup disabled until one complete verified directory is in place.
   Roll back while stopped by retaining the failed directory separately and
   returning the intact original directory to its prior location. Verify
   integrity, holds and inactive status before restarting. No cutover occurred.
