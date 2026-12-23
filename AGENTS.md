# Rules for coding agents

- Run `uv run pytest`, `uv run ruff check .` and `uv run mypy` before you call a change done.
- `semantic/model.yaml` is the only place where metrics are defined. `deploy/*/semantic_layer.sql` is generated.
- The language model must never write SQL or choose a role. Keep both decisions in code.
- Do not lower a gate in `evals/runner.py` to make a build pass.
- Use synthetic data only. Never add real customer names, data or credentials.
