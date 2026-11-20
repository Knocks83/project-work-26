"""Comando da terminale: chiacchiera con l'agente del magazzino.

  python -m harness --provider ollama                 conversazione interattiva (modello locale)
  python -m harness --provider groq "Ho cavo 3x2,5?"  una sola richiesta, poi esce

Variabili d'ambiente (anche in un file `.env` nella cartella corrente, mai nel repository):
  GROQ_API_KEY  chiave per Groq      GROQ_MODEL  modello Groq   OLLAMA_HOST  indirizzo di Ollama
  MAGAZZINO_DB  database da usare    MAGAZZINO_OGGI  data di riferimento (AAAA-MM-GG)
"""
import argparse
import asyncio
import os
import sys
from pathlib import Path

from harness.agente import Agente, EsitoTurno, LimitiAgente
from harness.cliente_mcp import ClienteMCP
from harness.conferma import ConfermaAutomatica, ConfermaDaTerminale
from harness.fornitori import NOMI, crea_provider
from harness.provider import ErroreProvider
from harness.registro import Registro


def carica_env(percorso: Path = Path(".env")) -> None:
    """Legge righe CHIAVE=VALORE da .env senza sovrascrivere le variabili già impostate."""
    if not percorso.is_file():
        return
    for riga in percorso.read_text(encoding="utf-8").splitlines():
        riga = riga.strip()
        if riga and not riga.startswith("#") and "=" in riga:
            chiave, valore = riga.split("=", 1)
            os.environ.setdefault(chiave.strip(), valore.strip().strip('"').strip("'"))


def leggi_argomenti(argv: list[str] | None = None) -> argparse.Namespace:
    p = argparse.ArgumentParser(prog="python -m harness", description=__doc__.split("\n\n")[0])
    p.add_argument("richiesta", nargs="?", help="se indicata, esegue solo questa richiesta ed esce")
    p.add_argument("--provider", choices=NOMI, default="ollama", help="fornitore del modello (default: ollama)")
    p.add_argument("--modello", help="nome del modello (default: qwen3.5:4b per Ollama, openai/gpt-oss-120b per Groq)")
    p.add_argument("--conferma", choices=("chiedi", "si", "no"), default="chiedi",
                   help="conferma delle scritture: chiedi all'operatore (default) o risposta automatica")
    p.add_argument("--db", help="percorso del database (default: data/magazzino.db)")
    p.add_argument("--log-dir", default="logs", help="cartella dei registri JSON Lines (default: logs)")
    p.add_argument("--max-iterazioni", type=int, default=LimitiAgente.max_iterazioni)
    p.add_argument("--max-token", type=int, default=LimitiAgente.max_token)
    p.add_argument("--num-ctx", type=int, default=8192, help="finestra di contesto di Ollama (default: 8192)")
    p.add_argument("--pensiero", choices=("si", "no"), help="Ollama: attiva o disattiva la modalità di ragionamento")
    return p.parse_args(argv)


def descrivi(esito: EsitoTurno) -> str:
    return (f"[{esito.stato.value} · {esito.iterazioni} iter. · {esito.chiamate_tool} tool · "
            f"token {esito.token_input}+{esito.token_output} · {esito.durata:.1f} s]")


def avvisa_attesa(evento: dict) -> None:
    """Dice all'operatore perché l'agente sta aspettando (limiti del fornitore, errori di rete)."""
    if evento["tipo"] == "errore_provider" and evento.get("attesa_s") is not None:
        print(f"  ... {evento['errore'][:90].strip()} - nuovo tentativo tra {evento['attesa_s']:.0f} s", file=sys.stderr)


async def principale(args: argparse.Namespace) -> int:
    opzioni = {}
    if args.provider == "ollama":
        opzioni["num_ctx"] = args.num_ctx
        if args.pensiero:
            opzioni["pensiero"] = args.pensiero == "si"
    try:
        provider = crea_provider(args.provider, args.modello, **opzioni)
    except ErroreProvider as e:
        print(f"Errore: {e}", file=sys.stderr)
        return 2

    conferma = ConfermaDaTerminale() if args.conferma == "chiedi" else ConfermaAutomatica(predefinita=args.conferma == "si")
    registro = Registro.in_cartella(Path(args.log_dir))
    registro.osservatore = avvisa_attesa
    limiti = LimitiAgente(max_iterazioni=args.max_iterazioni, max_token=args.max_token)
    agente = Agente(provider, ClienteMCP.server_magazzino(db=args.db), conferma, limiti, registro)

    async with agente:
        if not agente._tool:
            print("Errore: il server MCP del magazzino non si avvia. Hai generato il database "
                  "(`python -m backend.seed`)?", file=sys.stderr)
            return 3
        print(f"Agente del magazzino · {provider.nome}/{provider.modello} · registro: {registro.percorso}")
        if args.richiesta:
            esito = await agente.esegui(args.richiesta)
            print(f"\n{esito.testo}\n{descrivi(esito)}")
            return 0 if esito.completato else 1
        print("Scrivi una richiesta (invio a vuoto o 'esci' per terminare).")
        while True:
            try:
                richiesta = (await asyncio.to_thread(input, "\n> ")).strip()
            except (EOFError, KeyboardInterrupt):
                break
            if not richiesta or richiesta.lower() in ("esci", "exit", "quit"):
                break
            esito = await agente.esegui(richiesta)
            print(f"\n{esito.testo}\n{descrivi(esito)}")
    return 0


def main() -> None:
    carica_env()
    try:
        sys.exit(asyncio.run(principale(leggi_argomenti())))
    except KeyboardInterrupt:
        sys.exit(130)


if __name__ == "__main__":
    main()
