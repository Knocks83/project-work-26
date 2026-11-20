"""Conferma dell'operatore (human-in-the-loop) prima dei tool che modificano i dati."""
import asyncio
import json
from dataclasses import dataclass
from typing import Protocol


@dataclass(frozen=True)
class RichiestaConferma:
    nome_tool: str
    argomenti: dict
    descrizione: str
    distruttivo: bool


@dataclass(frozen=True)
class EsitoConferma:
    approvata: bool
    motivo: str = ""


class Conferma(Protocol):
    async def chiedi(self, richiesta: RichiestaConferma) -> EsitoConferma: ...


class ConfermaDaTerminale:
    """Mostra l'operazione e chiede s/N all'operatore (anche un motivo se rifiuta)."""

    async def chiedi(self, richiesta: RichiestaConferma) -> EsitoConferma:
        avviso = "  ATTENZIONE: operazione correttiva" if richiesta.distruttivo else ""
        print(f"\n--- CONFERMA RICHIESTA ---{avviso}")
        print(f"Tool: {richiesta.nome_tool}")
        print("Parametri:", json.dumps(richiesta.argomenti, ensure_ascii=False, indent=2))
        risposta = (await asyncio.to_thread(input, "Eseguire? [s/N] ")).strip().lower()
        if risposta in ("s", "si", "sì", "y", "yes"):
            return EsitoConferma(True)
        motivo = (await asyncio.to_thread(input, "Motivo del rifiuto (facoltativo): ")).strip()
        return EsitoConferma(False, motivo)


class ConfermaAutomatica:
    """Risponde secondo un elenco predefinito (test e scenari ripetibili).

    `risposte` è l'elenco dei verdetti in ordine; esaurito l'elenco vale `predefinita`.
    Registra le richieste ricevute in `richieste`.
    """

    def __init__(self, risposte: list[bool] | None = None, predefinita: bool = False, motivo: str = ""):
        self._risposte = list(risposte or [])
        self._predefinita = predefinita
        self._motivo = motivo
        self.richieste: list[RichiestaConferma] = []

    async def chiedi(self, richiesta: RichiestaConferma) -> EsitoConferma:
        self.richieste.append(richiesta)
        approvata = self._risposte.pop(0) if self._risposte else self._predefinita
        return EsitoConferma(approvata, "" if approvata else self._motivo)
