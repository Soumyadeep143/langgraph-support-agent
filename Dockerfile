# syntax=docker/dockerfile:1
# Two stages: a builder with the pinned dependency tree, and a slim runtime that
# carries only the virtualenv, the package and its data. Runs as a non-root user.

FROM python:3.12-slim AS builder

ENV PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PIP_NO_CACHE_DIR=1
WORKDIR /build
RUN python -m venv /opt/venv
ENV PATH="/opt/venv/bin:$PATH"
COPY requirements.txt ./
RUN pip install -r requirements.txt


FROM python:3.12-slim AS runtime

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PATH="/opt/venv/bin:$PATH" \
    SUPPORT_AGENT_STATE_DIR=/app/var \
    SUPPORT_AGENT_CHECKPOINTER=sqlite

RUN groupadd --system --gid 1001 app \
 && useradd --system --uid 1001 --gid app --home-dir /app --shell /usr/sbin/nologin app

WORKDIR /app
COPY --from=builder /opt/venv /opt/venv
COPY --chown=app:app support_agent ./support_agent
COPY --chown=app:app data ./data
COPY --chown=app:app evals ./evals
COPY --chown=app:app README.md requirements.txt pyproject.toml ./
RUN mkdir -p /app/var && chown -R app:app /app/var

USER app
EXPOSE 8000

# The probe uses the app's own /health endpoint, so it fails if the graph, the
# checkpointer or the tool registry failed to load.
HEALTHCHECK --interval=30s --timeout=3s --start-period=10s --retries=3 \
  CMD python -c "import json,urllib.request;print(json.load(urllib.request.urlopen('http://127.0.0.1:8000/health',timeout=2))['status'])"

# Single worker on purpose: the SQLite checkpointer is single-writer. --timeout-
# graceful-shutdown gives an in-flight turn time to finish before the process exits.
CMD ["uvicorn", "support_agent.api:app", "--host", "0.0.0.0", "--port", "8000", "--timeout-graceful-shutdown", "20"]
