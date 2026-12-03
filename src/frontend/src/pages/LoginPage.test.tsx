import { screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it } from 'vitest'

import { ErrorCode, SESSION_STORAGE_KEY } from '../constants'
import { Paths } from '../routes'
import { mockFetch, renderApp, requestTo, signedIn } from '../test/render'

const user = { id: 'u1', username: 'organizer', display_name: 'Olivia Organizer' }

async function submitCredentials(password: string) {
  await userEvent.type(screen.getByLabelText('Username'), 'organizer')
  await userEvent.type(screen.getByLabelText('Password'), password)
  await userEvent.click(screen.getByRole('button', { name: 'Sign in' }))
}

describe('LoginPage', () => {
  it('stores the session and opens the trips page after signing in', async () => {
    const fetchMock = mockFetch(
      {
        status: 200,
        body: { access_token: 'new-token', expires_at: '2030-06-01T12:00:00Z', user },
      },
      { status: 200, body: [] },
      { status: 204 },
    )
    renderApp(Paths.login)

    await submitCredentials('organizer-demo')

    expect(await screen.findByText('Olivia Organizer')).toBeInTheDocument()
    expect(screen.getByTestId('location')).toHaveTextContent(Paths.trips)
    expect(JSON.parse(sessionStorage.getItem(SESSION_STORAGE_KEY) ?? '{}')).toMatchObject({
      token: 'new-token',
    })
    expect(JSON.parse(String(requestTo(fetchMock, '/api/auth/login').body))).toEqual({
      username: 'organizer',
      password: 'organizer-demo',
    })

    // Requests after sign-in must carry the token from this sign-in.
    expect(new Headers(requestTo(fetchMock, '/api/trips').headers).get('Authorization')).toBe(
      'Bearer new-token',
    )
    await userEvent.click(screen.getByRole('button', { name: 'Sign out' }))
    expect(await screen.findByRole('heading', { name: 'Sign in' })).toBeInTheDocument()
    expect(new Headers(requestTo(fetchMock, '/api/auth/logout').headers).get('Authorization')).toBe(
      'Bearer new-token',
    )
  })

  it('shows the backend message and stays on the page when sign-in fails', async () => {
    mockFetch({
      status: 401,
      body: { code: ErrorCode.InvalidCredentials, message: 'Invalid username or password.' },
    })
    renderApp(Paths.login)

    await submitCredentials('wrong')

    expect(await screen.findByRole('alert')).toHaveTextContent('Invalid username or password.')
    expect(screen.getByTestId('location')).toHaveTextContent(Paths.login)
    expect(sessionStorage.getItem(SESSION_STORAGE_KEY)).toBeNull()
  })

  it('sends visitors without a session to the sign-in page', () => {
    renderApp(Paths.trips)

    expect(screen.getByRole('heading', { name: 'Sign in' })).toBeInTheDocument()
    expect(screen.getByTestId('location')).toHaveTextContent(Paths.login)
  })

  it('signing out revokes the session and returns to the sign-in page', async () => {
    signedIn()
    const fetchMock = mockFetch({ status: 200, body: [] }, { status: 204 })
    renderApp(Paths.trips)

    await userEvent.click(screen.getByRole('button', { name: 'Sign out' }))

    expect(await screen.findByRole('heading', { name: 'Sign in' })).toBeInTheDocument()
    // The session restored from sessionStorage authenticates requests.
    expect(new Headers(requestTo(fetchMock, '/api/auth/logout').headers).get('Authorization')).toBe(
      'Bearer test-token',
    )
    expect(sessionStorage.getItem(SESSION_STORAGE_KEY)).toBeNull()
  })
})
