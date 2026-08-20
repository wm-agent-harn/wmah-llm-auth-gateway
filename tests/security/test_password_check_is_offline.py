from __future__ import annotations

import subprocess
import sys


# ASVS §6.2.12 (L2) would be satisfied by querying a breached-password API, and issue #39
# rules that out: this gateway's whole point is that it is the only component allowed to talk
# to an external provider, and a password check is not that provider. These tests are the
# enforcement, not the intention.
_NETWORK_MODULES = ("socket", "ssl", "http", "http.client", "urllib.request", "httpx")


def _import_probe(statement: str) -> set[str]:
    """Import in a fresh interpreter and report which network modules ended up loaded.

    A subprocess rather than an in-process assertion because pytest has already imported the
    whole application — including httpx — by the time any test runs, so an in-process check
    would pass no matter what this module did.
    """
    code = (
        "import sys, json\n"
        f"{statement}\n"
        f"print(json.dumps([m for m in {_NETWORK_MODULES!r} if m in sys.modules]))"
    )
    result = subprocess.run(
        [sys.executable, "-c", code],
        capture_output=True,
        text=True,
        check=True,
    )
    return set(__import__("json").loads(result.stdout))


def test_importing_the_checker_loads_no_network_module() -> None:
    assert _import_probe("import llm_auth_gateway.passwords") == set()


def test_running_the_checker_loads_no_network_module() -> None:
    assert (
        _import_probe(
            "from llm_auth_gateway.passwords import is_common_password\n"
            "assert is_common_password('password1234') is True\n"
            "assert is_common_password('opossum-brigade-velvet-41') is False"
        )
        == set()
    )


def test_the_probe_would_notice_a_network_import() -> None:
    """Without this the two tests above pass just as happily against a broken probe."""
    assert _import_probe("import urllib.request") >= {"socket", "urllib.request"}
