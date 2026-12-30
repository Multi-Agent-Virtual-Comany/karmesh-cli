"""End-to-end OAuth over loopback, with a disposable DB and an in-memory keyring."""

import json
import os
import re
import secrets
import socket
import sqlite3
import subprocess
import time
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
from html.parser import HTMLParser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Event, Thread
from unittest.mock import Mock
from urllib.parse import parse_qs, urlsplit
from uuid import uuid4

import httpx2 as httpx
import pytest
from karmesh_cli import auth
from karmesh_cli.main import app
from typer.testing import CliRunner


class Hidden(HTMLParser):
    def __init__(self, response):
        super().__init__()
        self.fields = {}
        self.feed(response.text)

    def handle_starttag(self, tag, attrs):
        values = dict(attrs)
        if tag == "input" and values.get("type") == "hidden":
            self.fields[values["name"]] = values.get("value", "")


@pytest.fixture
def browser(tmp_path, monkeypatch):
    backend = Path(__file__).resolve().parents[1] / "backend"
    python = (
        backend / ".venv" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    )
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    base = f"http://127.0.0.1:{port}"
    monkeypatch.setenv("KARMESH_URL", base)
    monkeypatch.setattr(auth, "user_data_path", lambda *a, **kw: tmp_path)
    monkeypatch.setenv("KARMESH_KEY_DIR", str(tmp_path / "keys"))
    monkeypatch.delenv("KARMESH_PROVIDER_KEY", raising=False)
    env = dict(
        os.environ,
        KARMESH_PORT=str(port),
        KARMESH_LOCAL_DB=str(tmp_path / "db.sqlite3"),
        KARMESH_POSTGRES="0",
    )
    server = subprocess.Popen([str(python), "-m", "app.service"], cwd=backend, env=env)
    try:
        with httpx.Client(base_url=base, trust_env=False, timeout=10) as client:
            for _ in range(150):
                assert server.poll() is None
                try:
                    if client.get("/health").is_success:
                        break
                except httpx.ConnectError:
                    pass
                time.sleep(0.1)
            else:
                pytest.fail("Test server failed to start")
            yield client
    finally:
        server.terminate()
        server.wait(timeout=10)


