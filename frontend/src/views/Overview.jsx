import React, { useMemo } from 'react'
import Icon from '../components/icons.jsx'
import { Badge, Banner, Bars, Button, Card, CardHeader, Donut, EmptyState, Kpi, SkeletonRows, StatusBadge } from '../components/ui.jsx'
import { ApiLoading, ApiUnreachable, ApiWaking, RealEmpty } from '../components/ApiState.jsx'
import OpsMetrics from '../components/OpsMetrics.jsx'
import { compactAge, label, money, relativeTime, truncate } from '../lib/format.js'

const STATUS_COLORS = {
  resolved: 'var(--accent)',
  awaiting_approval: 'var(--warn)',
  escalated: 'var(--gate)',
  other: 'var(--line-strong)',
}

export default function Overview({ tickets, loading, error, slow, waitedSeconds, health, onOpenTicket, onNewTicket, onRefresh, onSeeQueue }) {
  const rows = tickets?.tickets || []
  // While the first request is in flight there is no honest count to show, so the
  // footnote says that instead of claiming an empty queue.
  const pendingFoot = loading && !tickets ? 'waiting for the API' : null

  const stats = useMemo(() => {
    const awaiting = rows.filter((row) => row.status === 'awaiting_approval')
    const resolved = rows.filter((row) => row.status === 'resolved')
    const escalated = rows.filter((row) => row.status === 'escalated')
    const staged = awaiting.reduce((sum, row) => sum + (Number(row.pending_amount) || 0), 0)
    const intents = new Map()
    for (const row of rows) {
      if (!row.intent) continue
      intents.set(row.intent, (intents.get(row.intent) || 0) + 1)
    }
    const intentBars = [...intents.entries()]
      .map(([name, value]) => ({ label: label(name), value }))
      .sort((a, b) => b.value - a.value)
      .slice(0, 6)
    return {
      awaiting: awaiting.sort((a, b) => String(a.pending_since || '').localeCompare(String(b.pending_since || ''))),
      resolved,
      escalated,
      staged,
      intentBars,
      total: rows.length,
    }
  }, [rows])

  const donut = [
    { label: 'Resolved', value: stats.resolved.length, color: STATUS_COLORS.resolved },
    { label: 'Awaiting decision', value: stats.awaiting.length, color: STATUS_COLORS.awaiting_approval },
    { label: 'Escalated', value: stats.escalated.length, color: STATUS_COLORS.escalated },
    {
      label: 'Other',
      value: Math.max(0, stats.total - stats.resolved.length - stats.awaiting.length - stats.escalated.length),
      color: STATUS_COLORS.other,
    },
  ].filter((segment) => segment.value > 0)

  return (
    <div className="page">
      <div className="page-intro">
        <h1>Operations overview</h1>
        <p>
          Every ticket the checkpointer holds, what the graph did with it, and the ones parked at the human gate right
          now. Counts are computed from the live ticket list, not a dashboard fixture.
        </p>
      </div>

      {/* The slot is reserved before /health answers, so the disclosure cannot
          push the page down when it arrives (that insert was the layout shift). */}
      {health && health.llm_enabled ? null : (
        <div className="banner-slot">
          {health ? (
            <Banner tone="warn" icon="alert">
              <strong>Deterministic stub mode.</strong> Triage runs the rules in{' '}
              <span className="mono">triage.py</span>, not a model: “{health.reason || 'no provider key set'}”. Intent
              and confidence are that path's real output. The graph, tools, memory and gate are the same ones a
              model-backed run uses.
            </Banner>
          ) : (
            <div className="banner banner-placeholder" aria-hidden="true" />
          )}
        </div>
      )}

      {!tickets && error ? (
        <ApiUnreachable what="the ticket service" error={error} onRetry={onRefresh} />
      ) : !tickets && slow ? (
        <ApiWaking what="the ticket service" elapsedSeconds={waitedSeconds} onRetry={onRefresh} />
      ) : !tickets ? (
        <ApiLoading />
      ) : stats.total === 0 ? (
        <RealEmpty
          title="The queue is empty"
          what="checkpointer"
          action={
            <Button variant="primary" icon="plus" onClick={onNewTicket}>
              Send the first ticket
            </Button>
          }
        >
          The service answered and holds no threads at all.
        </RealEmpty>
      ) : (
        <>
          <div className="grid-kpi">
            <Kpi
              label="Awaiting decision"
              value={stats.awaiting.length}
              tone="warn"
              icon="gate"
              loading={loading && !tickets}
              foot={pendingFoot || (stats.staged > 0 ? `${money(stats.staged)} staged, nothing executed` : 'nothing staged')}
            />
            <Kpi
              label="Tickets in queue"
              value={stats.total}
              icon="queue"
              loading={loading && !tickets}
              foot={pendingFoot || (rows[0] ? `last activity ${relativeTime(rows[0].updated_at)}` : 'no tickets yet')}
            />
            <Kpi
              label="Resolved"
              value={stats.resolved.length}
              tone="accent"
              icon="check"
              loading={loading && !tickets}
              foot={pendingFoot || (stats.total ? `${Math.round((stats.resolved.length / stats.total) * 100)}% of the queue` : '—')}
            />
            <Kpi
              label="Escalated"
              value={stats.escalated.length}
              tone="gate"
              icon="alert"
              loading={loading && !tickets}
              foot={pendingFoot || 'handed to a person'}
            />
          </div>

          <div className="grid-split">
            <Card>
              <CardHeader
                title="Needs your decision"
                subtitle="Parked at the approval gate, oldest first"
                icon="gate"
                actions={
                  stats.awaiting.length ? <Badge tone="warn">{stats.awaiting.length} waiting</Badge> : null
                }
              />
              <div className="card-body" style={{ paddingTop: 12 }}>
                {loading && !tickets ? (
                  <SkeletonRows rows={3} height={16} />
                ) : stats.awaiting.length ? (
                  <div className="activity">
                    {stats.awaiting.map((row) => (
                      <div className="activity-item" key={row.thread_id}>
                        <div className="activity-main">
                          <span className="activity-title">
                            <button
                              type="button"
                              className="truncate"
                              style={{ textAlign: 'left', color: 'var(--text)' }}
                              onClick={() => onOpenTicket(row.thread_id)}
                            >
                              {truncate(row.customer_message || row.last_message || 'No message recorded', 92)}
                            </button>
                          </span>
                          <span className="stat-line">
                            <span className="mono">{row.thread_id}</span>
                            <span>·</span>
                            <span>{label(row.pending_type)}</span>
                            <span className="mono">{row.pending_order_id || row.order_id || '—'}</span>
                            <span>·</span>
                            <span>waiting {compactAge(row.pending_since)}</span>
                            {row.overdue ? <Badge tone="danger">overdue</Badge> : null}
                          </span>
                        </div>
                        <div className="row" style={{ gap: 10 }}>
                          <span className="amount">{money(row.pending_amount, row.pending_currency)}</span>
                          <Button size="sm" variant="primary" iconRight="chevronRight" onClick={() => onOpenTicket(row.thread_id)}>
                            Review
                          </Button>
                        </div>
                      </div>
                    ))}
                  </div>
                ) : (
                  <EmptyState icon="check" title="Nothing is waiting on a person">
                    When the graph stages a refund, credit or cancellation it stops here until someone decides. The
                    queue is clear.
                  </EmptyState>
                )}
              </div>
            </Card>

            <Card>
              <CardHeader
                title="Status mix"
                subtitle={
                  !tickets
                    ? error
                      ? 'the service could not be reached'
                      : 'waiting for the service'
                    : `${stats.total} threads in the checkpointer`
                }
                icon="activity"
              />
              <div className="card-body" style={{ paddingTop: 12 }}>
                {loading && !tickets ? (
                  <SkeletonRows rows={3} height={16} />
                ) : stats.total ? (
                  <Donut segments={donut} centerValue={stats.total} centerLabel="Tickets by status" />
                ) : (
                  <EmptyState icon="layers" title="No tickets yet">
                    Create one to see the mix.
                  </EmptyState>
                )}
              </div>
            </Card>
          </div>

          <div className="grid-split">
            <Card>
              <CardHeader
                title="Recent activity"
                subtitle="Newest thread activity"
                icon="clock"
                actions={
                  <Button size="sm" variant="ghost" iconRight="chevronRight" onClick={onSeeQueue}>
                    Full queue
                  </Button>
                }
              />
              <div className="card-body" style={{ paddingTop: 8 }}>
                {loading && !tickets ? (
                  <SkeletonRows rows={4} height={14} />
                ) : rows.length ? (
                  <div className="activity">
                    {rows.slice(0, 6).map((row) => (
                      <div className="activity-item" key={row.thread_id}>
                        <div className="activity-main">
                          <span className="activity-title">
                            <StatusBadge status={row.status} />
                            <button
                              type="button"
                              className="truncate"
                              style={{ textAlign: 'left', color: 'var(--text-2)' }}
                              onClick={() => onOpenTicket(row.thread_id)}
                            >
                              {truncate(row.customer_message || row.last_message || 'No message recorded', 74)}
                            </button>
                          </span>
                          <span className="stat-line">
                            <span className="mono">{row.thread_id}</span>
                            {row.intent ? <span>· {label(row.intent)}</span> : null}
                            {row.tools_called?.length ? <span>· {row.tools_called.join(', ')}</span> : null}
                          </span>
                        </div>
                        <span className="tiny faint" style={{ whiteSpace: 'nowrap' }}>
                          {relativeTime(row.updated_at)}
                        </span>
                      </div>
                    ))}
                  </div>
                ) : (
                  <EmptyState
                    icon="ticket"
                    title="No tickets yet"
                    action={
                      <Button variant="primary" size="sm" icon="plus" onClick={onNewTicket} style={{ marginTop: 8 }}>
                        Send the first ticket
                      </Button>
                    }
                  >
                    This console has no stored threads on this deployment. Send one and the graph will run for real.
                  </EmptyState>
                )}
              </div>
            </Card>

            <Card>
              <CardHeader title="Intents seen" subtitle="From triage on every thread" icon="route" />
              <div className="card-body" style={{ paddingTop: 14 }}>
                {loading && !tickets ? (
                  <SkeletonRows rows={4} height={12} />
                ) : stats.intentBars.length ? (
                  <Bars data={stats.intentBars} emptyLabel="No intents recorded yet" />
                ) : (
                  <EmptyState icon="route" title="No intents yet">
                    Triage writes an intent on every turn. It appears here once a ticket has run.
                  </EmptyState>
                )}
              </div>
            </Card>
          </div>

          <OpsMetrics />

          <Card>
            <CardHeader
              title="Service"
              subtitle="What the console is talking to"
              icon="cpu"
              actions={
                <Button size="sm" variant="ghost" icon="refresh" onClick={onRefresh}>
                  Refresh
                </Button>
              }
            />
            <div className="card-body">
              <dl className="kv">
                <dt>API</dt>
                <dd className="mono tiny">
                  {health ? `${health.status} · v${health.version}` : 'checking…'}
                </dd>
                <dt>Triage</dt>
                <dd>
                  {health ? (
                    health.llm_enabled ? (
                      <Badge tone="accent">
                        <Icon name="zap" size={10} /> {health.provider}:{health.model}
                      </Badge>
                    ) : (
                      <Badge tone="warn">
                        <Icon name="alert" size={10} /> deterministic stub
                      </Badge>
                    )
                  ) : (
                    'checking…'
                  )}
                </dd>
                <dt>Checkpointer</dt>
                <dd className="mono tiny">{health?.checkpointer || '—'}</dd>
                <dt>Tools</dt>
                <dd className="tiny muted">{health?.tools?.join(', ') || '—'}</dd>
              </dl>
            </div>
          </Card>
        </>
      )}
    </div>
  )
}
