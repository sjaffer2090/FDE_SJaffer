---
name: semantic-model-change
description: Add or change a metric or dimension in the cold-chain semantic model and regenerate the Snowflake and Databricks definitions.
tools:
  - read
  - write
  - bash
---

# Change the semantic model

1. Edit `src/coldchain_agent/semantic/model.yaml`. Do not edit `deploy/*/semantic_layer.sql` by hand.
2. Give the metric a one-sentence description that states the unit and what is counted.
3. If a column holds personal data, set `sensitive: true` and add the `pii` tag in `metadata/catalog.yaml`.
4. Add at least one question to `src/coldchain_agent/evals/cases.yaml`.
5. Run `uv run coldchain export`, then `uv run pytest` and `uv run coldchain eval`.
6. Show the user the diff of both generated SQL files before anyone deploys them.
