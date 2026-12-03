import type { TripRole } from '../constants'
import { apiFetch } from './api'

export interface Member {
  user_id: string
  username: string
  display_name: string
  role: TripRole
}

/** The member list with the trip version it was read at; every write returns it too. */
export interface TripMembers {
  trip_version: number
  members: Member[]
}

/** The roles an organizer can grant. */
export type GrantableRole = typeof TripRole.Viewer | typeof TripRole.Editor

export interface MemberCreate {
  username: string
  role: GrantableRole
  expected_version: number
}

export interface MemberUpdate {
  userId: string
  role: GrantableRole
  expected_version: number
}

export interface MemberRemoval {
  userId: string
  expected_version: number
}

function membersPath(tripId: string, userId?: string): string {
  const base = `/trips/${encodeURIComponent(tripId)}/members`
  return userId === undefined ? base : `${base}/${encodeURIComponent(userId)}`
}

export function listMembers(tripId: string): Promise<TripMembers> {
  return apiFetch<TripMembers>(membersPath(tripId))
}

export function addMember(tripId: string, member: MemberCreate): Promise<TripMembers> {
  return apiFetch<TripMembers>(membersPath(tripId), {
    method: 'POST',
    body: JSON.stringify(member),
  })
}

export function changeMemberRole(
  tripId: string,
  { userId, role, expected_version }: MemberUpdate,
): Promise<TripMembers> {
  return apiFetch<TripMembers>(membersPath(tripId, userId), {
    method: 'PATCH',
    body: JSON.stringify({ role, expected_version }),
  })
}

export function removeMember(
  tripId: string,
  { userId, expected_version }: MemberRemoval,
): Promise<TripMembers> {
  const query = new URLSearchParams({ expected_version: String(expected_version) })
  return apiFetch<TripMembers>(`${membersPath(tripId, userId)}?${query}`, { method: 'DELETE' })
}
