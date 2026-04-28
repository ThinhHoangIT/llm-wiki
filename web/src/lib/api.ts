const API_URL = process.env.NEXT_PUBLIC_API_URL || 'http://localhost:8000'

export type SSEEvent = {
  event: string
  data: unknown
}

export async function apiFetch<T>(
  path: string,
  token: string,
  options?: RequestInit,
): Promise<T> {
  const res = await fetch(`${API_URL}${path}`, {
    ...options,
    headers: {
      'Content-Type': 'application/json',
      Authorization: `Bearer ${token}`,
      ...options?.headers,
    },
  })
  if (!res.ok) {
    const body = await res.json().catch(() => ({}))
    throw new Error(body.detail || `API error: ${res.status}`)
  }
  if (res.status === 204) return undefined as T
  return res.json()
}

export async function apiStreamSSE(
  path: string,
  token: string,
  options: RequestInit,
  onEvent: (event: SSEEvent) => void,
): Promise<void> {
  const res = await fetch(`${API_URL}${path}`, {
    ...options,
    headers: {
      'Content-Type': 'application/json',
      Authorization: `Bearer ${token}`,
      ...options.headers,
    },
  })
  if (!res.ok) {
    const body = await res.json().catch(() => ({}))
    throw new Error(body.detail || `API error: ${res.status}`)
  }
  if (!res.body) {
    throw new Error('Stream body is empty')
  }

  const reader = res.body.getReader()
  const decoder = new TextDecoder()
  let buffer = ''

  while (true) {
    const { value, done } = await reader.read()
    if (done) break
    buffer += decoder.decode(value, { stream: true }).replace(/\r\n/g, '\n')

    let boundary = buffer.indexOf('\n\n')
    while (boundary !== -1) {
      const chunk = buffer.slice(0, boundary)
      buffer = buffer.slice(boundary + 2)
      boundary = buffer.indexOf('\n\n')

      if (!chunk.trim()) continue

      let eventName = 'message'
      const dataParts: string[] = []
      for (const line of chunk.split('\n')) {
        if (line.startsWith('event:')) {
          eventName = line.slice(6).trim() || 'message'
        } else if (line.startsWith('data:')) {
          dataParts.push(line.slice(5).trimStart())
        }
      }
      if (!dataParts.length) continue

      const rawData = dataParts.join('\n')
      if (!rawData || rawData === '[DONE]') continue

      let parsed: unknown = rawData
      try {
        parsed = JSON.parse(rawData)
      } catch {
        // Keep raw string payload if the event is not JSON.
      }

      onEvent({ event: eventName, data: parsed })
    }
  }
}
