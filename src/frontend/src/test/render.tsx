import { QueryClientProvider } from '@tanstack/react-query'
import { render } from '@testing-library/react'
import { MemoryRouter, Route, Routes, useLocation } from 'react-router'
import { vi } from 'vitest'

import { AppRoutes } from '../App'
import { AuthProvider } from '../components/AuthProvider'
import { SESSION_STORAGE_KEY } from '../constants'
import { createQueryClient } from '../lib/queryClient'

/** Shows the current path so tests can assert navigation. */
function LocationProbe() {
  return <output data-testid="location">{useLocation().pathname}</output>
}

/** Renders the whole app at `route` with fresh providers. */
export function renderApp(route: string) {
  // The production client, so tests also exercise its retry policy.
  const queryClient = createQueryClient()
  return render(
    <QueryClientProvider client={queryClient}>
      <MemoryRouter initialEntries={[route]}>
        <AuthProvider>
          <AppRoutes />
          <Routes>
            <Route path="*" element={<LocationProbe />} />
          </Routes>
        </AuthProvider>
      </MemoryRouter>
    </QueryClientProvider>,
  )
}

/** Starts the app signed in, as after a previous sign-in in this browser tab. */
export function signedIn() {
  sessionStorage.setItem(
    SESSION_STORAGE_KEY,
    JSON.stringify({
      token: 'test-token',
      user: { id: 'u1', username: 'organizer', display_name: 'Olivia Organizer' },
    }),
  )
}

/** The init of the first request made to `url`, for asserting what was sent. */
export function requestTo(fetchMock: ReturnType<typeof mockFetch>, url: string): RequestInit {
  const call = fetchMock.mock.calls.find(([input]) => input === url)
  if (call === undefined) throw new Error(`No request was made to ${url}`)
  return call[1] ?? {}
}

type StubResponse = { status: number; body?: unknown }

function jsonResponse({ status, body }: StubResponse): Response {
  return new Response(body === undefined ? null : JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json' },
  })
}

/**
 * Stubs `fetch` with responses keyed by `"METHOD /api/path"` (query string excluded), for
 * pages that make several requests in no fixed order. Each key answers its queued
 * responses in turn and repeats the last one; an unexpected request fails the test. A
 * queued promise holds its response until the test resolves it.
 */
export function mockApi(routes: Record<string, (StubResponse | Promise<StubResponse>)[]>) {
  const served: Record<string, number> = {}
  const fetchMock = vi.fn<typeof fetch>((input, init) => {
    const key = `${init?.method ?? 'GET'} ${String(input).split('?')[0]}`
    const queue = routes[key]
    if (queue === undefined) throw new Error(`Unexpected request: ${key}`)
    const index = Math.min(served[key] ?? 0, queue.length - 1)
    served[key] = (served[key] ?? 0) + 1
    return Promise.resolve(queue[index]).then(jsonResponse)
  })
  vi.stubGlobal('fetch', fetchMock)
  return fetchMock
}

/** Stubs `fetch` with queued JSON responses and returns the mock for assertions. */
export function mockFetch(...responses: StubResponse[]) {
  const fetchMock = vi.fn<typeof fetch>()
  for (const response of responses) fetchMock.mockResolvedValueOnce(jsonResponse(response))
  vi.stubGlobal('fetch', fetchMock)
  return fetchMock
}
