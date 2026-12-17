"""Bootstrap an initial admin user for production deployments.

Usage:
    cd backend && python -m scripts.create_admin --email admin@university.edu --password "strong-password"
"""

import argparse
import asyncio
import sys
from pathlib import Path

from dotenv import load_dotenv

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
load_dotenv()


async def main(email: str, password: str, name: str | None):
    from app.auth import _create_user, get_user_by_email, hash_password
    from app.db import SurrealDBManager

    if len(password) < 8:
        raise SystemExit("Error: password must be at least 8 characters")

    await SurrealDBManager.get_db()
    existing = await get_user_by_email(email)
    if existing:
        raise SystemExit(f"User {email} already exists (role={existing.get('role')})")

    await _create_user(email.lower().strip(), hash_password(password), "admin", name=name)
    print(f"Created admin user: {email.lower().strip()}")
    await SurrealDBManager.reset()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Create an admin user")
    parser.add_argument("--email", required=True, help="Admin email address")
    parser.add_argument("--password", required=True, help="Initial password (min 8 chars)")
    parser.add_argument("--name", default=None, help="Display name (optional)")
    args = parser.parse_args()
    asyncio.run(main(args.email, args.password, args.name))