def test_flow(browser, monkeypatch, tmp_path):
    b = browser
    email = "cli-test@example.invalid"
    password = secrets.token_urlsafe(27)
    assert b.get("/v1/me").status_code in (401, 403)
    assert b.get("/o/authorize/").status_code == 400
    assert b.post("/register/", data={}).status_code == 403
    r = b.post(
        "/register/",
        data=Hidden(b.get("/register/")).fields
        | {"username": email, "password1": password, "password2": password},
    )
    assert r.status_code == 302
    home = b.get("/")
    assert email in home.text

    catalog = b.get("/v1/models").json()
    assert len(catalog) == 5
    first, second = catalog[:2]

    def select(model):
        data = Hidden(b.get("/")).fields
        data.update(model=model["id"], version=str(model["price_version"]))
        assert b.post("/select", data=data).status_code == 302

    select(first)
    assert b.post("/logout", data=Hidden(b.get("/")).fields).status_code == 302
    assert b.get("/").status_code == 302
    vault = Mock()
    vault.get_password.return_value = None
    vault.set_password.side_effect = lambda *args: setattr(
        vault.get_password, "return_value", args[-1]
    )
    monkeypatch.setattr(auth, "secure_backend", lambda: vault)
    runner = CliRunner()

    def approve(url):
        params = parse_qs(urlsplit(url).query)
        assert params["code_challenge_method"] == ["S256"]
        assert "code_verifier" not in params
        consent = b.get(url, follow_redirects=True)
        if consent.url.path == "/login/":
            consent = b.post(
                consent.url,
                data=Hidden(consent).fields | {"username": email, "password": password},
                follow_redirects=True,
            )
        assert consent.status_code == 200
        assert "اجازهٔ اتصال" in consent.text
        redirect = b.post(
            consent.url, data=Hidden(consent).fields | {"allow": "Authorize"}
        )
        assert redirect.status_code == 302
        location = redirect.headers["location"]
        assert location.startswith(params["redirect_uri"][0] + "?")
        assert (
            b.get(params["redirect_uri"][0] + "?state=wrong&code=bad").status_code
            == 400
        )
        assert b.get(location).status_code == 200

    with ThreadPoolExecutor(1) as pool:

        def open_browser(url):
            if urlsplit(url).path == "/":
                return True
            pending.append(pool.submit(approve, url))
            return True

        pending = []
        monkeypatch.setattr(auth.webbrowser, "open", open_browser)
        original = auth.authorization_code
        monkeypatch.setattr(
            auth, "authorization_code", lambda *args: original(*args, timeout=10)
        )
        for index in range(2):
            result = runner.invoke(
                app,
                [],
                input="5\n" if index == 0 else "/exit\n",
                catch_exceptions=False,
            )
            assert len(pending) == index + 1, result.output
            pending[-1].result()
            assert result.exit_code == 0, result.output
            assert email in result.output
            if index == 0:
                assert "Select a configured model" in result.output
                select(second)
                old = vault.get_password.return_value
                info = runner.invoke(app, ["whoami"], catch_exceptions=False)
                assert second["id"] in info.output, info.output
                assert old != vault.get_password.return_value
                exercise_chat(b, runner, tmp_path, email, second)
                page = b.get("/")
                device = re.search(r'action="(/disconnect/[^"]+/)"', page.text)[1]
                assert b.post(device, data=Hidden(page).fields).status_code == 302
                assert runner.invoke(app, ["whoami"]).exit_code != 0
            else:
                assert (
                    runner.invoke(app, ["logout"], catch_exceptions=False).exit_code
                    == 0
                )
                vault.delete_password.assert_called_once()
                assert runner.invoke(app, ["whoami"]).exit_code != 0


def test_pkce_and_consent(browser, tmp_path):
    b = browser
    password = secrets.token_urlsafe(27)
    assert (
        b.post(
            "/register/",
            data=Hidden(b.get("/register/")).fields
            | {
                "username": "proof@example.invalid",
                "password1": password,
                "password2": password,
            },
        ).status_code
        == 302
    )
    callback = "http://127.0.0.1:53191/callback"
    verifier = secrets.token_urlsafe(64)
    with auth.oauth() as client:
        client.scope = "account:read"
        client.redirect_uri = callback
        url, state = client.create_authorization_url(
            auth.origin() + "/o/authorize/", code_verifier=verifier
        )
        assert b.get(url.replace("S256", "plain")).status_code == 400

        def approve(allow):
            form = Hidden(b.get(url)).fields
            if allow:
                form["allow"] = "Authorize"
            response = b.post(url, data=form)
            assert response.status_code == 302
            result = parse_qs(urlsplit(response.headers["location"]).query)
            assert result["state"] == [state]
            return result

        denial = approve(False)
        assert denial["error"] == ["access_denied"]
        assert "code" not in denial

        def exchange(code, proof):
            return b.post(
                "/o/token/",
                data={
                    "grant_type": "authorization_code",
                    "client_id": auth.CLIENT,
                    "code": code,
                    "code_verifier": proof,
                    "redirect_uri": callback,
                },
            )

        wrong = exchange(approve(True)["code"][0], secrets.token_urlsafe(64))
        assert wrong.status_code == 400
        code = approve(True)["code"][0]
        token = exchange(code, verifier)
        assert token.status_code == 200
        assert token.json()["expires_in"] == 300
        headers = {"Authorization": "Bearer " + token.json()["access_token"]}
        assert b.get("/v1/me", headers=headers).status_code == 200
        assert b.post("/v1/chat", headers=headers, json={}).status_code in (401, 403)
        with sqlite3.connect(tmp_path / "db.sqlite3") as db:
            db.execute(
                "UPDATE oauth2_provider_accesstoken SET expires=datetime('2000-01-01')"
            )
        assert b.get("/v1/me", headers=headers).status_code in (401, 403)
        assert exchange(code, verifier).status_code == 400


