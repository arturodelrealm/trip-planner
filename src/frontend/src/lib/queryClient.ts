import { QueryClient } from '@tanstack/react-query'

import { ApiError } from '../services/api'

const MAX_RETRIES = 3

/** Retry only failures that may pass on a second try; a 4xx answer will not change. */
export function shouldRetry(failureCount: number, error: Error): boolean {
  if (error instanceof ApiError && error.status < 500) return false
  return failureCount < MAX_RETRIES
}

export function createQueryClient(): QueryClient {
  return new QueryClient({ defaultOptions: { queries: { retry: shouldRetry } } })
}
