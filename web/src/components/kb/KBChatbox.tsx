'use client'

import * as React from 'react'
import { MessageSquare, SendHorizontal, Sparkles, Save, X, Loader2, ExternalLink } from 'lucide-react'
import { toast } from 'sonner'

import { apiFetch, apiStreamSSE } from '@/lib/api'
import type {
  ChatReference,
  ChatSearchResponse,
  ChatWebReference,
  DocumentListItem,
} from '@/lib/types'
import { useUserStore } from '@/stores'
import { Button } from '@/components/ui/button'
import { Textarea } from '@/components/ui/textarea'
import { Badge } from '@/components/ui/badge'

type ChatRole = 'user' | 'assistant'

type ChatBubble = {
  id: string
  role: ChatRole
  content: string
  references: ChatReference[]
  webReferences: ChatWebReference[]
  loading?: boolean
}

type FileBackMode = 'expand' | 'save'

type Props = {
  kbId: string
  contextHint?: string
  onReferenceClick?: (source: string) => void
}

function makeId(): string {
  if (typeof crypto !== 'undefined' && 'randomUUID' in crypto) {
    return crypto.randomUUID()
  }
  return `${Date.now()}-${Math.random().toString(36).slice(2)}`
}

function buildTitle(text: string): string {
  const line = text
    .split('\n')
    .map((segment) => segment.trim())
    .find(Boolean)
  if (!line) return 'AI Insight'
  return line.replace(/[#*_`>\[\]]+/g, '').slice(0, 80) || 'AI Insight'
}

function normalizeReferences(value: unknown): ChatReference[] {
  if (!Array.isArray(value)) return []
  return value
    .map((item): ChatReference | null => {
      if (!item || typeof item !== 'object') return null
      const ref = item as Record<string, unknown>
      if (typeof ref.filename !== 'string') return null
      return {
        index: typeof ref.index === 'number' ? ref.index : 0,
        document_id: typeof ref.document_id === 'string' ? ref.document_id : null,
        filename: ref.filename,
        title: typeof ref.title === 'string' ? ref.title : null,
        path: typeof ref.path === 'string' ? ref.path : '/',
        chunk_index: typeof ref.chunk_index === 'number' ? ref.chunk_index : null,
        page: typeof ref.page === 'number' ? ref.page : null,
        header_breadcrumb:
          typeof ref.header_breadcrumb === 'string' ? ref.header_breadcrumb : null,
      }
    })
    .filter((ref): ref is ChatReference => ref !== null)
}

function normalizeWebReferences(value: unknown): ChatWebReference[] {
  if (!Array.isArray(value)) return []
  return value
    .map((item): ChatWebReference | null => {
      if (!item || typeof item !== 'object') return null
      const ref = item as Record<string, unknown>
      if (typeof ref.url !== 'string' || !ref.url.trim()) return null
      return {
        title:
          typeof ref.title === 'string' && ref.title.trim() ? ref.title.trim() : ref.url,
        url: ref.url,
      }
    })
    .filter((ref): ref is ChatWebReference => ref !== null)
}

export function KBChatbox({ kbId, contextHint, onReferenceClick }: Props) {
  const token = useUserStore((s) => s.accessToken)
  const [open, setOpen] = React.useState(false)
  const [input, setInput] = React.useState('')
  const [sending, setSending] = React.useState(false)
  const [savingTarget, setSavingTarget] = React.useState<{ id: string; mode: FileBackMode } | null>(null)
  const [messages, setMessages] = React.useState<ChatBubble[]>([])
  const messagesRef = React.useRef<ChatBubble[]>([])
  const scrollerRef = React.useRef<HTMLDivElement | null>(null)

  React.useEffect(() => {
    messagesRef.current = messages
  }, [messages])

  React.useEffect(() => {
    if (!open || !scrollerRef.current) return
    scrollerRef.current.scrollTo({ top: scrollerRef.current.scrollHeight, behavior: 'smooth' })
  }, [messages, open])

  const patchAssistant = React.useCallback((id: string, patch: Partial<ChatBubble>) => {
    setMessages((prev) => prev.map((msg) => (msg.id === id ? { ...msg, ...patch } : msg)))
  }, [])

  const appendAssistantText = React.useCallback((id: string, text: string) => {
    if (!text) return
    setMessages((prev) =>
      prev.map((msg) =>
        msg.id === id ? { ...msg, content: `${msg.content}${text}` } : msg
      ),
    )
  }, [])

  const buildHistoryPayload = React.useCallback((items: ChatBubble[]) => {
    return items.map((msg) => ({
      role: msg.role,
      content: msg.content,
    }))
  }, [])

  const handleSend = React.useCallback(async () => {
    if (!token) {
      toast.error('Please sign in to use AI chat')
      return
    }

    const question = input.trim()
    if (!question || sending) return
    const retrievalQuery = [contextHint?.trim(), question]
      .filter((part): part is string => Boolean(part))
      .join(' ')
      .slice(0, 2000)

    const current = messagesRef.current
    const userMessage: ChatBubble = {
      id: makeId(),
      role: 'user',
      content: question,
      references: [],
      webReferences: [],
    }
    const assistantId = makeId()
    const assistantMessage: ChatBubble = {
      id: assistantId,
      role: 'assistant',
      content: '',
      references: [],
      webReferences: [],
      loading: true,
    }

    setInput('')
    setSending(true)
    setMessages([...current, userMessage, assistantMessage])

    try {
      const search = await apiFetch<ChatSearchResponse>('/v1/chat/search', token, {
        method: 'POST',
        body: JSON.stringify({
          knowledge_base_id: kbId,
          query: retrievalQuery || question,
          top_k: 8,
          include_wiki: true,
        }),
      })

      const contextChunks = search.chunks.map((chunk) => ({
        document_id: chunk.document_id,
        filename: chunk.filename,
        title: chunk.title,
        path: chunk.path,
        chunk_index: chunk.chunk_index,
        page: chunk.page,
        header_breadcrumb: chunk.header_breadcrumb,
        content: chunk.content,
      }))

      let streamedRefs: ChatReference[] = []
      let streamedWebRefs: ChatWebReference[] = []
      let streamError = ''

      await apiStreamSSE(
        '/v1/chat/completions',
        token,
        {
          method: 'POST',
          body: JSON.stringify({
            knowledge_base_id: kbId,
            provider: 'auto',
            question,
            history: buildHistoryPayload(current),
            context_chunks: contextChunks,
            include_wiki: true,
          }),
        },
        ({ event, data }) => {
          const payload =
            data && typeof data === 'object' ? (data as Record<string, unknown>) : {}
          const type = typeof payload.type === 'string' ? payload.type : event

          if (type === 'token') {
            const text = typeof payload.text === 'string' ? payload.text : ''
            appendAssistantText(assistantId, text)
            return
          }

          if (type === 'meta' || type === 'done') {
            streamedRefs = normalizeReferences(payload.references)
            streamedWebRefs = normalizeWebReferences(payload.web_references)
            patchAssistant(assistantId, {
              references: streamedRefs,
              webReferences: streamedWebRefs,
            })
            if (type === 'done' && typeof payload.text === 'string') {
              setMessages((prev) =>
                prev.map((msg) =>
                  msg.id === assistantId && !msg.content ? { ...msg, content: payload.text } : msg,
                ),
              )
            }
            return
          }

          if (type === 'error') {
            streamError = typeof payload.error === 'string' ? payload.error : 'AI stream failed'
          }
        },
      )

      if (streamError) {
        throw new Error(streamError)
      }

      patchAssistant(assistantId, {
        loading: false,
        references: streamedRefs,
        webReferences: streamedWebRefs,
      })
    } catch (error) {
      const message = error instanceof Error ? error.message : 'Failed to generate response'
      patchAssistant(assistantId, {
        loading: false,
        content: `Could not generate response: ${message}`,
      })
      toast.error(message)
    } finally {
      patchAssistant(assistantId, { loading: false })
      setSending(false)
    }
  }, [appendAssistantText, buildHistoryPayload, contextHint, input, kbId, patchAssistant, sending, token])

  const handleKeyDown = (e: React.KeyboardEvent<HTMLTextAreaElement>) => {
    if (e.key === 'Enter' && !e.shiftKey) {
      e.preventDefault()
      void handleSend()
    }
  }

  const handleFileBack = React.useCallback(
    async (target: ChatBubble, mode: FileBackMode) => {
      if (!token) {
        toast.error('Please sign in to save insights')
        return
      }

      setSavingTarget({ id: target.id, mode })
      try {
        const all = messagesRef.current
        const targetIndex = all.findIndex((msg) => msg.id === target.id)
        const relevant = targetIndex >= 0 ? all.slice(0, targetIndex + 1) : all

        const payload = {
          knowledge_base_id: kbId,
          insight: target.content,
          title: buildTitle(target.content),
          path: '/wiki/insights/',
          chat_messages:
            mode === 'expand'
              ? relevant.map((msg) => ({ role: msg.role, content: msg.content }))
              : [],
          references: target.references,
          web_references: target.webReferences,
        }

        const saved = await apiFetch<DocumentListItem>('/v1/documents/file-back', token, {
          method: 'POST',
          body: JSON.stringify(payload),
        })
        toast.success(
          mode === 'expand'
            ? `Saved wiki page: ${saved.path}${saved.filename}`
            : `Saved insight: ${saved.path}${saved.filename}`,
        )
      } catch (error) {
        const message = error instanceof Error ? error.message : 'Failed to save insight'
        toast.error(message)
      } finally {
        setSavingTarget(null)
      }
    },
    [kbId, token],
  )

  if (!open) {
    return (
      <div className="absolute right-4 bottom-4 z-40">
        <Button
          onClick={() => setOpen(true)}
          className="rounded-full shadow-lg"
          size="sm"
        >
          <MessageSquare className="size-4" />
          AI Chat
        </Button>
      </div>
    )
  }

  return (
    <div className="absolute right-4 bottom-4 z-40 w-[380px] max-w-[calc(100vw-1.5rem)] rounded-xl border bg-background shadow-xl">
      <div className="flex items-center justify-between border-b px-3 py-2">
        <div className="flex items-center gap-2">
          <MessageSquare className="size-4 text-primary" />
          <p className="text-sm font-medium">RAG Chat</p>
        </div>
        <Button
          variant="ghost"
          size="icon"
          className="size-7"
          onClick={() => setOpen(false)}
          aria-label="Close chat"
        >
          <X className="size-4" />
        </Button>
      </div>

      <div ref={scrollerRef} className="h-[360px] overflow-y-auto px-3 py-3 space-y-3">
        {!messages.length && (
          <div className="rounded-lg border bg-muted/40 px-3 py-2 text-xs text-muted-foreground">
            Ask about your documents. Answers cite wiki sources and can add live web sources when needed.
          </div>
        )}

        {messages.map((msg) => {
          const isAssistant = msg.role === 'assistant'
          const isSaving = savingTarget?.id === msg.id
          return (
            <div key={msg.id} className={`flex ${isAssistant ? 'justify-start' : 'justify-end'}`}>
              <div
                className={
                  isAssistant
                    ? 'max-w-[92%] rounded-xl border bg-muted/30 px-3 py-2'
                    : 'max-w-[88%] rounded-xl bg-primary px-3 py-2 text-primary-foreground'
                }
              >
                <p className="whitespace-pre-wrap text-sm leading-relaxed">
                  {msg.content || (msg.loading ? 'Thinking...' : '')}
                </p>

                {isAssistant && msg.references.length > 0 && (
                  <div className="mt-2 space-y-1.5">
                    <p className="text-[11px] font-medium text-muted-foreground">References</p>
                    <div className="flex flex-wrap gap-1.5">
                      {msg.references.map((ref) => (
                        <button
                          key={`${msg.id}-${ref.index}-${ref.filename}`}
                          onClick={() => {
                            const pageSuffix = ref.page ? `, p.${ref.page}` : ''
                            onReferenceClick?.(`${ref.filename}${pageSuffix}`)
                          }}
                          className="inline-flex cursor-pointer items-center rounded-md border px-2 py-0.5 text-[11px] hover:bg-accent"
                          title={ref.title || ref.filename}
                        >
                          [{ref.index}] {ref.filename}
                        </button>
                      ))}
                    </div>
                  </div>
                )}

                {isAssistant && msg.webReferences.length > 0 && (
                  <div className="mt-2 space-y-1.5">
                    <p className="text-[11px] font-medium text-muted-foreground">Web Sources</p>
                    <div className="flex flex-wrap gap-1.5">
                      {msg.webReferences.map((ref) => (
                        <a
                          key={`${msg.id}-${ref.url}`}
                          href={ref.url}
                          target="_blank"
                          rel="noreferrer"
                          className="inline-flex items-center gap-1 rounded-md border px-2 py-0.5 text-[11px] hover:bg-accent"
                          title={ref.title}
                        >
                          {ref.title}
                          <ExternalLink className="size-3" />
                        </a>
                      ))}
                    </div>
                  </div>
                )}

                {isAssistant && !msg.loading && msg.content.trim() && (
                  <div className="mt-2 flex flex-wrap gap-1.5">
                    <Button
                      variant="outline"
                      size="sm"
                      className="h-7 px-2 text-xs"
                      onClick={() => void handleFileBack(msg, 'expand')}
                      disabled={Boolean(isSaving)}
                    >
                      {isSaving && savingTarget?.mode === 'expand' ? (
                        <Loader2 className="size-3 animate-spin" />
                      ) : (
                        <Sparkles className="size-3" />
                      )}
                      Luu thanh trang wiki
                    </Button>
                    <Button
                      variant="ghost"
                      size="sm"
                      className="h-7 px-2 text-xs"
                      onClick={() => void handleFileBack(msg, 'save')}
                      disabled={Boolean(isSaving)}
                    >
                      {isSaving && savingTarget?.mode === 'save' ? (
                        <Loader2 className="size-3 animate-spin" />
                      ) : (
                        <Save className="size-3" />
                      )}
                      Luu Insight
                    </Button>
                  </div>
                )}
              </div>
            </div>
          )
        })}
      </div>

      <div className="border-t px-3 py-2">
        <div className="mb-2 flex items-center gap-2">
          <Badge variant="muted">SSE</Badge>
          <span className="text-[11px] text-muted-foreground">Top 8 chunks per question</span>
        </div>
        <div className="flex items-end gap-2">
          <Textarea
            value={input}
            onChange={(e) => setInput(e.target.value)}
            onKeyDown={handleKeyDown}
            placeholder="Ask about documents in this wiki..."
            className="min-h-[60px] max-h-36 resize-y text-sm"
          />
          <Button onClick={() => void handleSend()} disabled={sending || !input.trim()} size="icon">
            {sending ? <Loader2 className="size-4 animate-spin" /> : <SendHorizontal className="size-4" />}
          </Button>
        </div>
      </div>
    </div>
  )
}
