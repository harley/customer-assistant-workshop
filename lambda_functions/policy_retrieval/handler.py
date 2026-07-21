"""AgentCore Gateway Lambda tool for Bedrock Knowledge Base retrieval."""

import logging
import os
from functools import lru_cache
from typing import Any

import boto3
from botocore.exceptions import BotoCoreError, ClientError


LOGGER = logging.getLogger(__name__)
LOGGER.setLevel(logging.INFO)

AWS_REGION = os.environ.get("AWS_REGION", "us-west-2")
KNOWLEDGE_BASE_ID_PARAMETER = os.environ.get(
    "KNOWLEDGE_BASE_ID_PARAMETER",
    "/app/workshop/kb/knowledge-base-id",
)
DEFAULT_NUMBER_OF_RESULTS = 5
MAX_NUMBER_OF_RESULTS = 20


@lru_cache(maxsize=1)
def _ssm_client():
    return boto3.client("ssm", region_name=AWS_REGION)


@lru_cache(maxsize=1)
def _bedrock_agent_runtime_client():
    return boto3.client("bedrock-agent-runtime", region_name=AWS_REGION)


@lru_cache(maxsize=1)
def _knowledge_base_id() -> str:
    response = _ssm_client().get_parameter(Name=KNOWLEDGE_BASE_ID_PARAMETER)
    value = response["Parameter"]["Value"].strip()
    if not value:
        raise ValueError(
            f"SSM parameter {KNOWLEDGE_BASE_ID_PARAMETER} is empty"
        )
    return value


def _required_query(event: dict[str, Any]) -> str:
    query = event.get("query")
    if not isinstance(query, str) or not query.strip():
        raise ValueError("A non-empty query is required")
    return query.strip()


def _number_of_results(event: dict[str, Any]) -> int:
    value = event.get("number_of_results", DEFAULT_NUMBER_OF_RESULTS)
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError("number_of_results must be an integer")
    if not 1 <= value <= MAX_NUMBER_OF_RESULTS:
        raise ValueError(
            f"number_of_results must be between 1 and {MAX_NUMBER_OF_RESULTS}"
        )
    return value


def _retrieval_configuration(
    event: dict[str, Any], number_of_results: int
) -> dict[str, Any]:
    vector_search: dict[str, Any] = {"numberOfResults": number_of_results}

    country_code = event.get("country_code")
    if country_code is not None:
        if not isinstance(country_code, str) or not country_code.strip():
            raise ValueError("country_code must be a non-empty string when provided")
        vector_search["filter"] = {
            "equals": {
                "key": "country",
                "value": country_code.strip().upper(),
            }
        }

    return {"vectorSearchConfiguration": vector_search}


def _format_result(result: dict[str, Any]) -> dict[str, Any]:
    content = result.get("content", {})
    location = result.get("location", {})
    return {
        "text": content.get("text", ""),
        "score": result.get("score"),
        "location": location,
        "metadata": result.get("metadata", {}),
    }


def lambda_handler(event: dict[str, Any], context: Any) -> dict[str, Any]:
    """Retrieve policy passages using the AgentCore Gateway event contract."""
    del context  # AgentCore passes metadata here; this single-tool target needs only event.

    try:
        if not isinstance(event, dict):
            raise ValueError("event must be a JSON object")

        query = _required_query(event)
        number_of_results = _number_of_results(event)
        response = _bedrock_agent_runtime_client().retrieve(
            knowledgeBaseId=_knowledge_base_id(),
            retrievalQuery={"text": query},
            retrievalConfiguration=_retrieval_configuration(
                event, number_of_results
            ),
        )
        results = [
            _format_result(result)
            for result in response.get("retrievalResults", [])
        ]
        return {
            "query": query,
            "count": len(results),
            "results": results,
        }
    except ValueError as exc:
        return {"error": {"type": "ValidationError", "message": str(exc)}}
    except (BotoCoreError, ClientError) as exc:
        LOGGER.exception("Knowledge Base retrieval failed")
        error_code = "KnowledgeBaseError"
        if isinstance(exc, ClientError):
            error_code = exc.response.get("Error", {}).get("Code", error_code)
        return {
            "error": {
                "type": error_code,
                "message": "The return policy could not be retrieved",
            }
        }
