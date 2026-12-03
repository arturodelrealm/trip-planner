import { screen } from '@testing-library/react'
import { describe, expect, it } from 'vitest'

import { ErrorCode, SESSION_STORAGE_KEY, TripRole } from '../constants'
import { Paths } from '../routes'
import { tripFixture } from '../test/fixtures'
import { mockFetch, renderApp, signedIn } from '../test/render'

describe('TripsPage', () => {
  it('lists the trips with the signed-in user role', async () => {
    signedIn()
    mockFetch({
      status: 200,
      body: [
        tripFixture(),
        tripFixture({
          id: 'b2',
          name: 'Madrid weekend',
          destinations: ['Madrid'],
          role: TripRole.Viewer,
        }),
      ],
    })
    renderApp(Paths.trips)

    const link = await screen.findByRole('link', { name: 'Lisbon team offsite' })
    expect(link).toHaveAttribute('href', Paths.trip(tripFixture().id))
    expect(screen.getByRole('link', { name: 'Madrid weekend' })).toBeInTheDocument()
    expect(screen.getByText('Lisbon, Porto')).toBeInTheDocument()
    expect(screen.getByText(TripRole.Viewer)).toBeInTheDocument()
    expect(screen.getByText(TripRole.Organizer)).toBeInTheDocument()
  })

  it('shows an empty state when the user has no trips', async () => {
    signedIn()
    mockFetch({ status: 200, body: [] })
    renderApp(Paths.trips)

    expect(await screen.findByText(/You have no trips yet/)).toBeInTheDocument()
  })

  it('returns to sign-in and forgets the session when the session has expired', async () => {
    signedIn()
    mockFetch({
      status: 401,
      body: { code: ErrorCode.NotAuthenticated, message: 'Sign in again.' },
    })
    renderApp(Paths.trips)

    expect(await screen.findByRole('heading', { name: 'Sign in' })).toBeInTheDocument()
    expect(screen.getByTestId('location')).toHaveTextContent(Paths.login)
    expect(sessionStorage.getItem(SESSION_STORAGE_KEY)).toBeNull()
  })
})
