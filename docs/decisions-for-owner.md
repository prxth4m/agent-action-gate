# Decisions made while the owner was away

The owner asked on 2026-12-30 to continue without questions. Each entry says what was chosen, why, and how to undo it. Newest entries are at the end.

| # | Task | Question | Choice and reason | How to undo |
|---|---|---|---|---|
| 1 | T-2 | What happens to held calls when a task is revoked or runs out? The spec does not say | They are blocked at once, and nobody can approve them later. The safest reading of "take the token back" | Change `revoke_task` and the deadline in `src/gate/store/store.py` |
| 2 | T-2 | The log lists untrusted tool names in the terminal already in T-2, but the safe display was planned for T-8 | Built the small display function now (`src/gate/display.py`); T-8 uses the same one | – |
