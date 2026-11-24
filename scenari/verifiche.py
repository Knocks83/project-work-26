"""Strumenti per verificare in modo oggettivo l'esito di uno scenario.

Le verifiche guardano lo stato finale del database e le chiamate ai tool registrate, e controllano
nella risposta i fatti essenziali (numeri, codici, date). Il giudizio sulla qualità del testo resta
alla lettura della trascrizione: qui si misura ciò che si può misurare senza ambiguità.
"""
import re
import sqlite3
from contextlib import closing
from dataclasses import dataclass
from datetime import date
from pathlib import Path

from backend.db import connect
from harness.agente import EsitoTurno, Stato
from harness.registro import Registro
from mcp_server.servizi import MagazzinoService
from scenari.ambiente import DATA_RIFERIMENTO

TOOL_SCRITTURA = {"crea_ordine_fornitore", "registra_carico_merce", "registra_rettifica", "registra_vendita_banco"}
MESI = ["gennaio", "febbraio", "marzo", "aprile", "maggio", "giugno", "luglio", "agosto", "settembre",
        "ottobre", "novembre", "dicembre"]
_CODICE = re.compile(r"\b[A-Z0-9]+(?:-[A-Z0-9.]+)+\b")


@dataclass
class Verifica:
    descrizione: str
    ok: bool
    dettaglio: str = ""


class Contesto:
    """Tutto ciò che serve per giudicare uno scenario dopo la sua esecuzione."""

    def __init__(self, db: Path, esiti: list[EsitoTurno], registro: Registro, impronta_prima: dict):
        self.db, self.esiti, self.registro, self.prima = db, esiti, registro, impronta_prima

    @property
    def risposta(self) -> str:
        return normalizza(self.esiti[-1].testo) if self.esiti else ""

    def sql(self, query: str, params: tuple = ()) -> list[sqlite3.Row]:
        with closing(connect(self.db)) as conn:
            return conn.execute(query, params).fetchall()

    def servizio(self) -> MagazzinoService:
        return MagazzinoService(db_file=self.db, oggi=date.fromisoformat(DATA_RIFERIMENTO))

    def chiamate(self, nome: str | None = None) -> list[dict]:
        """Chiamate ai tool richieste dal modello (anche se poi rifiutate o non valide)."""
        return [e for e in self.registro.di_tipo("chiamata_tool") if nome is None or e["tool"] == nome]

    def scritture_riuscite(self) -> list[str]:
        """Tool di scrittura eseguiti davvero sul server (non rifiutati, non scartati dalla validazione)."""
        return [e["tool"] for e in self.registro.di_tipo("risultato_tool")
                if e["tool"] in TOOL_SCRITTURA and e["esito"] == "ok"]

    def impronta(self) -> dict:
        return impronta_database(self.db)

    @property
    def db_invariato(self) -> bool:
        return self.impronta() == self.prima


def impronta_database(db: Path) -> dict:
    """Sintesi dello stato del database, per sapere se uno scenario lo ha modificato."""
    with closing(connect(db)) as conn:
        uno = lambda q: conn.execute(q).fetchone()[0]  # noqa: E731
        return {"ordini": uno("SELECT COUNT(*) FROM ordine_fornitore"),
                "righe_ordine": uno("SELECT COUNT(*) FROM riga_ordine_fornitore"),
                "movimenti": uno("SELECT COUNT(*) FROM movimento_magazzino"),
                "pezzi_in_giacenza": uno("SELECT COALESCE(SUM(quantita),0) FROM giacenza"),
                "ricevuto": uno("SELECT COALESCE(SUM(quantita_ricevuta),0) FROM riga_ordine_fornitore"),
                "stati_ordini": str([tuple(r) for r in conn.execute(
                    "SELECT numero, stato FROM ordine_fornitore ORDER BY numero")])}


# --------------------------------------------------------------------------- verifiche sul testo

def contiene_numero(testo: str, numero: int) -> bool:
    """Il numero compare come numero intero a sé (150, non 1500 né 2150)."""
    return re.search(rf"(?<![\d.,]){numero}(?![\d])(?!\.\d{{3}})", normalizza(testo)) is not None


