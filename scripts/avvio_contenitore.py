"""Avvio dell'applicazione nel contenitore Docker.

Se il database non esiste ancora (primo avvio, volume vuoto) lo genera con il seed alla data di oggi,
poi lascia il posto all'interfaccia web, in ascolto su tutte le interfacce del contenitore.
Il database vive nel volume montato in /data: i dati sopravvivono al riavvio e alla ricreazione del contenitore.
"""
import os
import subprocess
import sys
from pathlib import Path

RADICE = Path(__file__).resolve().parent.parent
DB_PREDEFINITO = "/data/magazzino.db"


def prepara_database(percorso: Path) -> bool:
    """Genera il database se manca. Restituisce True se l'ha creato, False se esisteva già."""
    if percorso.is_file():
        print(f"Database esistente: {percorso}", flush=True)
        return False
    percorso.parent.mkdir(parents=True, exist_ok=True)
    print(f"Database assente: lo genero in {percorso}", flush=True)
    subprocess.run([sys.executable, "-m", "backend.seed"], cwd=RADICE, check=True,
                   env={**os.environ, "MAGAZZINO_DB": str(percorso)})
    return True


def main() -> None:
    percorso = Path(os.environ.get("MAGAZZINO_DB", DB_PREDEFINITO))
    os.environ["MAGAZZINO_DB"] = str(percorso)
    prepara_database(percorso)
    porta = os.environ.get("PORTA_GUI", "8000")
    # exec: il processo dell'interfaccia diventa quello principale e riceve direttamente i segnali di Docker
    os.chdir(RADICE)
    os.execv(sys.executable, [sys.executable, "-m", "gui", "--host", "0.0.0.0", "--port", porta,
                              "--db", str(percorso), "--log-dir", os.environ.get("LOG_DIR", "/app/logs")])


if __name__ == "__main__":
    main()
