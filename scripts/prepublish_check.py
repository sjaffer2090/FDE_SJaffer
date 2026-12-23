"""Look for things that must not be published. Run it before every push to a public repo.

    python scripts/prepublish_check.py --terms path/to/private-terms.txt

The terms file lists one private word or phrase per line, such as customer names. Keep it outside
the repo: a public list of customer names is itself a leak.
"""

from __future__ import annotations

import argparse
import re
import subprocess
import sys
from pathlib import Path

SECRETS = {
    "AWS access key": r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b",
    "private key": r"-----BEGIN (?:[A-Z]+ )?PRIVATE KEY-----",
    "GitHub token": r"\b(?:gh[pousr]_[A-Za-z0-9]{36,}|github_pat_[A-Za-z0-9_]{40,})\b",
    "Databricks token": r"\bdapi[0-9a-f]{32}\b",
    "API key": r"\bsk-[A-Za-z0-9_-]{20,}\b",
}
EMAIL = re.compile(r"\b[\w.+-]+@([\w-]+(?:\.[\w-]+)+)\b")
SAFE_EMAIL_DOMAINS = (".example", "example.com", "users.noreply.github.com", "anthropic.com")
SKIP = {".git", ".venv", "out", "node_modules", "__pycache__", ".mypy_cache", ".ruff_cache"}


def files(root: Path) -> list[Path]:
    return [
        p
        for p in sorted(root.rglob("*"))
        if p.is_file() and not SKIP & set(p.relative_to(root).parts) and p.name != "uv.lock"
    ]


def scan(text: str, terms: list[str]) -> list[str]:
    problems = [name for name, pattern in SECRETS.items() if re.search(pattern, text)]
    problems += [
        "email address"
        for domain in EMAIL.findall(text)
        if not domain.lower().endswith(SAFE_EMAIL_DOMAINS)
    ]
    # Report the position in the list, not the term, so this output is safe to share.
    problems += [
        f"private term on line {number}"
        for number, term in enumerate(terms, 1)
        if term and re.search(rf"(?<!\w){re.escape(term)}(?!\w)", text, re.IGNORECASE)
    ]
    return problems


def git_history(root: Path) -> str:
    """Every version of every file, authors included. Deleting a file does not unpublish it."""
    if not (root / ".git").exists():
        return ""
    result = subprocess.run(
        ["git", "log", "--all", "-p", "--format=%an <%ae>%n%B", "--", ".", ":!uv.lock"],  # noqa: S607
        cwd=root,
        capture_output=True,
        check=True,
    )
    return result.stdout.decode("utf-8", "replace")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parent.parent)
    parser.add_argument("--terms", type=Path, help="private words, one per line")
    args = parser.parse_args()
    terms: list[str] = []
    if args.terms:
        terms = [t.strip() for t in args.terms.read_text(encoding="utf-8").splitlines()]
    else:
        print("note: no --terms file, so customer names are not checked")

    failed = False
    for path in files(args.root):
        name = path.relative_to(args.root)
        text = path.read_bytes().decode("utf-8", "replace")
        for problem in sorted(set(scan(f"{name}\n{text}", terms))):
            failed = True
            print(f"FAIL {name}: {problem}")
    for problem in sorted(set(scan(git_history(args.root), terms))):
        failed = True
        print(f"FAIL git history: {problem}")
    print("Do not publish yet." if failed else "OK: nothing private found.")
    return int(failed)


if __name__ == "__main__":
    sys.exit(main())
