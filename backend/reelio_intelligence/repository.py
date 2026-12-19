"""Immutable content cache with an atomic pointer per imported asset."""

import hashlib
import json
import sqlite3
from contextlib import closing, contextmanager

from reelio_core.errors import StorageError


def fingerprint(*parts):
    return hashlib.sha256(
        json.dumps(parts, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


@contextmanager
def database(store, project):
    directory = store.visual_directory(project)
    directory.mkdir(exist_ok=True)
    path = directory / "intelligence.sqlite3"
    if path.is_symlink():
        raise StorageError("Invalid media index storage.")
    with closing(sqlite3.connect(path, timeout=10, isolation_level=None)) as db:
        db.row_factory = sqlite3.Row
        db.executescript("""
            CREATE TABLE IF NOT EXISTS cache(key TEXT PRIMARY KEY, value BLOB, digest TEXT);
            CREATE TABLE IF NOT EXISTS catalog(asset TEXT PRIMARY KEY, identity TEXT, source TEXT, manifest TEXT);
            CREATE TABLE IF NOT EXISTS speech(source TEXT, start INTEGER, end INTEGER, key TEXT, PRIMARY KEY(source,start,end));
        """)
        yield db


def cached(db, key):
    row = db.execute("SELECT value,digest FROM cache WHERE key=?", (key,)).fetchone()
    if row and hashlib.sha256(row["value"]).digest() == row["digest"]:
        return row["value"]
    return None


def save(db, key, value):
    db.execute(
        "INSERT OR REPLACE INTO cache VALUES(?,?,?)",
        (key, value, hashlib.sha256(value).digest()),
    )
    return value
