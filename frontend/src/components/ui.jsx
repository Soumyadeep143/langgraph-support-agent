import React, { useEffect, useId, useRef } from 'react'
import { AnimatePresence, motion } from 'motion/react'
import Icon from './icons.jsx'
import { useCountUp, useCopy, useMediaQuery, usePrefersReducedMotion } from '../lib/hooks.js'
import { statusLabel, statusTone } from '../lib/format.js'

/* ------------------------------------------------------------------ button */
export function Button({
  children,
  variant = 'default',
  size = 'md',
  icon,
  iconRight,
  className = '',
  type = 'button',
  ...rest
}) {
  const classes = ['btn']
  if (variant !== 'default') classes.push(`btn-${variant}`)
  if (size !== 'md') classes.push(`btn-${size}`)
  if (className) classes.push(className)
  return (
    <button type={type} className={classes.join(' ')} {...rest}>
      {icon ? <Icon name={icon} size={size === 'sm' ? 13 : 14} /> : null}
      {children}
      {iconRight ? <Icon name={iconRight} size={size === 'sm' ? 13 : 14} /> : null}
    </button>
  )
}

/* ------------------------------------------------------------------- badge */
export function Badge({ children, tone = 'default', mono = false, title, className = '' }) {
  const classes = ['badge']
  if (tone !== 'default') classes.push(`badge-${tone}`)
  if (mono) classes.push('badge-mono')
  if (className) classes.push(className)
  return (
    <span className={classes.join(' ')} title={title}>
      {children}
    </span>
  )
}

export function StatusBadge({ status }) {
  return (
    <Badge tone={statusTone(status)}>
      <span className={`dot dot-${status === 'resolved' ? 'ok' : status === 'awaiting_approval' ? 'warn' : status === 'failed' ? 'error' : 'gate'}`} />
      {statusLabel(status)}
    </Badge>
  )
}

/* -------------------------------------------------------------------- card */
export function Card({ children, className = '', as = 'section', ...rest }) {
  const Tag = as
  return (
    <Tag className={`card ${className}`.trim()} {...rest}>
      {children}
    </Tag>
  )
}

export function CardHeader({ title, subtitle, actions, icon, id }) {
  return (
    <header className="card-header">
      {icon ? <Icon name={icon} size={15} className="faint" /> : null}
      <div className="stack" style={{ gap: 1, minWidth: 0 }}>
        <h2 className="card-title" id={id}>
          {title}
        </h2>
        {subtitle ? <span className="card-subtitle">{subtitle}</span> : null}
      </div>
      {actions ? <div className="card-actions">{actions}</div> : null}
    </header>
  )
}

/* --------------------------------------------------------------------- kpi */
export function Kpi({ label: kpiLabel, value, foot, tone = '', icon, loading = false }) {
  const numeric = typeof value === 'number' && Number.isFinite(value)
  // A count-up from zero is a nice touch on a refresh and a trap on first load: a
  // screenshot taken mid-animation showed 6 where the page said 10, which reads as
  // the summary disagreeing with the table. The first number a reader sees is the
  // number, not an animation towards it.
  const shown = useCountUp(numeric ? value : 0, { durationMs: loading ? 0 : 620 })
  return (
    <div className={`kpi ${tone ? `kpi-${tone}` : ''}`.trim()}>
      <span className="kpi-label">
        {icon ? <Icon name={icon} size={12} /> : null}
        {kpiLabel}
      </span>
      {loading ? (
        <div className="skeleton" style={{ height: 30, width: '55%' }} />
      ) : (
        <span className="kpi-value">{numeric ? Math.round(shown) : value}</span>
      )}
      {foot ? <span className="kpi-foot">{foot}</span> : null}
    </div>
  )
}

/* ------------------------------------------------------------------ states */
export function EmptyState({ icon = 'layers', title, children, action }) {
  return (
    <div className="empty">
      <div className="empty-icon">
        <Icon name={icon} size={18} />
      </div>
      <p className="state-title">{title}</p>
      {children ? <p>{children}</p> : null}
      {action}
    </div>
  )
}

