import React, { useEffect, useMemo, useState } from 'react'
import { api } from '../api.js'
import Icon from '../components/icons.jsx'
import CaseControls from '../components/CaseControls.jsx'
import { Badge, Button, Card, CardHeader, EmptyState, SkeletonRows, StatusBadge } from '../components/ui.jsx'
import { ApiUnreachable, ApiWaking, RealEmpty } from '../components/ApiState.jsx'
import { compactAge, label, money, relativeTime, truncate } from '../lib/format.js'
import { useAsync, useElapsed, useMediaQuery, usePolling, useSlow } from '../lib/hooks.js'

const STATUS_TABS = [
  { key: '', label: 'All' },
  { key: 'awaiting_approval', label: 'Awaiting decision' },
  { key: 'resolved', label: 'Resolved' },
  { key: 'escalated', label: 'Escalated' },
]

const PRIORITY_TABS = ['urgent', 'high', 'normal', 'low']

const SORTS = [
  { key: 'updated', label: 'Newest activity' },
  { key: 'priority', label: 'Priority' },
  { key: 'age', label: 'Longest wait' },
]

/**
 * The inbox.
 *
 * Filtering, searching and sorting run on the service (GET /tickets), not over a
 * page of rows in the browser, so a filter applies to the whole queue instead of
 * whichever sixty threads happened to arrive in the last poll. The counts beside
 * each filter come from the same response's facets, which are counted over the
 * unfiltered queue, so choosing one filter does not make the others look empty.
 */
