"""Amazon Bedrock AgentCore Runtime entry point.

AgentCore calls POST /invocations with {"prompt": "..."} and checks GET /ping. The SDK serves both.
"""

from __future__ import annotations

import os
from typing import Any

from bedrock_agentcore import BedrockAgentCoreApp

from coldchain_agent.adapters.aws import S3AuditSink
from coldchain_agent.agent import DataAgent, demo_agent
from coldchain_agent.observability import configure
from coldchain_agent.planner import BedrockPlanner
from coldchain_agent.semantic.model import load_model

app = BedrockAgentCoreApp()


def build_agent() -> DataAgent:
    if os.environ.get("OTEL_EXPORTER_OTLP_ENDPOINT"):
        configure()
    key = os.environ["AUDIT_KEY"].encode()
    if len(key) < 32:
        raise ValueError("AUDIT_KEY must be at least 32 bytes")
    planner = sink = None
    if bucket := os.environ.get("AUDIT_BUCKET"):
        import boto3

        sink = S3AuditSink(boto3.client("s3"), bucket)
    if model_id := os.environ.get("BEDROCK_MODEL_ID"):
        import boto3

        planner = BedrockPlanner(load_model(), boto3.client("bedrock-runtime"), model_id)
    return demo_agent(key, planner, sink)


agent = build_agent()
# The role comes from the deployment, never from the request, so a caller can't promote
# themselves. Deploy one runtime per role, each with its own IAM or JWT authoriser.
ROLE = os.environ.get("AGENT_ROLE", "analyst")


@app.entrypoint
def invoke(payload: dict[str, Any]) -> dict[str, Any]:
    prompt = payload.get("prompt")
    if not isinstance(prompt, str) or not prompt.strip():
        return {"status": "refused", "answer": "Send a non-empty 'prompt' string."}
    reply = agent.ask(prompt, ROLE)
    # Internal details such as SQL stay in the audit log.
    return {k: reply[k] for k in ("status", "answer", "thread_id")}


if __name__ == "__main__":
    app.run()
