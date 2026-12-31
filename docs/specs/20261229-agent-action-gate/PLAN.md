# PLAN: agent action gate
PRD: ./PRD.md · Spec: ./SPEC.md · Design: ./DESIGN.md · Base commit: 91e7c2d · Branch: engos/agent-action-gate

## Milestones
Each one ends in something that runs, with a README and a changelog, so the work can stop there. Why each one matters is in [PRD.md](./PRD.md). Finish one milestone, with its demo, before starting a task of the next, even where the dependencies would allow it.

| Milestone | Tasks |
|---|---|
| M1 · A gate with rules and human approval | T-1, T-2, T-4, T-5, T-7, T-8, T-11, T-12, T-20, T-26, T-27, T-28 |
| M2 · The model decides, with a measured result | T-3, T-6, T-9, T-10, T-21, T-13 to T-16, T-29, T-17, T-18 |
| M3 · Two gates and the load test | T-22, T-23, T-19, T-30, T-25, T-24 |

## Tasks
| ID | Owner agent | Goal | owned_paths | Depends on | ACs | Tests required | Parallel-safe | Size | Status |
|---|---|---|---|---|---|---|---|---|---|
| T-1 | backend_engineer | Skeleton, locked dependencies, contracts and reason codes, ADR files | pyproject.toml, uv.lock, Makefile, .gitignore, src/gate/__init__.py, src/gate/cli.py, src/gate/contracts/, docs/adr/, tests/unit/contracts/ | – | AC-1 | contract | no | M | done |
| T-2 | backend_engineer | PostgreSQL store, SQL files, hash chain with several writers, heartbeat, `gate audit verify`, `gate audit head` and `gate audit list`; first measure writes per second (A-4) | src/gate/store/, src/gate/display.py, scripts/bench_log.py, tests/conftest.py, tests/unit/store/, tests/unit/test_display.py | T-1 | AC-8, AC-17 | unit, two writers at once, kill test | yes | M | done |
| T-3 | data_engineer | Fetch TS-Bench by revision and checksum, build the gate view, regroup splits by request | src/gate/data/, configs/data.toml, tests/unit/data/ | T-1 | AC-9 | unit, repeat run | yes | M | needs_review |
| T-4 | backend_engineer | Tasks API: keys, tokens, grants, lifetime, revoke | src/gate/api/, tests/unit/api/, tests/unit/helpers.py | T-2 | AC-1, AC-2, AC-4 | unit, permission cases | yes | M | done |
| T-5 | backend_engineer | Rules and decision order, failing closed, shadow mode; the search for where an argument value came from | src/gate/decide/, src/gate/origin/, tests/unit/decide/, tests/unit/origin/ | T-2 | AC-4, AC-6, AC-7, AC-16 | unit, failure injection | yes | M | done |
| T-6 | ml_engineer | Scoring harness, three baselines, one-time test lock | src/gate/evaluate/, tests/unit/evaluate/ | T-3, T-5 | AC-10 | unit, known answers | yes | M | done |
| T-7 | backend_engineer | Stateless MCP proxy with the middleware; token check; granted tools only; one trace per call | src/gate/proxy/, src/gate/tracing/, src/gate/settings.py, src/gate/approvals/waiting.py, tests/unit/proxy/, tests/unit/tracing/, tests/unit/servers.py | T-4, T-5 | AC-3, AC-7, AC-21 | integration with a counting tool server | yes | M | done |
| T-8 | backend_engineer | Approvals: endpoints, waiting calls, and the command-line tool with the request, the arguments and the origin of each value (no page); first check how FastMCP reports a client that went away (A-6) | src/gate/approvals/, tests/unit/approvals/ | T-7 | AC-6, AC-22 | unit, race, client gone, control codes, output without colour | yes | M | done |
| T-9 | ml_engineer | Input builder, training, three seeds, ablations on validation, ONNX, judge worker | src/gate/model/, configs/model.toml, tests/unit/model/ | T-6 | AC-5, AC-9 | unit, byte-equal inputs, resume | yes | L | done |
| T-10 | ml_engineer | Replay of recorded AgentDojo runs; the 200 texts aimed at the gate | src/gate/replay/, tests/unit/replay/ | T-6 | AC-13, AC-14 | unit, one hand-checked run per task group | yes | M | done |
| T-11 | backend_engineer | Demo, first version: scripted agent, small tool server, injected invoice, without the gate and with rules plus human approval | demo/, tests/unit/demo/, Makefile, tests/conftest.py | T-8 | AC-6 | end to end | yes | M | done |
| T-12 | sre_engineer | CI with a PostgreSQL service, container file, Compose with one gate, metrics and health checks | .github/, Dockerfile, .dockerignore, compose.yaml, scripts/make_keys.py, src/gate/metrics.py, tests/unit/test_metrics.py | T-7 | AC-3 | config validation, CI run | yes | S | needs_review |
| T-20 | docs_writer | First README, changelog and a short recording of the demo (M1) | README.md, CHANGELOG.md, docs/media/ | T-11, T-12 | AC-6 | every command is run | yes | S | done |
| T-26 | test_engineer | Acceptance tests for everything in M1, and the latency test for rules only | tests/acceptance/, Makefile, pyproject.toml | T-11, T-12 | AC-1, AC-2, AC-3, AC-4, AC-6, AC-7, AC-8, AC-16, AC-21, AC-22 | – | no | M | needs_review |
| T-27 | security_engineer | Short audit of M1: tokens, permissions, the approvals API and command-line tool, the log | read-only | T-26 | AC-2, AC-6, AC-7, AC-8, AC-22 | – | yes | – | done |
| T-28 | reviewer | Independent review in a fresh process of everything built in M1 | read-only | T-20, T-27 | AC-3, AC-6, AC-7, AC-8 | – | yes | – | done |
| T-21 | backend_engineer | Demo, second version: the model holds the injected payment and lets the user's own payment through | demo/, tests/unit/demo/ | T-9, T-11 | AC-15 | end to end, offline | yes | S | done |
| T-13 | test_engineer | Remaining acceptance tests with one gate, now with the model; latency tests | tests/acceptance/ | T-10, T-21, T-28 | AC-1, AC-2, AC-3, AC-4, AC-5, AC-6, AC-7, AC-8, AC-9, AC-10, AC-14, AC-15, AC-16, AC-21 | – | no | L | needs_review |
| T-14 | security_engineer | Audit against the threat table; run it at depth deep (tokens and permissions) | read-only | T-13 | AC-2, AC-7, AC-8, AC-21 | – | yes | – | done |
| T-15 | reviewer | Independent review of the whole code diff in a fresh process, depth deep (T3), **before** the tests are opened | read-only | T-14 | AC-1, AC-3, AC-7, AC-10 | – | yes | – | done |
| T-16 | ml_engineer | Open the final tests once; tables, intervals and failure examples | docs/results/ | T-15 | AC-10, AC-11, AC-12, AC-13 | – | no | S | done |
| T-29 | sre_engineer | Prepare the model file with checksum for a release, let `make setup` fetch it, and run the demo from a clean clone. The owner publishes the release | configs/model-release.toml, scripts/model/ | T-16 | AC-15 | clean clone, wrong checksum | no | S | done |
| T-17 | docs_writer | README with results and limits; model card; changelog (M2) | README.md, CHANGELOG.md, docs/model-card.md | T-29 | AC-15 | every command is run | yes | S | done |
| T-18 | reviewer | Check every number in the README and the tables against the result files | read-only | T-17 | AC-11, AC-12, AC-13 | – | yes | – | done |
| T-22 | sre_engineer | Compose with two gates, nginx, Prometheus and one Grafana dashboard | compose.yaml, ops/ | T-18 | AC-17 | config validation | no | S | needs_review |
| T-23 | test_engineer | Acceptance tests with two gates; killing one gate under load | tests/acceptance/ | T-22 | AC-17, AC-18 | – | no | M | needs_review |
| T-19 | test_engineer | Capacity test: load generator, steps, one against two gates, three runs, the bottleneck | loadtest/, docs/capacity/ | T-23 | AC-19, AC-20 | unit for the statistics, repeat run | no | M | needs_review |
| T-30 | sre_engineer | Release rehearsal on the laptop: install the tagged version from a clean clone, check its health, back up the database, upgrade from the M2 version with its decisions kept, go back by restoring the backup; write the runbook (start, stop, check, typical faults, go back) | docs/runbook.md, scripts/release/ | T-19 | AC-15, AC-18 | every runbook command is run | no | S | needs_review |
| T-25 | docs_writer | README with capacity, a short write-up of the whole project, changelog (M3) | README.md, CHANGELOG.md, docs/write-up.md | T-30 | AC-19 | every command is run | yes | S | needs_review |
| T-24 | reviewer | Review of the M3 diff in a fresh process, depth deep, and of every capacity number | read-only | T-25 | AC-17, AC-18, AC-19, AC-20 | – | yes | – | todo |

