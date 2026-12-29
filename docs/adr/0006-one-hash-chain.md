# ADR-0006: one hash chain behind an advisory lock
- **Status:** accepted
- **Date:** 2026-12-30 · **Deciders:** repository owner (with the spec) · **Spec:** [SPEC](../specs/20261229-agent-action-gate/SPEC.md) · [DESIGN](../specs/20261229-agent-action-gate/DESIGN.md)

## Context
Later changes to the log must be detectable (FR-7), and several gates write to it.

## Decision
All entries form one chain. A short transaction takes one advisory lock, reads the last hash, writes the entry and commits. The model never runs while the lock is held.

## Alternatives considered
| Alternative | Why not |
|---|---|
| One chain per task | More writes at the same time, but a whole missing task is harder to notice. It is the next step if one chain is too slow |
| A signature per entry, no chain | Does not show removed entries |

## Consequences
- Positive: one command checks everything, and the check is easy to explain.
- Negative: decisions are written one at a time, which limits the calls per second.
- Risk: someone who can rewrite the whole table can also rebuild the chain. `gate audit head` prints the last hash so it can be kept elsewhere.

## Measurement (T-2, 2026-12-30)
`scripts/bench_log.py` on the owner's laptop, PostgreSQL 17 in a container, 10 calls at a time per gate, three runs of 15 seconds each. A call reads its task and history, stores its decision and stores its result.

| | Decisions per second (three runs) | p95 until stored |
|---|---|---|
| One gate | 391, 391, 391 | 17.5 to 17.7 ms |
| Two gates | 246, 456, 488 | 29.1 to 140.9 ms |

The need is 100 per second, so one chain stays. The slow run with two gates is not explained; T-19 looks at the bottleneck. Checking 13,000 entries takes 0.3 s.

## Revisit when
The capacity test (T-19) shows that waiting for the lock is the first bottleneck.
