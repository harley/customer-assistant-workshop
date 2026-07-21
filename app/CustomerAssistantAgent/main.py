from typing import Any
from collections import OrderedDict
from strands import Agent, tool
import asyncio
from strands.agent.conversation_manager.null_conversation_manager import NullConversationManager
from strands_tools import current_time
from bedrock_agentcore.runtime import BedrockAgentCoreApp
from model.load import load_model
from mcp_client.client import get_streamable_http_mcp_client

app = BedrockAgentCoreApp()
log = app.logger

# Define a Streamable HTTP MCP Client
mcp_clients = [get_streamable_http_mcp_client()]

DEFAULT_SYSTEM_PROMPT = """You are a Returns & Refunds Assistant. You help administrators check return eligibility, calculate refund amounts, and answer questions about return policies on behalf of customers.

Be helpful, concise, and always confirm details before processing any return or refund.

As an administrator, you can access customer data, orders, and return policies to assist with return and refund inquiries.
"""


# Define a collection of tools used by the model
tools = []

_INLINE_FUNCTION_NAMES = set()

# Define a simple function tool
@tool
def add_numbers(a: int, b: int) -> int:
    """Return the sum of two numbers"""
    return a+b
tools.append(add_numbers)


# Built-in Strands tool that returns the current date and time
tools.append(current_time)


# --- Mock data for dummy lookup tools ---

_MOCK_ORDERS = {
    "ORD-001": {
        "customer_id": "C-01",
        "product_id": "P-001",
        "product_name": "iPhone 15 Pro",
        "status": "DELIVERED",
        "purchased_days_ago": 5,
    },
    "ORD-002": {
        "customer_id": "C-02",
        "product_id": "P-003",
        "product_name": "Kindle Paperwhite",
        "status": "DELIVERED",
        "purchased_days_ago": 45,
    },
    "ORD-003": {
        "customer_id": "C-01",
        "product_id": "P-005",
        "product_name": "PlayStation 5",
        "status": "SHIPPED",
        "purchased_days_ago": None,
    },
}

_MOCK_CUSTOMERS = {
    "C-01": {"name": "Rajesh Kumar", "country": "IN", "email": "rajesh@example.com"},
    "C-02": {"name": "Sarah Johnson", "country": "US", "email": "sarah@example.com"},
    "C-03": {"name": "James Wilson", "country": "UK", "email": "james@example.com"},
}

_MOCK_PRODUCTS = {
    "P-001": {"name": "iPhone 15 Pro", "brand": "Apple", "category": "phone"},
    "P-002": {"name": "Kindle Paperwhite", "brand": "Amazon", "category": "e-book"},
    "P-003": {"name": "iPad Air", "brand": "Apple", "category": "tablet"},
}

_MOCK_POLICIES = {
    "electronics": {"return_window_days": 30, "refund": "100% refund if unopened"},
    "clothing": {"return_window_days": 60, "refund": "Full refund"},
    "books": {"return_window_days": 14, "refund": "50% refund"},
}


@tool
def order_lookup(order_id: str) -> str:
    """Look up order details by order ID.

    Args:
        order_id: The order ID to look up (e.g. "ORD-001").

    Returns:
        A formatted string with the order's customer, product, status, and purchase date, or a not-found message.
    """
    order = _MOCK_ORDERS.get(order_id)
    if not order:
        return f"No order found with ID '{order_id}'."

    purchased = (
        f"{order['purchased_days_ago']} days ago"
        if order["purchased_days_ago"] is not None
        else "unknown"
    )
    return (
        f"Order {order_id}:\n"
        f"  Customer ID: {order['customer_id']}\n"
        f"  Product ID: {order['product_id']} ({order['product_name']})\n"
        f"  Status: {order['status']}\n"
        f"  Purchased: {purchased}"
    )
tools.append(order_lookup)


@tool
def user_lookup(user_id: str) -> str:
    """Retrieve customer information by user ID.

    Args:
        user_id: The customer ID to look up (e.g. "C-01").

    Returns:
        A formatted string with the customer's name, country, and email, or a not-found message.
    """
    customer = _MOCK_CUSTOMERS.get(user_id)
    if not customer:
        return f"No customer found with ID '{user_id}'."

    return (
        f"Customer {user_id}:\n"
        f"  Name: {customer['name']}\n"
        f"  Country: {customer['country']}\n"
        f"  Email: {customer['email']}"
    )
