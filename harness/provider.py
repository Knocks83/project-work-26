"""Tipi neutri e interfaccia del fornitore di modelli (LLM).

L'harness parla solo questo linguaggio: ogni fornitore (Ollama, Groq, Gemini, simulato...)
traduce da e verso il proprio formato in una classe che implementa `Provider`. Cambiare
modello o fornitore non tocca il ciclo dell'agente.
"""
from abc import ABC, abstractmethod
from dataclasses import dataclass, field


@dataclass(frozen=True)
class ChiamataTool:
    """Richiesta del modello di eseguire un tool."""
    id: str
    nome: str
    argomenti: dict | str    # str = testo JSON malformato prodotto dal modello, da segnalargli come errore


@dataclass
class Messaggio:
    """Un messaggio della conversazione, nel formato neutro dell'harness.

    ruolo: "utente" | "assistente" | "tool".
    Un messaggio dell'assistente può contenere testo, chiamate ai tool o entrambi;
    un messaggio "tool" è la risposta a una chiamata (id_chiamata) e porta il nome del tool.
    """
    ruolo: str
    testo: str = ""
    chiamate: list[ChiamataTool] = field(default_factory=list)
    id_chiamata: str | None = None
    nome_tool: str | None = None
    errore: bool = False


@dataclass(frozen=True)
class DefinizioneTool:
    """Descrizione di un tool esposto dal server MCP, come la vede il modello."""
    nome: str
    descrizione: str
    schema_input: dict
    sola_lettura: bool
    distruttivo: bool = False


@dataclass
class RispostaModello:
    """Risposta di un fornitore a una richiesta di generazione."""
    testo: str = ""
    chiamate: list[ChiamataTool] = field(default_factory=list)
    token_input: int | None = None     # None = il fornitore non li ha dichiarati (l'harness li stima)
    token_output: int | None = None
    motivo_fine: str = "stop"          # stop | tool_calls | length | altro


class ErroreProvider(Exception):
    """Errore del fornitore. `ripetibile` dice se ha senso riprovare (rete, limiti di frequenza)."""

    def __init__(self, messaggio: str, ripetibile: bool = True, attesa: float | None = None):
        super().__init__(messaggio)
        self.ripetibile = ripetibile
        self.attesa = attesa    # secondi che il fornitore chiede di attendere prima di riprovare (429)


class Provider(ABC):
    nome: str = "provider"
    modello: str = ""

    @abstractmethod
    async def genera(self, sistema: str, messaggi: list[Messaggio],
                     tool: list[DefinizioneTool]) -> RispostaModello:
        """Una chiamata al modello. Deve sollevare ErroreProvider in caso di problemi."""
