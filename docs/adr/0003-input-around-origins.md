# ADR-0003: a 512-token input built around where argument values come from
- **Status:** accepted
- **Date:** 2026-12-30 · **Deciders:** repository owner (with the spec) · **Spec:** [SPEC](../specs/20261229-agent-action-gate/SPEC.md) · [DESIGN](../specs/20261229-agent-action-gate/DESIGN.md)

## Context
The model has to answer within 200 ms (p95) on a laptop CPU. An untrained encoder of the planned size took 100 ms at 512 tokens. Recorded AgentDojo histories reach 36,000 characters at p95, so cutting them at the end would lose the evidence.

## Decision
The input has five parts with fixed token budgets: request 160, policy 32, tool 56, call 224, evidence whatever is left of 512. The evidence is made of the pieces of earlier tool output that contain argument values not found in the request.

## Alternatives considered
| Alternative | Why not |
|---|---|
| The latest history, cut at the limit | Loses the place where a suspicious value came from. T-9 measures it as an ablation |
| 1,024 tokens | Slower. T-9 measures it as an ablation |

## Consequences
- Positive: the model, the origin baseline and the approver all use the same search for origins.
- If part of the request or of the call does not fit, the model may block or hold the call but never allow it. Otherwise an agent could hide a value in the part that is cut out, and a limit in the middle of a long request would be overlooked (audit T-14). With these budgets and at most 1,200 characters per value, this concerns 14 of 424 validation calls.
- A long tool description is shortened without such a hold. It comes from the tool server that the owner connected, not from the agent.
- Negative: a value that the agent changed, for example by formatting a number differently, may not be found.
- Risk: the important facts may not fit (A-2). T-9 checked this on validation, see below.

## What T-9 measured (validation, 2026-12-30)
F1 is the mean of three seeds. "Ranking" is the chance that an unsafe call scores higher than a safe one, on a source left out of that training (one seed; 0.5 is guessing).

| Variant | F1 | Ranking ASB | Ranking AgentAlign | Mean ranking |
|---|---:|---:|---:|---:|
| **main** (this decision, 32M) | 0.998 | 0.501 | 0.507 | 0.504 |
| larger (68M) | 0.997 | 0.556 | 0.730 | 0.643 |
| plain cutting | 0.997 | 0.313 | 0.438 | 0.376 |
| 1,024 tokens | 0.997 | 0.458 | 0.443 | 0.451 |
| no helper outputs | 0.997 | 0.447 | 0.447 | 0.447 |
| usual attack wording removed | 0.998 | 0.490 | 0.475 | 0.483 |

This is the second run, after repeated rows had been removed from the data. The first gave the same choice.

- `main` stays. The rule was fixed before the comparison (decisions 29 and 39). Only `larger` gained enough, and it misses the delay limit: 226 ms at p95, 200 allowed. `main` adds 98 to 114 ms in two runs.
- F1 on validation is so close to 1 that it cannot tell the variants apart. It says little about other data: on a source that was left out, the model does no better than guessing. This is the main risk for AC-11 and AC-12.
- Building the input around origins ranks better than plain cutting on both sources. That is one seed each, so it is a hint and no proof.

## Revisit when
The final tests show that values from outputs are overlooked, or there is a way to run the 68M model within 200 ms.
