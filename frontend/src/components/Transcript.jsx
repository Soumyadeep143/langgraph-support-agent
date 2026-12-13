import React from 'react'
import { EmptyState } from './ui.jsx'

/** The conversation the checkpointer keeps for a thread. */
export default function Transcript({ history = [], emptyHint }) {
  if (!history.length) {
    return (
      <EmptyState icon="ticket" title="No messages on this thread yet">
        {emptyHint || 'Send the first message and the conversation will appear here, kept per thread by the checkpointer.'}
      </EmptyState>
    )
  }
  return (
    <div className="transcript">
      {history.map((turn, index) => (
        <div
          className={`bubble ${turn.role === 'customer' ? 'bubble-customer' : 'bubble-agent'}`}
          key={`${turn.role}-${index}`}
        >
          <span className="bubble-role">{turn.role === 'customer' ? 'Customer' : 'Agent'}</span>
          {turn.content}
        </div>
      ))}
    </div>
  )
}
