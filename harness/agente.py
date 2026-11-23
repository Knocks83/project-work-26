"""Ciclo dell'agente, scritto da zero (nessun framework di agenti).

Un turno funziona così:
  1. l'operatore scrive una richiesta;
  2. si interroga il modello, che risponde con testo (fine) o con chiamate ai tool;
  3. ogni chiamata passa da: tool esistente? -> parametri validi? -> (se scrive) conferma
     dell'operatore -> esecuzione sul server MCP -> risultato rimandato al modello;
  4. si torna al punto 2, finché non scatta una condizione di stop.

Condizioni di stop (`Stato`): risposta finale, massimo di iterazioni, massimo di chiamate ai tool,
budget di token, stessa chiamata ripetuta, troppi errori di fila, errore del fornitore del modello,
server MCP non disponibile.
"""
import asyncio
import json
import time
from collections import Counter
from dataclasses import asdict, dataclass, field
from enum import Enum

from jsonschema import Draft202012Validator

from harness.cliente_mcp import ClienteMCP, ServerNonDisponibile
from harness.conferma import Conferma, RichiestaConferma
from harness.prompt import SISTEMA
from harness.provider import (ChiamataTool, DefinizioneTool, ErroreProvider, Messaggio, Provider,
                              RispostaModello)
from harness.registro import Registro


class Stato(str, Enum):
    COMPLETATO = "COMPLETATO"
    MAX_ITERAZIONI = "MAX_ITERAZIONI"
    MAX_CHIAMATE_TOOL = "MAX_CHIAMATE_TOOL"
    BUDGET_TOKEN = "BUDGET_TOKEN"
    LOOP_RILEVATO = "LOOP_RILEVATO"
    TROPPI_ERRORI = "TROPPI_ERRORI"
    RISPOSTA_INCOMPLETA = "RISPOSTA_INCOMPLETA"
    ERRORE_PROVIDER = "ERRORE_PROVIDER"
    SERVER_NON_DISPONIBILE = "SERVER_NON_DISPONIBILE"


@dataclass
class LimitiAgente:
    max_iterazioni: int = 8            # giri modello -> tool in un turno
    max_chiamate_tool: int = 12        # chiamate ai tool in un turno
    max_ripetizioni: int = 2           # la stessa chiamata (tool + parametri) oltre questa soglia ferma il turno
    max_errori_consecutivi: int = 3    # errori di tool di fila prima di arrendersi
    max_token: int = 50_000            # token (ingresso + uscita) in un turno
    timeout_tool: float = 30.0         # secondi per una chiamata a un tool
    timeout_modello: float = 300.0     # secondi per una risposta del modello (il primo uso di un modello locale carica i pesi)
    max_caratteri_risultato: int = 6000  # oltre, il risultato di un tool viene troncato
    tentativi_provider: int = 5        # tentativi per una chiamata al modello
    attesa_retry: float = 1.0          # secondi prima del primo nuovo tentativo (raddoppia ogni volta)
    max_attesa_retry: float = 90.0     # se il fornitore chiede di attendere di più (limite orario/giornaliero), ci si ferma


@dataclass
class EsitoTurno:
    stato: Stato
    testo: str
    iterazioni: int = 0
    chiamate_tool: int = 0
    token_input: int = 0
    token_output: int = 0
    durata: float = 0.0
    dettaglio: str = ""

    @property
    def completato(self) -> bool:
        return self.stato == Stato.COMPLETATO


@dataclass
class _Turno:
    iterazioni: int = 0
    chiamate: int = 0
    token_input: int = 0
    token_output: int = 0
    errori_consecutivi: int = 0
    viste: Counter = field(default_factory=Counter)


@dataclass
class _EsitoChiamata:
    testo: str          # ciò che riceve il modello
    errore: bool
    tipo: str           # ok | errore_tool | tool_sconosciuto | parametri_non_validi | rifiutata


class _Stop(Exception):
    def __init__(self, stato: Stato, dettaglio: str):
        super().__init__(dettaglio)
        self.stato, self.dettaglio = stato, dettaglio


