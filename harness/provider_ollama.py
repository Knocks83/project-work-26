"""Fornitore Ollama (modelli locali), tramite l'API nativa `/api/chat`.

Si usa l'API nativa e non quella compatibile con OpenAI perché solo la prima permette di scegliere la
finestra di contesto (`num_ctx`): di default Ollama ne usa una piccola, e con le definizioni dei tool
nel prompt il contesto verrebbe troncato in silenzio, facendo sbagliare il modello senza alcun errore.
"""
import asyncio
import os

from harness.http_json import post_json
from harness.provider import (ChiamataTool, DefinizioneTool, ErroreProvider, Messaggio, Provider,
                              RispostaModello)
from harness.schema import semplifica_schema

MODELLO_PREDEFINITO = "qwen3.5:4b"
INDIRIZZO_PREDEFINITO = "http://localhost:11434"


class ProviderOllama(Provider):
    nome = "ollama"

    def __init__(self, modello: str = MODELLO_PREDEFINITO, indirizzo: str | None = None,
                 num_ctx: int = 8192, temperatura: float = 0.0, pensiero: bool | None = None,
                 timeout: float = 300.0):
        self.modello = modello
        indirizzo = indirizzo or os.environ.get("OLLAMA_HOST") or INDIRIZZO_PREDEFINITO
        if not indirizzo.startswith("http"):
            indirizzo = "http://" + indirizzo
        self.indirizzo = indirizzo.rstrip("/")
        self.num_ctx, self.temperatura, self.pensiero, self.timeout = num_ctx, temperatura, pensiero, timeout
        self._contatore = 0

    # --------------------------------------------------------------- traduzione

    def costruisci_richiesta(self, sistema: str, messaggi: list[Messaggio], tool: list[DefinizioneTool]) -> dict:
        msg = [{"role": "system", "content": sistema}]
        for m in messaggi:
            if m.ruolo == "utente":
                msg.append({"role": "user", "content": m.testo})
            elif m.ruolo == "assistente":
                voce = {"role": "assistant", "content": m.testo}
                if m.chiamate:
                    voce["tool_calls"] = [
                        {"function": {"name": c.nome, "arguments": c.argomenti if isinstance(c.argomenti, dict) else {}}}
                        for c in m.chiamate]
                msg.append(voce)
            elif m.ruolo == "tool":
                msg.append({"role": "tool", "tool_name": m.nome_tool, "content": m.testo})
        richiesta = {"model": self.modello, "messages": msg, "stream": False,
                     "options": {"temperature": self.temperatura, "num_ctx": self.num_ctx}}
        if tool:
            richiesta["tools"] = [{"type": "function", "function": {
                "name": t.nome, "description": t.descrizione, "parameters": semplifica_schema(t.schema_input)}}
                for t in tool]
        if self.pensiero is not None:
            richiesta["think"] = self.pensiero
        return richiesta

    def interpreta_risposta(self, dati: dict) -> RispostaModello:
        messaggio = dati.get("message")
        if not isinstance(messaggio, dict):
            raise ErroreProvider(f"risposta di Ollama senza messaggio: {str(dati)[:200]}", False)
        chiamate = []
        for c in messaggio.get("tool_calls") or []:
            funzione = c.get("function", {})
            argomenti = funzione.get("arguments") or {}
            self._contatore += 1
            chiamate.append(ChiamataTool(f"call_{self._contatore}", funzione.get("name", ""), argomenti))
        return RispostaModello(
            testo=(messaggio.get("content") or "").strip(), chiamate=chiamate,
            token_input=dati.get("prompt_eval_count"), token_output=dati.get("eval_count"),
            motivo_fine="tool_calls" if chiamate else dati.get("done_reason", "stop"))

    # ----------------------------------------------------------------- chiamata

    async def genera(self, sistema: str, messaggi: list[Messaggio], tool: list[DefinizioneTool]) -> RispostaModello:
        richiesta = self.costruisci_richiesta(sistema, messaggi, tool)
        try:
            dati = await asyncio.to_thread(post_json, f"{self.indirizzo}/api/chat", richiesta, None, self.timeout)
        except ErroreProvider as e:
            if "connessione fallita" in str(e):
                raise ErroreProvider(f"{e}. Ollama è in esecuzione? (avvialo con `ollama serve`)", True) from e
            if "HTTP 404" in str(e):
                raise ErroreProvider(f"{e}. Il modello è stato scaricato? (`ollama pull {self.modello}`)", False) from e
            raise
        if dati.get("error"):
            raise ErroreProvider(f"Ollama: {dati['error']}", False)
        return self.interpreta_risposta(dati)
