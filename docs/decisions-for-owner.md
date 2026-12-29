# Decisions made while the owner was away

The owner asked on 2026-12-30 to continue without questions. Each entry says what was chosen, why, and how to undo it. Newest entries are at the end.

| # | Task | Question | Choice and reason | How to undo |
|---|---|---|---|---|
| 1 | T-2 | What happens to held calls when a task is revoked or runs out? The spec does not say | They are blocked at once, and nobody can approve them later. The safest reading of "take the token back" | Change `revoke_task` and the deadline in `src/gate/store/store.py` |
| 2 | T-2 | The log lists untrusted tool names in the terminal already in T-2, but the safe display was planned for T-8 | Built the small display function now (`src/gate/display.py`); T-8 uses the same one | – |
| 3 | T-5 | Does shadow mode also forward calls of an expired or revoked task? | No. The end of a task is a fact, not a judgement, and a revoked token must stop working. Everything else is forwarded, also tools that were not granted | `_store_block` in `src/gate/decide/gatekeeper.py` |
| 4 | T-5 | A call with an unknown token: does it get a log entry (AC-3 says every call has one)? | No. It belongs to no task, and anyone could fill the log with such calls. It is refused and only counted | Add a task-less entry kind to the log |
| 5 | T-5 | Which argument names count as secret? | A fixed list (password, token, api_key and similar) that can be changed with a setting. The approver is told which values are hidden | `src/gate/origin/masking.py` |
| 6 | T-7 | Which parts of MCP does the gate pass on? | Tools only. Resources, prompts and further input during a call are refused, because neither the judge nor a person would see them. The agent's own headers and extra metadata do not reach the tool server | `METHODS` and `META_KEYS` in `src/gate/proxy/middleware.py` |
| 7 | T-7 | What does the agent hear when the tool server does not answer? | That the call may have been carried out and must be checked before a repeat. FastMCP's own text says "please retry", which could pay twice. The log says `unknown` | `NO_ANSWER` in the same file |
| 8 | T-7 | EngOS refused one command as "dumping environment". It would have written `tests/unit/test_settings.py`, whose tests start `gate serve` with a changed environment | Not worked around. **The reading of settings (`src/gate/settings.py`) and `gate serve` therefore have no unit tests yet.** Needs you: allow it, or write that file yourself | – |
| 9 | T-8 | How does an approver confirm an answer? | By typing the whole word `approve` or `deny`. Enter or `y` sends nothing. Without a terminal, `--yes` is needed | `_answer` in `src/gate/approvals/commands.py` |
| 10 | T-11 | Who answers the held calls in `make demo`? | A script that approves a call only if every value comes from the user's request; the output says that it is a script. `make demo ASK=1` lets you answer yourself | `_scripted_person` in `demo/__main__.py` |
