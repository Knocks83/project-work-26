"""Interfaccia web dell'agente del magazzino.

  python -m gui                       http://127.0.0.1:8000
  python -m gui --host 0.0.0.0        raggiungibile da altre macchine/container (es. in Docker)

Stesse variabili d'ambiente (e file `.env`) del comando da terminale: GROQ_API_KEY, GROQ_MODEL,
OLLAMA_HOST, MAGAZZINO_DB, MAGAZZINO_OGGI. L'interfaccia non ha autenticazione: tenerla su localhost.
"""
import argparse
import os
from pathlib import Path

import uvicorn

from gui.app import Configurazione, crea_app
from harness.__main__ import carica_env


def main() -> None:
    carica_env()
    p = argparse.ArgumentParser(prog="python -m gui", description=__doc__.split("\n\n")[0])
    p.add_argument("--host", default="127.0.0.1", help="indirizzo su cui ascoltare (default: 127.0.0.1)")
    p.add_argument("--port", type=int, default=8000)
    p.add_argument("--db", help="percorso del database (default: data/magazzino.db)")
    p.add_argument("--log-dir", default="logs", help="cartella dei registri JSON Lines (default: logs)")
    args = p.parse_args()
    config = Configurazione(db=Path(args.db) if args.db else None, oggi=os.environ.get("MAGAZZINO_OGGI"),
                            log_dir=Path(args.log_dir))
    print(f"Interfaccia del magazzino: http://{'localhost' if args.host in ('0.0.0.0', '::') else args.host}:{args.port}"
          "  (Ctrl+C per chiudere)")
    server = uvicorn.Server(uvicorn.Config(crea_app(config), host=args.host, port=args.port, log_level="warning",
                                           timeout_graceful_shutdown=3))
    config.in_chiusura = lambda: server.should_exit     # i flussi di eventi aperti nel browser si chiudono da soli
    try:
        server.run()
    except KeyboardInterrupt:      # uvicorn rilancia il segnale dopo aver chiuso tutto: è l'uscita normale
        pass


if __name__ == "__main__":
    main()
