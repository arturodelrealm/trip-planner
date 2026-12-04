import { screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it } from 'vitest'

import {
  Currency,
  ErrorCode,
  PriceBasis,
  SearchCategory,
  SearchStatus,
  SupplierWarningCode,
  TripRole,
} from '../constants'
import { Paths } from '../routes'
import type { Offer, ResultGroup, SearchResult } from '../services/search'
import { itineraryFixture, membersFixture, tripFixture } from '../test/fixtures'
import { mockApi, renderApp, signedIn } from '../test/render'

const trip = tripFixture()
const TRIP = `/api/trips/${trip.id}`
const SEARCH = `${TRIP}/search`

function offer(overrides: Partial<Offer> = {}): Offer {
  return {
    id: 'offer-1',
    provider_id: 'altiplano-lodges',
    category: SearchCategory.Accommodation,
    title: 'Adobe Lodge San Pedro',
    description: 'Room for three.',
    destination: 'Lisbon',
    origin: null,
    starts_at: '2030-06-10T15:00:00-03:00',
    ends_at: '2030-06-13T11:00:00-03:00',
    travelers: 3,
    price: '1234.50',
    currency: Currency.Usd,
    revision: 'rev-1',
    available: true,
    valid_until: '2999-01-01T12:15:00Z',
    restrictions: ['Non-refundable simulated booking'],
    ...overrides,
  }
}

function group(overrides: Partial<ResultGroup> = {}): ResultGroup {
  return {
    destination: 'Lisbon',
    status: SearchStatus.Complete,
    searched_at: '2030-06-01T12:00:00Z',
    cached: false,
    offers: [offer()],
    warnings: [],
    retry_after: null,
    error_message: null,
    provider_request_id: null,
    ...overrides,
  }
}

function result(results: ResultGroup[]): SearchResult {
  return {
    trip_id: trip.id,
    category: SearchCategory.Accommodation,
    origin: null,
    starts_on: trip.starts_on,
    ends_on: trip.ends_on,
    travelers: trip.travelers,
    results,
  }
}

function renderSearch(
  role: TripRole,
  response: { status: number; body: unknown },
  routes: Parameters<typeof mockApi>[0] = {},
) {
  signedIn()
  const fetchMock = mockApi({
    [`GET ${TRIP}`]: [{ status: 200, body: tripFixture({ role }) }],
    [`GET ${TRIP}/members`]: [{ status: 200, body: membersFixture() }],
    [`GET ${TRIP}/documents`]: [{ status: 200, body: [] }],
    [`GET ${TRIP}/items`]: [{ status: 200, body: itineraryFixture() }],
    [`POST ${SEARCH}`]: [response],
    ...routes,
  })
  renderApp(`${Paths.trip(trip.id)}?tab=search`)
  return fetchMock
}

async function submitSearch() {
  await userEvent.click(await screen.findByRole('button', { name: 'Search' }))
}

function sentBody(fetchMock: ReturnType<typeof mockApi>): unknown {
  const call = fetchMock.mock.calls.find(([input]) => String(input) === SEARCH)
  return JSON.parse(String(call?.[1]?.body))
}

