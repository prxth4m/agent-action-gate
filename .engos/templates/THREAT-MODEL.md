# THREAT MODEL: <feature/system>
Author: security_engineer · Design: ./DESIGN.md · Date:

## Data flow & trust boundaries
```mermaid
flowchart LR
  user((User)) -- TLS --> edge[Edge/API GW] --> api[API] --> db[(DB)]
```
## Assets & data classification
| Asset | Class (public/internal/confidential/restricted/PII) | Where stored | Who can access |
|---|---|---|---|
## Actors
Anonymous, authenticated user, other tenant, admin, internal service, compromised dependency, insider.

## STRIDE
| ID | Element/boundary | S/T/R/I/D/E | Threat | Likelihood | Impact | Risk | Mitigation | Verification test | Status |
|---|---|---|---|---|---|---|---|---|---|

## Abuse cases
## Residual risk & sign-off
