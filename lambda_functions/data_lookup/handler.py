"""AgentCore Gateway Lambda tools for customer, order, and product lookups."""

import logging
import os
from decimal import Decimal
from functools import lru_cache
from typing import Any

import boto3
from boto3.dynamodb.conditions import Key
from botocore.exceptions import BotoCoreError, ClientError


LOGGER = logging.getLogger(__name__)
LOGGER.setLevel(logging.INFO)

AWS_REGION = os.environ.get("AWS_REGION", "us-west-2")
CUSTOMERS_TABLE = os.environ.get("CUSTOMERS_TABLE", "workshop-customers")
ORDERS_TABLE = os.environ.get("ORDERS_TABLE", "workshop-orders")
PRODUCTS_TABLE = os.environ.get("PRODUCTS_TABLE", "workshop-products")
TOOL_NAME_DELIMITER = "___"


@lru_cache(maxsize=1)
def _dynamodb_resource():
    return boto3.resource("dynamodb", region_name=AWS_REGION)


def _table(table_name: str):
    return _dynamodb_resource().Table(table_name)


def _tool_name(context: Any) -> str:
    """Return the unprefixed AgentCore Gateway tool name from Lambda context."""
    try:
        custom = context.client_context.custom
        original_name = custom["bedrockAgentCoreToolName"]
    except (AttributeError, KeyError, TypeError) as exc:
        raise ValueError(
            "Lambda context is missing bedrockAgentCoreToolName"
        ) from exc

    if not isinstance(original_name, str) or not original_name:
        raise ValueError("bedrockAgentCoreToolName must be a non-empty string")

    return original_name.rsplit(TOOL_NAME_DELIMITER, 1)[-1]


def _required_string(event: dict[str, Any], *names: str) -> str:
    for name in names:
        value = event.get(name)
        if isinstance(value, str) and value.strip():
            return value.strip()
    accepted = " or ".join(names)
    raise ValueError(f"A non-empty {accepted} is required")


def _convert_decimals(value: Any) -> Any:
    """Convert DynamoDB Decimal values into JSON-serializable numbers."""
    if isinstance(value, Decimal):
        return int(value) if value % 1 == 0 else float(value)
    if isinstance(value, list):
        return [_convert_decimals(item) for item in value]
    if isinstance(value, dict):
        return {key: _convert_decimals(item) for key, item in value.items()}
    return value


def _order_lookup(event: dict[str, Any]) -> dict[str, Any]:
    customer_id = _required_string(event, "customer_id", "user_id")
    product_id = event.get("product_id")

    if product_id is not None:
        if not isinstance(product_id, str) or not product_id.strip():
            raise ValueError("product_id must be a non-empty string when provided")
        product_id = product_id.strip()
        response = _table(ORDERS_TABLE).get_item(
            Key={"customer_id": customer_id, "product_id": product_id}
        )
        order = response.get("Item")
        return {
            "found": order is not None,
            "order": order,
        }

    response = _table(ORDERS_TABLE).query(
        KeyConditionExpression=Key("customer_id").eq(customer_id)
    )
    orders = response.get("Items", [])
    return {
        "count": len(orders),
        "orders": orders,
    }


def _user_lookup(event: dict[str, Any]) -> dict[str, Any]:
    customer_id = _required_string(event, "customer_id", "user_id")
    response = _table(CUSTOMERS_TABLE).get_item(
        Key={"customer_id": customer_id}
    )
    customer = response.get("Item")
    return {
        "found": customer is not None,
        "customer": customer,
    }


def _product_lookup(event: dict[str, Any]) -> dict[str, Any]:
    product_id = _required_string(event, "product_id")
    response = _table(PRODUCTS_TABLE).get_item(Key={"product_id": product_id})
    product = response.get("Item")
    return {
        "found": product is not None,
        "product": product,
    }


TOOL_HANDLERS = {
    "order_lookup": _order_lookup,
    "user_lookup": _user_lookup,
    "product_lookup": _product_lookup,
}


def lambda_handler(event: dict[str, Any], context: Any) -> dict[str, Any]:
    """Handle an AgentCore Gateway Lambda target invocation.

    Gateway tool arguments arrive directly in ``event``. The selected tool name
    is supplied in ``context.client_context.custom``.
    """
    try:
        if not isinstance(event, dict):
            raise ValueError("event must be a JSON object")

        tool_name = _tool_name(context)
        handler = TOOL_HANDLERS.get(tool_name)
        if handler is None:
            supported = ", ".join(sorted(TOOL_HANDLERS))
            raise ValueError(
                f"Unsupported tool '{tool_name}'. Supported tools: {supported}"
            )

        return _convert_decimals(handler(event))
    except ValueError as exc:
        return {"error": {"type": "ValidationError", "message": str(exc)}}
    except (BotoCoreError, ClientError) as exc:
        LOGGER.exception("DynamoDB lookup failed")
        error_code = "DynamoDBError"
        if isinstance(exc, ClientError):
            error_code = exc.response.get("Error", {}).get("Code", error_code)
        return {
            "error": {
                "type": error_code,
                "message": "The DynamoDB lookup could not be completed",
            }
        }
