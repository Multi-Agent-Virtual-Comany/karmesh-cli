import socket
from decimal import Decimal
from importlib.metadata import version

import keyring
import pytest
from karmesh_cli.demo import DemoGateway
from karmesh_cli.main import app
from typer.testing import CliRunner

runner = CliRunner()


def test_version():
    result = runner.invoke(app, ["--version"])
    assert result.exit_code == 0
    assert version("karmesh-cli") in result.output


def test_offline(monkeypatch):
    def forbidden(*args, **kwargs):
        pytest.fail("No network in demo")

    monkeypatch.setattr(socket, "getaddrinfo", forbidden)
    monkeypatch.setattr(socket.socket, "connect", forbidden)
    result = runner.invoke(app, ["chat", "--demo", "hello"])
    assert result.exit_code == 0
    assert "$0.0115" in result.output
    assert "$0.9885" in result.output


def test_interactive():
    result = runner.invoke(app, [], input="/model\nhello\n/wallet\nhi\n/exit\n")
    assert result.exit_code == 0
    assert "demo-text" in result.output
    assert result.output.count("$0.9885") == 2
    assert "$0.9770" in result.output


def test_wallet_limit():
    gateway = DemoGateway()
    for _ in range(86):
        gateway.chat("hello")
    with pytest.raises(ValueError, match="Insufficient"):
        gateway.chat("hello")
    assert gateway.account.available_usd == Decimal("0.011")
    assert DemoGateway().account.available_usd == 1


def test_live_requires_login(monkeypatch, tmp_path):
    from unittest.mock import Mock

    from karmesh_cli import auth

    vault = Mock()
    vault.get_password.return_value = None
    monkeypatch.setattr(auth, "secure_backend", lambda: vault)
    monkeypatch.setattr(auth, "user_data_path", lambda *a, **kw: tmp_path)
    result = runner.invoke(app, ["chat"])
    assert result.exit_code == 1
    assert "karmesh login" in result.output


def test_doctor(monkeypatch):
    class Backend:
        priority = 1

        def get_password(self, service, username):
            return "sensitive"

    monkeypatch.setattr(keyring, "get_keyring", Backend)
    result = runner.invoke(app, ["doctor"])
    assert result.exit_code == 0
    assert "readable" in result.output
    assert "sensitive" not in result.output
