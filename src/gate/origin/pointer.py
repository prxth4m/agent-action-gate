"""JSON Pointer, RFC 6901."""


def child(path: str, step: str | int) -> str:
    return f"{path}/{str(step).replace('~', '~0').replace('/', '~1')}"
