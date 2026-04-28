import asyncio
import os

import asyncpg

async def main():
    database_url = os.getenv("DATABASE_URL")
    if not database_url:
        raise RuntimeError("DATABASE_URL is not set")

    conn = await asyncpg.connect(database_url)
    
    # 1. Show latest knowledge bases
    kbs = await conn.fetch("SELECT id, name, slug, user_id FROM public.knowledge_bases ORDER BY created_at DESC LIMIT 5")
    with open("results.txt", "w", encoding="utf-8") as f:
        f.write("--- KNOWLEDGE BASES ---\n")
        for kb in kbs:
            f.write(f"KB: {kb['name']} (User: {kb['user_id']})\n")
            
        f.write("\n--- RECENT DOCUMENTS ---\n")
        docs = await conn.fetch("SELECT id, filename, knowledge_base_id, user_id FROM public.documents ORDER BY created_at DESC LIMIT 5")
        for doc in docs:
            f.write(f"Doc: {doc['filename']} (KB: {doc['knowledge_base_id']}, User: {doc['user_id']})\n")
            
            chunks = await conn.fetch("SELECT chunk_index, content FROM public.document_chunks WHERE document_id = $1 ORDER BY chunk_index", doc['id'])
            f.write(f"  -> Extracted {len(chunks)} chunks\n")
            for chunk in chunks:
                f.write(f"    [{chunk['chunk_index']}] {chunk['content']}\n\n")

        
    await conn.close()

asyncio.run(main())
