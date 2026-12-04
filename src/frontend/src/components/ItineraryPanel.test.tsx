import { screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it } from 'vitest'

import {
  Currency,
  ErrorCode,
  IssueCode,
  PriceBasis,
  SearchCategory,
  TripEventKind,
  TripRole,
} from '../constants'
import { Paths } from '../routes'
import type { ItineraryItem } from '../services/itinerary'
import type { Offer } from '../services/search'
import { budgetFixture, itineraryFixture, membersFixture, tripFixture } from '../test/fixtures'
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

function item(id: string, overrides: Partial<ItineraryItem> = {}): ItineraryItem {
  return {
    id: `item-${id}`,
    offer: offer(id),
    price_basis: PriceBasis.Estimate,
    price: '420.00',
    quoted_at: '2030-06-01T12:00:00Z',
    bookings: [],
    ...overrides,
  }
}

const saved = itineraryFixture({
  trip_version: 3,
  items: [
    item('a'),
    item('b', {
      price_basis: PriceBasis.ExpiredEstimate,
      price: '80.50',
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
  budget: budgetFixture({
    estimate: '420.00',
    expired_estimate: '80.50',
    outstanding_estimates: '500.50',
    projected_total: '500.50',
    budget_remaining: '1999.50',
    projected_per_traveler: '166.83',
  }),
})

function renderTrip(role: TripRole, routes: Parameters<typeof mockApi>[0] = {}) {
  signedIn()
  const fetchMock = mockApi({
    [`GET ${TRIP}`]: [{ status: 200, body: tripFixture({ role, version: 3 }) }],
    [`GET ${TRIP}/members`]: [{ status: 200, body: membersFixture() }],
    [`GET ${TRIP}/documents`]: [{ status: 200, body: [] }],
    [`GET ${ITEMS}`]: [{ status: 200, body: saved }],
    ...routes,
  })
  renderApp(Paths.trip(trip.id))
  return fetchMock
}

async function itemList() {
  return within(await screen.findByRole('list', { name: 'Itinerary items' }))
}

describe('ItineraryPanel', () => {
  it('shows schedules, price basis, freshness, issues, the budget, and the rules', async () => {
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
    expect(screen.queryByText(/Estimated total/)).not.toBeInTheDocument()
    const issues = within(screen.getByRole('list', { name: 'Itinerary issues' }))
    expect(issues.getByText(/Option b" expired/)).toBeInTheDocument()
    expect(issues.getByText(/Nights: 2030-06-12\./)).toBeInTheDocument()
    expect(screen.getByRole('list', { name: 'Scheduling rules' })).toBeInTheDocument()
    expect(screen.getByRole('list', { name: 'Pricing rules' })).toHaveTextContent(
      'rounded half up to the cent',
    )
  })

  it('shows every budget figure exactly as the backend sent it, including an overrun', async () => {
    // Deliberately inconsistent figures: any arithmetic in the UI would show a different value.
    const budget = budgetFixture({
      budget_amount: '1000.00',
      confirmed: '11.11',
      pending: '22.22',
      unknown: '33.33',
      estimate: '44.44',
      expired_estimate: '55.55',
      outstanding_estimates: '66.66',
      projected_total: '1000.01',
      budget_remaining: '-0.01',
      projected_per_traveler: '333.34',
    })
    renderTrip(TripRole.Viewer, {
      [`GET ${ITEMS}`]: [
        {
          status: 200,
          body: itineraryFixture({
            items: [item('a')],
            budget,
            issues: [
              {
                code: IssueCode.BudgetExceeded,
                message: 'The projected total of USD 1000.01 exceeds the budget of USD 1000.00.',
                item_ids: [],
                dates: [],
              },
            ],
          }),
        },
      ],
    })

    const figures = within(await screen.findByLabelText('Budget'))
    const pairs = Object.fromEntries(
      figures
        .getAllByRole('term')
        .map((term) => [term.textContent, term.nextElementSibling?.textContent]),
    )
    expect(pairs).toEqual({
      Budget: '1,000.00 USD',
      Confirmed: '11.11 USD',
      Pending: '22.22 USD',
      'Unknown outcome': '33.33 USD',
      Estimates: '44.44 USD',
      'Expired estimates': '55.55 USD',
      'Outstanding estimates': '66.66 USD',
      'Projected total': '1,000.01 USD',
      'Budget remaining': '-0.01 USD',
      'Per traveler': 'about 333.34 USD (display only; totals are exact)',
    })
    expect(
      within(screen.getByRole('list', { name: 'Itinerary issues' })).getByText(
        /exceeds the budget/,
      ),
    ).toBeInTheDocument()
  })

  it('shows the backend line price and the last quote only when a booked price differs', async () => {
    renderTrip(TripRole.Viewer, {
      [`GET ${ITEMS}`]: [
        {
          status: 200,
          body: itineraryFixture({
            items: [
              item('a', {
                price_basis: PriceBasis.Confirmed,
                price: '150.00',
                offer: offer('a', { price: '120.00' }),
              }),
              item('b', { price_basis: PriceBasis.Confirmed, price: '420.00' }),
              item('c', { price_basis: PriceBasis.Pending, price: '99.00' }),
              item('d', { price: '77.00', offer: offer('d', { price: '76.00' }) }),
            ],
          }),
        },
      ],
    })

    const [booked, same, pending, estimate] = (await itemList()).getAllByRole('listitem')
    expect(booked).toHaveTextContent('Booked at 150.00 USD total (last quote 120.00 USD')
    expect(same).toHaveTextContent('Booked at 420.00 USD total')
    expect(same).not.toHaveTextContent('last quote')
    expect(pending).toHaveTextContent('Accepted at 99.00 USD total (last quote 420.00 USD')
    expect(estimate).toHaveTextContent('77.00 USD total')
    expect(estimate).not.toHaveTextContent(/Booked at|Accepted at|76\.00/)
  })

  it('shows no editing controls to a viewer', async () => {
    renderTrip(TripRole.Viewer)

    await itemList()
    expect(screen.queryByRole('button', { name: /Remove/ })).not.toBeInTheDocument()
  })

  it('removes an item with the current version', async () => {
    const fetchMock = renderTrip(TripRole.Organizer, {
      [`DELETE ${ITEMS}/item-a`]: [
        { status: 200, body: itineraryFixture({ trip_version: 4, items: [item('b')] }) },
      ],
    })

    await userEvent.click((await itemList()).getByRole('button', { name: 'Remove “Option a”' }))

    expect(await screen.findByText('Removed “Option a”.')).toHaveAttribute('role', 'status')
    const call = fetchMock.mock.calls.find(([, init]) => init?.method === 'DELETE')
    expect(String(call?.[0])).toBe(`${ITEMS}/item-a?expected_version=3`)
  })

  it('explains a VERSION_CONFLICT without claiming the removal was saved, then reapplies it', async () => {
    const fetchMock = renderTrip(TripRole.Editor, {
      [`GET ${ITEMS}`]: [
        { status: 200, body: saved },
        { status: 200, body: itineraryFixture({ ...saved, trip_version: 4 }) },
        { status: 200, body: itineraryFixture({ ...saved, trip_version: 5 }) },
      ],
      [`DELETE ${ITEMS}/item-a`]: [
        {
          status: 409,
          body: {
            code: ErrorCode.VersionConflict,
            message: 'The trip was changed by someone else since you loaded it.',
            details: {
              current_version: 4,
              events: [
                {
                  id: 41,
                  trip_version: 4,
                  kind: TripEventKind.ItemAdded,
                  actor: 'Ana Editor',
                  payload: { title: 'Harbor walk' },
                  created_at: '2030-06-01T12:05:00Z',
                },
              ],
              events_truncated: false,
            },
          },
        },
        { status: 200, body: itineraryFixture({ ...saved, trip_version: 5 }) },
      ],
    })

    await userEvent.click((await itemList()).getByRole('button', { name: 'Remove “Option a”' }))

    const alert = await screen.findByRole('alert')
    expect(alert).toHaveTextContent(
      'Not saved: The trip was changed by someone else since you loaded it.',
    )
    expect(
      within(alert).getByRole('list', { name: 'Changes since your version' }),
    ).toHaveTextContent('v4: Ana Editor added “Harbor walk”')
    expect(screen.queryByText(/^Removed/)).not.toBeInTheDocument()
    const reapply = await within(alert).findByRole('button', { name: 'Reapply my change' })
    await waitFor(() => expect(reapply).toBeEnabled())

    await userEvent.click(reapply)

    expect(await screen.findByText('Removed “Option a”.')).toHaveAttribute('role', 'status')
    const deletes = fetchMock.mock.calls.filter(([, init]) => init?.method === 'DELETE')
    expect(deletes.map(([input]) => String(input))).toEqual([
      `${ITEMS}/item-a?expected_version=3`,
      `${ITEMS}/item-a?expected_version=4`,
    ])
  })
})
