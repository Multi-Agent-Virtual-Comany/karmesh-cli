from decimal import Decimal
from unittest.mock import Mock

import typer
from karmesh_cli import startup
from karmesh_cli.main import app
from typer.testing import CliRunner

READY = {
    "email": "test@example.invalid",
    "model": {
        "id": "m",
        "price_version": 1,
        "input_usd_per_million": "1",
        "output_usd_per_million": "2",
    },
    "model_configured": True,
    "agent_limits": {"output": 1024},
    "available_usd": "1",
}


def test_walkthrough(monkeypatch):
    account = Mock(
        side_effect=[
            None,
            READY | {"model": None},
            READY | {"available_usd": "0"},
            READY,
            READY,
        ]
    )
    login = Mock()
    panel = Mock()
    task = Mock()
    monkeypatch.setattr(startup.auth, "current_account", account)
    monkeypatch.setattr(startup.auth, "login", login)
    monkeypatch.setattr(startup, "open_panel", panel)
    monkeypatch.setattr(startup.agent, "loop", task)
    result = CliRunner().invoke(
        app,
        [],
        input="\n\n/menu\n7\n0.03\n2\n512\nhello\n/wallet\n/exit\n",
        catch_exceptions=False,
    )
    assert result.exit_code == 0, result.output
    assert "No available credit" in result.output
    assert "Agent ready" in result.output
    login.assert_called_once()
    panel.assert_not_called()
    task.assert_called_once()
    assert task.call_args.args[0] == "hello"
    assert task.call_args.args[-3:] == (2, Decimal("0.03"), 512)


def test_retry_no_replay(monkeypatch):
    login = Mock()
    task = Mock(side_effect=typer.Exit(1))
    monkeypatch.setattr(
        startup.auth, "current_account", Mock(side_effect=[typer.Exit(1), READY, READY])
    )
    monkeypatch.setattr(startup.auth, "login", login)
    monkeypatch.setattr(startup.agent, "loop", task)
    result = CliRunner().invoke(
        app, [], input="1\nhello\n/exit\n", catch_exceptions=False
    )
    assert result.exit_code == 0
    assert "Retry connection" in result.output
    assert "Nothing will be resent" in result.output
    task.assert_called_once()
    login.assert_not_called()


def test_panel_only_on_request(monkeypatch):
    browser = Mock()
    monkeypatch.setattr(startup.webbrowser, "open", browser)
    monkeypatch.setattr(startup.auth, "current_account", lambda: READY)
    runner = CliRunner()
    for _ in range(2):
        result = runner.invoke(app, [], input="/exit\n", catch_exceptions=False)
        assert "Agent ready" in result.output
    browser.assert_not_called()
    monkeypatch.setattr(
        startup.auth, "current_account", lambda: READY | {"model": None}
    )
    result = runner.invoke(app, [], input="2\n5\n", catch_exceptions=False)
    assert result.exit_code == 0
    browser.assert_called_once_with(startup.auth.origin() + "/")
