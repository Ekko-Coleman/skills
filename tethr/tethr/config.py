"""Tethr configuration: paths, constants, and environment-derived settings."""

import os
from pathlib import Path


def get_db_path() -> str:
    """Get the SQLite database path.

    Returns the path from TETHR_DB_PATH environment variable if set,
    otherwise uses ~/.tethr/tethr.db as the default.
    """
    env_path = os.getenv("TETHR_DB_PATH")
    if env_path:
        return env_path
    return str(Path.home() / ".tethr" / "tethr.db")


def get_ideas_path() -> str:
    """Get the ideas archive directory (brainstorm captures).

    Returns the path from TETHR_IDEAS_PATH environment variable if set,
    otherwise uses ~/.tethr/ideas as the default.
    """
    env_path = os.getenv("TETHR_IDEAS_PATH")
    if env_path:
        return env_path
    return str(Path.home() / ".tethr" / "ideas")


# Queue and audit table names
QUEUE_TABLE = "queue"
AUDIT_TABLE = "audit"

# Default database path
DB_PATH = get_db_path()
