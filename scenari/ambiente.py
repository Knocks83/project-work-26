"""Ambiente degli scenari: database di riferimento con data e seme fissi, copiato a ogni scenario."""
import atexit
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

RADICE = Path(__file__).resolve().parent.parent
DATA_RIFERIMENTO = "2026-11-06"

_modello: Path | None = None


def database_riferimento() -> Path:
    """Genera (una volta per esecuzione) il database di riferimento, identico a ogni esecuzione."""
    global _modello
    if _modello is None:
        cartella = Path(tempfile.mkdtemp(prefix="magazzino_scenari_"))
        atexit.register(shutil.rmtree, cartella, ignore_errors=True)
        _modello = cartella / "riferimento.db"
        env = dict(os.environ, MAGAZZINO_DB=str(_modello))
        env.pop("MAGAZZINO_OGGI", None)
        subprocess.run([sys.executable, "-m", "backend.seed", "--oggi", DATA_RIFERIMENTO],
                       cwd=RADICE, env=env, check=True, capture_output=True)
    return _modello


def copia_per_scenario(cartella: Path) -> Path:
    """Copia privata del database per uno scenario: ogni scenario parte dallo stesso stato."""
    destinazione = cartella / "magazzino.db"
    shutil.copy(database_riferimento(), destinazione)
    return destinazione
