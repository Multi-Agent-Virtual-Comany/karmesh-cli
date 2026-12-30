from decimal import Decimal

import pytest
import typer
from karmesh_cli import agent, notes
from karmesh_cli.main import app
from karmesh_cli.sessions import Session
from typer.testing import CliRunner


def test_context_keeps_complete_turns():
    active = [
        {"role": "user", "content": "new"},
        {"role": "assistant", "content": "", "tool_calls": [{"id": "one"}]},
        {"role": "tool", "content": "result", "tool_call_id": "one"},
    ]
    limits = {"context": 800, "overhead": 100}
    result = agent.context(
        [("الف" * 300, "too old"), ("recent", "answer")], active, limits, 100
    )
    assert [m["content"] for m in result[:2]] == ["recent", "answer"]
    assert result[2:] == active
    with pytest.raises(typer.Exit):
        agent.context([], active, limits, 750)


def test_scoped_sessions(monkeypatch, tmp_path):
    monkeypatch.setattr(notes, "user_data_path", lambda *a, **kw: tmp_path / "store")
    monkeypatch.chdir(tmp_path)
    account = {"email": "a", "model": {"id": "m", "price_version": 1}}
    Session("base", account).append("question", "answer")
    assert not (tmp_path / "store").exists()
    session = Session("base", account, save=True)
    session.append("question", "answer")
    assert Session("base", account, resume=session.id).turns == [("question", "answer")]
    for base, data in [
        ("other", account),
        ("base", account | {"email": "b"}),
        ("base", account | {"model": {"id": "m", "price_version": 2}}),
    ]:
        with pytest.raises(typer.BadParameter):
            Session(base, data, resume=session.id)
    monkeypatch.chdir(tmp_path / "store")
    with pytest.raises(typer.BadParameter):
        Session("base", account, resume=session.id)
    monkeypatch.chdir(tmp_path)
    runner = CliRunner()
    assert session.id in runner.invoke(app, ["sessions"]).output
    assert (
        runner.invoke(app, ["sessions", "--delete", session.id], input="y\n").exit_code
        == 0
    )
    assert session.id not in runner.invoke(app, ["sessions"]).output


def test_read_denied_before_load(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(typer, "confirm", lambda *a, **kw: False)
    monkeypatch.setattr(agent, "load", lambda p: pytest.fail("Unexpected file read"))
    assert "declined" in agent.read_file("sample.txt")
    for path in ["../outside", ".env", "secret.pem"]:
        assert "Unavailable" in agent.read_file(path)


def test_invalid_tool_batch(monkeypatch):
    account = {
        "model": {"id": "m", "price_version": 1},
        "agent_limits": {"context": 4000, "overhead": 20},
    }
    call = {
        "id": "one",
        "type": "function",
        "function": {"name": "read_file", "arguments": '{"path":"sample.txt"}'},
    }
    monkeypatch.setattr(agent, "refresh", lambda *a: "test")
    monkeypatch.setattr(
        agent.live,
        "send",
        lambda *a: ("", {"usd": "0.001", "calls": [call, {"type": "terminal"}]}),
    )
    monkeypatch.setattr(agent, "read_file", lambda p: pytest.fail("Invalid batch ran"))
    with pytest.raises(typer.Exit):
        agent.loop(
            "hello",
            type("Stub", (), {"turns": []})(),
            "base",
            account,
            3,
            Decimal(1),
            100,
        )
