"""Client MCP dell'harness: avvia il server come processo (stdio) e ne usa i tool.

Distingue tre situazioni: il tool risponde (anche con un errore di business: `errore=True`),
il tool non risponde in tempo (esito sconosciuto), il server non è raggiungibile
(`ServerNonDisponibile`).
"""
import asyncio
import json
import os
import sys
from contextlib import AsyncExitStack
from dataclasses import dataclass
from pathlib import Path

from mcp import Client
from mcp.client.stdio import StdioServerParameters

from harness.provider import DefinizioneTool

RADICE = Path(__file__).resolve().parent.parent


class ServerNonDisponibile(Exception):
    """Il server MCP non si avvia, non risponde o ha chiuso la connessione."""


@dataclass
class RisultatoTool:
    errore: bool
    testo: str                      # quello che vedrà il modello (JSON compatto o messaggio di errore)
    strutturato: dict | None = None


class ClienteMCP:
    def __init__(self, parametri: StdioServerParameters):
        self._parametri = parametri
        self._stack: AsyncExitStack | None = None
        self._client: Client | None = None

    @classmethod
    def server_magazzino(cls, db: Path | str | None = None, oggi: str | None = None) -> "ClienteMCP":
        """Client per il server del magazzino di questo progetto, avviato come processo figlio."""
        env = {}
        if db:
            env["MAGAZZINO_DB"] = str(db)
        elif os.environ.get("MAGAZZINO_DB"):
            env["MAGAZZINO_DB"] = os.environ["MAGAZZINO_DB"]
        if oggi:
            env["MAGAZZINO_OGGI"] = oggi
        elif os.environ.get("MAGAZZINO_OGGI"):
            env["MAGAZZINO_OGGI"] = os.environ["MAGAZZINO_OGGI"]
        return cls(StdioServerParameters(command=sys.executable, args=["-m", "mcp_server"],
                                         cwd=RADICE, env=env or None))

    @property
    def connesso(self) -> bool:
        return self._client is not None

    async def connetti(self) -> None:
        if self._client is not None:
            return
        stack = AsyncExitStack()
        try:
            self._client = await stack.enter_async_context(Client(self._parametri))
            self._stack = stack
        except Exception as e:
            self._client = None
            await self._chiudi_stack(stack)
            raise ServerNonDisponibile(f"impossibile avviare il server MCP: {e}") from e

    async def chiudi(self) -> None:
        stack, self._stack, self._client = self._stack, None, None
        if stack is not None:
            await self._chiudi_stack(stack)

    @staticmethod
    async def _chiudi_stack(stack: AsyncExitStack) -> None:
        try:
            await stack.aclose()
        except BaseException as e:  # noqa: BLE001 - chiusura di un processo già morto: nulla da fare
            if isinstance(e, (KeyboardInterrupt, SystemExit)):
                raise

    async def elenca_tool(self) -> list[DefinizioneTool]:
        if self._client is None:
            raise ServerNonDisponibile("server MCP non connesso")
        try:
            risposta = await self._client.list_tools()
        except Exception as e:
            await self.chiudi()
            raise ServerNonDisponibile(f"il server MCP non risponde: {e}") from e
        elenco = []
        for t in risposta.tools:
            a = t.annotations
            # senza annotazioni il tool è trattato come scrittura: la scelta prudente
            elenco.append(DefinizioneTool(
                nome=t.name, descrizione=t.description or "", schema_input=t.input_schema,
                sola_lettura=bool(a and a.read_only_hint), distruttivo=bool(a and a.destructive_hint)))
        return elenco

    async def chiama(self, nome: str, argomenti: dict, timeout: float) -> RisultatoTool:
        if self._client is None:
            raise ServerNonDisponibile("server MCP non connesso")
        try:
            r = await asyncio.wait_for(self._client.call_tool(nome, argomenti), timeout)
        except asyncio.TimeoutError:
            return RisultatoTool(True, f"Il tool {nome} non ha risposto entro {timeout:g} secondi: l'esito è "
                                       "sconosciuto. Se era un'operazione di scrittura, verifica con un tool di "
                                       "lettura prima di ripeterla.")
        except Exception as e:
            await self.chiudi()
            raise ServerNonDisponibile(f"connessione al server MCP persa durante {nome}: {e}") from e
        testo = "\n".join(c.text for c in r.content if getattr(c, "text", None))
        if r.is_error:
            return RisultatoTool(True, testo or "Errore sconosciuto del tool.")
        if r.structured_content is not None:
            testo = json.dumps(r.structured_content, ensure_ascii=False, separators=(",", ":"))
        return RisultatoTool(False, testo, r.structured_content)
