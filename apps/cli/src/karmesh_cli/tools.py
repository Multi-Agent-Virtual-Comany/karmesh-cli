"""Manual project tools. No model or remote execution entry point."""

import difflib
import os
import subprocess
import tempfile
from pathlib import Path

import typer

tools = typer.Typer(
    help="Local workspace tools. Run from a trusted project root.", no_args_is_help=True
)
LIMIT = 256 * 1024
SKIP = {
    "node_modules",
    "__pycache__",
    "id_rsa",
    "id_ed25519",
    "credentials.json",
    "secrets.json",
    "venv",
    "dist",
    "build",
}


def allowed(name):
    key = name.lower()
    return (
        not key.startswith(".")
        and key not in SKIP
        and not key.endswith((".key", ".pem", ".pfx", ".p12", ".env", " ", "."))
        and ":" not in name
    )


def resolve_file(name):
    root = Path.cwd().resolve()
    rel = Path(name)
    if rel.anchor or not rel.parts or not all(allowed(part) for part in rel.parts):
        raise typer.BadParameter("Use a non-hidden project-relative file")
    path = root
    for part in rel.parts:
        path = path / part
        if path.is_symlink() or path.is_junction():
            raise typer.BadParameter("Links are excluded")
    if not path.resolve().is_relative_to(root) or (
        path.exists() and (not path.is_file() or path.stat().st_nlink > 1)
    ):
        raise typer.BadParameter("Only regular project files are supported")
    return path


def load(path):
    with path.open("rb") as file:
        data = file.read(LIMIT + 1)
    if len(data) > LIMIT or b"\0" in data:
        raise ValueError("Expected UTF-8 text up to 256 KiB")
    return data.decode("utf-8")


def display(text):
    typer.echo(
        "".join(c if c.isprintable() or c in "\n\t" else ascii(c)[1:-1] for c in text)
    )


@tools.command("read-file")
def read_file(path: str, start: int = 1, lines: int = 100):
    """Print a numbered excerpt."""
    target = resolve_file(path)
    if start < 1 or not 1 <= lines <= 500:
        raise typer.BadParameter("Start at 1 or later and choose 1-500 lines")
    try:
        text = load(target)
    except (OSError, ValueError) as err:
        raise typer.BadParameter(str(err)) from err
    for index, line in enumerate(
        text.splitlines()[start - 1 : start - 1 + lines], start
    ):
        display(f"{index}: {line}")


def files():
    for base, dirs, names in os.walk(Path.cwd()):
        parent = Path(base)
        dirs[:] = sorted(
            d
            for d in dirs
            if allowed(d)
            and not (parent / d).is_junction()
            and not (parent / d).is_symlink()
        )
        for name in sorted(names):
            try:
                yield resolve_file((parent / name).relative_to(Path.cwd()))
            except (typer.BadParameter, OSError, RuntimeError):
                continue


@tools.command("search-files")
def search_files(query: str, names: bool = False):
    """Search literal text or filenames, limited to 50 matches."""
    hits = 0
    for path in files():
        name = str(path.relative_to(Path.cwd()))
        try:
            rows = [name] if names else load(path).splitlines()
        except (ValueError, OSError):
            continue
        for line, value in enumerate(rows, 1):
            if query.casefold() in value.casefold():
                display(name if names else f"{name}:{line}: {value[:240]}")
                hits += 1
                if hits == 50:
                    return


@tools.command("write-file")
def write_file(path: str, text: str):
    """Create a new file without overwriting existing files."""
    target = resolve_file(path)
    data = text.encode()
    if len(data) > LIMIT or target.exists() or not target.parent.is_dir():
        raise typer.BadParameter(
            "Choose a new file in an existing directory (max 256 KiB)"
        )
    display(text)
    typer.confirm(f"Create {str(target)!a}?", abort=True)
    with resolve_file(path).open("xb") as file:
        file.write(data)


@tools.command("patch")
def patch(path: str, old: str, new: str):
    """Replace one unique substring after reviewing the diff."""
    target = resolve_file(path)
    try:
        before = load(target)
    except (OSError, ValueError) as err:
        raise typer.BadParameter(str(err)) from err
    if not old or before.count(old) != 1 or old == new:
        raise typer.BadParameter("Expected exactly one match and a changed value")
    after = before.replace(old, new, 1)
    if len(after.encode()) > LIMIT:
        raise typer.BadParameter("Result exceeds size limit")
    display(
        "\n".join(
            difflib.unified_diff(before.splitlines(), after.splitlines(), lineterm="")
        )
    )
    typer.confirm(f"Apply to {str(target)!a}?", abort=True)
    if load(resolve_file(path)) != before:
        raise typer.BadParameter("File changed during review")
    with tempfile.NamedTemporaryFile(dir=target.parent, delete=False) as handle:
        temp = Path(handle.name)
        handle.write(after.encode())
    try:
        temp.chmod(target.stat().st_mode)
        temp.replace(target)
    finally:
        temp.unlink(missing_ok=True)


@tools.command(
    "terminal",
    context_settings={"allow_extra_args": True, "ignore_unknown_options": True},
)
def terminal(ctx: typer.Context):
    """Run an explicitly approved local program with your full user permissions."""
    if not ctx.args:
        raise typer.BadParameter("Specify a program and arguments after --")
    typer.echo(f"Unrestricted local execution in {str(Path.cwd())!a}: {ctx.args!a}")
    typer.confirm("Run with your user permissions?", abort=True)
    try:
        result = subprocess.run(ctx.args, shell=False, timeout=60, check=False)
    except (OSError, subprocess.TimeoutExpired) as err:
        raise typer.BadParameter(str(err)) from err
    raise typer.Exit(result.returncode)
