# One image for AgentCore Runtime and for Kubernetes. Build from the repository root.
# AgentCore runs ARM64 by default: docker buildx build --platform linux/arm64 -f deploy/agentcore/Dockerfile .
FROM python:3.13-slim AS build
WORKDIR /app
RUN pip install --no-cache-dir "uv==0.11.*"
COPY pyproject.toml uv.lock README.md ./
COPY src ./src
RUN uv sync --frozen --no-dev --extra aws --extra otlp --no-editable

FROM python:3.13-slim
WORKDIR /app
RUN useradd --system --uid 10001 agent
COPY --from=build /app/.venv ./.venv
COPY deploy/agentcore/main.py ./
USER 10001
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
EXPOSE 8080
CMD ["/app/.venv/bin/python", "main.py"]
