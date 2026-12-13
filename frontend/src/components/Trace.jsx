import React from 'react'
import Icon from './icons.jsx'

// The graph's nodes, with what each one does. Anything the API reports that is
// not in this map still renders, using its raw name, so the trace never hides a
// step the graph actually took.
export const NODES = {
  ingest: { label: 'Ingest', detail: 'Resolve the customer and order, reset per-turn state', icon: 'ticket' },
  triage: { label: 'Triage', detail: 'Classify intent, urgency and sentiment', icon: 'route' },
  order_lookup: { label: 'Order lookup', detail: 'Read the order from the store', icon: 'search' },
  kb_search: { label: 'Knowledge base', detail: 'Search the policy and help articles', icon: 'knowledge' },
  policy_check: { label: 'Policy check', detail: 'Apply refund and cancellation rules', icon: 'shield' },
  approval_gate: { label: 'Approval gate', detail: 'Suspend the graph for a human decision', icon: 'gate' },
  execute_action: { label: 'Execute action', detail: 'Carry out the approved action', icon: 'zap' },
  escalate: { label: 'Escalate', detail: 'Hand the ticket to a person', icon: 'alert' },
  pending_notice: { label: 'Stage action', detail: 'Stage the action and tell the customer it is waiting', icon: 'clock' },
  draft_response: { label: 'Draft reply', detail: 'Compose the customer-facing answer', icon: 'ask' },
}

export default function Trace({ trace = [], status }) {
  if (!trace.length) {
    return <p className="tiny faint">No trace recorded for this turn.</p>
  }
  return (
    <ol className="trace">
      {trace.map((node, index) => {
        const meta = NODES[node] || { label: node, detail: 'Graph node', icon: 'layers' }
        const isLast = index === trace.length - 1
        const waiting = isLast && status === 'awaiting_approval' && node === 'pending_notice'
        return (
          <li className={`trace-step ${waiting ? 'waiting' : ''}`} key={`${node}-${index}`}>
            <span className="trace-marker"><Icon name={meta.icon} size={12} /></span>
            <span className="trace-body">
              <span className="trace-title">
                {meta.label}
                <span className="trace-node mono">{node}</span>
              </span>
              <span className="trace-detail">{meta.detail}</span>
            </span>
            <span className="trace-index mono">{String(index + 1).padStart(2, '0')}</span>
          </li>
        )
      })}
    </ol>
  )
}
