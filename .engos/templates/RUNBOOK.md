# RUNBOOK: <service/feature>
Owner: <team> · On-call: <rota> · Dashboards: <links> · SLOs: <links>

## Deploy
1. Pre-checks (CI green, migrations applied in order, flag default OFF)
2. Command(s) a human runs, expected output
3. Canary: % and duration, metrics to watch, abort thresholds
4. Full rollout

## Verify
Smoke checks, key metrics and expected ranges, log queries.

## Rollback
Exact steps per component (flag off → previous release → migration contract steps are NOT rolled back automatically).

## Alerts
| Alert | Meaning | Likely causes | First actions | Escalate to |
|---|---|---|---|---|

## Common failures & fixes
## Backups & restore (RPO/RTO, last restore test date)
