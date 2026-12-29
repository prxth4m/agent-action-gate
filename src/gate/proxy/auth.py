"""Checks task tokens for the MCP endpoint."""

from fastmcp.server.auth import AccessToken, TokenVerifier

from gate.api.keys import TASK_PREFIX, hash_token
from gate.store.store import Store, StoreUnavailable


class TaskTokenVerifier(TokenVerifier):
    """Lets in every token that belongs to a task, also an ended one.

    An agent with an ended task then gets a clear reason for each call instead of a bare 401. The
    decision itself is made per call, from the database.
    """

    def __init__(self, store: Store) -> None:
        super().__init__()
        self._store = store

    async def verify_token(self, token: str) -> AccessToken | None:
        if not token.startswith(TASK_PREFIX):
            return None
        try:
            task = await self._store.task_by_token(hash_token(token))
        except StoreUnavailable:
            # The gatekeeper will find the same and block the call with `store_unavailable`.
            return AccessToken(token=token, client_id="unchecked", scopes=[])
        if task is None:
            return None
        return AccessToken(token=token, client_id=str(task.id), scopes=[])
