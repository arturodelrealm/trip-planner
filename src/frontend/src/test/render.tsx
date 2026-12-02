import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render } from '@testing-library/react'
import { MemoryRouter, Route, Routes, useLocation } from 'react-router'
import { vi } from 'vitest'

import { AppRoutes } from '../App'
import { AuthProvider } from '../components/AuthProvider'
import { SESSION_STORAGE_KEY } from '../constants'

/** Shows the current path so tests can assert navigation. */
function LocationProbe() {
  return <output data-testid="location">{useLocation().pathname}</output>
}

/** Renders the whole app at `route` with fresh providers. */
export function renderApp(route: string) {
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } })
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
