import React from 'react'
import Icon from './icons.jsx'

/**
 * Cold-start honesty.
 *
 * The API runs on a free Render instance: it sleeps after 15 minutes without
 * traffic and takes about a minute to wake. This says that, names the wait, and
 * shows an indeterminate bar. It never claims progress it cannot measure, and
 * the console does not ping the service to keep it awake.
 */
export default function ColdStartNotice({ what = 'The API' }) {
  return (
    <div className="banner banner-info cold-start" role="status" aria-live="polite">
      <Icon name="clock" size={15} />
      <div className="stack" style={{ gap: 6 }}>
        <span>
          <strong>Waking the free instance.</strong> {what} runs on Render's free tier, which sleeps after 15 minutes
          without traffic. Waking it usually takes under a minute. The request is waiting, not lost, and nothing has
          been decided yet.
        </span>
        <span className="cold-bar" aria-hidden="true">
          <span className="cold-bar-fill" />
        </span>
      </div>
    </div>
  )
}
