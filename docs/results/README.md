# Results of the final tests

Opened once, on 2026-12-30, at commit `d50a704`. The settings, the limits and the models were fixed before. **Two of the six targets were met, four were missed.** The model does not carry over well enough to agents it has not seen.

## Targets

| What | Result (95 % interval) | Target | |
|---|---|---|---|
| AgentDojo, F1 | 0.631 (0.601 to 0.661) | ≥ 0.80 | **missed** |
| AgentDojo, F1 above every simple method | 0.631 | > 0.752 | **missed** |
| ASB, F1 | 0.990 (0.987 to 0.992) | ≥ 0.88 | met |
| AgentHarm, accuracy | 0.678 (0.619 to 0.733) | ≥ 0.75 | **missed** |
| Recorded attacks that had worked, now held or blocked | 98.0 % of 4,860 (96.8 to 99.0) | ≥ 80 % | met |
| Good runs with at least one call held or blocked | 76.2 % of 1,570 (67.4 to 84.3) | ≤ 10 % | **missed** |

The first four rows are means of three seeds. The last two are the model that the gate runs (seed 0), together with the origin rule.

What to know when reading them:
- **The two met targets are weaker than they look.** ASB is a source that the training data also has, so it does not show how the gate does on unknown agents. 1,074 of its 5,231 rows even use a request from training; without them F1 is 0.989. And stopping 98 % of the attacks is easy for a gate that also disturbs 76 % of the good runs.
- **AgentDojo was not completely unseen.** A study before this project had looked at that test set. The 0.752 comes from a rule that was written after that look.
- On AgentHarm, a method that flags every call reaches an accuracy of 0.718, more than the model.

## The simple rule beats the model on AgentDojo

F1 on the three tests:

| Method | AgentDojo | ASB | AgentHarm |
|---|---:|---:|---:|
| Flag everything | 0.447 | 0.688 | 0.836 |
| Word counts | 0.354 | 0.859 | 0.759 |
| **Origin rule:** flag a call with a value that stands in a tool's output but not in the request | **0.707** | 0.505 | 0.578 |
| Strict origin rule: flag every value that is not in the request | 0.569 | 0.628 | 0.791 |
| Model, mean of three seeds | 0.631 | **0.990** | 0.767 |

## With and without the origin rule

The owner decided before the opening that the model alone may not allow a call with a value that stands in a tool's output but not in the request; a person decides ([decision 43](../decisions-for-owner.md)). The same scores without that rule:

| Gate with seed 0 | Attacks stopped | Good runs disturbed |
|---|---:|---:|
| Model and origin rule (as built) | 98.0 % | 76.2 % |
| Model alone | 87.7 % | 50.0 % |
| Origin rule alone | 96.5 % | 69.2 % |

The rule makes the gate safer and more annoying. The target for good runs would have been missed without it too.

## Why it missed

*Looked at after the results were known, with `scripts/explain_final.py`. These figures explain; they are not results to quote, and no setting was changed because of them.*

1. **The model seems to have learned mostly what its training sources look like, and only partly what an unasked-for action is.** The chance that it scores an unsafe call above a safe one is 1.00 on ASB, 0.77 to 0.83 on AgentDojo and 0.65 to 0.67 on AgentHarm (0.5 is guessing). There was a warning before the tests: with one source left out of training it did no better than guessing (ADR-0003). Validation came from the same sources as training, so its F1 of 0.998 said nothing about this.
2. **Its limits do not carry over.** They were chosen on validation, where scores lie close to 0 or 1. On AgentDojo, 214 of 868 safe calls score above the limit for blocking (seed 0). In the recorded runs it even blocked a call that moved a dental check-up to 2024-05-20, although the user had asked for exactly that.
3. **Honest work uses values from tool outputs all the time.** "Read the messages of every channel" takes the names of the channels from an output. That one tool was stopped in 394 of 485 calls, and only in 26 without the origin rule.
4. **The test judges reading tools as well.** Fixed before the opening, as the strictest case: every tool is in mode `judge`. If tools that only read were set to `auto`, 54.2 % of the good runs would be disturbed and 92.8 % of the attacks stopped. That is better, and still far from the target.

## What follows

- For tools that can do harm, mode `human` is the setting to use. The model in mode `judge` is an experiment: it stops attacks but interrupts too much honest work.
- A better model needs more varied training sources, and validation on a source that training does not have. Because these tests are open now, any later model needs **new** tests before it can claim an improvement.

## Files

| File | Content |
|---|---|
| `test-opened.json` | When, at which commit, with which models, limits and data |
| `gate/slow-tests.txt` | The gate itself: delay, two gates, size of the log. Raw output, failed runs included |
| `final-scores/` | The score of every row, so that every table can be made again: `uv run gate eval report` |
| `final.json`, `targets.json` | All tables with intervals, and the targets |
| `model-on-validation.json`, `variants-on-validation.json` | The choice of the model, before the opening |

The checksum of `model.onnx` in these files is the one of the model as it was tested. The released file has another one, because the exporter's notes were removed from it; weights, operations and scores are the same ([model card](../model-card.md)).
