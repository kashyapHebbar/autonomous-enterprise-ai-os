"""Single-host, invitation-only accounts for the local application."""

from __future__ import annotations

import hashlib
import hmac
import os
import secrets
import sqlite3
import time
from contextlib import closing
from pathlib import Path
from threading import BoundedSemaphore

from aeai_os.security.auth import AuthenticatedUser, UserRole

COOKIE = "aeai_session"
MAX_AGE = 8 * 3600
_password_slots = BoundedSemaphore(2)


def digest(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def password_hash(password: str, salt: bytes) -> bytes:
    with _password_slots:
        return hashlib.scrypt(password.encode(), salt=salt, n=2**17, r=8, p=1, maxmem=192 * 1024**2)


class AccountError(ValueError):
    pass


class Accounts:
    def __init__(self, root: Path, organization: str, workspace: str):
        self.org = organization
        self.workspace = workspace
        root.mkdir(parents=True, exist_ok=True, mode=0o700)
        if root.is_symlink():
            raise ValueError("Account storage cannot be a symlink.")
        self.db = root / "accounts.sqlite"
        self.db.touch(mode=0o600, exist_ok=True)
        with closing(self.connect()) as db, db:
            db.executescript("""
            CREATE TABLE IF NOT EXISTS accounts(
                username TEXT PRIMARY KEY, salt BLOB, verifier BLOB, org TEXT, workspace TEXT,
                owner INTEGER);
            CREATE TABLE IF NOT EXISTS sessions(
                token TEXT PRIMARY KEY, username TEXT, expires REAL);
            CREATE TABLE IF NOT EXISTS invites(
                token TEXT PRIMARY KEY, owner INTEGER, expires REAL);
            CREATE TABLE IF NOT EXISTS attempts(ip TEXT, at REAL);
            """)
            db.execute("BEGIN IMMEDIATE")
            if not db.execute("SELECT 1 FROM accounts WHERE owner=1").fetchone():
                path = root / "owner-invite.txt"
                if not path.exists():
                    code = secrets.token_urlsafe(32)
                    with os.fdopen(
                        os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w"
                    ) as f:
                        f.write(code + "\n")
                if path.is_symlink() or len(path.read_text().strip()) < 32:
                    raise ValueError("Invalid owner invitation file.")
                db.execute("DELETE FROM invites WHERE owner=1")
                db.execute(
                    "INSERT INTO invites VALUES(?,1,NULL)", (digest(path.read_text().strip()),)
                )

    def connect(self):
        db = sqlite3.connect(self.db, timeout=10)
        db.row_factory = sqlite3.Row
        return db

    def invite(self) -> str:
        code = secrets.token_urlsafe(32)
        with closing(self.connect()) as db, db:
            db.execute("DELETE FROM invites WHERE expires<=?", (time.time(),))
            db.execute("INSERT INTO invites VALUES(?,0,?)", (digest(code), time.time() + 86400))
        return code

    def limit(self, ip: str) -> None:
        now = time.time()
        with closing(self.connect()) as db, db:
            db.execute("DELETE FROM attempts WHERE at<?", (now - 60,))
            if db.execute("SELECT count(*) FROM attempts WHERE ip=?", (ip,)).fetchone()[0] >= 12:
                raise AccountError("Try again in a minute.")
            db.execute("INSERT INTO attempts VALUES(?,?)", (ip, now))

    def register(self, username: str, password: str, code: str) -> None:
        salt = secrets.token_bytes(16)
        with closing(self.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            invitation = db.execute(
                "SELECT owner FROM invites WHERE token=? AND (expires IS NULL OR expires>?)",
                (digest(code), time.time()),
            ).fetchone()
            if not invitation:
                raise AccountError("Invitation invalid, expired or already used.")
            owner = invitation["owner"]
            org = self.org if owner else "private-" + secrets.token_hex(12)
            workspace = self.workspace if owner else "default"
            try:
                db.execute(
                    "INSERT INTO accounts VALUES(?,?,?,?,?,?)",
                    (username, salt, password_hash(password, salt), org, workspace, owner),
                )
            except sqlite3.IntegrityError:
                raise AccountError("Choose another username.") from None
            db.execute("DELETE FROM invites WHERE token=?", (digest(code),))

    def login(self, username: str, password: str, previous: str) -> str:
        with closing(self.connect()) as db, db:
            row = db.execute("SELECT * FROM accounts WHERE username=?", (username,)).fetchone()
            test = password_hash(password, row["salt"] if row else bytes(16))
            if not row or not hmac.compare_digest(row["verifier"], test):
                raise AccountError("Incorrect username or password.")
            token = secrets.token_urlsafe(32)
            db.execute(
                "DELETE FROM sessions WHERE expires<=? OR token=?", (time.time(), digest(previous))
            )
            db.execute(
                "INSERT INTO sessions VALUES(?,?,?)",
                (digest(token), username, time.time() + MAX_AGE),
            )
        return token

    def lookup(self, token: str) -> AuthenticatedUser | None:
        if not token:
            return None
        with closing(self.connect()) as db:
            row = db.execute(
                """SELECT a.* FROM accounts a JOIN sessions s ON a.username=s.username
                WHERE s.token=? AND s.expires>?""",
                (digest(token), time.time()),
            ).fetchone()
        if not row:
            return None
        return AuthenticatedUser(
            id=row["username"],
            name=row["username"],
            roles=(UserRole.ADMIN,) if row["owner"] else (UserRole.OPERATOR, UserRole.APPROVER),
            organization_id=row["org"],
            workspace_ids=(row["workspace"],),
            workspace_id=row["workspace"],
        )

    def logout(self, token: str) -> None:
        with closing(self.connect()) as db, db:
            db.execute("DELETE FROM sessions WHERE token=?", (digest(token),))
