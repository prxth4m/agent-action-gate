# PLAN: <feature name>
Spec: ./SPEC.md · Design: ./DESIGN.md · Base commit: <sha> · Branch: <name>

## Tasks
| ID | Owner agent | Goal | owned_paths | Depends on | ACs | Tests required | Parallel-safe | Size | Status |
|---|---|---|---|---|---|---|---|---|---|
| T-1 | backend_engineer | Contracts + schema migration (expand) | src/db/migrations/, src/api/schemas/ | – | AC-1 | migration up/down, contract | no | S | todo |
| T-2 | backend_engineer | Service logic | src/billing/ | T-1 | AC-1, AC-2 | unit, integration | yes | M | todo |
| T-3 | frontend_engineer | UI | web/src/billing/ | T-1 | AC-3 | component, e2e | yes | M | todo |
| T-4 | test_engineer | AC tests + traceability | tests/ | T-2, T-3 | all | — | no | M | todo |
| T-5 | reviewer (+ security_engineer) | Review | read-only | T-4 | all | — | yes | — | todo |
| T-6 | sre_engineer | Flags, metrics, alerts, runbook | deploy/, .github/ | T-2 | NFRs | config validation | yes | S | todo |
| T-7 | docs_writer | Docs + CHANGELOG | docs/, CHANGELOG.md | T-5 | — | — | yes | S | todo |
Status values: todo · in_progress · done (verified) · blocked (say why in the row). Keep this column current: it is what the next session and the orchestrator rely on.

Order: contracts/schemas → persistence → services → interfaces → UI → ops → docs.

## Traceability
| AC | Task(s) | Test(s) |
|---|---|---|

## Risky steps and rollback
| Step | Risk | Rollback |
|---|---|---|

## Human approvals needed
- [ ] <e.g. add dependency X>  - [ ] <run migration on staging>  - [ ] <push / open PR>

## Gate P checklist
- [ ] Every AC → task → test
- [ ] No overlapping owned_paths among tasks that can run in parallel
- [ ] Each task ≤ ~400 changed lines
- [ ] Every risky step has a rollback
