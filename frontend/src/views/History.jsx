import React, { useCallback, useEffect, useState } from 'react'
import { api } from '../api.js'
import Icon from '../components/icons.jsx'
import { StatusBadge } from '../components/TurnResult.jsx'
import { Badge, Card, CardHeader, EmptyState, ErrorState, Skeleton } from '../components/ui.jsx'
import { label, relativeTime, truncate } from '../lib/format.js'

// The API keeps thread state in the checkpointer but has no "list threads"
// endpoint, so the console keeps the ids it has seen in this browser and reads
// each thread's live state from the API. Nothing here is cached state pretending
// to be the server's: every row is refreshed from GET /tickets/{id}.
export default function History({ onOpen, refreshKey, notify }) {
  const [entries, setEntries] = useState([])
  const [rows, setRows] = useState([])
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState(null)

  const readStore = useCallback(() => {
    try {
      const raw = window.localStorage.getItem('support.threads')
      return raw ? JSON.parse(raw) : []
    } catch {
      return []
    }
  }, [])

  const writeStore = useCallback((next) => {
    window.localStorage.setItem('support.threads', JSON.stringify(next.slice(0, 25)))
  }, [])

  const refresh = useCallback(async () => {
    const stored = readStore()
    setEntries(stored)
    if (!stored.length) {
      setRows([])
      setLoading(false)
      setError(null)
      return
    }
    setLoading(true)
    setError(null)
    const results = await Promise.all(stored.map(async (entry) => {
      try {
        const summary = await api.ticket(entry.thread_id)
        return {
          ...entry,
          found: true,
          status: summary.status || (summary.pending_action ? 'awaiting_approval' : 'resolved'),
          intent: summary.intent,
          turn: summary.turn,
          order_id: summary.order_id,
          pending: summary.pending_action,
          approval: summary.approval,
          last: (summary.history || []).slice(-1)[0]?.content || entry.last,
        }
      } catch (err) {
        return { ...entry, found: false, error: err.message, status: 'missing' }
      }
    }))
    setRows(results)
    setLoading(false)
  }, [readStore])

  useEffect(() => { refresh() }, [refresh, refreshKey])

  const remove = (threadId) => {
    const next = readStore().filter((entry) => entry.thread_id !== threadId)
    writeStore(next)
    setEntries(next)
    setRows((previous) => previous.filter((row) => row.thread_id !== threadId))
    notify('Removed from this browser’s list. The thread still exists on the server.', 'success')
  }

  const clearAll = () => {
    writeStore([])
    setEntries([])
    setRows([])
    notify('Local list cleared. Server threads were not touched.', 'success')
  }

  return (
    <Card>
      <CardHeader
        title="Ticket history"
        subtitle="Threads this browser has opened, with their live state from the API"
        icon="clock"
        actions={
          <>
            <button type="button" className="btn btn-ghost btn-sm" onClick={refresh}>
              <Icon name="refresh" size={12} /> Refresh
            </button>
            {entries.length ? (
              <button type="button" className="btn btn-sm btn-danger" onClick={clearAll}>
                <Icon name="trash" size={12} /> Clear list
              </button>
            ) : null}
          </>
        }
      />
      {loading ? (
        <div className="card-body stack" style={{ gap: 12 }}>
          {[0, 1, 2].map((key) => <Skeleton key={key} height={18} />)}
        </div>
      ) : error ? (
        <ErrorState title="Could not read the history" message={error.message} onRetry={refresh} />
      ) : rows.length ? (
        <div className="table-wrap">
          <table className="table">
            <thead>
              <tr>
                <th>Thread</th>
                <th>Last message</th>
                <th>Intent</th>
                <th>Status</th>
                <th className="num">Turn</th>
                <th>Seen</th>
                <th />
              </tr>
            </thead>
            <tbody>
              {rows.map((row) => (
                <tr key={row.thread_id} className={row.found ? 'clickable' : ''} onClick={() => row.found && onOpen(row.thread_id)}>
                  <td><span className="mono tiny">{row.thread_id}</span></td>
                  <td><div className="cell-title"><strong>{truncate(row.last || '—', 70)}</strong>
                    {row.order_id ? <span className="mono">{row.order_id}</span> : null}</div></td>
                  <td>{row.intent ? <Badge tone="info">{label(row.intent)}</Badge> : <span className="faint tiny">—</span>}</td>
                  <td>
                    {row.found ? <StatusBadge status={row.status} /> : <Badge tone="danger">not found on server</Badge>}
                  </td>
                  <td className="num">{row.turn ?? '–'}</td>
                  <td className="tiny faint">{relativeTime(row.updated_at)}</td>
                  <td>
                    <button
                      type="button"
                      className="btn btn-ghost btn-sm"
                      onClick={(event) => { event.stopPropagation(); remove(row.thread_id) }}
                      aria-label="Remove from list"
                    >
                      <Icon name="trash" size={12} />
                    </button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ) : (
        <EmptyState icon="clock" title="No tickets yet">
          Send a ticket from the workspace and it will be listed here. The API stores thread state in the
          checkpointer; this list only remembers the ids this browser has used.
        </EmptyState>
      )}
    </Card>
  )
}
