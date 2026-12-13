import React, { useEffect, useState } from 'react'
import { api } from '../api.js'
import { useSession } from '../lib/session.js'
import SignIn from './SignIn.jsx'
import Icon from './icons.jsx'
import { Badge, Banner, Button } from './ui.jsx'
import { label, money, shortDateTime } from '../lib/format.js'

function formatAge(seconds) {
  if (seconds == null) return 'a while'
  if (seconds < 90) return `${Math.round(seconds)} seconds`
  const minutes = Math.round(seconds / 60)
  if (minutes < 90) return `${minutes} minutes`
  return `${Math.round(minutes / 60)} hours`
}

/**
 * The human-in-the-loop gate.
 *
 * Everything in this panel is read from the interrupt payload the graph
 * returned: the action, the amount, the order and the policy it was checked
 * against. The two buttons post to POST /tickets/{id}/approval and the graph
 * resumes in the same turn. While the ticket is parked here the graph has not
 * executed anything, which is the point of the panel saying so.
 */
export default function ApprovalPanel({
  operator = null,
  demoOpen = false,
  pending,
  waitingSince,
  onDecide,
  deciding,
  error,
  overdue = false,
  ageSeconds = null,
  slaMinutes = 30,
  onEscalate,
  escalating = false,
  escalation = null,
}) {
  const [approver, setApprover] = useState('')
  const [note, setNote] = useState('')
  // The panel reads the deployment config itself (it is already cached by the
  // api module) so the demo-token disclosure cannot go missing because a prop
  // was not threaded through.
  const [deployment, setDeployment] = useState(null)
  useEffect(() => {
    let alive = true
    api
      .config()
      .then((config) => {
        if (alive) setDeployment(config)
      })
      .catch(() => {})
    return () => {
      alive = false
    }
  }, [])
  const isDemoOpen = demoOpen || Boolean(deployment?.demo_open_approvals)
  const accountsEnabled = Boolean(deployment?.accounts_enabled)
  const { session, signIn, signOut } = useSession()
  const needsIdentity = accountsEnabled && !session
  const roleCanDecide = !session || session.role === 'approver' || session.role === 'admin'
  const canDecide = !needsIdentity && roleCanDecide
  const operatorName = operator || deployment?.operator_name || null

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
        {overdue ? (
          <Banner tone="warn" icon="clock">
            <strong>This has waited {formatAge(ageSeconds)}, past the {slaMinutes}-minute target.</strong> Nothing
            has expired and a late decision is still a valid decision. If nobody can take it, hand it off.
          </Banner>
        ) : null}

        {escalation ? (
          <Banner tone="gate" icon="alert">
            <strong>Handed off by {escalation.by}.</strong> {escalation.reason} The approval is still parked; the
            person who takes it decides here.
          </Banner>
        ) : null}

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
            <span className="hint">
              Recorded on the action. Blank is stored as “human-reviewer”. The operator identity
              {operatorName ? ` (${operatorName})` : ''} comes from the token this deployment issued, not from
              this field.
            </span>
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

        {needsIdentity ? (
          <div className="stack" style={{ gap: 10 }}>
            <SignIn
              onSignedIn={signIn}
              notice="This deployment has operator accounts, so approving needs a signed-in operator. Your role decides what you can do: a viewer can read but not decide."
            />
          </div>
        ) : null}

        {session ? (
          <p className="tiny muted" style={{ margin: 0 }}>
            Signed in as <strong>{session.name}</strong> ({session.role}).{' '}
            {roleCanDecide ? null : (
              <span style={{ color: 'var(--warn)' }}>
                A {session.role} can read this thread but cannot decide it; ask an approver to sign in.
              </span>
            )}{' '}
            <button type="button" className="linkish" onClick={signOut}>
              Sign out
            </button>
          </p>
        ) : null}

        {isDemoOpen ? (
          <p className="tiny muted" style={{ margin: 0 }}>
            <strong>
              You are approving as {operatorName || 'the demo operator'} with this deployment's public demo token.
            </strong>{' '}
            That is not access control: anyone with this link can approve, and the token is printed on the System
            page on purpose. A real deployment stops serving it and requires a private operator token, which is the
            check this panel is built for.
          </p>
        ) : null}

        <div className="gate-actions">
          <Button
            variant="primary"
            size="lg"
            icon={deciding ? undefined : 'check'}
            onClick={() => onDecide('approved', approver.trim() || null, note.trim() || null)}
            disabled={deciding || !canDecide}
          >
            {deciding ? 'Resuming the graph…' : 'Approve and execute'}
          </Button>
          <Button
            variant="danger"
            size="lg"
            icon="x"
            onClick={() => onDecide('rejected', approver.trim() || null, note.trim() || null)}
            disabled={deciding || !canDecide}
          >
            Reject
          </Button>
        </div>

        {onEscalate && !escalation ? (
          <div className="row" style={{ gap: 8, flexWrap: 'wrap' }}>
            <Button
              size="sm"
              icon="alert"
              onClick={() => onEscalate(overdue ? 'approval_sla_exceeded' : 'handed_off_by_operator')}
              disabled={escalating}
            >
              {escalating ? 'Handing off…' : 'Hand this to a person'}
            </Button>
            <span className="tiny faint">Records the hand-off in the audit log. Does not decide the action.</span>
          </div>
        ) : null}

        {error ? (
          <Banner tone="danger" icon="alert">
            <strong>{error.code}</strong> {error.message}
          </Banner>
        ) : null}
      </div>
    </section>
  )
}
