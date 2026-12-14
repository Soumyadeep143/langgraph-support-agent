import React from 'react'
import { api } from '../api.js'
import { Badge, Bars, Card, CardHeader, EmptyState, Kpi, SkeletonRows } from './ui.jsx'
import { duration, label, percent, shortDateTime } from '../lib/format.js'
import { useAsync, usePolling } from '../lib/hooks.js'

/**
 * Operational numbers, each one counted from a record the service wrote.
 *
 * Thread counts come from the checkpointer, decision counts from the audit log,
 * tool outcomes from the calls the graph recorded. The payload states its own
 * window, and that window is printed here: a number from the newest 200 threads
 * is not a lifetime total and must not read like one.
 */
export default function OpsMetrics() {
  const metrics = useAsync(() => api.metrics(), [])
  usePolling(metrics.reload, 45000, { enabled: !metrics.loading })
  const data = metrics.data

  const median = data?.approvals?.median_wait_seconds
  const slowest = data?.approvals?.slowest_wait_seconds
  const tools = data?.tools
  const failureRate = tools?.calls ? (tools.failures / tools.calls) * 100 : 0

  return (
    <Card>
      <CardHeader
        title="Operational metrics"
        subtitle={data ? `counted at ${shortDateTime(data.generated_at)}` : 'Reading the service…'}
        icon="activity"
      />
      {!data ? (
        <div className="card-body" aria-busy="true">
          <SkeletonRows rows={4} height={18} />
        </div>
      ) : (
        <div className="card-body" style={{ display: 'flex', flexDirection: 'column', gap: 'var(--sp-4)' }}>
          <div className="grid-kpi">
            <Kpi label="Decisions recorded" value={data.approvals.decided} foot="audit rows" icon="check" />
            <Kpi
              label="Median wait"
              value={median == null ? '–' : duration(median * 1000)}
              foot={slowest == null ? 'no decision timed yet' : `slowest ${duration(slowest * 1000)}`}
              icon="clock"
            />
            <Kpi
              label="Tool failures"
              value={tools.failures}
              foot={`${tools.calls} calls · ${percent(failureRate)} failed`}
              tone={tools.failures ? 'danger' : ''}
              icon="database"
            />
            <Kpi label="Human comments" value={data.comments} foot="on cases" icon="queue" />
          </div>

          <div className="detail-grid" style={{ gridTemplateColumns: 'minmax(0, 1fr)' }}>
            <div className="stack" style={{ gap: 'var(--sp-4)' }}>
              <div>
                <p className="label">Threads by status</p>
                <Bars
                  data={Object.entries(data.threads.by_status || {}).map(([name, value]) => ({
                    label: label(name),
                    value,
                  }))}
                  emptyLabel="No threads yet"
                />
              </div>
              <div>
                <p className="label">Tool outcomes, this window</p>
                {tools.by_tool.length ? (
                  <div className="table-wrap">
                    <table className="table">
                      <caption className="sr-only">Tool calls, failures and retries recorded on the queue</caption>
                      <thead>
                        <tr>
                          <th scope="col">Tool</th>
                          <th scope="col" className="num">
                            Calls
                          </th>
                          <th scope="col" className="num">
                            Failed
                          </th>
                          <th scope="col" className="num">
                            Retried
                          </th>
                        </tr>
                      </thead>
                      <tbody>
                        {tools.by_tool.map((row) => (
                          <tr key={row.name}>
                            <td className="mono tiny">{row.name}</td>
                            <td className="num">{row.calls}</td>
                            <td className="num">
                              {row.failures ? <Badge tone="danger">{row.failures}</Badge> : 0}
                            </td>
                            <td className="num">{row.retried}</td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                ) : (
                  <p className="tiny faint">No tool has run in this window.</p>
                )}
              </div>
              <div>
                <p className="label">Cases by owner</p>
                {data.by_assignee?.length ? (
                  <div className="table-wrap">
                    <table className="table">
                      <caption className="sr-only">Cases grouped by the person who owns them</caption>
                      <thead>
                        <tr>
                          <th scope="col">Owner</th>
                          <th scope="col" className="num">
                            Cases
                          </th>
                          <th scope="col" className="num">
                            Waiting
                          </th>
                          <th scope="col" className="num">
                            Resolved
                          </th>
                          <th scope="col" className="num">
                            Overdue
                          </th>
                        </tr>
                      </thead>
                      <tbody>
                        {data.by_assignee.map((row) => (
                          <tr key={row.assignee}>
                            <td className="tiny">{row.assignee}</td>
                            <td className="num">{row.cases}</td>
                            <td className="num">{row.awaiting_approval}</td>
                            <td className="num">{row.resolved}</td>
                            <td className="num">
                              {row.overdue ? <Badge tone="danger">{row.overdue}</Badge> : 0}
                            </td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                ) : (
                  <p className="tiny faint">No cases in this window.</p>
                )}
              </div>
              <div>
                <p className="label">Decisions by operator</p>
                {data.decisions_by_operator.length ? (
                  <div className="stack" style={{ gap: 6 }}>
                    {data.decisions_by_operator.map((row) => (
                      <div className="spread" key={row.operator}>
                        <span className="tiny">{row.operator}</span>
                        <span className="tiny mono">
                          {row.decisions} · {row.approved} approved · {row.rejected} rejected
                        </span>
                      </div>
                    ))}
                  </div>
                ) : (
                  <EmptyState icon="check" title="No decision has been recorded yet">
                    Every approval and rejection is written to the audit log before the response leaves the API. Nothing
                    has been decided on this deployment.
                  </EmptyState>
                )}
              </div>
            </div>
          </div>

          <p className="tiny faint" style={{ margin: 0 }}>
            Window: {data.window}. Overdue counts use the {data.approvals.sla_minutes} minute approval target.
          </p>
        </div>
      )}
    </Card>
  )
}
