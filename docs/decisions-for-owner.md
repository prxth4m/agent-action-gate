# Decisions made while the owner was away

The owner asked on 2026-12-30 to continue without questions. Each entry says what was chosen, why, and how to undo it. Newest entries are at the end.

| # | Task | Question | Choice and reason | How to undo |
|---|---|---|---|---|
| 1 | T-2 | What happens to held calls when a task is revoked or runs out? The spec does not say | They are blocked at once, and nobody can approve them later. The safest reading of "take the token back" | Change `revoke_task` and the deadline in `src/gate/store/store.py` |
| 2 | T-2 | The log lists untrusted tool names in the terminal already in T-2, but the safe display was planned for T-8 | Built the small display function now (`src/gate/display.py`); T-8 uses the same one | – |
| 3 | T-5 | Does shadow mode also forward calls of an expired or revoked task? | No. The end of a task is a fact, not a judgement, and a revoked token must stop working. Everything else is forwarded, also tools that were not granted | `_store_block` in `src/gate/decide/gatekeeper.py` |
| 4 | T-5 | A call with an unknown token: does it get a log entry (AC-3 says every call has one)? | No. It belongs to no task, and anyone could fill the log with such calls. It is refused and only counted | Add a task-less entry kind to the log |
| 5 | T-5 | Which argument names count as secret? | A fixed list (password, token, api_key and similar) that can be changed with a setting. The approver is told which values are hidden | `src/gate/origin/masking.py` |
