import React, { useState } from 'react'
import { api } from '../api.js'
import { Badge, Button } from './ui.jsx'
import { label } from '../lib/format.js'

export const PRIORITIES = ['low', 'normal', 'high', 'urgent']

/**
 * Who owns a case and how urgent it is.
 *
 * Two things are on purpose here. The priority badge says whether a person set
 * it or whether it was derived from the triage urgency, because a derived value
 * presented as a decision is a lie the queue would repeat on every row. And a
 * viewer gets the same controls, disabled, with the reason in the title: the API
 * would refuse the write anyway, and a button that looks live but always fails
 * is a worse answer than one that says why it cannot be pressed.
 */
export default function CaseControls({
  threadId,
  caseRow,
  canEdit = true,
  operatorName = null,
  notify,
  onChanged,
  compact = false,
}) {
  const [busy, setBusy] = useState(false)
  const assignee = caseRow?.assignee || null
  const priority = caseRow?.priority || 'normal'
  const source = caseRow?.priority_source || 'derived'
  const blocked = !canEdit || busy
  const why = canEdit ? undefined : 'A viewer can read a case but cannot change it. Sign in as a reviewer or approver.'

  const patch = async (body, message) => {
    setBusy(true)
    try {
      await api.assignCase(threadId, body)
      notify?.(message, 'success')
      await onChanged?.()
    } catch (error) {
      notify?.(error.message, 'error')
    } finally {
      setBusy(false)
    }
  }

  return (
    <div
      className={`case-controls${compact ? ' is-compact' : ''}`}
      onClick={(event) => event.stopPropagation()}
      onKeyDown={(event) => event.stopPropagation()}
    >
      <div className="row" style={{ gap: 6, flexWrap: 'wrap' }}>
        {assignee ? (
          <Badge tone="info" title={`Assigned by ${caseRow?.updated_by || 'an operator'}`}>
            {assignee}
          </Badge>
        ) : (
          <Badge tone="default">unassigned</Badge>
        )}
        <Badge
          tone={priority === 'urgent' ? 'danger' : priority === 'high' ? 'warn' : 'default'}
          title={
            source === 'derived'
              ? 'Derived from the triage urgency. Nobody has set a priority on this case.'
              : `Set by ${caseRow?.updated_by || 'an operator'}`
          }
        >
          {label(priority)}
          {source === 'derived' ? ' · from triage' : ''}
        </Badge>
      </div>
      <div className="row" style={{ gap: 6, flexWrap: 'wrap' }}>
        <label className="field-inline">
          <span className="sr-only">Priority for {threadId}</span>
          <select
            className="input input-sm"
            value={priority}
            disabled={blocked}
            title={why || 'Set the priority on this case'}
            onChange={(event) => patch({ priority: event.target.value }, `Priority set to ${event.target.value}`)}
          >
            {PRIORITIES.map((value) => (
              <option key={value} value={value}>
                {label(value)}
              </option>
            ))}
          </select>
        </label>
        {assignee ? (
          <Button
            size="sm"
            variant="ghost"
            disabled={blocked}
            title={why || 'Put this case back in the unassigned pool'}
            onClick={() => patch({ assignee: '' }, 'Released back to the unassigned pool')}
          >
            Release
          </Button>
        ) : (
          <Button
            size="sm"
            variant="ghost"
            disabled={blocked || !operatorName}
            title={why || (operatorName ? `Assign this case to ${operatorName}` : 'Sign in to take a case')}
            onClick={() => patch({ assignee: operatorName }, `Assigned to ${operatorName}`)}
          >
            Assign to me
          </Button>
        )}
      </div>
    </div>
  )
}
