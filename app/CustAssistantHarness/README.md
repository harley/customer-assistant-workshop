# Managed harness template

`harness.example.json` preserves the workshop's managed AgentCore harness shape
without publishing live Gateway, token-vault, account, or credential-provider
identifiers.

To use it locally:

1. Copy it to `harness.json` and replace every `replace-me` value and the fake
   account ID with resources from your deployment.
2. Add the harness entry to the `harnesses` array in
   `agentcore/agentcore.json`.
3. Run `scripts/with-aws-env agentcore validate` before deployment.

Do not commit the populated local harness file.
