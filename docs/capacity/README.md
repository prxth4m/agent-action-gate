# How much load the gate carries

Measured on 31 December 2026 on a laptop (Intel i5-11400H, 6 cores, 15 GB of memory), at commit `6084a9e`. `make capacity` runs everything; all steps are in [`result.json`](result.json).

## Targets

Both speed targets are for two gates and ten minutes, with less than 0.1 % errors.

| What | Target | Run 1 | Run 2 | Run 3 | |
|---|---|---|---|---|---|
| Rules only, 95 % of calls within 50 ms | 100 calls/s | 100 | 120 | not reached | **missed** |
| With the model, 95 % of calls within 400 ms | 5 calls/s | 11.5 | 11 | 11.5 | met |
| A second gate, rules only (AC-20) | 1.6 times one gate | – | – | – | **not shown** |

A target counts as met only if every run met it. The third row has no figure: one gate did not keep the limit at 60 calls/s, the lowest rate of the test, in any of the three runs, so there is nothing to divide by. Before the repeat described below, run 1 gave a figure: for two minutes, one gate held 70 calls/s and two did not hold 100, so less than 1.43 times. That would be a miss. With the model, two gates carry 1.64, 1.57 and 1.64 times as much as one.

With rules only, no call failed in any counted step. The target was missed because calls were slow, not because they failed.

## All rates

A rate has to hold for two minutes; the highest one that did then runs for ten. The figures are what 95 % of the calls stayed below, in ms. Bold: over the limit.

**Rules only, limit 50 ms**

| | Calls/s | Run 1 | Run 2 | Run 3 |
|---|---:|---:|---:|---:|
| One gate, 2 min | 60 | **73.7** | **54.3** | **64.0** |
| Two gates, 2 min | 100 | 15.4 | 16.9 | **80.0** |
| | 120 | **87.0** | 16.1 | – |
| | 140 | **107.9** | **110.9** | – |
| Two gates, 10 min | 100 or 120 | 18.1 (100/s) | 19.1 (120/s) | – |

**With the model, the longest input it can take, limit 400 ms**

| | Calls/s | Run 1 | Run 2 | Run 3 |
|---|---:|---:|---:|---:|
| One gate, 10 min | 7 | 167 | 171 | 166 |
| Two gates, 10 min | 11 or 11.5 | 312 (11.5/s) | 283 (11/s) | 318 (11.5/s) |

## What limits it

**With rules only: the laptop's drive.** The middle call takes 13 ms in every step, also in those that failed, and a gate uses 39 to 55 % of its one processor. But the SSD has phases, often 10 to 25 seconds long, in which it confirms a write much more slowly. It has them without a gate, too: in [15 minutes with nothing but a small script](drive-alone.txt) there was one of 23 seconds with 10.6 ms per write instead of 1. Each call waits for two writes, the decision before it leaves and the result after it. If such a phase falls into a two-minute step, more than 5 % of the calls are slow. So whether a run reached the target was partly luck.

The check: the same load for five minutes, with the database on the drive and in memory, in turns (`scripts/check_drive.py`, [output](drive-check.txt)). The rounds with one gate ran while the laptop was in use, and the test marked two of them as disturbed. It explains the result and does not replace it, because a log in memory is lost at a power cut.

| 95 % of calls within | Drive | Memory | Drive | Memory |
|---|---:|---:|---:|---:|
| Two gates, 100 calls/s | **78.7** | 13.0 | **71.2** | 12.7 |
| One gate, 60 calls/s | **72.7** | 15.3 | **71.6** | 17.5 |

Both five-minute rounds with two gates on the drive were over the limit, too. That is one more reason to call the target missed.

The next change that would move it is a drive with steady write times. In the code, it would be not to wait for the drive when the *result* of a call is stored. That was not done: after a power cut the last results could be missing, and the origin rule needs them.

**With the model: the model.** A gate scores one call at a time and needs about 140 ms for the longest input, with three processors busy. Above 7 calls/s calls queue until they reach the time limit of one second. Such a call goes to a person, so nothing unsafe passes, but it counts as a failure here.

## What was measured again, and why

The test ran from 00:40 to 04:11. Another project on the same laptop ran tests until about 01:20, although the laptop should have been unused. Both rules-only setups of run 1 fall into that time, so both were measured again from 06:08 to 06:27, with the same code, image and profile. This was decided by the time alone and written down before the repeat (commit `2026152`). The first figures were known by then.

| Run 1, rules only | First time | Repeated |
|---|---|---|
| One gate, ten minutes | 60 calls/s | 60 calls/s not reached |
| Two gates, ten minutes | 100 calls/s not reached | 100 calls/s |

With the first figures the target would have been reached in one of three runs instead of two. It is a miss in both cases.

Three things to know about the repeat:
- The test itself had marked only one of the replaced steps as disturbed. It looks at processors only, and the other project may have used the drive. It would not have repeated the step with two gates.
- In the two replaced ten-minute steps of one gate at 70 calls/s, 306 of 84,000 calls were blocked because their decision could not be stored in time. No call was blocked in the counted ones.
- The two setups were marked for the repeat by hand in `result.json`, and the reason was written into it. No figure was changed.

The first figures are still in `result.json` under `aborted`, and as they were in commit `cc88c89`.

## How it was measured

- Calls arrive at a fixed rate, whether or not earlier ones have been answered. The time counts from when a call was due, so a stall is not hidden.
- Each gate container has the same limit: one processor for rules only, four for the model. Database, nginx, tool server and load generator have processors of their own.
- The load generator and the tool server used at most 0.36 of a processor each, so they were not the limit.
- Runs 1 and 3 begin with one gate, run 2 with two, so that a warm laptop does not always hurt the same setup.
- The calls with the model run in shadow mode, so that no call waits for a person. The gate decides and stores as always. A call that the model did not score in time counts as a failure when a step is judged. In `result.json` such calls stand under `not_scored` and are not part of `error_rate`.
- The model is `main-seed-0`. This test did not write that into the result; it does from now on.
- During the test, a step that did not hold is repeated only if other programs used more than one processor.

**What the test cannot say:** what one gate carries below 60 calls/s, how the gate does on a server, or with a database on another machine.
