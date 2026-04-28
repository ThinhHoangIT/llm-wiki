import asyncio
import asyncpg
import os

async def main():
    database_url = os.getenv("DATABASE_URL")
    if not database_url:
        raise RuntimeError("DATABASE_URL is not set")

    print("Connecting to database...")
    conn = await asyncpg.connect(database_url)
    
    with open("supabase/migrations/001_initial.sql", "r", encoding="utf-8") as f:
        sql = f.read()
        
    print("Executing migration...")
    try:
        await conn.execute(sql)
        print("Migration applied successfully!")
    except Exception as e:
        print(f"Error applying migration: {e}")
    finally:
        await conn.close()

if __name__ == "__main__":
    asyncio.run(main())
