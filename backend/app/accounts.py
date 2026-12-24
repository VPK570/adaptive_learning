"""Account maintenance from the server's shell, for when nobody can sign in as an admin yet.

    python -m app.accounts replace-published-passwords   new random password for every account that still
                                                         has the one printed in the README
    python -m app.accounts create-admin EMAIL            a new admin account
    python -m app.accounts reset-password EMAIL          a new random password for one account

In Docker: docker compose exec backend python -m app.accounts ...
Prints "email<TAB>role<TAB>password" lines on stdout and everything else on stderr. Every change signs the
account out everywhere.
"""
import argparse
import asyncio
import secrets
import sys

from app.auth import (
    PUBLISHED_PASSWORD,
    _create_user,
    ahash_password,
    averify_password,
    get_user_by_email,
    revoke_all_before,
    set_password,
)
from app.cache import user_cache
from app.db import SurrealDBManager


def new_password() -> str:
    return secrets.token_urlsafe(12)


async def _give_new_password(email: str) -> str:
    password = new_password()
    await set_password(email, password)
    # set_password lets tokens of the current second live, for the session that changes its own password.
    db = await SurrealDBManager.get_db()
    await db.query("UPDATE user SET password_changed_at = $at WHERE email = $email",
                   {"at": revoke_all_before(), "email": email})
    user_cache.invalidate(email)
    return password


async def replace_published_passwords() -> list[tuple[str, str, str]]:
    db = await SurrealDBManager.get_db()
    changed = []
    for user in await db.query("SELECT email, role, hashed_password FROM user ORDER BY email") or []:
        if await averify_password(PUBLISHED_PASSWORD, user.get("hashed_password") or ""):
            changed.append((user["email"], user.get("role") or "", await _give_new_password(user["email"])))
    return changed


async def create_admin(email: str) -> list[tuple[str, str, str]]:
    password = new_password()
    user = await _create_user(email, await ahash_password(password), "admin")
    return [(user["email"], "admin", password)]


async def reset_password(email: str) -> list[tuple[str, str, str]]:
    user = await get_user_by_email(email)
    if not user:
        raise ValueError(f"No account with the email {email}")
    return [(user["email"], user.get("role") or "", await _give_new_password(user["email"]))]


async def _main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m app.accounts")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("replace-published-passwords")
    for name in ("create-admin", "reset-password"):
        commands.add_parser(name).add_argument("email")
    args = parser.parse_args(argv)
    try:
        if args.command == "replace-published-passwords":
            rows = await replace_published_passwords()
        elif args.command == "create-admin":
            rows = await create_admin(args.email)
        else:
            rows = await reset_password(args.email)
    except ValueError as e:
        print(e, file=sys.stderr)
        return 1
    finally:
        await SurrealDBManager.reset()
    for row in rows:
        print("\t".join(row))
    print(f"{len(rows)} account(s) changed", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(_main()))
