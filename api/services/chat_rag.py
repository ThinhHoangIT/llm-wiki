import re
from uuid import UUID

import asyncpg

_CHUNK_FTS_VECTOR_SQL = (
    "setweight(to_tsvector('simple', coalesce(dc.header_breadcrumb, '')), 'B') || "
    "setweight(to_tsvector('simple', coalesce(dc.content, '')), 'C')"
)
_TITLE_FTS_VECTOR_SQL = "setweight(to_tsvector('simple', coalesce(d.title, '')), 'A')"
_DOC_CONTENT_FTS_VECTOR_SQL = (
    "setweight(to_tsvector('simple', coalesce(d.title, '')), 'A') || "
    "setweight(to_tsvector('simple', coalesce(d.content, '')), 'C')"
)
_QUERY_TOKEN_RE = re.compile(r"\w+", flags=re.UNICODE)
_MAX_QUERY_TERMS = 8
_MIN_QUERY_TERM_LEN = 2
_QUERY_STOPWORDS = {
    "the", "and", "for", "with", "this", "that", "what", "which", "how", "why",
    "from", "into", "about", "please", "help", "tinh", "thong", "tin", "tai", "lieu",
    "du", "an", "tom", "tat", "duoc", "khong", "hay", "giup", "cho", "trong",
    "cua", "la", "nhung", "cac", "mot", "noi", "dung", "wiki", "document", "project",
}


async def verify_kb_access(
    pool: asyncpg.Pool,
    *,
    knowledge_base_id: UUID,
    user_id: str,
) -> dict | None:
    row = await pool.fetchrow(
        "SELECT id, name, slug FROM knowledge_bases WHERE id = $1 AND user_id = $2",
        knowledge_base_id, user_id,
    )
    return dict(row) if row else None


