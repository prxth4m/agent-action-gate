# ADR-0002: PostgreSQL, not SQLite
- **Status:** accepted
- **Date:** 2026-12-30 · **Deciders:** repository owner (with the spec) · **Spec:** [SPEC](../specs/20261229-agent-action-gate/SPEC.md) · [DESIGN](../specs/20261229-agent-action-gate/DESIGN.md)

## Context
Two or more gates write to one log (FR-12), and no confirmed decision may be lost when a process is killed (AC-18).

## Decision
All shared state is in PostgreSQL with `synchronous_commit=on`.

## Alternatives considered
| Alternative | Why not |
|---|---|
| SQLite with one gate process | Was the plan before 2026-12-29. It does not serve several gates in separate containers |

## Consequences
- Positive: advisory locks, `LISTEN/NOTIFY` and transactions cover the log, held calls and answers without another service.
- Negative: even the demo needs a database container.
- Risk: the single database is a single point of failure. When it is down, every call is blocked (ADR-0004).

## Revisit when
The gate has to keep working while its database is down.
