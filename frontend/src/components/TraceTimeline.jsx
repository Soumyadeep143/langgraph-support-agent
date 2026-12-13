import React from 'react'
import Icon from './icons.jsx'
import { clockTime, duration } from '../lib/format.js'

const GROUP_ICON = {
  input: 'ticket',
  decide: 'route',
  tool: 'database',
  gate: 'gate',
  act: 'zap',
  exit: 'alert',
  output: 'send',
}

/**
 * The node-by-node trace of one turn, with the duration each node actually
 * took. Durations come from the graph's own wrapper (see graph._timed); a node
 * with no timing did not finish in this run, which is what happens to the gate
 * while it waits for a person.
 */
export function TraceTimeline({ sequence = [], nodeEvents = [], spec, status }) {
  const meta = new Map((spec?.nodes || []).map((node) => [node.id, node]))
  const times = new Map()
  for (const event of nodeEvents) times.set(event.node, event)

  if (!sequence.length) {
    return <p className="tiny faint">No trace recorded for this turn yet.</p>
  }

  const waiting = status === 'awaiting_approval'

  return (
    <ol className="trace">
      {sequence.map((nodeId, index) => {
        const info = meta.get(nodeId) || { label: nodeId, detail: 'Graph node', group: 'process' }
        const event = times.get(nodeId)
        const isGate = nodeId === spec?.gate
        const isLast = index === sequence.length - 1
        return (
          <li
            key={`${nodeId}-${index}`}
            className={['trace-step', isGate ? 'is-gate' : '', waiting && isLast && isGate ? 'is-waiting' : '']
              .filter(Boolean)
              .join(' ')}
          >
            <span className="trace-marker">
              <Icon name={GROUP_ICON[info.group] || 'layers'} size={12} />
            </span>
            <span className="trace-body">
              <span className="trace-title">
                {info.label}
                <span className="trace-node mono">{nodeId}</span>
              </span>
              <span className="trace-detail">{info.detail}</span>
            </span>
            <span className="trace-time">
              {event ? duration(event.duration_ms) : waiting && isLast ? 'waiting' : '—'}
              {event ? <span className="sr-only"> at {clockTime(event.started_at)}</span> : null}
            </span>
          </li>
        )
      })}
    </ol>
  )
}

/**
 * A proportional timeline of the run: each node gets a block sized by its real
 * duration, and a waiting gate gets a hatched block for the time a person has
 * held the ticket. When every node is sub-millisecond the blocks are equal
 * width and the caption says so, rather than pretending to a scale.
 */
export function RunRibbon({ sequence = [], nodeEvents = [], spec, status, waitingSince }) {
  const meta = new Map((spec?.nodes || []).map((node) => [node.id, node]))
  const times = new Map()
  for (const event of nodeEvents) times.set(event.node, event)

  const segments = sequence.map((nodeId) => ({
    node: nodeId,
    label: meta.get(nodeId)?.label || nodeId,
    ms: times.get(nodeId)?.duration_ms ?? 0,
    gate: nodeId === spec?.gate,
  }))

  const total = segments.reduce((sum, segment) => sum + segment.ms, 0)
  const equal = total < 0.5
  const waitMs =
    status === 'awaiting_approval' && waitingSince ? Math.max(0, Date.now() - new Date(waitingSince).getTime()) : 0
  const waitShare = waitMs > 0 ? Math.min(0.35, Math.max(0.08, waitMs / (total + waitMs))) : 0

  if (!segments.length) return null

  return (
    <div className="ribbon">
      <div className="ribbon-track" role="img" aria-label={`Run timeline: ${segments.length} nodes`}>
        {segments.map((segment, index) => {
          const share = equal ? 1 : Math.max(0.02, segment.ms / Math.max(total, 0.0001))
          const width = waitShare ? share * (1 - waitShare) : share
          return (
            <span
              key={`${segment.node}-${index}`}
              className={`ribbon-seg ${segment.gate ? 'is-gate' : ''}`.trim()}
              style={{ width: `${width * 100}%` }}
              title={`${segment.label} · ${duration(segment.ms)}`}
            />
          )
        })}
        {waitShare ? (
          <span
            className="ribbon-seg is-wait"
            style={{ width: `${waitShare * 100}%` }}
            title={`Waiting for a human · ${duration(waitMs)}`}
          />
        ) : null}
      </div>
      <div className="ribbon-labels">
        <span>
          {segments.length} nodes · <b>{duration(total)}</b> in the graph
        </span>
        {equal ? <span>node times are sub-millisecond, so blocks are equal width</span> : null}
        {waitMs ? (
          <span>
            gate waiting <b>{duration(waitMs)}</b>
          </span>
        ) : null}
      </div>
    </div>
  )
}
