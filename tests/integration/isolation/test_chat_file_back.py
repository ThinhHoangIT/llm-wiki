from tests.helpers.jwt import auth_headers
from tests.integration.isolation.conftest import (
    CHUNK_A_ID,
    CHUNK_B_ID,
    DOC_A_ID,
    KB_A_ID,
    KB_B_ID,
    USER_A_ID,
)


async def test_chat_search_returns_only_owned_chunks(client, pool):
    await pool.execute(
        "UPDATE document_chunks SET content = $1 WHERE id = $2",
        "alpha moat retained earnings and capital allocation",
        CHUNK_A_ID,
    )
    await pool.execute(
        "UPDATE document_chunks SET content = $1 WHERE id = $2",
        "bob private competitive edge",
        CHUNK_B_ID,
    )

    resp = await client.post(
        "/v1/chat/search",
        headers=auth_headers(USER_A_ID),
        json={
            "knowledge_base_id": str(KB_A_ID),
            "query": "retained earnings",
            "top_k": 5,
        },
    )
    assert resp.status_code == 200
    payload = resp.json()
    assert payload["query"] == "retained earnings"
    assert len(payload["chunks"]) >= 1
    assert all(chunk["document_id"] == str(DOC_A_ID) for chunk in payload["chunks"])


async def test_chat_search_cross_tenant_kb_returns_404(client):
    resp = await client.post(
        "/v1/chat/search",
        headers=auth_headers(USER_A_ID),
        json={
            "knowledge_base_id": str(KB_B_ID),
            "query": "anything",
        },
    )
    assert resp.status_code == 404


async def test_file_back_creates_markdown_and_chunks(client, pool):
    resp = await client.post(
        "/v1/documents/file-back",
        headers=auth_headers(USER_A_ID),
        json={
            "knowledge_base_id": str(KB_A_ID),
            "title": "Alpha vs Beta",
            "insight": "Alpha has stronger pricing power than Beta in this quarter.",
            "chat_messages": [
                {"role": "user", "content": "Compare Alpha and Beta."},
                {"role": "assistant", "content": "Alpha has stronger pricing power."},
            ],
            "references": [
                {
                    "filename": "notes.md",
                    "path": "/wiki/",
                    "chunk_index": 0,
                    "page": 1,
                }
            ],
            "web_references": [
                {
                    "title": "Alpha market share report",
                    "url": "https://example.com/alpha-market-share",
                }
            ],
        },
    )
    assert resp.status_code == 201

    saved = resp.json()
    assert saved["path"] == "/wiki/insights/"
    assert saved["filename"].endswith(".md")

    content = await pool.fetchval("SELECT content FROM documents WHERE id = $1", saved["id"])
    assert "## Insight" in content
    assert "## Chat Context" in content
    assert "## References" in content
    assert "## Web Sources" in content

    chunk_count = await pool.fetchval(
        "SELECT count(*) FROM document_chunks WHERE document_id = $1",
        saved["id"],
    )
    assert chunk_count > 0


async def test_file_back_cross_tenant_kb_returns_404(client):
    resp = await client.post(
        "/v1/documents/file-back",
        headers=auth_headers(USER_A_ID),
        json={
            "knowledge_base_id": str(KB_B_ID),
            "insight": "Should not be allowed",
        },
    )
    assert resp.status_code == 404


async def test_token_usage_dashboard_returns_aggregates(client, pool):
    await pool.execute(
        "INSERT INTO ai_usage_events ("
        "user_id, knowledge_base_id, provider, model, prompt_tokens, completion_tokens, total_tokens, "
        "thought_tokens, cached_tokens, tool_prompt_tokens, web_search_used"
        ") VALUES ($1, $2, 'gemini', 'gemini-2.5-flash', 120, 80, 200, 12, 0, 10, true)",
        USER_A_ID,
        KB_A_ID,
    )

    resp = await client.get(
        "/v1/usage/tokens?days=30&limit=10",
        headers=auth_headers(USER_A_ID),
    )
    assert resp.status_code == 200
    payload = resp.json()
    assert payload["summary"]["total_requests"] >= 1
    assert payload["summary"]["total_tokens"] >= 200
    assert payload["summary"]["web_search_requests"] >= 1
    assert any(item["model"] == "gemini-2.5-flash" for item in payload["by_model"])


async def test_chat_completion_stream_returns_sse_error_when_provider_unconfigured(client):
    resp = await client.post(
        "/v1/chat/completions",
        headers=auth_headers(USER_A_ID),
        json={
            "knowledge_base_id": str(KB_A_ID),
            "question": "Summarize",
            "history": [],
            "context_chunks": [
                {
                    "filename": "notes.md",
                    "path": "/wiki/",
                    "content": "Alice secret content",
                }
            ],
        },
    )
    assert resp.status_code == 200
    assert "event: error" in resp.text


async def test_chat_completion_accepts_chatgpt_alias(client):
    resp = await client.post(
        "/v1/chat/completions",
        headers=auth_headers(USER_A_ID),
        json={
            "knowledge_base_id": str(KB_A_ID),
            "provider": "chatgpt",
            "question": "Summarize",
            "history": [],
            "context_chunks": [
                {
                    "filename": "notes.md",
                    "path": "/wiki/",
                    "content": "Alice secret content",
                }
            ],
        },
    )
    assert resp.status_code == 200
    assert "event: error" in resp.text
