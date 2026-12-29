# Checks before the build: agent action gate
**Date of all checks:** 2026-12-29 · [PRD](./PRD.md) · [SPEC](./SPEC.md) · [PLAN](./PLAN.md)

We assumed that the build had failed halfway, listed the likely causes, and checked each one that can be checked without building. Nothing large was downloaded, installed or paid for.

**Verified** = seen in the source or on the laptop. **Open** = can only be known later; the task that answers it is named. **Blocked** = waits for the owner.

**Result on 2026-12-29:** 9 verified, 10 open, 1 blocked. Rows 11 and 13 were answered on 2026-12-30. Work can start with T-1 after the approval and `engos init`. Docker Compose is needed from T-12 on.

| # | Why the build might fail | Status | What we saw, or who answers it |
|---|---|---|---|
| 1 | The training data is gone, closed or not allowed | Verified | [TS-Bench](https://huggingface.co/datasets/MurrayTom/TS-Bench): open without login, Apache-2.0, 45 MB, revision `19047a0c`. Parts come from ASB (MIT) and AgentHarm, whose licence allows only AI safety and security use. This project is such a use; the README must repeat the condition |
| 2 | The base model is gone or cannot be exported | Verified | [Ettin 32M](https://huggingface.co/jhu-clsp/ettin-encoder-32m): MIT, 128 MB. An [ONNX version](https://huggingface.co/onnx-community/ettin-encoder-32m-ONNX) of the same model exists. The 68M version (274 MB) is the spare |
| 3 | The recorded attacks cannot be used | Open | [AgentDojo](https://github.com/ethz-spylab/agentdojo): MIT, 36,679 run files, 426 MB unpacked, 38 MB packed. The files hold the task, the attack, its success and every call. Looked at 12 runs from the banking group; the other groups are checked in T-10 |
| 4 | The proxy library cannot do what the design needs | Verified | FastMCP 4.2.12: `create_proxy`, `on_call_tool` and stateless HTTP are in its current documentation. It does not pass the agent's token on to the tool server |
| 5 | A library does not support Python 3.13 | Verified | Current packages exist for onnxruntime 1.32.0, psycopg 3.3.11, OpenTelemetry 1.46.2 and transformers 5.27.1. Not installed together yet; T-1 does that and commits the lockfile |
| 6 | A held call is cut off by a timeout | Verified | nginx stops waiting after 60 s by [default](https://nginx.org/en/docs/http/ngx_http_proxy_module.html#proxy_read_timeout). The design now sets 180 s, above the 120 s a person has |
| 7 | PyTorch does not fit on the disk | Verified | Version 2.16.0 is already in the package cache and is shared, so it takes no new space |
| 8 | Containers cannot run | Verified | Docker 29.9.2 runs and the image `postgres:17-alpine` is present |
| 9 | The project costs money | Verified | No paid service, API or hosting anywhere in the plan |
| 10 | The training data may not be published again | Verified | Not needed: the repository holds code, scores and the model card. Each user downloads the data |
| 11 | Docker Compose is missing | Verified | The owner installed version 5.6.1 on 2026-12-30 |
| 12 | The disk runs full | Open | 7.3 GB free, 95 % used. The project needs up to 5 GB of new space, and at least 7 GB must be free before T-12. Just enough today, so the owner should free a few GB. Checked again before T-12 |
| 13 | One decision written at a time is too slow for 100 calls/s | Verified | T-2 measured at least 246 decisions/s (A-4) |
| 14 | The gate does not notice that an agent has gone, and later runs its payment | Closed | FastMCP reports it (A-6), and the gate also checks the connection before it forwards. Tests: `tests/unit/proxy/`, the ones on hanging up |
| 15 | The model learns too little from about 2,200 examples | Open | T-9, on validation (A-1). Milestone 1 does not need the model |
| 16 | The important facts do not fit in 512 tokens | Open | T-9 compares with 1,024 (A-2) |
| 17 | Memory or the graphics card is busy | Open | About 3 GB of 15 GB memory available, no swap, and 2.2 of 4 GB of the graphics card in use by other trainings. Training (T-9) and the load test (T-19) wait until those are finished |
| 18 | Two gates are not 1.6 times faster on one laptop | Open | T-19. The load generator, database and gates share 6 cores. A miss is published with the bottleneck |
| 19 | Others cannot get the trained model, so the demo of milestone 2 fails on a clean clone | Open | T-29 prepares a release file. The owner approves it and its terms, because part of the training data allows only safety and security use. Without approval, only the demo of milestone 1 runs for others |
| 20 | 5 judged calls/s is not reached, because the database and the load generator also need cores | Open | The 100 ms measurement used 6 threads and nothing else was running. T-19 |
