import json
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from typing import Literal
from urllib.parse import quote

import httpx

from config import settings


class ChatProviderError(RuntimeError):
    """Raised when chat provider settings or upstream calls fail."""


@dataclass(slots=True)
class ProviderConfig:
    provider: str
    model: str
    api_key: str
    base_url: str


@dataclass(slots=True)
class WebGroundingSource:
    title: str
    url: str


@dataclass(slots=True)
class AIUsageMetrics:
    provider: str
    model: str
    prompt_tokens: int = 0
    completion_tokens: int = 0
    total_tokens: int = 0
    thought_tokens: int = 0
    cached_tokens: int = 0
    tool_prompt_tokens: int = 0


@dataclass(slots=True)
class ChatStreamEvent:
    type: Literal["token", "web_sources", "usage"]
    text: str = ""
    web_sources: list[WebGroundingSource] = field(default_factory=list)
    usage: AIUsageMetrics | None = None


_PROVIDER_ALIASES = {
    "gemini": "gemini",
    "google": "gemini",
    "openai": "openai",
    "chatgpt": "openai",
    "gpt": "openai",
    "anthropic": "anthropic",
    "claude": "anthropic",
    "auto": "auto",
}
_AUTO_PROVIDER_ORDER = ("gemini", "openai", "anthropic")


def _normalize_provider(name: str | None) -> str:
    raw = (name or "").strip().lower()
    if not raw:
        return "auto"
    return _PROVIDER_ALIASES.get(raw, raw)


def _provider_if_configured(
    provider: str,
    model: str | None = None,
) -> ProviderConfig | None:
    if provider == "gemini":
        if not settings.GEMINI_API_KEY:
            return None
        return ProviderConfig(
            provider="gemini",
            model=(model or settings.GEMINI_MODEL).strip(),
            api_key=settings.GEMINI_API_KEY,
            base_url=settings.GEMINI_BASE_URL.rstrip("/"),
        )

    if provider == "openai":
        if not settings.OPENAI_API_KEY:
            return None
        return ProviderConfig(
            provider="openai",
            model=(model or settings.OPENAI_MODEL).strip(),
            api_key=settings.OPENAI_API_KEY,
            base_url=settings.OPENAI_BASE_URL.rstrip("/"),
        )

    if provider == "anthropic":
        if not settings.ANTHROPIC_API_KEY:
            return None
        return ProviderConfig(
            provider="anthropic",
            model=(model or settings.ANTHROPIC_MODEL).strip(),
            api_key=settings.ANTHROPIC_API_KEY,
            base_url=settings.ANTHROPIC_BASE_URL.rstrip("/"),
        )

    return None


def _resolve_provider_configs(
    provider: str | None = None,
    model: str | None = None,
) -> list[ProviderConfig]:
    provider_name = _normalize_provider(provider or settings.CHAT_PROVIDER)

    if provider_name == "auto":
        configs: list[ProviderConfig] = []
        for candidate in _AUTO_PROVIDER_ORDER:
            cfg = _provider_if_configured(candidate, model=model)
            if cfg:
                configs.append(cfg)
        if configs:
            return configs
        raise ChatProviderError(
            "No chat provider configured. Set one of: GEMINI_API_KEY, OPENAI_API_KEY, ANTHROPIC_API_KEY."
        )

    cfg = _provider_if_configured(provider_name, model=model)
    if cfg:
        return [cfg]

    if provider_name not in {"gemini", "openai", "anthropic"}:
        raise ChatProviderError(f"Unsupported chat provider: {provider_name}")

    missing_var = {
        "gemini": "GEMINI_API_KEY",
        "openai": "OPENAI_API_KEY",
        "anthropic": "ANTHROPIC_API_KEY",
    }[provider_name]
    raise ChatProviderError(f"{missing_var} is not configured")


def resolve_provider_config(
    provider: str | None = None,
    model: str | None = None,
) -> ProviderConfig:
    return _resolve_provider_configs(provider=provider, model=model)[0]


async def _stream_for_provider(
    *,
    cfg: ProviderConfig,
    system_prompt: str,
    messages: list[dict[str, str]],
    temperature: float,
    max_tokens: int,
    allow_google_search: bool,
) -> AsyncIterator[ChatStreamEvent]:
    if cfg.provider == "gemini":
        async for chunk in _stream_gemini(
            cfg=cfg,
            system_prompt=system_prompt,
            messages=messages,
            temperature=temperature,
            max_tokens=max_tokens,
            allow_google_search=allow_google_search,
        ):
            yield chunk
        return

    if cfg.provider == "openai":
        async for chunk in _stream_openai(
            cfg=cfg,
            system_prompt=system_prompt,
            messages=messages,
            temperature=temperature,
            max_tokens=max_tokens,
        ):
            yield chunk
        return

    if cfg.provider == "anthropic":
        async for chunk in _stream_anthropic(
            cfg=cfg,
            system_prompt=system_prompt,
            messages=messages,
            temperature=temperature,
            max_tokens=max_tokens,
        ):
            yield chunk
        return

    raise ChatProviderError(f"Unsupported chat provider: {cfg.provider}")


async def stream_chat_completion(
    *,
    system_prompt: str,
    messages: list[dict[str, str]],
    provider: str | None = None,
    model: str | None = None,
    temperature: float = 0.2,
    max_tokens: int = 1200,
    allow_google_search: bool = False,
) -> AsyncIterator[ChatStreamEvent]:
    requested_provider = _normalize_provider(provider or settings.CHAT_PROVIDER)
    candidates = _resolve_provider_configs(provider=provider, model=model)
    fallback_errors: list[str] = []

    for idx, cfg in enumerate(candidates):
        emitted_any = False
        try:
            async for chunk in _stream_for_provider(
                cfg=cfg,
                system_prompt=system_prompt,
                messages=messages,
                temperature=temperature,
                max_tokens=max_tokens,
                allow_google_search=allow_google_search,
            ):
                emitted_any = True
                yield chunk
            return
        except ChatProviderError as exc:
            fallback_errors.append(f"{cfg.provider}: {exc}")
            is_last = idx == len(candidates) - 1
            if requested_provider != "auto" or emitted_any or is_last:
                if requested_provider == "auto" and len(fallback_errors) > 1:
                    raise ChatProviderError(" | ".join(fallback_errors))
                raise


def _http_timeout() -> httpx.Timeout:
    return httpx.Timeout(connect=20.0, read=120.0, write=30.0, pool=30.0)


async def _extract_http_error(resp: httpx.Response) -> str:
    raw = b""
    try:
        raw = await resp.aread()
    except Exception:
        raw = b""

    text = raw.decode("utf-8", errors="replace").strip()
    if text:
        try:
            payload = json.loads(text)
            if isinstance(payload, dict):
                if "error" in payload and isinstance(payload["error"], dict):
                    text = str(payload["error"].get("message") or payload["error"])
                else:
                    text = str(payload)
        except json.JSONDecodeError:
            pass

    text = text.strip() or f"HTTP {resp.status_code}"
    return f"Upstream chat provider error: {text[:800]}"


async def _stream_anthropic(
    *,
    cfg: ProviderConfig,
    system_prompt: str,
    messages: list[dict[str, str]],
    temperature: float,
    max_tokens: int,
) -> AsyncIterator[ChatStreamEvent]:
    url = f"{cfg.base_url}/v1/messages"
    headers = {
        "x-api-key": cfg.api_key,
        "anthropic-version": "2023-06-01",
        "content-type": "application/json",
    }
    payload = {
        "model": cfg.model,
        "system": system_prompt,
        "messages": messages,
        "temperature": temperature,
        "max_tokens": max_tokens,
        "stream": True,
    }

    async with httpx.AsyncClient(timeout=_http_timeout()) as client:
        async with client.stream("POST", url, headers=headers, json=payload) as resp:
            if resp.status_code >= 400:
                raise ChatProviderError(await _extract_http_error(resp))

            async for line in resp.aiter_lines():
                if not line or not line.startswith("data:"):
                    continue
                data = line[5:].strip()
                if not data or data == "[DONE]":
                    continue
                try:
                    event = json.loads(data)
                except json.JSONDecodeError:
                    continue
                if event.get("type") != "content_block_delta":
                    continue
                delta = event.get("delta") or {}
                if delta.get("type") != "text_delta":
                    continue
                text = delta.get("text")
                if text:
                    yield ChatStreamEvent(type="token", text=text)


