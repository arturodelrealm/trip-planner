import '@testing-library/jest-dom/vitest'
import { cleanup } from '@testing-library/react'
import { afterEach } from 'vitest'

import { setAuthToken } from '../services/api'

afterEach(() => {
  cleanup()
  sessionStorage.clear()
  setAuthToken(null)
})