export default function Queue({ onOpenTicket, onNewTicket, notify, operator, canEdit = true }) {
  const [status, setStatus] = useState('')
  const [priority, setPriority] = useState('')
  const [assignee, setAssignee] = useState('')
  const [sort, setSort] = useState('updated')
  const [query, setQuery] = useState('')
  const [needle, setNeedle] = useState('')
  const wide = useMediaQuery('(min-width: 900px)')

  // Typing should not fire a request per keystroke.
  useEffect(() => {
    const timer = setTimeout(() => setNeedle(query.trim()), 250)
    return () => clearTimeout(timer)
  }, [query])

  const inbox = useAsync(
    () =>
      api.inbox({
        limit: 200,
        status: status || null,
        priority: priority || null,
        assignee: assignee || null,
        q: needle || null,
        sort,
      }),
    [status, priority, assignee, needle, sort],
  )
  // Never poll on top of a read that is still in flight. A 5-second read under a
  // 25-second timer is fine; a 35-second read under the same timer piles requests
  // onto one instance until every page looks dead.
  usePolling(inbox.reload, 25000, { enabled: !inbox.loading })

  const rows = inbox.data?.tickets || []
  const facets = inbox.data?.facets || null
  const slow = useSlow(inbox.loading && !inbox.data)
  const waited = useElapsed(inbox.loading && !inbox.data)
  const filtersActive = Boolean(status || priority || assignee || needle)

  const assigneeChips = useMemo(() => {
    const counts = facets?.by_assignee || {}
    return Object.entries(counts)
      .filter(([name]) => name && name !== 'unassigned')
      .sort((a, b) => b[1] - a[1])
      .slice(0, 5)
  }, [facets])

  const clearFilters = () => {
    setStatus('')
    setPriority('')
    setAssignee('')
    setQuery('')
    setNeedle('')
  }

  const statusCount = (key) => {
    if (!facets) return null
    if (!key) return facets.total
    return facets.by_status?.[key] ?? 0
  }

  return (
    <div className="page">
      <div className="page-intro">
        <h1>Ticket queue</h1>
        <p>
          One row per thread in the checkpointer. Filters, search and sort run on the service, so they cover the whole
          queue rather than the rows already on screen. The counts beside each filter are the unfiltered totals from{' '}
          <span className="mono">GET /tickets</span>.
        </p>
      </div>

      <Card>
        <CardHeader
          title="Threads"
          subtitle={
            inbox.loading && !inbox.data
              ? `Reading the queue…${waited ? ` ${waited}s` : ''}`
              : inbox.loading
                ? `Refreshing · ${facets?.total ?? rows.length} in the queue`
                : `${inbox.data?.matched ?? rows.length} match${(inbox.data?.matched ?? rows.length) === 1 ? '' : 'es'} · ${facets?.total ?? rows.length} in the queue`
          }
          icon="queue"
          actions={
            <>
              <Button size="sm" variant="ghost" icon="refresh" onClick={inbox.reload} aria-label="Refresh queue">
                Refresh
              </Button>
              <Button size="sm" variant="primary" icon="plus" onClick={onNewTicket}>
                New ticket
              </Button>
            </>
          }
        />
        <div className="card-body" style={{ paddingBottom: 0 }}>
          <div className="toolbar" style={{ marginBottom: 10 }}>
            <div className="search-field">
              <Icon name="search" size={15} />
              <input
                className="input"
                type="search"
                placeholder="Search thread, message, order, assignee…"
                value={query}
                onChange={(event) => setQuery(event.target.value)}
                aria-label="Search tickets"
              />
            </div>
            <label className="field-inline">
              <span className="sr-only">Sort the queue</span>
              <select
                className="input input-sm"
                value={sort}
                onChange={(event) => setSort(event.target.value)}
                aria-label="Sort the queue"
              >
                {SORTS.map((item) => (
                  <option key={item.key} value={item.key}>
                    {item.label}
                  </option>
                ))}
              </select>
            </label>
          </div>

          <div className="tabs" role="tablist" aria-label="Filter by status">
            {STATUS_TABS.map((item) => (
              <button
                key={item.key || 'all'}
                type="button"
                role="tab"
                className="tab"
                aria-selected={status === item.key}
                onClick={() => setStatus(item.key)}
              >
                {item.label}
                {statusCount(item.key) != null ? <span className="tab-count">{statusCount(item.key)}</span> : null}
              </button>
            ))}
          </div>

          <div className="filter-row" aria-label="Filter by priority and owner">
            <span className="filter-label">Priority</span>
            {PRIORITY_TABS.map((value) => (
              <button
                key={value}
                type="button"
                className="chip-toggle"
                aria-pressed={priority === value}
                onClick={() => setPriority(priority === value ? '' : value)}
              >
                {label(value)}
                {facets?.by_priority?.[value] != null ? (
                  <span className="chip-count">{facets.by_priority[value]}</span>
                ) : null}
              </button>
            ))}
            <span className="filter-label">Owner</span>
            <button
              type="button"
              className="chip-toggle"
              aria-pressed={assignee === 'unassigned'}
              onClick={() => setAssignee(assignee === 'unassigned' ? '' : 'unassigned')}
            >
              Unassigned
              {facets?.by_assignee?.unassigned != null ? (
                <span className="chip-count">{facets.by_assignee.unassigned}</span>
              ) : null}
            </button>
            {assigneeChips.map(([name, count]) => (
              <button
                key={name}
                type="button"
                className="chip-toggle"
                aria-pressed={assignee === name}
                onClick={() => setAssignee(assignee === name ? '' : name)}
              >
                {name}
                <span className="chip-count">{count}</span>
              </button>
            ))}
            {filtersActive ? (
              <button type="button" className="link-button" onClick={clearFilters}>
                Clear filters
              </button>
            ) : null}
          </div>
        </div>

        {!inbox.data && inbox.error ? (
          <div className="card-body">
            <ApiUnreachable what="the ticket service" error={inbox.error} onRetry={inbox.reload} />
          </div>
        ) : !inbox.data && slow ? (
          <div className="card-body">
            <ApiWaking what="the ticket service" elapsedSeconds={waited} onRetry={inbox.reload} />
          </div>
        ) : !inbox.data ? (
          <div className="card-body" aria-busy="true">
            {/* Say what is being read and how long it has been, because a bare
                skeleton cannot be told apart from a page that has died. */}
            <p className="tiny faint" style={{ marginBottom: 10 }}>
              Reading the queue from the service… {waited > 0 ? `${waited}s` : ''}
              {waited >= 8 ? ' It is slow right now; this usually means the API is busy rather than broken.' : ''}
            </p>
            <SkeletonRows rows={5} height={18} />
          </div>
        ) : !rows.length && !filtersActive ? (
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
        ) : !rows.length ? (
          <EmptyState icon="search" title="No tickets match">
            Nothing matches the current filters
            {needle ? ` or “${needle}”` : ''}. Clear them to see the whole queue again.
          </EmptyState>
        ) : wide ? (
          <div className="table-wrap">
            <table className="table">
              <caption className="sr-only">Tickets, with the filters and sort applied on the service</caption>
              <thead>
                <tr>
                  <th scope="col">Thread</th>
                  <th scope="col">Last message</th>
                  <th scope="col">Status</th>
                  <th scope="col">Case</th>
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
                        {row.intent ? <Badge tone="info">{label(row.intent)}</Badge> : null}
                      </div>
                    </td>
                    <td style={{ maxWidth: 320 }}>
                      <div className="stack" style={{ gap: 2 }}>
                        <span className="truncate" style={{ maxWidth: 320 }}>
                          {truncate(row.customer_message || row.last_message || 'No message recorded', 72)}
                        </span>
                        <span className="tiny faint mono">
                          {row.pending_order_id || row.order_id || 'no order'}
                          {row.tools_called?.length ? ` · ${row.tools_called.join(', ')}` : ''}
                          {row.comments ? ` · ${row.comments} comment${row.comments === 1 ? '' : 's'}` : ''}
                        </span>
                      </div>
                    </td>
                    <td>
                      <div className="stack" style={{ gap: 4 }}>
                        <StatusBadge status={row.status} />
                        {row.status === 'awaiting_approval' && row.pending_amount != null ? (
                          <span className="tiny mono" style={{ color: 'var(--warn)' }}>
                            {money(row.pending_amount, row.pending_currency)} staged
                          </span>
                        ) : null}
                        {row.overdue ? <Badge tone="danger">overdue {compactAge(row.pending_since)}</Badge> : null}
                        {row.tool_failures ? (
                          <Badge tone="danger" title="A tool call failed on this thread; the ticket page shows which">
                            {row.tool_failures} tool {row.tool_failures === 1 ? 'failure' : 'failures'}
                          </Badge>
                        ) : null}
                      </div>
                    </td>
                    <td>
                      <CaseControls
                        threadId={row.thread_id}
                        caseRow={row}
                        canEdit={canEdit}
                        operatorName={operator}
                        notify={notify}
                        onChanged={inbox.reload}
                        compact
                      />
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
            {rows.map((row) => (
              <div className="queue-card is-static" key={row.thread_id}>
                <button type="button" className="queue-card-main" onClick={() => onOpenTicket(row.thread_id)}>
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
                <CaseControls
                  threadId={row.thread_id}
                  caseRow={row}
                  canEdit={canEdit}
                  operatorName={operator}
                  notify={notify}
                  onChanged={inbox.reload}
                  compact
                />
              </div>
            ))}
          </div>
        )}
      </Card>
    </div>
  )
}
