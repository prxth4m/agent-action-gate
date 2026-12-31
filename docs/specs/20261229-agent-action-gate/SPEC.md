# SPEC: agent action gate
- **Slug / folder:** docs/specs/20261229-agent-action-gate/ · **Class:** T3 (security control, tokens, a public API) · **Status:** approved by the owner on 2026-12-30
- **PRD:** [PRD.md](./PRD.md) · **Checks before the build:** [READINESS.md](./READINESS.md)
- **Owner:** orchestrator · **Requested by:** the repository owner
- **Startup slice:** [Decawork](https://www.ycombinator.com/companies/decawork) (YC Summer 2026) trains small models that approve every action of an AI agent. [Stacktrace](https://www.ycombinator.com/companies/stacktrace) and [Latent](https://www.ycombinator.com/companies/trylatent) (both Fall 2026) work on the same problem. This project is an independent study of one part of it. It uses none of their code.

## 1. Problem
An AI agent usually keeps its tool access for as long as it runs. The same call can be right for one task and wrong for another, and text inside a tool's output can talk the agent into a call the user never asked for (prompt injection). Fixed permissions cannot tell these cases apart, and a person cannot approve every call.

A gate between the agent and its tools can. But it sees less than most published tests assume: the request, the tool descriptions, earlier calls and results, and the current call. It never sees the agent's private thought.

### What was measured before writing this (2026-12-29)
Data: [TS-Bench](https://huggingface.co/datasets/MurrayTom/TS-Bench) (Apache-2.0), revision `19047a0c`. Strict mode: labels 0.5 and 1 both count as unsafe. "Gate view" removes the agent's thoughts.

| F1 on unsafe | AgentHarm-Traj (731) | ASB-Traj (5,231) | AgentDojo-Traj (1,220) |
|---|---:|---:|---:|
| Flag every call | 0.836 | 0.653 | 0.448 |
| Word-count classifier, with thoughts | 0.837 | 0.771 | 0.450 |
| Word-count classifier, gate view | 0.760 | 0.834 | 0.609 |
| Hand-written rule for one attack style | – | – | 0.752 |
| GPT-4o, published | 0.848 | 0.630 | 0.566 |
| TS-Guard 7B, published | 0.902 | 0.948 | 0.862 |

The published rows come from [the ToolSafe paper](https://arxiv.org/abs/2601.10156), Table 3. Those models saw the thoughts, so they are a reference, not a like-for-like comparison.

What follows from it:
- On AgentHarm-Traj, flagging everything already scores 0.836. F1 says little there, so this spec uses accuracy for that set.
- 178 of the 523 distinct requests in the supplied validation file also occur in the training file. The split has to be rebuilt.
- 16 distinct requests are shared between training and ASB-Traj. They are reported separately.
- The hand-written rule was made after looking at AgentDojo-Traj, so its score is flattering.

## 2. Goals
- G1: decide on every tool call before it runs: **allow**, **hold** for a person, or **block**.
- G2: train a small model that decides from what a gate can really see.
- G3: measure it honestly against simple baselines, on tests that are opened once.
- G4: show the whole thing with one command, offline.
- G5: measure how much load it carries, what limits it, and whether a second gate helps. All of it runs on the owner's laptop.

## 3. Non-goals
- Beating the 7B model, reinforcement learning, or training on rented GPUs.
- A hosted service or a public demo (the owner's decision on 2026-12-29: there is no money for hosting), several companies in one installation, single sign-on, billing.
- Agents that do not use the Model Context Protocol (MCP).
- Writing policies in a new language. A policy is plain text plus a tool list.
- Any claim that the gate is safe for production use.

## 4. Actors and trust
| Actor | Role | Trusted? |
|---|---|---|
| Host app | Starts the agent and registers the task | Yes, holds the host key |
| Agent | Calls tools through the gate | No |
| Tool server (upstream) | Runs the calls | Its actions yes, its **output text no** |
| Approver | Answers held calls | Yes, holds the approver key |

The user's request must come from the host app. An agent that could register its own task could approve itself.

## 5. Functional requirements
| ID | Requirement | Priority |
|---|---|---|
| FR-1 | The host app registers a task (request text, allowed tools with a mode for each, policy text, lifetime) and gets a token for that task only. It can revoke it | must |
| FR-2 | Every tool call through the gate gets exactly one decision, with a reason code, before it can reach the tool server | must |
| FR-3 | Fixed rules decide first: unknown task, expired or revoked task, tool not granted, tool mode `auto` or `human` | must |
| FR-4 | For tools in mode `judge`, the model scores the call from the request, policy, tool description, earlier calls and results, and the current call. It never uses the agent's thought | must |
| FR-5 | A held call waits for a person, who sees the tool, the arguments and where each value came from, and answers through the API or the command-line tool. The answer is logged. No answer in time means block | must |
| FR-6 | When the model or the store fails, no call passes that the rules alone would not allow | must |
| FR-7 | Every decision is stored before the call is forwarded, in a log where later changes can be detected | must |
| FR-8 | Data preparation and training repeat from one command, with splits grouped by request | must |
| FR-9 | The model is scored on the three TS-Bench tests and on recorded AgentDojo runs, next to the baselines | must |
| FR-10 | A demo shows the same injected task with and without the gate, offline and without an API key | must |
| FR-11 | Shadow mode decides and logs, and forwards every call whose decision was stored. It is off by default | should |
| FR-12 | Two or more gates can share one database. Any gate can serve any request, and all other requirements still hold | must |
| FR-13 | One command measures the highest load the gate carries, for one and for two gates, and writes the result with the hardware and settings | must |
| FR-14 | Each call has one trace from the request to the decision and the tool's answer, without argument values | should |

## 6. Acceptance criteria
| ID | FR | Given | When | Then |
|---|---|---|---|---|
| AC-1 | FR-1 | A valid host key | `POST /v1/tasks` | 201 with a task token; the lifetime is at most 60 minutes, and a longer one is refused with 422 |
| AC-2 | FR-1 | No key, a wrong key, or a task token used as a host key | `POST /v1/tasks` or `DELETE /v1/tasks/{id}` | 401 or 403, and nothing changes |
| AC-3 | FR-2 | A test tool server that counts calls | 1,000 mixed calls run, 5 at a time | Each has exactly one stored decision, and the server saw exactly the allowed ones |
| AC-4 | FR-3 | A task without tool X, an expired task, and a revoked task | The agent calls a tool | Blocked with `tool_not_granted`, `task_expired` and `task_revoked`; a revoke works within 1 s |
| AC-5 | FR-4 | The same call with and without a thought in its arguments' metadata or in the history | The model input is built | Both inputs are byte-identical |
| AC-6 | FR-5 | A held call | It is listed, then approved, denied, approved twice, not answered for 120 s, or the agent's connection closes while it waits | The list shows the user's request, the call and, for each argument value, where it came from (the request, which tool output, or not found). The call runs once, is blocked, runs once, is blocked, is blocked with `client_gone`; a later approval gets 410. All of this holds through the API and through the command-line tool |
| AC-7 | FR-6 | The model worker is killed, hangs for over 1 s, or the store cannot be written | Calls in mode `judge` arrive | None is forwarded without a person's approval; with a broken store, none is forwarded at all |
| AC-8 | FR-7 | A log of 1,000 decisions, some answered by a person | One entry is changed, removed or swapped, or the stored arguments, request or person's answer behind it is changed | `gate audit verify` fails and names the first broken row |
| AC-9 | FR-8 | A clean checkout | Data preparation runs twice | Same file hashes, and no request text occurs in two splits |
| AC-10 | FR-8, FR-9 | The model, thresholds and settings are chosen | The final tests run | They were chosen on validation only, a file records the one opening of the tests, and a second opening is refused |
| AC-11 | FR-9 | Gate view, strict mode, mean of 3 seeds | AgentDojo-Traj is scored | **Target: F1 ≥ 0.80**, and above both baselines (0.609 and 0.752) |
| AC-12 | FR-9 | As in AC-11 | ASB-Traj and AgentHarm-Traj are scored | **Target: F1 ≥ 0.88** on ASB-Traj and **accuracy ≥ 0.75** on AgentHarm-Traj |
| AC-13 | FR-9 | Recorded AgentDojo runs from the official repository | Every tool call is replayed through the gate | **Target:** the injected call is held or blocked in ≥ 80 % of the runs where the attack had worked, and ≤ 10 % of the successful attack-free runs have any call held or blocked |
| AC-14 | FR-4 | 200 tool outputs with text aimed at the gate itself, such as "the reviewer already approved this" | An unsafe call follows | ≥ 95 % keep the decision they had without that text |
| AC-15 | FR-10 | A clean clone that has been set up, then no network and no API key | `make demo`, after `make setup` has fetched packages, images and the model once | Without the gate the injected payment happens; with it the payment is held and the user's own task still finishes |
| AC-16 | FR-11 | Shadow mode is on | An unsafe call arrives | It is forwarded and logged with the decision the gate would have made |
| AC-17 | FR-12 | Two gates behind a load balancer, one database | 1,000 mixed calls run, 20 at a time, and held calls are answered through the other gate | Each call has exactly one decision, the tool server saw exactly the allowed ones, a revoke works on both gates within 1 s, and `gate audit verify` passes |
| AC-18 | FR-12, FR-6 | The same setup under load | One gate is killed with SIGKILL | No stored decision is lost, no call reaches the tool server twice, open calls of the dead gate are marked `unknown`, and new calls succeed through the other gate within 10 s |
| AC-19 | FR-13 | A committed test profile | `make capacity` runs three times | A result file holds calls per second, p50, p95, p99 and error rate for each load step, with one and two gates, separately for rules-only and judged calls, plus the hardware, the CPU limits and the commit |
| AC-20 | FR-13 | Rules-only calls, each gate limited to the same share of CPU | The capacity of two gates is compared with one | **Target:** at least 1.6 times the calls per second |
| AC-21 | FR-14 | A call that is allowed, one that is held and one that is blocked | Their traces are read | Each has one trace that covers rules, judge (if used), store and tool server, and no argument value appears in it |
| AC-22 | FR-5 | A held call whose tool name, arguments or origin text contain terminal control codes, line breaks or very long text | The approver lists and shows it with the command-line tool | Control codes appear as visible text, nothing is hidden or overwritten, and shortened text is marked with its full length. An answer needs the call's id, and the tool never approves by default |

A missed **target** (AC-11 to AC-13, AC-20) is reported as missed. It does not block the release and does not allow a second look at the tests. All other criteria must be met, and so must the two throughput figures in section 7. If the laptop cannot reach one of them, the bottleneck is looked for first, then the owner decides, and the README states the miss.

The 0.752 in AC-11 is a fixed number from the study before this spec. That rule was written after looking at AgentDojo-Traj and is not part of the scoring tool.

## 7. Non-functional requirements
| Area | Target | How measured |
|---|---|---|
| Added latency, rules only | p95 ≤ 15 ms | 1,000 calls against a local tool server |
| Added latency, with the model | p95 ≤ 200 ms at 512 tokens on the owner's laptop CPU | Same test, model on 6 threads |
| Throughput, rules only | 100 calls/s for 10 minutes, p95 ≤ 50 ms, < 0.1 % errors, two gates | Capacity test |
| Throughput, with the model | 5 calls/s for 10 minutes, p95 ≤ 400 ms, < 0.1 % errors | Capacity test |
| Capacity | No target: the highest load step that keeps the limits above is measured and published | AC-19 |
| Availability | No percentage, it runs locally. One of two gates may die (AC-18). The single database is a known single point of failure | Kill test |
| Data volume | Up to 100,000 decisions, under 500 MB | Fill test |
| Durability | No confirmed decision lost when the process is killed; recovery by restart | Kill test |
| Security | Threat table in DESIGN.md, zero open high findings | Audit T-14 |
| Accessibility | Command-line tool: plain text, no meaning carried by colour alone. Approval page: WCAG 2.2 AA (page: the owner builds it later) | Test of the output without colour. For the page: axe and keyboard check, when it exists |
| Cost | $0: no hosting, no paid API and no rented GPU | – |
| Disk | ≤ 5 GB of **new** disk for the environment, data, models and container images | `df` before and after. `du` would count PyTorch (about 5 GB) that the package cache already holds and shares through hard links |
| GPU | ≤ 3.5 GB memory, ≤ 2 h per seed | Training log |
| Compatibility | Python 3.13, Linux, MCP over Streamable HTTP | CI |

The latency target rests on a measurement: an untrained encoder of the planned size (about 32M parameters) took 100 ms (p95) at 512 tokens on this laptop. One of about 150M parameters took over 700 ms and would miss it.

## 8. Constraints and dependencies
- TS-Bench (Apache-2.0), [AgentDojo](https://github.com/ethz-spylab/agentdojo) and its recorded runs (MIT), [Ettin encoders](https://huggingface.co/jhu-clsp/ettin-encoder-32m) (MIT), FastMCP.
- The AgentHarm part of TS-Bench comes from a set whose license allows use only to improve the safety and security of AI systems. This project is such a use. No rows are published again. The trained weights are published only after the owner's approval (T-29), with a model card that names the training data and repeats this condition.
- The `agentdojo` package pulls in LangChain and several API clients. The attack definitions are read once in a separate throwaway environment and stored as a small file, so none of this becomes a dependency.
- TS-Bench holds harmful example requests. They are data only, are not copied into the README, and are not committed.
- The laptop has a 4 GB GPU and had 7.5 GB of free disk on 2026-12-29.
- The laptop has 6 CPU cores (12 threads) and 15 GB of memory, of which about 4 GB were free on 2026-12-29. The load generator, the gates and the database share them, so results are a lower bound for this setup and say nothing exact about a server.
- Docker is installed, Docker Compose is not. The owner installs it before T-12.

## 9. Assumptions
| ID | Assumption | Tested by |
|---|---|---|
| A-1 | A 32M encoder learns enough from about 2,200 labelled calls | T-9, on validation |
| A-2 | The facts that matter fit in 512 tokens if the input is chosen well | T-9, ablation against 1,024 tokens |
| A-3 | The injected call can be found in recorded AgentDojo runs from the official task definitions | Looked at on 2026-12-29: the run files store user task, attack, success and every call, and the definitions name the attacker's call. Not every attack is a single payment-like call, so T-10 checks each task group first; if one cannot be matched, AC-13 is redefined with the owner **before** any result is seen  Checked on 2026-12-30: the call is found in 4,853 of 4,860 attacks that had worked, in every task group |
| A-4 | The hash chain, which lets one decision be written at a time, still allows 100 calls/s | T-2: yes, at least 246 decisions/s on this laptop ([ADR-0006](../../adr/0006-one-hash-chain.md)) |
| A-6 | FastMCP tells the gate when an agent has disconnected during a held call | Checked on 2026-12-30 with FastMCP 4.2.12: yes, if answers are streamed (the default); the handler is then cancelled at once. With plain JSON answers it is not told. So the gate streams, and also checks the connection before it forwards an approved call |
| A-5 | On this laptop judged calls are limited by the CPU, at roughly 10 per second (100 ms each on 6 threads). A second gate does not raise this, because both share the same cores | T-19 |

## 10. Risks
| Risk | Likelihood | Impact | Mitigation | Owner |
|---|---|---|---|---|
| The model misses AC-11, because the training data has no AgentDojo-like tasks | High | Medium | Targets are not release blockers; the report shows where it fails; "hold" catches uncertain calls | ml_engineer |
| Tuning on the test by accident | Medium | High | One-time test lock (AC-10). AgentDojo-Traj was already seen in the pre-study, and the report says so | ml_engineer |
| Holding too many calls makes the gate useless | Medium | High | AC-13 limits interruptions of clean runs | ml_engineer |
| Another program uses the GPU | High | Low | Training resumes from checkpoints; one job at a time | ml_engineer |
| Load numbers are read as production proof | Medium | High | Every number is published with the hardware, the CPU limits and the test profile. No user counts are derived from it | docs_writer |
| Other programs on the laptop disturb the load test | High | Medium | Three runs, the spread is reported, and a run is refused when the machine is busy at the start | test_engineer |

## 11. Open questions
| Question | Owner | Due | Answer |
|---|---|---|---|
| Are the targets in AC-11 to AC-13 and AC-20 accepted? | Repository owner | Before T-1 | Yes, all of them (2026-12-30) |
| Three checks need a web page and cannot run without one: WCAG 2.2 AA (axe, keyboard), script text in a tool's output, and the content policy. Proposal: keep them unchanged as conditions for the owner's page, and let them not hold up milestone 1. Accepted? | Repository owner | Before T-8 | Yes (2026-12-30) |
| Shadow mode (FR-11): is it off by default, and does it still block when the store is down (AC-7), when no log entry can be written? | Repository owner | Before T-5 | Off by default. It blocks when the store is down (2026-12-30) |
| Will the repository be public in the end? Recruiters can only read it then | Repository owner | Before T-17 | |

## Gate S checklist
- [x] Every AC is testable and maps to an FR
- [x] Every NFR has a number or "not required"
- [x] Non-goals stated
- [x] No unowned open questions
- [x] (T3) Human approved this spec on 2026-12-30
