import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'

import { ErrorCode } from '../constants'
import { ApiError } from '../services/api'
import {
  addMember,
  changeMemberRole,
  listMembers,
  removeMember,
  type MemberCreate,
  type MemberRemoval,
  type MemberUpdate,
  type TripMembers,
} from '../services/members'
import { tripKeys } from './useTrips'

export const memberKeys = {
  list: (tripId: string) => [...tripKeys.detail(tripId), 'members'] as const,
}

export function useMembers(tripId: string) {
  return useQuery({ queryKey: memberKeys.list(tripId), queryFn: () => listMembers(tripId) })
}

function useMemberMutation<Variables>(
  tripId: string,
  mutationFn: (tripId: string, variables: Variables) => Promise<TripMembers>,
) {
  const queryClient = useQueryClient()
  return useMutation<TripMembers, Error, Variables>({
    mutationFn: (variables) => mutationFn(tripId, variables),
    onSuccess: (members) => {
      // The response is the list as saved; the trip's version changed with it.
      queryClient.setQueryData(memberKeys.list(tripId), members)
      void queryClient.invalidateQueries({ queryKey: tripKeys.detail(tripId), exact: true })
    },
    onError: (error) => {
      // Someone else changed the trip: reload the trip and its members.
      if (error instanceof ApiError && error.code === ErrorCode.VersionConflict) {
        void queryClient.invalidateQueries({ queryKey: tripKeys.detail(tripId) })
      }
    },
  })
}

export function useAddMember(tripId: string) {
  return useMemberMutation<MemberCreate>(tripId, addMember)
}

export function useChangeMemberRole(tripId: string) {
  return useMemberMutation<MemberUpdate>(tripId, changeMemberRole)
}

export function useRemoveMember(tripId: string) {
  return useMemberMutation<MemberRemoval>(tripId, removeMember)
}
