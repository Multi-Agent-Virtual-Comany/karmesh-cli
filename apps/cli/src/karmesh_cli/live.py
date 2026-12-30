"""Live text chat. Only --save persists history."""

import json
from uuid import uuid4

import httpx2 as httpx
import typer

from karmesh_cli import auth, ui
from karmesh_cli.notes import record


def fail(message):
    typer.echo("\n" + message, err=True)
    raise typer.Exit(1)


def connect():
    with auth.errors(), auth.oauth() as client:
        base = auth.origin()
        token = auth.refresh(client, base)
        response = client.get(base + "/v1/me")
        response.raise_for_status()
        account = response.json()
        if not account["model"]:
            fail(f"Select a model at {base}/")
        return base, token["access_token"], account


def send(base, token, payload):
    chunks = []
    try:
        with (
            httpx.Client(
                timeout=260, trust_env=False, follow_redirects=False
            ) as client,
            client.stream(
                "POST",
                base + "/v1/chat",
                headers={"Authorization": "Bearer " + token},
                json=payload,
            ) as response,
        ):
            if response.status_code in (401, 403):
                fail("Run karmesh login again to authorize paid chat.")
            if not response.is_success:
                response.read()
                fail(response.json()["error"])
            for line in response.iter_lines():
                item = json.loads(line)
                if "error" in item:
                    fail(item["error"])
                if "receipt" in item:
                    ui.receipt(item)
                    return "".join(chunks), item
                text = item["text"]
                chunks.append(text)
                typer.echo(
                    "".join(c for c in text if c.isprintable() or c in "\n\t\u200c"),
                    nl=False,
                )
    except (httpx.HTTPError, ValueError, KeyError, OSError):
        pass
    fail("Stream interrupted. Check wallet history before retrying.")


def run(message, save, max_output):
    base, token, account = connect()
    model = account["model"]
    interactive = message is None
    if interactive:
        ui.welcome(
            email=account["email"],
            model=f"{model['id']}  v{model['price_version']}",
            wallet=f"USD {account['available_usd']}",
            rates=f"USD {model['input_usd_per_million']} in   /   {model['output_usd_per_million']} out",
        )
    else:
        typer.echo(
            f"{account['email']} | {model['id']} v{model['price_version']} | USD per million: {model['input_usd_per_million']} in / {model['output_usd_per_million']} out | Available USD {account['available_usd']}"
        )
    session = uuid4().hex[:12]
    history = []
    if save:
        typer.echo("Saving chat locally as plaintext.")
    while True:
        prompt = ui.read_prompt() if interactive else message
        if interactive and not prompt:
            continue
        if interactive and prompt == "/help":
            ui.help_menu(True)
            continue
        if prompt == "/exit":
            return
        if prompt == "/clear":
            history.clear()
            session = uuid4().hex[:12]
            if message is not None:
                return
            ui.console.print("Conversation cleared.", style="dim")
            continue
        if message is None:
            current, token, latest = connect()
            if (
                current != base
                or latest["email"] != account["email"]
                or latest["model"] != model
            ):
                fail("Account or model changed. Restart chat.")
            if prompt == "/wallet":
                typer.echo(f"Available USD {latest['available_usd']}")
                continue
            if prompt == "/model":
                typer.echo(
                    f"{model['id']} v{model['price_version']} | USD per million: {model['input_usd_per_million']} in / {model['output_usd_per_million']} out"
                )
                continue
            ui.assistant()
        history.append({"role": "user", "content": prompt})
        payload = {
            "messages": history,
            "key": str(uuid4()),
            "model": model["id"],
            "version": model["price_version"],
            "max_output": max_output,
        }
        reply, _ = send(base, token, payload)
        history.append({"role": "assistant", "content": reply})
        if save:
            record("chat", prompt + "\n" + reply, session)
        if message is not None:
            return
