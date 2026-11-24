"""Una sessione dell'interfaccia web: un agente, il suo registro e le conferme date dal browser.

Il client MCP deve essere aperto e chiuso dallo stesso task asyncio, mentre le richieste HTTP arrivano
in task diversi: per questo ogni sessione ha un proprio task di lunga durata che possiede l'agente e
riceve le richieste dell'operatore da una coda.
"""
import asyncio
from pathlib import Path

from harness.agente import Agente, LimitiAgente
from harness.cliente_mcp import ClienteMCP
from harness.conferma import EsitoConferma, RichiestaConferma
from harness.provider import Provider
from harness.registro import Registro


class Occupata(Exception):
    """L'agente sta ancora lavorando alla richiesta precedente."""


class ConfermaWeb:
    """Conferma delle scritture: mostra la richiesta nel browser e attende il verdetto dell'operatore."""

    def __init__(self, sessione: "SessioneGui"):
        self._sessione = sessione
        self._attesa: asyncio.Future | None = None
        self.richiesta: RichiestaConferma | None = None

    async def chiedi(self, richiesta: RichiestaConferma) -> EsitoConferma:
        self._attesa = asyncio.get_running_loop().create_future()
        self.richiesta = richiesta
        self._sessione.emetti({"tipo": "conferma_in_attesa", "tool": richiesta.nome_tool, "argomenti": richiesta.argomenti,
                               "descrizione": richiesta.descrizione, "distruttivo": richiesta.distruttivo})
        try:
            return await self._attesa
        finally:
            self._attesa, self.richiesta = None, None

    @property
    def in_attesa(self) -> bool:
        return self._attesa is not None and not self._attesa.done()

    def risolvi(self, approvata: bool, motivo: str = "") -> bool:
        """Dà il verdetto dell'operatore. False se non c'era nessuna conferma in attesa."""
        if not self.in_attesa:
            return False
        self._attesa.set_result(EsitoConferma(approvata, motivo.strip()))
        return True


class SessioneGui:
    def __init__(self, provider: Provider, db: Path | str | None, oggi: str | None, log_dir: Path,
                 limiti: LimitiAgente | None = None):
        self.registro = Registro.in_cartella(log_dir)
        self.registro.osservatore = self.emetti
        self.conferma = ConfermaWeb(self)
        self.agente = Agente(provider, ClienteMCP.server_magazzino(db=db, oggi=oggi), self.conferma,
                             limiti or LimitiAgente(), self.registro)
        self.provider = provider
        self.eventi: list[dict] = []
        self.occupata = False
        self.pronta = False
        self.chiusa = False
        self._nuovi = asyncio.Condition()
        self._coda: asyncio.Queue[str | None] = asyncio.Queue()
        self._avviata = asyncio.Event()
        self._task: asyncio.Task | None = None

    # ------------------------------------------------------------------ eventi

    def emetti(self, evento: dict) -> None:
        """Aggiunge un evento alla cronologia e sveglia chi è in ascolto (flusso SSE)."""
        self.eventi.append(evento)
        asyncio.get_running_loop().create_task(self._notifica())

    async def _notifica(self) -> None:
        async with self._nuovi:
            self._nuovi.notify_all()

    async def attendi_eventi(self, da: int, timeout: float) -> list[dict]:
        """Eventi dall'indice `da` in poi; attende fino a `timeout` secondi se non ce ne sono ancora."""
        async with self._nuovi:
            if len(self.eventi) <= da and not self.chiusa:
                try:
                    await asyncio.wait_for(self._nuovi.wait(), timeout)
                except asyncio.TimeoutError:
                    pass
            return self.eventi[da:]

    # ------------------------------------------------------------------ ciclo di vita

    async def avvia(self) -> None:
        self._task = asyncio.create_task(self._ciclo())
        await self._avviata.wait()

    async def _ciclo(self) -> None:
        try:
            async with self.agente:
                self.pronta = bool(self.agente._tool)
                self._avviata.set()
                while True:
                    richiesta = await self._coda.get()
                    if richiesta is None:
                        break
                    self.occupata = True
                    try:
                        await self.agente.esegui(richiesta)
                    except Exception as e:      # l'agente non dovrebbe sollevare: se succede va comunque mostrato
                        self.emetti({"tipo": "errore_interno", "dettaglio": f"{type(e).__name__}: {e}"})
                    finally:
                        self.occupata = False
                        self.emetti({"tipo": "turno_terminato"})
        finally:
            self._avviata.set()
            self.chiusa = True
            await self._notifica()

    def invia(self, richiesta: str) -> None:
        if self.chiusa:
            raise RuntimeError("sessione chiusa")
        if self.occupata or not self._coda.empty():
            raise Occupata()
        self.occupata = True        # subito: due richieste ravvicinate non devono entrare entrambe
        self._coda.put_nowait(richiesta)

    async def chiudi(self) -> None:
        if self._task is None or self.chiusa:
            return
        self.conferma.risolvi(False, "sessione chiusa")
        await self._coda.put(None)
        try:
            await asyncio.wait_for(self._task, 15)
        except asyncio.TimeoutError:
            self._task.cancel()

    def stato(self) -> dict:
        r = self.conferma.richiesta
        return {"attiva": not self.chiusa, "pronta": self.pronta, "occupata": self.occupata,
                "provider": self.provider.nome, "modello": self.provider.modello,
                "registro": str(self.registro.percorso),
                "in_attesa_conferma": None if r is None else {
                    "tool": r.nome_tool, "argomenti": r.argomenti, "descrizione": r.descrizione,
                    "distruttivo": r.distruttivo}}
