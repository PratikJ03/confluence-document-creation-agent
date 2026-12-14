"""Encrypted SQLite state with atomic updates; keep the directory on persistent storage."""

import json
import os
import sqlite3
import time
from contextlib import contextmanager
from pathlib import Path
from cryptography.fernet import Fernet


class StateStore:
    def __init__(self, directory):
        directory = Path(directory)
        directory.mkdir(parents=True, exist_ok=True, mode=0o700)
        key_file = directory / "state.key"
        self.path = directory / "state.db"
        # Serialize first-use key creation across workers using the database lock.
        with self.connection() as conn:
            try:
                descriptor = os.open(key_file, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            except FileExistsError:
                pass
            else:
                with os.fdopen(descriptor, "wb") as handle:
                    handle.write(Fernet.generate_key())
            self.cipher = Fernet(key_file.read_bytes())
            conn.execute(
                "CREATE TABLE IF NOT EXISTS records (kind TEXT, id TEXT, value BLOB, expires INTEGER, PRIMARY KEY(kind,id))"
            )
        os.chmod(self.path, 0o600)

    @contextmanager
    def connection(self):
        conn = sqlite3.connect(self.path, timeout=15)
        try:
            conn.execute("BEGIN IMMEDIATE")
            yield conn
            conn.commit()
        except BaseException:
            conn.rollback()
            raise
        finally:
            conn.close()

    def _encode(self, value):
        return self.cipher.encrypt(json.dumps(value).encode())

    def _load(self, conn, kind, key):
        row = conn.execute(
            "SELECT value,expires FROM records WHERE kind=? AND id=?", (kind, key)
        ).fetchone()
        if not row or row[1] <= int(time.time()):
            return None
        return json.loads(self.cipher.decrypt(row[0]))

    def put(self, kind, key, value, ttl):
        with self.connection() as conn:
            conn.execute("DELETE FROM records WHERE expires<=?", (int(time.time()),))
            conn.execute(
                "INSERT OR REPLACE INTO records VALUES (?,?,?,?)",
                (kind, key, self._encode(value), int(time.time()) + ttl),
            )

    def get(self, kind, key):
        with self.connection() as conn:
            return self._load(conn, kind, key)

    def take(self, kind, key):
        with self.connection() as conn:
            value = self._load(conn, kind, key)
            conn.execute("DELETE FROM records WHERE kind=? AND id=?", (kind, key))
            return value

    def mutate(self, kind, key, change, ttl=None):
        with self.connection() as conn:
            value = self._load(conn, kind, key)
            if value is None or not change(value):
                return None
            if ttl is None:
                conn.execute(
                    "UPDATE records SET value=? WHERE kind=? AND id=?",
                    (self._encode(value), kind, key),
                )
            else:
                conn.execute(
                    "UPDATE records SET value=?,expires=? WHERE kind=? AND id=?",
                    (self._encode(value), int(time.time()) + ttl, kind, key),
                )
            return value
