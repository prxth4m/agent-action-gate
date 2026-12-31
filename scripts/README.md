# Scripts

Tools for single jobs. The gate does not need them to run.

| Script | What it does |
|---|---|
| `make_keys.py` | `make keys`: the keys and the database password for `compose.yaml` |
| `release/rehearse.py` | Installs, upgrades and goes back in a clean clone, with the commands of [the runbook](../docs/runbook.md) |
| `model/release.py` | Makes the files of a model release, or downloads and checks them |
| `check_drive.py` | Is the drive the limit of the load test? The same load with the database on it and in memory |
| `probe_drive.py` | How long the drive takes to confirm a write, without a gate |
| `bench_log.py` | How many decisions per second the log can store |
| `explain_final.py` | Why the final tests came out as they did, from the kept scores |
