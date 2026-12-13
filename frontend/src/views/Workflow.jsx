import React, { useCallback, useEffect, useMemo, useState } from 'react'
import { api } from '../api.js'
import Icon from '../components/icons.jsx'
import WorkflowGraph from '../components/WorkflowGraph.jsx'
import { RunRibbon, TraceTimeline } from '../components/TraceTimeline.jsx'
import { Badge, Banner, Button, Card, CardHeader, EmptyState, KeyValue, SkeletonRows, StatusBadge } from '../components/ui.jsx'
import { duration, label, relativeTime, truncate } from '../lib/format.js'

export default function Workflow({ spec, tickets, onOpenTicket }) {
  const rows = tickets?.tickets || []
  const [threadId, setThreadId] = useState('')
  const [run, setRun] = useState(null)
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState(null)
  const [selected, setSelected] = useState(null)

  const load = useCallback(async (id) => {
    if (!id) {
      setRun(null)
      return
    }
    setLoading(true)
    setError(null)
    try {
      setRun(await api.ticket(id))
    } catch (err) {
      setError(err)
      setRun(null)
    } finally {
      setLoading(false)
    }
  }, [])

  useEffect(() => {
    load(threadId)
  }, [threadId, load])

  const sequence = run?.trace || []
  const nodeEvents = run?.node_events || []
  const timings = useMemo(() => {
    const map = {}
    for (const event of nodeEvents) map[event.node] = event.duration_ms
    return map
  }, [nodeEvents])

  const selectedNode = spec?.nodes?.find((node) => node.id === selected)
  const inbound = (spec?.edges || []).filter((edge) => edge.target === selected)
  const outbound = (spec?.edges || []).filter((edge) => edge.source === selected)
  const branchSources = new Set((spec?.edges || []).filter((edge) => edge.branch).map((edge) => edge.source))

  return (
    <div className="page">
      <div className="page-intro">
        <h1>Workflow</h1>
        <p>
          The graph the service is running, read from <span className="mono">GET /graph</span> rather than drawn by
          hand. Overlay any thread to see the exact path its last turn took, node by node, with the time each node
          spent.
        </p>
      </div>

      {spec ? (
        <div className="grid-kpi">
          <Card className="card-tight">
            <div className="card-body">
              <span className="kpi-label">Nodes</span>
              <span className="kpi-value" style={{ fontSize: 'var(--fs-24)' }}>
                {spec.nodes.length}
              </span>
              <span className="kpi-foot">one entry, nine process steps</span>
            </div>
          </Card>
          <Card className="card-tight">
            <div className="card-body">
              <span className="kpi-label">Edges</span>
              <span className="kpi-value" style={{ fontSize: 'var(--fs-24)' }}>
                {spec.edges.length}
              </span>
              <span className="kpi-foot">{spec.edges.filter((edge) => edge.branch).length} from a branch</span>
            </div>
          </Card>
          <Card className="card-tight">
            <div className="card-body">
              <span className="kpi-label">Conditional sources</span>
              <span className="kpi-value" style={{ fontSize: 'var(--fs-24)' }}>
                {branchSources.size}
              </span>
              <span className="kpi-foot">nodes that route on state</span>
            </div>
          </Card>
          <Card className="card-tight">
            <div className="card-body">
              <span className="kpi-label">Human gate</span>
              <span className="kpi-value" style={{ fontSize: 'var(--fs-20)' }}>
                <span className="mono">{spec.gate}</span>
              </span>
              <span className="kpi-foot">a real graph suspension</span>
            </div>
          </Card>
        </div>
      ) : (
        <Card>
          <div className="card-body">
            <SkeletonRows rows={2} />
          </div>
        </Card>
      )}

      <Card>
        <CardHeader
          title="Graph"
          subtitle={threadId ? `Overlay: thread ${threadId}` : 'No run selected, showing every route'}
          icon="workflow"
          actions={
            <>
              <label className="field" style={{ minWidth: 210 }}>
                <span className="sr-only">Overlay a thread</span>
                <select
                  className="select"
                  value={threadId}
                  onChange={(event) => {
                    setThreadId(event.target.value)
                    setSelected(null)
                  }}
                >
                  <option value="">Overlay a real run…</option>
                  {rows.map((row) => (
                    <option key={row.thread_id} value={row.thread_id}>
                      {row.thread_id} · {label(row.status)}
                    </option>
                  ))}
                </select>
              </label>
              {threadId ? (
                <Button size="sm" variant="ghost" icon="x" onClick={() => setThreadId('')}>
                  Clear
                </Button>
              ) : null}
            </>
          }
        />
        <div className="card-body" style={{ padding: 0 }}>
          <WorkflowGraph
            spec={spec}
            sequence={sequence}
            status={run?.status}
            timings={timings}
            selected={selected}
            onSelect={(id) => setSelected((current) => (current === id ? null : id))}
          />
        </div>
        {selectedNode ? (
          <div className="card-body" style={{ borderTop: '1px solid var(--line)' }}>
            <div className="stack" style={{ gap: 8 }}>
              <div className="row wrap" style={{ gap: 8 }}>
                <strong>{selectedNode.label}</strong>
                <Badge mono>{selectedNode.id}</Badge>
                <Badge>{selectedNode.group}</Badge>
                {sequence.includes(selectedNode.id) ? <Badge tone="accent">ran on this turn</Badge> : null}
                {timings[selectedNode.id] != null ? <Badge mono>{duration(timings[selectedNode.id])}</Badge> : null}
              </div>
              <p className="tiny muted" style={{ margin: 0 }}>
                {selectedNode.detail}
              </p>
              <KeyValue
                rows={[
                  ['From', <span className="mono tiny">{inbound.map((edge) => edge.source).join(', ') || 'start'}</span>],
                  ['To', <span className="mono tiny">{outbound.map((edge) => edge.target).join(', ') || 'end'}</span>],
                ]}
              />
            </div>
          </div>
        ) : null}
      </Card>

      {threadId ? (
        <Card>
          <CardHeader
            title="Run detail"
            subtitle={`Thread ${threadId} · turn ${run?.turn ?? '–'}`}
            icon="layers"
            actions={
              <>
                {run?.status ? <StatusBadge status={run.status} /> : null}
                <Button size="sm" variant="ghost" iconRight="chevronRight" onClick={() => onOpenTicket(threadId)}>
                  Open ticket
                </Button>
              </>
            }
          />
          <div className="card-body" style={{ display: 'flex', flexDirection: 'column', gap: 'var(--sp-4)' }}>
            {loading ? (
              <SkeletonRows rows={3} height={16} />
            ) : error ? (
              <Banner tone="danger" icon="alert">
                {error.message}
              </Banner>
            ) : sequence.length ? (
              <>
                <RunRibbon
                  sequence={sequence}
                  nodeEvents={nodeEvents}
                  spec={spec}
                  status={run?.status}
                  waitingSince={run?.pending_requested_at}
                />
                <TraceTimeline sequence={sequence} nodeEvents={nodeEvents} spec={spec} status={run?.status} />
                <p className="tiny faint" style={{ margin: 0 }}>
                  {run?.response ? truncate(run.response, 220) : 'No reply recorded on this turn.'} · last activity{' '}
                  {relativeTime(run?.updated_at || run?.pending_requested_at)}
                </p>
              </>
            ) : (
              <EmptyState icon="layers" title="No trace on this thread">
                The thread exists but has no recorded trace yet.
              </EmptyState>
            )}
          </div>
        </Card>
      ) : (
        <Card>
          <CardHeader title="How the gate works" subtitle="Why this is a suspension and not a checkbox" icon="gate" />
          <div className="card-body stack" style={{ gap: 10 }}>
            <p className="tiny muted" style={{ margin: 0 }}>
              When policy allows a refund or a cancellation, the graph stages the action and calls{' '}
              <span className="mono">interrupt()</span>. That stops the run and checkpoints its state: the tool that
              moves money has not been called, and cannot be, until a decision is sent back through{' '}
              <span className="mono">Command(resume=…)</span>.
            </p>
            <p className="tiny muted" style={{ margin: 0 }}>
              Approving resumes the same thread in the same turn, so the trace continues from the gate instead of
              starting over. Rejecting takes the other branch: the graph explains the decision to the customer and no
              action node runs at all.
            </p>
            <div className="row wrap" style={{ gap: 8 }}>
              <Badge tone="gate">
                <Icon name="gate" size={10} /> {spec?.gate || 'approval_gate'}
              </Badge>
              <Badge mono>interrupt()</Badge>
              <Badge mono>Command(resume=…)</Badge>
            </div>
          </div>
        </Card>
      )}
    </div>
  )
}
