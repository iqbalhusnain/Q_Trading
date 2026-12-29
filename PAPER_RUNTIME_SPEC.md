# 3E paper runtime specification

Baseline 9dca3b1. Scope ends before 3F. The frozen paper protocol,
account specification, recovery contract and MT5 revision policy still apply.

## Boundaries

Mode | Permitted behavior
--- | ---
PAPER_INACTIVE | Default. Local heartbeat only.
DIAGNOSTIC | Read-only terminal and data-quality inspection.
DRY_RUN | Terminal polling and local market diagnostics. A separate synthetic harness exercises financial events.
PAPER_ACTIVE | Refused. No 3F authorization mechanism exists in this build.
RECOVERY_REQUIRED | Suspended. Operator review and verification required.

The terminal monitor receives no account handle. Its only provider is the
read-only adapter. It acquires a process-held poll lock, refreshes a private
cache and journals the observed opening for each instrument. The initial
observation establishes a baseline without creating pending trades. Later
sessions are keyed by symbol and observed broker opening. The monitor
computes eligible Strategy C crossings and regime diagnostics. A stale
opening or unexplained gap cannot advance the observation cursor. Terminal
loss is recorded and the next poll reconnects. This diagnostic process does
not drive the executable event consumer. That connection remains locked.

The executable consumer accepts isolated runtime_lab accounts in the
SYNTHETIC_TEST environment only. It uses PortfolioAccount, the shared
JournalCoordinator subclass of PortfolioCoordinator, StrategyCInstrument,
production order management, LastMarket, valuation, SQLite recovery and
online backup. The same journal coordinator powers historical replay.
No separate order matcher, P&L calculator or signal generator was added
to the execution path.

## Clock and state model

A session has two durable financial boundaries.

1. The opening batch records actual candidate quotes, decision-time marks,
   FX provenance, executed and missed intents and updated strategy states
   in one transaction. The runtime_open row holds the outstanding session.
   A restart restores that exact boundary. An already committed opening
   cannot be posted twice.
2. A later observed local opening confirms the previous D1 close. Completion
   appends the local indicator deltas, decisions, signal timestamp, journal
   checksum, closing marks and daily valuation. The same transaction removes
   the outstanding opening. Its accounting date is the completed session.
   The canonical 23:59:59 UTC mark label is a ledger convention. Actual
   confirmation and observation timestamps are separate fields.

Use one union date per batch and only participating symbols. Absent
instruments do not advance holding bars. The consumer uses the event
producer's confirmed sessions. Market verification belongs to the adapter
and session witness. The fixture provides explicit successor events and a
weekday calendar. No Pakistan midnight timer is used.

The scheduled open is a reference. A signal must already have been observed
at decision time. Quotes must be observed at or after the decision, originate
at or after the scheduled open and be no older than 300 seconds at execution.
The engine chooses the first valid candidate in observation order. Buy
at ask and sell at bid. Latency is measured from the original due timestamp.
Slippage is signed against the D1 opening bid, including spread for buys.
There is no separate spread charge. The deterministic fixture uses a
two-second confirmation, four-second decision and later observation.
These delays are test inputs, not future policy settings.

An outage or explicit pause expires new entries. A missed momentum
opportunity leaves only risk reduction eligible. A scheduled liquidation
with no quote remains due. A new valid quote may liquidate it in the same
session, even after restart. A later-session liquidation retains the original
reference and delay. Missing FX blocks affected fills. No offline historical
entry is constructed. Decision FX uses the previous available close and
marks use the completed date under the existing account conventions.

## Initialization and integrity

The future initialization helper requires the complete canonical universe,
READY rows, absence of unresolved cache revisions and approval records
for the four reviewed names. Its caller supplies the verified cache and
the corresponding readiness observations. It hashes the selected warm-up
series. The resulting inactive USD 100000 file has a distinct run and
environment, a flat position book and no inherited financial session.
The seed populates indicator arrays without submitting old signals to the
strategy lifecycle. Seed version, dataset digest, age limit, frozen strategy
and protocol persist. The start timestamp remains null. Once set, the schema
prevents updates. Setting it is outside this assignment.

The independent verifier reads SQLite without production financial imports.
It validates the seed and session checksums, FX and price observations,
local clocks, first executable quotes, latency and slippage, ledger identities,
cash, positions, sleeves, exposure, P&L, daily equity and compact strategy
state. The recovery manager additionally verifies the checkpoint digest.
The consumer independently checks committed state on recovery, before
execution and around completion. A discrepancy writes a durable event
and suspends processing when the database is writable. SQLite integrity
failure may require external diagnostics. There is no automatic repair.

Reconciliation replays the committed prefix. It is intentionally conservative
and becomes more expensive as sessions accumulate. Long-running unattended
operation and storage sizing still need readiness review. No prospective
performance claim follows from the simulated results.
