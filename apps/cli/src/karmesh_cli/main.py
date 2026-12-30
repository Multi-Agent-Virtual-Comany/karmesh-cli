import sys
from importlib.metadata import version
from typing import Annotated
from uuid import uuid4

import typer
from platformdirs import user_config_dir, user_data_dir

from karmesh_cli import auth, ui
from karmesh_cli.agent import agent
from karmesh_cli.demo import DemoGateway
from karmesh_cli.notes import record
from karmesh_cli.sessions import sessions
from karmesh_cli.tools import tools
from karmesh_cli.ui import console

app = typer.Typer(add_completion=False, invoke_without_command=True)


app.add_typer(tools, name="tools")
app.command()(agent)
app.command()(sessions)
app.command()(auth.login)
app.command()(auth.whoami)
app.command()(auth.logout)


def account_summary(gateway: DemoGateway) -> str:
    a = gateway.account
    return (
        f"{a.model}  |  Demo wallet: ${a.available_usd:.4f}\n"
        f"Per million tokens: ${a.input_per_million:.2f} in, "
        f"${a.output_per_million:.2f} out  ({a.price_version})"
    )


def run_demo(message: str | None = None, save: bool = False) -> None:
    session = uuid4().hex[:12]
    if save:
        console.print("Saving demo history locally as plaintext.")
    gateway = DemoGateway()
    a = gateway.account
    if message is None:
        ui.welcome(
            model=a.model,
            wallet=f"${a.available_usd:.4f} simulated",
            rates=f"${a.input_per_million:.2f} in   /   ${a.output_per_million:.2f} out",
        )
    else:
        console.print("Offline demo  |  No network or real charges", style="cyan")
    while True:
        prompt = ui.read_prompt() if message is None else message.strip()
        if prompt == "/exit":
            return
        if prompt in ("/wallet", "/model"):
            console.print(account_summary(gateway))
        elif prompt == "/help":
            ui.help_menu(False)
        elif prompt.startswith("/"):
            console.print("Unknown command. Try /help.")
        elif prompt:
            try:
                reply, cost = gateway.chat(prompt)
            except ValueError as exc:
                console.print(str(exc), style="yellow")
                raise typer.Exit(1) from exc
            if save:
                record("chat", prompt + "\n" + reply, session)
            if message is None:
                ui.assistant()
            console.print(reply, markup=False)
            console.print(
                f"Simulated cost: ${cost:.4f}  |  "
                f"Remaining: ${gateway.account.available_usd:.4f}",
                style="dim cyan",
            )
        if message is not None:
            return


@app.callback()
def main(
    ctx: typer.Context,
    show_version: Annotated[bool, typer.Option("--version")] = False,
) -> None:
    """Karmesh local assistant."""
    if show_version:
        console.print(f"Karmesh {version('karmesh-cli')}")
        raise typer.Exit()
    if ctx.invoked_subcommand is None:
        from karmesh_cli.startup import start

        start(run_demo)


@app.command()
def chat(
    demo: Annotated[bool, typer.Option("--demo", help="Run offline.")] = False,
    message: Annotated[str | None, typer.Argument()] = None,
    save: Annotated[
        bool, typer.Option("--save", help="Save turns locally in plaintext.")
    ] = False,
    max_output: Annotated[
        int | None, typer.Option(min=1, help="Live output token cap.")
    ] = None,
) -> None:
    """Chat with the selected model or run the offline demo."""
    if demo:
        run_demo(message, save)
    else:
        from karmesh_cli.live import run

        run(message, save, max_output)


def vault_status() -> str:
    import keyring
    from keyring.errors import KeyringError

    try:
        backend = keyring.get_keyring()
        if backend.priority <= 0:
            return "unavailable"
        # Probe only a dedicated dummy entry, never a user's credentials.
        backend.get_password("karmesh-doctor", "probe")
        return f"readable ({type(backend).__name__})"
    except (KeyringError, RuntimeError, OSError):
        return "unavailable"


@app.command()
def doctor() -> None:
    """Show local paths and credential backend availability."""
    console.print(f"Python: {sys.version.split()[0]}")
    console.print("Config:", user_config_dir("karmesh", appauthor=False), markup=False)
    console.print("Data:", user_data_dir("karmesh", appauthor=False), markup=False)
    console.print("Keyring:", vault_status())
