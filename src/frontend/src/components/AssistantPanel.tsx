import { type FormEvent, useState } from 'react'

import { ChatRole, TripRole } from '../constants'
import { type AssistantTurn, useAssistant } from '../hooks/useAssistant'
import { useAddItem, useItinerary } from '../hooks/useItinerary'
import { formatInstant } from '../lib/dates'
import { formatMoney } from '../lib/money'
import type { SourceOffer } from '../services/assistant'
import type { Trip } from '../services/trips'

const TOOL_LABELS: Record<string, string> = {
  get_trip: 'Checking the trip…',
  get_budget: 'Checking the budget…',
  get_itinerary_issues: 'Checking the itinerary for problems…',
  search_offers: 'Searching options…',
  list_trips: 'Checking your trips…',
}

/** Ask for recommendations about this trip. The assistant only reads: adding an option it
 * cites is the participant's own action, through the itinerary like any other add. */
export function AssistantPanel({ trip }: { trip: Trip }) {
  const assistant = useAssistant(trip.id)
  const [question, setQuestion] = useState('')

  function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const text = question.trim()
    if (!text || assistant.pending) return
    setQuestion('')
    void assistant.ask(text)
  }

  return (
    <section aria-labelledby="assistant-heading">
      <h2 id="assistant-heading">Assistant</h2>
      <p className="muted">
        Ask about options for this trip. The assistant only reads the trip and searches; it never
        books or changes anything. Prices it quotes are estimates from this search.
      </p>
      <ol aria-label="Conversation" className="conversation">
        {assistant.turns.map((turn, index) => (
          <Turn key={index} turn={turn} trip={trip} />
        ))}
      </ol>
      {assistant.pending && (
        <p role="status" className="muted">
          {(assistant.tool && TOOL_LABELS[assistant.tool]) ?? 'Thinking…'}
        </p>
      )}
      {assistant.error && (
        <p role="alert" className="error">
          {assistant.error}
        </p>
      )}
      <form aria-label="Ask the assistant" onSubmit={handleSubmit}>
        <label>
          Question
          <textarea
            value={question}
            onChange={(event) => setQuestion(event.target.value)}
            maxLength={4000}
            rows={3}
            placeholder="For example: a place to stay in Valparaíso under 600 USD"
          />
        </label>
        <button type="submit" disabled={assistant.pending || !question.trim()}>
          Ask
        </button>
      </form>
    </section>
  )
}

function Turn({ turn, trip }: { turn: AssistantTurn; trip: Trip }) {
  if (turn.role === ChatRole.User) {
    return (
      <li className="turn turn-user">
        <strong>You:</strong> {turn.content}
      </li>
    )
  }
  return (
    <li className="turn turn-assistant">
      <strong>Assistant:</strong>
      <p className="answer">{turn.content}</p>
      {turn.answer?.notices.map((notice, index) => (
        <p key={index} role="note" className="error">
          {notice.message}
        </p>
      ))}
      {turn.answer && turn.answer.sources.length > 0 && (
        <Sources sources={turn.answer.sources} trip={trip} />
      )}
    </li>
  )
}

function Sources({ sources, trip }: { sources: SourceOffer[]; trip: Trip }) {
  const itinerary = useItinerary(trip.id)
  const addItem = useAddItem(trip.id)
  const [message, setMessage] = useState<string | null>(null)
  const canAdd = trip.role !== TripRole.Viewer && itinerary.data !== undefined
  const added = new Set(itinerary.data?.items.map((item) => item.offer.id) ?? [])

  function add(offer: SourceOffer) {
    if (!itinerary.data) return
    setMessage(null)
    addItem.mutate(
      { offer_id: offer.id, expected_version: itinerary.data.trip_version },
      {
        onSuccess: () => setMessage(`Added ${offer.title} to the itinerary.`),
        onError: (error) => setMessage(error.message),
      },
    )
  }

  return (
    <ul aria-label="Cited options">
      {sources.map((offer) => (
        <li key={offer.id} className="offer">
          <strong>{offer.title}</strong> · {offer.destination}
          <p>
            {formatMoney(offer.price, offer.currency)} total · Estimate, valid until{' '}
            {formatInstant(offer.valid_until)}
          </p>
          <p className="muted">
            {formatInstant(offer.starts_at)} → {formatInstant(offer.ends_at)}
          </p>
          {canAdd &&
            (added.has(offer.id) ? (
              <span className="badge">In itinerary</span>
            ) : (
              <button type="button" disabled={addItem.isPending} onClick={() => add(offer)}>
                Add to itinerary
              </button>
            ))}
        </li>
      ))}
      {message && <li role="status">{message}</li>}
    </ul>
  )
}
