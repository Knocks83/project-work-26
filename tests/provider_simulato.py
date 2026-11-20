"""Fornitore simulato: risponde con un copione predefinito, senza alcun modello.

Serve per collaudare il ciclo dell'agente in modo deterministico (test automatici, prove
senza rete né GPU). Ogni passo del copione può essere:
  - una `RispostaModello`;
  - un'eccezione (viene sollevata, per simulare errori del fornitore);
  - una funzione `f(messaggi) -> RispostaModello`, per risposte che dipendono dalla conversazione.
"""
import inspect
import itertools
from collections import deque

from harness.provider import (ChiamataTool, DefinizioneTool, ErroreProvider, Messaggio,
                              Provider, RispostaModello)

_contatore = itertools.count(1)


def testo(contenuto: str, token_input: int = 100, token_output: int = 20) -> RispostaModello:
    """Risposta finale di solo testo."""
    return RispostaModello(testo=contenuto, token_input=token_input, token_output=token_output)


def chiama(nome: str, testo_: str = "", token_input: int = 100, token_output: int = 20,
           **argomenti) -> RispostaModello:
    """Risposta che chiede l'esecuzione di un tool."""
    return RispostaModello(
        testo=testo_, chiamate=[ChiamataTool(f"call_{next(_contatore)}", nome, argomenti)],
        token_input=token_input, token_output=token_output, motivo_fine="tool_calls")


def chiama_piu(*chiamate: tuple[str, dict], token_input: int = 100, token_output: int = 30) -> RispostaModello:
    """Risposta con più chiamate nello stesso messaggio: ('nome_tool', {argomenti}), ..."""
    return RispostaModello(
        chiamate=[ChiamataTool(f"call_{next(_contatore)}", n, a) for n, a in chiamate],
        token_input=token_input, token_output=token_output, motivo_fine="tool_calls")


class ProviderSimulato(Provider):
    nome = "simulato"

    def __init__(self, passi: list, modello: str = "simulato-1", ripeti_ultimo: bool = False):
        self.modello = modello
        self._passi = deque(passi)
        self._ultimo = None
        self._ripeti_ultimo = ripeti_ultimo
        self.richieste: list[list[Messaggio]] = []   # conversazione vista a ogni chiamata
        self.tool_visti: list[DefinizioneTool] = []

    async def genera(self, sistema: str, messaggi: list[Messaggio],
                     tool: list[DefinizioneTool]) -> RispostaModello:
        self.richieste.append(list(messaggi))
        self.tool_visti = list(tool)
        if self._passi:
            passo = self._ultimo = self._passi.popleft()
        elif self._ripeti_ultimo and self._ultimo is not None:
            passo = self._ultimo
        else:
            raise ErroreProvider("copione del provider simulato esaurito", ripetibile=False)
        if isinstance(passo, Exception):
            raise passo
        if callable(passo):
            passo = passo(messaggi)
            if inspect.isawaitable(passo):
                passo = await passo
        return passo