export function ErrorState({ title = 'Something went wrong', message, code, onRetry }) {
  return (
    <div className="error-state" role="alert">
      <div className="error-icon">
        <Icon name="alert" size={18} />
      </div>
      <p className="state-title">{title}</p>
      {message ? <p>{message}</p> : null}
      {code ? <Badge tone="danger" mono>{code}</Badge> : null}
      {onRetry ? (
        <Button size="sm" icon="refresh" onClick={onRetry} style={{ marginTop: 8 }}>
          Try again
        </Button>
      ) : null}
    </div>
  )
}

export function Skeleton({ width = '100%', height = 12, radius, style }) {
  return <div className="skeleton" style={{ width, height, borderRadius: radius, ...style }} aria-hidden="true" />
}

export function SkeletonRows({ rows = 3, height = 14 }) {
  return (
    <div className="stack" style={{ gap: 10 }} aria-hidden="true">
      {Array.from({ length: rows }).map((_, index) => (
        <Skeleton key={index} height={height} width={index === rows - 1 ? '62%' : '100%'} />
      ))}
    </div>
  )
}

/* ------------------------------------------------------------------ banner */
export function Banner({ tone = 'info', icon = 'info', children, ...rest }) {
  return (
    <div className={`banner banner-${tone}`} {...rest}>
      <Icon name={icon} size={15} />
      <div>{children}</div>
    </div>
  )
}

/* ------------------------------------------------------------------ toasts */
export function Toasts({ items, onDismiss }) {
  return (
    <div className="toast-stack" role="status" aria-live="polite">
      <AnimatePresence initial={false}>
        {items.map((toast) => (
          <motion.div
            key={toast.id}
            layout
            initial={{ opacity: 0, y: 12, scale: 0.98 }}
            animate={{ opacity: 1, y: 0, scale: 1 }}
            exit={{ opacity: 0, y: 8, scale: 0.98 }}
            transition={{ duration: 0.18, ease: [0.2, 0.8, 0.2, 1] }}
            className={`toast ${toast.tone === 'error' ? 'error' : ''}`.trim()}
          >
            <Icon name={toast.tone === 'error' ? 'alert' : 'check'} size={15} />
            <div>{toast.message}</div>
            <button type="button" className="toast-close" onClick={() => onDismiss(toast.id)} aria-label="Dismiss">
              <Icon name="x" size={13} />
            </button>
          </motion.div>
        ))}
      </AnimatePresence>
    </div>
  )
}

/* ------------------------------------------------------------------- sheet */
export function Sheet({ open, title, subtitle, onClose, children, footer, labelledBy }) {
  const wide = useMediaQuery('(min-width: 861px)')
  const reduced = usePrefersReducedMotion()
  const panel = useRef(null)
  const headingId = useId()

  useEffect(() => {
    if (!open) return undefined
    const onKey = (event) => {
      if (event.key === 'Escape') onClose()
    }
    document.addEventListener('keydown', onKey)
    const previous = document.activeElement
    panel.current?.focus()
    document.body.style.overflow = 'hidden'
    return () => {
      document.removeEventListener('keydown', onKey)
      document.body.style.overflow = ''
      if (previous instanceof HTMLElement) previous.focus()
    }
  }, [open, onClose])

  const offset = wide ? { x: '100%' } : { y: '100%' }

  return (
    <AnimatePresence>
      {open ? (
        <>
          <motion.div
            className="sheet-backdrop"
            initial={{ opacity: 0 }}
            animate={{ opacity: 1 }}
            exit={{ opacity: 0 }}
            transition={{ duration: reduced ? 0 : 0.18 }}
            onClick={onClose}
            aria-hidden="true"
          />
          <motion.aside
            className="sheet"
            role="dialog"
            aria-modal="true"
            aria-labelledby={labelledBy || headingId}
            ref={panel}
            tabIndex={-1}
            initial={{ ...offset, opacity: 0.6 }}
            animate={{ x: 0, y: 0, opacity: 1 }}
            exit={{ ...offset, opacity: 0.6 }}
            transition={{ duration: reduced ? 0 : 0.26, ease: [0.16, 1, 0.3, 1] }}
          >
            {!wide ? <div className="sheet-grabber" aria-hidden="true" /> : null}
            <header className="sheet-header">
              <div className="stack" style={{ gap: 1, minWidth: 0 }}>
                <h3 id={labelledBy || headingId}>{title}</h3>
                {subtitle ? <span className="tiny faint">{subtitle}</span> : null}
              </div>
              <button type="button" className="btn btn-ghost btn-icon" onClick={onClose} aria-label="Close" style={{ marginLeft: 'auto' }}>
                <Icon name="x" size={16} />
              </button>
            </header>
            <div className="sheet-body">{children}</div>
            {footer ? <div className="sheet-footer">{footer}</div> : null}
          </motion.aside>
        </>
      ) : null}
    </AnimatePresence>
  )
}

