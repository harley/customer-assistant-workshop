import base64
import json
import os
import threading
import time
from collections.abc import Callable

import httpx
from bedrock_agentcore.identity.auth import requires_access_token
from mcp.client.streamable_http import streamablehttp_client
from strands.tools.mcp.mcp_client import MCPClient


GATEWAY_URL_ENV = "AGENTCORE_GATEWAY_WORKSHOP_GATEWAY_URL"
GATEWAY_CREDENTIAL_PROVIDER = "workshop-gateway-oauth"
GATEWAY_SCOPES = ["workshop-gateway/invoke"]


def get_gateway_url() -> str:
    """Return the MCP URL injected by the AgentCore deployment."""
    gateway_url = os.environ.get(GATEWAY_URL_ENV, "").strip()
    if not gateway_url:
        raise RuntimeError(f"Missing required environment variable: {GATEWAY_URL_ENV}")
    gateway_url = gateway_url.rstrip("/")
    return gateway_url if gateway_url.endswith("/mcp") else f"{gateway_url}/mcp"


@requires_access_token(
    provider_name=GATEWAY_CREDENTIAL_PROVIDER,
    into="access_token",
    scopes=GATEWAY_SCOPES,
    auth_flow="M2M",
)
def get_gateway_access_token(*, access_token: str) -> str:
    """Obtain a short-lived Gateway token from AgentCore Identity."""
    return access_token


@requires_access_token(
    provider_name=GATEWAY_CREDENTIAL_PROVIDER,
    into="access_token",
    scopes=GATEWAY_SCOPES,
    auth_flow="M2M",
    force_authentication=True,
)
def force_gateway_access_token(*, access_token: str) -> str:
    """Bypass the token-vault cache after the Gateway rejects a token."""
    return access_token


def _jwt_expiry(access_token: str) -> float | None:
    """Read the unverified JWT expiry for refresh scheduling."""
    try:
        payload = access_token.split(".")[1]
        payload += "=" * (-len(payload) % 4)
        expiry = json.loads(base64.urlsafe_b64decode(payload))["exp"]
        return float(expiry)
    except (IndexError, KeyError, TypeError, ValueError, json.JSONDecodeError):
        return None


class RefreshingBearerAuth(httpx.Auth):
    """Refresh the M2M bearer token before expiry and once after a 401."""

    def __init__(
        self,
        token_supplier: Callable[[], str] = get_gateway_access_token,
        force_token_supplier: Callable[[], str] = force_gateway_access_token,
    ):
        self._token_supplier = token_supplier
        self._force_token_supplier = force_token_supplier
        self._token = ""
        self._expires_at = 0.0
        self._lock = threading.Lock()

    def _valid_token(self, *, force_refresh: bool = False) -> str:
        with self._lock:
            if force_refresh or not self._token or time.time() >= self._expires_at - 60:
                supplier = self._force_token_supplier if force_refresh else self._token_supplier
                self._token = supplier()
                self._expires_at = _jwt_expiry(self._token) or (time.time() + 300)
            return self._token

    def auth_flow(self, request: httpx.Request):
        request.headers["Authorization"] = f"Bearer {self._valid_token()}"
        response = yield request
        if response.status_code == 401:
            request.headers["Authorization"] = (
                f"Bearer {self._valid_token(force_refresh=True)}"
            )
            yield request


def create_gateway_transport():
    """Build an authenticated Streamable HTTP transport for the workshop Gateway."""
    return streamablehttp_client(
        get_gateway_url(),
        auth=RefreshingBearerAuth(),
    )


def get_streamable_http_mcp_client() -> MCPClient:
    """Return the authenticated workshop Gateway as a Strands tool provider."""
    return MCPClient(
        create_gateway_transport,
        application_name="CustomerAssistantAgent",
    )
