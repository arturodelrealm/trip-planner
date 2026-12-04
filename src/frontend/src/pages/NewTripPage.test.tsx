import { screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it } from 'vitest'

import { ErrorCode } from '../constants'
import { Paths } from '../routes'
import { itineraryFixture, membersFixture, tripFixture } from '../test/fixtures'
import { mockApi, mockFetch, renderApp, signedIn } from '../test/render'

async function fillForm() {
  await userEvent.type(screen.getByLabelText('Trip name'), 'Lisbon team offsite')
  await userEvent.type(screen.getByLabelText('Destination 1'), 'Lisbon')
  await userEvent.click(screen.getByRole('button', { name: 'Add destination' }))
  await userEvent.type(screen.getByLabelText('Destination 2'), 'Porto')
  await userEvent.type(screen.getByLabelText('Start date'), '2030-06-10')
  await userEvent.type(screen.getByLabelText('End date'), '2030-06-13')
  await userEvent.type(screen.getByLabelText('Travelers'), '3')
  await userEvent.type(screen.getByLabelText('Budget (USD)'), '3000')
}

describe('NewTripPage', () => {
  it('shows each validation message next to its field and stays on the form', async () => {
    signedIn()
    mockFetch({
      status: 422,
      body: {
        code: ErrorCode.ValidationError,
        message: 'The request is invalid; see details.fields.',
        details: {
          fields: [
            { field: 'body.ends_on', message: 'The end date must be on or after the start date.' },
            { field: 'body.destinations.1', message: 'String should have at least 1 character' },
          ],
        },
      },
    })
    renderApp(Paths.newTrip)

    await fillForm()
    await userEvent.click(screen.getByRole('button', { name: 'Create trip' }))

    expect(
      await screen.findByText('The end date must be on or after the start date.'),
    ).toBeInTheDocument()
    expect(screen.getByLabelText('End date')).toHaveAccessibleDescription(
      'The end date must be on or after the start date.',
    )
    expect(screen.getByLabelText('End date')).toHaveAttribute('aria-invalid', 'true')
    expect(screen.getByRole('group', { name: 'Destinations' })).toHaveAccessibleDescription(
      'String should have at least 1 character',
    )
    expect(screen.getByLabelText('Trip name')).not.toHaveAttribute('aria-invalid', 'true')
    expect(screen.queryByRole('alert')).toBeNull()
    expect(screen.getByTestId('location')).toHaveTextContent(Paths.newTrip)
  })

  it('sends the values as entered, with the budget as a string', async () => {
    signedIn()
    const created = tripFixture()
    const fetchMock = mockApi({
      'POST /api/trips': [{ status: 201, body: created }],
      [`GET /api/trips/${created.id}`]: [{ status: 200, body: created }],
      [`GET /api/trips/${created.id}/members`]: [{ status: 200, body: membersFixture() }],
      [`GET /api/trips/${created.id}/items`]: [{ status: 200, body: itineraryFixture() }],
      [`GET /api/trips/${created.id}/documents`]: [{ status: 200, body: [] }],
    })
    renderApp(Paths.newTrip)

    await fillForm()
    await userEvent.click(screen.getByRole('button', { name: 'Create trip' }))

    expect(await screen.findByRole('heading', { name: created.name })).toBeInTheDocument()
    expect(JSON.parse(String(fetchMock.mock.calls[0][1]?.body))).toEqual({
      name: 'Lisbon team offsite',
      destinations: ['Lisbon', 'Porto'],
      starts_on: '2030-06-10',
      ends_on: '2030-06-13',
      travelers: 3,
      budget_amount: '3000',
    })
  })

  it('opens the saved trip after the backend confirms it', async () => {
    signedIn()
    const created = tripFixture({ budget_amount: '3000.00' })
    mockApi({
      'POST /api/trips': [{ status: 201, body: created }],
      [`GET /api/trips/${created.id}`]: [{ status: 200, body: created }],
      [`GET /api/trips/${created.id}/members`]: [{ status: 200, body: membersFixture() }],
      [`GET /api/trips/${created.id}/items`]: [{ status: 200, body: itineraryFixture() }],
      [`GET /api/trips/${created.id}/documents`]: [{ status: 200, body: [] }],
    })
    renderApp(Paths.newTrip)

    await fillForm()
    await userEvent.click(screen.getByRole('button', { name: 'Create trip' }))

    expect(await screen.findByRole('heading', { name: created.name })).toBeInTheDocument()
    expect(screen.getByTestId('location')).toHaveTextContent(Paths.trip(created.id))
    expect(screen.getByText('3,000.00 USD')).toBeInTheDocument()
  })

  it('cannot submit twice while the request is in flight', async () => {
    signedIn()
    let resolve: (response: Response) => void = () => {}
    const fetchMock = mockFetch()
    fetchMock.mockReturnValueOnce(new Promise((done) => (resolve = done)))
    renderApp(Paths.newTrip)

    await fillForm()
    await userEvent.click(screen.getByRole('button', { name: 'Create trip' }))

    expect(screen.getByRole('button', { name: 'Saving…' })).toBeDisabled()
    expect(fetchMock).toHaveBeenCalledOnce()
    resolve(new Response(JSON.stringify(tripFixture()), { status: 201 }))
  })

  it('reports an error that is not about a field without claiming the trip was saved', async () => {
    signedIn()
    mockFetch({
      status: 500,
      body: { code: ErrorCode.InternalError, message: 'Unexpected error.' },
    })
    renderApp(Paths.newTrip)

    await fillForm()
    await userEvent.click(screen.getByRole('button', { name: 'Create trip' }))

    const alert = await screen.findByRole('alert')
    expect(alert).toHaveTextContent('The trip was not saved.')
    expect(alert).toHaveTextContent('Unexpected error.')
    expect(screen.getByTestId('location')).toHaveTextContent(Paths.newTrip)
  })
})
