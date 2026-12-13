import React, { useMemo, useState } from 'react'
import Icon from '../components/icons.jsx'
import { Badge, Button, Card, CardHeader, EmptyState, SkeletonRows, StatusBadge } from '../components/ui.jsx'
import { ApiUnreachable, ApiWaking, RealEmpty } from '../components/ApiState.jsx'
import { compactAge, label, money, relativeTime, truncate } from '../lib/format.js'
import { useMediaQuery } from '../lib/hooks.js'

const FILTERS = [
  { key: 'all', label: 'All' },
  { key: 'awaiting_approval', label: 'Awaiting decision' },
  { key: 'resolved', label: 'Resolved' },
  { key: 'escalated', label: 'Escalated' },
]

export default function Queue({ tickets, loading, error, slow, waitedSeconds, onOpenTicket, onNewTicket, onRefresh }) {
  const [filter, setFilter] = useState('all')
  const [query, setQuery] = useState('')
  const wide = useMediaQuery('(min-width: 900px)')
  const rows = tickets?.tickets || []

  const counts = useMemo(() => {
    const base = { all: rows.length, awaiting_approval: 0, resolved: 0, escalated: 0 }
    for (const row of rows) {
      if (base[row.status] != null) base[row.status] += 1
    }
    return base
  }, [rows])

  const filtered = useMemo(() => {
    const needle = query.trim().toLowerCase()
    return rows.filter((row) => {
      if (filter !== 'all' && row.status !== filter) return false
      if (!needle) return true
      return [row.thread_id, row.last_message, row.order_id, row.pending_order_id, row.intent, row.customer_id]
        .filter(Boolean)
        .some((value) => String(value).toLowerCase().includes(needle))
    })
  }, [rows, filter, query])

  return (
    <div className="page">
      <div className="page-intro">
        <h1>Ticket queue</h1>
        <p>
          One row per thread in the checkpointer. Search matches the thread id, the last message, the order and the
          intent. Filters run over the live list from <span className="mono">GET /tickets</span>.
        </p>
      </div>

      <Card>
        <CardHeader
          title="Threads"
          subtitle={loading ? 'Loading…' : `${filtered.length} of ${rows.length} shown`}
          icon="queue"
          actions={
            <>
              <Button size="sm" variant="ghost" icon="refresh" onClick={onRefresh} aria-label="Refresh queue">
                Refresh
              </Button>
              <Button size="sm" variant="primary" icon="plus" onClick={onNewTicket}>
                New ticket
              </Button>
            </>
          }
        />
        <div className="card-body" style={{ paddingBottom: 0 }}>
          <div className="toolbar" style={{ marginBottom: 12 }}>
            <div className="search-field">
              <Icon name="search" size={15} />
              <input
                className="input"
                type="search"
                placeholder="Search thread, message, order…"
                value={query}
                onChange={(event) => setQuery(event.target.value)}
                aria-label="Search tickets"
              />
            </div>
            <div className="tabs" role="tablist" aria-label="Filter by status">
              {FILTERS.map((item) => (
                <button
                  key={item.key}
                  type="button"
                  role="tab"
                  className="tab"
                  aria-selected={filter === item.key}
                  onClick={() => setFilter(item.key)}
                >
                  {item.label}
                  <span className="tab-count">{counts[item.key] ?? 0}</span>
                </button>
              ))}
            </div>
          </div>
        </div>

        {!tickets && error ? (
          <div className="card-body">
            <ApiUnreachable what="the ticket service" error={error} onRetry={onRefresh} />
          </div>
        ) : !tickets && slow ? (
          <div className="card-body">
            <ApiWaking what="the ticket service" elapsedSeconds={waitedSeconds} onRetry={onRefresh} />
          </div>
        ) : !tickets ? (
          <div className="card-body" aria-busy="true">
            <p className="tiny faint" style={{ marginBottom: 10 }}>
              Reading the service…
            </p>
            <SkeletonRows rows={5} height={18} />
          </div>
        ) : !rows.length ? (
          <div className="card-body">
            <RealEmpty
              title="No tickets on this deployment"
              what="checkpointer"
              action={
                <Button variant="primary" icon="plus" onClick={onNewTicket}>
                  Send the first ticket
                </Button>
              }
            >
              A ticket you send here runs the real graph: triage, tools, and the approval gate when money would move.
            </RealEmpty>
          </div>
        ) : !filtered.length ? (
          <EmptyState icon="search" title="No tickets match">
            Nothing matches “{query}”{filter !== 'all' ? ` with status ${label(filter)}` : ''}. Clear the search or pick
            another filter.
          </EmptyState>
        ) : wide ? (
          <div className="table-wrap">
            <table className="table">
              <caption className="sr-only">Tickets, newest activity first</caption>
              <thead>
                <tr>
                  <th scope="col">Thread</th>
                  <th scope="col">Last message</th>
                  <th scope="col">Intent</th>
                  <th scope="col">Status</th>
                  <th scope="col" className="num">
                    Turn
                  </th>
                  <th scope="col">Updated</th>
                  <th scope="col">
                    <span className="sr-only">Open</span>
                  </th>
                </tr>
              </thead>
              <tbody>
                {filtered.map((row) => (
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
                      <span className="mono tiny">{row.thread_id}</span>
                    </td>
                    <td style={{ maxWidth: 340 }}>
                      <div className="stack" style={{ gap: 2 }}>
                        <span className="truncate" style={{ maxWidth: 340 }}>
                          {truncate(row.customer_message || row.last_message || 'No message recorded', 78)}
                        </span>
                        <span className="tiny faint mono">
                          {row.pending_order_id || row.order_id || 'no order'}
                          {row.tools_called?.length ? ` · ${row.tools_called.join(', ')}` : ''}
                        </span>
                      </div>
                    </td>
                    <td>{row.intent ? <Badge tone="info">{label(row.intent)}</Badge> : <span className="faint">—</span>}</td>
                    <td>
                      <div className="stack" style={{ gap: 4 }}>
                        <StatusBadge status={row.status} />
                        {row.status === 'awaiting_approval' && row.pending_amount != null ? (
                          <span className="tiny mono" style={{ color: 'var(--warn)' }}>
                            {money(row.pending_amount, row.pending_currency)} staged
                          </span>
                        ) : null}
                        {row.overdue ? <Badge tone="danger">overdue {compactAge(row.pending_since)}</Badge> : null}
                      </div>
                    </td>
                    <td className="num">{row.turn ?? '–'}</td>
                    <td className="tiny faint" style={{ whiteSpace: 'nowrap' }}>
                      {relativeTime(row.updated_at)}
                    </td>
                    <td>
                      <Icon name="chevronRight" size={15} className="faint" />
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        ) : (
          <div className="queue-list">
            {filtered.map((row) => (
              <button type="button" className="queue-card" key={row.thread_id} onClick={() => onOpenTicket(row.thread_id)}>
                <span className="spread" style={{ gap: 8 }}>
                  <span className="mono tiny faint">{row.thread_id}</span>
                  <StatusBadge status={row.status} />
                </span>
                <span className="clamp-2" style={{ textAlign: 'left' }}>
                  {row.customer_message || row.last_message || 'No message recorded'}
                </span>
                <span className="stat-line">
                  {row.intent ? <Badge tone="info">{label(row.intent)}</Badge> : null}
                  <span className="mono">{row.pending_order_id || row.order_id || 'no order'}</span>
                  {row.status === 'awaiting_approval' && row.pending_amount != null ? (
                    <span className="mono" style={{ color: 'var(--warn)' }}>
                      {money(row.pending_amount, row.pending_currency)} staged · {compactAge(row.pending_since)}
                      {row.overdue ? ' · overdue' : ''}
                    </span>
                  ) : (
                    <span>{relativeTime(row.updated_at)}</span>
                  )}
                </span>
              </button>
            ))}
          </div>
        )}
      </Card>
    </div>
  )
}
