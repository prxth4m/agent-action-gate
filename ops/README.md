# Settings of the services around the gate

[`compose.yaml`](../compose.yaml) mounts these files.

| File | For | Starts with |
|---|---|---|
| `nginx.conf` | Spreads calls over two gates. Never sends a call twice, and waits longer than a held call | `--profile two-gates` |
| `prometheus.yml` | Collects the numbers of the gates | `--profile monitoring` |
| `grafana/` | One dashboard: load, delay, verdicts and errors | `--profile monitoring` |
