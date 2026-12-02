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

/** Stubs `fetch` with queued JSON responses and returns the mock for assertions. */
export function mockFetch(...responses: { status: number; body?: unknown }[]) {
  const fetchMock = vi.fn<typeof fetch>()
  for (const { status, body } of responses) {
    fetchMock.mockResolvedValueOnce(
      new Response(body === undefined ? null : JSON.stringify(body), {
        status,
        headers: { 'Content-Type': 'application/json' },
      }),
    )
  }
  vi.stubGlobal('fetch', fetchMock)
  return fetchMock
}
