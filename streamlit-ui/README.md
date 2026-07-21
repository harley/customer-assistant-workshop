# Streamlit operator client

This local UI signs administrators in through Cognito and invokes the deployed
Customer Assistant AgentCore runtime. It reads deployment state from
`agentcore/.cli/deployed-state.json` and never stores AWS credentials itself.

## Configure

Install the UI dependencies and create the ignored Cognito configuration:

```bash
python -m pip install -r streamlit-ui/requirements.txt
cp cognito_config.example.json cognito_config.json
```

Fill `cognito_config.json` with the workshop user pool and app-client values.
Prefer a dedicated public UI client without a secret. The fallback secret fields
support older workshop setups and remain in the ignored local file.

Deploy the runtime before starting the UI, then run Streamlit through the
project-scoped AWS environment wrapper:

```bash
scripts/with-aws-env streamlit run streamlit-ui/streamlit_app.py
```

The login form intentionally has no committed default email or password.
