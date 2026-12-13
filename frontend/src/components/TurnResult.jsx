import React, { useState } from 'react'
import Icon from './icons.jsx'
import Trace from './Trace.jsx'
import { Badge, Banner, Card, CardHeader, Spinner } from './ui.jsx'
import { label, money, percent, timeOfDay } from '../lib/format.js'

const STATUS_TONE = {
  resolved: 'accent',
  awaiting_approval: 'warn',
  escalated: 'info',
  needs_clarification: 'info',
  failed: 'danger',
}

export function StatusBadge({ status }) {
  return <Badge tone={STATUS_TONE[status] || 'default'}>{label(status || 'unknown')}</Badge>
}

export function TriagePanel({ result }) {
  if (!result) return null
  return (
    <div className="triage-grid">
      <div className="triage-cell">
        <span className="triage-label">Intent</span>
        <strong>{label(result.intent)}</strong>
        <span className="tiny faint">
          {percent(result.confidence)} confidence
          {result.triage_source ? ` · ${result.triage_source === 'llm' ? 'model' : result.triage_source}` : ''}
        </span>
      </div>
      <div className="triage-cell">
        <span className="triage-label">Urgency</span>
        <strong>{label(result.urgency)}</strong>
        <span className="tiny faint">set by triage</span>
      </div>
      <div className="triage-cell">
        <span className="triage-label">Turn</span>
        <strong>{result.turn ?? '–'}</strong>
        <span className="tiny faint">conversation memory</span>
      </div>
      <div className="triage-cell">
        <span className="triage-label">Tools</span>
        <strong>{result.tools_called?.length || 0}</strong>
        <span className="tiny faint">{result.tools_called?.join(', ') || 'none called'}</span>
      </div>
    </div>
  )
}

export function ToolCalls({ calls = [] }) {
  if (!calls.length) return <p className="tiny faint">No tools ran on this turn.</p>
  return (
    <div className="stack" style={{ gap: 8 }}>
      {calls.map((call, index) => {
        const { name, ...rest } = call || {}
        return (
          <div className="tool-call" key={`${name}-${index}`}>
            <span className="tool-name mono">{name || 'tool'}</span>
            {Object.keys(rest).length ? <pre className="tool-args">{JSON.stringify(rest, null, 2)}</pre> : null}
          </div>
        )
      })}
    </div>
  )
}

export default function TurnResult({ result, onDecide, deciding, decisionError }) {
  const [approver, setApprover] = useState('')
  const [note, setNote] = useState('')
  if (!result) return null

  const pending = result.pending_action
  const awaiting = result.status === 'awaiting_approval' && Boolean(pending)

  return (
    <div className="stack" style={{ gap: 16 }}>
      <Card>
        <CardHeader
          title="Turn result"
          subtitle={`thread ${result.thread_id || ''} · turn ${result.turn ?? '–'}`}
          icon="zap"
          actions={<StatusBadge status={result.status} />}
        />
        <div className="card-body stack" style={{ gap: 16 }}>
          <TriagePanel result={result} />

          {result.response ? (
            <div className="reply-block">
              <span className="tiny faint">Reply sent to the customer</span>
              <p className="reply-text">{result.response}</p>
              {result.kb_citations?.length ? (
                <div className="row" style={{ gap: 6, flexWrap: 'wrap' }}>
                  <span className="tiny faint">Policy references</span>
                  {result.kb_citations.map((cite) => <Badge key={cite} mono tone="info">{cite}</Badge>)}
                </div>
              ) : null}
            </div>
          ) : null}

          {awaiting ? (
            <div className="approval">
              <div className="approval-head">
                <Icon name="gate" size={15} />
                <strong>Waiting for a human decision</strong>
                <span className="tiny faint">nothing has been executed</span>
              </div>
              <dl className="approval-facts">
                <dt>Action</dt><dd>{label(pending.type)}</dd>
                <dt>Order</dt><dd className="mono">{pending.order_id || '–'}</dd>
                <dt>Amount</dt><dd><strong>{money(pending.amount, pending.currency)}</strong></dd>
                <dt>Reason</dt><dd>{label(pending.reason_code)}</dd>
                {pending.explanation ? (<><dt>Policy</dt><dd>{pending.explanation}</dd></>) : null}
                {pending.policy_refs?.length ? (<><dt>Refs</dt><dd className="mono">{pending.policy_refs.join(', ')}</dd></>) : null}
              </dl>
              <div className="approval-form">
                <label className="field">
                  <span>Approver</span>
                  <input className="input" placeholder="your name" value={approver}
                         onChange={(event) => setApprover(event.target.value)} disabled={deciding} />
                </label>
                <label className="field">
                  <span>Note (shown to the customer if rejected)</span>
                  <input className="input" placeholder="optional" value={note}
                         onChange={(event) => setNote(event.target.value)} disabled={deciding} />
                </label>
                <div className="row" style={{ gap: 8 }}>
                  <button type="button" className="btn btn-primary" disabled={deciding}
                          onClick={() => onDecide('approved', approver || null, note || null)}>
                    {deciding ? <Spinner size={13} /> : <Icon name="check" size={13} />}
                    Approve and execute
                  </button>
                  <button type="button" className="btn btn-danger" disabled={deciding}
                          onClick={() => onDecide('rejected', approver || null, note || null)}>
                    <Icon name="x" size={13} />
                    Reject
                  </button>
                </div>
              </div>
              {decisionError ? (
                <Banner tone="danger" icon="alert">
                  <strong>{decisionError.code}</strong> {decisionError.message}
                </Banner>
              ) : null}
            </div>
          ) : null}

          {result.approval ? (
            <div className="spread" style={{ gap: 12 }}>
              <span className="row" style={{ gap: 8 }}>
                <Badge tone={result.approval.decision === 'approved' ? 'accent' : 'danger'}>
                  {label(result.approval.decision)}
                </Badge>
                <span className="tiny faint">
                  by {result.approval.approver || 'unspecified'}
                  {result.approval.decided_at ? ` · ${timeOfDay(result.approval.decided_at)}` : ''}
                </span>
              </span>
              {result.approval.note ? <span className="tiny faint">“{result.approval.note}”</span> : null}
            </div>
          ) : null}

          {result.action_result ? (
            <div className="banner banner-info">
              <Icon name="check" size={15} />
              <div>
                <strong>Action executed.</strong>{' '}
                {result.action_result.message || result.action_result.summary || JSON.stringify(result.action_result)}
              </div>
            </div>
          ) : null}

          {result.escalation ? (
            <div className="banner banner-warn">
              <Icon name="alert" size={15} />
              <div>
                <strong>Escalated to a human queue.</strong>{' '}
                {result.escalation.summary || result.escalation.reason || JSON.stringify(result.escalation)}
              </div>
            </div>
          ) : null}
        </div>
      </Card>

      <div className="grid grid-2">
        <Card>
          <CardHeader title="Execution trace" subtitle={`${result.trace?.length || 0} nodes visited this turn`} icon="layers" />
          <div className="card-body">
            <Trace trace={result.trace || []} status={result.status} />
          </div>
        </Card>
        <Card>
          <CardHeader title="Tool calls" subtitle="What the graph actually ran" icon="database" />
          <div className="card-body">
            <ToolCalls calls={result.tool_calls || []} />
          </div>
        </Card>
      </div>
    </div>
  )
}
