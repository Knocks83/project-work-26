"""Accesso alla base dati SQLite del magazzino."""
from __future__ import annotations

import os
import sqlite3
from datetime import date
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
SCHEMA_PATH = Path(__file__).resolve().parent / "schema.sql"
DEFAULT_DB_PATH = BASE_DIR / "data" / "magazzino.db"


def db_path() -> Path:
    """Percorso del database, sovrascrivibile con la variabile MAGAZZINO_DB."""
    return Path(os.environ.get("MAGAZZINO_DB", DEFAULT_DB_PATH))


def connect(path: Path | None = None) -> sqlite3.Connection:
    """Apre una connessione con chiavi esterne attive e righe accessibili per nome."""
    conn = sqlite3.connect(path or db_path())
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def init_db(path: Path | None = None) -> sqlite3.Connection:
    """Ricrea da zero il database applicando lo schema."""
    path = path or db_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        path.unlink()
    conn = connect(path)
    conn.executescript(SCHEMA_PATH.read_text(encoding="utf-8"))
    return conn


def scrivi_data_riferimento(conn: sqlite3.Connection, giorno: date) -> None:
    """Registra nel database la data "corrente" della simulazione (PRAGMA user_version = AAAAMMGG).

    Il seed genera dati relativi a una data di riferimento (ordini in ritardo, arrivi previsti...):
    conservarla nel database permette ai tool del server MCP di ragionare sulla stessa data,
    qualunque sia il giorno in cui vengono eseguiti.
    """
    conn.execute(f"PRAGMA user_version = {giorno:%Y%m%d}")


def leggi_data_riferimento(conn: sqlite3.Connection) -> date | None:
    """Data di riferimento salvata dal seed, oppure None se assente."""
    valore = conn.execute("PRAGMA user_version").fetchone()[0]
    if not valore:
        return None
    return date(valore // 10000, valore // 100 % 100, valore % 100)