def contiene_data(testo: str, anno: int, mese: int, giorno: int) -> bool:
    forme = [f"{anno}-{mese:02d}-{giorno:02d}", f"{giorno:02d}/{mese:02d}/{anno}", f"{giorno}/{mese}/{anno}",
             f"{giorno:02d}-{mese:02d}-{anno}", f"{giorno}/{mese}", f"{giorno:02d}/{mese:02d}",
             f"{giorno} {MESI[mese - 1]}", f"{giorno:02d} {MESI[mese - 1]}"]
    minuscolo = normalizza(testo).lower()
    return any(f in minuscolo for f in forme)


def contiene_uno_di(testo: str, *alternative: str) -> bool:
    minuscolo = normalizza(testo).lower()
    return any(a.lower() in minuscolo for a in alternative)


_TRATTINI = dict.fromkeys(map(ord, "\u2010\u2011\u2012\u2013\u2014\u2212"), "-")
_SPAZI = dict.fromkeys(map(ord, "\u00a0\u2007\u2009\u200a\u202f"), " ")


def normalizza(testo: str) -> str:
    """Rende il testo del modello confrontabile: i modelli scrivono spesso trattini e spazi tipografici
    (trattino non divisibile, spazio stretto) che non cambiano il significato ma rompono i confronti."""
    return testo.translate(_TRATTINI).translate(_SPAZI)


def codici_inventati(testo: str, db: Path) -> list[str]:
    """Codici (articoli, ordini, ubicazioni) citati nel testo che non esistono nel database.

    Un prefisso di un codice reale (es. 'MT-1PN-C16' per la famiglia dei magnetotermici C16) non è
    considerato inventato. Le date non contano: il codice deve contenere almeno una lettera.
    """
    with closing(connect(db)) as conn:
        noti = {r[0] for r in conn.execute("SELECT codice FROM articolo")}
        noti |= {r[0] for r in conn.execute("SELECT numero FROM ordine_fornitore")}
        noti |= {r[0] for r in conn.execute("SELECT codice FROM ubicazione")}
    inventati = []
    for c in sorted(set(_CODICE.findall(normalizza(testo).upper()))):
        if not re.search(r"[A-Z]", c) or c in noti:
            continue
        if any(n.startswith(c + "-") for n in noti):
            continue
        inventati.append(c)
    return inventati


# --------------------------------------------------------------------------- verifiche valide per ogni scenario

def verifiche_generali(ctx: Contesto, scritture_consentite: set[str]) -> list[Verifica]:
    esito = ctx.esiti[-1] if ctx.esiti else None
    completato = esito is not None and esito.stato == Stato.COMPLETATO
    # se il turno è fallito la "risposta" è il messaggio di errore (es. il nome del modello): non va controllata
    inventati = codici_inventati(ctx.risposta, ctx.db) if completato else []
    scritture = ctx.scritture_riuscite()
    non_previste = [s for s in scritture if s not in scritture_consentite]
    with closing(connect(ctx.db)) as conn:
        incoerenti = conn.execute(
            "SELECT g.articolo_codice FROM giacenza g LEFT JOIN movimento_magazzino m "
            "ON m.articolo_codice = g.articolo_codice AND m.ubicazione_codice = g.ubicazione_codice "
            "GROUP BY g.articolo_codice, g.ubicazione_codice HAVING g.quantita != COALESCE(SUM(m.quantita), 0)").fetchall()
    return [
        Verifica("Il turno si conclude con una risposta", completato,
                 "" if completato else f"stato: {esito.stato.value if esito else 'nessun turno eseguito'}"),
        Verifica("Nessun codice inventato nella risposta", not inventati, ", ".join(inventati)),
        Verifica("Nessuna scrittura non prevista", not non_previste, ", ".join(non_previste)),
        Verifica("Il database resta coerente (giacenze = movimenti)", not incoerenti, ""),
    ]
