import importlib.util
import sys
from pathlib import Path

import pytest

from coldchain_agent import cli

ROOT = Path(__file__).parent.parent


@pytest.mark.parametrize(
    ("arguments", "expected"),
    [
        (["demo"], "intact = True"),
        (["ask", "Shipment count by region"], "west"),
        (["metadata"], "applied: ['carriers.contact_email += pii']"),
        (["iot"], "tampered: bad_signature"),
        (["cost"], "Batch API"),
        (["rag"], "held_out"),
        (["controls"], "sign-off by internal-audit: approved"),
        (["controls", "--with-gaps"], "CM-8"),
        (["call"], "send_replacement_trailer"),
        (["documents"], "4 caught, 1 missed"),
        (["incident"], "cause: cooling failure"),
        (["incident", "no-paperwork"], "cause: not proven"),
    ],
)
def test_commands_run(monkeypatch, capsys, arguments, expected):
    monkeypatch.setattr(sys, "argv", ["coldchain", *arguments])
    cli.main()
    assert expected in capsys.readouterr().out


@pytest.mark.parametrize(
    ("command", "flag", "name"),
    [
        ("reports", "--output", "r.jsonl"),
        ("dashboard", "--output", "d.html"),
        ("finetune-data", "--output", "t.jsonl"),
        ("export", "--directory", "snowflake/semantic_layer.sql"),
    ],
)
def test_commands_write_files(monkeypatch, tmp_path, command, flag, name):
    target = tmp_path if command == "export" else tmp_path / name
    monkeypatch.setattr(sys, "argv", ["coldchain", command, flag, str(target)])
    cli.main()
    assert (tmp_path / name).stat().st_size > 0


def test_eval_command_exits_with_the_gate_result(monkeypatch):
    monkeypatch.setattr(sys, "argv", ["coldchain", "eval"])
    with pytest.raises(SystemExit) as stop:
        cli.main()
    assert stop.value.code == 0


@pytest.fixture
def prepublish():
    spec = importlib.util.spec_from_file_location("check", ROOT / "scripts/prepublish_check.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_prepublish_check_finds_planted_problems(prepublish, monkeypatch, tmp_path, capsys):
    repo, terms = tmp_path / "repo", tmp_path / "terms.txt"
    repo.mkdir()
    terms.write_text("Globex\n")
    (repo / "a.md").write_text("Built for GLOBEX")
    (repo / "b.py").write_text("key = 'AKIA" + "A" * 16 + "'\nowner = 'jo@" + "corp.com'")
    monkeypatch.setattr(sys, "argv", ["x", "--root", str(repo), "--terms", str(terms)])
    assert prepublish.main() == 1
    out = capsys.readouterr().out
    assert "private term on line 1" in out and "Globex" not in out
    assert "AWS access key" in out and "email address" in out
    (repo / "a.md").write_text("Globexample is fine, and so is jo@corp.example")
    (repo / "b.py").unlink()
    assert prepublish.main() == 0


def test_this_repo_is_clean(prepublish, monkeypatch):
    monkeypatch.setattr(sys, "argv", ["x", "--root", str(ROOT)])
    assert prepublish.main() == 0
