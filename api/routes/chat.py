import json
import logging
from collections.abc import AsyncIterator
from typing import Annotated, Literal
from uuid import UUID

import asyncpg
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from config import settings
from deps import get_pool, get_user_id
from services.chat_llm import AIUsageMetrics, ChatProviderError, stream_chat_completion
from services.chat_rag import search_relevant_chunks, verify_kb_access

logger = logging.getLogger(__name__)
router = APIRouter(tags=["chat"])


class ChatSearchRequest(BaseModel):
    knowledge_base_id: UUID
    query: str = Field(min_length=1, max_length=2000)
    top_k: int = Field(default=8, ge=1, le=20)
    include_wiki: bool = True


class ChatChunk(BaseModel):
    chunk_id: UUID
    document_id: UUID
    filename: str
    title: str | None = None
    path: str
    file_type: str
    chunk_index: int
    page: int | None = None
    start_char: int | None = None
    token_count: int
    header_breadcrumb: str | None = None
    content: str
    score: float


class ChatSearchResponse(BaseModel):
    query: str
    chunks: list[ChatChunk]


class ChatMessage(BaseModel):
    role: Literal["user", "assistant", "system"]
    content: str = Field(min_length=1, max_length=12000)


class ChatContextChunk(BaseModel):
    document_id: UUID | None = None
    filename: str
    title: str | None = None
    path: str = "/"
    chunk_index: int | None = None
    page: int | None = None
    header_breadcrumb: str | None = None
    content: str = Field(min_length=1, max_length=12000)


class ChatCompletionRequest(BaseModel):
    knowledge_base_id: UUID
    question: str = Field(min_length=1, max_length=12000)
    history: list[ChatMessage] = Field(default_factory=list)
    context_chunks: list[ChatContextChunk] = Field(default_factory=list)
    top_k: int = Field(default=8, ge=1, le=20)
    include_wiki: bool = True
    provider: Literal["auto", "gemini", "openai", "chatgpt", "anthropic", "claude"] | None = None
    model: str | None = None
    temperature: float = Field(default=0.3, ge=0, le=1.5)
    max_tokens: int = Field(default=2200, ge=128, le=4096)


class ChatReference(BaseModel):
    index: int
    document_id: UUID | None = None
    filename: str
    title: str | None = None
    path: str
    chunk_index: int | None = None
    page: int | None = None
    header_breadcrumb: str | None = None


class ChatWebReference(BaseModel):
    title: str
    url: str


def _trim_history(history: list[ChatMessage]) -> list[dict[str, str]]:
    cleaned: list[dict[str, str]] = []
    for msg in history:
        if msg.role not in {"user", "assistant"}:
            continue
        text = msg.content.strip()
        if not text:
            continue
        cleaned.append({"role": msg.role, "content": text})
    return cleaned[-settings.CHAT_MAX_HISTORY_MESSAGES:]


def _context_block(chunks: list[ChatContextChunk]) -> str:
    if not chunks:
        return "No context chunks were retrieved."

    lines: list[str] = []
    for idx, chunk in enumerate(chunks, start=1):
        source = f"[{idx}] {chunk.path}{chunk.filename}"
        extras: list[str] = []
        if chunk.page:
            extras.append(f"p.{chunk.page}")
        if chunk.chunk_index is not None:
            extras.append(f"chunk {chunk.chunk_index}")
        if chunk.header_breadcrumb:
            extras.append(chunk.header_breadcrumb)
        if extras:
            source += f" ({' | '.join(extras)})"
        lines.append(source)
        lines.append(chunk.content.strip())
        lines.append("")
    return "\n".join(lines).strip()


def _build_chat_messages(
    *,
    question: str,
    history: list[ChatMessage],
    context_chunks: list[ChatContextChunk],
) -> list[dict[str, str]]:
    messages = _trim_history(history)
    context_text = _context_block(context_chunks)
    user_prompt = (
        "Context you must use:\n"
        f"{context_text}\n\n"
        "User question:\n"
        f"{question.strip()}\n\n"
        "Instructions:\n"
        "- Prefer the supplied context when making factual claims.\n"
        "- Cite knowledge-base sources as [1], [2], ... matching the context list whenever you use them.\n"
        "- If the supplied context is insufficient and live web grounding is available, you may use it to fill gaps or add current information.\n"
        "- Clearly distinguish knowledge-base facts from live web findings.\n"
        "- If neither the context nor web grounding is enough, say what is missing and ask for the most useful follow-up material.\n"
        "- Provide depth by default: explain reasoning, tradeoffs, and implications.\n"
        "- Use a clear structure when useful: direct answer, evidence, deeper analysis, and next steps.\n"
        "- Keep it brief only when the user explicitly asks for a short answer.\n"
        "- Reply in the same language as the user."
    )
    messages.append({"role": "user", "content": user_prompt})
    return messages


def _build_references(chunks: list[ChatContextChunk]) -> list[dict]:
    refs: list[dict] = []
    for idx, chunk in enumerate(chunks, start=1):
        refs.append(
            ChatReference(
                index=idx,
                document_id=chunk.document_id,
                filename=chunk.filename,
                title=chunk.title,
                path=chunk.path,
                chunk_index=chunk.chunk_index,
                page=chunk.page,
                header_breadcrumb=chunk.header_breadcrumb,
            ).model_dump(mode="json")
        )
    return refs


def _sse(event: str, payload: dict) -> str:
    return f"event: {event}\ndata: {json.dumps(payload, ensure_ascii=False)}\n\n"


def _system_prompt() -> str:
    return (
        "You are the LLM Wiki assistant for a personal knowledge base. "
        "Provide accurate and thorough answers grounded in provided source chunks. "
        "Prefer the knowledge base, and only use live web grounding when it is available and needed to fill gaps or add fresh context. "
        "Default to thoughtful analysis, not one-line summaries. "
        "Never invent citations, web sources, or facts."
    )


