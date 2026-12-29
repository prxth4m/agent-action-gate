# ADR-0004: failures hold or block, never allow
- **Status:** accepted
- **Date:** 2026-12-30 · **Deciders:** repository owner (with the spec) · **Spec:** [SPEC](../specs/20261229-agent-action-gate/SPEC.md) · [DESIGN](../specs/20261229-agent-action-gate/DESIGN.md)

## Context
The judge can crash or hang, the store can be down, a person may not answer, and an agent may disconnect.

## Decision
A failure never turns into `allow`. A judge that fails or needs more than 1 s means hold. A store that cannot be written means block. No answer within 120 s, or an agent that has gone, means block.

## Alternatives considered
| Alternative | Why not |
|---|---|
| Allow calls while a part is down | Whoever can make a part fail could switch the gate off |
| Block when the judge is down | Stops all work, although a person can still decide |

## Consequences
- Positive: no failure lets a call through that the rules alone would not allow (FR-6).
- Negative: a database outage stops every agent.
- Exception: shadow mode (FR-11) forwards calls that would be held or blocked. It is off by default, and it still blocks when the store is down, because the decision could not be logged (the owner's decision, 2026-12-30).

## Revisit when
Never without the owner. This is the main promise of the gate.
