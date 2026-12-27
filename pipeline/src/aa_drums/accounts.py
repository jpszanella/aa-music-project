"""People, their songs and their practice log, in one SQLite file."""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
import secrets
import sqlite3
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

SESSION_SEC = 30 * 24 * 3600
MIN_PASSWORD = 10
MAX_SONGS = 20
_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
_SCRYPT = {"n": 2**14, "r": 8, "p": 5}  # OWASP's 16 MB setting

_SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY, email TEXT NOT NULL UNIQUE, name TEXT NOT NULL,
    password TEXT NOT NULL, profile TEXT NOT NULL DEFAULT '{}', created REAL NOT NULL);
CREATE TABLE IF NOT EXISTS sessions (
    token TEXT PRIMARY KEY, expires REAL NOT NULL,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE);
CREATE TABLE IF NOT EXISTS songs (
    job_id TEXT PRIMARY KEY, title TEXT NOT NULL, created REAL NOT NULL,
    trail INTEGER NOT NULL DEFAULT 0,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE);
CREATE TABLE IF NOT EXISTS practice (
    id INTEGER PRIMARY KEY, trail TEXT NOT NULL, step TEXT NOT NULL, bpm INTEGER NOT NULL,
    result TEXT NOT NULL, at REAL NOT NULL,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE);
