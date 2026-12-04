// The read-only trip assistant, a separate service behind /assistant. It answers over SSE.

import { EventStreamContentType, fetchEventSource } from '@microsoft/fetch-event-source'

import { AssistantEvent, type ChatRole, type Currency } from '../constants'
import { authHeaders, errorFrom } from './api'

const ASSISTANT_BASE = '/assistant'

export interface ChatTurn {
  role: ChatRole
  content: string
}

/** An offer the answer cites, as searched this turn: an estimate for the whole party. */
export interface SourceOffer {
  id: string
  title: string
  category: string
  destination: string
  starts_at: string
  ends_at: string
  price: string
  currency: Currency
  valid_until: string
}

/** Something the answer could not check, reported by the service itself. */
export interface AssistantNotice {
  code: string
  message: string
}

export interface AssistantAnswer {
  text: string
  sources: SourceOffer[]
  notices: AssistantNotice[]
}

export interface AssistantFailure {
  code: string
  message: string
}

export interface AssistantHandlers {
  onTool: (tool: string) => void
  onAnswer: (answer: AssistantAnswer) => void
  onFailure: (failure: AssistantFailure) => void
}

/** Sends the conversation and streams one turn. Rejects with an ApiError when the request
 * itself is refused (signed out, not a participant, assistant not configured). */
export function askAssistant(
  tripId: string,
  messages: ChatTurn[],
  handlers: AssistantHandlers,
  signal: AbortSignal,
): Promise<void> {
  return fetchEventSource(`${ASSISTANT_BASE}/trips/${tripId}/messages`, {
    method: 'POST',
    headers: { ...authHeaders(), 'Content-Type': 'application/json' },
    body: JSON.stringify({ messages }),
    signal,
    // A turn is one request: keep it running in a background tab, and never replay it.
    openWhenHidden: true,
    async onopen(response) {
      const type = response.headers.get('content-type') ?? ''
      if (response.ok && type.startsWith(EventStreamContentType)) return
      throw await errorFrom(response)
    },
    onmessage(message) {
      // Keep-alive comments sent while a turn is slow arrive as messages with no data.
      if (!message.data) return
      const data: unknown = JSON.parse(message.data)
      if (message.event === AssistantEvent.Tool) handlers.onTool((data as { tool: string }).tool)
      else if (message.event === AssistantEvent.Answer) handlers.onAnswer(data as AssistantAnswer)
      else if (message.event === AssistantEvent.Error) handlers.onFailure(data as AssistantFailure)
    },
    onerror(error: unknown) {
      throw error
    },
  })
}
