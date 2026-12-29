"""POST /v1/tasks and DELETE /v1/tasks/{id}, for the host app."""

from uuid import UUID, uuid4

from starlette.requests import Request
from starlette.responses import Response
from starlette.routing import Route

from gate.api.http import ApiError, answer, read, require
from gate.api.keys import Keys, Role, hash_token, new_task_token
from gate.contracts import ErrorCode, TaskCreate, TaskCreated
from gate.store.store import Store


def task_routes(store: Store, keys: Keys) -> list[Route]:
    async def create(request: Request) -> Response:
        require(request, keys, Role.HOST)
        task = await read(request, TaskCreate)
        task_id, token = uuid4(), new_task_token()
        expires_at = await store.create_task(
            task_id=task_id,
            token_hash=hash_token(token),
            request=task.request,
            policy=task.policy,
            tools={tool.name: tool.mode for tool in task.tools},
            ttl_seconds=task.ttl_seconds,
        )
        return answer(TaskCreated(task_id=task_id, token=token, expires_at=expires_at), 201)

    async def revoke(request: Request) -> Response:
        require(request, keys, Role.HOST)
        if not await store.revoke_task(path_id(request)):
            raise ApiError(ErrorCode.NOT_FOUND, "There is no such task.")
        return Response(status_code=204)

    return [
        Route("/v1/tasks", create, methods=["POST"]),
        Route("/v1/tasks/{id}", revoke, methods=["DELETE"]),
    ]


def path_id(request: Request) -> UUID:
    try:
        return UUID(request.path_params["id"])
    except ValueError:
        raise ApiError(ErrorCode.NOT_FOUND, "The id in the address is not valid.") from None
