"""LangGraph support-triage agent.

Public entry points:
    support_agent.graph.build_graph     - the compiled StateGraph
    support_agent.service.SupportAgent  - turn handling (messages, approvals, history)
    support_agent.api:app               - FastAPI service
    support_agent.cli                   - CLI (``python -m support_agent.cli``)
"""

__version__ = "1.0.0"
