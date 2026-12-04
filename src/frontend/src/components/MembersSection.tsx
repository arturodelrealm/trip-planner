import { useState, type FormEvent } from 'react'

import { TripRole } from '../constants'
import { useAddMember, useChangeMemberRole, useMembers, useRemoveMember } from '../hooks/useMembers'
import { formErrors } from '../lib/formErrors'
import { ApiError } from '../services/api'
import type { GrantableRole, Member } from '../services/members'
import { Field } from './Field'
import { SaveError } from './SaveError'

const GRANTABLE_ROLES: GrantableRole[] = [TripRole.Viewer, TripRole.Editor]

/** Members of a trip. Management controls are shown to the organizer only; the server
 * enforces the same rule on every request. */
export function MembersSection({ tripId, role }: { tripId: string; role: TripRole }) {
  const members = useMembers(tripId)
  const addMember = useAddMember(tripId)
  const changeRole = useChangeMemberRole(tripId)
  const removeMember = useRemoveMember(tripId)
  const [username, setUsername] = useState('')
  const [newRole, setNewRole] = useState<GrantableRole>(TripRole.Viewer)
  const [saved, setSaved] = useState<string | null>(null)
  const canManage = role === TripRole.Organizer

  if (members.isPending) return <p className="muted">Loading members…</p>
  if (members.isError) {
    return (
      <p role="alert" className="error">
        Could not load the members: {members.error.message}
      </p>
    )
  }

  const version = members.data.trip_version
  const current = members.data.members
  const busy = addMember.isPending || changeRole.isPending || removeMember.isPending
  const addConflict = addMember.error instanceof ApiError && addMember.error.conflict !== null
  const { fields, formMessages } = formErrors(addConflict ? null : addMember.error, ['username'])

  function handleAdd(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    add()
  }

  function add() {
    setSaved(null)
    addMember.mutate(
      { username, role: newRole, expected_version: version },
      {
        onSuccess: (saved) => {
          // Name the member as the server stored them, not as typed.
          const known = new Set(current.map((member) => member.user_id))
          const added = saved.members.find((member) => !known.has(member.user_id))
          setSaved(added ? `Added ${added.display_name} as ${added.role}.` : 'Member added.')
          setUsername('')
        },
      },
    )
  }

  function handleRoleChange(member: Member, nextRole: GrantableRole) {
    setSaved(null)
    removeMember.reset()
    changeRole.mutate(
      { userId: member.user_id, role: nextRole, expected_version: version },
      { onSuccess: () => setSaved(`${member.display_name} is now ${nextRole}.`) },
    )
  }

  function handleRemove(member: Member) {
    setSaved(null)
    changeRole.reset()
    removeMember.mutate(
      { userId: member.user_id, expected_version: version },
      { onSuccess: () => setSaved(`Removed ${member.display_name}.`) },
    )
  }

  // A refused role change or removal, and how to send it again if the member is still there.
  let rowError: Error | null = null
  let reapplyRow: (() => void) | undefined
  if (changeRole.error) {
    rowError = changeRole.error
    const { userId, role: nextRole } = changeRole.variables ?? {}
    const member = current.find((candidate) => candidate.user_id === userId)
    if (member && nextRole && member.role !== TripRole.Organizer) {
      reapplyRow = () => handleRoleChange(member, nextRole)
    }
  } else if (removeMember.error) {
    rowError = removeMember.error
    const member = current.find((candidate) => candidate.user_id === removeMember.variables?.userId)
    if (member && member.role !== TripRole.Organizer) reapplyRow = () => handleRemove(member)
  }

  return (
    <section aria-labelledby="members-heading">
      <h2 id="members-heading">Members</h2>
      {saved && <p role="status">{saved}</p>}
      {rowError && (
        <SaveError error={rowError} currentVersion={version} onReapply={reapplyRow} busy={busy} />
      )}
      <ul aria-label="Trip members" className="member-list">
        {members.data.members.map((member) => (
          <li key={member.user_id} className="row">
            <span>
              {member.display_name} ({member.username})
            </span>
            {canManage && member.role !== TripRole.Organizer ? (
              <>
                <select
                  aria-label={`Role of ${member.username}`}
                  value={member.role}
                  disabled={busy}
                  onChange={(event) =>
                    handleRoleChange(member, event.target.value as GrantableRole)
                  }
                >
                  {GRANTABLE_ROLES.map((option) => (
                    <option key={option} value={option}>
                      {option}
                    </option>
                  ))}
                </select>
                <button
                  type="button"
                  className="danger"
                  disabled={busy}
                  aria-label={`Remove ${member.username}`}
                  onClick={() => handleRemove(member)}
                >
                  Remove
                </button>
              </>
            ) : (
              <span className="badge" data-status={member.role}>
                {member.role}
              </span>
            )}
          </li>
        ))}
      </ul>

      {canManage && (
        <form noValidate onSubmit={handleAdd} aria-label="Add a member">
          <Field
            label="Username"
            error={fields.username}
            value={username}
            onChange={(event) => setUsername(event.target.value)}
          />
          <label>
            Access
            <select
              value={newRole}
              onChange={(event) => setNewRole(event.target.value as GrantableRole)}
            >
              {GRANTABLE_ROLES.map((option) => (
                <option key={option} value={option}>
                  {option}
                </option>
              ))}
            </select>
          </label>
          {addConflict && addMember.error ? (
            <SaveError
              error={addMember.error}
              lead="The member was not added"
              currentVersion={version}
              onReapply={add}
              busy={busy}
            />
          ) : (
            formMessages.length > 0 && (
              <div role="alert" className="error">
                <p>The member was not added.</p>
                <ul>
                  {formMessages.map((message) => (
                    <li key={message}>{message}</li>
                  ))}
                </ul>
              </div>
            )
          )}
          <button type="submit" disabled={busy}>
            {addMember.isPending ? 'Adding…' : 'Add member'}
          </button>
        </form>
      )}
    </section>
  )
}