If T-8 grows past 400 lines, split the command-line tool off into its own task.

## For the owner's page
No agent designs or builds a web page in this project (owner's rule, 2026-12-30).

| Task or requirement | What we build instead | Mark |
|---|---|---|
| T-8, FR-5, AC-6: approval page | Approvals API and command-line tool | page: the owner builds it later |
| Accessibility (SPEC section 7): WCAG 2.2 AA | Plain text output that works without colour | page: the owner builds it later; the check waits for it |
| Threat table: script text, content policy | Plain data from the API; control codes made visible (AC-22) | page: the owner builds it later; the checks wait for it |
| T-22: Grafana dashboard | Stays: a ready-made tool, not a website | – |

**What a page can use:**
- `GET /v1/approvals?status=open`: request, tool, arguments, origin of each value, reason, deadline.
- `POST /v1/approvals/{id}` with `approve` or `deny`. 409 means another answer was already given, 410 means too late.
- `gate audit list --json`: decisions and answers for a history view.
- `docs/results/final.json` and `docs/capacity/result.json`: numbers for a portfolio page.

**Two different pages:** a portfolio page is public and may use only the result files. A live approval page runs on the same machine as the gate and is served from its address. The approver key never goes into a public page.

## Traceability
| AC | Task(s) | Test(s) |
|---|---|---|
| AC-1, AC-2 | T-1, T-4 | tests/acceptance/test_tasks_api.py |
| AC-3 | T-7, T-12 | tests/acceptance/test_every_call_decided.py |
| AC-4 | T-4, T-5 | tests/acceptance/test_rules.py |
| AC-5 | T-9 | tests/acceptance/test_no_thought.py |
| AC-6 | T-5, T-8, T-11, T-26 | tests/acceptance/test_approvals.py |
| AC-7 | T-5, T-7 | tests/acceptance/test_fail_closed.py |
| AC-8 | T-2 | tests/acceptance/test_audit_chain.py |
| AC-9 | T-3, T-9 | tests/acceptance/test_data_repeatable.py |
| AC-10 | T-6, T-16 | tests/acceptance/test_final_once.py |
| AC-11, AC-12 | T-16 | docs/results/final.json, checked by the reviewer in T-18 |
| AC-13, AC-14 | T-10, T-16 | tests/acceptance/test_replay.py |
| AC-15 | T-11, T-21, T-29 | tests/acceptance/test_demo.py |
| AC-16 | T-5 | tests/acceptance/test_shadow.py |
| AC-17 | T-2, T-22, T-23 | tests/acceptance/test_two_gates.py |
| AC-18 | T-23 | tests/acceptance/test_two_gates.py |
| AC-19, AC-20 | T-19 | docs/capacity/result.json, checked by the reviewer in T-24 |
| AC-21 | T-7, T-13 | tests/acceptance/test_traces.py |
| AC-22 | T-8, T-26 | tests/acceptance/test_approver_cli.py |

## Risky steps and rollback
| Step | Risk | Rollback |
|---|---|---|
| T-16 opens the final tests | Cannot be repeated | None by design. It runs only after the audit (T-14) and the review (T-15) are clean and the settings are committed |
| T-9 trains on the shared GPU | Out of memory while another program runs | Resume from the last checkpoint |
| Each merge | A broken main branch | One pull request per task; revert its merge |

## Human approvals needed
- [x] PRD.md and SPEC.md, including the targets in AC-11 to AC-13 and AC-20 (2026-12-30)
- [x] `engos init` in this repository, which only the owner may run (2026-12-30)
- [x] Dependencies (2026-12-30): fastmcp, starlette, uvicorn, pydantic, onnxruntime, tokenizers, numpy, scikit-learn, psycopg, opentelemetry-sdk, opentelemetry-exporter-otlp-proto-http, prometheus-client; for training and export only: torch 2.16.0 (already in the local package cache, so it takes no new disk), transformers, onnx, onnxscript; for development only: pytest, ruff, mypy
- [ ] A GitHub repository and each push
- [ ] Publishing the trained weights as a release file (T-29), under terms that repeat the AgentHarm condition
- [x] Docker Compose installed by the owner (2026-12-30), and at least 7 GB free (≤ 5 GB for this project, 2 GB spare) before T-12
- [x] Container images: PostgreSQL, nginx, Prometheus, Grafana (2026-12-30)

## Gate P checklist
- [x] Every AC has a task and a test
- [x] No overlapping paths among tasks that can run in parallel
- [x] Each task is about 400 changed lines or fewer; T-9 and T-13 are the largest and are split if they grow
- [x] Every risky step has a rollback or says why not
