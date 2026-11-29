"""Database error classification shared by transactional writes."""

import sqlite3


def sqlite_lock_conflict(exc):
    cause = exc.__cause__
    if not isinstance(cause, sqlite3.OperationalError):
        return False
    code = getattr(cause, "sqlite_errorcode", None)
    if code is not None:
        # Stable SQLite C base codes: BUSY=5, LOCKED=6 (including extensions).
        return code & 0xFF in {5, 6}
    # Python 3.10 exposes neither sqlite_errorcode nor SQLite error constants.
    # Exact engine messages, scoped to a real sqlite3 cause, preserve its support.
    return str(cause).split(":", 1)[0] in {
        "database is locked",
        "database table is locked",
        "database schema is locked",
    }
