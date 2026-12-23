# Snowflake: semantic view, Cortex Analyst and CoCo

1. Load the four tables into `COLDCHAIN.CORE`.
2. Run `semantic_layer.sql`, generated from `semantic/model.yaml`.
3. Run `governance.sql`. It adds a PII tag with a masking policy, and row access by region.
4. Ask questions through `CortexAnalyst` in `adapters/snowflake.py`. The SQL that comes back passes through the same guard as our own before you run it.

Snowflake now recommends Cortex Agents for new work. The semantic view is what carries over, so moving means replacing the adapter and nothing else.

## CoCo (Cortex Code)

CoCo is Snowflake's coding agent. It reads `AGENTS.md` and project skills, so this repo includes both:

- `AGENTS.md` holds the rules that any coding agent should follow here.
- `.cortex/skills/semantic-model-change/SKILL.md` is a checked procedure for changing a metric.

**Status:** the client is tested with a stand-in HTTP session. The SQL is checked for structure and has not been run on a live account.
