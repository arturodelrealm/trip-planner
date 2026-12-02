import { describe, expect, it } from 'vitest'

import { ErrorCode } from '../constants'
import { ApiError } from '../services/api'
import { formErrors } from './formErrors'

describe('formErrors', () => {
  it('keeps messages for known fields next to them and the rest at form level', () => {
    const error = new ApiError(422, ErrorCode.ValidationError, 'Invalid.', {
      ends_on: 'Must be after the start date.',
      currency: 'Extra inputs are not permitted',
    })

    expect(formErrors(error, ['name', 'ends_on'])).toEqual({
      fields: { ends_on: 'Must be after the start date.' },
      formMessages: ['currency: Extra inputs are not permitted'],
    })
  })

  it('reports an error without field details at form level', () => {
    expect(formErrors(new Error('Network down.'), ['name'])).toEqual({
      fields: {},
      formMessages: ['Network down.'],
    })
  })

  it('has nothing to report without an error', () => {
    expect(formErrors(null, ['name'])).toEqual({ fields: {}, formMessages: [] })
  })
})
