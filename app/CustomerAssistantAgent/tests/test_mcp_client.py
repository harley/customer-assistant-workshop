import os
import sys
import types
import unittest
from unittest.mock import Mock, patch

import httpx


def _identity_decorator(**_kwargs):
    return lambda function: function


auth_module = types.ModuleType("bedrock_agentcore.identity.auth")
auth_module.requires_access_token = _identity_decorator
streamable_http_module = types.ModuleType("mcp.client.streamable_http")
streamable_http_module.streamablehttp_client = Mock()


class _MCPClient:
    def __init__(self, transport_callable, **_kwargs):
        self._transport_callable = transport_callable


mcp_client_module = types.ModuleType("strands.tools.mcp.mcp_client")
mcp_client_module.MCPClient = _MCPClient

with patch.dict(
    sys.modules,
    {
        "bedrock_agentcore.identity.auth": auth_module,
        "mcp.client.streamable_http": streamable_http_module,
        "strands.tools.mcp.mcp_client": mcp_client_module,
    },
):
    from mcp_client import client


class GatewayMcpClientTests(unittest.TestCase):
    def test_gateway_url_adds_mcp_path_to_agentcore_base_url(self):
        with patch.dict(
            os.environ,
            {client.GATEWAY_URL_ENV: "https://example.gateway.invalid"},
            clear=True,
        ):
            self.assertEqual(
                client.get_gateway_url(),
                "https://example.gateway.invalid/mcp",
            )

    def test_gateway_url_does_not_duplicate_existing_mcp_path(self):
        gateway_url = "https://example.gateway.invalid/mcp"
        with patch.dict(
            os.environ,
            {client.GATEWAY_URL_ENV: gateway_url},
            clear=True,
        ):
            self.assertEqual(client.get_gateway_url(), gateway_url)

    def test_gateway_url_requires_runtime_discovery_variable(self):
        with patch.dict(os.environ, {}, clear=True):
            with self.assertRaisesRegex(RuntimeError, client.GATEWAY_URL_ENV):
                client.get_gateway_url()

    def test_transport_uses_refreshing_auth_without_exposing_token_in_url(self):
        gateway_url = "https://example.gateway.invalid/mcp"
        with (
            patch.dict(os.environ, {client.GATEWAY_URL_ENV: gateway_url}, clear=True),
            patch.object(
                client,
                "streamablehttp_client",
                return_value="transport",
            ) as transport,
        ):
            result = client.create_gateway_transport()

        self.assertEqual(result, "transport")
        args, kwargs = transport.call_args
        self.assertEqual(args, (gateway_url,))
        self.assertIsInstance(kwargs["auth"], client.RefreshingBearerAuth)

    def test_auth_refreshes_and_retries_once_after_401(self):
        normal_token = Mock(return_value="first-token")
        forced_token = Mock(return_value="refreshed-token")
        auth = client.RefreshingBearerAuth(normal_token, forced_token)
        request = httpx.Request("POST", "https://example.invalid/mcp")
        flow = auth.auth_flow(request)

        first_request = next(flow)
        self.assertEqual(first_request.headers["Authorization"], "Bearer first-token")

        retry_request = flow.send(httpx.Response(401, request=first_request))
        self.assertEqual(
            retry_request.headers["Authorization"],
            "Bearer refreshed-token",
        )
        normal_token.assert_called_once_with()
        forced_token.assert_called_once_with()

        with self.assertRaises(StopIteration):
            flow.send(httpx.Response(200, request=retry_request))

    def test_client_refreshes_token_when_transport_connection_starts(self):
        gateway_client = client.get_streamable_http_mcp_client()

        self.assertIs(
            gateway_client._transport_callable,
            client.create_gateway_transport,
        )


if __name__ == "__main__":
    unittest.main()