async def _store_ai_usage(
    *,
    pool: asyncpg.Pool,
    user_id: str,
    knowledge_base_id: UUID,
    usage: AIUsageMetrics,
    web_search_used: bool,
    context_chunk_count: int,
) -> None:
    metadata = {
        "context_chunk_count": context_chunk_count,
    }
    await pool.execute(
        "INSERT INTO ai_usage_events ("
        "user_id, knowledge_base_id, provider, model, request_kind, "
        "prompt_tokens, completion_tokens, total_tokens, thought_tokens, cached_tokens, tool_prompt_tokens, "
        "web_search_used, metadata"
        ") VALUES ("
        "$1, $2, $3, $4, 'chat', "
        "$5, $6, $7, $8, $9, $10, "
        "$11, $12::jsonb"
        ")",
        user_id,
        knowledge_base_id,
        usage.provider,
        usage.model,
        usage.prompt_tokens,
        usage.completion_tokens,
        usage.total_tokens,
        usage.thought_tokens,
        usage.cached_tokens,
        usage.tool_prompt_tokens,
        web_search_used,
        json.dumps(metadata),
    )


async def _resolve_context_chunks(
    *,
    pool: asyncpg.Pool,
    user_id: str,
    body: ChatCompletionRequest,
) -> list[ChatContextChunk]:
    if body.context_chunks:
        return body.context_chunks[: settings.CHAT_MAX_CONTEXT_CHUNKS]

    rows = await search_relevant_chunks(
        pool,
        knowledge_base_id=body.knowledge_base_id,
        user_id=user_id,
        query=body.question,
        top_k=min(body.top_k, settings.CHAT_MAX_CONTEXT_CHUNKS),
        include_wiki=body.include_wiki,
    )
    return [
        ChatContextChunk(
            document_id=row.get("document_id"),
            filename=row["filename"],
            title=row.get("title"),
            path=row["path"],
            chunk_index=row.get("chunk_index"),
            page=row.get("page"),
            header_breadcrumb=row.get("header_breadcrumb"),
            content=row["content"],
        )
        for row in rows
    ]


@router.post("/v1/chat/search", response_model=ChatSearchResponse)
async def chat_search(
    body: ChatSearchRequest,
    pool: Annotated[asyncpg.Pool, Depends(get_pool)],
    user_id: Annotated[str, Depends(get_user_id)],
):
    kb = await verify_kb_access(
        pool,
        knowledge_base_id=body.knowledge_base_id,
        user_id=user_id,
    )
    if not kb:
        raise HTTPException(status_code=404, detail="Knowledge base not found")

    rows = await search_relevant_chunks(
        pool,
        knowledge_base_id=body.knowledge_base_id,
        user_id=user_id,
        query=body.query,
        top_k=body.top_k,
        include_wiki=body.include_wiki,
    )
    chunks = [ChatChunk.model_validate(row) for row in rows]
    return ChatSearchResponse(query=body.query.strip(), chunks=chunks)


@router.post("/v1/chat/completions")
async def chat_completions(
    body: ChatCompletionRequest,
    request: Request,
    pool: Annotated[asyncpg.Pool, Depends(get_pool)],
    user_id: Annotated[str, Depends(get_user_id)],
):
    kb = await verify_kb_access(
        pool,
        knowledge_base_id=body.knowledge_base_id,
        user_id=user_id,
    )
    if not kb:
        raise HTTPException(status_code=404, detail="Knowledge base not found")

    context_chunks = await _resolve_context_chunks(pool=pool, user_id=user_id, body=body)
    references = _build_references(context_chunks)
    chat_messages = _build_chat_messages(
        question=body.question,
        history=body.history,
        context_chunks=context_chunks,
    )

    async def stream() -> AsyncIterator[str]:
        answer_parts: list[str] = []
        web_references: list[dict] = []
        usage_metrics: AIUsageMetrics | None = None
        request_id = request.headers.get("x-request-id")
        yield _sse("meta", {"type": "meta", "references": references, "web_references": []})

        try:
            async for event in stream_chat_completion(
                system_prompt=_system_prompt(),
                messages=chat_messages,
                provider=body.provider,
                model=body.model,
                temperature=body.temperature,
                max_tokens=body.max_tokens,
                allow_google_search=True,
            ):
                if event.type == "token":
                    answer_parts.append(event.text)
                    yield _sse("token", {"type": "token", "text": event.text})
                    continue

                if event.type == "web_sources":
                    web_references = [
                        ChatWebReference(title=src.title, url=src.url).model_dump(mode="json")
                        for src in event.web_sources
                    ]
                    continue

                if event.type == "usage":
                    usage_metrics = event.usage
        except ChatProviderError as exc:
            logger.warning("Chat provider error: %s", exc, extra={"request_id": request_id})
            yield _sse("error", {"type": "error", "error": str(exc)})
            return
        except Exception:
            logger.exception("Unexpected chat completion failure", extra={"request_id": request_id})
            yield _sse("error", {"type": "error", "error": "Failed to generate response"})
            return

        if usage_metrics:
            try:
                await _store_ai_usage(
                    pool=pool,
                    user_id=user_id,
                    knowledge_base_id=body.knowledge_base_id,
                    usage=usage_metrics,
                    web_search_used=bool(web_references),
                    context_chunk_count=len(context_chunks),
                )
            except Exception:
                logger.exception("Failed to persist AI usage", extra={"request_id": request_id})

        yield _sse(
            "done",
            {
                "type": "done",
                "text": "".join(answer_parts),
                "references": references,
                "web_references": web_references,
            },
        )

    return StreamingResponse(
        stream(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )
