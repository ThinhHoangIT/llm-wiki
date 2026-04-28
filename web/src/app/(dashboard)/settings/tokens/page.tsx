'use client'

import * as React from 'react'
import { ArrowLeft, BarChart3, Globe, MessageSquareText } from 'lucide-react'
import { useRouter } from 'next/navigation'

import { apiFetch } from '@/lib/api'
import { useUserStore } from '@/stores'

type TokenUsageSummary = {
  total_requests: number
  total_prompt_tokens: number
  total_completion_tokens: number
  total_tokens: number
  total_thought_tokens: number
  total_cached_tokens: number
  total_tool_prompt_tokens: number
  web_search_requests: number
}

type TokenUsageDay = {
  day: string
  requests: number
  prompt_tokens: number
  completion_tokens: number
  total_tokens: number
}

type TokenUsageModel = {
  provider: string
  model: string
  requests: number
  prompt_tokens: number
  completion_tokens: number
  total_tokens: number
  web_search_requests: number
}

type TokenUsageKnowledgeBase = {
  knowledge_base_id: string | null
  knowledge_base_name: string
  requests: number
  total_tokens: number
}

type TokenUsageEvent = {
  id: string
  provider: string
  model: string
  knowledge_base_id: string | null
  knowledge_base_name: string | null
  prompt_tokens: number
  completion_tokens: number
  total_tokens: number
  thought_tokens: number
  cached_tokens: number
  tool_prompt_tokens: number
  web_search_used: boolean
  created_at: string
}

type TokenUsageResponse = {
  days: number
  summary: TokenUsageSummary
  daily: TokenUsageDay[]
  by_model: TokenUsageModel[]
  by_knowledge_base: TokenUsageKnowledgeBase[]
  recent: TokenUsageEvent[]
}

function formatNumber(value: number): string {
  return value.toLocaleString()
}

function formatPercent(part: number, total: number): string {
  if (!total) return '0%'
  return `${Math.round((part / total) * 100)}%`
}

export default function TokenUsagePage() {
  const router = useRouter()
  const token = useUserStore((s) => s.accessToken)
  const [data, setData] = React.useState<TokenUsageResponse | null>(null)
  const [loading, setLoading] = React.useState(true)

  React.useEffect(() => {
    if (!token) return
    apiFetch<TokenUsageResponse>('/v1/usage/tokens?days=30&limit=20', token)
      .then(setData)
      .catch(() => setData(null))
      .finally(() => setLoading(false))
  }, [token])

  const maxDailyTokens = React.useMemo(
    () => Math.max(...(data?.daily.map((item) => item.total_tokens) ?? [0])),
    [data],
  )

  return (
    <div className="mx-auto max-w-5xl p-8">
      <div className="mb-8 flex items-center gap-3">
        <button
          onClick={() => router.push('/settings')}
          className="cursor-pointer rounded-md p-1 text-muted-foreground transition-colors hover:bg-accent hover:text-foreground"
        >
          <ArrowLeft className="size-4" />
        </button>
        <div>
          <h1 className="text-xl font-semibold tracking-tight">AI Token Usage</h1>
          <p className="mt-1 text-sm text-muted-foreground">
            Track chat token usage by day, model, and wiki.
          </p>
          <p className="mt-1 text-xs text-muted-foreground">
            This dashboard records actual token usage reported by supported AI responses, including Gemini usage metadata.
          </p>
        </div>
      </div>

      {loading && (
        <div className="rounded-2xl border bg-muted/30 p-6 text-sm text-muted-foreground">
          Loading token usage...
        </div>
      )}

      {!loading && !data && (
        <div className="rounded-2xl border bg-muted/30 p-6 text-sm text-muted-foreground">
          Could not load token usage right now.
        </div>
      )}

      {!loading && data && (
        <div className="space-y-8">
          <section className="grid gap-4 md:grid-cols-4">
            <div className="rounded-2xl border p-5">
              <div className="mb-3 flex items-center gap-2 text-muted-foreground">
                <BarChart3 className="size-4" />
                <span className="text-sm">Total tokens</span>
              </div>
              <p className="text-2xl font-semibold">{formatNumber(data.summary.total_tokens)}</p>
              <p className="mt-1 text-xs text-muted-foreground">Last {data.days} days</p>
            </div>
            <div className="rounded-2xl border p-5">
              <div className="mb-3 flex items-center gap-2 text-muted-foreground">
                <MessageSquareText className="size-4" />
                <span className="text-sm">Requests</span>
              </div>
              <p className="text-2xl font-semibold">{formatNumber(data.summary.total_requests)}</p>
              <p className="mt-1 text-xs text-muted-foreground">
                Avg {data.summary.total_requests ? formatNumber(Math.round(data.summary.total_tokens / data.summary.total_requests)) : '0'} tokens/request
              </p>
            </div>
            <div className="rounded-2xl border p-5">
              <div className="mb-3 flex items-center gap-2 text-muted-foreground">
                <span className="text-sm">Prompt vs output</span>
              </div>
              <p className="text-2xl font-semibold">
                {formatPercent(data.summary.total_prompt_tokens, data.summary.total_tokens)}
              </p>
              <p className="mt-1 text-xs text-muted-foreground">
                Prompt {formatNumber(data.summary.total_prompt_tokens)} | Output {formatNumber(data.summary.total_completion_tokens)}
              </p>
            </div>
            <div className="rounded-2xl border p-5">
              <div className="mb-3 flex items-center gap-2 text-muted-foreground">
                <Globe className="size-4" />
                <span className="text-sm">Web-assisted chats</span>
              </div>
              <p className="text-2xl font-semibold">{formatNumber(data.summary.web_search_requests)}</p>
              <p className="mt-1 text-xs text-muted-foreground">
                {formatPercent(data.summary.web_search_requests, data.summary.total_requests)} of all requests
              </p>
            </div>
          </section>

          <section className="rounded-2xl border p-5">
            <div className="mb-4">
              <h2 className="text-base font-medium">Daily usage</h2>
              <p className="mt-1 text-sm text-muted-foreground">
                Token usage from recent chat responses.
              </p>
            </div>
            <div className="space-y-3">
              {data.daily.map((item) => (
                <div key={item.day} className="grid grid-cols-[88px_1fr_96px] items-center gap-3 text-sm">
                  <span className="font-mono text-xs text-muted-foreground">
                    {item.day}
                  </span>
                  <div className="h-2 overflow-hidden rounded-full bg-muted">
                    <div
                      className="h-full rounded-full bg-primary transition-all"
                      style={{
                        width: `${maxDailyTokens ? Math.max(2, (item.total_tokens / maxDailyTokens) * 100) : 0}%`,
                      }}
                    />
                  </div>
                  <span className="text-right font-mono text-xs">
                    {formatNumber(item.total_tokens)}
                  </span>
                </div>
              ))}
            </div>
          </section>

          <section className="grid gap-6 lg:grid-cols-2">
            <div className="rounded-2xl border p-5">
              <h2 className="text-base font-medium">By model</h2>
              <div className="mt-4 space-y-3">
                {data.by_model.length === 0 && (
                  <p className="text-sm text-muted-foreground">No model usage recorded yet.</p>
                )}
                {data.by_model.map((item) => (
                  <div key={`${item.provider}-${item.model}`} className="rounded-xl border p-4">
                    <div className="flex items-start justify-between gap-3">
                      <div>
                        <p className="text-sm font-medium">{item.model}</p>
                        <p className="text-xs uppercase tracking-wide text-muted-foreground">
                          {item.provider}
                        </p>
                      </div>
                      <p className="font-mono text-sm">{formatNumber(item.total_tokens)}</p>
                    </div>
                    <p className="mt-2 text-xs text-muted-foreground">
                      {formatNumber(item.requests)} requests | Prompt {formatNumber(item.prompt_tokens)} | Output {formatNumber(item.completion_tokens)}
                    </p>
                  </div>
                ))}
              </div>
            </div>

            <div className="rounded-2xl border p-5">
              <h2 className="text-base font-medium">By wiki</h2>
              <div className="mt-4 space-y-3">
                {data.by_knowledge_base.length === 0 && (
                  <p className="text-sm text-muted-foreground">No wiki usage recorded yet.</p>
                )}
                {data.by_knowledge_base.map((item) => (
                  <div key={item.knowledge_base_id ?? item.knowledge_base_name} className="rounded-xl border p-4">
                    <div className="flex items-start justify-between gap-3">
                      <div>
                        <p className="text-sm font-medium">{item.knowledge_base_name}</p>
                        <p className="text-xs text-muted-foreground">
                          {formatNumber(item.requests)} requests
                        </p>
                      </div>
                      <p className="font-mono text-sm">{formatNumber(item.total_tokens)}</p>
                    </div>
                  </div>
                ))}
              </div>
            </div>
          </section>

          <section className="rounded-2xl border p-5">
            <h2 className="text-base font-medium">Recent requests</h2>
            <div className="mt-4 space-y-3">
              {data.recent.length === 0 && (
                <p className="text-sm text-muted-foreground">No tracked requests yet.</p>
              )}
              {data.recent.map((item) => (
                <div key={item.id} className="rounded-xl border p-4">
                  <div className="flex flex-wrap items-center justify-between gap-3">
                    <div>
                      <p className="text-sm font-medium">{item.model}</p>
                      <p className="text-xs text-muted-foreground">
                        {(item.knowledge_base_name || 'Unknown wiki')} | {new Date(item.created_at).toLocaleString()}
                      </p>
                    </div>
                    <div className="text-right">
                      <p className="font-mono text-sm">{formatNumber(item.total_tokens)} tokens</p>
                      <p className="text-xs text-muted-foreground">
                        Prompt {formatNumber(item.prompt_tokens)} | Output {formatNumber(item.completion_tokens)}
                      </p>
                    </div>
                  </div>
                  {(item.web_search_used || item.thought_tokens > 0 || item.cached_tokens > 0) && (
                    <div className="mt-3 flex flex-wrap gap-2 text-xs text-muted-foreground">
                      {item.web_search_used && <span className="rounded-full border px-2 py-0.5">Web search</span>}
                      {item.thought_tokens > 0 && (
                        <span className="rounded-full border px-2 py-0.5">
                          Thoughts {formatNumber(item.thought_tokens)}
                        </span>
                      )}
                      {item.cached_tokens > 0 && (
                        <span className="rounded-full border px-2 py-0.5">
                          Cached {formatNumber(item.cached_tokens)}
                        </span>
                      )}
                    </div>
                  )}
                </div>
              ))}
            </div>
          </section>
        </div>
      )}
    </div>
  )
}
