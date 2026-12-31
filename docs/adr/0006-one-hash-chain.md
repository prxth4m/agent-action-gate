# ADR-0006: one hash chain behind an advisory lock
- **Status:** accepted
- **Date:** 2026-12-30 · **Deciders:** repository owner (with the spec) · **Spec:** [SPEC](../specs/20261229-agent-action-gate/SPEC.md) · [DESIGN](../specs/20261229-agent-action-gate/DESIGN.md)

## Context
Later changes to the log must be detectable (FR-7), and several gates write to it.

## Decision
All entries form one chain. A short transaction takes one advisory lock, reads the last hash, writes the entry and commits. Since 2026-12-30, writes that wait at the same moment in one gate share such a transaction, each in a savepoint of its own (see below). The model never runs while the lock is held.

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

## Change: writes in groups (T-19, 2026-12-30)
The first load tests missed the 100 calls per second. The processors were half idle, but the laptop's SSD has phases of 9 to 17 seconds in which a sync takes about 8 ms instead of 0.8. It has them without the gate, too. With two syncs per call, one after the other, the gate fell behind, and after one second it blocks calls: 576 of 60,000 in ten minutes.

Writes that wait while another one is under way now share the next transaction. A slower disk only makes the groups larger. What stays the same: no caller gets an answer before the commit, and a write that fails takes back only itself. A group takes in no more writes after 0.2 seconds, so that other gates get the lock.

The alternative was not to wait for the disk when the result of a call is stored. That halves the syncs, but after a crash of the database the last results would be missing, and the origin rule needs them.

The review found the danger of this change: PostgreSQL answers the COMMIT of a transaction that it has given up with a rollback **and no error**. Writes would have been confirmed that were not stored. The state of the transaction is now checked before each commit.

## Revisit when
The capacity test (T-19) shows that waiting for the lock is the first bottleneck.
