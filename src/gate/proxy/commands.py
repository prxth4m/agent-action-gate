"""`gate serve`."""

import argparse
import logging
import sys
from typing import Any

MAX_CONNECTIONS = 1000


def register(subparsers: Any) -> None:
    serve = subparsers.add_parser("serve", help="run a gate")
    serve.add_argument("--host", default="127.0.0.1", help="address (default: 127.0.0.1)")
    serve.add_argument("--port", type=int, default=8080, help="port (default: 8080)")
    serve.set_defaults(run=_serve)


def _serve(args: argparse.Namespace) -> int:
    import uvicorn

    from gate.logs import configure_logs
    from gate.model.package import PackageError
    from gate.proxy.app import build_app
    from gate.settings import Settings, SettingsError
    from gate.tracing import configure

    try:
        settings = Settings.from_env()
    except SettingsError as error:
        print(f"The gate does not start: {error}.", file=sys.stderr)
        return 2
    try:
        app = build_app(settings)
    except PackageError as error:
        print(f"The gate does not start: {error}.", file=sys.stderr)
        return 2
    configure_logs(sys.stdout)
    logger = logging.getLogger("gate")
    if settings.shadow:
        logger.warning("SHADOW MODE: calls are logged but not stopped")
    if settings.model is None:
        logger.warning("no model: calls in mode judge wait for a person")
    if settings.upstream_key is None:
        logger.warning("no key for the tool server: whoever can reach it can go around the gate")
    configure()
    # While one thread searches for origins, the database operations of other calls wait this long
    # for the interpreter, many times each. The default is 5 ms.
    sys.setswitchinterval(0.0005)
    uvicorn.run(
        app,
        log_config=None,
        limit_concurrency=MAX_CONNECTIONS,
        host=args.host,
        port=args.port,
        # Held calls would otherwise delay a stop for up to two minutes.
        timeout_graceful_shutdown=5,
    )
    return 0
