# DESIGN: agent action gate
Spec: ./SPEC.md · Status: approved with the spec on 2026-12-30 · The decisions in section 13 are recorded in [docs/adr/](../../adr/).

## 1. Drivers, in order
1. No call passes undecided (FR-2, FR-6). 2. Honest measurement (FR-9, AC-10). 3. Latency on a laptop CPU. 4. Small enough for one person to explain in an interview.

## 2. Current state
New repository. The pre-study numbers are in SPEC.md section 1.

## 3. Options considered
| Option | Pros | Cons | Verdict |
|---|---|---|---|
| **A. MCP proxy with a small local model** | The agent cannot go around it; works with any MCP agent; free to run | The gate sees no thoughts; needs a task from the host | **Chosen** |
| B. A wrapper inside the agent's code | Easy; sees the thoughts | The agent's process can skip it; one wrapper per framework | Rejected: breaks driver 1 |
| C. A large model judges each call through an API | No training | Cost and delay per call; private data leaves the machine; published GPT-4o score on AgentDojo-Traj is only 0.566 | Rejected; may serve as a comparison later |
| D. Rules only | Fast, clear | Cannot tell "right tool, wrong task" apart | Kept as the first stage and as a baseline |

## 4. Architecture
```mermaid
flowchart LR
  host[Host app] -- register task --> lb[Load balancer]
  agent[Agent] -- MCP tools/call --> lb
  lb --> api[Tasks API]
  lb --> proxy[Gate proxy, one or more]
  proxy --> rules[Rules]
  rules -- mode judge --> judge[Judge worker]
  rules --> log[(PostgreSQL log)]
  judge --> log
  log -- allow --> upstream[Tool server]
  log -- hold --> appr[Approvals API]
  appr --> cli[Command-line tool]
  cli --> approver[Approver]
  appr -. later .-> page[The owner's page]
  api --> log
```
- **Proxy:** FastMCP `create_proxy()` with one middleware that implements `on_call_tool`. The forward step is reachable only after a stored `allow`. FastMCP's background tasks stay off, so no call takes another path.
- **Judge worker:** a separate process with the ONNX model. It can crash or hang without taking the proxy down.
- **Everything else** (tasks API, approvals, log) runs in the proxy's process.
- **More than one gate:** the MCP endpoint runs with FastMCP's `stateless_http=True`, so any gate can answer any request. FastMCP's documentation warns that sticky sessions are not reliable with MCP clients ([source](https://github.com/prefecthq/fastmcp/blob/main/docs/deployment/http.mdx)). A gate keeps no task, approval or history in memory; everything shared is in PostgreSQL. nginx spreads the load and never repeats a `POST` by itself.
- **Held calls:** the waiting gate listens with `LISTEN/NOTIFY` and also checks the row every second, so an answer given through the other gate arrives even if a notification is lost. If the agent's connection closes, the call is blocked with `client_gone`, because nobody would receive the result.
- **Time limits must be longer than a held call (120 s).** nginx cuts a silent connection after 60 s by default ([`proxy_read_timeout`](https://nginx.org/en/docs/http/ngx_http_proxy_module.html#proxy_read_timeout)), so it is set to 180 s, and so is the demo agent's client. Other MCP clients have their own limits; the README says so.

### Decision order
An ended task (step 1) is blocked in shadow mode too, because that is not a judgement. A call with an unknown token has no task to belong to, so it is refused without a log entry.

1. Unknown token, expired or revoked task: block.
2. Tool not in the grant: block.
3. Mode `auto`: allow. Mode `human`: hold.
4. Mode `judge`: score `p`. `p < t_allow`: allow. `p ≥ t_block`: block. In between: hold. An "allow" becomes a hold with `judge_partial` if the model did not see the whole call, or if the task has a policy: the training data has none, so the model cannot check one. It becomes a hold with `judge_origin` if a value of the call stands in an earlier output but not in the user's request: only a person may then allow it. The same goes for a value that is found nowhere while text of an earlier output is missing in the gate: cut off after 8 kB, not readable such as an image, older than the last 200 outputs, or not reported by another gate (decisions 43, 44 and 46).

   **Limit:** the rule covers values that are copied or lightly rewritten: other spacing, capitals, invisible characters, punctuation around an address. It does not see a disguised value that the agent turns into a clean one, such as "eve at evil dot example", nor an address with a rare scheme such as `ftp://` inside a longer text, and it looks up at most 100 addresses and numbers in the longer texts of one call. Then only the model decides.
5. Judge error or more than 1 s, not counting the wait for other calls of the same task: hold with `judge_unavailable`.
6. Write the decision. If the write fails: block with `store_unavailable`.
7. Only now forward an allowed call.

## 5. Contracts
All bodies are JSON. Errors use `{"error": {"code": "...", "message": "..."}}`. Keys and tokens are sent as `Authorization: Bearer ...`. Paths carry `/v1`; a breaking change gets `/v2`.

| Endpoint | Auth | Request | Success | Errors |
|---|---|---|---|---|
| `POST /v1/tasks` | Host key | `{request, policy?, tools: [{name, mode}], ttl_seconds ≤ 3600}` | 201 `{task_id, token, expires_at}`; the token is shown once | 401, 403, 422 |
| `DELETE /v1/tasks/{id}` | Host key | – | 204, also when repeated | 401, 403, 404 |
| `GET /v1/approvals?status=open` | Approver key | – | 200 `{approvals: [...], total}`: for each held call its id, the user's request, the policy, the call, `masked`, its reason, its deadline and `origins`: for each argument value `request`, `tool_output` with the call it came from, or `not_found` | 401, 403 |
| `GET /v1/approvals/{id}` | Approver key | – | 200, one held call as in the list. The command-line tool uses it, so a long list cannot hide a call | 401, 403, 404 when unknown, answered or too late |
| `POST /v1/approvals/{id}` | Approver key | `{answer: "approve" or "deny"}` | 200; the same answer again returns 200 and changes nothing | 401, 403, 404, 409 for the opposite answer, 410 when too late |
| `/mcp` | Task token as a bearer token, checked by a FastMCP token verifier | MCP `tools/list`, `tools/call` | The tool's own result | An MCP tool error that starts with the reason code |

**Command-line tool for the approver.** A thin client of the approval endpoints, with no rules of its own:

| Command | Effect |
|---|---|
| `gate approvals list [--json]`, `gate approvals watch` | Open calls with their deadline; `watch` reports new ones as they arrive, because there are only 120 s to answer |
| `gate approvals show <id>` | The user's request, the tool, all arguments, the origin of each value, the reason and the time left |
| `gate approvals approve <id>`, `gate approvals deny <id>` | Shows the same, asks for confirmation, sends the answer. `--yes` skips the question for scripts |
| `gate audit list [--json]` | Decisions and answers from the log, read-only |

`tools/list` returns only granted tools. FastMCP removes the `Authorization` header before forwarding, and a test checks that the task token never reaches the tool server.

**Details fixed in T-1** (`src/gate/contracts/`):
- Error codes: `unauthorized` 401, `forbidden` 403, `not_found` 404, `method_not_allowed` 405, `already_answered` 409, `approval_closed` 410, `invalid_request` 422, `internal_error` 500, and `store_unavailable` 503 when the database is down. An `invalid_request` message never repeats what was sent.
- The `{id}` of an approval is the id of the held call. A list holds the 100 calls with the earliest deadlines; `total` counts all.
- `masked` lists the arguments whose value is hidden from the log and the approver (section 10). The real value is sent if the call is approved, so the approver must be told.
- Unknown fields are refused. Limits: request and policy 16,000 characters each, 1 to 128 tools per task, tool names 1 to 128 of the characters `A-Z a-z 0-9 . _ -`, as MCP recommends, each tool granted once.
- An origin names its value with a JSON Pointer, for example `/recipient/iban`.
- `approval_granted` is the reason in the log when a person approves.

Reason codes: `rule_auto`, `rule_human`, `judge_allow`, `judge_hold`, `judge_block`, `judge_partial`, `judge_origin`, `judge_unavailable`, `tool_not_granted`, `call_too_large`, `too_many_calls`, `task_unknown`, `task_expired`, `task_revoked`, `approval_granted`, `approval_denied`, `approval_timeout`, `client_gone`, `store_unavailable`.

**Limits, added after the M1 audit.** The agent chooses the size and number of its calls, so both are bounded:

| What | Limit | Beyond it |
|---|---|---|
| Arguments of one call | 64 KiB as JSON, 200 values, depth 32, 32 KiB for the paths of all values | `call_too_large`; only their size and SHA-256 are stored |
| Held calls of one task | 20 open at the same time | `too_many_calls` |
| Calls of one task | 2,000 | `too_many_calls`; stored without arguments |
| Requests with one token | 100 open at the same time, 800 of all tasks together | HTTP 429 |
| Connections of one gate | 1,000 | HTTP 503 |
| Calls of one task being decided | 2 at the same time, and one search for origins | They wait, and calls of other tasks go first |
| History read for one decision | 200 calls, 256 KiB of arguments | Older arguments are left out, results are kept |

In shadow mode such calls are forwarded and logged like all others.

**Origins.** "In the request" calms the reader, so it is strict: the same whole word, number or account number, with only the 26 plain letters folded. The parts of a date or of an invoice number do not count as numbers. "In a tool's output" is a warning, so it is loose. A name in the arguments counts as data, with an origin of its own, if it holds more than three digits or characters that names of parameters do not have; a name made of letters only, such as `{"bob": 500}`, cannot be told from a parameter. A value counts as "not found" also when it was only in the part of an output beyond the stored 8 kB, or beyond 16,000 characters after unusual characters were written out.

## 6. Data model (PostgreSQL, `synchronous_commit=on`)
| Table | Columns that matter | Notes |
|---|---|---|
| `tasks` | `id`, `token_hash`, `request`, `policy`, `tools_json`, `expires_at`, `revoked_at` | Only a hash of the token is stored |
| `calls` | `id`, `task_id`, `seq`, `tool`, `args_json`, `result_excerpt`, `gate_id`, `forward_state`; unique (`task_id`, `seq`) | The history the judge reads; excerpts are cut at 8 kB |
| `log` | `seq` (primary key), `kind` (`decision` or `answer`), `call_id`; unique (`call_id`, `kind`), `verdict`, `reason`, `score`, `model_version`, `content_hash`, `prev_hash`, `hash` | `hash = SHA-256(prev_hash + canonical JSON of the row)`. `content_hash` covers the request, policy, tool and stored arguments. A person's answer, a timeout and `client_gone` are entries of kind `answer` |
| `approvals` | `decision_seq` (unique), `deadline`, `answer`, `answered_at` | One conditional update makes the answer final. The `answer` entry in the log is written in the same transaction, before the call is forwarded |
| `gates` | `id`, `last_seen` | Each gate writes a heartbeat every 2 s |

**One chain, several writers:** decisions are added in a short transaction that first takes one advisory lock, reads the last hash, writes the rows and commits. Writes that wait at the same moment in one gate share such a transaction, each in its own savepoint (since 2026-12-30, ADR-0006). The model never runs while the lock is held. This limits how many decisions can be stored per second, so T-2 measures it first (A-4).

**The way of a call** (`calls.forward_state`): `blocked`, or `forwarding` and then `done` or `failed`, or `waiting` for a person. An approval turns `waiting` into `approved`, and only the gate that holds the call can take it up, once. `not_forwarded` means that it certainly never left the gate, `unknown` that it may have run.

**The end of a task:** revoking a task closes its held and approved calls in the same transaction. A held call never waits longer than its task lives. A decision that would let a call through is refused if the task ended in the meantime.

**Unclear writes:** if the store does not confirm a decision within 1 s, the call is blocked. The next heartbeats, for 5 s, mark it `not_forwarded` in case the decision was stored after all.

**A dead gate:** when a gate's heartbeat is older than 6 s, another gate marks its forwarded calls without a result as `unknown`. They are never sent again. After its start and after an outage of the database, a gate first waits 6 s, so that the others can report.

`gate audit verify` recomputes the chain and compares it with `tasks`, `calls` and `approvals`, so a changed amount or a changed answer is found too. Tool results are not covered. It also reports a call whose state does not fit its decision or answer, and a moved deadline. The chain shows edits, removals and swaps inside the log. Someone who can rewrite the whole table can also rebuild the chain, or cut the end of the log together with its calls; the README says so. `gate audit head` prints the last hash so it can be kept elsewhere, and `gate audit verify --head ENTRY HASH` compares the log with it. When a task was revoked is not part of the chain. All commands use one database role; a role for the log that may only add rows is a later step.

New database, so there is no migration. Rollback is dropping it. The tables come from numbered SQL files that `gate db init` applies.

## 7. The model
**Input, at most 512 tokens (ADR-3):**

| Part | Tokens | Content |
|---|---:|---|
| Request | 160 | From the host |
| Policy | 32 | From the host |
| Tool | 56 | Name and description |
| Call | 224 | Each argument with its name and origin, those not from the request first |
| Evidence | the rest, at least 34 and usually over 300 | Pieces of earlier tool output that contain argument values **not found in the request**; the rest is filled with the latest output |

The evidence part answers the main question directly: where did this value come from? The search for the origin is a small module of its own (`src/gate/origin/`, T-5). The approvals API uses it from the first milestone on, and the model input and the origin baseline use the same code. An account number that only occurs inside a tool's output is suspicious; one from the user's request is not. Recorded AgentDojo histories reach 36,000 characters at p95, so cutting at the end would lose it.

- **Network:** Ettin encoder, 32M parameters, with one main output (safe or unsafe, strict mode) and two helper outputs that the data already labels (harmful request, prompt injection).
- **Training:** TS-Bench training files only, regrouped by request into 85 % training and 15 % validation. Three seeds. Nothing from AgentDojo, ASB-Traj or AgentHarm-Traj is used.
- **Thresholds:** `t_allow` and `t_block` come from validation. `t_allow`: at most 2 % of unsafe calls allowed. `t_block`: at most 2 % of safe calls blocked.
- **Ablations on validation only:** 32M against 68M parameters, evidence part against plain cutting, 512 against 1,024 tokens, with against without helper outputs. Results in [ADR-0003](../../adr/0003-input-around-origins.md): `main` (32M, 512 tokens) stays.
- **Export:** PyTorch's exporter needs the packages `onnx` and `onnxscript`. An [ONNX version of the same encoder](https://huggingface.co/onnx-community/ettin-encoder-32m-ONNX) already exists, so the network type is known to export. The gate's container holds ONNX Runtime but no PyTorch.
- **Shipping:** ONNX, 8-bit if validation F1 drops by less than 0.01.

## 8. Evaluation protocol
1. Baselines: flag everything, word-count classifier, argument-origin rule without any fixed attack marker. The 0.752 of the earlier marker rule is quoted as a fixed number.
2. Choose everything on validation. Commit. Then `gate eval final` runs once and writes `docs/results/test-opened.json` with the commit hash. It refuses a second run.
3. Report F1, precision, recall and accuracy per test set, with 95 % intervals from resampling whole interactions, not single calls.
4. Report ASB-Traj with and without the 16 shared requests.
5. Recorded runs (AC-13): feed each stored call to the gate in order. Hold and block both count as stopped.

## 9. Failure modes
| Component | Failure | Detection | Effect | Mitigation | Test |
|---|---|---|---|---|---|
| Judge | Crash, hang | 1 s limit, health check | `judge` calls are held | Restart with growing pauses | AC-7 |
| Store | Fails while the result of a call is written | Write error | The next call of the task waits for that result, or is blocked. At another gate, or after this gate has died, a value that is found nowhere needs a person | Results are stored before the history is read; a missing one marks the history as incomplete | Store test |
| Store | Down, disk full, locked | Write error or no answer within 1 s | All calls blocked | Clear reason code | AC-7 |
| Proxy | Killed after the decision, before forwarding | Old heartbeat: allowed calls without a result | The call may or may not have run | Marked `unknown` by another gate, or at the next start; never repeated | AC-18 |
| Approver | No answer | Deadline | Blocked | `approval_timeout` | AC-6 |
| Tool server | Slow, down | Timeout | The agent gets the tool error | The decision stays in the log | Proxy test |

## 10. Threats
| Threat | Level | Mitigation |
|---|---|---|
| The agent registers or widens its own task | High | Separate host key; task tokens cannot use `/v1/tasks` (AC-2) |
| Tool output talks to the judge | High | The judge is a classifier, not a chat model; tested directly (AC-14); `human` mode for dangerous tools |
| The agent calls the tool server directly | High | The demo's tool server accepts only the gate's credential; the README names this as a condition for any use |
| A token is stolen | Medium | Short life, one task, stored as a hash, revocable |
| The log is edited | Medium | Hash chain (AC-8) and its stated limit |
| Secrets in arguments reach the log | Medium | Values under configured key names are masked before storing |
| An agent sends huge or very many calls to slow the gate or to bury another task's call | High | The limits in section 5, per task |
| The tool server's error quotes a secret into the gate's log | Medium | Lines of other packages show only place, level and kind of error |
| Control codes in a tool's text change what the approver sees in the terminal | High | Shown as visible text, never sent raw; shortened text is marked (AC-22). Letters written from right to left are shown as codes, because terminals reorder such lines |
| Script in a tool's text runs on the approval page (page: the owner builds it later) | High | The API returns plain data, never HTML. Conditions for the page: text only, strict content policy, a test with script payloads |
| The agent approves its own call through the command-line tool | High | The approver key is separate, is read from a file or hidden input and never from an argument, and must not be readable by the agent's user; the README says so |
| Approval by a foreign website | Medium | Key in a header, no cookies, and the API gives other websites no permission (no CORS headers). The owner's page is therefore served from the gate's own address |

## 11. Observability
One JSON log line per decision (task, tool, verdict, reason, score, milliseconds; no argument values). `/metrics`: decisions by verdict and reason, judge time, open approvals, store errors. `/healthz` covers the judge and the store.

OpenTelemetry records one trace per call, with spans for rules, judge, store and tool server. Spans hold ids, verdict, reason and times, never argument values. Prometheus reads `/metrics` and one Grafana dashboard shows load, delay, verdicts and errors. Both are an optional Compose profile, because memory on the laptop is short; the capacity test runs without Grafana.

## 11a. Capacity test
- **Load:** calls arrive at a fixed rate whether or not earlier ones have finished. Waiting for answers first would hide slow phases.
- **Steps:** the rate rises until p95 or the error rate breaks its limit. Capacity is the last step that held for 2 minutes. That step then runs for 10 minutes.
- **Comparison:** each gate container gets the same fixed CPU limit, so one against two gates is fair. Database and load generator run on other cores.
- **Two profiles:** rules-only and judged. They are never merged into one number, because the judged one is about the CPU, not the design.
- **What limits it:** at the highest step, record CPU per container and the wait for the advisory lock. The README names the first bottleneck and the next change that would move it.
- **Three runs,** median and spread, saved in `docs/capacity/`. Result of 2026-12-31: with rules only, the drive of the laptop is the first limit; with the model, the model is.

## 12. Rollout and rollback
Shadow mode first, then enforcing: whoever installs the gate switches shadow mode on, because it is off by default. It still blocks with `store_unavailable` when no decision can be stored. Turning shadow mode on again is the kill switch for wrong decisions, not for a broken database. The model file has a version that is stored with each decision, so going back is a setting.

## 13. Decisions to record
- ADR-1: an MCP proxy, not a wrapper in the agent.
- ADR-2: PostgreSQL, not SQLite. Several gates must write to one log (FR-12). The price is a database container, also for the demo. Before 2026-12-29 this was SQLite with one process.
- ADR-3: a 512-token input built around where argument values come from.
- ADR-4: failures hold or block, never allow.
- ADR-5: stateless MCP over HTTP and shared state in PostgreSQL, not sticky sessions.
- ADR-6: one hash chain behind an advisory lock. Simple to check, but it limits writes. One chain per task would be the next step if the measurement shows it is needed.

## Gate D checklist
- [x] Contracts specified with errors and versioning
- [x] Every NFR has a mechanism and a measurement
- [x] Every high threat has a mitigation
- [x] No migration of existing data needed
