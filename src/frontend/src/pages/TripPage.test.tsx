import { screen } from '@testing-library/react'
import { describe, expect, it } from 'vitest'

import { ErrorCode, TripRole } from '../constants'
import { Paths } from '../routes'
import { tripFixture } from '../test/fixtures'
import { mockFetch, renderApp, signedIn } from '../test/render'

describe('TripPage', () => {
  it('shows every saved field as the backend returned it', async () => {
    signedIn()
    const trip = tripFixture({
      budget_amount: '1234567890.12',
      travelers: 7,
      role: TripRole.Editor,
      version: 4,
    })
    // An empty member list keeps the list items on the page to the destinations.
    const fetchMock = mockFetch(
      { status: 200, body: trip },
      { status: 200, body: { trip_version: 4, members: [] } },
    )
    renderApp(Paths.trip(trip.id))

    expect(await screen.findByRole('heading', { name: trip.name })).toBeInTheDocument()
    expect(fetchMock.mock.calls[0][0]).toBe(`/api/trips/${trip.id}`)
    expect(screen.getAllByRole('listitem').map((item) => item.textContent)).toEqual([
      'Lisbon',
      'Porto',
    ])
    expect(screen.getByText('2030-06-10 → 2030-06-13')).toBeInTheDocument()
    expect(screen.getByText('7')).toBeInTheDocument()
    expect(screen.getByText('1,234,567,890.12 USD')).toBeInTheDocument()
    expect(screen.getByText(TripRole.Editor)).toBeInTheDocument()
    expect(screen.getByText('4')).toBeInTheDocument()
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
