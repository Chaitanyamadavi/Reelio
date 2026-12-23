"""Single-writer workflow journal. The API lifespan holds the project root lease."""

import hashlib
import json
import sqlite3
from contextlib import closing, contextmanager
from time import time
from uuid import UUID

from pydantic import TypeAdapter, ValidationError

from reelio_core.errors import EditConflict, ExportNotFound, StorageError

from .models import Artifact, Event, Run, Summary

ARTIFACT = TypeAdapter(Artifact)


def digest(data: bytes):
    return hashlib.sha256(data).hexdigest()


def key_for(data):
    return digest(json.dumps(data, sort_keys=True, separators=(",", ":")).encode())


class Journal:
    def __init__(self, root):
        root.mkdir(exist_ok=True, parents=True)
        self.path = root / ".reelio-workflows.sqlite3"
        if self.path.is_symlink():
            raise StorageError("Invalid workflow storage.")
        with self.connect() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS runs(
                    id TEXT PRIMARY KEY, project TEXT NOT NULL, request TEXT NOT NULL,
                    name TEXT NOT NULL, status TEXT NOT NULL, updated REAL NOT NULL,
                    document TEXT NOT NULL, UNIQUE(project,request));
                CREATE INDEX IF NOT EXISTS recent ON runs(project,updated);
                CREATE TABLE IF NOT EXISTS events(
                    run TEXT, cursor INTEGER, document TEXT NOT NULL, PRIMARY KEY(run,cursor));
                CREATE TABLE IF NOT EXISTS encodes(
                    token TEXT PRIMARY KEY, input_hash TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS objects(
                    project TEXT, hash TEXT, value BLOB NOT NULL, PRIMARY KEY(project,hash));
                CREATE TABLE IF NOT EXISTS cache(
                    project TEXT, key TEXT, hash TEXT NOT NULL, PRIMARY KEY(project,key));
            """)

    @contextmanager
    def connect(self):
        with closing(sqlite3.connect(self.path, timeout=5)) as db, db:
            yield db

    def save(self, run: Run, message: str, task_id: str | None = None):
        run.updated_at = time()
        run.cursor += 1
        task = run.tasks.get(task_id)
        event = Event(
            cursor=run.cursor,
            time=run.updated_at,
            task_id=task_id,
            status=task.status if task else run.status,
            progress=task.progress if task else 0,
            message=message,
        )
        with self.connect() as db:
            db.execute(
                """INSERT INTO runs VALUES(?,?,?,?,?,?,?)
                ON CONFLICT(id) DO UPDATE SET status=excluded.status, updated=excluded.updated,
                document=excluded.document""",
                (
                    str(run.id),
                    str(run.project_id),
                    str(run.workflow.request_id),
                    run.workflow.name,
                    run.status,
                    run.updated_at,
                    run.model_dump_json(),
                ),
            )
            db.execute(
                "INSERT INTO events VALUES(?,?,?)",
                (str(run.id), event.cursor, event.model_dump_json()),
            )

    def get(self, project: UUID, identifier: UUID):
        with self.connect() as db:
            row = db.execute(
                "SELECT document FROM runs WHERE project=? AND id=?",
                (str(project), str(identifier)),
            ).fetchone()
        if not row:
            raise ExportNotFound("Workflow not found.")
        return Run.model_validate_json(row[0])

    def lookup(self, project, request):
        with self.connect() as db:
            row = db.execute(
                "SELECT document FROM runs WHERE project=? AND request=?",
                (str(project), str(request)),
            ).fetchone()
        return Run.model_validate_json(row[0]) if row else None

    def unfinished(self):
        with self.connect() as db:
            rows = db.execute(
                "SELECT document FROM runs WHERE status IN ('running','pausing','cancelling','failed')"
            ).fetchall()
        return [Run.model_validate_json(row[0]) for row in rows]

    def recent(self, project, offset=0, *, generation=False):
        with self.connect() as db:
            rows = db.execute(
                """SELECT id,name,status,updated FROM runs WHERE project=?
                AND (?=0 OR json_extract(document,'$.workflow.tasks[0].action.kind')='generate')
                ORDER BY updated DESC LIMIT 50 OFFSET ?""",
                (str(project), int(generation), offset),
            ).fetchall()
        return [Summary(id=i, name=n, status=s, updated_at=u) for i, n, s, u in rows]

    def events(self, project, identifier, after):
        with self.connect() as db:
            rows = db.execute(
                """SELECT events.document FROM events JOIN runs ON runs.id=events.run
                 WHERE runs.project=? AND run=? AND cursor>? ORDER BY cursor LIMIT 100""",
                (str(project), str(identifier), after),
            ).fetchall()
        return [Event.model_validate_json(row[0]) for row in rows]

    def bind_encode(self, token, input_hash):
        """Fence retries across the gap between MP4 publication and checkpoint."""
        with self.connect() as db:
            db.execute(
                "INSERT OR IGNORE INTO encodes VALUES(?,?)", (str(token), input_hash)
            )
            original = db.execute(
                "SELECT input_hash FROM encodes WHERE token=?", (str(token),)
            ).fetchone()
            if original[0] != input_hash:
                raise EditConflict("Render inputs changed. Start a new workflow.")

    def put(self, project, key, artifact):
        data = ARTIFACT.dump_json(artifact)
        sha = digest(data)
        with self.connect() as db:
            db.execute(
                "INSERT OR REPLACE INTO objects VALUES(?,?,?)",
                (str(project), sha, data),
            )
            db.execute(
                "INSERT OR REPLACE INTO cache VALUES(?,?,?)", (str(project), key, sha)
            )

    def cached(self, project, key):
        with self.connect() as db:
            row = db.execute(
                """SELECT hash,value FROM cache JOIN objects USING(project,hash)
                           WHERE project=? AND key=?""",
                (str(project), key),
            ).fetchone()
        if row and digest(row[1]) == row[0]:
            try:
                return ARTIFACT.validate_json(row[1])
            except ValidationError:
                pass
        return None
