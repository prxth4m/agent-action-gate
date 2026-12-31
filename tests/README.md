# Tests

`make test` runs all but the slow ones in about 3 minutes. It needs Docker, because the tests use a real PostgreSQL. `make slow` runs the rest: real time limits, the added delay, two gates of which one is killed, and 100,000 decisions.

| Folder | Content |
|---|---|
| `acceptance/` | The acceptance criteria of [SPEC.md](../docs/specs/20261229-agent-action-gate/SPEC.md), from outside. [PLAN.md](../docs/specs/20261229-agent-action-gate/PLAN.md) says which file covers which |
| `unit/` | Single parts, in the same folders as in `src/gate`, also with hostile input |
| `fixtures/` | A tiny model, so that the tests need no trained one, and the script that made it |

The slow test for the 15 ms delay fails when the drive of the machine is slow. The target was missed, so the test stays as it is.
