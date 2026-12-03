import { screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it } from 'vitest'

import { Currency, ErrorCode, IssueCode, PriceBasis, SearchCategory, TripRole } from '../constants'
import { Paths } from '../routes'
import type { ItineraryItem } from '../services/itinerary'
import type { Offer } from '../services/search'
import { itineraryFixture, membersFixture, tripFixture } from '../test/fixtures'
import { mockApi, renderApp, signedIn } from '../test/render'

const trip = tripFixture()
const TRIP = `/api/trips/${trip.id}`
const ITEMS = `${TRIP}/items`

function offer(id: string, overrides: Partial<Offer> = {}): Offer {
  return {
    id,
    provider_id: 'altiplano-lodges',
    category: SearchCategory.Accommodation,
    title: `Option ${id}`,
    description: 'Room for three.',
    destination: 'Lisbon',
    origin: null,
    starts_at: '2030-06-10T15:00:00-03:00',
    ends_at: '2030-06-13T11:00:00-03:00',
    travelers: 3,
    price: '420.00',
    currency: Currency.Usd,
    revision: 'rev-1',
    available: true,
    valid_until: '2030-06-01T12:15:00Z',
    restrictions: [],
    ...overrides,
  }
}

function item(id: string, position: number, overrides: Partial<ItineraryItem> = {}): ItineraryItem {
  return {
    id: `item-${id}`,
    position,
    offer: offer(id),
    price_basis: PriceBasis.Estimate,
    quoted_at: '2030-06-01T12:00:00Z',
    ...overrides,
  }
}

const saved = itineraryFixture({
  trip_version: 3,
  items: [
    item('a', 0),
    item('b', 1, {
      price_basis: PriceBasis.ExpiredEstimate,
      offer: offer('b', { price: '80.50' }),
    }),
  ],
  issues: [
    {
      code: IssueCode.ExpiredQuote,
      message: 'The price of "Option b" expired; it may have changed.',
      item_ids: ['item-b'],
      dates: [],
    },
    {
      code: IssueCode.NightsWithoutAccommodation,
      message: "1 of the trip's nights have no accommodation.",
      item_ids: [],
      dates: ['2030-06-12'],
    },
  ],
  estimated_total: '500.50',
})

function renderTrip(role: TripRole, routes: Parameters<typeof mockApi>[0] = {}) {
  signedIn()
  const fetchMock = mockApi({
    [`GET ${TRIP}`]: [{ status: 200, body: tripFixture({ role, version: 3 }) }],
    [`GET ${TRIP}/members`]: [{ status: 200, body: membersFixture() }],
    [`GET ${ITEMS}`]: [{ status: 200, body: saved }],
    ...routes,
  })
  renderApp(Paths.trip(trip.id))
  return fetchMock
}

async function itemList() {
  return within(await screen.findByRole('list', { name: 'Itinerary items' }))
}

function bodyOf(fetchMock: ReturnType<typeof mockApi>, method: string, url: string): unknown {
  const call = fetchMock.mock.calls.find(
    ([input, init]) => String(input).split('?')[0] === url && init?.method === method,
  )
  return call?.[1]?.body === undefined ? undefined : JSON.parse(String(call[1].body))
}

describe('ItineraryPanel', () => {
  it('shows schedules, price basis, freshness, issues, the estimated total, and the rules', async () => {
    renderTrip(TripRole.Viewer)

    const items = await itemList()
    expect(items.getAllByRole('listitem')).toHaveLength(2)
    expect(
      items.getAllByText(/2030-06-10 15:00 UTC-03:00 – 2030-06-13 11:00 UTC-03:00/),
    ).toHaveLength(2)
    expect(items.getByText('Estimate')).toBeInTheDocument()
    expect(items.getByText('Expired estimate')).toBeInTheDocument()
    expect(items.getByText(/80\.50 USD total/)).toBeInTheDocument()
    expect(items.getByText(/price was valid until 2030-06-01 12:15 UTC/)).toBeInTheDocument()
    expect(screen.getByText('500.50 USD')).toBeInTheDocument()
    expect(screen.getByText(/an estimate, not a confirmed cost/)).toBeInTheDocument()
    const issues = within(screen.getByRole('list', { name: 'Itinerary issues' }))
    expect(issues.getByText(/Option b" expired/)).toBeInTheDocument()
    expect(issues.getByText(/Nights: 2030-06-12\./)).toBeInTheDocument()
    expect(screen.getByRole('list', { name: 'Scheduling rules' })).toBeInTheDocument()
  })

  it('shows no editing controls to a viewer', async () => {
    renderTrip(TripRole.Viewer)

    await itemList()
    expect(screen.queryByRole('button', { name: /Remove/ })).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /Move/ })).not.toBeInTheDocument()
  })

  it('reorders with the current version and shows the saved order', async () => {
    const reordered = itineraryFixture({
      ...saved,
      trip_version: 4,
      items: [item('b', 0), item('a', 1)],
    })
    const fetchMock = renderTrip(TripRole.Editor, {
      [`PUT ${ITEMS}/order`]: [{ status: 200, body: reordered }],
    })

    await userEvent.click((await itemList()).getByRole('button', { name: 'Move “Option b” up' }))

    expect(await screen.findByText('New order saved.')).toHaveAttribute('role', 'status')
    expect(bodyOf(fetchMock, 'PUT', `${ITEMS}/order`)).toEqual({
      item_ids: ['item-b', 'item-a'],
      expected_version: 3,
    })
    const titles = (await itemList()).getAllByText(/^Option [ab]$/).map((node) => node.textContent)
    expect(titles).toEqual(['Option b', 'Option a'])
  })

  it('removes an item with the current version', async () => {
    const fetchMock = renderTrip(TripRole.Organizer, {
      [`DELETE ${ITEMS}/item-a`]: [
        { status: 200, body: itineraryFixture({ trip_version: 4, items: [item('b', 0)] }) },
      ],
    })

    await userEvent.click((await itemList()).getByRole('button', { name: 'Remove “Option a”' }))

    expect(await screen.findByText('Removed “Option a”.')).toHaveAttribute('role', 'status')
    const call = fetchMock.mock.calls.find(([, init]) => init?.method === 'DELETE')
    expect(String(call?.[0])).toBe(`${ITEMS}/item-a?expected_version=3`)
  })

  it('says the change was not saved and reloads after VERSION_CONFLICT', async () => {
    const fetchMock = renderTrip(TripRole.Editor, {
      [`GET ${ITEMS}`]: [
        { status: 200, body: saved },
        { status: 200, body: itineraryFixture({ ...saved, trip_version: 5 }) },
      ],
      [`DELETE ${ITEMS}/item-a`]: [
        {
          status: 409,
          body: {
            code: ErrorCode.VersionConflict,
            message: 'The trip was changed by someone else. Reload it and try again.',
          },
        },
      ],
    })

    await userEvent.click((await itemList()).getByRole('button', { name: 'Remove “Option a”' }))

    expect(await screen.findByRole('alert')).toHaveTextContent(
      /^Not saved: The trip was changed by someone else\..*has been reloaded/,
    )
    await expect
      .poll(() => fetchMock.mock.calls.filter(([input]) => String(input) === ITEMS).length)
      .toBeGreaterThanOrEqual(2)
  })
})