async def search_relevant_chunks(
    pool: asyncpg.Pool,
    *,
    knowledge_base_id: UUID,
    user_id: str,
    query: str,
    top_k: int,
    include_wiki: bool = True,
) -> list[dict]:
    cleaned_query = query.strip()
    if not cleaned_query:
        return []

    query_terms = _extract_query_terms(cleaned_query)
    keyword_tsquery = _build_keyword_tsquery(query_terms)
    like_patterns = _build_like_patterns(cleaned_query, query_terms)

    path_filter = "" if include_wiki else " AND d.path NOT LIKE '/wiki/%'"

    sql = (
        "SELECT "
        "  dc.id AS chunk_id, dc.document_id, dc.chunk_index, dc.content, dc.page, "
        "  dc.start_char, dc.token_count, dc.header_breadcrumb, "
        "  d.filename, d.title, d.path, d.file_type, "
        f"  (ts_rank_cd({_CHUNK_FTS_VECTOR_SQL}, plainto_tsquery('simple', $3)) "
        f"   + CASE WHEN {_TITLE_FTS_VECTOR_SQL} @@ plainto_tsquery('simple', $3) THEN 0.25 ELSE 0 END) AS score "
        "FROM document_chunks dc "
        "JOIN documents d ON d.id = dc.document_id "
        "WHERE dc.knowledge_base_id = $1 "
        "  AND dc.user_id = $2 "
        "  AND d.user_id = $2 "
        "  AND d.status = 'ready' "
        "  AND NOT d.archived "
        f"  {path_filter} "
        f"  AND (({_CHUNK_FTS_VECTOR_SQL}) @@ plainto_tsquery('simple', $3) "
        f"    OR ({_TITLE_FTS_VECTOR_SQL}) @@ plainto_tsquery('simple', $3)) "
        "ORDER BY score DESC, d.updated_at DESC, dc.chunk_index ASC "
        "LIMIT $4"
    )

    rows = await pool.fetch(sql, knowledge_base_id, user_id, cleaned_query, top_k)
    if rows:
        return [dict(r) for r in rows]

    if keyword_tsquery:
        loose_sql = (
            "SELECT "
            "  dc.id AS chunk_id, dc.document_id, dc.chunk_index, dc.content, dc.page, "
            "  dc.start_char, dc.token_count, dc.header_breadcrumb, "
            "  d.filename, d.title, d.path, d.file_type, "
            f"  (ts_rank_cd({_CHUNK_FTS_VECTOR_SQL}, to_tsquery('simple', $3)) "
            f"   + CASE WHEN {_TITLE_FTS_VECTOR_SQL} @@ to_tsquery('simple', $3) THEN 0.25 ELSE 0 END) AS score "
            "FROM document_chunks dc "
            "JOIN documents d ON d.id = dc.document_id "
            "WHERE dc.knowledge_base_id = $1 "
            "  AND dc.user_id = $2 "
            "  AND d.user_id = $2 "
            "  AND d.status = 'ready' "
            "  AND NOT d.archived "
            f"  {path_filter} "
            f"  AND (({_CHUNK_FTS_VECTOR_SQL}) @@ to_tsquery('simple', $3) "
            f"    OR ({_TITLE_FTS_VECTOR_SQL}) @@ to_tsquery('simple', $3)) "
            "ORDER BY score DESC, d.updated_at DESC, dc.chunk_index ASC "
            "LIMIT $4"
        )
        loose_rows = await pool.fetch(loose_sql, knowledge_base_id, user_id, keyword_tsquery, top_k)
        if loose_rows:
            return [dict(r) for r in loose_rows]

    fallback_sql = (
        "SELECT "
        "  dc.id AS chunk_id, dc.document_id, dc.chunk_index, dc.content, dc.page, "
        "  dc.start_char, dc.token_count, dc.header_breadcrumb, "
        "  d.filename, d.title, d.path, d.file_type, "
        "  CASE "
        "    WHEN dc.content ILIKE ANY($3::text[]) THEN 1.0 "
        "    WHEN coalesce(d.title, '') ILIKE ANY($3::text[]) THEN 0.75 "
        "    ELSE 0.5 "
        "  END AS score "
        "FROM document_chunks dc "
        "JOIN documents d ON d.id = dc.document_id "
        "WHERE dc.knowledge_base_id = $1 "
        "  AND dc.user_id = $2 "
        "  AND d.user_id = $2 "
        "  AND d.status = 'ready' "
        "  AND NOT d.archived "
        f"  {path_filter} "
        "  AND (dc.content ILIKE ANY($3::text[]) "
        "    OR coalesce(d.title, '') ILIKE ANY($3::text[])) "
        "ORDER BY score DESC, d.updated_at DESC, dc.chunk_index ASC "
        "LIMIT $4"
    )
    fallback_rows = await pool.fetch(
        fallback_sql, knowledge_base_id, user_id, like_patterns, top_k,
    )
    if fallback_rows:
        return [dict(r) for r in fallback_rows]

    docs_sql = (
        "SELECT "
        "  d.id AS document_id, d.id AS chunk_id, 0 AS chunk_index, "
        "  d.content, NULL::int AS page, 0 AS start_char, "
        "  GREATEST(1, length(coalesce(d.content, '')) / 4)::int AS token_count, "
        "  NULL::text AS header_breadcrumb, "
        "  d.filename, d.title, d.path, d.file_type, "
        f"  ts_rank_cd({_DOC_CONTENT_FTS_VECTOR_SQL}, plainto_tsquery('simple', $3)) AS score "
        "FROM documents d "
        "WHERE d.knowledge_base_id = $1 "
        "  AND d.user_id = $2 "
        "  AND d.status = 'ready' "
        "  AND NOT d.archived "
        f"  {path_filter} "
        "  AND d.content IS NOT NULL "
        "  AND d.content <> '' "
        f"  AND ({_DOC_CONTENT_FTS_VECTOR_SQL}) @@ plainto_tsquery('simple', $3) "
        "ORDER BY score DESC, d.updated_at DESC "
        "LIMIT $4"
    )
    docs_rows = await pool.fetch(docs_sql, knowledge_base_id, user_id, cleaned_query, top_k)
    if not docs_rows and keyword_tsquery:
        docs_loose_sql = (
            "SELECT "
            "  d.id AS document_id, d.id AS chunk_id, 0 AS chunk_index, "
            "  d.content, NULL::int AS page, 0 AS start_char, "
            "  GREATEST(1, length(coalesce(d.content, '')) / 4)::int AS token_count, "
            "  NULL::text AS header_breadcrumb, "
            "  d.filename, d.title, d.path, d.file_type, "
            f"  ts_rank_cd({_DOC_CONTENT_FTS_VECTOR_SQL}, to_tsquery('simple', $3)) AS score "
            "FROM documents d "
            "WHERE d.knowledge_base_id = $1 "
            "  AND d.user_id = $2 "
            "  AND d.status = 'ready' "
            "  AND NOT d.archived "
            f"  {path_filter} "
            "  AND d.content IS NOT NULL "
            "  AND d.content <> '' "
            f"  AND ({_DOC_CONTENT_FTS_VECTOR_SQL}) @@ to_tsquery('simple', $3) "
            "ORDER BY score DESC, d.updated_at DESC "
            "LIMIT $4"
        )
        docs_rows = await pool.fetch(docs_loose_sql, knowledge_base_id, user_id, keyword_tsquery, top_k)
    if not docs_rows:
        docs_like_sql = (
            "SELECT "
            "  d.id AS document_id, d.id AS chunk_id, 0 AS chunk_index, "
            "  d.content, NULL::int AS page, 0 AS start_char, "
            "  GREATEST(1, length(coalesce(d.content, '')) / 4)::int AS token_count, "
            "  NULL::text AS header_breadcrumb, "
            "  d.filename, d.title, d.path, d.file_type, "
            "  CASE "
            "    WHEN d.content ILIKE ANY($3::text[]) THEN 1.0 "
            "    WHEN coalesce(d.title, '') ILIKE ANY($3::text[]) THEN 0.75 "
            "    ELSE 0.5 "
            "  END AS score "
            "FROM documents d "
            "WHERE d.knowledge_base_id = $1 "
            "  AND d.user_id = $2 "
            "  AND d.status = 'ready' "
            "  AND NOT d.archived "
            f"  {path_filter} "
            "  AND d.content IS NOT NULL "
            "  AND d.content <> '' "
            "  AND (d.content ILIKE ANY($3::text[]) "
            "    OR coalesce(d.title, '') ILIKE ANY($3::text[])) "
            "ORDER BY score DESC, d.updated_at DESC "
            "LIMIT $4"
        )
        docs_rows = await pool.fetch(docs_like_sql, knowledge_base_id, user_id, like_patterns, top_k)
    if not docs_rows:
        return []

    return [
        _row_from_document_fallback(dict(row), cleaned_query)
        for row in docs_rows
    ]


