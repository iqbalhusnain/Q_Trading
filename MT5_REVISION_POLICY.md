# Revision policy v1 - pre-activation only

Store the original cache untouched. Each independent retrieval has a new,
exclusive private filename. The candidate journal retains source D1 opening
seconds, ingestion UTC, raw OHLC and converted spread. A successor opening
is required. A revised accepted row is never updated in place. The revisions
table links old and replacement payloads, source time and detection time.
No prospective information set is rewritten by this workflow.

## Review and approval

### 3F.5 grouped consent for the pinned initialization inventory

`REVIEW_ALL_CORRECTIONS.cmd` is an optional alternative to the individual
prompts in `REVIEW_PAPER_CORRECTIONS.cmd`. It covers only the 28 records
bound to manifest
`86cea973606145a29219caafc0bc0ba268688eeab6fb80808b5827400d074cf4`.
It checks the same production evidence before review and again after the
operator confirms. No record is preselected. Numbers follow the existing
date and symbol order and stay fixed across restarts. Omitting or excluding
an item leaves it unresolved.

Instead of 28 separate phrases, one typed phrase contains the selected count
and a short code from the displayed SHA-256. That full digest commits to
the ordered selection, signed scope, initialization purpose, complete
verified items, individual references and final reasons. Every receipt
contains the full group digest under its own signature. The grouped reader
reconstructs each digest from the signed members and rejects incomplete
groups. Earlier individual receipts remain valid. New corrections, changes
to evidence, and later sessions are outside the consent.

The writer uses one SQLite immediate transaction. Already signed rows are
skipped at selection. A duplicate discovered under the writer lock aborts
the entire new selection. The book is checked before commit and reopened
afterwards. If interrupted, reopen the launcher to determine the committed
state. Preserve both the private receipt book and its key. Never reset the
store to bypass a verification error. No selection promotes history or
starts paper observation.

### Existing individual review procedure

1. Run scripts/mt5_candidate.py twice with distinct new paths and the installed
   terminal path. Keep each file private and use one broker per directory.
2. Run scripts/mt5_revisions.py with original, candidate and repeat paths.
   The original and repeat open read-only. Any disagreement between candidate
   and repeat stops comparison. Compare with the recorded dispute, all subsequent
   closes, recomputed indicator history and eligible crossings. The script
   reports the exact private SHA-256 for each disputed series. Do not treat
   repeatability as permission to replace an accepted observation.
3. Keep every material change on hold until the operator approves the exact
   symbol and candidate. Use the original candidate file, never the original
   market cache. Record the operator decision reference and reason.

```powershell
python scripts/approve_mt5_revision.py $candidate $symbol --approve-digest $digest --reason $reason
```

4. Decisions are append-only numbered records. Restart verifies the approved
   prefix, allowing later additions. A mismatched digest, new dispute or changed
   approved prefix blocks use. Keep candidate files and decision records
   together. Compare again if the candidate itself has a disputed row.
5. Only use a working copy of the reviewed candidate for repeated readiness
   checks. Preserve every rejected working copy. Review any newly observed
   changes against independent downloads and record them separately before
   use. No approved candidate is automatically promoted to an account.

The workflow assumes trusted local operators and files. SHA-256 binds content
to the decision. It is not an operator signature. Keep prospective observations
separate under the exact versions originally available. No prospective runtime
or account migration is included.
