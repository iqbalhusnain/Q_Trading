# Research protocol - ABC final cycle

Frozen at the start of this cycle (reference commit f9c2562). Parameters carried over
unchanged: D1, 28 instruments, z window 96, entry +-2, ER 96, vol 63, percentiles
2,000/500, strong/high = top tercile of both, 20-bar hold, close signal / next-open
execution, recorded bid/ask spreads, V1 primary policy (regime then lockout), V2
secondary (lockout then regime).

Strategies:
- A: enter against the extreme, hold 20 bars.
- B: same entry, exit at the first qualifying same-direction strong/high repeat,
  otherwise hold.
- C: same as B but flip into momentum (direction of the original extreme) and hold
  to the original scheduled exit.
A repeat is anchored to the accepted position, strictly inside the holding window
(the scheduled-exit boundary is excluded), and triggers at most once.

Hypotheses: H1 A has positive expectancy; H2 B improves expectancy; H3 B reduces tail
risk; H4 protection beyond exposure; H5 C improves over A; H6 C adds over B; H7 the
benefits are concentrated in extremes; H8 the repeat timing beats random exits;
H9 survives costs and chronological validation.

Tests: instrument-cluster bootstrap for paired estimates (event and equal-instrument
weightings separately), synchronized calendar-time blocks for portfolio-level
questions (125/250/500), BH correction across the declared families, ES95 as the
primary tail metric, randomized-exit placebo with matched holding distribution.
Acceptance as before (CI > 0, >= 200 opportunities, >= 15 instruments, survives
1.5x spread, leave-one-out), plus: the placebo must be beaten for H8.

Known limits: all data has been examined before; this is retrospective. No parameter
optimization. No strategies D/E in this cycle.