async def _stream_openai(
    *,
    cfg: ProviderConfig,
    system_prompt: str,
    messages: list[dict[str, str]],
    temperature: float,
    max_tokens: int,
) -> AsyncIterator[ChatStreamEvent]:
    url = f"{cfg.base_url}/v1/chat/completions"
    headers = {
        "authorization": f"Bearer {cfg.api_key}",
        "content-type": "application/json",
    }
    payload = {
        "model": cfg.model,
        "messages": [
            {"role": "system", "content": system_prompt},
            *messages,
        ],
        "temperature": temperature,
        "max_tokens": max_tokens,
        "stream": True,
    }

    async with httpx.AsyncClient(timeout=_http_timeout()) as client:
        async with client.stream("POST", url, headers=headers, json=payload) as resp:
            if resp.status_code >= 400:
                raise ChatProviderError(await _extract_http_error(resp))

            async for line in resp.aiter_lines():
                if not line or not line.startswith("data:"):
                    continue
                data = line[5:].strip()
                if not data or data == "[DONE]":
                    continue
                try:
                    event = json.loads(data)
                except json.JSONDecodeError:
                    continue
                choices = event.get("choices") or []
                if not choices:
                    continue
                delta = (choices[0] or {}).get("delta") or {}
                text = delta.get("content")
                if text:
                    yield ChatStreamEvent(type="token", text=text)


def _gemini_role(role: str) -> str:
    return "model" if role == "assistant" else "user"


async def _stream_gemini(
    *,
    cfg: ProviderConfig,
    system_prompt: str,
    messages: list[dict[str, str]],
    temperature: float,
    max_tokens: int,
    allow_google_search: bool,
) -> AsyncIterator[ChatStreamEvent]:
    model_name = cfg.model.removeprefix("models/")
    encoded_model = quote(model_name, safe="")
    url = (
        f"{cfg.base_url}/v1beta/models/{encoded_model}:streamGenerateContent"
        f"?alt=sse&key={cfg.api_key}"
    )
    payload = {
        "systemInstruction": {"parts": [{"text": system_prompt}]},
        "contents": [
            {
                "role": _gemini_role(m["role"]),
                "parts": [{"text": m["content"]}],
            }
            for m in messages
        ],
        "generationConfig": {
            "temperature": temperature,
            "maxOutputTokens": max_tokens,
        },
    }
    if allow_google_search and settings.GEMINI_ENABLE_GOOGLE_SEARCH:
        payload["tools"] = [{"google_search": {}}]

    grounded_sources: dict[str, WebGroundingSource] = {}
    usage_metrics: AIUsageMetrics | None = None

    async with httpx.AsyncClient(timeout=_http_timeout()) as client:
        async with client.stream("POST", url, json=payload) as resp:
            if resp.status_code >= 400:
                raise ChatProviderError(await _extract_http_error(resp))

            async for line in resp.aiter_lines():
                if not line or not line.startswith("data:"):
                    continue
                data = line[5:].strip()
                if not data or data == "[DONE]":
                    continue
                try:
                    event = json.loads(data)
                except json.JSONDecodeError:
                    continue

                usage = _extract_gemini_usage_metrics(
                    event.get("usageMetadata"),
                    provider=cfg.provider,
                    model=cfg.model,
                )
                if usage:
                    usage_metrics = usage

                candidates = event.get("candidates") or []
                if not candidates:
                    continue
                candidate = candidates[0] or {}
                content = candidate.get("content") or {}
                for part in content.get("parts") or []:
                    text = part.get("text")
                    if text:
                        yield ChatStreamEvent(type="token", text=text)

                grounding = candidate.get("groundingMetadata") or event.get("groundingMetadata") or {}
                _collect_gemini_web_sources(grounding, grounded_sources)

    if grounded_sources:
        yield ChatStreamEvent(
            type="web_sources",
            web_sources=list(grounded_sources.values()),
        )
    if usage_metrics:
        yield ChatStreamEvent(type="usage", usage=usage_metrics)


def _collect_gemini_web_sources(
    grounding: dict,
    target: dict[str, WebGroundingSource],
) -> None:
    for chunk in grounding.get("groundingChunks") or []:
        web = chunk.get("web") or {}
        url = str(web.get("uri") or web.get("url") or "").strip()
        if not url or url in target:
            continue
        title = str(web.get("title") or url).strip()
        target[url] = WebGroundingSource(title=title or url, url=url)


def _extract_gemini_usage_metrics(
    usage: dict | None,
    *,
    provider: str,
    model: str,
) -> AIUsageMetrics | None:
    if not isinstance(usage, dict):
        return None

    return AIUsageMetrics(
        provider=provider,
        model=model,
        prompt_tokens=int(usage.get("promptTokenCount") or 0),
        completion_tokens=int(usage.get("candidatesTokenCount") or 0),
        total_tokens=int(usage.get("totalTokenCount") or 0),
        thought_tokens=int(usage.get("thoughtsTokenCount") or 0),
        cached_tokens=int(usage.get("cachedContentTokenCount") or 0),
        tool_prompt_tokens=int(usage.get("toolUsePromptTokenCount") or 0),
    )