def _row_from_document_fallback(row: dict, query: str) -> dict:
    content = row.get("content") or ""
    snippet = _snippet_around_query(content, query, max_len=2400)
    row["content"] = snippet
    row["start_char"] = 0
    row["token_count"] = max(1, len(snippet) // 4)
    return row


def _extract_query_terms(query: str) -> list[str]:
    terms: list[str] = []
    seen: set[str] = set()
    for token in _QUERY_TOKEN_RE.findall(query.lower()):
        if len(token) < _MIN_QUERY_TERM_LEN:
            continue
        if token in _QUERY_STOPWORDS:
            continue
        if token in seen:
            continue
        seen.add(token)
        terms.append(token)
        if len(terms) >= _MAX_QUERY_TERMS:
            break
    return terms


def _build_keyword_tsquery(terms: list[str]) -> str:
    if not terms:
        return ""
    return " | ".join(f"{term}:*" for term in terms)


def _build_like_patterns(query: str, terms: list[str]) -> list[str]:
    patterns: list[str] = [f"%{query}%"] if query else []
    for term in terms:
        pattern = f"%{term}%"
        if pattern not in patterns:
            patterns.append(pattern)
    if not patterns:
        patterns.append("%%")
    return patterns


def _snippet_around_query(text: str, query: str, max_len: int = 2400) -> str:
    if not text:
        return ""
    if len(text) <= max_len:
        return text

    q = query.lower().strip()
    if not q:
        return text[:max_len]

    idx = text.lower().find(q)
    if idx < 0:
        return text[:max_len]

    half = max_len // 2
    start = max(0, idx - half)
    end = min(len(text), start + max_len)
    if end - start < max_len:
        start = max(0, end - max_len)
    return text[start:end]
