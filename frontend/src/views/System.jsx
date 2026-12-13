import React from 'react'
import { API_BASE, UPSTREAM, api } from '../api.js'
import Icon from '../components/icons.jsx'
import { Badge, Banner, Button, Card, CardHeader, CopyButton, ErrorState, KeyValue, SkeletonRows } from '../components/ui.jsx'
import { useAsync } from '../lib/hooks.js'

const ENDPOINTS = [
  ['GET', '/health', 'provider, model, tools and checkpointer'],
  ['GET', '/graph', 'nodes, edges and the gate, as the service runs them'],
  ['GET', '/tools', 'the tool registry with JSON schemas'],
  ['GET', '/tickets', 'the queue: one row per thread in the checkpointer'],
  ['POST', '/tickets', 'send a customer message, get the turn result'],
  ['GET', '/tickets/{thread_id}', 'state, pending action and conversation history'],
  ['POST', '/tickets/{thread_id}/approval', 'approve or reject the staged action'],
]

export default function System({ health, refreshHealth }) {
  const tools = useAsync(() => api.tools(), [])
  const deployment = useAsync(() => api.deploymentConfig(), [])

  return (
    <div className="page">
      <div className="page-intro">
        <h1>System</h1>
        <p>
          What this deployment actually is: the service it calls, the tools the graph may use, and the limits a reader
          should know before trusting a number on another page.
        </p>
      </div>

      {health && health.llm_enabled ? null : (
        <div className="banner-slot">
          {health ? (
            <Banner tone="warn" icon="alert">
              <strong>This deployment runs in stub mode.</strong> Triage uses the deterministic rules in{' '}
              <span className="mono">triage.py</span>: “{health.reason || 'no provider key set'}”. Set a provider key and
              restart to switch the same graph onto a model.
            </Banner>
          ) : (
            <div className="banner banner-placeholder" aria-hidden="true" />
          )}
        </div>
      )}

      <div className="grid-split">
        <Card>
          <CardHeader
            title="Service"
            subtitle={`${UPSTREAM} via ${API_BASE}`}
            icon="cpu"
            actions={
              <Button size="sm" variant="ghost" icon="refresh" onClick={refreshHealth}>
                Reload
              </Button>
            }
          />
          <div className="card-body">
            {health ? (
              <KeyValue
                rows={[
                  ['Status', <Badge tone={health.status === 'ok' ? 'accent' : 'danger'}>{health.status}</Badge>],
                  ['Version', <span className="mono">{health.version}</span>],
                  [
                    'Triage',
                    health.llm_enabled ? (
                      <Badge tone="accent">
                        <Icon name="zap" size={10} /> {health.provider}:{health.model}
                      </Badge>
                    ) : (
                      <Badge tone="warn">
                        <Icon name="alert" size={10} /> deterministic stub
                      </Badge>
                    ),
                  ],
                  ['Reason', <span className="tiny muted">{health.reason || '—'}</span>],
                  ['Checkpointer', <span className="mono">{health.checkpointer}</span>],
                  ['Data dir', <span className="mono tiny">{health.data_dir}</span>],
                  ['State dir', <span className="mono tiny">{health.state_dir}</span>],
                ]}
              />
            ) : (
              <SkeletonRows rows={5} height={16} />
            )}
          </div>
        </Card>

        <Card>
          <CardHeader title="Endpoints" subtitle="What this console calls" icon="terminal" />
          <div className="card-body stack" style={{ gap: 8 }}>
            {ENDPOINTS.map(([method, path, note]) => (
              <div key={path} className="stack" style={{ gap: 2 }}>
                <span className="row" style={{ gap: 8 }}>
                  <Badge tone={method === 'GET' ? 'info' : 'accent'} mono>
                    {method}
                  </Badge>
                  <span className="mono tiny">{path}</span>
                </span>
                <span className="tiny faint" style={{ paddingLeft: 2 }}>
                  {note}
                </span>
              </div>
            ))}
            <a
              href={`${UPSTREAM}/docs`}
              target="_blank"
              rel="noreferrer"
              className="tiny"
              style={{ display: 'inline-flex', alignItems: 'center', gap: 4, marginTop: 4 }}
            >
              OpenAPI docs <Icon name="external" size={11} />
            </a>
          </div>
        </Card>
      </div>

      <Card>
        <CardHeader
          title="Write access"
          subtitle="The demo token the console sends on the routes that change state"
          icon="lock"
        />
        <div className="card-body stack" style={{ gap: 10 }}>
          {deployment.data?.demo_token_required ? (
            <>
              <div className="row wrap" style={{ gap: 8 }}>
                <code className="inline-code" style={{ fontSize: 'var(--fs-13)' }}>
                  {deployment.data.demo_token}
                </code>
                <CopyButton value={deployment.data.demo_token} label="Copy token" />
                <Badge tone="warn">required on writes</Badge>
              </div>
              <p className="tiny muted" style={{ margin: 0 }}>
                <strong>This is a demo gate, not authentication.</strong> The console reads the token from{' '}
                <span className="mono">GET /config</span> and sends it in <span className="mono">X-Demo-Token</span>, and
                it is printed here so you can try the demo. It stops a drive-by request and a cross-site one, which
                cannot read this page; it does not stop someone who does.
              </p>
              <p className="tiny muted" style={{ margin: 0 }}>
                Read routes stay open: <span className="mono">/health</span>, <span className="mono">/graph</span>,{' '}
                <span className="mono">/tools</span>, <span className="mono">/tickets</span> and{' '}
                <span className="mono">/tickets/{'{id}'}</span>. Writes are{' '}
                {(deployment.data.mutating_routes || []).join(' and ')}. Approvals are serialised per thread and take an{' '}
                <span className="mono">Idempotency-Key</span>, so a second decision on the same ticket gets a 409 and a
                retry replays the first answer.
              </p>
            </>
          ) : (
            <p className="tiny muted" style={{ margin: 0 }}>
              No token is configured on this deployment, so the write routes are open. Set{' '}
              <span className="mono">SUPPORT_AGENT_DEMO_TOKEN</span> to turn the gate on.
            </p>
          )}
        </div>
      </Card>

      <Card>
        <CardHeader
          title="Tools"
          subtitle={tools.data ? `${tools.data.length} tools the graph may call` : 'The tool registry'}
          icon="database"
          actions={
            tools.error ? (
              <Button size="sm" variant="ghost" icon="refresh" onClick={tools.reload}>
                Retry
              </Button>
            ) : null
          }
        />
        <div className="card-body stack" style={{ gap: 12 }}>
          <Banner tone="warn" icon="alert">
            <strong>All six tools are simulated.</strong> They read JSON fixtures in the repository. No order system,
            payment provider or CRM is called, so an approved refund is recorded locally and nothing leaves the
            process. The graph, the gate, the trace and the persistence are real.
          </Banner>
          {tools.loading && !tools.data ? (
            <SkeletonRows rows={4} height={18} />
          ) : tools.error ? (
            <ErrorState title="Could not read the tool registry" message={tools.error.message} onRetry={tools.reload} />
          ) : (
            <div className="stack" style={{ gap: 10 }}>
              {(tools.data || []).map((tool) => (
                <div key={tool.name} className="tool-call">
                  <div className="tool-call-head">
                    <span className="tool-name">{tool.name}</span>
                    <Badge tone={tool.kind === 'simulated' ? 'warn' : 'accent'}>{tool.kind || 'simulated'}</Badge>
                    {Object.keys(tool.args || {}).length ? (
                      <span className="chip-row" style={{ marginLeft: 'auto' }}>
                        {Object.keys(tool.args).map((arg) => (
                          <Badge key={arg} mono>
                            {arg}
                          </Badge>
                        ))}
                      </span>
                    ) : (
                      <Badge style={{ marginLeft: 'auto' }}>no arguments</Badge>
                    )}
                  </div>
                  <p className="tiny muted" style={{ margin: 0 }}>
                    {tool.description || 'No description published.'}
                  </p>
                  <p className="tiny faint" style={{ margin: 0 }}>
                    reads {tool.source || 'a local fixture'}
                  </p>
                </div>
              ))}
            </div>
          )}
        </div>
      </Card>

      <Card>
        <CardHeader title="Known limits" subtitle="Stated here rather than discovered later" icon="alert" />
        <div className="card-body stack" style={{ gap: 12 }}>
          <p className="tiny muted" style={{ margin: 0 }}>
            <strong>Triage is not a model on this deployment.</strong> It is a rule engine with a fixed vocabulary of
            intents. It is deterministic and inspectable, and it is not a language model; the page says so wherever a
            classification is shown.
          </p>
          <p className="tiny muted" style={{ margin: 0 }}>
            <strong>There is no authentication and no rate limiting.</strong> Writes need the demo token above, which is
            public by design, so the gate stops drive-by and cross-site requests rather than a determined visitor. A real
            support queue needs accounts, roles and per-operator audit.
          </p>
          <p className="tiny muted" style={{ margin: 0 }}>
            <strong>State is a SQLite file on the service's disk.</strong> Threads survive restarts; a deploy that
            replaces the disk would start from an empty queue. There is one instance, so two people deciding the same
            ticket race on the same thread rather than on separate workers.
          </p>
          <p className="tiny muted" style={{ margin: 0 }}>
            <strong>No CORS headers are sent.</strong> The console reaches the API through the same-origin{' '}
            <span className="mono">/api</span> rewrite, which is why the browser never makes a cross-origin request.
          </p>
          <p className="tiny muted" style={{ margin: 0 }}>
            <strong>Turns are synchronous.</strong> A request returns when the graph finishes, so the browser waits for
            the whole turn instead of streaming nodes as they run. The trace is read after the fact.
          </p>
        </div>
      </Card>
    </div>
  )
}
