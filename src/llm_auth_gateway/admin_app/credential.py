"""Issue one LAG_ADMIN_OPERATORS entry with a generated password.

    wmah-lag-admin-credential <operator>

The entry goes to stdout, for the vault secret behind LAG_ADMIN_OPERATORS (join several
with `;` or newlines). The password goes to stderr, once, for the operator. It is generated
rather than typed: anyone who knows an operator's name can trip that name's lockout, so the
password is the real defence against guessing and is not left to a person's choice.
"""

from __future__ import annotations

import argparse
import sys

from llm_auth_gateway.admin_app.operators import (
    OPERATOR_NAME_RE,
    format_operator,
    generate_password,
)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="wmah-lag-admin-credential",
        description="Print an operator entry on stdout and its generated password on stderr.",
    )
    parser.add_argument("operator", help="operator name, [A-Za-z0-9._-]{1,64}")
    args = parser.parse_args(argv)
    if not OPERATOR_NAME_RE.fullmatch(args.operator):
        print("refusing: the operator name must match [A-Za-z0-9._-]{1,64}", file=sys.stderr)
        return 2
    password = generate_password()
    print(format_operator(args.operator, password))
    print(f"password for {args.operator} (shown once): {password}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
