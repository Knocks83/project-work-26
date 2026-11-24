"""Supporto ai test: database di prova generato una volta con data e seme fissi."""
import atexit
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

RADICE = Path(__file__).resolve().parent.parent
DATA_RIFERIMENTO = "2026-11-06"

# i test girano su una data fissa, uguale a quella del seed (anche nei server MCP avviati come processi figli)
os.environ["MAGAZZINO_OGGI"] = DATA_RIFERIMENTO

_modello_db: Path | None = None


def database_modello() -> Path:
    """Genera (una sola volta per esecuzione) un database di riferimento identico a ogni esecuzione."""
    global _modello_db
    if _modello_db is None:
        cartella = Path(tempfile.mkdtemp(prefix="magazzino_test_"))
        # a fine esecuzione la cartella del modello viene rimossa (ignore_errors: su Windows un file
        # ancora in uso non deve far fallire l'uscita)
        atexit.register(shutil.rmtree, cartella, ignore_errors=True)
        _modello_db = cartella / "modello.db"
        env = dict(os.environ, MAGAZZINO_DB=str(_modello_db))
        env.pop("MAGAZZINO_OGGI", None)
        subprocess.run([sys.executable, "-m", "backend.seed", "--oggi", DATA_RIFERIMENTO],
                       cwd=RADICE, env=env, check=True, capture_output=True)
    return _modello_db


def copia_database(destinazione_dir: Path) -> Path:
    """Copia privata del database modello: ogni test che scrive lavora sulla propria."""
    destinazione = destinazione_dir / "magazzino.db"
    shutil.copy(database_modello(), destinazione)
    return destinazione
