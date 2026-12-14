import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { api, newIdempotencyKey, UPSTREAM } from '../api.js'
import Icon from '../components/icons.jsx'
import ApprovalPanel from '../components/ApprovalPanel.jsx'
import CaseControls from '../components/CaseControls.jsx'
import ColdStartNotice from '../components/ColdStart.jsx'
import ToolCalls from '../components/ToolCalls.jsx'
import Transcript from '../components/Transcript.jsx'
import WorkflowGraph from '../components/WorkflowGraph.jsx'
import { RunRibbon, TraceTimeline } from '../components/TraceTimeline.jsx'
import {
  Badge,
  Banner,
  Button,
  Card,
  CardHeader,
  CopyButton,
  EmptyState,
  KeyValue,
  SkeletonRows,
  StatusBadge,
} from '../components/ui.jsx'
import { label, money, percent, relativeTime, shortDateTime } from '../lib/format.js'
import { useElapsed, useSlow } from '../lib/hooks.js'
import { ApiUnreachable, ApiWaking } from '../components/ApiState.jsx'

export default function TicketView({ threadId, spec, onBack, notify, onChanged, operator, demoOpen, canEdit = true }) {
  const [summary, setSummary] = useState(null)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState(null)
  const [result, setResult] = useState(null)
  const [deciding, setDeciding] = useState(false)
  const [decisionError, setDecisionError] = useState(null)
  const [draft, setDraft] = useState('')
  const [sending, setSending] = useState(false)
  const [sendError, setSendError] = useState(null)
  const [showRaw, setShowRaw] = useState(false)
  const [audit, setAudit] = useState(null)
  const [escalating, setEscalating] = useState(false)
  const [historySteps, setHistorySteps] = useState(null)
  const [commentDraft, setCommentDraft] = useState('')
  const [commenting, setCommenting] = useState(false)
  const [commentError, setCommentError] = useState(null)
  const waking = useSlow(deciding || sending)
  const loadSlow = useSlow(loading && !summary)
  const loadWaited = useElapsed(loading && !summary)
  // one key per decision, reused if the operator retries after an error, so a
  // retry cannot decide the same ticket twice
  const decisionKey = useRef(null)

  const load = useCallback(async () => {
    setLoading(true)
    setError(null)
    try {
      const data = await api.ticket(threadId)
      setSummary(data)
    } catch (err) {
      setError(err)
    } finally {
      setLoading(false)
    }
  }, [threadId])

  useEffect(() => {
    setResult(null)
    setDecisionError(null)
    setDraft('')
    setShowRaw(false)
    load()
  }, [load])

  const fresh = result && result.thread_id === threadId ? result : null
  const status = fresh?.status || summary?.status || ''
  const pending = status === 'awaiting_approval' ? fresh?.pending_action || summary?.pending_action : null
  const sequence = fresh?.trace || summary?.trace || []
  const nodeEvents = fresh?.node_events || summary?.node_events || []
  const toolCalls = fresh?.tool_calls || summary?.tool_calls || []
  const approval = fresh?.approval || summary?.approval
  const actionResult = fresh?.action_result || summary?.action_result
  const escalation = fresh?.escalation || summary?.escalation
  const history = summary?.history || []
  const intent = fresh?.intent || summary?.intent
  const turn = fresh?.turn ?? summary?.turn
  const orderId = fresh?.order_id || summary?.order_id

  const timings = useMemo(() => {
    const map = {}
    for (const event of nodeEvents) map[event.node] = event.duration_ms
    return map
  }, [nodeEvents])

  // The ticket payload already carries the decision log and the checkpoint
  // history, so the page asks the instance once instead of three times. The
  // separate routes are still there for anything that wants just one of them.
  const loadAudit = useCallback(async () => {
    try {
      const body = await api.ticket(threadId)
      setAudit(body.audit ? { count: body.audit.length, rows: body.audit } : null)
      setHistorySteps(body.workflow_history || [])
    } catch {
      setAudit(null)
      setHistorySteps([])
    }
  }, [threadId])

  useEffect(() => {
    loadAudit()
  }, [loadAudit, status])

  const escalate = async (reason) => {
    setEscalating(true)
    try {
      await api.escalate(threadId, { reason, by: 'console operator' })
      await load()
      await loadAudit()
      notify('Handed off. The approval is still parked and in the audit log.', 'success')
    } catch (err) {
      notify(err.message, 'error')
    } finally {
      setEscalating(false)
    }
  }

  const decide = async (decision, approver, note) => {
    setDeciding(true)
    setDecisionError(null)
    if (!decisionKey.current) decisionKey.current = newIdempotencyKey()
    try {
      const resumed = await api.decide(threadId, {
        decision,
        approver,
        note,
        idempotency_key: decisionKey.current,
      })
      decisionKey.current = null
      setResult(resumed)
      await load()
      onChanged?.()
      notify(
        decision === 'approved'
          ? `Approved. ${resumed.action_result?.message || 'The action was executed.'}`
          : 'Rejected. Nothing was executed.',
        'success',
      )
    } catch (err) {
      setDecisionError(err)
      notify(err.message, 'error')
    } finally {
      setDeciding(false)
    }
  }

  const submitComment = async (event) => {
    event.preventDefault()
    const body = commentDraft.trim()
    if (!body || commenting) return
    setCommenting(true)
    setCommentError(null)
    try {
      await api.addComment(threadId, { body })
      setCommentDraft('')
      await load()
      notify('Comment added to the case.', 'success')
    } catch (err) {
      setCommentError(err)
      notify(err.message, 'error')
    } finally {
      setCommenting(false)
    }
  }

  const send = async (event) => {
    event.preventDefault()
    const text = draft.trim()
    if (!text || sending) return
    setSending(true)
    setSendError(null)
    try {
      const turnResult = await api.submitTicket({ message: text, thread_id: threadId })
      setResult(turnResult)
      setDraft('')
      await load()
      onChanged?.()
      notify(`Turn ${turnResult.turn} · ${label(turnResult.status)}`, 'success')
    } catch (err) {
      setSendError(err)
      notify(err.message, 'error')
    } finally {
      setSending(false)
    }
  }

  if (error?.status === 404) {
    return (
      <div className="page">
        <Card>
          <EmptyState
            icon="search"
            title="That thread is not in the checkpointer"
            action={
              <Button icon="arrowLeft" onClick={onBack} style={{ marginTop: 8 }}>
                Back to the queue
              </Button>
            }
          >
            No state is stored for <span className="mono">{threadId}</span>. Threads live on the API's disk, so a
            redeploy with a fresh disk would clear them.
          </EmptyState>
        </Card>
      </div>
    )
  }

  if (error) {
    // 404s are handled above with their own panel; anything left here is the
    // service failing to answer, which is a different sentence.
    return (
      <div className="page">
        <ApiUnreachable what="the ticket service" error={error} onRetry={load} />
      </div>
    )
  }

  return (
    <div className="page">
      <div className="row" style={{ gap: 8 }}>
        <Button variant="ghost" size="sm" icon="arrowLeft" onClick={onBack}>
          Queue
        </Button>
        <span className="tiny faint">/</span>
        <span className="tiny mono faint">{threadId}</span>
      </div>

      <header className="ticket-head">
        <div className="ticket-head-top">
          <div className="ticket-id">
            <Icon name="ticket" size={15} className="faint" />
            <code>{threadId}</code>
            <CopyButton value={threadId} label="Copy id" />
          </div>
          <div className="row" style={{ gap: 8, marginLeft: 'auto', flexWrap: 'wrap' }}>
            {status ? <StatusBadge status={status} /> : null}
            {intent ? <Badge tone="info">{label(intent)}</Badge> : null}
            {pending ? <Badge tone="gate">staged {money(pending.amount, pending.currency)}</Badge> : null}
          </div>
        </div>
        {loading && !summary ? (
          <SkeletonRows rows={1} height={14} />
        ) : (
          <div className="ticket-meta">
            <span>
              turn <strong>{turn ?? '–'}</strong>
            </span>
            <span>
              order <strong className="mono">{orderId || '–'}</strong>
            </span>
            <span>
              triage <strong>{percent(summary?.confidence)}</strong>
              {summary?.triage_source ? <span className="mono"> · {summary.triage_source}</span> : null}
            </span>
            <span>
              urgency <strong>{label(summary?.urgency || 'normal')}</strong>
            </span>
            {summary?.customer_email ? (
              <span>
                customer <strong>{summary.customer_email}</strong>
              </span>
            ) : null}
            <a
              href={`${UPSTREAM}/tickets/${encodeURIComponent(threadId)}`}
              target="_blank"
              rel="noreferrer"
              className="tiny"
              style={{ marginLeft: 'auto', display: 'inline-flex', alignItems: 'center', gap: 4 }}
            >
              raw API <Icon name="external" size={11} />
            </a>
          </div>
        )}
      </header>

      {loading && !summary ? (
        loadSlow ? (
          <ApiWaking what="the ticket service" elapsedSeconds={loadWaited} onRetry={load} />
        ) : (
          /* One placeholder card while the first fetch is in flight. It is
             removed in the same commit that inserts the real body, so nothing
             already on screen moves: the waiting panel used to shove the whole
             page down when it arrived (CLS 0.41 measured). */
          <Card>
            <div className="card-body" aria-busy="true">
              <SkeletonRows rows={7} height={26} />
            </div>
          </Card>
        )
      ) : (
        <>
      {waking ? <ColdStartNotice what="The API" /> : null}

      {pending ? (
        <ApprovalPanel
          pending={pending}
          waitingSince={summary?.pending_requested_at}
          onDecide={decide}
          deciding={deciding}
          error={decisionError}
          overdue={Boolean(summary?.pending_overdue)}
          ageSeconds={summary?.pending_age_seconds}
          slaMinutes={summary?.approval_sla_minutes || 30}
          operator={operator}
          demoOpen={demoOpen}
          onEscalate={escalate}
          escalating={escalating}
          escalation={summary?.escalation}
        />
      ) : null}

      {approval && !pending ? (
        <Banner tone={approval.decision === 'approved' ? 'info' : 'warn'} icon={approval.decision === 'approved' ? 'check' : 'x'}>
          <strong>
            {approval.decision === 'approved'
              ? actionResult?.provider_confirmed
                ? 'Approved, and the refund is confirmed by the payment provider'
                : actionResult?.simulated
                  ? 'Approved, and recorded in this deployment only'
                  : 'Approved and executed'
              : 'Rejected, nothing executed'}
          </strong>{' '}
          by {approval.operator || approval.approver || 'unspecified'}
          {approval.decided_at ? ` · ${shortDateTime(approval.decided_at)}` : ''}
          {approval.note ? ` · “${approval.note}”` : ''}
          {actionResult?.message ? <div style={{ marginTop: 6 }}>{actionResult.message}</div> : null}
          {actionResult?.refund?.refund_id ? (
            <div className="mono tiny" style={{ marginTop: 4 }}>
              refund {actionResult.refund.refund_id} · {money(actionResult.refund.amount, actionResult.refund.currency)} ·{' '}
              {actionResult.refund.order_id}
            </div>
          ) : null}
        </Banner>
      ) : null}

      {audit?.rows?.length ? (
        <Card>
          <CardHeader
            title="Decision log"
            subtitle={`${audit.rows.length} entries for this thread, newest first`}
            icon="clock"
          />
          <div className="card-body" style={{ paddingTop: 8 }}>
            <div className="activity">
              {audit.rows.map((row, index) => (
                <div className="activity-item" key={`${row.ts}-${index}`}>
                  <div className="activity-main">
                    <span className="activity-title">
                      <Badge tone={row.decision === 'approved' ? 'accent' : row.decision === 'rejected' ? 'danger' : 'warn'}>
                        {row.decision}
                      </Badge>
                      <span className="tiny muted">{row.event}</span>
                      {row.refund_id ? <span className="mono tiny">{row.refund_id}</span> : null}
                    </span>
                    <span className="stat-line">
                      <span>{row.approver}</span>
                      <span>·</span>
                      <span>{shortDateTime(row.ts)}</span>
                      {row.amount != null ? <span>· {money(row.amount, row.currency)}</span> : null}
                      {row.simulated ? <span>· simulated</span> : null}
                    </span>
                  </div>
                  <span className="tiny faint mono">{row.outcome}</span>
                </div>
              ))}
            </div>
          </div>
        </Card>
      ) : null}

      {escalation ? (
        <Banner tone="gate" icon="alert">
          <strong>Escalated to a human queue.</strong>{' '}
          {escalation.summary || escalation.reason || JSON.stringify(escalation)}
        </Banner>
      ) : null}

      <div className="detail-grid">
        <div className="stack" style={{ gap: 'var(--sp-4)' }}>
          <Card>
            <CardHeader
              title="Conversation"
              subtitle={`${history.length} messages, kept per thread by the checkpointer`}
              icon="queue"
              actions={
                <Button size="sm" variant="ghost" icon="refresh" onClick={load}>
                  Reload
                </Button>
              }
            />
            <div className="card-body" style={{ display: 'flex', flexDirection: 'column', gap: 'var(--sp-4)' }}>
              {loading && !summary ? (
                <SkeletonRows rows={3} height={40} />
              ) : (
                <Transcript history={history} />
              )}

              <form onSubmit={send} className="stack" style={{ gap: 8 }}>
                <label className="field">
                  <span className="label">Continue this thread</span>
                  <input
                    className="input"
                    placeholder={pending ? 'Decide the pending action first' : 'Next customer message…'}
                    value={draft}
                    onChange={(event) => setDraft(event.target.value)}
                    disabled={sending || Boolean(pending)}
                  />
                </label>
                <div className="row" style={{ gap: 8, flexWrap: 'wrap' }}>
                  <Button
                    type="submit"
                    size="sm"
                    icon={sending ? 'loader' : 'send'}
                    disabled={sending || !draft.trim() || Boolean(pending)}
                  >
                    {sending ? 'Sending…' : 'Send on this thread'}
                  </Button>
                  <span className="tiny faint">
                    Reuses the same thread id, so triage sees the earlier turns as memory.
                  </span>
                </div>
                {sendError ? <Banner tone="danger" icon="alert">{sendError.message}</Banner> : null}
              </form>
            </div>
          </Card>

          <Card>
            <CardHeader
              title="Comments and reasons"
              subtitle={
                summary?.comments?.length
                  ? `${summary.comments.length} entr${summary.comments.length === 1 ? 'y' : 'ies'} from people, newest first`
                  : 'What people said about this case'
              }
              icon="queue"
            />
            <div className="card-body" style={{ display: 'flex', flexDirection: 'column', gap: 'var(--sp-3)' }}>
              {summary?.comments?.length ? (
                <div className="activity">
                  {summary.comments.map((row) => (
                    <div className="activity-item" key={row.id}>
                      <div className="activity-main">
                        <span className="activity-title">
                          <strong>{row.author}</strong>
                          <Badge tone={row.kind === 'decision_reason' ? 'gate' : 'default'}>
                            {row.kind === 'decision_reason' ? 'decision reason' : 'comment'}
                          </Badge>
                          <span className="tiny faint">{row.role}</span>
                        </span>
                        <span>{row.body}</span>
                      </div>
                      <span className="tiny faint mono">{shortDateTime(row.at)}</span>
                    </div>
                  ))}
                </div>
              ) : (
                <p className="tiny faint" style={{ margin: 0 }}>
                  Nobody has commented on this case yet. A reason given with a decision is kept here too.
                </p>
              )}

              <form onSubmit={submitComment} className="stack" style={{ gap: 8 }}>
                <label className="field">
                  <span className="label">Add a comment</span>
                  <textarea
                    className="input"
                    rows={3}
                    maxLength={2000}
                    placeholder={canEdit ? 'What did you find out?' : 'Sign in as a reviewer to comment'}
                    value={commentDraft}
                    onChange={(event) => setCommentDraft(event.target.value)}
                    disabled={!canEdit || commenting}
                  />
                </label>
                <div className="row" style={{ gap: 8, flexWrap: 'wrap' }}>
                  <Button
                    type="submit"
                    size="sm"
                    icon={commenting ? 'loader' : 'send'}
                    disabled={!canEdit || commenting || !commentDraft.trim()}
                    title={canEdit ? undefined : 'A viewer can read a case but cannot change it'}
                  >
                    {commenting ? 'Saving…' : 'Save comment'}
                  </Button>
                  <span className="tiny faint">
                    {canEdit
                      ? 'Recorded against the case and in the audit log, so it outlives this container.'
                      : 'A viewer can read a case and cannot change it.'}
                  </span>
                </div>
                {commentError ? <Banner tone="danger" icon="alert">{commentError.message}</Banner> : null}
              </form>
            </div>
          </Card>

          <Card>
            <CardHeader
              title="Execution trace"
              subtitle={sequence.length ? `${sequence.length} nodes visited on this turn` : 'No trace yet'}
              icon="layers"
            />
            <div className="card-body" style={{ display: 'flex', flexDirection: 'column', gap: 'var(--sp-4)' }}>
              {sequence.length ? (
                <>
                  <RunRibbon
                    sequence={sequence}
                    nodeEvents={nodeEvents}
                    spec={spec}
                    status={status}
                    waitingSince={summary?.pending_requested_at}
                  />
                  <TraceTimeline sequence={sequence} nodeEvents={nodeEvents} spec={spec} status={status} />
                </>
              ) : (
                <EmptyState icon="layers" title="Nothing to trace yet">
                  The trace is written per turn. Send a message on this thread to produce one.
                </EmptyState>
              )}
            </div>
          </Card>

          <Card>
            <CardHeader
              title="Workflow history"
              subtitle={
                historySteps?.length
                  ? `${historySteps.length} checkpoints the graph wrote for this thread, newest first`
                  : 'Reading the checkpointer…'
              }
              icon="git"
            />
            <div className="card-body">
              {historySteps?.length ? (
                <div className="activity">
                  {historySteps.slice(0, 24).map((row, index) => (
                    <div className="activity-item" key={row.checkpoint_id || `${row.step}-${index}`}>
                      <div className="activity-main">
                        <span className="activity-title">
                          <Badge tone="default" mono>
                            step {row.step ?? '–'}
                          </Badge>
                          <span className="mono tiny">{row.ran || 'input'}</span>
                          {row.next?.length ? (
                            <span className="tiny faint">→ {row.next.join(', ')}</span>
                          ) : (
                            <span className="tiny faint">end of turn</span>
                          )}
                        </span>
                        <span className="stat-line">
                          <span>{row.created_at ? shortDateTime(row.created_at) : '–'}</span>
                          {row.status ? <span>· {label(row.status)}</span> : null}
                          <span className="mono tiny">· {String(row.checkpoint_id || '').slice(0, 8)}</span>
                        </span>
                      </div>
                      <span className="tiny faint mono">{row.source}</span>
                    </div>
                  ))}
                </div>
              ) : (
                <p className="tiny faint" style={{ margin: 0 }}>
                  No checkpoints for this thread yet. The graph writes one per step, and this list is read straight from
                  the checkpointer the resume depends on.
                </p>
              )}
              <p className="tiny faint" style={{ marginTop: 10 }}>
                Read-only: <span className="mono">GET /tickets/{threadId}/history</span>. Each row is a real state
                snapshot, so this is the same record the approval resume reads rather than a second story beside it.
              </p>
            </div>
          </Card>

          <Card>
            <CardHeader
              title="Tool calls"
              subtitle={
                toolCalls.length
                  ? `${toolCalls.length} calls against local fixtures, with the arguments the graph passed`
                  : 'No tools ran'
              }
              icon="database"
            />
            <div className="card-body">
              <ToolCalls calls={toolCalls} />
            </div>
          </Card>
        </div>

        <aside className="inspector">
          <Card>
            <CardHeader title="Case" subtitle="Who owns it, and how urgent it is" icon="ticket" />
            <div className="card-body">
              <CaseControls
                threadId={threadId}
                caseRow={summary?.case}
                canEdit={canEdit}
                operatorName={operator}
                notify={notify}
                onChanged={load}
              />
              <p className="tiny faint" style={{ marginTop: 10 }}>
                {summary?.case?.priority_source === 'derived'
                  ? 'The priority shown comes from the triage urgency. Nobody has set one.'
                  : 'A person set this priority.'}{' '}
                {summary?.case?.updated_at ? `Last changed ${relativeTime(summary.case.updated_at)}.` : ''}
              </p>
            </div>
          </Card>

          <Card>
            <CardHeader title="Workflow" subtitle="The path this turn took" icon="workflow" />
            <div className="card-body" style={{ padding: 0 }}>
              <WorkflowGraph
                spec={spec}
                sequence={sequence}
                status={status}
                timings={timings}
                variant="compact"
              />
            </div>
          </Card>

          <Card>
            <CardHeader title="Triage" subtitle="This turn's classification" icon="route" />
            <div className="card-body">
              <KeyValue
                rows={[
                  ['Intent', intent ? <Badge tone="info">{label(intent)}</Badge> : '–'],
                  ['Confidence', <span className="mono">{percent(summary?.confidence)}</span>],
                  ['Source', <span className="mono">{summary?.triage_source || '–'}</span>],
                  ['Urgency', label(summary?.urgency || 'normal')],
                  ['Turn', turn ?? '–'],
                  [
                    'Policy refs',
                    summary?.kb_citations?.length ? (
                      <span className="chip-row">
                        {summary.kb_citations.map((cite) => (
                          <Badge key={cite} mono tone="info">
                            {cite}
                          </Badge>
                        ))}
                      </span>
                    ) : (
                      '–'
                    ),
                  ],
                ]}
              />
            </div>
          </Card>

          <Card>
            <CardHeader title="Thread" subtitle="What the checkpointer holds" icon="database" />
            <div className="card-body">
              <KeyValue
                rows={[
                  ['Thread', <span className="mono tiny">{threadId}</span>],
                  ['Customer', <span className="mono tiny">{summary?.customer_id || '–'}</span>],
                  ['Order', <span className="mono tiny">{orderId || '–'}</span>],
                  ['Tools', <span className="mono tiny">{summary?.tools_called?.join(', ') || '–'}</span>],
                  ['Messages', history.length],
                ]}
              />
            </div>
          </Card>

          <Card>
            <div className="card-body">
              <button
                type="button"
                className="raw-toggle"
                onClick={() => setShowRaw((value) => !value)}
                aria-expanded={showRaw}
              >
                <span className="row" style={{ gap: 8 }}>
                  <Icon name="terminal" size={13} />
                  Raw thread state
                </span>
                <Icon name={showRaw ? 'chevronDown' : 'chevronRight'} size={13} />
              </button>
              {showRaw ? (
                <pre className="code" style={{ marginTop: 10, maxHeight: 380 }}>
                  {JSON.stringify(summary, null, 2)}
                </pre>
              ) : null}
              <p className="tiny faint" style={{ marginTop: 10 }}>
                Last activity {relativeTime(summary?.updated_at || summary?.pending_requested_at)} · served by{' '}
                <span className="mono">GET /tickets/{threadId}</span>
              </p>
            </div>
          </Card>
        </aside>
      </div>
        </>
      )}
    </div>
  )
}
