"""Streamlit UI for the deployed Returns & Refunds AgentCore runtime."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import uuid
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import boto3
import streamlit as st
from botocore.config import Config
from botocore.exceptions import (
    BotoCoreError,
    ClientError,
    ConnectTimeoutError,
    EndpointConnectionError,
    ReadTimeoutError,
)


AWS_REGION = "us-west-2"
PROJECT_ROOT = Path(__file__).resolve().parents[1]
COGNITO_CONFIG_PATH = PROJECT_ROOT / "cognito_config.json"
AGENTCORE_CONFIG_PATH = PROJECT_ROOT / "agentcore" / "agentcore.json"
DEPLOYED_STATE_PATH = PROJECT_ROOT / "agentcore" / ".cli" / "deployed-state.json"

DEFAULT_EMAIL = ""
DEFAULT_PASSWORD = ""
WELCOME_MESSAGE = (
    "Hello! I'm your Returns & Refunds Assistant. I can help you look up "
    "orders, check return eligibility, calculate refunds and answer policy "
    "questions. How can I help you today?"
)

AWS_CLIENT_CONFIG = Config(
    connect_timeout=10,
    read_timeout=300,
    retries={"max_attempts": 3, "mode": "standard"},
)


st.set_page_config(page_title="Returns & Refunds Assistant", page_icon="💬")


@st.cache_data
def load_project_config() -> dict[str, str]:
    """Load Cognito IDs and the deployed Runtime ARN from project state."""
    with COGNITO_CONFIG_PATH.open(encoding="utf-8") as config_file:
        cognito_config = json.load(config_file)

    with AGENTCORE_CONFIG_PATH.open(encoding="utf-8") as config_file:
        agentcore_config = json.load(config_file)

    with DEPLOYED_STATE_PATH.open(encoding="utf-8") as state_file:
        deployed_state = json.load(state_file)

    runtime_names = [runtime["name"] for runtime in agentcore_config.get("runtimes", [])]
    target_name = agentcore_config.get("defaultTarget", "default")
    target = deployed_state.get("targets", {}).get(target_name, {})
    deployed_runtimes = target.get("resources", {}).get("runtimes", {})

    runtime_arn = None
    for runtime_name in runtime_names:
        runtime_arn = deployed_runtimes.get(runtime_name, {}).get("runtimeArn")
        if runtime_arn:
            break

    if not runtime_arn:
        raise ValueError(
            f"No deployed Runtime ARN was found in {DEPLOYED_STATE_PATH}. "
            "Deploy the agent before starting the UI."
        )

    required_cognito_keys = ("user_pool_id", "client_id")
    missing_keys = [key for key in required_cognito_keys if not cognito_config.get(key)]
    if missing_keys:
        raise ValueError(
            f"Missing Cognito configuration value(s): {', '.join(missing_keys)}"
        )

    ui_client_id = cognito_config.get("ui_client_id")
    auth_client_id = ui_client_id or cognito_config["client_id"]
    # A dedicated public UI client has no secret. Only fall back to the gateway
    # client's secret when an older configuration has no UI-specific client.
    auth_client_secret = (
        cognito_config.get("ui_client_secret", "")
        if ui_client_id
        else cognito_config.get("client_secret", "")
    )

    return {
        "user_pool_id": cognito_config["user_pool_id"],
        "client_id": auth_client_id,
        "client_secret": auth_client_secret,
        # InvokeAgentRuntime uses the deployed Runtime ARN as its endpoint identifier.
        "agent_runtime_arn": runtime_arn,
    }


@st.cache_resource
def cognito_client():
    return boto3.client(
        "cognito-idp",
        region_name=AWS_REGION,
        config=AWS_CLIENT_CONFIG,
    )


@st.cache_resource
def agentcore_client():
    return boto3.client(
        "bedrock-agentcore",
        region_name=AWS_REGION,
        config=AWS_CLIENT_CONFIG,
    )


def secret_hash(username: str, client_id: str, client_secret: str) -> str:
    """Return Cognito SECRET_HASH for app clients that have a client secret."""
    digest = hmac.new(
        client_secret.encode("utf-8"),
        f"{username}{client_id}".encode("utf-8"),
        hashlib.sha256,
    ).digest()
    return base64.b64encode(digest).decode("utf-8")


def auth_parameters(username: str, password: str, config: dict[str, str]) -> dict[str, str]:
    parameters = {"USERNAME": username, "PASSWORD": password}
    if config["client_secret"]:
        parameters["SECRET_HASH"] = secret_hash(
            username,
            config["client_id"],
            config["client_secret"],
        )
    return parameters


def challenge_responses(
    username: str,
    new_password: str,
    config: dict[str, str],
) -> dict[str, str]:
    responses = {"USERNAME": username, "NEW_PASSWORD": new_password}
    if config["client_secret"]:
        responses["SECRET_HASH"] = secret_hash(
            username,
            config["client_id"],
            config["client_secret"],
        )
    return responses


def complete_authentication(username: str, auth_result: dict[str, Any]) -> None:
    st.session_state.auth_tokens = {
        key: auth_result[key]
        for key in ("AccessToken", "IdToken", "RefreshToken", "ExpiresIn", "TokenType")
        if key in auth_result
    }
    st.session_state.user_email = username
    st.session_state.session_id = f"streamlit-{uuid.uuid4()}"
    st.session_state.messages = [{"role": "assistant", "content": WELCOME_MESSAGE}]
    st.session_state.pop("challenge_session", None)
    st.session_state.pop("challenge_username", None)


def friendly_aws_error(error: Exception, operation: str) -> str:
    if isinstance(error, (ConnectTimeoutError, EndpointConnectionError)):
        return f"Could not connect to AWS while {operation}. Check your network and try again."
    if isinstance(error, ReadTimeoutError):
        return f"AWS timed out while {operation}. Please try again."
    if isinstance(error, ClientError):
        code = error.response.get("Error", {}).get("Code", "AWS error")
        message = error.response.get("Error", {}).get("Message", str(error))
        if code in {"NotAuthorizedException", "UserNotFoundException"}:
            return "Incorrect email or password."
        if code == "InvalidParameterException" and "USER_PASSWORD_AUTH" in message:
            return (
                "This Cognito app client does not have USER_PASSWORD_AUTH enabled. "
                "Enable ALLOW_USER_PASSWORD_AUTH on the configured app client and try again."
            )
        return f"{operation.capitalize()} failed ({code}): {message}"
    return f"{operation.capitalize()} failed: {error}"


def render_login(config: dict[str, str]) -> None:
    st.title("Returns & Refunds Assistant")
    st.subheader("Sign in")

    with st.form("login_form"):
        email = st.text_input("Email", value=DEFAULT_EMAIL)
        password = st.text_input("Password", value=DEFAULT_PASSWORD, type="password")
        submitted = st.form_submit_button("Log in", type="primary")

    if not submitted:
        return

    username = email.strip()
    if not username or not password:
        st.error("Enter both your email and password.")
        return

    try:
        response = cognito_client().initiate_auth(
            AuthFlow="USER_PASSWORD_AUTH",
            ClientId=config["client_id"],
            AuthParameters=auth_parameters(username, password, config),
        )
    except (BotoCoreError, ClientError) as error:
        st.error(friendly_aws_error(error, "signing in"))
        return

    if response.get("ChallengeName") == "NEW_PASSWORD_REQUIRED":
        st.session_state.challenge_session = response["Session"]
        st.session_state.challenge_username = username
        st.rerun()

    auth_result = response.get("AuthenticationResult")
    if not auth_result:
        st.error(f"Unsupported Cognito challenge: {response.get('ChallengeName', 'unknown')}")
        return

    complete_authentication(username, auth_result)
    st.rerun()


def render_new_password_form(config: dict[str, str]) -> None:
    username = st.session_state.challenge_username
    st.title("Returns & Refunds Assistant")
    st.subheader("Set a new password")
    st.info("Cognito requires a permanent password before your first sign-in can finish.")

    with st.form("new_password_form"):
        new_password = st.text_input("New password", type="password")
        confirm_password = st.text_input("Confirm new password", type="password")
        submitted = st.form_submit_button("Set New Password", type="primary")

    if not submitted:
        return
    if not new_password:
        st.error("Enter a new password.")
        return
    if new_password != confirm_password:
        st.error("The passwords do not match.")
        return

    try:
        response = cognito_client().respond_to_auth_challenge(
            ClientId=config["client_id"],
            ChallengeName="NEW_PASSWORD_REQUIRED",
            Session=st.session_state.challenge_session,
            ChallengeResponses=challenge_responses(username, new_password, config),
        )
    except (BotoCoreError, ClientError) as error:
        st.error(friendly_aws_error(error, "setting the new password"))
        return

    auth_result = response.get("AuthenticationResult")
    if not auth_result:
        st.error(f"Unsupported Cognito challenge: {response.get('ChallengeName', 'unknown')}")
        return

    complete_authentication(username, auth_result)
    st.rerun()


def decoded_runtime_chunks(response: dict[str, Any]) -> Iterator[Any]:
    """Decode the Runtime stream, yielding parsed JSON values or raw chunk text."""
    body = response["response"]
    chunks = body.iter_lines(chunk_size=10) if hasattr(body, "iter_lines") else body

    for chunk in chunks:
        if not chunk:
            continue
        if isinstance(chunk, dict) and "chunk" in chunk:
            chunk = chunk["chunk"].get("bytes", b"")
        if isinstance(chunk, bytes):
            chunk = chunk.decode("utf-8")

        chunk_text = str(chunk).strip()
        if chunk_text.startswith("data:"):
            chunk_text = chunk_text[5:].lstrip()
        if not chunk_text:
            continue

        try:
            yield json.loads(chunk_text)
        except json.JSONDecodeError:
            yield chunk_text


def extract_response_text(value: Any) -> str | None:
    """Extract user-facing text from Strands/AgentCore streaming event objects."""
    if isinstance(value, str):
        return value
    if not isinstance(value, dict):
        return str(value)

    delta = (
        value.get("event", {})
        .get("contentBlockDelta", {})
        .get("delta", {})
        .get("text")
    )
    if isinstance(delta, str):
        return delta

    for key in ("text", "output", "response"):
        if isinstance(value.get(key), str):
            return value[key]
    return None


def displayable_runtime_chunks(response: dict[str, Any]) -> Iterator[str]:
    for value in decoded_runtime_chunks(response):
        text = extract_response_text(value)
        if text is not None:
            yield text


def invoke_agent(prompt: str, config: dict[str, str]) -> dict[str, Any]:
    email = st.session_state.user_email
    actor_id = email.split("@", maxsplit=1)[0]
    return agentcore_client().invoke_agent_runtime(
        agentRuntimeArn=config["agent_runtime_arn"],
        runtimeSessionId=st.session_state.session_id,
        runtimeUserId=actor_id,
        contentType="application/json",
        accept="text/event-stream",
        payload=json.dumps({"prompt": prompt}).encode("utf-8"),
    )


def logout() -> None:
    access_token = st.session_state.get("auth_tokens", {}).get("AccessToken")
    if access_token:
        try:
            cognito_client().global_sign_out(AccessToken=access_token)
        except (BotoCoreError, ClientError):
            # Local logout must still succeed if token revocation is unavailable.
            pass

    for key in (
        "auth_tokens",
        "user_email",
        "session_id",
        "messages",
        "challenge_session",
        "challenge_username",
    ):
        st.session_state.pop(key, None)
    st.rerun()


def render_chat(config: dict[str, str]) -> None:
    st.title("Returns & Refunds Assistant")

    with st.sidebar:
        st.subheader("Session")
        st.write(f"**User:** {st.session_state.user_email}")
        st.code(st.session_state.session_id, language=None)
        st.button("Log out", on_click=logout, use_container_width=True)

    if "messages" not in st.session_state:
        st.session_state.messages = [{"role": "assistant", "content": WELCOME_MESSAGE}]

    for message in st.session_state.messages:
        with st.chat_message(message["role"]):
            st.markdown(message["content"])

    prompt = st.chat_input("Ask about an order, return, refund, or policy")
    if not prompt:
        return

    st.session_state.messages.append({"role": "user", "content": prompt})
    with st.chat_message("user"):
        st.markdown(prompt)

    with st.chat_message("assistant"):
        try:
            response = invoke_agent(prompt, config)
            assistant_response = st.write_stream(displayable_runtime_chunks(response))
            if not assistant_response:
                assistant_response = "The agent returned an empty response. Please try again."
                st.warning(assistant_response)
        except (BotoCoreError, ClientError) as error:
            assistant_response = friendly_aws_error(error, "contacting the assistant")
            st.error(assistant_response)
        except Exception as error:
            assistant_response = f"The response stream failed: {error}"
            st.error(assistant_response)

    st.session_state.messages.append(
        {"role": "assistant", "content": str(assistant_response)}
    )


def main() -> None:
    try:
        config = load_project_config()
    except (OSError, json.JSONDecodeError, KeyError, ValueError) as error:
        st.title("Returns & Refunds Assistant")
        st.error(f"Could not load project configuration: {error}")
        st.stop()

    if "challenge_session" in st.session_state:
        render_new_password_form(config)
    elif "auth_tokens" not in st.session_state:
        render_login(config)
    else:
        render_chat(config)


if __name__ == "__main__":
    main()
