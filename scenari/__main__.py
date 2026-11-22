"""Esegue gli scenari di collaudo su un fornitore di modelli reale e salva i risultati.

  python -m scenari --provider ollama                      tutti gli scenari con il modello locale
  python -m scenari --provider groq --solo S01,S06,S07     solo alcuni scenari (con Groq: 60 s di pausa tra uno e l'altro)
  python -m scenari --provider ollama --modello qwen3.5:4b --out risultati/prova1

Per ogni scenario si ottengono: registro JSON Lines (`Sxx.jsonl`), trascrizione leggibile (`Sxx.md`) e,
alla fine, `riepilogo.md` / `riepilogo.json`. Ogni scenario parte da un database nuovo con la stessa data di
riferimento; le conferme alle scritture sono automatiche e previste dallo scenario.
"""
import argparse
import asyncio
import re
import sys
from datetime import datetime
from pathlib import Path

from harness.__main__ import carica_env
from harness.agente import LimitiAgente
from harness.fornitori import NOMI, crea_provider
from harness.provider import ErroreProvider
from scenari.definizioni import SCENARI
from scenari.esecuzione import RisultatoScenario, esegui_tutti


def leggi_argomenti(argv: list[str] | None = None) -> argparse.Namespace:
    p = argparse.ArgumentParser(prog="python -m scenari", description=__doc__.split("\n\n")[0])
    p.add_argument("--provider", choices=NOMI, default="ollama")
    p.add_argument("--modello", help="nome del modello (default del fornitore se omesso)")
    p.add_argument("--solo", help="elenco di scenari separati da virgola (es. S01,S06); default: tutti")
    p.add_argument("--out", help="cartella dei risultati (default: risultati/<data>_<provider>_<modello>)")
    p.add_argument("--pausa", type=float, help="secondi di attesa tra uno scenario e il successivo "
                   "(default: 60 con Groq per i limiti di token al minuto, 0 con Ollama)")
    p.add_argument("--num-ctx", type=int, default=8192, help="finestra di contesto di Ollama (default: 8192)")
    p.add_argument("--pensiero", choices=("si", "no"), help="Ollama: attiva o disattiva la modalità di ragionamento")
    return p.parse_args(argv)


def stampa_scenario(r: RisultatoScenario, secondi: float) -> None:
    fallite = [v.descrizione for v in r.verifiche if not v.ok]
    print(f"{r.scenario.id} {'PASS' if r.superato else 'FAIL'}  {r.stato:<14} {r.iterazioni} iter · {r.chiamate_tool} tool · "
          f"token {r.token_input}+{r.token_output} · {secondi:.0f} s  {r.scenario.titolo}")
    for d in fallite:
        print(f"      ✗ {d}")


async def principale(args: argparse.Namespace) -> int:
    scelti = SCENARI
    if args.solo:
        voluti = [x.strip().upper() for x in args.solo.split(",") if x.strip()]
        noti = {s.id: s for s in SCENARI}
        sconosciuti = [v for v in voluti if v not in noti]
        if sconosciuti:
            print(f"Scenari sconosciuti: {', '.join(sconosciuti)}. Disponibili: {', '.join(noti)}", file=sys.stderr)
            return 2
        scelti = [noti[v] for v in voluti]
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
    sigla = re.sub(r"[^A-Za-z0-9.]+", "-", provider.modello).strip("-")
    cartella = Path(args.out) if args.out else Path("risultati") / f"{datetime.now():%Y%m%d-%H%M}_{provider.nome}_{sigla}"
    print(f"Scenari: {len(scelti)} · {provider.nome}/{provider.modello} · risultati in {cartella}\n")
    pausa = args.pausa if args.pausa is not None else (60.0 if args.provider == "groq" else 0.0)
    risultati = await esegui_tutti(scelti, provider, cartella, LimitiAgente(), stampa_scenario, pausa)
    superati = sum(r.superato for r in risultati)
    print(f"\n{superati}/{len(risultati)} scenari superati · riepilogo: {cartella / 'riepilogo.md'}")
    return 0 if superati == len(risultati) else 1


def main() -> None:
    carica_env()
    try:
        sys.exit(asyncio.run(principale(leggi_argomenti())))
    except KeyboardInterrupt:
        sys.exit(130)


if __name__ == "__main__":
    main()
