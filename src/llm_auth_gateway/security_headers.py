"""Security response headers by request path: one implementation for both apps (#87).

The gateway's console (routers/console.py `ConsoleNoStore`) and the admin app
(admin_app/app.py `_SecurityHeaders`) each declare which header goes on which paths, as
`HeaderRule`s on a subclass of `SecurityHeaders`, and this puts them there. So the two attach
their headers the same way and cannot drift apart in how; what each attaches is its own policy
and stays with it. This module imports neither app.

A rule replaces: on a response whose path it applies to, every header of the rule's name the
response already carries is dropped, whatever its case, and the rule's one value appended.
Rules apply in the order declared, so the headers they set come last, in that order. A response
no rule applies to passes through as the app sent it.

The path a rule is given is the one routing matches on: scope["path"] with scope["root_path"]
taken off (`route_path`), since uvicorn --root-path puts the root_path in front of
scope["path"] and routing takes it off again. Middleware reaches every answer the app renders
inside it -- what a route returns, an HTTPException raised on the way, an exception handler's
answer -- but not the 500 for an unhandled exception, which Starlette's ServerErrorMiddleware
renders outside every middleware an app adds.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import ClassVar

from starlette.types import ASGIApp, Message, Receive, Scope, Send


def under(path: str, prefix: str) -> bool:
    """`prefix` itself or a path below it: /console/keys is under /console, /consolex is not."""
    return path == prefix or path.startswith(f"{prefix}/")


def every_path(_path: str) -> bool:
    return True


def route_path(scope: Scope) -> str:
    """scope["path"] without scope["root_path"], taken off as routing does it
    (starlette._utils.get_route_path): only at a segment boundary, so under /lag the path
    /lag/keys is /keys and /lagx stays /lagx. The root itself is "/", where routing makes it "":
    no rule either app declares answers the two differently."""
    path, root = scope["path"], scope.get("root_path", "")
    if root and under(path, root):
        return path[len(root) :] or "/"
    return path


@dataclass(frozen=True)
class HeaderRule:
    """`name: value` on every response whose path `applies` accepts, in place of any `name`
    header it already carries. `name` is lower case, as ASGI header names are."""

    name: str
    value: str
    applies: Callable[[str], bool]


class SecurityHeaders:
    """ASGI middleware putting `rules` on the responses they apply to. An app subclasses it with
    its own rules and installs the subclass."""

    rules: ClassVar[tuple[HeaderRule, ...]] = ()

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        path = route_path(scope)
        rules = [rule for rule in self.rules if rule.applies(path)]
        if not rules:
            await self.app(scope, receive, send)
            return

        async def send_with_headers(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers = list(message.get("headers", []))
                for rule in rules:
                    name = rule.name.encode("latin-1")
                    headers = [(n, v) for n, v in headers if n.lower() != name]
                    headers.append((name, rule.value.encode("latin-1")))
                message = {**message, "headers": headers}
            await send(message)

        await self.app(scope, receive, send_with_headers)
