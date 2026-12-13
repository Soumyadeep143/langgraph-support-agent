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

TOOL_MAP = {tool.name: tool for tool in ALL_TOOLS}

__all__ = [
    "ALL_TOOLS",
    "READ_TOOLS",
    "IRREVERSIBLE_TOOLS",
    "TOOL_MAP",
    "order_lookup",
    "refund_eligibility",
    "kb_search",
    "create_escalation",
    "issue_refund",
    "cancel_order",
]
