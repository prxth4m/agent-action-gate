# ADR-0001: an MCP proxy, not a wrapper in the agent
- **Status:** accepted
- **Date:** 2026-12-30 · **Deciders:** repository owner (with the spec) · **Spec:** [SPEC](../specs/20261229-agent-action-gate/SPEC.md) · [DESIGN](../specs/20261229-agent-action-gate/DESIGN.md)

## Context
No tool call may pass without a decision (FR-2). The agent itself is not trusted: text in a tool's output can take it over.

## Decision
The gate is a separate process that speaks MCP to the agent and MCP to the tool server. The agent gets a token for the gate and no credential for the tool server.

## Alternatives considered
| Alternative | Why not |
|---|---|
| A wrapper inside the agent's code | The agent's process can skip it, and each agent framework needs its own |
| A large model that judges each call through an API | It costs money and time per call, and private data leaves the machine |

## Consequences
- Positive: works with any MCP agent, and the agent cannot go around it as long as the tool server accepts only the gate.
- Negative: the gate never sees the agent's thoughts, and the host app has to register each task.
- Risk: a tool server that also accepts the agent directly makes the gate useless. The README names this as a condition.

## Revisit when
An agent that matters to this project does not use MCP.
