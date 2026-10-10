"""`wmah-lag-admin`: read the LAG_ADMIN_* contract, then serve on loopback (#64).

The bind address and proxy-header trust are fixed here rather than left to the unit's
command line. nginx on the same host is the only way in, and no client address reaches the
app (the front host forwards with SNAT): trusting X-Forwarded-For from that loopback peer
would let a caller choose the address uvicorn reports.
"""

from __future__ import annotations

import json
import logging
import sys

import uvicorn
from pydantic import ValidationError

from llm_auth_gateway.admin_app.app import create_app
from llm_auth_gateway.admin_app.settings import (
    BIND_HOST,
    ENV_PREFIX,
    AdminAppSettings,
    load_admin_settings,
)


def describe_refusal(exc: ValidationError) -> list[str]:
    """One line per problem, naming the variable and never its value.

    pydantic's own rendering repeats each input, and these inputs are the operator hashes,
    the pepper and a DSN with its password.
    """
    lines = []
    for error in exc.errors(include_input=False, include_url=False, include_context=False):
        location = error.get("loc") or ()
        name = f"{ENV_PREFIX}{str(location[0]).upper()}" if location else "settings"
        lines.append(f"{name}: {error['msg']}")
    return lines


class JsonLineFormatter(logging.Formatter):
    """One JSON object per line, carrying the `lag_*` extras the default format drops.

    Only `lag_*` extras are copied: those are the fields this package puts there as
    metadata. They are not redacted (logging.py), which is why nothing secret is put there.
    """

    def format(self, record: logging.LogRecord) -> str:
        line: dict[str, object] = {
            "ts": self.formatTime(record),
            "level": record.levelname,
            "logger": record.name,
            "event": record.getMessage(),
        }
        for name, value in record.__dict__.items():
            if name.startswith("lag_"):
                line[name] = value
        return json.dumps(line, default=str, ensure_ascii=False)


def configure_output() -> None:
    handler = logging.StreamHandler()
    handler.setFormatter(JsonLineFormatter())
    root = logging.getLogger()
    root.handlers[:] = [handler]
    root.setLevel(logging.INFO)


def uvicorn_config(settings: AdminAppSettings) -> uvicorn.Config:
    return uvicorn.Config(
        create_app(settings),
        host=BIND_HOST,
        port=settings.port,
        proxy_headers=False,
        server_header=False,
        # uvicorn's own logging setup is skipped so its loggers reach the handler above.
        log_config=None,
    )


def main() -> int:
    configure_output()
    try:
        settings = load_admin_settings()
    except ValidationError as exc:
        for line in describe_refusal(exc):
            print(f"wmah-lag-admin: refusing to start: {line}", file=sys.stderr)
        return 2
    uvicorn.Server(uvicorn_config(settings)).run()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
