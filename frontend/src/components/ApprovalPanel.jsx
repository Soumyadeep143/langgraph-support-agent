import React, { useState } from 'react'
import Icon from './icons.jsx'
import { Badge, Banner, Button } from './ui.jsx'
import { label, money, shortDateTime } from '../lib/format.js'

/**
 * The human-in-the-loop gate.
 *
 * Everything in this panel is read from the interrupt payload the graph
 * returned: the action, the amount, the order and the policy it was checked
 * against. The two buttons post to POST /tickets/{id}/approval and the graph
 * resumes in the same turn. While the ticket is parked here the graph has not
 * executed anything, which is the point of the panel saying so.
 */
export default function ApprovalPanel({ pending, waitingSince, onDecide, deciding, error }) {
  const [approver, setApprover] = useState('')
  const [note, setNote] = useState('')

  if (!pending) return null

  const amount = pending.amount != null ? money(pending.amount, pending.currency) : '—'

  return (
    <section className="gate" aria-labelledby="gate-title">
      <div className="gate-head">
        <Icon name="gate" size={15} />
        <h2 id="gate-title" className="gate-title">
          Waiting for a human decision
        </h2>
        <Badge tone="gate">graph suspended</Badge>
      </div>
      <div className="gate-body">
        {pending.simulated !== false ? (
          <Banner tone="warn" icon="alert">
            <strong>This action is simulated.</strong> Approving runs{' '}
            <span className="mono">{pending.tool || 'issue_refund'}</span>, which writes a record to a local JSON
            fixture. No payment provider is called, no order system is touched and no money moves. The gate, the
            resume and the trace are real; the money is not.
          </Banner>
        ) : null}

        <div className="gate-facts">
          <div className="gate-fact">
            <span className="gate-fact-label">Action</span>
            <span className="gate-fact-value">{label(pending.type)}</span>
          </div>
          <div className="gate-fact">
            <span className="gate-fact-label">Order</span>
            <span className="gate-fact-value mono">{pending.order_id || '—'}</span>
          </div>
          <div className="gate-fact">
            <span className="gate-fact-label">Amount</span>
            <span className="gate-fact-value money">{amount}</span>
          </div>
          <div className="gate-fact">
            <span className="gate-fact-label">Reason</span>
            <span className="gate-fact-value">{label(pending.reason_code)}</span>
          </div>
        </div>

        {pending.explanation ? (
          <p className="gate-policy">
            {pending.explanation}
            {pending.policy_refs?.length ? (
              <>
                {' '}
                <span className="mono faint">({pending.policy_refs.join(', ')})</span>
              </>
            ) : null}
          </p>
        ) : null}

        <p className="tiny faint" style={{ margin: 0 }}>
          Nothing has been executed. Approving resumes the graph in this turn and runs{' '}
          <span className="mono">{pending.type === 'cancel' ? 'cancel_order' : 'issue_refund'}</span>; rejecting ends the
          turn with an explanation and leaves the order untouched.
          {waitingSince ? ` Requested ${shortDateTime(waitingSince)}.` : ''}
        </p>

        <div className="gate-form">
          <label className="field">
            <span className="label">Approver</span>
            <input
              className="input"
              placeholder="your name"
              value={approver}
              onChange={(event) => setApprover(event.target.value)}
              disabled={deciding}
              autoComplete="name"
            />
            <span className="hint">Recorded on the action. Blank is stored as “human-reviewer”.</span>
          </label>
          <label className="field">
            <span className="label">Note</span>
            <input
              className="input"
              placeholder="reason (shown to the customer if rejected)"
              value={note}
              onChange={(event) => setNote(event.target.value)}
              disabled={deciding}
            />
            <span className="hint">Optional.</span>
          </label>
        </div>

        <div className="gate-actions">
          <Button
            variant="primary"
            size="lg"
            icon={deciding ? undefined : 'check'}
            onClick={() => onDecide('approved', approver.trim() || null, note.trim() || null)}
            disabled={deciding}
          >
            {deciding ? 'Resuming the graph…' : 'Approve and execute'}
          </Button>
          <Button
            variant="danger"
            size="lg"
            icon="x"
            onClick={() => onDecide('rejected', approver.trim() || null, note.trim() || null)}
            disabled={deciding}
          >
            Reject
          </Button>
        </div>

        {error ? (
          <Banner tone="danger" icon="alert">
            <strong>{error.code}</strong> {error.message}
          </Banner>
        ) : null}
      </div>
    </section>
  )
}
