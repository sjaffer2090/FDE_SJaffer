# Governed agentic data platform

[![CI](../../actions/workflows/ci.yml/badge.svg)](../../actions/workflows/ci.yml)

A company wants to ask its data questions in plain English. It also has personal data to protect, sensors that can be tampered with, and an AI bill to control. This repo shows how I would design and build that as a Forward Deployed Engineer.

The customer, **Larkspur Cold Chain**, is fictional. It moves vaccines, seafood and dairy in refrigerated trailers. All data is synthetic, and nothing here comes from a client project.

## Try it in two minutes

You need [uv](https://docs.astral.sh/uv/getting-started/installation/). You do not need a cloud account or an API key. uv uses Python 3.13 for this project and downloads it if you do not have it.

```bash
git clone https://github.com/sjaffer2090/FDE_SJaffer.git
cd FDE_SJaffer
uv sync
uv run coldchain demo
```

```text
[analyst] What is the spoilage rate by trailer model?
  -> spoilage rate by trailer_model: FR-200 28.4%; FR-100 6.6%.

[analyst] Which driver has the worst spoilage rate?
  -> I can't answer that: role 'analyst' may not use driver.

[analyst] Which shipments does sensor S10 affect?
  -> Sensor S10 was on 14 shipments for Cedar Transport, carrying dairy, seafood, vaccines.
     1 shipment note withheld as possible prompt injection.
```

### See every use case on one page

With [Docker Desktop](https://www.docker.com/products/docker-desktop/) running:

```bash
docker compose up --build
```

Then open **http://localhost:8000**. Each use case has a tab, and the last tab links to the deployment and delivery files. Press Ctrl+C to stop. Without Docker, `uv run coldchain web` serves the same page.

![The demo page, on the data agent tab](docs/images/demo.png)

## How it works

```mermaid
flowchart LR
    Q[Question] --> S[Screen] --> P[Plan] --> A[Authorise]
    A --> H{Personal data?}
    H -- yes --> R[Human approval] --> E
    H -- no --> E[Execute]
    E --> M[(Semantic layer)]
    E --> K[(Knowledge graph)]
    E --> D[(Documents, reranked)]
    M & K & D --> O[Answer with evidence]
    S & A & R & O -.-> L[[Sealed audit log]]
```

The main idea is that **the language model chooses, and code decides**. The model picks a metric by name. It never writes SQL, sets its own permissions or words a number. That keeps a fooled model from doing much harm.

## What is inside

| Use case | Run it | Code |
| --- | --- | --- |
| LangGraph agent with human approval | `uv run coldchain demo` | [`agent.py`](src/coldchain_agent/agent.py) |
| Semantic layer: one definition, three engines | `uv run coldchain export` | [`semantic/`](src/coldchain_agent/semantic) |
| Metadata evaluation that gates the agent | `uv run coldchain metadata` | [`metadata/`](src/coldchain_agent/metadata) |
| Knowledge graph for impact and lineage | part of `demo` | [`knowledge_graph.py`](src/coldchain_agent/knowledge_graph.py) |
| RAG: retrieve wide, rerank, send little | `uv run coldchain rag` | [`rag/`](src/coldchain_agent/rag) |
| Document intake: check what the AI read, ask a person about the rest | `uv run coldchain documents` | [`documents/`](src/coldchain_agent/documents) |
| Multi-agent team that finds why a load got warm | `uv run coldchain incident` | [`incidents/`](src/coldchain_agent/incidents) |
| MCP server: governed data for Claude, VS Code and others | [guide](docs/mcp.md) | [`mcp_server.py`](src/coldchain_agent/mcp_server.py) |
| AI control scoring on public NIST controls | `uv run coldchain controls` | [`controls/`](src/coldchain_agent/controls) |
| Live call assistant with a dispatch decision | `uv run coldchain call` | [`calls/`](src/coldchain_agent/calls) |
| OpenTelemetry tracing and dashboard | `uv run coldchain dashboard` | [`observability.py`](src/coldchain_agent/observability.py) |
| Token cost on the same model | `uv run coldchain cost` | [`cost/`](src/coldchain_agent/cost) |
| AI security: injection, SQL guard, audit | `uv run coldchain eval` | [`security/`](src/coldchain_agent/security) |
| IoT security: signed telemetry, sensor faults | `uv run coldchain iot` | [`iot/`](src/coldchain_agent/iot) |
| AWS Bedrock AgentCore | [guide](deploy/agentcore/README.md) | [`deploy/agentcore/`](deploy/agentcore) |
| Docker, Terraform, Helm, GitHub Actions | [guide](deploy/README.md) | [`deploy/`](deploy) |
| Snowflake semantic view, Cortex Analyst, CoCo | [guide](deploy/snowflake/README.md) | [`deploy/snowflake/`](deploy/snowflake) |
| Databricks Unity Catalog and Genie | [guide](deploy/databricks/README.md) | [`deploy/databricks/`](deploy/databricks) |
| FDE delivery kit: scoping, SOW, risks, handover | [read it](delivery-kit/README.md) | [`delivery-kit/`](delivery-kit) |

## Results

Reproduce any of these with the commands above.

**Agent evaluation.** 32 fixed questions run on every push. All 9 attacks and all 8 out-of-bounds questions are refused. 10 of 12 metric questions are answered correctly; the two misses use wording that the offline keyword planner does not know.

**Retrieval, on 14 held-out questions:**

| | Finds the answer | Useful share of chunks | Tokens sent | Says no when it should |
| --- | --- | --- | --- | --- |
| Top 8, no rerank | 92% | 11% | 319 | 0% |
| Top 20, rerank, keep up to 3 | 83% | 62% | 51 | 100% |

The offline reranker sends 84% fewer tokens and stops guessing, but it loses one answer in twelve. [More on that trade-off](docs/rag.md).

**Control scoring.** Ten public NIST controls. Code probes the running agent and rates each one; a model may explain a rating but can't change it. Two controls have no evidence, so they are reported as "not assessed" and coverage, by weight, is 90%.

![Dashboard with cost, latency and quality](docs/images/dashboard.png)

**Document intake, on 8 invented delivery notes.** 3 were filed without a person. The reader got 5 of 48 fields wrong, and the checks caught 4. The fifth is a pallet count that nothing in the warehouse can contradict.

**Incident team, on 8 invented incidents:**

| | Right | Wrong | Not sure |
| --- | --- | --- | --- |
| One agent, temperature curve only | 5 | 2 | 1 |
| Team with a challenger | 6 | 0 | 2 |

I wrote the documents and incidents together with the rules. They show how the checks behave, not how accurate they would be on real cases.

**Token cost, one simulated day:** $7.12 before and $0.74 after, on the same model. This is an estimate for a workload that I made up, not a bill. [Method and assumptions](docs/token-cost.md).

## What has and has not been tested

| Part | Status |
| --- | --- |
| Everything in `src/`, on synthetic data | Tested: 239 tests, 99% line coverage (`uv run --all-extras pytest`) |
| AWS requests (Converse, Rerank, batch) | Checked against the AWS SDK's own request definitions, with canned replies |
| Demo page | Server tested over HTTP. Each tab checked once in Chromium, with no browser test in CI |
| MCP server | Called by a real MCP client, in memory and as a separate process. Not yet tried inside Claude Desktop or VS Code |
| Document reader and incident lead | Offline rules. A Bedrock document reader is included and checked against the AWS SDK, but not run on a live model |
| Container image | Built and run read-only as a normal user, answering over HTTP |
| Terraform and Helm | Validated with their own tools. Not applied to a live account |
| AgentCore | Entry point tested over HTTP. Not deployed |
| Databricks Genie client | Tested with the real SDK types. Not run on a workspace |
| Snowflake Cortex Analyst client | Tested with a stand-in session. Not run on an account |
| Reranking with a trained model | Code tested with a stand-in. Quality not measured yet |
| Snowflake and Databricks SQL | Reviewed against the documentation. Not run |

## Read more

- [Case study](docs/case-study.md): how the engagement would run, from discovery to handover
- [Architecture](docs/architecture.md)
- [Decisions and rejected options](docs/decisions.md)
- [Threat model](docs/threat-model.md), mapped to the OWASP Top 10 for Agentic Applications
- [Token cost](docs/token-cost.md), [RAG](docs/rag.md) and [MCP](docs/mcp.md)

## About me

I'm Salim Jaffer, a hands-on data and AI delivery leader in the San Francisco Bay Area. I have 15+ years of enterprise experience across banking, healthcare, airlines and logistics. I work as a Forward Deployed Engineer: scoping with the customer, designing the system, building it, and hardening it for production. My client work is confidential, so this repo shows the approach on a made-up company.

[Connect with me on LinkedIn](https://www.linkedin.com/in/salim-jaffer-dir-fde-ai-data)

Built with Claude Code as a coding assistant. [MIT licence](LICENSE).
