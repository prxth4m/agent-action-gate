# DESIGN: <feature name>
Spec: ./SPEC.md · Author: architect · Status: draft | approved · ADRs: docs/adr/NNNN-*.md

## 1. Drivers (ranked) and constraints
## 2. Current state (with file:line references)
## 3. Options considered
| Option | Summary | Pros | Cons | Risk | Effort | Reversible? |
|---|---|---|---|---|---|---|
| A (chosen) | | | | | | |
| B | | | | | | |
| Extend existing | | | | | | |
**Decision and why the others lose:**

## 4. Architecture
```mermaid
flowchart LR
  client --> api[API] --> svc[Service] --> db[(DB)]
```
Components, responsibilities, sync/async interactions, dependency direction.

## 5. Contracts
For each API/event: method + path/topic, auth scope, request schema, response schema, error codes + body, idempotency, pagination, limits, versioning/deprecation, compatibility rules.

## 6. Data model & migration
Entities, keys, constraints, indexes (← query patterns), growth, retention/deletion, consistency & isolation, tenancy.
Migration: expand → backfill (batched, resumable, throttled) → contract; rollback per step; lock-time estimate.

## 7. Capacity estimate
Peak RPS, read/write ratio, payload, storage/yr, first bottleneck, scaling path + trigger metric per step, caching (TTL, invalidation, stampede).

## 8. Failure modes
| Component | Failure | Detection | Blast radius | Mitigation | Test proving it |
|---|---|---|---|---|---|

## 9. Security & privacy (summary; full STRIDE in THREAT-MODEL.md)
## 10. Observability: logs, metrics (RED/USE), traces, SLIs/SLOs, alerts + runbooks
## 11. Rollout & rollback: flags, migration order, canary, mixed-version compatibility, kill switch
## 12. Cost
## 13. Test strategy hooks: contract tests, load test targets, failure-injection tests
## 14. Implementation outline (→ PLAN.md): ordered tasks, suggested owned_paths, parallel-safe flags
## 15. Risks & open questions

## Gate D checklist
- [ ] Every contract fully specified incl. errors and versioning
- [ ] Every NFR has a mechanism and a way to measure it
- [ ] Every high/critical threat has a mitigation
- [ ] Migration is zero-downtime with per-step rollback
