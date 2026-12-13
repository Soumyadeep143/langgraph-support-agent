import React from 'react'
import { API_BASE, UPSTREAM, api } from '../api.js'
import Icon from '../components/icons.jsx'
import AccountsPanel from '../components/AccountsPanel.jsx'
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

export default function System({ health, refreshHealth, isAdmin = false, notify }) {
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
        <CardHeader
          title="Tools and permissions"
          subtitle="What the irreversible actions actually do, and who may run them"
          icon="lock"
        />
        <div className="card-body stack" style={{ gap: 10 }}>
          <p className="tiny muted" style={{ margin: 0 }}>
            <strong>Tool mode: {health?.tool_mode || 'unknown'}.</strong>{' '}
            {health?.tool_mode === 'live'
              ? 'Refunds are sent to the configured payment provider, and a refund is only reported as issued when that provider returns a confirmation reference. If it cannot be reached, the action fails and nothing claims money moved.'
              : 'Refund and cancellation tools write a local ledger record and no payment provider is called. The console says so on every page that shows a staged action, and a refund is never described as money that moved.'}{' '}
            Refund provider credentials:{' '}
            {health?.refund_provider_configured ? 'configured' : 'not configured'}.
          </p>
          <p className="tiny muted" style={{ margin: 0 }}>
            <strong>Approvals are permission-checked.</strong> Approving and escalating need an operator
            token in <span className="mono">X-Operator-Token</span>; the API resolves that token to a role and
            records the operator's name from the token, not from the name typed into the form.{' '}
            {deployment.data?.demo_open_approvals
              ? `This deployment is a public demo, so GET /config serves the approver token (${deployment.data?.operator_name || 'demo operator'}) and the console sends it for you. Set SUPPORT_AGENT_DEMO_OPEN_APPROVALS=false to stop serving it, which turns this into a private check.`
              : 'This deployment does not serve an operator token, so approvals require a private one.'}
          </p>
        </div>
      </Card>

      {isAdmin ? <AccountsPanel notify={notify} /> : null}

          <Card>
        <CardHeader
          title="What this doesn't do yet"
          subtitle="Stated here, in the place you would look, rather than discovered later"
          icon="alert"
        />
        <div className="card-body stack" style={{ gap: 14 }}>
          <div className="limit-row">
            <strong>The decision record lives on the container's disk, not in the database.</strong>
            <p>
              Every approval, refusal and hand-off is appended to a file beside the service, and so is the list of
              escalations. Threads survive a redeploy because they are in Postgres; those two do not. On 13 December an
              escalation row was written and then cleared by the next deploy. If you are reading this after a deploy, the
              decision log for anything decided before it is empty, and that is why.
            </p>
          </div>
          <div className="limit-row">
            <strong>Two people deciding the same ticket at the same moment are serialised by a lock inside one process.</strong>
            <p>
              That is correct for the single instance this runs on: the losing decision gets a 409 instead of a second
              refund. It is not correct across instances. A second worker would hold its own lock for the same thread and
              the guarantee would quietly stop holding, which is why the service runs one worker and says so here.
            </p>
          </div>
          <div className="limit-row">
            <strong>The rate limit counts inside one process, not at the edge.</strong>
            <p>
              A sliding window per client refuses a burst with a 429 and a Retry-After header: {health?.rate_limit_reads_per_minute ?? 240} reads and {health?.rate_limit_writes_per_minute ?? 60} writes per minute, counted separately. It is real and it is tested, but it lives in this instance: it resets on restart, and a
              second worker would keep its own counters. Edge protection in front of the service is still the right place
              for this, and it is not built.
            </p>
          </div>
          <div className="limit-row">
            <strong>There are no accounts, roles or per-operator identity.</strong>
            <p>
              Writes need the demo token printed above, and it is public on purpose: this is a gate against drive-by and
              cross-site requests, not authentication. Anyone with the link can approve or reject, and the audit row records
              whatever name they type. Real role separation sits behind accounts, which do not exist yet.
            </p>
          </div>
          <div className="limit-row">
            <strong>Triage is a rule engine on this deployment, not a model.</strong>
            <p>
              It is deterministic, inspectable and honest about it: every page that shows a classification says where it
              came from. A model-backed run produces the same shape of answer and the graph does not branch on which one ran.
            </p>
          </div>
          <div className="limit-row">
            <strong>Checkpoints share a database with another project.</strong>
            <p>
              The schema is separate, the server is not. A connection burst or an outage on that project is felt here too.
            </p>
          </div>
          <div className="limit-row">
            <strong>A turn is synchronous.</strong>
            <p>
              The request returns when the graph finishes, so the browser waits for the whole turn rather than watching
              nodes light up as they run. The trace is read after the fact.
            </p>
          </div>
        </div>
      </Card>
    </div>
  )
}
