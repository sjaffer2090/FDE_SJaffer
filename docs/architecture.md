# Architecture

## One question, step by step

```mermaid
sequenceDiagram
    participant U as User
    participant G as LangGraph agent
    participant M as Planner (rules or Bedrock)
    participant C as Policy code
    participant A as Approver
    participant W as Warehouse
    U->>G: Spoilage rate by driver
    G->>G: Screen for injection
    G->>M: Question
    M-->>G: {metric, dimensions}
    G->>C: May this role ask this?
    C-->>G: Yes, with approval and row filters
    G->>A: Paused: personal data
    A-->>G: Approve
    G->>W: Compiled, guarded SELECT
    W-->>G: Rows
    G-->>U: Answer, definition, lineage
```

Each step is a LangGraph node. That gives two things a plain function would not: a run can stop for hours while a person decides, and every step can be logged on its own.

## Where each kind of question goes

| Question | Route | Why |
| --- | --- | --- |
| "Spoilage rate by carrier" | Semantic layer | One agreed definition, computed by the warehouse |
| "What did sensor S10 affect?" | Knowledge graph | A walk over relationships, not an aggregate |
| "How long do I pre-cool?" | Documents | The rule is in prose |
| Anything else | Refused | A clear no beats a confident guess |

## The semantic layer is the contract

```mermaid
flowchart TD
    Y[semantic/model.yaml] --> D[DuckDB SQL<br/>local demo and tests]
    Y --> S[Snowflake semantic view<br/>Cortex Analyst, CoCo]
    Y --> B[Unity Catalog metric views<br/>Genie]
    Y --> P[Planner vocabulary]
    Y --> K[Lineage in the knowledge graph]
```

A test fails if the generated SQL files fall out of step with the YAML. Joins are declared only from the "many" side, so a query that would double count can't be compiled.

## Metadata decides what the agent may touch

A second LangGraph workflow runs four checks in parallel: completeness, schema drift, sensitivity and freshness. The sensitivity check samples the data itself, because a missing PII tag means that a masking policy silently does nothing. Tables with a blocking finding are withheld from the agent. A person approves tag fixes, and approval does not restore trust: the corrected catalog has to pass a new review.

## Telemetry

Each sensor signs its readings with its own key, derived from a master key. The gateway checks identity, signature, time and sequence. A second check then looks at how the values behave, because a broken sensor signs wrong values perfectly well.

## Watching it run

Each question is one trace, with a span per step. Spans hold sizes, times and outcomes, never the question or the answer. Set `OTEL_EXPORTER_OTLP_ENDPOINT` to send them to any OpenTelemetry collector.

## The call assistant

```mermaid
flowchart LR
    T[Finished sentence] --> R[Remove personal data] --> F[Extract facts] --> D[Dispatch rules in code]
    D --> S[Suggestion and next question] --> H[Human agent decides]
```

It reuses the document search and the redaction. The eight sample calls were written together with the rules, so they show the behaviour and do not measure accuracy on real speech.

## Document intake

```mermaid
flowchart LR
    T[Text of the page] --> R[Reader copies values] --> C{Checks in code}
    C -- all fine --> F[File the record]
    C -- doubtful --> P[Person corrects or accepts] --> C
```

The reader returns each value with the words it came from. Code then asks three questions: is it on the page, is it well formed, and does it agree with the warehouse? A correction goes through the same checks, so a reviewer's typing mistake is caught too. A value can only be accepted against the warehouse if the reviewer was shown that exact difference.

## The incident team

```mermaid
flowchart LR
    L[Lead] --> S[One specialist:<br/>telemetry, operations or equipment] --> C{Challenger}
    C -- objection --> L
    C -- none, or nobody left to ask --> A[Proposed actions] --> H[Person approves]
```

Each specialist sees only its own data and works at most once, so the loop always ends. The challenger wants two independent sources, a test of every rival cause and a clear lead. If it isn't satisfied, the team says that the cause is not proven.

## AI assistants

The [MCP server](mcp.md) hands an assistant's typed query to the same agent. It skips only the planner, because the assistant has already chosen the metric.

## Known limits

- Paused approvals are held in memory. The audit log can go to S3, but approvals need a durable LangGraph checkpointer before real use.
- The offline planner matches keywords. It is a baseline, and the Bedrock planner is the intended upgrade.
- The prompt-injection screen matches patterns, so it can be worded around. See the [threat model](threat-model.md).
- The bundled document set is small: 35 chunks.
