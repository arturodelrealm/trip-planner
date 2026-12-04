import { apiFetch } from './api'

export interface User {
  id: string
  username: string
  display_name: string
}

export interface LoginResponse {
  access_token: string
  expires_at: string
  user: User
}

export function login(username: string, password: string): Promise<LoginResponse> {
  return apiFetch<LoginResponse>('/auth/login', {
    method: 'POST',
    body: JSON.stringify({ username, password }),
  })
}

export function register(username: string, password: string): Promise<LoginResponse> {
  return apiFetch<LoginResponse>('/auth/register', {
    method: 'POST',
    body: JSON.stringify({ username, password }),
  })
}

export function logout(): Promise<undefined> {
  return apiFetch<undefined>('/auth/logout', { method: 'POST' })
}
