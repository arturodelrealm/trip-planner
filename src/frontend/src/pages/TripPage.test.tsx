import { screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it } from 'vitest'

import { ErrorCode, TripRole } from '../constants'
import { Paths } from '../routes'
import { itineraryFixture, tripFixture } from '../test/fixtures'
import { mockApi, mockFetch, renderApp, signedIn } from '../test/render'

describe('TripPage', () => {
  it('shows every saved field as the backend returned it', async () => {
    signedIn()
    const trip = tripFixture({
      budget_amount: '1234567890.12',
      travelers: 7,
      role: TripRole.Editor,
      version: 4,
    })
    const fetchMock = mockApi({
      [`GET /api/trips/${trip.id}`]: [{ status: 200, body: trip }],
      [`GET /api/trips/${trip.id}/members`]: [
        { status: 200, body: { trip_version: 4, members: [] } },
      ],
      [`GET /api/trips/${trip.id}/documents`]: [{ status: 200, body: [] }],
      [`GET /api/trips/${trip.id}/items`]: [
        { status: 200, body: itineraryFixture({ trip_version: 4 }) },
      ],
    })
    renderApp(Paths.trip(trip.id))

    expect(await screen.findByRole('heading', { name: trip.name })).toBeInTheDocument()
    expect(fetchMock.mock.calls[0][0]).toBe(`/api/trips/${trip.id}`)
    const destinations = within(screen.getByRole('list', { name: 'Destinations' }))
    expect(destinations.getAllByRole('listitem').map((item) => item.textContent)).toEqual([
      'Lisbon',
      'Porto',
    ])
    expect(screen.getByText('2030-06-10 → 2030-06-13')).toBeInTheDocument()
    expect(screen.getByText('7')).toBeInTheDocument()
    expect(screen.getByText('1,234,567,890.12 USD')).toBeInTheDocument()
    expect(screen.getByText(TripRole.Editor)).toBeInTheDocument()
    expect(screen.getByText('4')).toBeInTheDocument()
  })

  it('opens the itinerary first and switches sections through tabs kept in the URL', async () => {
    signedIn()
    const trip = tripFixture({ role: TripRole.Viewer })
    mockApi({
      [`GET /api/trips/${trip.id}`]: [{ status: 200, body: trip }],
      [`GET /api/trips/${trip.id}/members`]: [
        { status: 200, body: { trip_version: 1, members: [] } },
      ],
      [`GET /api/trips/${trip.id}/documents`]: [{ status: 200, body: [] }],
      [`GET /api/trips/${trip.id}/items`]: [{ status: 200, body: itineraryFixture() }],
    })
    renderApp(`${Paths.trip(trip.id)}?tab=details`)

    // A viewer has no details tab, so the requested one falls back to the itinerary.
    const tabs = within(await screen.findByRole('tablist', { name: 'Trip sections' }))
    expect(tabs.getAllByRole('tab').map((tab) => tab.textContent)).toEqual([
      'Itinerary & budget',
      'Search options',
      'Members',
      'Documents',
    ])
    expect(tabs.getByRole('tab', { name: 'Itinerary & budget' })).toHaveAttribute(
      'aria-selected',
      'true',
    )
    expect(await screen.findByRole('heading', { name: 'Itinerary' })).toBeInTheDocument()

    await userEvent.click(tabs.getByRole('tab', { name: 'Documents' }))
    expect(screen.getByRole('heading', { name: 'Trip documents' })).toBeInTheDocument()
    expect(screen.queryByRole('heading', { name: 'Itinerary' })).not.toBeInTheDocument()

    await userEvent.keyboard('{ArrowRight}')
    expect(tabs.getByRole('tab', { name: 'Itinerary & budget' })).toHaveFocus()
    expect(screen.getByRole('heading', { name: 'Itinerary' })).toBeInTheDocument()
  })

  it('shows "Trip not found" for a trip the user cannot see', async () => {
    signedIn()
    // A different backend message proves the page maps 404 itself, and that a 4xx is not
    // retried: only one response is queued.
    const fetchMock = mockFetch({
      status: 404,
      body: { code: ErrorCode.NotFound, message: 'No such resource.' },
    })
    renderApp(Paths.trip('unknown'))

    expect(await screen.findByRole('alert')).toHaveTextContent(/^Trip not found\.$/)
    expect(fetchMock).toHaveBeenCalledOnce()
  })
})