describe('SearchPanel', () => {
  it('lets a viewer search with the trip values and labels offers as estimates with freshness', async () => {
    const fetchMock = renderSearch(TripRole.Viewer, { status: 200, body: result([group()]) })

    await submitSearch()

    const results = within(await screen.findByRole('region', { name: 'Results for Lisbon' }))
    expect(results.getByText('Complete search: 1 option(s) found.')).toBeInTheDocument()
    expect(results.getByText('Searched at 2030-06-01 12:00 UTC')).toBeInTheDocument()
    expect(results.getByText('Estimate')).toBeInTheDocument()
    expect(results.getByText(/1,234\.50 USD total/)).toBeInTheDocument()
    expect(results.getByText(/Available/)).toBeInTheDocument()
    expect(results.getByText('Price valid until 2999-01-01 12:15 UTC')).toBeInTheDocument()
    expect(
      results.getByText(/2030-06-10 15:00 UTC-03:00 – 2030-06-13 11:00 UTC-03:00/),
    ).toBeInTheDocument()
    expect(results.getByText('Non-refundable simulated booking')).toBeInTheDocument()
    expect(screen.getByText(/not bookings and are not guaranteed/)).toBeInTheDocument()
    const searchSection = within(screen.getByRole('region', { name: 'Search options' }))
    expect(searchSection.queryByText(/confirmed/i)).not.toBeInTheDocument()
    expect(sentBody(fetchMock)).toEqual({
      category: SearchCategory.Accommodation,
      starts_on: trip.starts_on,
      ends_on: trip.ends_on,
      travelers: trip.travelers,
    })
  })

  it('shows each result state distinctly', async () => {
    renderSearch(TripRole.Editor, {
      status: 200,
      body: result([
        group({ destination: 'Lisbon' }),
        group({
          destination: 'Porto',
          status: SearchStatus.Partial,
          warnings: [
            {
              provider_id: 'ruta-sur-buses',
              code: SupplierWarningCode.ProviderTimeout,
              message: 'The supplier did not respond in time.',
            },
          ],
        }),
        group({ destination: 'Faro', status: SearchStatus.Empty, offers: [] }),
        group({
          destination: 'Sintra',
          status: SearchStatus.Failed,
          offers: [],
          searched_at: null,
          error_message: 'Too many requests; retry later.',
          retry_after: 5,
        }),
      ]),
    })

    await submitSearch()

    const region = async (name: string) =>
      within(await screen.findByRole('region', { name: `Results for ${name}` }))
    expect((await region('Lisbon')).getByText(/^Complete search/)).toBeInTheDocument()
    const porto = await region('Porto')
    expect(porto.getByText(/^Partial results/)).toBeInTheDocument()
    expect(
      porto.getByText('ruta-sur-buses: The supplier did not respond in time.'),
    ).toBeInTheDocument()
    expect(porto.getByText('Estimate')).toBeInTheDocument()
    const faro = await region('Faro')
    expect(faro.getByText('No options found for these dates and travelers.')).toBeInTheDocument()
    expect(faro.queryByRole('list')).not.toBeInTheDocument()
    const sintra = await region('Sintra')
    expect(sintra.getByRole('alert')).toHaveTextContent(
      'Search failed: Too many requests; retry later. Try again in 5 seconds.',
    )
    expect(sintra.queryByText(/Searched at/)).not.toBeInTheDocument()
  })

  it('marks expired, unavailable, and cached results', async () => {
    renderSearch(TripRole.Organizer, {
      status: 200,
      body: result([
        group({
          cached: true,
          offers: [offer({ available: false, valid_until: '2020-01-01T00:00:00Z' })],
        }),
      ]),
    })

    await submitSearch()

    const results = within(await screen.findByRole('region', { name: 'Results for Lisbon' }))
    expect(results.getByText('Expired estimate')).toBeInTheDocument()
    expect(results.getByText('Price was valid until 2020-01-01 00:00 UTC')).toBeInTheDocument()
    expect(results.getByText(/Unavailable/)).toBeInTheDocument()
    expect(results.getByText(/cached result/)).toBeInTheDocument()
  })

  it('asks for an origin for transport and sends it', async () => {
    const fetchMock = renderSearch(TripRole.Viewer, { status: 200, body: result([group()]) })

    expect(screen.queryByRole('textbox', { name: 'Origin' })).not.toBeInTheDocument()
    await userEvent.selectOptions(await screen.findByRole('combobox', { name: 'Category' }), [
      SearchCategory.Transport,
    ])
    await userEvent.selectOptions(screen.getByRole('combobox', { name: 'Destination' }), ['Porto'])
    const originField = screen.getByRole('textbox', { name: 'Origin' })
    expect(originField).toBeRequired()
    await userEvent.type(originField, 'Santiago')
    await submitSearch()

    await screen.findByRole('region', { name: 'Results for Lisbon' })
    expect(sentBody(fetchMock)).toMatchObject({
      category: SearchCategory.Transport,
      destination: 'Porto',
      origin: 'Santiago',
    })
  })

  it('shows field errors from the backend', async () => {
    renderSearch(TripRole.Viewer, {
      status: 422,
      body: {
        code: ErrorCode.ValidationError,
        message: 'The request is invalid; see details.fields.',
        details: {
          fields: [
            { field: 'body.ends_on', message: 'The end date must be on or after the start date.' },
          ],
        },
      },
    })

    await submitSearch()

    expect(
      await screen.findByText('The end date must be on or after the start date.'),
    ).toBeInTheDocument()
    expect(screen.queryByRole('region', { name: /Results for/ })).not.toBeInTheDocument()
  })

  it('lets an editor add an available offer and says when the price was updated', async () => {
    const added = itineraryFixture({
      trip_version: 2,
      items: [
        {
          id: 'item-1',
          offer: offer({ price: '1300.00', revision: 'rev-2' }),
          price_basis: PriceBasis.Estimate,
          price: '1300.00',
          quoted_at: '2030-06-01T12:01:00Z',
          bookings: [],
        },
      ],
    })
    const fetchMock = renderSearch(
      TripRole.Editor,
      {
        status: 200,
        body: result([
          group({
            offers: [offer(), offer({ id: 'offer-2', available: false, title: 'Sold out' })],
          }),
        ]),
      },
      { [`POST ${TRIP}/items`]: [{ status: 201, body: added }] },
    )

    await submitSearch()
    const results = within(await screen.findByRole('region', { name: 'Results for Lisbon' }))
    expect(results.queryByRole('button', { name: 'Add “Sold out” to the itinerary' })).toBeNull()
    await userEvent.click(
      results.getByRole('button', { name: 'Add “Adobe Lodge San Pedro” to the itinerary' }),
    )

    expect(await results.findByRole('status')).toHaveTextContent(
      'Added to the itinerary. The price was updated from 1,234.50 USD to 1,300.00 USD.',
    )
    const post = fetchMock.mock.calls.find(
      ([input, init]) => String(input) === `${TRIP}/items` && init?.method === 'POST',
    )
    expect(JSON.parse(String(post?.[1]?.body))).toEqual({
      offer_id: 'offer-1',
      expected_version: 1,
    })
    expect(await results.findByText('In the itinerary')).toBeInTheDocument()
  })

  it('explains why an offer was not added', async () => {
    renderSearch(
      TripRole.Organizer,
      { status: 200, body: result([group()]) },
      {
        [`POST ${TRIP}/items`]: [
          {
            status: 409,
            body: {
              code: ErrorCode.OfferUnavailable,
              message: 'This option is no longer available, so it was not added.',
            },
          },
        ],
      },
    )

    await submitSearch()
    const results = within(await screen.findByRole('region', { name: 'Results for Lisbon' }))
    await userEvent.click(results.getByRole('button', { name: /Add “Adobe Lodge San Pedro”/ }))

    expect(await results.findByRole('alert')).toHaveTextContent(
      'Not added: This option is no longer available, so it was not added.',
    )
  })

  it('offers no add button to a viewer', async () => {
    renderSearch(TripRole.Viewer, { status: 200, body: result([group()]) })

    await submitSearch()

    const results = within(await screen.findByRole('region', { name: 'Results for Lisbon' }))
    expect(results.queryByRole('button', { name: /to the itinerary/ })).not.toBeInTheDocument()
  })
})
