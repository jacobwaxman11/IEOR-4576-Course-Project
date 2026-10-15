"""WRDS access for CRSP and related libraries.

Credentials live only in ``~/.pgpass`` (mode 600), written once by
``scripts/wrds_setup.py``. Nothing here accepts or prints a password, and the
username is read from ``WRDS_USERNAME`` or from the WRDS line in ``~/.pgpass``.
Each new connection may trigger a Duo push to the account holder's phone, so
open one connection per task and reuse it.
"""

from __future__ import annotations

import os
import re
import stat
from pathlib import Path

import pandas as pd

from project.paths import ROOT, WRDS_API_DIR

WRDS_HOST = "wrds-pgdata.wharton.upenn.edu"
WRDS_PORT = 9737
WRDS_DB = "wrds"
SETUP_HINT = "Run `.venv/bin/python scripts/wrds_setup.py` in your own terminal first."


def pgpass_path() -> Path:
    return Path(os.environ.get("PGPASSFILE", Path.home() / ".pgpass"))


def _split_pgpass(line: str) -> list[str]:
    """Split a .pgpass line on unescaped colons and unescape each field."""
    fields, cur, escaped = [], [], False
    for ch in line.rstrip("\n"):
        if escaped:
            cur.append(ch)
            escaped = False
        elif ch == "\\":
            escaped = True
        elif ch == ":":
            fields.append("".join(cur))
            cur = []
        else:
            cur.append(ch)
    fields.append("".join(cur))
    return fields


def wrds_username() -> str:
    """Username from WRDS_USERNAME, else from the WRDS entry in ~/.pgpass."""
    if os.environ.get("WRDS_USERNAME"):
        return os.environ["WRDS_USERNAME"]
    path = pgpass_path()
    if path.exists():
        for line in path.read_text().splitlines():
            fields = _split_pgpass(line)
            if len(fields) == 5 and fields[0] == WRDS_HOST and fields[2] in (WRDS_DB, "*"):
                return fields[3]
    raise RuntimeError(f"No WRDS entry found in {path}. {SETUP_HINT}")


def wrds_connection(statement_timeout: str | None = None, verbose: bool = False):
    """Open a WRDS connection that authenticates from ~/.pgpass only.

    ``wrds.Connection()`` falls back to interactive username/password prompts
    when .pgpass authentication fails, which would hang a non-interactive
    worker. This connects without that fallback and raises instead.
    ``statement_timeout`` (e.g. ``"15min"``) caps each server-side query; it is
    set here because ``raw_sql`` only accepts statements that return rows.
    """
    import sqlalchemy as sa
    import wrds

    path = pgpass_path()
    if not path.exists():
        raise RuntimeError(f"{path} not found. {SETUP_HINT}")
    if path.stat().st_mode & (stat.S_IRWXG | stat.S_IRWXO):
        raise RuntimeError(f"{path} must be private: run `chmod 600 {path}`.")
    db = wrds.Connection(wrds_username=wrds_username(), autoconnect=False, verbose=verbose)
    try:
        db._Connection__make_sa_engine_conn(raise_err=True)
    except sa.exc.SQLAlchemyError as err:
        # psycopg2 messages name the user and host but never the password.
        raise RuntimeError(f"WRDS login failed (Duo declined or timed out?): {err}") from None
    if statement_timeout is not None:
        if not re.fullmatch(r"\d+\s*(ms|s|min|h)?", statement_timeout):
            raise ValueError(f"Bad statement_timeout {statement_timeout!r}; use e.g. '15min'.")
        db.connection.execute(sa.text(f"set statement_timeout = '{statement_timeout}'"))
    db.load_library_list()
    return db


def query_to_parquet(db, sql: str, name: str, **kwargs) -> pd.DataFrame:
    """Run ``sql`` and save the result to the git-ignored data/raw/wrds_api/."""
    df = db.raw_sql(sql, **kwargs)
    WRDS_API_DIR.mkdir(parents=True, exist_ok=True)
    out = WRDS_API_DIR / f"{name}.parquet"
    df.to_parquet(out, index=False)
    print(f"saved {len(df):,} rows to {out.relative_to(ROOT)}")
    return df
