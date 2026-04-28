from datetime import date, datetime
from typing import Annotated
from uuid import UUID

import asyncpg
from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel

from config import settings
from deps import get_user_id

router = APIRouter(tags=["usage"])


class UsageResponse(BaseModel):
    total_pages: int
    total_storage_bytes: int
    document_count: int
    max_pages: int
    max_storage_bytes: int


class TokenUsageSummary(BaseModel):
    total_requests: int
    total_prompt_tokens: int
    total_completion_tokens: int
    total_tokens: int
    total_thought_tokens: int
    total_cached_tokens: int
    total_tool_prompt_tokens: int
    web_search_requests: int


class TokenUsageDay(BaseModel):
    day: date
    requests: int
    prompt_tokens: int
    completion_tokens: int
    total_tokens: int


class TokenUsageModel(BaseModel):
    provider: str
    model: str
    requests: int
    prompt_tokens: int
    completion_tokens: int
    total_tokens: int
    web_search_requests: int


class TokenUsageKnowledgeBase(BaseModel):
    knowledge_base_id: UUID | None = None
    knowledge_base_name: str
    requests: int
    total_tokens: int


class TokenUsageEvent(BaseModel):
    id: UUID
    provider: str
    model: str
    knowledge_base_id: UUID | None = None
    knowledge_base_name: str | None = None
    prompt_tokens: int
    completion_tokens: int
    total_tokens: int
    thought_tokens: int
    cached_tokens: int
    tool_prompt_tokens: int
    web_search_used: bool
    created_at: datetime


class TokenUsageResponse(BaseModel):
    days: int
    summary: TokenUsageSummary
    daily: list[TokenUsageDay]
    by_model: list[TokenUsageModel]
    by_knowledge_base: list[TokenUsageKnowledgeBase]
    recent: list[TokenUsageEvent]


@router.get("/v1/usage", response_model=UsageResponse)
async def get_usage(
    user_id: Annotated[str, Depends(get_user_id)],
    request: Request,
):
    pool = request.app.state.pool

    row = await pool.fetchrow(
        "SELECT "
        "  COALESCE(SUM(page_count), 0)::bigint AS total_pages, "
        "  COALESCE(SUM(file_size), 0)::bigint AS total_storage_bytes, "
        "  COUNT(*)::bigint AS document_count "
        "FROM documents WHERE user_id = $1 AND NOT archived",
        user_id,
    )

    limits = await pool.fetchrow(
        "SELECT page_limit, storage_limit_bytes FROM users WHERE id = $1",
        user_id,
    )

    return UsageResponse(
        total_pages=row["total_pages"],
        total_storage_bytes=row["total_storage_bytes"],
        document_count=row["document_count"],
        max_pages=limits["page_limit"] if limits else settings.QUOTA_MAX_PAGES,
        max_storage_bytes=limits["storage_limit_bytes"] if limits else settings.QUOTA_MAX_STORAGE_BYTES,
    )


