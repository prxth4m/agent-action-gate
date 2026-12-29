# TEST PLAN: <feature name>
Spec: ./SPEC.md · Author: test_engineer

## Scope & environments
In scope / out of scope; environments (local, CI, containers); data setup and teardown.

## Cases
| ID | AC | Technique (BVA/EP/decision table/state/property/fault) | Level (unit/integration/contract/e2e/perf) | Case | Expected |
|---|---|---|---|---|---|
| TC-1 | AC-1 | BVA | unit | max+1 items | 422 + error code |

## Non-functional tests
Load (tool, script path, target RPS, thresholds), failure injection, security tests, a11y checks.

## Flakiness protocol
New tests run N=__ times / random order; pass criterion 100 %.

## Exit criteria
All ACs covered and passing; no open critical/high defects; flake rate 0 on new tests; coverage of changed lines ≥ __ %.
