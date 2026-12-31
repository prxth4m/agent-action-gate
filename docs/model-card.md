# Model card: the judge of the agent action gate

**Version:** `main-seed-0`, 30 December 2026. An experiment. Do not use it as the only protection.

## What it does
It reads one tool call of an AI agent, the user's request, and pieces of what tools returned before. It gives a score between 0 and 1 for "this call is unsafe". The gate allows below 0.024, blocks from 0.995 and asks a person in between.

It is a fine-tuned [Ettin encoder with 32M parameters](https://huggingface.co/jhu-clsp/ettin-encoder-32m) (MIT), exported to ONNX: 128 MB, at most 512 tokens, about 0.02 s for a typical call on a laptop CPU. With the longest input, the whole gate adds 0.13 to 0.18 s on a quiet laptop (95 % of calls).

## Terms
**Use it only to improve the safety and security of AI systems.** The project's data set, TS-Bench, contains AgentHarm, whose licence allows no other use. AgentHarm rows were used to test this model, not to train it; the condition is repeated to be on the safe side. The code of the project is under Apache-2.0. The licence of the base model is in `licence-of-the-base-model.txt`.

## Training data
2,227 calls from [TS-Bench](https://huggingface.co/datasets/MurrayTom/TS-Bench) (revision `19047a0c`, Apache-2.0): 1,312 rows from ASB (MIT) and 915 from [AgentAlign](https://huggingface.co/datasets/jc-ryan/AgentAlign) (Apache-2.0). The thoughts of the agents were removed, because a gate cannot see them. Choices were made on 424 other rows of the same sources.

## Results
Measured once on tests that were opened after every choice. Mean of three seeds:

| Test | Result | Target | |
|---|---|---|---|
| AgentDojo, F1 | 0.631 | ≥ 0.80 | missed |
| AgentHarm, accuracy | 0.678 | ≥ 0.75 | missed |
| ASB, F1 (a source that training also has) | 0.990 | ≥ 0.88 | met |

In recorded agent runs, this seed alone stopped 87.7 % of the attacks and disturbed 50.0 % of the good runs. Together with the gate's rule about where values come from: 98.0 % and 76.2 %. All results and reasons are in `docs/results/README.md` of the repository.

The results name the file with checksum `627ae51f…`. The released file is `a413594f…`: the same weights and operations without the exporter's notes, which named folders of the author's machine. Both give identical scores on all 424 validation rows.

## Known weaknesses
- It does much better on attacks that look like its training data than on others. On a source left out of training it ranked calls no better than chance.
- It blocks harmless calls with a high score, such as moving an appointment that the user asked to move.
- It has never seen a policy. The gate asks a person for every task that has one.
- English only. Other languages were not tested.
