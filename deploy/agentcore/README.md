# Deploy to Amazon Bedrock AgentCore

**Status:** the entry point is tested locally over HTTP. It has not been deployed to a live AWS account from this repo.

You need Node.js 20.12+, AWS credentials, and Docker if you want to run the container locally. This creates billable AWS resources.

```bash
npm install -g @aws/agentcore

# From the parent folder of this repo
agentcore create --name coldchain --template empty
cd coldchain
cp -r ../FDE_SJaffer ./agent-src

agentcore add runtime --name analyst --protocol HTTP \
  --build-config '{"build":"Container","buildContextPath":"agent-src","dockerfile":"deploy/agentcore/Dockerfile"}' \
  --environment-variables '{"AGENT_ROLE":"analyst","AUDIT_KEY":"replace-with-32-or-more-random-characters"}'

agentcore build
agentcore deploy
agentcore invoke --runtime analyst --payload '{"prompt":"What is the spoilage rate by trailer model?"}'
```

Remove everything afterwards:

```bash
agentcore remove all --yes && agentcore deploy --yes
```

## Settings

| Variable | Meaning |
| --- | --- |
| `AUDIT_KEY` | Required. Key that seals the audit log. For real use, load it from AWS Secrets Manager instead of a plain variable. |
| `AUDIT_BUCKET` | Optional. Copies each audit entry to S3 before the answer is returned. |
| `AGENT_ROLE` | `analyst` (default), `west_manager` or `ops_lead`. |
| `BEDROCK_MODEL_ID` | Optional. Uses a Bedrock model as the planner. Without it, the keyword planner runs. The runtime role then also needs `bedrock:InvokeModel` on that one model. |

## Before production

- Set `AUDIT_BUCKET`, and replace the in-memory checkpointer with a durable one. A runtime session can end at any time.
- Build a separate approval service. This runtime can pause a run but deliberately has no way to approve one, because the person who asks must not be the person who approves.
- Point the agent at Snowflake or Databricks instead of the bundled sample data.
