"""Fornitore per API compatibili con quella di OpenAI (`/chat/completions`), con Groq già pronto.

Il formato è diverso da quello di Ollama (argomenti dei tool come stringa JSON, id delle chiamate
assegnati dal fornitore, autenticazione con chiave): la traduzione sta tutta in questa classe.
"""
import asyncio
import json
import os

from harness.http_json import post_json
from harness.provider import (ChiamataTool, DefinizioneTool, ErroreProvider, Messaggio, Provider,
                              RispostaModello)
from harness.schema import semplifica_schema

GROQ_INDIRIZZO = "https://api.groq.com/openai/v1"
GROQ_MODELLO_PREDEFINITO = "openai/gpt-oss-120b"


class ProviderOpenAICompatibile(Provider):
    nome = "openai"

    def __init__(self, indirizzo: str, modello: str, chiave: str | None = None, temperatura: float = 0.0,
                 timeout: float = 120.0):
        self.indirizzo = indirizzo.rstrip("/")
        self.modello, self.chiave, self.temperatura, self.timeout = modello, chiave, temperatura, timeout

    def costruisci_richiesta(self, sistema: str, messaggi: list[Messaggio], tool: list[DefinizioneTool]) -> dict:
        msg = [{"role": "system", "content": sistema}]
        for m in messaggi:
            if m.ruolo == "utente":
                msg.append({"role": "user", "content": m.testo})
            elif m.ruolo == "assistente":
                voce = {"role": "assistant", "content": m.testo or None}
                if m.chiamate:
                    voce["tool_calls"] = [
                        {"id": c.id, "type": "function", "function": {
                            "name": c.nome,
                            "arguments": c.argomenti if isinstance(c.argomenti, str) else json.dumps(c.argomenti, ensure_ascii=False)}}
                        for c in m.chiamate]
                msg.append(voce)
            elif m.ruolo == "tool":
                msg.append({"role": "tool", "tool_call_id": m.id_chiamata, "content": m.testo})
        richiesta = {"model": self.modello, "messages": msg, "temperature": self.temperatura}
        if tool:
            richiesta["tools"] = [{"type": "function", "function": {
                "name": t.nome, "description": t.descrizione, "parameters": semplifica_schema(t.schema_input, ammetti_null=True)}}
                for t in tool]
            richiesta["tool_choice"] = "auto"
        return richiesta

    def interpreta_risposta(self, dati: dict) -> RispostaModello:
        scelte = dati.get("choices") or []
        if not scelte:
            raise ErroreProvider(f"risposta senza scelte: {str(dati)[:200]}", False)
        scelta = scelte[0]
        messaggio = scelta.get("message") or {}
        chiamate = []
        for i, c in enumerate(messaggio.get("tool_calls") or [], 1):
            funzione = c.get("function", {})
            grezzi = funzione.get("arguments")
            if isinstance(grezzi, dict):
                argomenti = grezzi
            elif not grezzi:
                argomenti = {}
            else:
                try:
                    argomenti = json.loads(grezzi)
                except json.JSONDecodeError:
                    argomenti = grezzi    # JSON malformato: lo segnalerà la validazione dell'harness
            chiamate.append(ChiamataTool(c.get("id") or f"call_{i}", funzione.get("name", ""), argomenti))
        uso = dati.get("usage") or {}
        return RispostaModello(
            testo=(messaggio.get("content") or "").strip(), chiamate=chiamate,
            token_input=uso.get("prompt_tokens"), token_output=uso.get("completion_tokens"),
            motivo_fine=scelta.get("finish_reason") or "stop")

    async def genera(self, sistema: str, messaggi: list[Messaggio], tool: list[DefinizioneTool]) -> RispostaModello:
        intestazioni = {"Authorization": f"Bearer {self.chiave}"} if self.chiave else {}
        richiesta = self.costruisci_richiesta(sistema, messaggi, tool)
        try:
            dati = await asyncio.to_thread(post_json, f"{self.indirizzo}/chat/completions", richiesta,
                                           intestazioni, self.timeout)
        except ErroreProvider as e:
            # il modello ha generato una chiamata ai tool malformata e il fornitore l'ha rifiutata:
            # un nuovo tentativo può andare meglio
            if "tool_use_failed" in str(e) or "failed_generation" in str(e):
                raise ErroreProvider(f"il modello ha generato una chiamata ai tool non valida: {e}", True) from e
            if "HTTP 401" in str(e):
                raise ErroreProvider(f"{e}. Controlla la chiave API.", False) from e
            raise
        return self.interpreta_risposta(dati)


class ProviderGroq(ProviderOpenAICompatibile):
    nome = "groq"

    def __init__(self, modello: str | None = None, chiave: str | None = None, **opzioni):
        chiave = chiave or os.environ.get("GROQ_API_KEY")
        if not chiave:
            raise ErroreProvider("manca la chiave API: imposta la variabile d'ambiente GROQ_API_KEY "
                                 "(o scrivila nel file .env)", False)
        modello = modello or os.environ.get("GROQ_MODEL") or GROQ_MODELLO_PREDEFINITO
        super().__init__(GROQ_INDIRIZZO, modello, chiave, **opzioni)