CREATE INDEX IF NOT EXISTS practice_by_user ON practice(user_id, id);
"""


class AccountError(ValueError):
    """A problem the person can fix; the message is shown to them."""


def _hash_password(password: str, salt: bytes | None = None) -> str:
    salt = salt or os.urandom(16)
    digest = hashlib.scrypt(password.encode(), salt=salt, maxmem=64 * 1024 * 1024, **_SCRYPT)
    return f"{salt.hex()}${digest.hex()}"


def _password_matches(password: str, stored: str) -> bool:
    salt = bytes.fromhex(stored.split("$")[0])
    return hmac.compare_digest(_hash_password(password, salt), stored)


def _token_key(token: str) -> str:
    """Sessions are stored hashed: a copy of the database cannot be used to log in."""
    return hashlib.sha256(token.encode()).hexdigest()


def _check_password(password: str) -> None:
    if len(password) < MIN_PASSWORD:
        raise AccountError(f"A senha precisa ter pelo menos {MIN_PASSWORD} caracteres.")


class Accounts:
    def __init__(self, path: Path) -> None:
        self.path = path
        path.touch(mode=0o600)
        self._nobody = _hash_password(secrets.token_hex(8))
        with self._db() as db:
            db.execute("PRAGMA journal_mode = WAL")
            db.executescript(_SCHEMA)

    @contextmanager
    def _db(self) -> Iterator[sqlite3.Connection]:
        db = sqlite3.connect(self.path, timeout=10)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys = ON")
        try:
            with db:
                yield db
        finally:
            db.close()

    # People

    def register(self, email: str, password: str, name: str) -> int:
        email = email.strip().lower()
        if not _EMAIL_RE.match(email):
            raise AccountError("Confira o e-mail.")
        _check_password(password)
        try:
            with self._db() as db:
                row = db.execute(
                    "INSERT INTO users (email, name, password, created) VALUES (?, ?, ?, ?)",
                    (email, name.strip(), _hash_password(password), time.time()),
                )
                return int(row.lastrowid or 0)
        except sqlite3.IntegrityError as exc:
            raise AccountError("Já existe uma conta com esse e-mail. Tente entrar.") from exc

    def check_login(self, email: str, password: str) -> int | None:
        with self._db() as db:
            row = db.execute(
                "SELECT id, password FROM users WHERE email = ?", (email.strip().lower(),)
            ).fetchone()
        # Unknown addresses take as long as known ones: timing must not reveal who has an account.
        matches = _password_matches(password, row["password"] if row else self._nobody)
        return row["id"] if row and matches else None

    def set_password(self, email: str, password: str) -> None:
        """Change the password and end every open session."""
        _check_password(password)
        with self._db() as db:
            user = db.execute(
                "SELECT id FROM users WHERE email = ?", (email.strip().lower(),)
            ).fetchone()
            if not user:
                raise AccountError("Não há conta com esse e-mail.")
            db.execute(
                "UPDATE users SET password = ? WHERE id = ?", (_hash_password(password), user["id"])
            )
            db.execute("DELETE FROM sessions WHERE user_id = ?", (user["id"],))

    def set_profile(self, user_id: int, profile: dict[str, Any]) -> None:
        with self._db() as db:
            db.execute("UPDATE users SET profile = ? WHERE id = ?", (json.dumps(profile), user_id))

    def delete_user(self, user_id: int) -> list[str]:
        """Erase the person and everything of theirs; returns the songs whose files must go."""
        songs = [song["job_id"] for song in self.songs(user_id)]
        with self._db() as db:
            db.execute("DELETE FROM users WHERE id = ?", (user_id,))
        return songs

    # Sessions

    def open_session(self, user_id: int) -> str:
        token = secrets.token_urlsafe(32)
        now = time.time()
        with self._db() as db:
            db.execute("DELETE FROM sessions WHERE expires < ?", (now,))
            db.execute(
                "INSERT INTO sessions (token, expires, user_id) VALUES (?, ?, ?)",
                (_token_key(token), now + SESSION_SEC, user_id),
            )
        return token

    def session_user(self, token: str) -> dict[str, Any] | None:
        with self._db() as db:
            row = db.execute(
                "SELECT users.id, email, name, profile FROM sessions JOIN users"
                " ON users.id = user_id WHERE token = ? AND expires > ?",
                (_token_key(token), time.time()),
            ).fetchone()
        return dict(row) | {"profile": json.loads(row["profile"])} if row else None

    def close_session(self, token: str) -> None:
        with self._db() as db:
            db.execute("DELETE FROM sessions WHERE token = ?", (_token_key(token),))

    # Songs

    def songs(self, user_id: int) -> list[dict[str, Any]]:
        with self._db() as db:
            rows = db.execute(
                "SELECT job_id, title, created, trail FROM songs WHERE user_id = ?"
                " ORDER BY created DESC",
                (user_id,),
            ).fetchall()
        return [dict(row) | {"trail": bool(row["trail"])} for row in rows]

    def owner(self, job_id: str) -> int | None:
        with self._db() as db:
            row = db.execute("SELECT user_id FROM songs WHERE job_id = ?", (job_id,)).fetchone()
        return row["user_id"] if row else None

    def owned_jobs(self) -> set[str]:
        with self._db() as db:
            return {row["job_id"] for row in db.execute("SELECT job_id FROM songs")}

    def add_song(self, user_id: int, job_id: str, title: str) -> bool:
        """Keep a sheet in the library. False when it belongs to someone else."""
        with self._db() as db:
            db.execute(
                "INSERT OR IGNORE INTO songs (job_id, title, created, user_id) VALUES (?, ?, ?, ?)",
                (job_id, title, time.time(), user_id),
            )
        return self.owner(job_id) == user_id

    def replace_song(self, user_id: int, old: str, new: str) -> None:
        """The song was transcribed again: its trail and practice log follow the new sheet."""
        with self._db() as db:
            row = db.execute(
                "SELECT trail FROM songs WHERE job_id = ? AND user_id = ?", (old, user_id)
            ).fetchone()
            if not row:
                return
            db.execute("UPDATE songs SET trail = ? WHERE job_id = ?", (row["trail"], new))
            db.execute(
                "UPDATE practice SET trail = ? WHERE trail = ? AND user_id = ?",
                (f"song-{new}", f"song-{old}", user_id),
            )
            db.execute("DELETE FROM songs WHERE job_id = ?", (old,))

    def set_song_trail(self, job_id: str, on: bool) -> None:
        with self._db() as db:
            db.execute("UPDATE songs SET trail = ? WHERE job_id = ?", (on, job_id))

    def delete_song(self, user_id: int, job_id: str) -> None:
        with self._db() as db:
            db.execute("DELETE FROM songs WHERE job_id = ? AND user_id = ?", (job_id, user_id))
            db.execute(
                "DELETE FROM practice WHERE trail = ? AND user_id = ?", (f"song-{job_id}", user_id)
            )

    # Practice

    def log_practice(self, user_id: int, trail: str, step: str, bpm: int, result: str) -> None:
        with self._db() as db:
            db.execute(
                "INSERT INTO practice (trail, step, bpm, result, at, user_id)"
                " VALUES (?, ?, ?, ?, ?, ?)",
                (trail, step, bpm, result, time.time(), user_id),
            )

    def practice(self, user_id: int) -> list[dict[str, Any]]:
        with self._db() as db:
            rows = db.execute(
                "SELECT trail, step, bpm, result, at FROM practice WHERE user_id = ? ORDER BY id",
                (user_id,),
            ).fetchall()
        return [dict(row) for row in rows]
