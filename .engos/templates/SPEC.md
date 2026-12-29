# SPEC: <feature name>
- **Slug / folder:** docs/specs/<YYYYMMDD>-<slug>/  · **Class:** T1 | T2 | T3  · **Status:** draft | approved | done
- **Owner:** orchestrator · **Requested by:** <who> · **Link:** <issue/ticket>

## 1. Problem
<Who has what problem, how we know (evidence/data), and what happens if we do nothing.>

## 2. Goals
- G1:
## 3. Non-goals (explicitly out of scope)
- NG1:

## 4. Actors & context
<Users/roles/services involved; current behaviour with file:line refs from explorer.>

## 5. Functional requirements
| ID | Requirement (testable, no implementation) | Priority (must/should/could) |
|---|---|---|
| FR-1 | | must |

## 6. Acceptance criteria
| ID | FR | Given | When | Then |
|---|---|---|---|---|
| AC-1 | FR-1 | | | |
| AC-2 | FR-1 | <unauthorized user> | <calls X> | <403, nothing changes> |

## 7. Non-functional requirements (numbers or "not required")
| Area | Target | How measured |
|---|---|---|
| Latency | p95 ≤ __ ms, p99 ≤ __ ms at __ RPS | load test / prod metrics |
| Throughput / peak load | __ RPS, peak factor __ | |
| Availability / SLO | __ % over 30 days | SLI: |
| Data volume & growth | __ rows/day, __ GB/yr | |
| Durability / RPO / RTO | RPO __, RTO __ | |
| Security & compliance | authz model, PII class, regs | |
| Accessibility | WCAG 2.2 AA | axe + manual keyboard |
| Cost ceiling | $__ / month | |
| Compatibility | API version, browsers, clients | |

## 8. Constraints & dependencies
## 9. Assumptions (each testable or owned)
## 10. Risks
| Risk | Likelihood | Impact | Mitigation | Owner |
|---|---|---|---|---|

## 11. Open questions
| Question | Owner | Due | Answer |
|---|---|---|---|

## Gate S checklist
- [ ] Every AC is testable and maps to an FR
- [ ] Every NFR has a number or "not required"
- [ ] Non-goals stated
- [ ] No unowned open questions
- [ ] (T3) Human approved this spec on <date>
