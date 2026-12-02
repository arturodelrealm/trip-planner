import { describe, expect, it } from 'vitest'

import { ErrorCode } from '../constants'
import { ApiError } from '../services/api'
import { shouldRetry } from './queryClient'

describe('shouldRetry', () => {
  it.each([400, 401, 403, 404, 422])('never retries a %i answer', (status) => {
    expect(shouldRetry(0, new ApiError(status, ErrorCode.HttpError, 'No.', {}))).toBe(false)
  })

  it('retries server errors and network failures a bounded number of times', () => {
    const serverError = new ApiError(503, ErrorCode.HttpError, 'Unavailable.', {})
    expect(shouldRetry(0, serverError)).toBe(true)
    expect(shouldRetry(2, new TypeError('Failed to fetch'))).toBe(true)
    expect(shouldRetry(3, serverError)).toBe(false)
  })
})