@router.get("/v1/usage/tokens", response_model=TokenUsageResponse)
async def get_token_usage(
    user_id: Annotated[str, Depends(get_user_id)],
    request: Request,
    days: int = Query(default=30, ge=1, le=365),
    limit: int = Query(default=20, ge=1, le=100),
):
    pool = request.app.state.pool

    try:
        summary_row = await pool.fetchrow(
            "SELECT "
            "  COUNT(*)::bigint AS total_requests, "
            "  COALESCE(SUM(prompt_tokens), 0)::bigint AS total_prompt_tokens, "
            "  COALESCE(SUM(completion_tokens), 0)::bigint AS total_completion_tokens, "
            "  COALESCE(SUM(total_tokens), 0)::bigint AS total_tokens, "
            "  COALESCE(SUM(thought_tokens), 0)::bigint AS total_thought_tokens, "
            "  COALESCE(SUM(cached_tokens), 0)::bigint AS total_cached_tokens, "
            "  COALESCE(SUM(tool_prompt_tokens), 0)::bigint AS total_tool_prompt_tokens, "
            "  COALESCE(SUM(CASE WHEN web_search_used THEN 1 ELSE 0 END), 0)::bigint AS web_search_requests "
            "FROM ai_usage_events "
            "WHERE user_id = $1 "
            "  AND created_at >= now() - make_interval(days => $2)",
            user_id, days,
        )

        daily_rows = await pool.fetch(
            "WITH day_series AS ("
            "  SELECT generate_series("
            "    (CURRENT_DATE - ($2::int - 1) * INTERVAL '1 day')::date, "
            "    CURRENT_DATE::date, "
            "    INTERVAL '1 day'"
            "  )::date AS day"
            ") "
            "SELECT "
            "  ds.day, "
            "  COALESCE(COUNT(e.id), 0)::bigint AS requests, "
            "  COALESCE(SUM(e.prompt_tokens), 0)::bigint AS prompt_tokens, "
            "  COALESCE(SUM(e.completion_tokens), 0)::bigint AS completion_tokens, "
            "  COALESCE(SUM(e.total_tokens), 0)::bigint AS total_tokens "
            "FROM day_series ds "
            "LEFT JOIN ai_usage_events e "
            "  ON e.user_id = $1 "
            " AND e.created_at >= ds.day "
            " AND e.created_at < ds.day + INTERVAL '1 day' "
            "GROUP BY ds.day "
            "ORDER BY ds.day",
            user_id, days,
        )

        model_rows = await pool.fetch(
            "SELECT "
            "  provider, "
            "  model, "
            "  COUNT(*)::bigint AS requests, "
            "  COALESCE(SUM(prompt_tokens), 0)::bigint AS prompt_tokens, "
            "  COALESCE(SUM(completion_tokens), 0)::bigint AS completion_tokens, "
            "  COALESCE(SUM(total_tokens), 0)::bigint AS total_tokens, "
            "  COALESCE(SUM(CASE WHEN web_search_used THEN 1 ELSE 0 END), 0)::bigint AS web_search_requests "
            "FROM ai_usage_events "
            "WHERE user_id = $1 "
            "  AND created_at >= now() - make_interval(days => $2) "
            "GROUP BY provider, model "
            "ORDER BY total_tokens DESC, requests DESC",
            user_id, days,
        )

        kb_rows = await pool.fetch(
            "SELECT "
            "  e.knowledge_base_id, "
            "  COALESCE(kb.name, 'No wiki') AS knowledge_base_name, "
            "  COUNT(*)::bigint AS requests, "
            "  COALESCE(SUM(e.total_tokens), 0)::bigint AS total_tokens "
            "FROM ai_usage_events e "
            "LEFT JOIN knowledge_bases kb ON kb.id = e.knowledge_base_id "
            "WHERE e.user_id = $1 "
            "  AND e.created_at >= now() - make_interval(days => $2) "
            "GROUP BY e.knowledge_base_id, COALESCE(kb.name, 'No wiki') "
            "ORDER BY total_tokens DESC, requests DESC",
            user_id, days,
        )

        recent_rows = await pool.fetch(
            "SELECT "
            "  e.id, e.provider, e.model, e.knowledge_base_id, kb.name AS knowledge_base_name, "
            "  e.prompt_tokens, e.completion_tokens, e.total_tokens, "
            "  e.thought_tokens, e.cached_tokens, e.tool_prompt_tokens, "
            "  e.web_search_used, e.created_at "
            "FROM ai_usage_events e "
            "LEFT JOIN knowledge_bases kb ON kb.id = e.knowledge_base_id "
            "WHERE e.user_id = $1 "
            "  AND e.created_at >= now() - make_interval(days => $2) "
            "ORDER BY e.created_at DESC "
            "LIMIT $3",
            user_id, days, limit,
        )
    except asyncpg.UndefinedTableError:
        return TokenUsageResponse(
            days=days,
            summary=TokenUsageSummary(
                total_requests=0,
                total_prompt_tokens=0,
                total_completion_tokens=0,
                total_tokens=0,
                total_thought_tokens=0,
                total_cached_tokens=0,
                total_tool_prompt_tokens=0,
                web_search_requests=0,
            ),
            daily=[],
            by_model=[],
            by_knowledge_base=[],
            recent=[],
        )

    return TokenUsageResponse(
        days=days,
        summary=TokenUsageSummary.model_validate(dict(summary_row or {})),
        daily=[TokenUsageDay.model_validate(dict(row)) for row in daily_rows],
        by_model=[TokenUsageModel.model_validate(dict(row)) for row in model_rows],
        by_knowledge_base=[TokenUsageKnowledgeBase.model_validate(dict(row)) for row in kb_rows],
        recent=[TokenUsageEvent.model_validate(dict(row)) for row in recent_rows],
    )
