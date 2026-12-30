# ADR-0003: a 512-token input built around where argument values come from
- **Status:** accepted
- **Date:** 2026-12-30 · **Deciders:** repository owner (with the spec) · **Spec:** [SPEC](../specs/20261229-agent-action-gate/SPEC.md) · [DESIGN](../specs/20261229-agent-action-gate/DESIGN.md)

## Context
The model has to answer within 200 ms (p95) on a laptop CPU. An untrained encoder of the planned size took 100 ms at 512 tokens. Recorded AgentDojo histories reach 36,000 characters at p95, so cutting them at the end would lose the evidence.

## Decision
The input has five parts with fixed token budgets: request 96, policy 64, tool 64, call 256, evidence whatever is left of 512. The evidence is made of the pieces of earlier tool output that contain argument values not found in the request.

## Alternatives considered
| Alternative | Why not |
|---|---|
| The latest history, cut at the limit | Loses the place where a suspicious value came from. T-9 measures it as an ablation |
| 1,024 tokens | Slower. T-9 measures it as an ablation |

## Consequences
- Positive: the model, the origin baseline and the approver all use the same search for origins.
- If part of the call does not fit, the model may block or hold it but never allow it. An agent could otherwise hide a value in the part that is cut out (audit T-14). With 256 tokens for the call and at most 1,200 characters per value, this concerns 8 of 459 validation calls.
- Negative: a value that the agent changed, for example by formatting a number differently, may not be found.
- Risk: the important facts may not fit (A-2). T-9 checks this on validation.

## Revisit when
In T-9, 1,024 tokens or plain cutting does better on validation.
