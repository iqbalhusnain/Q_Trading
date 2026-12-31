# December 30–31, 2026 rollover review

**Operationally blocked.** No approval, promotion, account creation or execution.
All times below are UTC. The private recording starts December 30 at
16:02:33.126 and ends December 31 at 02:32:51.452. The 10 h 30 min 18 s
interval includes the actual 00:00 successor on all 28 symbols. The earlier
daytime recording does not. The original samples and operator analysis
were checked against the review copies. SQLite comparisons used consistent
snapshots and isolated replay. Raw prices, ticks and approval material stay local.

## What changed

The evidence narrows all ten exceptions to **the 16:24 minute on December 30**,
7 h 36 min before rollover. All nine affected spreads were positive in the
last sample before this minute, zero in the next sample and zero in 109
consecutive forming snapshots per symbol. At publication two D1 views agreed
with the then-current minute aggregates. The accepted OHLC never changed.

The terminal network journal, converted from Pakistan time, shows a connection
loss at 16:23:27.322, authorization at 16:23:59.176 and synchronization
at 16:24:00.013. A second loss occurred December 31 at 00:11:11.180 with
synchronization at 00:11:12.810. Both events fit between samples. The recorder's
zero disconnected samples do not establish continuous terminal connectivity.
The first event coincides with the only affected minute. The second precedes
the clustered later changes, but EURCHF already differed at 00:07:22.366.
Detection times bound when changes became visible. They cannot timestamp a
server-side edit.

Both later downloads matched each other. Reaggregating their minutes reproduced
their D1 prices, minimum spread and volume. For 18 symbols the full retained
minute fingerprints matched directly. For nine others, changing **only** the
16:24 spread back to zero in an in-memory comparison reproduced the exact
original full-session fingerprint. The new minute minimum need not equal the
daily minimum. Later ticks show positive spreads and corroborate the corrected
minute counts and minima. The nine original revision rows are all dated
December 30. The 616 repeated holds are not additional revisions.

GBPCHF had identical daily OHLC and spread (10 points at 0.00001 per point).
Its recorded D1, repeat and minute aggregate had 30,437 ticks. Later D1 and
minutes had 30,438. The first mismatch occurred at 00:11:28.241. The later
16:24 minute contains 32 ticks. Its first two bids occurred at +0.414 and
+4.990 seconds. Using the second bid as the minute open and counting 31 ticks
reproduced the saved minute fingerprint exactly. The revised minute opened
three points lower. No other minute or daily price adjustment was needed.
Daily raw tick counts can differ from platform bar volume. This finding uses
the affected minute and the stored aggregate, not a daily tick count assumption.

The best-supported explanation is incomplete terminal/feed history around
reconnection followed by resynchronization. The record proves a shared minute
and later source changes. One terminal cannot isolate broker-side edits from
local history repair. There is no evidence of the earlier stale D1 closes,
a rounding error or a rollover indexing race. D1 and M1 can share the same
initial defect. Their agreement cannot by itself certify the feed.

## Timing and operational limits

209 complete snapshots contain 5,852 symbol observations. There were 111
intervals exceeding 300 s, maximum 305.82 s, consistent with the slower
off-window cadence. The last pre-open sample was 0.483 s before opening.
21 samples covered the first 300 s. All 28 finalized exactly once by
+6.380 s. The first valid quotes requested after confirmation arrived by
+22.090 s. The first common valid batch finished by +22.28 s. Each required
prior FX close was confirmed before the corresponding opportunity. No order
was required by the reconstructed December 30 eligible crossings. These
are observed opportunities, not simulated trades.

The nine spreads and one volume changed after the frozen window. Waiting for
those corrections would have expired every such entry. No timer, tolerance,
price, cost rule or signal parameter was changed. Rejected observations
comprised 202 future and 36 stale ticks, including 33 future and zero stale
inside the window. Every rejection was followed by a valid observation.
No READY tick had negative age or age above 300 s. Both metals had 12 stale
samples each around the 21:57 to 23:00 (gold) or 23:01 (silver) minute gap.
This is consistent with a session break. Both had timely post-confirmation quotes.

Four failed clock checks preceded the window. Its 21 samples share one
successful check started 10.35 s before opening. There is no continuous
offset trace. Windows Time was running automatically, leap 0, stratum 5,
time.windows.com, last successful sync 01:05:24. The verbose query also
reported last error 2 (stale time data). Reference offsets ranged from
+0.1361710 to +0.1415217 s. The three current application checks passed.
Resolve the stale status before relying on continuous synchronization.

## Reconciliation and review

28 had timely observations, 18 kept their original finalized values, 16
also retained stable FX (AUDCAD and NZDCAD use USDCAD). Seven are clear of
both older and overnight holds. Three independent dry polls on a private
clone of the existing console feed each returned 10 READY. That feed had
18 older holds but did not contain the recorder's original values for
CHFJPY, EURJPY and GBPJPY. Keep those three under separate review too.
The production eligibility check returned false. No working copy should
be promoted from that count.

Both new history windows matched all 58,716 reviewed bars and appended 28
completed bars. All 18 original per-symbol digests still match their reviewed
prefix. December 28 CADJPY and the 17 December 29 cases are distinct from the
new session. Six symbols overlap the nine spread changes, and GBPCHF
overlaps separately. Across all dates there are 28 symbol/date issues on 21
symbols. AUDNZD's earlier trend class changed and CADJPY had an ineligible
raw crossing. No eligible crossing, entry or repeat/flip decision changed.
No new eligible December 30 signal emerged. A spread change still matters
to costs even when price signals agree.

The review CSV recommends 11 historical prefixes for individual consideration
and defers seven with later changes. No authorization extends to an appended
date or changed digest. Resolve the ten December 30 issues separately, with
special care for the volume witness outside the five-field strategy digest.
Require operator decisions, verified promotion to a separate copy, a clean
clock and three fresh complete eligible production checks. Do not backfill.

## Reproduction

Use the private review directory with the diagnostic snapshot, samples,
two download folders and local ticks. Run
`python validation/overnight_minute_check.py <review-directory>`.
It reads both windows, compares each full minute fingerprint and emits
only the affected minute and field names. It has no terminal connection.
See [sanitized results](results/paper_trading_3f4_overnight/) for the per-symbol
times, first changes, rejected quotes, FX sources, prior reviews and polls.

Four failing tests reproduced incorrect cross-date attribution and missed
volume-only changes. The analyzer now labels other sessions separately and
records the first change per field even during quarantine. Reanalysis of the
same file preserved all original findings. The cache compares known finalized
volumes on both retrievals, including multi-day catch-up. It never infers a
legacy volume. Two replays of the new downloads against an isolated diagnostic
copy produced exactly ten conflicts both times without rewriting a bar.
These repairs improve detection. They cannot guarantee a stable upstream feed.
