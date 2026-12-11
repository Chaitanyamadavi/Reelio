import sqlite3
from contextlib import closing, contextmanager
from pathlib import Path
from uuid import UUID

from reelio_core.errors import EditConflict, ExportNotFound, StorageError
from reelio_core.store import ProjectStore

from .models import (
    AnalysisRequest,
    AnalysisStatus,
    Candidates,
    MediaSummary,
    Segment,
    SegmentPage,
)

SCHEMA = """
CREATE TABLE IF NOT EXISTS analysis (
 id TEXT PRIMARY KEY, sequence INTEGER NOT NULL, request TEXT NOT NULL,
 status TEXT NOT NULL, fingerprints TEXT NOT NULL, owner TEXT
);
CREATE TABLE IF NOT EXISTS inputs (
 asset TEXT NOT NULL, kind TEXT NOT NULL, value TEXT NOT NULL, PRIMARY KEY(asset, kind)
);
CREATE TABLE IF NOT EXISTS analysis_input (
 job TEXT NOT NULL, asset TEXT NOT NULL, kind TEXT NOT NULL, value TEXT NOT NULL,
 PRIMARY KEY(job, asset, kind)
);
CREATE TABLE IF NOT EXISTS chunk (
 job TEXT NOT NULL, asset TEXT NOT NULL, start INTEGER NOT NULL, end INTEGER NOT NULL,
 signals TEXT NOT NULL, silence TEXT NOT NULL, speech_done INTEGER NOT NULL DEFAULT 0, PRIMARY KEY(job, asset, start)
);
CREATE TABLE IF NOT EXISTS transcript (
 job TEXT NOT NULL, asset TEXT NOT NULL, start INTEGER NOT NULL, end INTEGER NOT NULL,
 cue TEXT NOT NULL, search TEXT NOT NULL, PRIMARY KEY(job, asset, start, end, search)
);
CREATE INDEX IF NOT EXISTS transcript_range ON transcript(job, asset, start);
CREATE TABLE IF NOT EXISTS candidates (
 job TEXT PRIMARY KEY, data TEXT NOT NULL, settings TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS styles (id TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS exports (
 id TEXT PRIMARY KEY, sequence INTEGER NOT NULL, payload TEXT NOT NULL,
 data TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS shorts (id TEXT PRIMARY KEY, data TEXT NOT NULL);
"""


class Repository:
    def __init__(self, store: ProjectStore, project_id: UUID):
        store.load(project_id)
        directory = store.clipping_directory(project_id)
        directory.mkdir(exist_ok=True)
        self.path = directory / "workspace.sqlite3"
        if self.path.is_symlink():
            raise StorageError("Clipping storage is invalid.")
        self.project_id = project_id

    @contextmanager
    def connect(self, *, write: bool = False):
        with closing(sqlite3.connect(self.path, timeout=10)) as connection, connection:
            connection.row_factory = sqlite3.Row
            if connection.execute("PRAGMA user_version").fetchone()[0] == 0:
                connection.executescript(SCHEMA + "\nPRAGMA user_version = 1;")
            if write:
                connection.execute("BEGIN IMMEDIATE")
            yield connection

    def analysis(self, identifier: UUID, conn=None):
        if conn is None:
            with self.connect() as db:
                return self.analysis(identifier, db)
        row = conn.execute(
            "SELECT * FROM analysis WHERE id = ?", (str(identifier),)
        ).fetchone()
        if row is None:
            raise ExportNotFound("Clipping analysis not found.")
        return row

    def status(self, identifier: UUID, conn=None):
        return AnalysisStatus.model_validate_json(
            self.analysis(identifier, conn)["status"]
        )

    def request(self, identifier: UUID):
        return AnalysisRequest.model_validate_json(self.analysis(identifier)["request"])

    def update(self, identifier: UUID, **values):
        with self.connect(write=True) as db:
            current = self.status(identifier, db)
            status = current.model_copy(update=values)
            db.execute(
                "UPDATE analysis SET status = ? WHERE id = ?",
                (status.model_dump_json(), str(identifier)),
            )
        return status

    def input(self, asset: UUID, kind: str, job: UUID | None = None):
        with self.connect() as db:
            if job is None:
                row = db.execute(
                    "SELECT value FROM inputs WHERE asset = ? AND kind = ?",
                    (str(asset), kind),
                ).fetchone()
            else:
                row = db.execute(
                    "SELECT value FROM analysis_input WHERE job = ? AND asset = ? AND kind = ?",
                    (str(job), str(asset), kind),
                ).fetchone()
            return row[0] if row else None

    def input_path(self) -> Path:
        return self.path.parent

    def candidate_page(self, identifier: UUID, db=None):
        if db is None:
            with self.connect() as conn:
                return self.candidate_page(identifier, conn)
        status = self.status(identifier, db)
        row = db.execute(
            "SELECT data FROM candidates WHERE job = ?", (str(identifier),)
        ).fetchone()
        return (
            Candidates.model_validate_json(row[0])
            if row
            else Candidates(revision=status.candidate_revision, items=())
        )

    def check_revision(self, identifier, revision, db):
        page = self.candidate_page(identifier, db)
        if page.revision != revision:
            raise EditConflict("Candidates changed. Reload the current revision.")
        return page

    def segments(
        self,
        identifier: UUID,
        asset: UUID | None,
        start: int,
        end: int,
        query: str,
        offset: int,
        limit: int,
        include_words: bool = False,
    ):
        with self.connect() as db:
            assets = self.request(identifier).asset_ids
            if asset is not None and asset not in assets:
                raise ExportNotFound("Recording segment not found for this analysis.")
            clauses = ["job = ?", "start < ?", "end > ?"]
            params = [str(identifier), end, start]
            if asset is not None:
                clauses.append("asset = ?")
                params.append(str(asset))
            if query:
                clauses.append("instr(search, ?) > 0")
                params.append(query.casefold())
            rows = db.execute(
                "SELECT cue FROM transcript WHERE "
                + " AND ".join(clauses)
                + " ORDER BY asset, start, end, search LIMIT ? OFFSET ?",
                (*params, limit + 1, offset),
            ).fetchall()
        items = tuple(Segment.model_validate_json(row[0]) for row in rows[:limit])
        if not include_words:
            items = tuple(
                item.model_copy(
                    update={"cue": item.cue.model_copy(update={"words": ()})}
                )
                for item in items
            )
        return SegmentPage(
            items=items, next_offset=offset + limit if len(rows) > limit else None
        )

    def summaries(self, identifier: UUID, assets):
        with self.connect() as db:
            result = []
            for asset in assets:
                rows = db.execute(
                    "SELECT start, end, signals FROM chunk WHERE job = ? AND asset = ? ORDER BY start",
                    (str(identifier), str(asset.id)),
                )
                from .analysis import compile_summary

                values = compile_summary(rows)
                cues = db.execute(
                    "SELECT count(*) FROM transcript WHERE job = ? AND asset = ?",
                    (str(identifier), str(asset.id)),
                ).fetchone()[0]
                result.append(
                    MediaSummary(
                        asset_id=asset.id,
                        duration_us=asset.duration_us,
                        transcript_segments=cues,
                        **values,
                    )
                )
            return result
