# Load test

`make capacity` measures how many calls per second one gate and two gates carry, with rules only and with the model. It takes about 4 hours, and nothing else may use the machine. The result and what it means: [docs/capacity](../docs/capacity/README.md).

| File | Content |
|---|---|
| `profile.toml` | Rates, limits, targets and which processor belongs to which part |
| `__main__.py` | The whole test: three runs, saved after each step, `--resume` after a stop, `--quick` to try it out |
| `bench.py` | One setup: raises the rate until a limit breaks, then runs the highest one for ten minutes |
| `load.py` | Sends calls at a fixed rate, whether or not earlier ones were answered |
| `figures.py` | Percentiles, error rates and the summary |
| `stack.py`, `compose.yaml` | The gates in containers, with keys and a database of their own |
| `tools.py` | The tool server behind the gate, in a process of its own |
| `watch.py` | Who uses the processors, and what the database waits for |
