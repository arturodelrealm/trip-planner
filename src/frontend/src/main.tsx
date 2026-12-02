import { QueryClientProvider } from '@tanstack/react-query'
import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import { BrowserRouter } from 'react-router'

import { AppRoutes } from './App'
import { AuthProvider } from './components/AuthProvider'
import { createQueryClient } from './lib/queryClient'
import './index.css'

const queryClient = createQueryClient()

const root = document.getElementById('root')
if (root === null) throw new Error('index.html must contain #root.')

createRoot(root).render(
  <StrictMode>
    <QueryClientProvider client={queryClient}>
      <BrowserRouter>
        <AuthProvider>
          <AppRoutes />
        </AuthProvider>
      </BrowserRouter>
    </QueryClientProvider>
  </StrictMode>,
)
