"""Private local drafts shared by the reviewer and the write-only MCP interface."""

import os
import re
import secrets
import sqlite3
import stat
import unicodedata
from collections.abc import Generator
from contextlib import closing, contextmanager
from pathlib import Path
from typing import NamedTuple

LIMIT = 2000
CAPACITY = 100


def checked(text: str) -> str:
    """Keep the preview and published string identical, including line breaks."""
    text = text.replace("\r\n", "\n").strip()
    if not text or len(text.encode("utf-16-le")) > 2 * LIMIT:
        raise ValueError("Use 1–2,000 characters. Some emoji count twice.")
    if any(c != "\n" and unicodedata.category(c) in {"Cc", "Cf", "Cs", "Zl", "Zp"} for c in text):
        raise ValueError("Remove hidden control characters, tabs or directional formatting.")
    if re.search(r"(?im)^(?:>+|on .+ wrote:|-+ *(?:forwarded|original) message)", text):
        raise ValueError("Remove quoted mail history before posting.")
    if re.search(r"(?i)discord(?:app)?\.com/api/(?:v\d+/)?webhooks/|[a-z0-9_-]{20,}\.[a-z0-9_-]{5,}\.[a-z0-9_-]{20,}", text):
        raise ValueError("This looks like a Discord credential. Remove it before posting.")
    return text


class Draft(NamedTuple):
    id: str
    created: str
    text: str
    attempted: bool

    @property
    def label(self) -> str:
        prefix = "Check Discord · " if self.attempted else ""
        preview = " ".join(self.text.split())
        return f"{prefix}{self.created} · {self.id[:8]} · {preview[:60]}{'…' if len(preview) > 60 else ''}"


def _check_private(path: Path, *, directory: bool) -> None:
    info = path.lstat()
    valid = stat.S_ISDIR(info.st_mode) if directory else stat.S_ISREG(info.st_mode) and info.st_nlink == 1
    if not valid or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
        raise ValueError("Use a private inbox with no links.")
    if os.name == "posix" and (info.st_uid != os.getuid() or info.st_mode & 0o077):
        raise ValueError("The inbox and its files must be accessible only to their owner.")


@contextmanager
def _database() -> Generator[sqlite3.Connection, None, None]:
    home = Path.home() / ".agentbridge"
    home.mkdir(mode=0o700, exist_ok=True)
    _check_private(home, directory=True)
    path = home / "proposals.sqlite3"
    # Pre-create privately even on systems with a permissive umask.
    try:
        fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    except FileExistsError:
        pass
    else:
        os.close(fd)
    _check_private(path, directory=False)
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("PRAGMA secure_delete = ON")
        db.execute("""CREATE TABLE IF NOT EXISTS drafts (
            id TEXT PRIMARY KEY, created TEXT DEFAULT (datetime('now', 'localtime')),
            text TEXT NOT NULL, attempted INTEGER NOT NULL DEFAULT 0
        )""")
        yield db


def propose(text: str) -> str:
    body = checked(text)
    key = secrets.token_hex(12)
    with _database() as db:
        db.execute("BEGIN IMMEDIATE")
        if db.execute("SELECT count(*) FROM drafts").fetchone()[0] >= CAPACITY:
            raise ValueError("Inbox full. Ask the reviewer to clear old drafts.")
        db.execute("INSERT INTO drafts (id, text) VALUES (?, ?)", (key, body))
    return key


def inbox() -> list[Draft]:
    with _database() as db:
        return [Draft(key, created, checked(body), bool(attempted))
                for key, created, body, attempted in db.execute(
                    "SELECT id, created, text, attempted FROM drafts ORDER BY rowid")]


def claim(draft: Draft, final: str) -> Draft:
    """Reserve once before any network write, including across concurrent reviewers."""
    final = checked(final)
    with _database() as db:
        result = db.execute("UPDATE drafts SET attempted = 1, text = ? WHERE id = ? AND text = ? AND attempted = 0",
                            (final, draft.id, draft.text))
        if not result.rowcount:
            raise ValueError("Draft removed or already attempted. Check Discord before trying again.")
    return draft._replace(text=final, attempted=True)


def remove(draft: Draft) -> None:
    with _database() as db:
        db.execute("DELETE FROM drafts WHERE id = ? AND text = ? AND attempted = ?",
                   (draft.id, draft.text, draft.attempted))