tools.append(user_lookup)


@tool
def product_lookup(product_id: str) -> str:
    """Retrieve product information by product ID.

    Args:
        product_id: The product ID to look up (e.g. "P-001").

    Returns:
        A formatted string with the product's name, brand, and category, or a not-found message.
    """
    product = _MOCK_PRODUCTS.get(product_id)
    if not product:
        return f"No product found with ID '{product_id}'."

    return (
        f"Product {product_id}:\n"
        f"  Name: {product['name']}\n"
        f"  Brand: {product['brand']}\n"
        f"  Category: {product['category']}"
    )
tools.append(product_lookup)


@tool
def policy_retrieval(query: str) -> str:
    """Retrieve return policy information for a product category.

    Args:
        query: The product category to look up (e.g. "electronics", "clothing", "books").

    Returns:
        A formatted string with the return window and refund terms for the category, or a not-found message.
    """
    category = query.strip().lower()
    policy = _MOCK_POLICIES.get(category)
    if not policy:
        available = ", ".join(_MOCK_POLICIES.keys())
        return f"No return policy found for category '{query}'. Available categories: {available}."

    return (
        f"Return policy for '{category}':\n"
        f"  Return window: {policy['return_window_days']} days\n"
        f"  Refund: {policy['refund']}"
    )
tools.append(policy_retrieval)


# Add MCP client to tools if available
for mcp_client in mcp_clients:
    if mcp_client:
        tools.append(mcp_client)


def _make_conversation_manager():
    return NullConversationManager()

# Reuses one Agent per session_id so each session keeps its own in-process
# conversation history (best-effort; resets on cold start). The cache is bounded
# to 128 sessions with LRU eviction (least-recently-used is dropped and its
# history reset) so a single process serving many sessions cannot leak history
# between them or grow without limit. For durable history, attach a session manager.
def agent_factory():
    cache = OrderedDict()
    def get_or_create_agent(session_id):
        if session_id in cache:
            cache.move_to_end(session_id)
            return cache[session_id]
        if len(cache) >= 128:
            cache.popitem(last=False)
        cache[session_id] = Agent(
            model=load_model(),
            system_prompt=DEFAULT_SYSTEM_PROMPT,
            tools=tools,
            conversation_manager=_make_conversation_manager(),
            hooks=[
            ],
        )
        return cache[session_id]
    return get_or_create_agent
get_or_create_agent = agent_factory()


def _extract_prompt(payload: dict):
    """Accept harness-style messages[], tool_results[], or plain prompt string payloads."""
    if "messages" in payload:
        return payload["messages"]
    if "tool_results" in payload:
        return [{"role": "user", "content": [{"toolResult": {
            "toolUseId": tr["toolUseId"],
            "status": tr.get("status", "success"),
            "content": tr.get("content", []),
        }} for tr in payload["tool_results"]]}]
    return payload.get("prompt", "")


def _has_inline_function_call(messages) -> bool:
    """Return True if messages contains an assistant toolUse for an inline function tool."""
    if not _INLINE_FUNCTION_NAMES or not isinstance(messages, list):
        return False
    for msg in messages:
        if msg.get("role") == "assistant":
            for block in msg.get("content", []):
                if isinstance(block, dict) and block.get("toolUse", {}).get("name") in _INLINE_FUNCTION_NAMES:
                    return True
    return False


def _is_inline_function_call(event: dict) -> bool:
    """Check if a contentBlockStart event is for an inline function tool."""
    if not _INLINE_FUNCTION_NAMES:
        return False
    cbs = event.get("contentBlockStart", {})
    start = cbs.get("start", {})
    tool_use = start.get("toolUse") if isinstance(start, dict) else None
    return tool_use is not None and tool_use.get("name") in _INLINE_FUNCTION_NAMES



@app.entrypoint
async def invoke(payload, context):
    log.info("Invoking Agent.....")


    session_id = getattr(context, 'session_id', 'default-session')
    agent = get_or_create_agent(session_id)

    prompt = _extract_prompt(payload)


    async for event in agent.stream_async(
        prompt,
    ):
        if not isinstance(event, dict) or "event" not in event:
            continue
        cbs = event["event"].get("contentBlockStart")
        if cbs is not None and not cbs.get("start"):
            continue
        yield event


if __name__ == "__main__":
    app.run()
