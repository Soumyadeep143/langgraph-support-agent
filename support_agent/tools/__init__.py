"""The tool layer: LangChain tools over a small in-memory order/refund/KB backend.

``ALL_TOOLS`` is the registry the graph calls. Each tool is a
``langchain_core.tools.StructuredTool`` with a JSON schema, so the same objects
can be handed to an LLM with ``llm.bind_tools(ALL_TOOLS)`` in a tool-calling
variant of this graph.
"""

from .actions import cancel_order, issue_refund
from .escalation import create_escalation
from .kb import kb_search
from .orders import order_lookup
from .refunds import refund_eligibility

READ_TOOLS = [order_lookup, refund_eligibility, kb_search, create_escalation]

# Tools that change money or order state. They are only reachable from the
# graph's execute_action node, which runs after a human approves the action.
IRREVERSIBLE_TOOLS = [issue_refund, cancel_order]

ALL_TOOLS = READ_TOOLS + IRREVERSIBLE_TOOLS

# Every tool in this registry reads a local fixture. Nothing leaves the process:
# there is no order system, no payment provider and no CRM behind them. The API
# and the console label that, because a refund that looks real and is not is
# worse than an obvious stub.
TOOL_KIND = {tool.name: "simulated" for tool in ALL_TOOLS}

TOOL_SOURCE = {
    "order_lookup": "data/orders.json",
    "refund_eligibility": "data/orders.json, data/refund_policy.json",
    "kb_search": "data/kb.json",
    "create_escalation": "in-memory queue",
    "issue_refund": "data/orders.json, refund recorded locally",
    "cancel_order": "data/orders.json, cancellation recorded locally",
}

TOOL_MAP = {tool.name: tool for tool in ALL_TOOLS}

__all__ = [
    "ALL_TOOLS",
    "READ_TOOLS",
    "IRREVERSIBLE_TOOLS",
    "TOOL_KIND",
    "TOOL_SOURCE",
    "TOOL_MAP",
    "order_lookup",
    "refund_eligibility",
    "kb_search",
    "create_escalation",
    "issue_refund",
    "cancel_order",
]
