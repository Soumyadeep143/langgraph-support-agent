import React, { useEffect } from 'react'
import Icon from './icons.jsx'

export function Card({ children, className = '', ...rest }) {
  return <section className={`card ${className}`} {...rest}>{children}</section>
}

export function CardHeader({ title, subtitle, actions, icon }) {
  return (
    <header className="card-header">
      {icon ? <Icon name={icon} size={15} className="muted" /> : null}
      <div className="stack" style={{ gap: 0, minWidth: 0 }}>
        <h2 className="card-title">{title}</h2>
        {subtitle ? <span className="card-subtitle">{subtitle}</span> : null}
      </div>
      {actions ? <div className="card-actions">{actions}</div> : null}
    </header>
  )
}

export function Stat({ label, value, foot, icon, spark }) {
  return (
    <div className="stat">
      <span className="stat-label">{icon ? <Icon name={icon} size={13} /> : null}{label}</span>
      <span className="stat-value">{value}</span>
      {foot ? <span className="stat-foot">{foot}</span> : null}
      {spark ? <div className="stat-spark">{spark}</div> : null}
    </div>
  )
}

export function Badge({ children, tone = 'default', mono = false, title }) {
  const cls = ['badge']
  if (tone !== 'default') cls.push(`badge-${tone}`)
  if (mono) cls.push('badge-mono')
  return <span className={cls.join(' ')} title={title}>{children}</span>
}

export function Dot({ tone = 'ok' }) {
  return <span className={`dot dot-${tone}`} />
}

export function StatusPill({ state, children }) {
  const cls = state === 'ok' ? 'ok' : state === 'warn' ? 'warn' : state === 'error' ? 'error' : ''
  return <span className={`status-pill ${cls}`}>{children}</span>
}

export function Skeleton({ width, height = 12, radius, style }) {
  return <div className="skeleton" style={{ width, height, borderRadius: radius, ...style }} />
}

export function SkeletonRows({ rows = 4, height = 12 }) {
  return (
    <div className="stack" style={{ gap: 10 }}>
      {Array.from({ length: rows }).map((_, index) => (
        <Skeleton key={index} height={height} width={index === rows - 1 ? '62%' : '100%'} />
      ))}
    </div>
  )
}

export function EmptyState({ icon = 'layers', title, children, action }) {
  return (
    <div className="empty">
      <div className="empty-icon"><Icon name={icon} size={18} /></div>
      <h4>{title}</h4>
      {children ? <p>{children}</p> : null}
      {action}
    </div>
  )
}

export function ErrorState({ title = 'Something went wrong', message, onRetry, code }) {
  return (
    <div className="error-state">
      <div className="error-icon"><Icon name="alert" size={18} /></div>
      <h4>{title}</h4>
      {message ? <p>{message}</p> : null}
      {code ? <span className="badge badge-danger badge-mono">{code}</span> : null}
      {onRetry ? (
        <button type="button" className="btn btn-sm" onClick={onRetry}>
          <Icon name="refresh" size={13} /> Try again
        </button>
      ) : null}
    </div>
  )
}

export function Banner({ tone = 'info', icon = 'info', children }) {
  return (
    <div className={`banner banner-${tone}`}>
      <Icon name={icon} size={15} />
      <div>{children}</div>
    </div>
  )
}

export function Toasts({ items, onDismiss }) {
  if (!items.length) return null
  return (
    <div className="toast-stack" role="status" aria-live="polite">
      {items.map((toast) => (
        <div key={toast.id} className={`toast ${toast.tone}`}>
          <Icon name={toast.tone === 'error' ? 'alert' : 'check'} size={15} />
          <div>{toast.message}</div>
          <button type="button" className="toast-close" onClick={() => onDismiss(toast.id)} aria-label="Dismiss">
            <Icon name="x" size={13} />
          </button>
        </div>
      ))}
    </div>
  )
}

export function Drawer({ open, title, subtitle, onClose, children, actions }) {
  useEffect(() => {
    if (!open) return undefined
    const onKey = (event) => { if (event.key === 'Escape') onClose() }
    document.addEventListener('keydown', onKey)
    return () => document.removeEventListener('keydown', onKey)
  }, [open, onClose])

  if (!open) return null
  return (
    <>
      <div className="drawer-backdrop" onClick={onClose} />
      <aside className="drawer" role="dialog" aria-modal="true" aria-label={title}>
        <header className="drawer-header">
          <div className="stack" style={{ gap: 2, minWidth: 0 }}>
            <h3 style={{ fontSize: 15, lineHeight: 1.35 }}>{title}</h3>
            {subtitle ? <span className="tiny faint">{subtitle}</span> : null}
          </div>
          <div className="card-actions">
            {actions}
            <button type="button" className="btn btn-ghost btn-sm" onClick={onClose} aria-label="Close">
              <Icon name="x" size={15} />
            </button>
          </div>
        </header>
        <div className="drawer-body">{children}</div>
      </aside>
    </>
  )
}

export function Spinner({ size = 14 }) {
  return <Icon name="loader" size={size} className="spin" />
}

export function KeyValue({ rows }) {
  return (
    <dl className="kv">
      {rows.map(([label, value]) => (
        <React.Fragment key={label}>
          <dt>{label}</dt>
          <dd>{value}</dd>
        </React.Fragment>
      ))}
    </dl>
  )
}
