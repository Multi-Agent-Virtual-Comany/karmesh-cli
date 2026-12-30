"""Local, bounded agent loop. Tool proposals are data, never shell commands."""

import json
import re
from decimal import Decimal
from typing import Annotated
from uuid import uuid4

import typer

from karmesh_cli import live, ui
from karmesh_cli.sessions import Session
from karmesh_cli.tools import display, load, resolve_file


def weight(message):
    return 16 + len(json.dumps(message, ensure_ascii=False).encode())


def context(turns, current, limits, output):
    # Same conservative UTF-8 accounting as the gateway. Never split the active turn.
    space = min(400000, limits["context"] - output - 64 - limits["overhead"])
    space -= sum(map(weight, current))
    if space < 0 or len(current) > 101:
        live.fail(
            "Current task exceeds context. Shorten the request or choose a larger model."
        )
    result = list(current)
    for question, answer in reversed(turns):
        pair = [
            {"role": "user", "content": question},
            {"role": "assistant", "content": answer},
        ]
        space -= sum(map(weight, pair))
        if space < 0 or len(result) + 2 > 101:
            break
        result[:0] = pair
    omitted = len(turns) - (len(result) - len(current)) // 2
    if omitted:
        typer.echo(f"Context: omitted {omitted} older turns.")
    return result


def arguments(call):
    if call["type"] != "function" or call["function"]["name"] != "read_file":
        raise ValueError()
    args = json.loads(call["function"]["arguments"])
    if (
        not isinstance(args, dict)
        or set(args) != {"path"}
        or not isinstance(args["path"], str)
    ):
        raise ValueError()
    path = args["path"]
    if not path or len(path) > 512 or not path.isprintable():
        raise ValueError()
    return path


def read_file(path):
    try:
        target = resolve_file(path)
        if not typer.confirm(f"Read locally {str(target)!a}?", default=False):
            return "User declined. Do not retry."
        data = load(resolve_file(path)).encode()
        excerpt = data[:4096].decode("utf-8", errors="ignore")
        display(excerpt)
        typer.echo(f"End of preview ({len(data)} bytes total).")
        if not typer.confirm(
            "Send this excerpt to the model for this task? Saved answers may quote it",
            default=False,
        ):
            return "User declined. Do not retry."
        return json.dumps(
            {"excerpt": excerpt, "truncated": len(data) > 4096}, ensure_ascii=False
        )
    except (typer.BadParameter, OSError, ValueError, RuntimeError):
        return "Unavailable. Use a regular non-hidden project UTF-8 file up to 256 KiB."


def refresh(base, account):
    current, token, latest = live.connect()
    if current != base or any(
        latest[k] != account[k] for k in ("email", "model", "agent_limits")
    ):
        live.fail("Account or model changed. Restart agent.")
    return token


def loop(prompt, session, base, account, steps, budget, output):
    model = account["model"]
    current = [{"role": "user", "content": prompt}]
    spent = Decimal(0)
    seen = set()
    for step in range(1, steps + 1):
        messages = context(session.turns, current, account["agent_limits"], output)
        token = refresh(base, account)
        typer.echo(
            f"Step {step}/{steps}  |  Remaining task budget USD {budget - spent:f}"
        )
        ui.assistant()
        text, receipt = live.send(
            base,
            token,
            {
                "key": str(uuid4()),
                "model": model["id"],
                "version": model["price_version"],
                "agent": True,
                "messages": messages,
                "max_output": output,
                "remaining": format(budget - spent, "f"),
            },
        )
        spent += Decimal(receipt["usd"])
        if receipt.get("invalid_call") or "calls" not in receipt:
            live.fail(
                "Incomplete or unsupported response. No tool executed for this step."
            )
        calls = receipt["calls"]
        if not calls:
            if not text.strip():
                live.fail("Empty model response.")
            session.append(prompt, text)
            typer.echo(f"Task total USD {spent:f}")
            return
        if step == steps or spent >= budget:
            live.fail("Task limit reached. Pending tools were not run.")
        try:
            paths = [arguments(call) for call in calls]
        except (KeyError, ValueError, TypeError, RecursionError):
            live.fail("Invalid tool arguments. No tool executed for this step.")
        if len(set(paths)) != len(paths) or seen.intersection(paths):
            live.fail("Repeated file request stopped.")
        seen.update(paths)
        current.append({"role": "assistant", "content": text, "tool_calls": calls})
        for call, path in zip(calls, paths, strict=True):
            current.append(
                {"role": "tool", "tool_call_id": call["id"], "content": read_file(path)}
            )


def agent(
    message: Annotated[str | None, typer.Argument()] = None,
    save: bool = False,
    resume: str | None = None,
    steps: Annotated[int, typer.Option(min=1, max=10)] = 4,
    budget: str = "0.10",
    max_output: Annotated[int, typer.Option(min=1)] = 1024,
):
    """Run a local agent. Budget in USD per user task. --save stores plaintext."""
    if (
        not re.fullmatch(r"[0-9]{1,8}(?:\.[0-9]{1,12})?", budget)
        or Decimal(budget) <= 0
    ):
        raise typer.BadParameter("Use a positive decimal USD budget.")
    base, _, account = live.connect()
    limits = account.get("agent_limits")
    if not limits:
        live.fail("Configure a tool-capable model and update the gateway.")
    model = account["model"]
    output = min(max_output, limits["output"])
    session = Session(base, account, save, resume)
    if message is None:
        ui.console.print(ui.logo())
    typer.echo(
        f"Agent | {account['email']} | {model['id']} | {steps} calls / USD {budget} per task"
    )
    typer.echo("Tools: read_file | Previous turns are resent and billed.")
    while True:
        if session.save:
            typer.echo(
                f"Plaintext session {session.id} | {len(session.turns)} recent turns"
            )
        if message is None:
            typer.echo("/clear  /exit")
        prompt = ui.read_prompt() if message is None else message.strip()
        if prompt == "/exit":
            return
        if prompt == "/clear":
            session = Session(base, account, session.save)
        elif prompt:
            loop(prompt, session, base, account, steps, Decimal(budget), output)
        if message is not None:
            return
