import React from 'react'
import Icon from './icons.jsx'
import { Button, Card, SkeletonRows } from './ui.jsx'

/**
 * Three states that used to look the same.
 *
 * A cold free instance, a dead API and a genuinely empty queue all used to
 * render as skeletons and zeros, and "0 threads" reads as an empty product
 * rather than an unreachable one. These panels keep them apart on purpose:
 * every one of them says which situation the reader is in and what it means
 * for the numbers on the page.
 */

export function ApiWaking({ what = 'The API', elapsedSeconds, onRetry }) {
  return (
    <Card>
      <div className="card-body state-panel" role="status" aria-live="polite">
        <span className="state-icon state-icon-warn">
          <Icon name="clock" size={18} />
        </span>
        <div className="stack" style={{ gap: 8 }}>
          <h2 className="state-title">Waiting for {what} to wake up</h2>
          <p className="state-copy">
            Nothing has answered yet, so there is nothing honest to show in its place. The request is still open
            {elapsedSeconds ? ` (${elapsedSeconds}s so far)` : ''}. A sleeping free instance usually answers inside a
            minute; if it does not, retry or read the error it returns.
          </p>
          <div className="row" style={{ gap: 8 }}>
            <Button size="sm" icon="refresh" onClick={onRetry}>
              Retry now
            </Button>
            <span className="tiny faint">No count on this page is being faked while we wait.</span>
          </div>
        </div>
      </div>
    </Card>
  )
}

export function ApiUnreachable({ what = 'The API', error, onRetry }) {
  const detail = error?.message || 'the request failed'
  return (
    <Card>
      <div className="card-body state-panel state-panel-danger" role="alert">
        <span className="state-icon state-icon-danger">
          <Icon name="alert" size={18} />
        </span>
        <div className="stack" style={{ gap: 8 }}>
          <h2 className="state-title">Can't reach {what}</h2>
          <p className="state-copy">
            {detail}
            {error?.status ? ` (HTTP ${error.status})` : ''}. This page holds no data from the service right now, so any
            figure shown would be a guess. Nothing was read, and nothing has been changed.
          </p>
          <div className="row" style={{ gap: 8 }}>
            <Button size="sm" icon="refresh" onClick={onRetry}>
              Try again
            </Button>
            <span className="tiny faint">Retrying asks the service again; it does not resend anything.</span>
          </div>
        </div>
      </div>
    </Card>
  )
}

export function RealEmpty({ what = 'queue', title, children, action }) {
  return (
    <Card>
      <div className="card-body state-panel state-panel-empty">
        <span className="state-icon state-icon-ok">
          <Icon name="check" size={18} />
        </span>
        <div className="stack" style={{ gap: 8 }}>
          <h2 className="state-title">{title}</h2>
          <p className="state-copy">
            {children} This is a real zero: the service answered and the {what} is empty, which is different from a
            service that could not be reached.
          </p>
          {action ? <div className="row">{action}</div> : null}
        </div>
      </div>
    </Card>
  )
}

/** Skeleton rows with a line that says a request is in flight and not yet slow. */
export function ApiLoading({ label = 'Reading the service…' }) {
  return (
    <Card>
      <div className="card-body" aria-busy="true">
        <p className="tiny faint" style={{ marginBottom: 10 }}>
          {label}
        </p>
        <SkeletonRows rows={4} height={18} />
      </div>
    </Card>
  )
}
