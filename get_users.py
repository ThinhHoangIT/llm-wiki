import asyncio
import os

import asyncpg

async def main():
    database_url = os.getenv("DATABASE_URL")
    if not database_url:
        raise RuntimeError("DATABASE_URL is not set")

    conn = await asyncpg.connect(database_url)
    rows = await conn.fetch("SELECT id::text, email FROM public.users")
    for r in rows:
        print(f"{r['id']} | {r['email']}")
    if not rows:
        print("No users found in the database.")
    await conn.close()

asyncio.run(main())
