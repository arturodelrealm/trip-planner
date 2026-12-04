import { screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it } from 'vitest'

import { ErrorCode, TripEventKind, TripRole } from '../constants'
import { Paths } from '../routes'
import { itineraryFixture, membersFixture, tripFixture } from '../test/fixtures'
import { mockApi, renderApp, signedIn } from '../test/render'

const trip = tripFixture({ version: 1 })
const TRIP = `/api/trips/${trip.id}`
const MEMBERS = `${TRIP}/members`
const SAVED_MESSAGE = /^(Added|Removed) |is now /

function deferred<T>() {
  let resolve: (value: T) => void = () => {}
  const promise = new Promise<T>((done) => (resolve = done))
  return { promise, resolve }
}

function renderTrip(role: TripRole, routes: Parameters<typeof mockApi>[0] = {}) {
  signedIn()
  const fetchMock = mockApi({
    [`GET ${TRIP}`]: [{ status: 200, body: tripFixture({ role, version: 1 }) }],
    [`GET ${MEMBERS}`]: [{ status: 200, body: membersFixture() }],
    [`GET ${TRIP}/documents`]: [{ status: 200, body: [] }],
    [`GET ${TRIP}/items`]: [{ status: 200, body: itineraryFixture() }],
    ...routes,
  })
  renderApp(`${Paths.trip(trip.id)}?tab=members`)
  return fetchMock
}

async function memberList() {
  return within(await screen.findByRole('list', { name: 'Trip members' }))
}

function callsTo(fetchMock: ReturnType<typeof mockApi>, method: string, url: string) {
  return fetchMock.mock.calls.filter(
    ([input, init]) => (init?.method ?? 'GET') === method && String(input).split('?')[0] === url,
  )
}

