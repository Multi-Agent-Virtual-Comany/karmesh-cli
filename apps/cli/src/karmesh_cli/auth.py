"""Native OAuth client for the first-party Karmesh server."""

import os
import secrets
import time
import webbrowser
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import parse_qs, urlsplit

import httpx2 as httpx
import keyring
import typer
from authlib.common.errors import AuthlibBaseError
from authlib.integrations.httpx_client import OAuth2Client
from filelock import FileLock
from keyring.errors import KeyringError
from platformdirs import user_data_path

CLIENT = "karmesh-cli"


def origin():
    base = os.getenv("KARMESH_URL", "http://127.0.0.1:8000").rstrip("/")
    url = urlsplit(base)
    if (
        not url.hostname
        or url.username is not None
        or url.path
        or url.query
        or url.fragment
        or url.netloc != url.hostname + (f":{url.port}" if url.port else "")
        or not (
            url.scheme == "https"
            or (url.scheme == "http" and url.hostname == "127.0.0.1")
        )
    ):
        raise typer.BadParameter(
            "KARMESH_URL must be an HTTPS origin or http://127.0.0.1:PORT"
        )
    return base


def secure_backend():
    backend = keyring.get_keyring()
    if type(backend).__module__ not in {
        "keyring.backends.Windows",
        "keyring.backends.macOS",
        "keyring.backends.SecretService",
        "keyring.backends.kwallet",
    }:
        raise KeyringError("No supported credential vault")
    return backend


@contextmanager
def credentials(base):
    path = user_data_path("karmesh", appauthor=False)
    path.mkdir(parents=True, exist_ok=True)
    with FileLock(str(path / "oauth.lock"), timeout=10):
        vault = secure_backend()
        yield vault, vault.get_password(CLIENT, base)


def authorization_code(client, base, verifier, timeout=180):
    outcome = {}

    class Callback(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):
            url = urlsplit(self.path)
            params = parse_qs(url.query, keep_blank_values=True)
            valid = (
                url.path == "/callback"
                and self.headers.get("Host") == host
                and params.get("state") == [state]
                and not url.netloc
            )
            if not valid:
                self.send_error(400, "Invalid callback")
                return
            if "error" in params or len(params.get("code", [])) != 1:
                outcome["denied"] = True
            else:
                outcome["code"] = params["code"][0]
            self.send_response(200)
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Referrer-Policy", "no-referrer")
            self.end_headers()
            self.wfile.write(
                "به ترمینال کارمش برگردید. می‌توانید این صفحه را ببندید.".encode()
            )

    class Receiver(HTTPServer):
        allow_reuse_address = False

        def get_request(self):
            sock, addr = super().get_request()
            sock.settimeout(2)
            return sock, addr

    with Receiver(("127.0.0.1", 0), Callback) as server:
        host = f"127.0.0.1:{server.server_port}"
        client.redirect_uri = "http://" + host + "/callback"
        url, state = client.create_authorization_url(
            base + "/o/authorize/",
            state=secrets.token_urlsafe(32),
            code_verifier=verifier,
            approval_prompt="force",
        )
        typer.echo(
            f"Approve Karmesh CLI in your browser at {base}. Waiting up to {timeout}s."
        )
        if not webbrowser.open(url):
            typer.echo(url)
        deadline = time.monotonic() + timeout
        while not outcome and time.monotonic() < deadline:
            server.timeout = min(1, max(0, deadline - time.monotonic()))
            server.handle_request()
        if not outcome.get("code"):
            typer.echo("Access denied or login timed out.", err=True)
            raise typer.Exit(1)
        return outcome["code"]


def oauth():
    return OAuth2Client(
        CLIENT,
        scope="account:read chat:write",
        token_endpoint_auth_method="none",
        code_challenge_method="S256",
        timeout=12,
        trust_env=False,
        follow_redirects=False,
    )


def revoke(base, refresh):
    with httpx.Client(timeout=12, trust_env=False) as http:
        http.post(
            base + "/o/revoke_token/",
            data={
                "client_id": CLIENT,
                "token": refresh,
                "token_type_hint": "refresh_token",
            },
        ).raise_for_status()


def report(client, base):
    response = client.get(base + "/v1/me")
    response.raise_for_status()
    account = response.json()
    typer.echo(f"Account: {account['email']}")
    model = account["model"]
    if model:
        typer.echo(f"Model: {model['id']} (v{model['price_version']})")
        typer.echo(
            f"USD / million: {model['input_usd_per_million']} in, {model['output_usd_per_million']} out"
        )
    else:
        typer.echo(f"Select a model at {base}/")
    typer.echo(f"Available: {account['available_usd']} USD")


@contextmanager
def errors():
    try:
        yield
    except KeyringError:
        typer.echo(
            "System keyring unavailable. No token is written to a file.", err=True
        )
    except AuthlibBaseError:
        typer.echo(
            "Authorization expired or denied. Run karmesh login again.", err=True
        )
    except (httpx.HTTPError, OSError, ValueError, KeyError):
        typer.echo(
            "Could not complete authorization. Check the server and your connection.",
            err=True,
        )
    else:
        return
    raise typer.Exit(1)


def login():
    """Connect this terminal using your browser and PKCE."""
    with errors(), oauth() as client:
        base = origin()
        verifier = secrets.token_urlsafe(64)
        code = authorization_code(client, base, verifier)
        token = client.fetch_token(
            base + "/o/token/",
            grant_type="authorization_code",
            code=code,
            code_verifier=verifier,
        )
        fresh = token["refresh_token"]
        try:
            report(client, base)
            with credentials(base) as (vault, previous):
                vault.set_password(CLIENT, base, fresh)
                if previous:
                    try:
                        revoke(base, previous)
                    except httpx.HTTPError:
                        typer.echo("Disconnect the previous session in the panel.")
        except Exception:
            revoke(base, fresh)
            raise
        typer.echo("Connected.")


def refresh(client, base, *, optional=False):
    with credentials(base) as (vault, old):
        if not old:
            if optional:
                return None
            typer.echo("Not connected. Run karmesh login.")
            raise typer.Exit(1)
        token = client.refresh_token(base + "/o/token/", refresh_token=old)
        vault.set_password(CLIENT, base, token["refresh_token"])
        return token


def current_account():
    """Only invalid credentials require a new browser grant. Preserve network failures."""
    with errors(), oauth() as client:
        base = origin()
        try:
            token = refresh(client, base, optional=True)
        except AuthlibBaseError as error:
            if getattr(error, "error", None) in (
                "invalid_grant",
                "invalid_scope",
                "invalid_token",
            ):
                return None
            raise
        if not token or (
            "scope" in token and "chat:write" not in token["scope"].split()
        ):
            return None
        response = client.get(base + "/v1/me")
        if response.status_code in (401, 403):
            return None
        response.raise_for_status()
        return response.json()


def whoami():
    """Read the selected model and wallet from the panel."""
    with errors(), oauth() as client:
        base = origin()
        refresh(client, base)
        report(client, base)


def logout():
    """Revoke this terminal and clear its system credential."""
    with errors():
        base = origin()
        with credentials(base) as (vault, old):
            if old:
                revoke(base, old)
                vault.delete_password(CLIENT, base)
        typer.echo("Disconnected.")
