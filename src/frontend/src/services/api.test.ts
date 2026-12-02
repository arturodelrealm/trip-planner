import { describe, expect, it, vi } from 'vitest'

import { ErrorCode } from '../constants'
import { mockFetch } from '../test/render'
import { ApiError, apiFetch, setAuthToken, setUnauthorizedHandler } from './api'

describe('apiFetch', () => {
  it('sends the bearer token and JSON body to the proxied API', async () => {
    const fetchMock = mockFetch({ status: 200, body: { ok: true } })
    setAuthToken('secret-token')

    await expect(apiFetch('/trips', { method: 'POST', body: '{}' })).resolves.toEqual({ ok: true })

    const [url, init] = fetchMock.mock.calls[0]
    const headers = new Headers(init?.headers)
    expect(url).toBe('/api/trips')
    expect(headers.get('Authorization')).toBe('Bearer secret-token')
    expect(headers.get('Content-Type')).toBe('application/json')
  })

  it('omits the Authorization header without a session', async () => {
    const fetchMock = mockFetch({ status: 200, body: [] })

    await apiFetch('/trips')

    expect(new Headers(fetchMock.mock.calls[0][1]?.headers).has('Authorization')).toBe(false)
  })

  it('turns an error body into an ApiError with messages keyed by form field', async () => {
    mockFetch({
      status: 422,
      body: {
        code: ErrorCode.ValidationError,
        message: 'The request is invalid; see details.fields.',
        details: {
          fields: [
            { field: 'body.ends_on', message: 'The end date must be on or after the start date.' },
            { field: 'body.destinations.1', message: 'String should have at least 1 character' },
            { field: 'body.destinations.2', message: 'A later message for the same field' },
          ],
        },
      },
    })

    const error = await apiFetch('/trips').catch((caught: unknown) => caught)

    expect(error).toBeInstanceOf(ApiError)
    expect(error).toMatchObject({
      status: 422,
      code: ErrorCode.ValidationError,
      fields: {
        ends_on: 'The end date must be on or after the start date.',
        destinations: 'String should have at least 1 character',
      },
    })
  })

  it('ends the session on a 401 when signed in', async () => {
    const handler = vi.fn()
    setUnauthorizedHandler(handler)
    setAuthToken('expired-token')
    mockFetch({
      status: 401,
      body: { code: ErrorCode.NotAuthenticated, message: 'Sign in again.' },
    })

    await expect(apiFetch('/trips')).rejects.toMatchObject({ status: 401 })
    expect(handler).toHaveBeenCalledOnce()
  })

  it('does not treat a failed sign-in as an expired session', async () => {
    const handler = vi.fn()
    setUnauthorizedHandler(handler)
    mockFetch({ status: 401, body: { code: ErrorCode.InvalidCredentials, message: 'Invalid.' } })

    await expect(apiFetch('/auth/login', { method: 'POST', body: '{}' })).rejects.toBeInstanceOf(
      ApiError,
    )
    expect(handler).not.toHaveBeenCalled()
  })
})
