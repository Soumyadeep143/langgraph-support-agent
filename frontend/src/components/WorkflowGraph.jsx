import React, { useMemo } from 'react'
import Icon from './icons.jsx'
import { layoutGraph, activeEdges } from '../lib/graphLayout.js'
import { duration } from '../lib/format.js'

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
 * The workflow, drawn from the API's own graph description.
 *
 * `sequence` is the run being shown: the node ids in the order the graph
 * visited them, straight from the turn's trace. Without one the whole graph is
 * shown neutral. Nothing here is a hand-drawn picture of the system that could
 * drift from it: nodes, edges and the gate all come from GET /graph.
 */
export default function WorkflowGraph({ spec, sequence = [], status, selected, onSelect, timings, variant = 'full' }) {
  const layout = useMemo(() => layoutGraph(spec), [spec])
  const runSet = useMemo(() => new Set(sequence), [sequence])
  const links = useMemo(() => activeEdges(layout.edges, sequence), [layout.edges, sequence])
  const hasRun = sequence.length > 0
  const lastNode = sequence[sequence.length - 1]

  if (!layout.nodes.length) {
    return (
      <div className="graph-shell">
        <div className="empty" style={{ padding: 'var(--sp-8)' }}>
          <h4>The graph description did not load</h4>
          <p>GET /graph is the source for this view. Reload the page to try again.</p>
        </div>
      </div>
    )
  }

  const steps = (
    <ol className={`graph-steps ${variant === 'compact' ? 'is-compact' : ''}`.trim()}>
      {(hasRun ? sequence : layout.nodes.map((node) => node.id)).map((id, index) => {
        const node = layout.nodes.find((item) => item.id === id)
        if (!node) return null
        const ran = runSet.has(id)
        const isGate = id === spec?.gate
        return (
          <li key={`${id}-${index}`} className={`gstep ${ran ? 'is-ran' : ''} ${isGate ? 'is-gate' : ''}`.trim()}>
            <span className="gstep-dot">{ran ? index + 1 : '·'}</span>
            <span>
              <span className="gstep-name">{node.label}</span>
              <span className="gstep-detail">
                {node.detail}
                {timings?.[id] != null ? ` · ${duration(timings[id])}` : ''}
              </span>
            </span>
          </li>
        )
      })}
    </ol>
  )

  // In a narrow column the canvas has no room to breathe, so the same run is
  // rendered as an ordered list instead of a shrunken diagram.
  if (variant === 'compact') {
    return (
      <div className="graph-shell">
        {steps}
        <div className="graph-legend">
          <span className="mono">
            {layout.nodes.length} nodes · {layout.edges.length} edges
          </span>
          <span style={{ marginLeft: 'auto' }}>full canvas on the Workflow page</span>
        </div>
      </div>
    )
  }

  return (
    <div className="graph-shell">
      <div className={`graph-canvas ${hasRun ? 'has-run' : ''}`.trim()}>
        <svg
          className="edges"
          viewBox={`0 0 ${layout.canvas.width} ${layout.canvas.height}`}
          preserveAspectRatio="xMidYMid meet"
          aria-hidden="true"
          focusable="false"
        >
          {layout.edges.map((edge) => {
            const key = `${edge.source}->${edge.target}`
            const active = links.has(key)
            const gateActive = active && (edge.source === spec?.gate || edge.target === spec?.gate)
            return (
              <path
                key={key}
                d={edge.d}
                className={[
                  'edge',
                  edge.bus ? 'is-branch' : '',
                  active ? (gateActive ? 'is-gate-active' : 'is-active') : '',
                ]
                  .filter(Boolean)
                  .join(' ')}
              />
            )
          })}
        </svg>

        {layout.nodes.map((node) => {
          const ran = runSet.has(node.id)
          const isGate = node.id === spec?.gate
          const waiting = isGate && status === 'awaiting_approval'
          const current = hasRun && node.id === lastNode && !waiting
          const ms = timings?.[node.id]
          const classes = ['gnode']
          if (isGate) classes.push('is-gate')
          if (ran) classes.push('is-ran')
          if (waiting) classes.push('is-waiting')
          if (current) classes.push('is-current')
          if (selected === node.id) classes.push('is-selected')
          return (
            <button
              key={node.id}
              type="button"
              className={classes.join(' ')}
              style={{ left: `${node.xPct}%`, top: `${node.yPct}%` }}
              onClick={() => onSelect?.(node.id)}
              aria-pressed={selected === node.id}
              title={`${node.label} — ${node.detail}`}
            >
              <span className="gnode-name">
                <Icon name={GROUP_ICON[node.group] || 'layers'} size={12} />
                {node.label}
              </span>
              <span className="gnode-id">{node.id}</span>
              {ms != null ? <span className="gnode-timing">{duration(ms)}</span> : null}
            </button>
          )
        })}
      </div>

      {steps}

      <div className="graph-legend">
        <span>
          <span className="legend-line active" /> path taken by this run
        </span>
        <span>
          <span className="legend-line gate" /> the human gate
        </span>
        <span>
          <span className="legend-line dashed" /> another possible route
        </span>
        <span style={{ marginLeft: 'auto' }} className="mono">
          {layout.nodes.length} nodes · {layout.edges.length} edges
        </span>
      </div>
    </div>
  )
}
