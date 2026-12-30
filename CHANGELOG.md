# Changelog

## 0.1.0, not released

### Milestone 2: the model decides, with a measured result

- Mode `judge`: a small encoder (32M parameters, ONNX, CPU only) allows, holds or blocks a call. If it fails or takes more than a second, a person decides.
- The model alone never allows a call if a value comes from a tool's output and not from the request, if text of an output is missing in the gate, if it did not see the whole call, or if the task has a policy.
- Repeatable data, training and evaluation: `gate data prepare`, `gate model compare` and `build`, `gate eval`, `gate replay`.
- The final tests, opened once: **two of six targets met**. See [the results](docs/results/README.md).
- `make demo MODEL=...`: the demo with the model.
- The model can be released with checksums and a [model card](docs/model-card.md); `make setup` fetches it once it is published. It is not published yet.

### Milestone 1: a gate with fixed rules and human approval

- Tasks with their own short-lived tokens, a list of allowed tools and a mode for each. Tokens can be revoked.
- An MCP proxy over HTTP that decides on every tool call before it is forwarded, and passes on nothing but tool calls.
- Held calls that a person approves or denies with `gate approvals` or through the API. Each value is shown with where it comes from.
- A log in PostgreSQL in which later changes can be found (`gate audit verify`, `gate audit head`).
- A trial mode that decides and logs but stops nothing.
- Limits for the size and number of calls, so that one agent cannot stop the work of others.
- Metrics, a health check and one trace per call, without values of arguments.
- A container image and a Compose file with one gate and its database.
- `make demo`: the same poisoned invoice without the gate and with it, offline.