/* ------------------------------------------------------------------- charts */
export function Bars({ data, toneFor, emptyLabel = 'No data yet' }) {
  const reduced = usePrefersReducedMotion()
  const max = Math.max(1, ...data.map((item) => item.value))
  if (!data.length) return <p className="tiny faint">{emptyLabel}</p>
  return (
    <div className="bars">
      {data.map((item) => (
        <div className="bar-row" key={item.label}>
          <span className="truncate" title={item.label}>
            {item.label}
          </span>
          <span className="bar-track">
            <motion.span
              className={`bar-fill ${toneFor ? toneFor(item) : ''}`.trim()}
              style={{ width: `${(item.value / max) * 100}%` }}
              initial={reduced ? false : { scaleX: 0 }}
              animate={{ scaleX: 1 }}
              transition={{ duration: 0.5, ease: [0.16, 1, 0.3, 1] }}
            />
          </span>
          <span className="bar-value">{item.value}</span>
        </div>
      ))}
    </div>
  )
}

export function Donut({ segments, size = 132, thickness = 14, centerLabel, centerValue }) {
  const total = segments.reduce((sum, segment) => sum + segment.value, 0)
  const radius = (size - thickness) / 2
  const circumference = 2 * Math.PI * radius
  let offset = 0

  return (
    <div className="donut">
      <svg width={size} height={size} viewBox={`0 0 ${size} ${size}`} role="img" aria-label={centerLabel}>
        <circle cx={size / 2} cy={size / 2} r={radius} fill="none" stroke="var(--surface-3)" strokeWidth={thickness} />
        {total > 0
          ? segments.map((segment) => {
              const length = (segment.value / total) * circumference
              const circle = (
                <circle
                  key={segment.label}
                  cx={size / 2}
                  cy={size / 2}
                  r={radius}
                  fill="none"
                  stroke={segment.color}
                  strokeWidth={thickness}
                  strokeDasharray={`${length} ${circumference - length}`}
                  strokeDashoffset={-offset}
                  strokeLinecap="butt"
                  transform={`rotate(-90 ${size / 2} ${size / 2})`}
                />
              )
              offset += length
              return circle
            })
          : null}
        {centerValue != null ? (
          <text
            x="50%"
            y="50%"
            textAnchor="middle"
            dominantBaseline="central"
            fill="var(--text)"
            style={{ fontSize: 24, fontWeight: 600, fontFamily: 'var(--font-sans)' }}
          >
            {centerValue}
          </text>
        ) : null}
      </svg>
      <div className="donut-legend">
        {segments.map((segment) => (
          <span className="legend-item" key={segment.label}>
            <span className="legend-swatch" style={{ background: segment.color }} />
            <span className="truncate">{segment.label}</span>
            <span className="mono faint" style={{ marginLeft: 'auto' }}>
              {segment.value}
            </span>
          </span>
        ))}
      </div>
    </div>
  )
}

/* --------------------------------------------------------------- copy field */
export function CopyButton({ value, label = 'Copy', size = 'sm' }) {
  const { copied, copy } = useCopy()
  return (
    <Button
      size={size}
      variant="ghost"
      icon={copied ? 'check' : 'copy'}
      onClick={() => copy(value)}
      aria-label={`${label} ${value}`}
    >
      {copied ? 'Copied' : label}
    </Button>
  )
}

/* --------------------------------------------------------------------- kv */
export function KeyValue({ rows }) {
  return (
    <dl className="kv">
      {rows.map(([key, value]) => (
        <React.Fragment key={key}>
          <dt>{key}</dt>
          <dd>{value}</dd>
        </React.Fragment>
      ))}
    </dl>
  )
}
