"""Single-entry interactive onboarding and local agent workspace."""

import re
import webbrowser
from dataclasses import dataclass
from decimal import Decimal

import typer

from karmesh_cli import agent, auth, live, ui
from karmesh_cli.sessions import Session, sessions


def choose(options):
    for index, label in enumerate(options, 1):
        ui.console.print(f"  {index}  {label}", markup=False)
    while True:
        try:
            answer = (
                ui.console.input("[bold cyan]  Choose (Enter = 1) > [/] ").strip()
                or "1"
            )
        except (KeyboardInterrupt, EOFError):
            return "Exit"
        if answer in {str(n) for n in range(1, len(options) + 1)}:
            return options[int(answer) - 1]
        typer.echo("Choose one of the numbers above.")


def open_panel(base):
    typer.echo(f"Account panel: {base}/")
    try:
        webbrowser.open(base + "/")
    except (OSError, webbrowser.Error):
        typer.echo("Open this link in your browser.")


def setup(base):
    ui.console.print("  1 / 3   Checking sign-in", style="bold cyan")
    account = auth.current_account()
    if account is None:
        typer.echo("Sign in or create an account in your browser, then approve access.")
        auth.login()
        account = auth.current_account()
        if account is None:
            live.fail("Could not verify access. Check the browser grant.")
    typer.echo(f"  Signed in as {account['email']}")
    ui.console.print("  2 / 3   Model and wallet", style="bold cyan")
    opened = False
    while True:
        model = account["model"]
        if (
            not model
            or not account.get("agent_limits")
            or not account.get("model_configured", True)
        ):
            typer.echo(
                "Select a configured model in the panel. If none are available, contact the administrator."
            )
        elif Decimal(account["available_usd"]) <= 0 and any(
            Decimal(model[k]) > 0
            for k in ("input_usd_per_million", "output_usd_per_million")
        ):
            typer.echo(
                "No available credit. Ask the administrator to credit your wallet, then recheck here."
            )
        else:
            return account
        if not opened:
            open_panel(base)
            opened = True
        action = choose(
            ["Recheck account", "Open panel", "Sign out", "Offline demo", "Exit"]
        )
        if action == "Open panel":
            open_panel(base)
        elif action == "Recheck account":
            latest = auth.current_account()
            if not latest or latest["email"] != account["email"]:
                return "Restart"
            account = latest
        else:
            return action


def pick_session(base, account, session):
    rows = session.saved()
    if not rows:
        typer.echo("No saved sessions for this project, account and model.")
        return session
    labels = [f"{date} UTC  |  {count} turns  |  {sid}" for sid, count, date in rows]
    selected = choose(["Back", *labels])
    if selected not in labels:
        return session
    sid = rows[labels.index(selected)][0]
    action = choose(["Resume and save future turns", "Delete", "Back"])
    if action.startswith("Resume"):
        return Session(base, account, resume=sid)
    if action == "Delete":
        try:
            sessions(delete=sid)
        except typer.Abort:
            return session
        if sid == session.id:
            return Session(base, account)
    return session


@dataclass
class Limits:
    steps: int = 4
    budget: Decimal = Decimal("0.10")
    output: int = 1024

    def edit(self):
        while True:
            amount = typer.prompt("USD per task", default=str(self.budget))
            if (
                re.fullmatch(r"[0-9]{1,8}(?:[.][0-9]{1,12})?", amount)
                and Decimal(amount) > 0
            ):
                break
            typer.echo("Enter a positive USD amount.")

        def number(label, default, maximum):
            while True:
                n = typer.prompt(label, default=default, type=int)
                if 1 <= n <= maximum:
                    return n
                typer.echo(f"Choose between 1 and {maximum}.")

        steps = number("Model calls per task", self.steps, 10)
        output = number("Output tokens per call", self.output, 2147483647)
        self.steps, self.output, self.budget = steps, output, Decimal(amount)


def workspace(base, account, session, limits):
    model = account["model"]
    ui.console.print("  3 / 3   Agent ready", style="bold green")
    typer.echo(f"  {model['id']}  |  Available USD {account['available_usd']}")
    typer.echo(
        f"  USD per 1M: {model['input_usd_per_million']} in / {model['output_usd_per_million']} out"
    )
    typer.echo(
        f"  Paid tasks: up to {limits.steps} calls / USD {limits.budget:f} each task. Earlier turns are resent and billed."
    )
    typer.echo(
        "  Type your task below. Use /menu for sessions, account and settings. /exit to quit."
    )
    while True:
        if session.save:
            typer.echo(f"Saving plaintext session {session.id}")
        prompt = ui.read_prompt()
        if not prompt:
            continue
        if prompt == "/exit":
            return "Exit", session
        if prompt.startswith("/"):
            action = {
                "/clear": "New private session",
                "/sessions": "Saved sessions",
                "/logout": "Sign out",
                "/wallet": "Account",
                "/model": "Open panel",
                "/save": "New saved session",
            }.get(prompt)
            if not action:
                action = choose(
                    [
                        "Back to agent",
                        "Account",
                        "Open panel",
                        "New private session",
                        "New saved session",
                        "Saved sessions",
                        "Task limits",
                        "Chat without tools",
                        "Offline demo",
                        "Sign out",
                        "Exit",
                    ]
                )
            if action == "Open panel":
                open_panel(base)
                if choose(["Refresh after changes", "Exit"]) == "Exit":
                    return "Exit", session
                return "Restart", session
            if action == "Account":
                return "Restart", session
            if action == "Task limits":
                limits.edit()
                typer.echo(
                    f"USD {limits.budget:f} per task | {limits.steps} calls | {min(limits.output, account['agent_limits']['output'])} output tokens per call"
                )
            if action == "Chat without tools":
                live.run(None, False, None)
                return "Restart", session
            if action in ("Sign out", "Exit", "Offline demo"):
                return action, session
            if action == "Saved sessions":
                session = pick_session(base, account, session)
            if action.startswith("New "):
                session = Session(base, account, save=action == "New saved session")
                typer.echo("New session. Previous turns will not be sent.")
            continue
        try:
            agent.loop(
                prompt,
                session,
                base,
                account,
                limits.steps,
                limits.budget,
                min(limits.output, account["agent_limits"]["output"]),
            )
        except typer.Exit:
            typer.echo(
                "Task stopped. Check wallet history before retrying. Nothing will be resent automatically."
            )
            return "Restart", session


def start(demo):
    ui.console.print(ui.logo())
    session = None
    limits = Limits()
    while True:
        try:
            base = auth.origin()
            result = setup(base)
            if isinstance(result, dict):
                fresh = Session(base, result)
                if not session or session.scope != fresh.scope:
                    session = fresh
                    limits = Limits()
                result, session = workspace(base, result, session, limits)
            if result == "Sign out":
                auth.logout()
                return
        except (typer.Exit, webbrowser.Error):
            result = choose(["Retry connection", "Offline demo", "Exit"])
        except (KeyboardInterrupt, typer.Abort, EOFError):
            return
        if result == "Exit":
            return
        if result == "Offline demo":
            demo()
            return
