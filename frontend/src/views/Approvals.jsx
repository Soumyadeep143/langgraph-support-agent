import React from 'react'
import { api } from '../api.js'
import Icon from '../components/icons.jsx'
import { Badge, Button, Card, CardHeader, EmptyState, Kpi, SkeletonRows } from '../components/ui.jsx'
import { ApiUnreachable } from '../components/ApiState.jsx'
import { compactAge, money, truncate } from '../lib/format.js'
import { useAsync, usePolling } from '../lib/hooks.js'

/**
 * The approval queue: what is waiting on a person, oldest first.
 *
 * The inbox answers "what exists". This answers "what is blocking", and the
 * ordering is the point: sorted by how long each decision has waited, so a
 * ticket that has been parked for an hour cannot be hidden by newer ones
 * arriving above it. Every row is a thread the graph is genuinely suspended on,
 * read from GET /queue/approvals, not a list assembled in the browser.
 */
export default function Approvals({ onOpenTicket, onNewTicket }) {
  const queue = useAsync(() => api.approvalQueue({ limit: 50 }), [])
  usePolling(queue.reload, 20000, { enabled: !queue.loading })

  const rows = queue.data?.approvals || []
  const waiting = queue.data?.waiting ?? rows.length
  const overdue = queue.data?.overdue ?? 0
  const sla = queue.data?.sla_minutes

  return (
    <div className="page">
      <div className="page-intro">
        <h1>Approval queue</h1>
        <p>
          Every thread the graph has parked at the gate, longest wait first. Nothing here has executed: each row is a
          decision a person still has to make, read from <span className="mono">GET /queue/approvals</span>.
        </p>
      </div>

      <div className="kpi-grid">
        <Kpi label="Waiting on a person" value={queue.data ? waiting : '–'} icon="clock" loading={queue.loading && !queue.data} />
        <Kpi
          label="Past the SLA"
          value={queue.data ? overdue : '–'}
          tone={overdue ? 'danger' : ''}
          foot={sla ? `${sla} minute target` : null}
          icon="alert"
          loading={queue.loading && !queue.data}
        />
        <Kpi
          label="Longest wait"
          value={rows[0] ? compactAge(rows[0].pending_since) : '–'}
          foot={
            !queue.data
              ? 'reading the queue'
              : rows[0]
                ? rows[0].thread_id
                : 'nothing waiting'
          }
          icon="gate"
          loading={queue.loading && !queue.data}
        />
      </div>

      {queue.error ? (
        <Card>
          <div className="card-body">
            <ApiUnreachable what="the approval queue" error={queue.error} onRetry={queue.reload} />
          </div>
        </Card>
      ) : (
        <Card>
          <CardHeader
            title="Decisions waiting"
            subtitle={queue.data ? `${waiting} waiting · ${overdue} past the SLA` : 'Reading the queue…'}
            icon="check"
            actions={
              <Button size="sm" variant="ghost" icon="refresh" onClick={queue.reload}>
                Refresh
              </Button>
            }
          />
          {queue.loading && !queue.data ? (
            <div className="card-body" aria-busy="true">
              <p className="tiny faint" style={{ marginBottom: 10 }}>
                Reading what is waiting from the service…
              </p>
              <SkeletonRows rows={4} height={20} />
            </div>
          ) : !rows.length ? (
            <div className="card-body">
              <EmptyState
                icon="check"
                title="Nothing is waiting on a person"
                action={
                  <Button variant="primary" icon="plus" onClick={onNewTicket}>
                    Send a ticket that needs a decision
                  </Button>
                }
              >
                A refund, credit or cancellation parks here until someone decides it. The queue is empty, so no money is
                sitting behind an unanswered approval.
              </EmptyState>
            </div>
          ) : (
            <div className="table-wrap">
              <table className="table">
                <caption className="sr-only">Approvals waiting on a person, longest wait first</caption>
                <thead>
                  <tr>
                    <th scope="col">Thread</th>
                    <th scope="col">Staged action</th>
                    <th scope="col" className="num">
                      Amount
                    </th>
                    <th scope="col">Waiting</th>
                    <th scope="col">Owner</th>
                    <th scope="col">
                      <span className="sr-only">Open</span>
                    </th>
                  </tr>
                </thead>
                <tbody>
                  {rows.map((row) => (
                    <tr
                      key={row.thread_id}
                      className="is-clickable"
                      onClick={() => onOpenTicket(row.thread_id)}
                      tabIndex={0}
                      onKeyDown={(event) => {
                        if (event.key === 'Enter' || event.key === ' ') {
                          event.preventDefault()
                          onOpenTicket(row.thread_id)
                        }
                      }}
                    >
                      <td>
                        <div className="stack" style={{ gap: 2 }}>
                          <span className="mono tiny">{row.thread_id}</span>
                          <span className="tiny faint truncate" style={{ maxWidth: 320 }}>
                            {truncate(row.customer_message || row.last_message || 'No message recorded', 70)}
                          </span>
                        </div>
                      </td>
                      <td>
                        <Badge tone="gate">
                          {row.pending_type ? row.pending_type.replace(/_/g, ' ') : 'not in the row'}
                        </Badge>
                        {row.pending_order_id ? <span className="tiny mono"> {row.pending_order_id}</span> : null}
                      </td>
                      <td className="num mono">
                        {/* A missing amount is not zero: say so rather than print one. */}
                        {row.pending_amount == null ? '—' : money(row.pending_amount, row.pending_currency)}
                      </td>
                      <td>
                        <div className="stack" style={{ gap: 2 }}>
                          <span>{compactAge(row.pending_since)}</span>
                          {row.overdue ? <Badge tone="danger">past SLA</Badge> : null}
                        </div>
                      </td>
                      <td>
                        <div className="stack" style={{ gap: 2 }}>
                          <span className="tiny">{row.assignee || 'unassigned'}</span>
                          <span className="tiny faint">{row.priority || 'normal'} priority</span>
                        </div>
                      </td>
                      <td>
                        <Icon name="chevronRight" size={15} className="faint" />
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
          <p className="tiny faint" style={{ padding: '0 var(--sp-4) var(--sp-3)' }}>
            The console re-reads this every 20 seconds while the tab is open and in use. Each row is read from the
            service on that read, so a decision taken elsewhere disappears from here.
          </p>
        </Card>
      )}
    </div>
  )
}
