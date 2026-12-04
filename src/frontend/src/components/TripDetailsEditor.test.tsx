import { screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it } from 'vitest'

import { ErrorCode, TripEventKind, TripRole } from '../constants'
import { Paths } from '../routes'
import { itineraryFixture, tripFixture } from '../test/fixtures'
import type { Trip } from '../services/trips'
import { mockApi, renderApp, signedIn } from '../test/render'

const trip = tripFixture({ version: 3 })
const TRIP = `/api/trips/${trip.id}`

function renderTrip(
  role: TripRole,
  tripResponses: Trip[],
  put: { status: number; body: unknown }[] = [],
) {
  signedIn()
  const fetchMock = mockApi({
    [`GET ${TRIP}`]: tripResponses.map((body) => ({ status: 200, body: { ...body, role } })),
    [`GET ${TRIP}/members`]: [{ status: 200, body: { trip_version: 3, members: [] } }],
    [`GET ${TRIP}/items`]: [{ status: 200, body: itineraryFixture({ trip_version: 3 }) }],
    [`PUT ${TRIP}`]: put,
  })
  renderApp(`${Paths.trip(trip.id)}?tab=details`)
  return fetchMock
}

function putBodies(fetchMock: ReturnType<typeof mockApi>): Record<string, unknown>[] {
  return fetchMock.mock.calls
    .filter(([, init]) => init?.method === 'PUT')
    .map(([, init]) => JSON.parse(String(init?.body)) as Record<string, unknown>)
}

async function rename(name: string) {
  await userEvent.click(await screen.findByRole('button', { name: 'Edit trip details' }))
  const form = screen.getByRole('form', { name: 'Edit trip details' })
  const field = within(form).getByLabelText('Trip name')
  await userEvent.clear(field)
  await userEvent.type(field, name)
  await userEvent.click(within(form).getByRole('button', { name: 'Save details' }))
}

describe('TripDetailsEditor', () => {
  it('is offered to the organizer only', async () => {
    renderTrip(TripRole.Editor, [trip])

    expect(await screen.findByRole('heading', { name: trip.name })).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Edit trip details' })).not.toBeInTheDocument()
  })

  it('says the details were saved only after the server stores them', async () => {
    const stored = { ...trip, name: 'Porto weekend', version: 4 }
    const fetchMock = renderTrip(
      TripRole.Organizer,
      [trip, stored],
      [{ status: 200, body: stored }],
    )

    await rename('Porto weekend')

    expect(await screen.findByText('Trip details saved (version 4).')).toHaveAttribute(
      'role',
      'status',
    )
    expect(putBodies(fetchMock)).toEqual([
      {
        name: 'Porto weekend',
        destinations: ['Lisbon', 'Porto'],
        starts_on: '2030-06-10',
        ends_on: '2030-06-13',
        travelers: 3,
        budget_amount: '3000.00',
        expected_version: 3,
      },
    ])
  })

  it('explains a conflict, keeps the typed values, and reapplies them on the reloaded version', async () => {
    const reloaded = { ...trip, budget_amount: '2000.00', version: 4 }
    const stored = { ...reloaded, name: 'Porto weekend', version: 5 }
    const fetchMock = renderTrip(
      TripRole.Organizer,
      [trip, reloaded, stored],
      [
        {
          status: 409,
          body: {
            code: ErrorCode.VersionConflict,
            message: 'The trip was changed by someone else since you loaded it.',
            details: {
              current_version: 4,
              events: [
                {
                  id: 7,
                  trip_version: 4,
                  kind: TripEventKind.TripUpdated,
                  actor: 'Ana Organizer',
                  payload: { changes: { budget_amount: { from: '3000.00', to: '2000.00' } } },
                  created_at: '2030-06-01T12:05:00Z',
                },
              ],
              events_truncated: false,
            },
          },
        },
        { status: 200, body: stored },
      ],
    )

    await rename('Porto weekend')

    const alert = await screen.findByRole('alert')
    expect(alert).toHaveTextContent(
      'Not saved: The trip was changed by someone else since you loaded it.',
    )
    expect(alert).toHaveTextContent(
      'v4: Ana Organizer changed the budget from 3,000.00 USD to 2,000.00 USD',
    )
    expect(screen.queryByText(/Trip details saved/)).not.toBeInTheDocument()
    expect(screen.getByLabelText('Trip name')).toHaveValue('Porto weekend')
    // The page behind the form shows the reloaded trip.
    expect(await screen.findByText('2,000.00 USD')).toBeInTheDocument()

    const reapply = within(alert).getByRole('button', { name: 'Reapply my change' })
    await waitFor(() => expect(reapply).toBeEnabled())
    await userEvent.click(reapply)

    expect(await screen.findByText('Trip details saved (version 5).')).toHaveAttribute(
      'role',
      'status',
    )
    expect(putBodies(fetchMock).map((body) => body.expected_version)).toEqual([3, 4])
  })
})
