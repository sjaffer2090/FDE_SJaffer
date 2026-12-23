# Security

This is a reference build on synthetic data, not a hosted service. To report a problem, use **Security > Report a vulnerability** on this repo. Please don't open a public issue for it.

## Checks on every push

- `ruff` with its security rules, and `mypy` in strict mode
- `pip-audit` on the locked dependencies
- `scripts/prepublish_check.py` on every file and on the full git history
- An evaluation gate that fails if any attack in the test set gets an answer

GitHub Actions are pinned to a commit.

## Known gap

The optional `rerank` extra installs `fastembed`, which pulls in Pillow. On 2026-12-23, `pip-audit` reported CVE-2026-137940 against Pillow 13.0.0, with no fixed version. This project never opens images, and the default install does not include Pillow. CI therefore audits everything except that extra. Run `uv sync --all-extras && uv run pip-audit` for the full picture.
