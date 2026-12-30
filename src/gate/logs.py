"""The log lines of `gate serve`."""

import logging
from typing import TextIO

_LIBRARIES = ("fastmcp", "mcp", "uvicorn")


def configure_logs(stream: TextIO) -> None:
    """Send all log lines to one stream. Other packages may only say where and what kind.

    Their messages quote what a tool server or an agent has sent, and that may be a secret.
    """
    handler = logging.StreamHandler(stream)
    handler.setFormatter(_Quiet())
    root = logging.getLogger()
    root.handlers = [handler]
    root.setLevel(logging.WARNING)
    logging.getLogger("gate").setLevel(logging.INFO)
    for name in [*_LIBRARIES, *logging.root.manager.loggerDict]:
        if name.split(".")[0] in _LIBRARIES:
            # FastMCP brings its own output and takes its level from the environment.
            logger = logging.getLogger(name)
            logger.handlers.clear()
            logger.propagate = True
            logger.setLevel(logging.NOTSET)


class _Quiet(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        if record.name.split(".")[0] == "gate":
            return record.getMessage()
        error = record.exc_info[0] if record.exc_info else None
        kind = f": {error.__name__}" if error else ""
        return f"{record.levelname} in {record.name}, line {record.lineno}{kind}"