def exercise_chat(b, runner, tmp_path, email, model):
    pending = Event()
    calls = []

    class Provider(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass  # The fixture shares stderr with CliRunner.

        def do_POST(self):
            data = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            calls.append((self.path, self.headers.get("Authorization"), data))
            prompt = data["messages"][-1]["content"]
            if prompt == "reject":
                self.send_error(429, "hidden-key")
                return
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.end_headers()

            def event(chunk):
                self.wfile.write(("data: " + json.dumps(chunk) + "\n\n").encode())
                self.wfile.flush()

            if "tools" in data:
                if prompt in ("inspect", "partial"):
                    for i, piece in enumerate(['{"path":"sample', '.txt"}']):
                        delta = {"index": 0, "function": {"arguments": piece}}
                        if i == 0:
                            delta["id"] = "call_1"
                            delta["type"] = "function"
                            delta["function"]["name"] = "read_file"
                        event(
                            {
                                "choices": [
                                    {"index": 0, "delta": {"tool_calls": [delta]}}
                                ]
                            }
                        )
                    finish = "length" if prompt == "partial" else "tool_calls"
                else:
                    event({"choices": [{"delta": {"content": "Agent answer"}}]})
                    finish = "stop"
                event({"choices": [{"delta": {}, "finish_reason": finish}]})
                event(
                    {
                        "choices": [],
                        "usage": {"prompt_tokens": 100, "completion_tokens": 20},
                    }
                )
                self.wfile.write(b"data: [DONE]\n\n")
                return
            event({"choices": [{"delta": {"content": "Hello "}}]})
            if prompt == "disconnect":
                assert pending.wait(6)
            event({"choices": [{"delta": {"content": "world"}}]})
            if prompt != "missing":
                event(
                    {
                        "choices": [],
                        "usage": {"prompt_tokens": 100, "completion_tokens": 20},
                    }
                )
            self.wfile.write(b"data: [DONE]\n\n")

    backend = Path(__file__).resolve().parents[1] / "backend"
    python = (
        backend / ".venv" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    )

    def admin(*args):
        return subprocess.run(
            [str(python), *args],
            cwd=backend,
            env=dict(
                os.environ,
                KARMESH_LOCAL_DB=str(tmp_path / "db.sqlite3"),
                KARMESH_POSTGRES="0",
            ),
            check=True,
            input="y\n",
            text=True,
        )

    with ThreadingHTTPServer(("127.0.0.1", 0), Provider) as server:
        Thread(target=server.serve_forever, daemon=True).start()
        try:
            admin(
                "-c",
                f"""
from app.admin import catalog,save,options
m=next(x for x in catalog() if x.model_id=={model["id"]!r})
save(m,options(m,dict(provider='stub',remote='remote/model',base_url='http://127.0.0.1:{server.server_port}/v1',input_price='2.50',output_price='10')),token='hidden-key')
""",
            )

            def chat(*args):
                return runner.invoke(app, ["chat", *args], catch_exceptions=False)

            result = chat("hello")
            assert "Insufficient credit" in result.output, result.output
            assert not calls
            admin("-m", "app.admin", "credit", email, "1", "test-ref")
            result = chat("--max-output", "128", "hello")
            assert result.exit_code == 0, result.output
            assert "Hello world" in result.output and "100 in / 20 out" in result.output
            assert "0.99955" in result.output and "hidden-key" not in result.output
            path, key, data = calls[0]
            assert (path, key) == ("/v1/chat/completions", "Bearer hidden-key")
            assert data["model"] == "remote/model" and data["max_tokens"] == 128
            assert data["stream"] and data["stream_options"]["include_usage"]
            result = chat("reject")
            assert "released" in result.output and "hidden-key" not in result.output
            from karmesh_cli.live import connect

            _, token, account = connect()
            assert Decimal(account["available_usd"]) == Decimal("0.99955")
            headers = {"Authorization": "Bearer " + token}
            payload = {
                "key": str(uuid4()),
                "model": model["id"],
                "version": account["model"]["price_version"],
                "messages": [{"role": "user", "content": "disconnect"}],
            }
            assert (
                b.post(
                    "/v1/chat", headers=headers, json=payload | {"input_tokens": 0}
                ).status_code
                == 400
            )
            with b.stream("POST", "/v1/chat", headers=headers, json=payload) as r:
                assert json.loads(next(r.iter_lines())) == {"text": "Hello "}
                assert not pending.is_set()
            pending.set()
            for _ in range(50):
                balance = Decimal(
                    b.get("/v1/me", headers=headers).json()["available_usd"]
                )
                if balance == Decimal("0.9991"):
                    break
                time.sleep(0.05)
            assert balance == Decimal("0.9991")
            assert (
                "Duplicate request"
                in b.post("/v1/chat", headers=headers, json=payload).text
            )
            assert len(calls) == 3
            assert "held for review" in chat("missing").output
            with sqlite3.connect(tmp_path / "db.sqlite3") as db:
                assert dict(
                    db.execute(
                        "SELECT status,count(*) FROM inference_requests GROUP BY status"
                    )
                ) == {"completed": 2, "failed": 1, "review": 1}
                rid = db.execute(
                    "select id from inference_requests where status='review'"
                ).fetchone()[0]
            assert "در انتظار بررسی" in b.get("/").text
            admin("-m", "app.admin", "review", "--request-id", rid, "--release")
            assert Decimal(connect()[2]["available_usd"]) == Decimal("0.9991")
            result = runner.invoke(
                app,
                ["chat"],
                input="hi\nnext\n/clear\nfresh\n/exit\n",
                catch_exceptions=False,
            )
            assert result.exit_code == 0, result.output
            assert [len(call[2]["messages"]) for call in calls[-3:]] == [1, 3, 1]
            from karmesh_cli import notes

            with pytest.MonkeyPatch.context() as patch:
                patch.setattr(
                    notes, "user_data_path", lambda *a, **kw: tmp_path / "local"
                )
                project = tmp_path / "project"
                project.mkdir()
                patch.chdir(project)
                (project / "sample.txt").write_text("private-sample")

                def invoke(*args, answers=""):
                    return runner.invoke(
                        app, ["agent", *args], input=answers, catch_exceptions=False
                    )

                ready = runner.invoke(app, [], input="/exit\n", catch_exceptions=False)
                assert "Agent ready" in ready.output, ready.output
                before = len(calls)
                assert invoke("--budget", "0.000001", "inspect").exit_code != 0
                assert len(calls) == before
                result = invoke("--save", "inspect", answers="y\ny\n")
                assert result.exit_code == 0, result.output
                assert "Task total USD 0.0009" in result.output
                assert calls[-2][2]["tools"][0]["function"]["name"] == "read_file"
                last = calls[-1][2]["messages"]
                assert (
                    last[-2]["tool_calls"][0]["id"]
                    == last[-1]["tool_call_id"]
                    == "call_1"
                )
                assert "private-sample" in last[-1]["content"]
                sid = re.search("Plaintext session ([0-9a-f]+)", result.output)[1]
                result = invoke("--resume", sid, "continue")
                assert result.exit_code == 0, result.output
                assert [m["content"] for m in calls[-1][2]["messages"]] == [
                    "inspect",
                    "Agent answer",
                    "continue",
                ]
                result = invoke("inspect", answers="y\nn\n")
                assert result.exit_code == 0, result.output
                assert "private-sample" not in json.dumps(calls[-1][2])
                assert "declined" in calls[-1][2]["messages"][-1]["content"]
                for args in [("partial",), ("--steps", "1", "inspect")]:
                    result = invoke(*args)
                    assert result.exit_code != 0 and "Read locally" not in result.output
        finally:
            pending.set()
            server.shutdown()