def _stima_token(*parti) -> int:
    """Stima grossolana (~4 caratteri per token), usata solo se il fornitore non dichiara i token."""
    return max(1, len(json.dumps(parti, ensure_ascii=False, default=lambda o: asdict(o))) // 4)


class Agente:
    def __init__(self, provider: Provider, cliente: ClienteMCP, conferma: Conferma,
                 limiti: LimitiAgente | None = None, registro: Registro | None = None,
                 sistema: str = SISTEMA):
        self.provider, self.cliente, self.conferma = provider, cliente, conferma
        self.limiti = limiti or LimitiAgente()
        self.registro = registro or Registro()
        self.sistema = sistema
        self.messaggi: list[Messaggio] = []
        self._tool: dict[str, DefinizioneTool] = {}
        self._validatori: dict[str, Draft202012Validator] = {}

    async def __aenter__(self) -> "Agente":
        await self.avvia()
        return self

    async def __aexit__(self, *exc) -> None:
        await self.cliente.chiudi()

    async def avvia(self) -> bool:
        """Si collega al server e ne legge i tool. False se il server non è disponibile."""
        try:
            await self.cliente.connetti()
            elenco = await self.cliente.elenca_tool()
        except ServerNonDisponibile as e:
            self._tool = {}
            self.registro.evento("server_non_disponibile", dettaglio=str(e))
            return False
        self._tool = {t.nome: t for t in elenco}
        self._validatori = {t.nome: Draft202012Validator(t.schema_input) for t in elenco}
        if not self.registro.di_tipo("sessione_avviata"):
            self.registro.evento(
                "sessione_avviata", provider=self.provider.nome, modello=self.provider.modello,
                limiti=asdict(self.limiti), tool=[t.nome for t in elenco],
                tool_in_scrittura=[t.nome for t in elenco if not t.sola_lettura])
        return True

    # ------------------------------------------------------------------ turno

    async def esegui(self, richiesta: str) -> EsitoTurno:
        """Elabora una richiesta dell'operatore. Non solleva eccezioni: l'esito dice come è finita."""
        inizio = time.monotonic()
        self.registro.turno += 1
        self.registro.evento("turno_avviato", richiesta=richiesta)
        t = _Turno()

        if not self._tool and not await self.avvia():
            return self._concludi(t, inizio, Stato.SERVER_NON_DISPONIBILE,
                                  "Il server del magazzino non è raggiungibile: non posso eseguire la richiesta.",
                                  "server MCP non disponibile")

        self.messaggi.append(Messaggio("utente", richiesta))
        ultimo_testo = ""
        try:
            for _ in range(self.limiti.max_iterazioni):
                t.iterazioni += 1
                risposta = await self._chiama_modello(t)
                ultimo_testo = risposta.testo or ultimo_testo
                self.messaggi.append(Messaggio("assistente", risposta.testo, list(risposta.chiamate)))
                if t.token_input + t.token_output > self.limiti.max_token and risposta.chiamate:
                    raise _Stop(Stato.BUDGET_TOKEN, f"superato il budget di {self.limiti.max_token} token")
                if not risposta.chiamate:
                    if risposta.motivo_fine == "length":
                        raise _Stop(Stato.RISPOSTA_INCOMPLETA, "la risposta del modello si è interrotta per il limite di "
                                    "lunghezza (finestra di contesto esaurita?)")
                    if not risposta.testo.strip():
                        raise _Stop(Stato.RISPOSTA_INCOMPLETA, "il modello ha risposto senza testo e senza chiamare tool")
                    return self._concludi(t, inizio, Stato.COMPLETATO, risposta.testo)
                await self._esegui_chiamate(risposta.chiamate, t)
            raise _Stop(Stato.MAX_ITERAZIONI, f"raggiunto il massimo di {self.limiti.max_iterazioni} iterazioni")
        except _Stop as stop:
            self._chiudi_chiamate_pendenti(stop.dettaglio)
            return self._concludi(t, inizio, stop.stato, self._messaggio_di_stop(stop, ultimo_testo), stop.dettaglio)

    @staticmethod
    def _messaggio_di_stop(stop: _Stop, ultimo_testo: str) -> str:
        base = f"Non sono riuscito a completare la richiesta: {stop.dettaglio}."
        return f"{ultimo_testo}\n\n{base}".strip() if ultimo_testo else base

    def _concludi(self, t: _Turno, inizio: float, stato: Stato, testo: str, dettaglio: str = "") -> EsitoTurno:
        esito = EsitoTurno(stato, testo, t.iterazioni, t.chiamate, t.token_input, t.token_output,
                           round(time.monotonic() - inizio, 3), dettaglio)
        if stato != Stato.COMPLETATO:
            self.registro.evento("stop", stato=stato.value, dettaglio=dettaglio)
        self.registro.evento("turno_concluso", stato=stato.value, risposta=testo, iterazioni=t.iterazioni,
                             chiamate_tool=t.chiamate, token_input=t.token_input, token_output=t.token_output,
                             durata_s=esito.durata)
        return esito

    def _chiudi_chiamate_pendenti(self, motivo: str) -> None:
        """Se il turno si ferma a metà, ogni chiamata senza risposta riceve un esito: la
        conversazione resta coerente per i turni successivi."""
        if not self.messaggi or self.messaggi[-1].ruolo == "utente":
            return
        ultimo_assistente = next((m for m in reversed(self.messaggi) if m.ruolo == "assistente"), None)
        if ultimo_assistente is None:
            return
        risposte = {m.id_chiamata for m in self.messaggi if m.ruolo == "tool"}
        for c in ultimo_assistente.chiamate:
            if c.id not in risposte:
                self.messaggi.append(Messaggio("tool", f"Non eseguita: {motivo}.", id_chiamata=c.id,
                                               nome_tool=c.nome, errore=True))

    # ----------------------------------------------------------------- modello

    async def _chiama_modello(self, t: _Turno) -> RispostaModello:
        tool = list(self._tool.values())
        self.registro.evento("richiesta_modello", iterazione=t.iterazioni, messaggi=len(self.messaggi))
        errore: ErroreProvider | None = None
        for tentativo in range(1, self.limiti.tentativi_provider + 1):
            inizio = time.monotonic()
            try:
                r = await asyncio.wait_for(self.provider.genera(self.sistema, self.messaggi, tool),
                                           self.limiti.timeout_modello)
                break
            except asyncio.TimeoutError:
                errore = ErroreProvider(f"nessuna risposta entro {self.limiti.timeout_modello:g} secondi")
            except ErroreProvider as e:
                errore = e
            except Exception as e:  # noqa: BLE001 - qualunque guasto del fornitore non deve far cadere l'harness
                errore = ErroreProvider(f"{type(e).__name__}: {e}", ripetibile=False)
            attesa = self.limiti.attesa_retry * 2 ** (tentativo - 1)
            if errore.attesa is not None:
                attesa = max(attesa, errore.attesa + 0.5)       # il fornitore sa meglio di noi quando riprovare
            troppo_lunga = attesa > self.limiti.max_attesa_retry
            definitivo = not errore.ripetibile or tentativo == self.limiti.tentativi_provider or troppo_lunga
            self.registro.evento("errore_provider", tentativo=tentativo, errore=str(errore),
                                 ripetibile=errore.ripetibile, durata_s=round(time.monotonic() - inizio, 3),
                                 attesa_s=None if definitivo else round(attesa, 2))
            if definitivo:
                dettaglio = f"errore del modello ({errore})"
                if troppo_lunga:
                    dettaglio += f"; il fornitore chiede di attendere {attesa:.0f} s, oltre il limite di {self.limiti.max_attesa_retry:.0f} s"
                raise _Stop(Stato.ERRORE_PROVIDER, dettaglio)
            await asyncio.sleep(attesa)

        stimati = r.token_input is None or r.token_output is None
        if r.token_input is None:
            r.token_input = _stima_token(self.sistema, self.messaggi, tool)
        if r.token_output is None:
            r.token_output = _stima_token(r.testo, r.chiamate)
        t.token_input += r.token_input
        t.token_output += r.token_output
        self.registro.evento(
            "risposta_modello", iterazione=t.iterazioni, durata_s=round(time.monotonic() - inizio, 3),
            token_input=r.token_input, token_output=r.token_output, token_stimati=stimati,
            motivo_fine=r.motivo_fine, testo=r.testo,
            chiamate=[{"id": c.id, "tool": c.nome, "argomenti": c.argomenti} for c in r.chiamate])
        return r

    # -------------------------------------------------------------------- tool

    async def _esegui_chiamate(self, chiamate: list[ChiamataTool], t: _Turno) -> None:
        for chiamata in chiamate:
            if t.chiamate >= self.limiti.max_chiamate_tool:
                raise _Stop(Stato.MAX_CHIAMATE_TOOL,
                            f"raggiunto il massimo di {self.limiti.max_chiamate_tool} chiamate ai tool")
            chiave = (chiamata.nome, json.dumps(chiamata.argomenti, sort_keys=True, ensure_ascii=False))
            if t.viste[chiave] >= self.limiti.max_ripetizioni:
                raise _Stop(Stato.LOOP_RILEVATO,
                            f"il modello ha richiesto più volte la stessa chiamata a {chiamata.nome}")
            t.viste[chiave] += 1
            t.chiamate += 1

            try:
                esito = await self._esegui_chiamata(chiamata)
            except ServerNonDisponibile as e:
                self._tool = {}
                self.registro.evento("server_non_disponibile", dettaglio=str(e), tool=chiamata.nome)
                raise _Stop(Stato.SERVER_NON_DISPONIBILE, "il server del magazzino non è più raggiungibile") from e

            self.messaggi.append(Messaggio("tool", esito.testo, id_chiamata=chiamata.id,
                                           nome_tool=chiamata.nome, errore=esito.errore))
            # un rifiuto dell'operatore non è un errore: è l'esito corretto di una scelta
            if esito.errore:
                t.errori_consecutivi += 1
                if t.errori_consecutivi >= self.limiti.max_errori_consecutivi:
                    raise _Stop(Stato.TROPPI_ERRORI,
                                f"{t.errori_consecutivi} chiamate ai tool fallite di seguito")
            else:
                t.errori_consecutivi = 0

    async def _esegui_chiamata(self, chiamata: ChiamataTool) -> _EsitoChiamata:
        reg = self.registro
        reg.evento("chiamata_tool", id=chiamata.id, tool=chiamata.nome, argomenti=chiamata.argomenti)
        inizio = time.monotonic()

        def chiudi(testo: str, errore: bool, tipo: str) -> _EsitoChiamata:
            reg.evento("risultato_tool", id=chiamata.id, tool=chiamata.nome, esito=tipo, errore=errore,
                       durata_s=round(time.monotonic() - inizio, 3), caratteri=len(testo), risultato=testo)
            return _EsitoChiamata(testo, errore, tipo)

        definizione = self._tool.get(chiamata.nome)
        if definizione is None:
            reg.evento("tool_non_valido", id=chiamata.id, tool=chiamata.nome, motivo="tool_sconosciuto")
            return chiudi(f"Il tool '{chiamata.nome}' non esiste. Tool disponibili: {', '.join(self._tool)}.",
                          True, "tool_sconosciuto")

        problema = self._valida(chiamata)
        if problema:
            reg.evento("tool_non_valido", id=chiamata.id, tool=chiamata.nome, motivo="parametri_non_validi",
                       dettaglio=problema)
            return chiudi(f"Parametri non validi per {chiamata.nome}: {problema}. Nessuna operazione eseguita.",
                          True, "parametri_non_validi")

        if not definizione.sola_lettura:
            richiesta = RichiestaConferma(chiamata.nome, chiamata.argomenti, definizione.descrizione,
                                          definizione.distruttivo)
            reg.evento("conferma_richiesta", id=chiamata.id, tool=chiamata.nome, argomenti=chiamata.argomenti,
                       distruttivo=definizione.distruttivo)
            esito = await self.conferma.chiedi(richiesta)
            reg.evento("conferma_esito", id=chiamata.id, tool=chiamata.nome, approvata=esito.approvata,
                       motivo=esito.motivo)
            if not esito.approvata:
                motivo = f" Motivo: {esito.motivo}." if esito.motivo else ""
                return chiudi(f"L'operatore ha rifiutato l'operazione.{motivo} Nulla è stato modificato.",
                              False, "rifiutata")

        risultato = await self.cliente.chiama(chiamata.nome, chiamata.argomenti, self.limiti.timeout_tool)
        testo = self._tronca(risultato.testo)
        return chiudi(testo, risultato.errore, "errore_tool" if risultato.errore else "ok")

    def _valida(self, chiamata: ChiamataTool) -> str:
        """Controlla i parametri contro lo schema del tool prima di disturbare il server."""
        if isinstance(chiamata.argomenti, str):
            return f"gli argomenti non sono JSON valido ({chiamata.argomenti[:80]!r})"
        if not isinstance(chiamata.argomenti, dict):
            return "gli argomenti devono essere un oggetto"
        previsti = list((self._tool[chiamata.nome].schema_input or {}).get("properties", {}))
        sconosciuti = [k for k in chiamata.argomenti if k not in previsti]
        if sconosciuti:     # il server li ignorerebbe in silenzio e il modello crederebbe di aver filtrato
            return (f"parametro non previsto: {', '.join(sconosciuti)}; "
                    f"parametri validi: {', '.join(previsti) or 'nessuno'}")
        errori = sorted(self._validatori[chiamata.nome].iter_errors(chiamata.argomenti),
                        key=lambda e: list(e.absolute_path))
        if not errori:
            return ""
        parti = []
        for e in errori[:3]:
            dove = ".".join(str(p) for p in e.absolute_path)
            parti.append(f"{dove}: {e.message}" if dove else e.message)
        return "; ".join(parti)

    def _tronca(self, testo: str) -> str:
        limite = self.limiti.max_caratteri_risultato
        if len(testo) <= limite:
            return testo
        return (testo[:limite] + f"... [risultato troncato: omessi {len(testo) - limite} caratteri; "
                "restringi la ricerca o usa filtri]")
