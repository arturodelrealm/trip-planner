import { screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import { TripRole } from '../constants'
import { Paths } from '../routes'
import { type AssistantHandlers, askAssistant, type ChatTurn } from '../services/assistant'
import { itineraryFixture, membersFixture, tripFixture } from '../test/fixtures'
import { mockApi, renderApp, signedIn } from '../test/render'

vi.mock('../services/assistant', () => ({ askAssistant: vi.fn() }))

const trip = tripFixture()
const TRIP = `/api/trips/${trip.id}`
const OFFER = {
  id: 'hostel-1',
  title: 'Harbor Hostel',
  category: 'accommodation',
  destination: 'Lisbon',
  starts_at: '2030-06-10T15:00:00Z',
  ends_at: '2030-06-12T11:00:00Z',
  price: '340.00',
  currency: 'USD' as const,
  valid_until: '2030-06-01T12:00:00Z',
}

function renderTrip(role: TripRole) {
  signedIn()
  mockApi({
    [`GET ${TRIP}`]: [{ status: 200, body: tripFixture({ role }) }],
    [`GET ${TRIP}/members`]: [{ status: 200, body: membersFixture() }],
    [`GET ${TRIP}/items`]: [{ status: 200, body: itineraryFixture() }],
    [`GET ${TRIP}/documents`]: [{ status: 200, body: [] }],
  })
  renderApp(Paths.trip(trip.id))
}

async function ask(question: string) {
  await userEvent.type(await screen.findByLabelText('Question'), question)
  await userEvent.click(screen.getByRole('button', { name: 'Ask' }))
}

describe('AssistantPanel', () => {
  beforeEach(() => {
    vi.mocked(askAssistant).mockReset()
  })

  it('shows the answer with its notices and cited options as estimates', async () => {
    vi.mocked(askAssistant).mockImplementation(
      async (_tripId: string, _messages: ChatTurn[], handlers: AssistantHandlers) => {
        handlers.onTool('search_offers')
        handlers.onAnswer({
          text: 'Harbor Hostel [hostel-1] is $340.00 in total.',
          sources: [OFFER],
          notices: [{ code: 'SEARCH_INCOMPLETE', message: 'Results for Porto are partial.' }],
        })
      },
    )
    renderTrip(TripRole.Editor)

    await ask('A cheap hostel?')

    const conversation = within(screen.getByRole('list', { name: 'Conversation' }))
    expect(await conversation.findByText(/is \$340.00 in total/)).toBeInTheDocument()
    expect(conversation.getByRole('note')).toHaveTextContent('Results for Porto are partial.')
    const option = within(conversation.getByRole('list', { name: 'Cited options' }))
    expect(option.getByText(/Estimate, valid until/)).toBeInTheDocument()
    expect(option.getByRole('button', { name: 'Add to itinerary' })).toBeInTheDocument()
    expect(vi.mocked(askAssistant).mock.calls[0][1]).toEqual([
      { role: 'user', content: 'A cheap hostel?' },
    ])
  })

  it('offers no add button to a viewer', async () => {
    vi.mocked(askAssistant).mockImplementation(
      async (_tripId: string, _messages: ChatTurn[], handlers: AssistantHandlers) => {
        handlers.onAnswer({ text: 'Harbor Hostel [hostel-1].', sources: [OFFER], notices: [] })
      },
    )
    renderTrip(TripRole.Viewer)

    await ask('Options?')

    expect(await screen.findByRole('list', { name: 'Cited options' })).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Add to itinerary' })).not.toBeInTheDocument()
  })

  it('reports a failed turn instead of staying silent', async () => {
    vi.mocked(askAssistant).mockImplementation(
      async (_tripId: string, _messages: ChatTurn[], handlers: AssistantHandlers) => {
        handlers.onFailure({ code: 'LLM_RATE_LIMITED', message: 'The model is busy right now.' })
      },
    )
    renderTrip(TripRole.Viewer)

    await ask('Options?')

    expect(await screen.findByRole('alert')).toHaveTextContent('The model is busy right now.')
  })
})
