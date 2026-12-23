"""Local model settings, encrypted credentials and request accounting."""

import hashlib
import json
import os
import sqlite3
from contextlib import closing, contextmanager
from pathlib import Path

from cryptography.fernet import Fernet, InvalidToken
from pydantic import ValidationError

from reelio_core.errors import EditConflict, InvalidEdit, StorageError

from .models import Completion, Profile, Settings, Usage

DEFAULTS = Settings(
    profiles=(
        Profile(
            id="local-summary",
            provider="numpy",
            model="lsa",
            capabilities=("summary",),
            ram_mib=64,
        ),
        Profile(
            id="whisper",
            provider="whisper",
            model="tiny",
            capabilities=("transcription",),
            cpu=2,
            ram_mib=384,
        ),
        Profile(
            id="voice",
            provider="flite",
            model="slt",
            capabilities=("speech",),
            ram_mib=64,
        ),
        *(
            Profile(
                id=p,
                provider=p,
                model="default",
                capabilities=("text", "reasoning", "summary"),
                enabled=False,
            )
            for p in ("codex", "claude")
        ),
    )
)


def fingerprint(value):
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


def identity(p):
    return [p.id, p.provider, p.endpoint, p.model]


@contextmanager
def isolated_key():
    """Keep the service key out of media workers and provider subprocesses."""
    key = os.environ.pop("REELIO_GATEWAY_KEY", None)
    try:
        yield key
    finally:
        if key:
            os.environ.setdefault("REELIO_GATEWAY_KEY", key)


class Registry:
    def __init__(self, root: Path, master_key: str | None = None):
        self.path = root / ".reelio-models.sqlite3"
        if self.path.is_symlink():
            raise StorageError("Invalid model storage.")
        root.mkdir(parents=True, exist_ok=True)
        self.origins = {
            "https://ollama.com",
            *(
                s.strip()
                for s in os.getenv("REELIO_MODEL_API_ORIGINS", "").split(",")
                if s.strip()
            ),
        }
        try:
            self.cipher = Fernet(master_key) if master_key else None
        except (ValueError, TypeError):
            self.cipher = None
        with self.db() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS config(id INTEGER PRIMARY KEY, version INTEGER, settings TEXT);
                CREATE TABLE IF NOT EXISTS credentials(id TEXT PRIMARY KEY, ciphertext BLOB);
                CREATE TABLE IF NOT EXISTS usage(id INTEGER PRIMARY KEY, record TEXT);
                CREATE TABLE IF NOT EXISTS responses(key TEXT PRIMARY KEY, digest TEXT, response TEXT);
            """)
            db.execute(
                "INSERT OR IGNORE INTO config VALUES(1,0,?)",
                (DEFAULTS.model_dump_json(),),
            )

    @contextmanager
    def db(self):
        with closing(sqlite3.connect(self.path, timeout=5)) as db, db:
            yield db

    def settings(self):
        with self.db() as db:
            version, raw = db.execute("SELECT version,settings FROM config").fetchone()
            return version, Settings.model_validate_json(raw)

    def configure(self, version, settings: Settings):
        if any(
            p.provider in ("ollama_api", "comfy_api") and p.origin not in self.origins
            for p in settings.profiles
        ):
            raise InvalidEdit("The server has not enabled this API origin.")
        with self.db() as db:
            db.execute("BEGIN IMMEDIATE")
            old, raw = db.execute("SELECT version,settings FROM config").fetchone()
            if old != version:
                raise EditConflict("Model settings changed. Reload before saving.")
            keep = [identity(p) for p in settings.profiles]
            for p in Settings.model_validate_json(raw).profiles:
                if identity(p) not in keep:
                    db.execute("DELETE FROM credentials WHERE id=?", (p.id,))
            db.execute(
                "UPDATE config SET version=version+1,settings=?",
                (settings.model_dump_json(),),
            )

    def set_key(self, version, name, value):
        with self.db() as db:
            db.execute("BEGIN IMMEDIATE")
            current, raw = db.execute("SELECT version,settings FROM config").fetchone()
            if current != version:
                raise EditConflict("Reload model settings.")
            p = next(
                (
                    p
                    for p in Settings.model_validate_json(raw).profiles
                    if p.id == name and p.provider in ("ollama_api", "comfy_api")
                ),
                None,
            )
            if not p:
                raise InvalidEdit("Unknown API profile.")
            if value:
                if not self.cipher:
                    raise InvalidEdit(
                        "Set REELIO_GATEWAY_KEY before storing credentials."
                    )
                if (
                    not value.isascii()
                    or not value.isprintable()
                    or not 1 <= len(value) <= 4096
                    or any(c.isspace() for c in value)
                ):
                    raise InvalidEdit("Invalid credential.")
                encrypted = self.cipher.encrypt(
                    json.dumps([identity(p), value]).encode()
                )
                db.execute(
                    "INSERT OR REPLACE INTO credentials VALUES(?,?)", (name, encrypted)
                )
            else:
                db.execute("DELETE FROM credentials WHERE id=?", (name,))
            db.execute("UPDATE config SET version=version+1")

    def key(self, p):
        if not self.cipher or p.origin not in self.origins:
            return None
        with self.db() as db:
            row = db.execute(
                "SELECT ciphertext FROM credentials WHERE id=?", (p.id,)
            ).fetchone()
        if row:
            try:
                target, secret = json.loads(self.cipher.decrypt(row[0]))
                if target == identity(p):
                    return secret
            except (ValueError, InvalidToken):
                pass
        return None

    def cached(self, key):
        with self.db() as db:
            row = db.execute(
                "SELECT digest,response FROM responses WHERE key=?", (key,)
            ).fetchone()
        if row and fingerprint([key, row[1]]) == row[0]:
            try:
                return Completion.model_validate_json(row[1])
            except ValidationError:
                pass
        return None

    def record(self, usage: Usage, key=None, result=None):
        with self.db() as db:
            db.execute(
                "INSERT INTO usage(record) VALUES(?)", (usage.model_dump_json(),)
            )
            if key and result:
                raw = result.model_dump_json()
                db.execute(
                    "INSERT OR REPLACE INTO responses VALUES(?,?,?)",
                    (key, fingerprint([key, raw]), raw),
                )
                db.execute(
                    "DELETE FROM responses WHERE rowid <= (SELECT max(rowid)-256 FROM responses)"
                )

    def history(self, offset=0):
        with self.db() as db:
            return [
                Usage.model_validate_json(row[0])
                for row in db.execute(
                    "SELECT record FROM usage ORDER BY id DESC LIMIT 100 OFFSET ?",
                    (offset,),
                )
            ]
