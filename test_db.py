import asyncio
import asyncpg
import os
import sys

def candidate_urls():
    urls = []
    primary = os.getenv("DATABASE_URL")
    if primary:
        urls.append(primary)

    extra_urls = os.getenv("DATABASE_URL_FALLBACKS", "")
    urls.extend([u.strip() for u in extra_urls.split(",") if u.strip()])
    return urls

async def check():
    urls = candidate_urls()
    if not urls:
        raise RuntimeError("Set DATABASE_URL (and optional DATABASE_URL_FALLBACKS)")

    for url in urls:
        try:
            print(f"Testing: {url.split('@')[-1] if '@' in url else url}")
            conn = await asyncpg.connect(url, timeout=5)
            await conn.execute("SELECT 1")
            await conn.close()
            print(f"SUCCESS: {url}")
            return url
        except Exception as e:
            print(f"FAILED: {e}")
    sys.exit(1)

if __name__ == "__main__":
    asyncio.run(check())
