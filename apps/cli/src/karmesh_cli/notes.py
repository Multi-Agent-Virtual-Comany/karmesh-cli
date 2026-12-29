"""Local-only project notes and opt-in conversation history."""

import sqlite3
from contextlib import closing, contextmanager
from pathlib import Path
from typing import Annotated

import typer
from platformdirs import user_data_path

from karmesh_cli.tools import display, tools


@contextmanager
def database():
    base = user_data_path("karmesh", appauthor=False)
    base.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(base / "local.sqlite3")) as db, db:
        db.execute("""CREATE TABLE IF NOT EXISTS notes(
            id INTEGER PRIMARY KEY, project TEXT NOT NULL, kind TEXT NOT NULL,
            body TEXT NOT NULL, done INTEGER NOT NULL DEFAULT 0, session TEXT)""")
        db.execute("CREATE INDEX IF NOT EXISTS project_notes ON notes(project,kind,id)")
        yield db, str(Path.cwd().resolve())


def record(kind, text, session=None):
    if not text.strip():
        raise typer.BadParameter("Text is required")
    with database() as (db, project):
        db.execute(
            "INSERT INTO notes(project,kind,body,session) VALUES(?,?,?,?)",
            (project, kind, text, session),
        )


def show(kind, query=""):
    with database() as (db, project):
        for key, text, done, session in db.execute(
            "SELECT id,body,done,session FROM notes WHERE project=? AND kind=? ORDER BY id DESC",
            (project, kind),
        ):
            if query.casefold() in text.casefold():
                tag = ("[x]" if done else "[ ]") if kind == "todo" else (session or "")
                display(f"{key} {tag} {text}")


def change(kind, key, *, complete=False):
    with database() as (db, project):
        op = "UPDATE notes SET done=1" if complete else "DELETE FROM notes"
        if not db.execute(
            op + " WHERE project=? AND kind=? AND id=?", (project, kind, key)
        ).rowcount:
            raise typer.BadParameter("No such entry in this project")


@tools.command("todo-list")
def todo(text: Annotated[str | None, typer.Argument()] = None, done: int | None = None):
    """List tasks, add a task, or complete one with --done ID."""
    if done is not None:
        change("todo", done, complete=True)
    elif text:
        record("todo", text)
    show("todo")


@tools.command("memory")
def memory(
    text: Annotated[str | None, typer.Argument()] = None, forget: int | None = None
):
    """Manage plaintext notes stored for this local project."""
    if forget is not None:
        change("memory", forget)
    elif text:
        record("memory", text)
    show("memory")


@tools.command("session-search")
def session_search(query: str):
    """Search local demo turns explicitly saved with --save."""
    show("chat", query)


@tools.command("session-clear")
def session_clear():
    """Clear saved turns only in the current project."""
    typer.confirm("Delete this project's saved demo turns?", abort=True)
    with database() as (db, project):
        db.execute("DELETE FROM notes WHERE project=? AND kind='chat'", (project,))
