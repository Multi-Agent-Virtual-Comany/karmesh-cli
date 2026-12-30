"""Only completed question/answer pairs are persisted, with explicit opt-in."""

import json
from contextlib import contextmanager
from uuid import uuid4

import typer

from karmesh_cli.notes import database


@contextmanager
def store():
    with database() as (db, project):
        db.execute("""CREATE TABLE IF NOT EXISTS agent_turns(
            id INTEGER PRIMARY KEY, project TEXT NOT NULL, scope TEXT NOT NULL,
            session TEXT NOT NULL, question TEXT NOT NULL, answer TEXT NOT NULL,
            created TEXT DEFAULT CURRENT_TIMESTAMP)""")
        db.execute(
            "CREATE INDEX IF NOT EXISTS agent_history ON agent_turns(project,scope,session,id)"
        )
        yield db, project


class Session:
    def __init__(self, base, account, save=False, resume=None):
        model = account["model"]
        self.scope = json.dumps(
            [base, account["email"], model["id"], model["price_version"]]
        )
        self.save = save or bool(resume)
        self.id = resume or uuid4().hex[:16]
        self.turns = []
        if resume:
            with store() as (db, project):
                rows = db.execute(
                    """SELECT question,answer FROM agent_turns
                  WHERE project=? AND scope=? AND session=? ORDER BY id DESC LIMIT 50""",
                    (project, self.scope, resume),
                ).fetchall()
            if not rows:
                raise typer.BadParameter(
                    "No session for this account, project and model version."
                )
            self.turns = list(reversed(rows))

    def saved(self):
        with store() as (db, project):
            return db.execute(
                """SELECT session,count(*),max(created) FROM agent_turns
                 WHERE project=? AND scope=? GROUP BY session ORDER BY max(id) DESC""",
                (project, self.scope),
            ).fetchall()

    def append(self, question, answer):
        if self.save:
            with store() as (db, project):
                db.execute(
                    """INSERT INTO agent_turns(project,scope,session,question,answer)
                  VALUES (?,?,?,?,?)""",
                    (project, self.scope, self.id, question, answer),
                )
        self.turns = (self.turns + [(question, answer)])[-50:]


def sessions(delete: str | None = None):
    """List local agent sessions in this project, or remove one by ID."""
    with store() as (db, project):
        if delete:
            typer.confirm(f"Delete local session {delete!a}?", abort=True)
            if not db.execute(
                "DELETE FROM agent_turns WHERE project=? AND session=?",
                (project, delete),
            ).rowcount:
                raise typer.BadParameter("Unknown session")
            typer.echo("Session deleted.")
            return
        rows = db.execute(
            """SELECT session,scope,count(*),max(created) FROM agent_turns
                WHERE project=? GROUP BY session,scope ORDER BY max(id) DESC""",
            (project,),
        ).fetchall()
        if not rows:
            typer.echo("No saved agent sessions in this project.")
        for sid, scope, count, date in rows:
            base, email, model, version = json.loads(scope)
            typer.echo(
                f"{sid}  {date} UTC  {count} turns  {model} v{version}  {email}  {base}"
            )