describe('MembersSection', () => {
  it.each([TripRole.Viewer, TripRole.Editor])(
    'lists members with roles for a %s and shows no management controls',
    async (role) => {
      renderTrip(role)

      const list = await memberList()
      expect(list.getAllByRole('listitem').map((item) => item.textContent)).toEqual([
        'Olivia Organizer (organizer)organizer',
        'Eddie Editor (editor)editor',
        'Vera Viewer (viewer)viewer',
      ])
      expect(screen.queryByRole('form', { name: 'Add a member' })).not.toBeInTheDocument()
      expect(list.queryByRole('combobox')).not.toBeInTheDocument()
      expect(screen.queryByRole('button', { name: /Remove/ })).not.toBeInTheDocument()
    },
  )

  it('organizer row has no controls', async () => {
    renderTrip(TripRole.Organizer)

    const list = await memberList()
    const [organizerRow] = list.getAllByRole('listitem')
    expect(organizerRow).toHaveTextContent('Olivia Organizer (organizer)')
    expect(within(organizerRow).queryByRole('combobox')).not.toBeInTheDocument()
    expect(within(organizerRow).queryByRole('button')).not.toBeInTheDocument()
    expect(screen.getByRole('combobox', { name: 'Role of viewer' })).toBeInTheDocument()
  })

  it('organizer adds a member and the list updates only after the server responds', async () => {
    const response = deferred<{ status: number; body: unknown }>()
    const saved = membersFixture({
      trip_version: 2,
      members: [
        ...membersFixture().members,
        {
          user_id: 'u-out',
          username: 'outsider',
          display_name: 'Oscar Outsider',
          role: TripRole.Editor,
        },
      ],
    })
    const fetchMock = renderTrip(TripRole.Organizer, { [`POST ${MEMBERS}`]: [response.promise] })
    await memberList()

    await userEvent.type(screen.getByLabelText('Username'), ' OutSider ')
    await userEvent.selectOptions(screen.getByLabelText('Access'), TripRole.Editor)
    await userEvent.click(screen.getByRole('button', { name: 'Add member' }))

    expect(JSON.parse(callsTo(fetchMock, 'POST', MEMBERS)[0][1]?.body as string)).toEqual({
      username: ' OutSider ',
      role: TripRole.Editor,
      expected_version: 1,
    })
    expect(screen.getByRole('button', { name: 'Adding…' })).toBeDisabled()
    expect(screen.queryByText('Oscar Outsider (outsider)')).not.toBeInTheDocument()
    expect(screen.queryByText(SAVED_MESSAGE)).not.toBeInTheDocument()

    response.resolve({ status: 201, body: saved })

    expect(await screen.findByText('Oscar Outsider (outsider)')).toBeInTheDocument()
    expect(screen.getByText('Added Oscar Outsider as editor.')).toBeInTheDocument()
    expect(screen.getByLabelText('Username')).toHaveValue('')
  })

  it('organizer changes a role and removes a member, sending the current version', async () => {
    const promoted = membersFixture({
      trip_version: 2,
      members: membersFixture().members.map((member) =>
        member.username === 'viewer' ? { ...member, role: TripRole.Editor } : member,
      ),
    })
    const removed = membersFixture({
      trip_version: 3,
      members: promoted.members.filter((member) => member.username !== 'viewer'),
    })
    const fetchMock = renderTrip(TripRole.Organizer, {
      [`PATCH ${MEMBERS}/u-view`]: [{ status: 200, body: promoted }],
      [`DELETE ${MEMBERS}/u-view`]: [{ status: 200, body: removed }],
    })
    await memberList()

    await userEvent.selectOptions(screen.getByLabelText('Role of viewer'), TripRole.Editor)

    await waitFor(() => expect(screen.getByLabelText('Role of viewer')).toHaveValue('editor'))
    expect(
      JSON.parse(callsTo(fetchMock, 'PATCH', `${MEMBERS}/u-view`)[0][1]?.body as string),
    ).toEqual({ role: TripRole.Editor, expected_version: 1 })
    expect(screen.getByText('Vera Viewer is now editor.')).toBeInTheDocument()

    await userEvent.click(screen.getByRole('button', { name: 'Remove viewer' }))

    await waitFor(() => expect(screen.queryByText('Vera Viewer (viewer)')).not.toBeInTheDocument())
    const [url] = callsTo(fetchMock, 'DELETE', `${MEMBERS}/u-view`)[0]
    expect(String(url)).toBe(`${MEMBERS}/u-view?expected_version=2`)
    expect(screen.getByText('Removed Vera Viewer.')).toBeInTheDocument()
  })

  it('keeps the role shown by the server until a role change is saved', async () => {
    const response = deferred<{ status: number; body: unknown }>()
    renderTrip(TripRole.Organizer, { [`PATCH ${MEMBERS}/u-view`]: [response.promise] })
    await memberList()

    await userEvent.selectOptions(screen.getByLabelText('Role of viewer'), TripRole.Editor)

    expect(screen.getByLabelText('Role of viewer')).toHaveValue('viewer')
    expect(screen.getByLabelText('Role of viewer')).toBeDisabled()
    response.resolve({
      status: 404,
      body: { code: ErrorCode.MemberNotFound, message: 'This user is not a member of the trip.' },
    })
    expect(await screen.findByRole('alert')).toHaveTextContent(
      'This user is not a member of the trip.',
    )
    expect(screen.queryByText(SAVED_MESSAGE)).not.toBeInTheDocument()
  })

  it('shows the unknown-username field error beside the input', async () => {
    renderTrip(TripRole.Organizer, {
      [`POST ${MEMBERS}`]: [
        {
          status: 422,
          body: {
            code: ErrorCode.ValidationError,
            message: 'The request is invalid; see details.fields.',
            details: {
              fields: [{ field: 'body.username', message: 'No user has this username.' }],
            },
          },
        },
      ],
    })
    await memberList()

    await userEvent.type(screen.getByLabelText('Username'), 'nobody')
    await userEvent.click(screen.getByRole('button', { name: 'Add member' }))

    const input = screen.getByLabelText('Username')
    await waitFor(() => expect(input).toHaveAccessibleDescription('No user has this username.'))
    expect(input).toHaveAttribute('aria-invalid', 'true')
    expect(screen.queryByText(SAVED_MESSAGE)).not.toBeInTheDocument()
  })

  it('shows the server message for ALREADY_MEMBER', async () => {
    renderTrip(TripRole.Organizer, {
      [`POST ${MEMBERS}`]: [
        {
          status: 409,
          body: {
            code: ErrorCode.AlreadyMember,
            message: 'editor is already a member of this trip.',
          },
        },
      ],
    })
    await memberList()

    await userEvent.type(screen.getByLabelText('Username'), 'editor')
    await userEvent.click(screen.getByRole('button', { name: 'Add member' }))

    const alert = await screen.findByRole('alert')
    expect(alert).toHaveTextContent('The member was not added.')
    expect(alert).toHaveTextContent('editor is already a member of this trip.')
  })

  it('reloads the trip and its members after VERSION_CONFLICT', async () => {
    const fetchMock = renderTrip(TripRole.Organizer, {
      [`GET ${MEMBERS}`]: [
        { status: 200, body: membersFixture() },
        { status: 200, body: membersFixture({ trip_version: 5 }) },
      ],
      [`DELETE ${MEMBERS}/u-view`]: [
        {
          status: 409,
          body: {
            code: ErrorCode.VersionConflict,
            message: 'The trip was changed by someone else since you loaded it.',
            details: {
              current_version: 5,
              events: [
                {
                  id: 9,
                  trip_version: 5,
                  kind: TripEventKind.MemberRoleChanged,
                  actor: 'Olivia Organizer',
                  payload: { username: 'viewer', role: 'editor', previous_role: 'viewer' },
                  created_at: '2030-06-01T12:00:00Z',
                },
              ],
              events_truncated: false,
            },
          },
        },
      ],
    })
    await memberList()

    await userEvent.click(screen.getByRole('button', { name: 'Remove viewer' }))

    const alert = await screen.findByRole('alert')
    expect(alert).toHaveTextContent(
      'Not saved: The trip was changed by someone else since you loaded it.',
    )
    expect(alert).toHaveTextContent('v5: Olivia Organizer changed viewer from viewer to editor')
    expect(screen.queryByText(/^Removed/)).not.toBeInTheDocument()
    await waitFor(() => expect(callsTo(fetchMock, 'GET', MEMBERS)).toHaveLength(2))
    expect(callsTo(fetchMock, 'GET', TRIP).length).toBeGreaterThanOrEqual(2)
    expect(screen.getByText('Vera Viewer (viewer)')).toBeInTheDocument()
  })
})
