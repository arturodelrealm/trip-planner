import { screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it } from 'vitest'

import { DocumentStatus, ErrorCode, TripRole } from '../constants'
import { Paths } from '../routes'
import type { TripDocument } from '../services/documents'
import { itineraryFixture, membersFixture, tripFixture } from '../test/fixtures'
import { mockApi, renderApp, requestTo, signedIn } from '../test/render'

const trip = tripFixture()
const TRIP = `/api/trips/${trip.id}`
const DOCUMENTS = `${TRIP}/documents`

function tripDocument(id: string, overrides: Partial<TripDocument> = {}): TripDocument {
  return {
    id,
    trip_id: trip.id,
    trip_version: 2,
    snapshot_at: '2030-06-01T12:00:00Z',
    status: DocumentStatus.Ready,
    outdated: false,
    format: 'html',
    media_type: 'text/html; charset=utf-8',
    size_bytes: 1200,
    sha256: 'abc',
    failure_code: null,
    failure_message: null,
    created_at: '2030-06-01T12:00:00Z',
    updated_at: '2030-06-01T12:00:05Z',
    ...overrides,
  }
}

function renderTrip(role: TripRole, routes: Parameters<typeof mockApi>[0] = {}) {
  signedIn()
  const fetchMock = mockApi({
    [`GET ${TRIP}`]: [{ status: 200, body: tripFixture({ role }) }],
    [`GET ${TRIP}/members`]: [{ status: 200, body: membersFixture() }],
    [`GET ${TRIP}/items`]: [{ status: 200, body: itineraryFixture() }],
    [`GET ${DOCUMENTS}`]: [{ status: 200, body: [] }],
    ...routes,
  })
  renderApp(`${Paths.trip(trip.id)}?tab=documents`)
  return fetchMock
}

async function documentList() {
  return within(await screen.findByRole('list', { name: 'Documents' }))
}

describe('DocumentsPanel', () => {
  it('shows each document with its trip version, snapshot time and status', async () => {
    renderTrip(TripRole.Viewer, {
      [`GET ${DOCUMENTS}`]: [
        {
          status: 200,
          body: [
            tripDocument('d3', { status: DocumentStatus.Generating, format: null }),
            tripDocument('d2', { status: DocumentStatus.Queued, format: null }),
            tripDocument('d1', { trip_version: 1, outdated: true }),
          ],
        },
      ],
    })

    const items = (await documentList()).getAllByRole('listitem')
    expect(items[0]).toHaveTextContent('Generating…')
    expect(items[1]).toHaveTextContent('Waiting to be generated')
    expect(items[2]).toHaveTextContent(
      'Trip version 1, as of 2030-06-01 12:00 UTC — Ready (the trip has changed since)',
    )
    expect(within(items[0]).queryByRole('button')).not.toBeInTheDocument()
    expect(within(items[2]).getByRole('button', { name: 'Download' })).toBeInTheDocument()
  })

  it('hides generation and retry from viewers', async () => {
    renderTrip(TripRole.Viewer, {
      [`GET ${DOCUMENTS}`]: [
        {
          status: 200,
          body: [tripDocument('d1', { status: DocumentStatus.Failed, failure_message: 'Boom.' })],
        },
      ],
    })

    expect(await documentList()).toBeDefined()
    expect(screen.queryByRole('button', { name: 'Generate document' })).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Retry' })).not.toBeInTheDocument()
  })

  it('requests a document and keeps refreshing until it is ready', async () => {
    const fetchMock = renderTrip(TripRole.Editor, {
      [`POST ${DOCUMENTS}`]: [
        { status: 202, body: tripDocument('d1', { status: DocumentStatus.Queued }) },
      ],
      [`GET ${DOCUMENTS}`]: [
        { status: 200, body: [] },
        { status: 200, body: [tripDocument('d1', { status: DocumentStatus.Queued })] },
        { status: 200, body: [tripDocument('d1', { status: DocumentStatus.Generating })] },
        { status: 200, body: [tripDocument('d1')] },
      ],
    })

    await userEvent.click(await screen.findByRole('button', { name: 'Generate document' }))

    expect(
      fetchMock.mock.calls.some(([url, init]) => url === DOCUMENTS && init?.method === 'POST'),
    ).toBe(true)
    expect(await (await documentList()).findByText('Waiting to be generated')).toBeInTheDocument()
    // Polling, not a single refetch, brings it to ready.
    expect(await screen.findByRole('button', { name: 'Download' }, { timeout: 6000 })).toBeVisible()
  }, 10000)

  it('retries a failed document and shows why it failed', async () => {
    const fetchMock = renderTrip(TripRole.Editor, {
      [`GET ${DOCUMENTS}`]: [
        {
          status: 200,
          body: [
            tripDocument('d1', {
              status: DocumentStatus.Failed,
              failure_message: 'The stored file is missing or does not match its record.',
            }),
          ],
        },
        { status: 200, body: [tripDocument('d1', { status: DocumentStatus.Queued })] },
      ],
      [`POST ${DOCUMENTS}/d1/retry`]: [
        { status: 202, body: tripDocument('d1', { status: DocumentStatus.Queued }) },
      ],
    })

    const list = await documentList()
    expect(list.getByText(/does not match its record/)).toBeInTheDocument()
    await userEvent.click(list.getByRole('button', { name: 'Retry' }))

    expect(requestTo(fetchMock, `${DOCUMENTS}/d1/retry`).method).toBe('POST')
    expect(await list.findByText('Waiting to be generated')).toBeInTheDocument()
  })

  it('reports a refused download and reloads the list', async () => {
    renderTrip(TripRole.Viewer, {
      [`GET ${DOCUMENTS}`]: [
        { status: 200, body: [tripDocument('d1')] },
        {
          status: 200,
          body: [tripDocument('d1', { status: DocumentStatus.Failed, failure_message: 'Gone.' })],
        },
      ],
      [`GET ${DOCUMENTS}/d1/file`]: [
        {
          status: 409,
          body: {
            code: ErrorCode.DocumentNotReady,
            message: 'The stored file is missing or does not match its record; generate it again.',
          },
        },
      ],
    })

    await userEvent.click((await documentList()).getByRole('button', { name: 'Download' }))

    expect(await screen.findByRole('alert')).toHaveTextContent('generate it again')
    await waitFor(() => expect(screen.getByText('Failed')).toBeInTheDocument())
  })
})
