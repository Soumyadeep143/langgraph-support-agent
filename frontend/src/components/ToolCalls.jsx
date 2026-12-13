import React from 'react'
import { Badge } from './ui.jsx'

/** The tool calls the graph made on this turn: name, arguments, outcome. */
export default function ToolCalls({ calls = [] }) {
  if (!calls.length) {
    return <p className="tiny faint">No tools ran on this turn.</p>
  }
  return (
    <div className="stack" style={{ gap: 8 }}>
      {calls.map((call, index) => {
        const { name, args, ok, attempts, error } = call || {}
        return (
          <div className="tool-call" key={`${name || 'tool'}-${index}`}>
            <div className="tool-call-head">
              <span className="tool-name">{name || 'tool'}</span>
              {ok === false ? <Badge tone="danger">failed</Badge> : <Badge tone="accent">ok</Badge>}
              {attempts > 1 ? <Badge tone="warn">retried, {attempts} attempts</Badge> : null}
              {args && Object.keys(args).length ? (
                <span className="tiny faint" style={{ marginLeft: 'auto' }}>
                  {Object.keys(args).length} args
                </span>
              ) : null}
            </div>
            {error ? (
              <span className="tiny" style={{ color: 'var(--danger)' }}>
                {error}
              </span>
            ) : null}
            {args && Object.keys(args).length ? (
              <pre className="tool-args">{JSON.stringify(args, null, 2)}</pre>
            ) : (
              <span className="tiny faint">no arguments</span>
            )}
          </div>
        )
      })}
    </div>
  )
}
