import { screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it } from 'vitest'

import { ErrorCode, SESSION_STORAGE_KEY } from '../constants'
import { Paths } from '../routes'
import { mockFetch, renderApp, requestTo } from '../test/render'

const user = { id: 'u9', username: 'newuser', display_name: 'newuser' }

async function submitAccount() {
  await userEvent.type(screen.getByLabelText('Username'), 'newuser')
  await userEvent.type(screen.getByLabelText('Password'), 'a-new-secret')
  await userEvent.click(screen.getByRole('button', { name: 'Create account' }))
}

describe('RegisterPage', () => {
  it('creates the account, signs in and opens the trips page', async () => {
    const fetchMock = mockFetch(
      {
        status: 201,
        body: { access_token: 'new-token', expires_at: '2030-06-01T12:00:00Z', user },
      },
      { status: 200, body: [] },
    )
    renderApp(Paths.register)

    await submitAccount()

    expect(await screen.findByText('newuser')).toBeInTheDocument()
    expect(screen.getByTestId('location')).toHaveTextContent(Paths.trips)
    expect(JSON.parse(sessionStorage.getItem(SESSION_STORAGE_KEY) ?? '{}')).toMatchObject({
      token: 'new-token',
    })
    expect(JSON.parse(String(requestTo(fetchMock, '/api/auth/register').body))).toEqual({
      username: 'newuser',
      password: 'a-new-secret',
    })
  })

  it('shows the backend message when the username is taken', async () => {
    mockFetch({
      status: 409,
      body: { code: ErrorCode.UsernameTaken, message: 'That username is already taken.' },
    })
    renderApp(Paths.register)

    await submitAccount()

    expect(await screen.findByRole('alert')).toHaveTextContent('That username is already taken.')
    expect(screen.getByTestId('location')).toHaveTextContent(Paths.register)
    expect(sessionStorage.getItem(SESSION_STORAGE_KEY)).toBeNull()
  })

  it('is reachable from the sign-in page', async () => {
    renderApp(Paths.login)

    await userEvent.click(screen.getByRole('link', { name: 'Create one' }))

    expect(screen.getByRole('heading', { name: 'Create account' })).toBeInTheDocument()
  })
})
