from contextlib import nullcontext
from unittest.mock import Mock

import pytest
import typer
from karmesh_cli import auth
from karmesh_cli.main import app
from typer.testing import CliRunner


@pytest.mark.parametrize(
    "value",
    ["http://example.org", "https://name@example.org", "http://127.0.0.1:8000/path"],
)
def test_origin(value, monkeypatch):
    monkeypatch.setenv("KARMESH_URL", value)
    with pytest.raises(typer.BadParameter):
        auth.origin()


def test_no_keyring(monkeypatch, tmp_path):
    monkeypatch.setattr(auth, "user_data_path", lambda *a, **kw: tmp_path)
    monkeypatch.setattr(auth.keyring, "get_keyring", Mock(return_value=object()))
    client = Mock()
    client.fetch_token.return_value = {"refresh_token": "dummy-test-token"}
    monkeypatch.setattr(auth, "oauth", lambda: nullcontext(client))
    monkeypatch.setattr(auth, "authorization_code", lambda *args: "test")
    monkeypatch.setattr(auth, "report", lambda *args: None)
    revoked = Mock()
    monkeypatch.setattr(auth, "revoke", revoked)
    monkeypatch.setenv("KARMESH_URL", "http://127.0.0.1:8000")
    result = CliRunner().invoke(app, ["login"])
    assert result.exit_code == 1
    assert "keyring unavailable" in result.output
    revoked.assert_called_once_with(auth.origin(), "dummy-test-token")
    assert "dummy-test-token" not in result.output
    assert not any(
        b"dummy-test-token" in file.read_bytes() for file in tmp_path.iterdir()
    )
