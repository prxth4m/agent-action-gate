# ADR-0005: stateless MCP over HTTP, not sticky sessions
- **Status:** accepted
- **Date:** 2026-12-30 · **Deciders:** repository owner (with the spec) · **Spec:** [SPEC](../specs/20261229-agent-action-gate/SPEC.md) · [DESIGN](../specs/20261229-agent-action-gate/DESIGN.md)

## Context
Any gate must be able to answer any request (FR-12), and one of two gates may die (AC-18). FastMCP's documentation warns that sticky sessions are not reliable with MCP clients.

## Decision
The MCP endpoint runs with `stateless_http=True`. A gate keeps no task, approval or history in memory. A held call waits in the gate that received it, and the answer reaches that gate through PostgreSQL: `LISTEN/NOTIFY`, plus a look at the row every second.

## Alternatives considered
| Alternative | Why not |
|---|---|
| Sticky sessions at the load balancer | Not reliable with MCP clients, and a dead gate takes its sessions with it |
| A shared session store such as Redis | One more service for something PostgreSQL already does |

## Consequences
- Positive: gates can be added and killed at any time.
- Negative: every call reads its task from the database.
- Risk: a call that was held in a gate that dies is lost for the agent. It is never run later.

## Revisit when
Reading the task from the database is the first bottleneck in the capacity test (T-19).
