import sys
from unittest.mock import patch

from karmesh_cli.main import app
from typer.testing import CliRunner

runner = CliRunner()


def invoke(*args, answer=""):
    return runner.invoke(app, ["tools", *args], input=answer)


def test_tools(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    assert invoke("write-file", "note.txt", "hello", answer="y\n").exit_code == 0
    assert invoke("write-file", "note.txt", "bad", answer="y\n").exit_code != 0
    assert "1: hello" in invoke("read-file", "note.txt").output
    assert "note.txt:1" in invoke("search-files", "HELLO").output
    assert invoke("patch", "note.txt", "hello", "hi", answer="n\n").exit_code != 0
    assert invoke("patch", "note.txt", "hello", "hi", answer="y\n").exit_code == 0
    assert (tmp_path / "note.txt").read_text() == "hi"
    (tmp_path / ".env").write_text("private")
    assert "private" not in invoke("search-files", "private").output
    for path in ("../outside", ".env", "id_rsa", "secret.pem"):
        assert invoke("read-file", path).exit_code != 0


def test_terminal():
    with patch("karmesh_cli.tools.subprocess.run") as run:
        assert (
            invoke(
                "terminal", "--", sys.executable, "--version", answer="n\n"
            ).exit_code
            != 0
        )
        run.assert_not_called()
        run.return_value.returncode = 0
        assert (
            invoke(
                "terminal", "--", sys.executable, "--version", answer="y\n"
            ).exit_code
            == 0
        )
        assert run.call_args.args[0] == [sys.executable, "--version"]


def test_local_notes(tmp_path, monkeypatch):
    monkeypatch.setattr(
        "karmesh_cli.notes.user_data_path", lambda *a, **kw: tmp_path / "store"
    )
    monkeypatch.chdir(tmp_path)
    assert "[ ] build" in invoke("todo-list", "build").output
    assert "[x] build" in invoke("todo-list", "--done", "1").output
    assert "local" in invoke("memory", "local").output
    assert runner.invoke(app, ["chat", "--demo", "private"]).exit_code == 0
    assert "private" not in invoke("session-search", "private").output
    assert runner.invoke(app, ["chat", "--demo", "--save", "public"]).exit_code == 0
    assert "public" in invoke("session-search", "pub").output
    monkeypatch.chdir(tmp_path / "store")
    assert "local" not in invoke("memory").output
    assert "public" not in invoke("session-search", "pub").output
    monkeypatch.chdir(tmp_path)
    assert invoke("session-clear", answer="y\n").exit_code == 0
    assert "public" not in invoke("session-search", "pub").output
