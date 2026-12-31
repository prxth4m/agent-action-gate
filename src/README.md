# Source code of the gate

One Python package, `gate`. `gate serve` starts the service; the other commands are thin tools around the same parts.

| Folder in `gate/` | What it does |
|---|---|
| `contracts` | Every public message, verdict and reason code |
| `proxy` | The MCP side: agents connect here. The one place where calls are decided, held and forwarded |
| `decide` | One decision for every call, in a fixed order, that blocks if something fails |
| `origin` | Where a value came from: the user's request, a tool's output, or nowhere. Also hides secrets |
| `approvals` | Held calls: waiting for a person, the endpoints and `gate approvals` |
| `api` | Tasks and keys: the HTTP API for the host app |
| `store` | PostgreSQL: tasks, calls, the hash-chained log, grouped writes, `gate audit` and `gate db` |
| `model` | The small model: its input, training, export, and the process that runs it |
| `data` | Training and test data: download by checksum, reduce to what a gate sees, split |
| `evaluate` | Scores, simple methods to beat, and the final tests that open once |
| `replay` | What the gate would have done in recorded attacks |
| `tracing` | One trace per call, without values of arguments |

The reasons behind the design are in [docs/adr](../docs/adr) and [DESIGN.md](../docs/specs/20261229-agent-action-gate/DESIGN.md).
