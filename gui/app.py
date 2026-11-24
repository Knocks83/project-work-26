"""Applicazione web (Starlette) per usare l'agente del magazzino dal browser.

API:
  GET  /api/config            fornitori disponibili e modelli predefiniti
  GET  /api/stato             stato della sessione corrente
  POST /api/sessione          avvia una nuova sessione {provider, modello?, num_ctx?, pensiero?}
  POST /api/messaggio         invia una richiesta all'agente {testo}
  POST /api/conferma          verdetto sulla scrittura in attesa {approvata, motivo?}
  GET  /api/eventi?da=N       flusso SSE dei passi dell'agente (registro in tempo reale)
  GET  /api/magazzino         situazione del magazzino (scorte critiche, ordini aperti, movimenti)
  POST /api/database/azzera   rigenera il database di prova (chiude la sessione)
"""
import asyncio
import json
import os
import subprocess
import sys
from contextlib import asynccontextmanager, closing
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Callable

from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import FileResponse, JSONResponse, Response, StreamingResponse
from starlette.routing import Route

from backend.db import connect, db_path, leggi_data_riferimento
from harness.agente import LimitiAgente
from harness.fornitori import NOMI, crea_provider
from harness.provider import ErroreProvider, Provider
from harness.provider_ollama import MODELLO_PREDEFINITO as OLLAMA_MODELLO
from harness.provider_openai import GROQ_MODELLO_PREDEFINITO as GROQ_MODELLO
from gui.sessione import Occupata, SessioneGui

RADICE = Path(__file__).resolve().parent.parent
PAGINA = Path(__file__).resolve().parent / "static" / "index.html"
MAX_RICHIESTA = 2000


@dataclass
class Configurazione:
    db: Path | None = None
    oggi: str | None = None
    log_dir: Path = Path("logs")
    limiti: LimitiAgente = field(default_factory=LimitiAgente)
    fabbrica_provider: Callable[..., Provider] = crea_provider      # sostituibile nei test
    azzera_database: Callable[[Path, str | None], None] | None = None
    in_chiusura: Callable[[], bool] = lambda: False        # vero quando il server sta spegnendosi (Ctrl+C)


def _errore(messaggio: str, stato: int = 400) -> JSONResponse:
    return JSONResponse({"errore": messaggio}, status_code=stato)


def rigenera_database(percorso: Path, oggi: str | None) -> None:
    """Rigenera il database sintetico con lo stesso comando della documentazione (python -m backend.seed)."""
    if oggi is None and percorso.is_file():
        with closing(connect(percorso)) as conn:
            data = leggi_data_riferimento(conn)
            oggi = data.isoformat() if data else None
    comando = [sys.executable, "-m", "backend.seed", "--oggi", oggi or date.today().isoformat()]
    esito = subprocess.run(comando, cwd=RADICE, env={**os.environ, "MAGAZZINO_DB": str(percorso)},
                           capture_output=True, text=True, timeout=120)
    if esito.returncode != 0:
        raise RuntimeError((esito.stderr or esito.stdout).strip()[-400:])


def crea_app(config: Configurazione | None = None) -> Starlette:
    cfg = config or Configurazione()
    stato: dict = {"sessione": None, "occupato_da_azzeramento": False}
    percorso_db = cfg.db or db_path()

    def corrente() -> SessioneGui | None:
        s = stato["sessione"]
        return s if s is not None and not s.chiusa else None

    async def leggi_json(request: Request) -> dict:
        try:
            dati = await request.json()
        except Exception:
            return {}
        return dati if isinstance(dati, dict) else {}

    # ------------------------------------------------------------------ pagine e configurazione

    async def pagina(request: Request):
        return FileResponse(PAGINA, media_type="text/html; charset=utf-8", headers={"Cache-Control": "no-store"})

    async def favicon(request: Request):
        return Response(status_code=204)

    async def config_(request: Request):
        return JSONResponse({
            "fornitori": [
                {"nome": "ollama", "modello": OLLAMA_MODELLO, "pronto": True,
                 "nota": os.environ.get("OLLAMA_HOST") or "http://localhost:11434"},
                {"nome": "groq", "modello": os.environ.get("GROQ_MODEL") or GROQ_MODELLO,
                 "pronto": bool(os.environ.get("GROQ_API_KEY")), "nota": "serve GROQ_API_KEY"}],
            "database": str(percorso_db), "database_presente": percorso_db.is_file(),
            "limiti": {"max_iterazioni": cfg.limiti.max_iterazioni, "max_chiamate_tool": cfg.limiti.max_chiamate_tool,
                       "max_token": cfg.limiti.max_token}})

    async def stato_(request: Request):
        s = corrente()
        return JSONResponse(s.stato() if s else {"attiva": False, "pronta": False, "occupata": False})

    # ------------------------------------------------------------------ sessione

    async def nuova_sessione(request: Request):
        dati = await leggi_json(request)
        nome = dati.get("provider", "ollama")
        if nome not in NOMI:
            return _errore(f"fornitore sconosciuto: {nome}. Disponibili: {', '.join(NOMI)}")
        if not percorso_db.is_file():
            return _errore("Il database non esiste: usa 'Azzera database' o esegui `python -m backend.seed`.", 409)
        opzioni = {}
        if nome == "ollama":
            if dati.get("num_ctx"):
                opzioni["num_ctx"] = int(dati["num_ctx"])
            if dati.get("pensiero") in (True, False):
                opzioni["pensiero"] = dati["pensiero"]
        try:
            provider = cfg.fabbrica_provider(nome, (dati.get("modello") or "").strip() or None, **opzioni)
        except ErroreProvider as e:
            return _errore(str(e))
        precedente = stato["sessione"]
        if precedente is not None:
            await precedente.chiudi()
        sessione = SessioneGui(provider, percorso_db, cfg.oggi, cfg.log_dir, cfg.limiti)
        stato["sessione"] = sessione
        await sessione.avvia()
        if not sessione.pronta:
            return JSONResponse({"errore": "Il server MCP del magazzino non si avvia. Il database è valido?",
                                 **sessione.stato()}, status_code=503)
        return JSONResponse(sessione.stato(), status_code=201)

    async def messaggio(request: Request):
        s = corrente()
        if s is None:
            return _errore("Nessuna sessione attiva: avviane una.", 409)
        testo = str((await leggi_json(request)).get("testo", "")).strip()
        if not testo:
            return _errore("Scrivi una richiesta.")
        if len(testo) > MAX_RICHIESTA:
            return _errore(f"Richiesta troppo lunga (massimo {MAX_RICHIESTA} caratteri).")
        try:
            s.invia(testo)
        except Occupata:
            return _errore("L'agente sta ancora lavorando alla richiesta precedente.", 409)
        return JSONResponse({"accettata": True}, status_code=202)

    async def conferma(request: Request):
        s = corrente()
        dati = await leggi_json(request)
        if s is None or not isinstance(dati.get("approvata"), bool):
            return _errore("Richiesta non valida.")
        if not s.conferma.risolvi(dati["approvata"], str(dati.get("motivo", ""))[:300]):
            return _errore("Nessuna conferma in attesa.", 409)
        return JSONResponse({"ok": True})

    async def eventi(request: Request):
        s = corrente() or stato["sessione"]
        if s is None:
            return _errore("Nessuna sessione.", 404)
        try:
            da = max(0, int(request.query_params.get("da", 0)))
        except ValueError:
            da = 0

        async def flusso():
            indice, silenzio = da, 0
            # attese brevi: così il flusso si accorge subito dello spegnimento del server e non blocca Ctrl+C
            while not cfg.in_chiusura() and not await request.is_disconnected():
                nuovi = await s.attendi_eventi(indice, 1)
                for ev in nuovi:
                    yield f"id: {indice}\ndata: {json.dumps(ev, ensure_ascii=False, default=str)}\n\n"
                    indice += 1
                if nuovi:
                    silenzio = 0
                    continue
                if s.chiusa:
                    yield "event: chiusa\ndata: {}\n\n"
                    return
                silenzio += 1
                if silenzio >= 15:
                    silenzio = 0
                    yield ": attivo\n\n"

        return StreamingResponse(flusso(), media_type="text/event-stream",
                                 headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"})

    # ------------------------------------------------------------------ magazzino

    def leggi_magazzino() -> dict:
        with closing(connect(percorso_db)) as conn:
            oggi = (date.fromisoformat(cfg.oggi) if cfg.oggi else None) or leggi_data_riferimento(conn) or date.today()
            conteggi = {r["stato_scorta"]: r["n"] for r in conn.execute(
                "SELECT stato_scorta, COUNT(*) AS n FROM v_situazione_scorte GROUP BY stato_scorta")}
            critici = [dict(r) for r in conn.execute(
                "SELECT s.codice, s.descrizione, s.unita_misura, s.giacenza, s.scorta_minima, s.in_arrivo, s.stato_scorta,"
                " f.ragione_sociale AS fornitore FROM v_situazione_scorte s JOIN fornitore f ON f.id = s.fornitore_id"
                " WHERE s.stato_scorta <> 'OK' ORDER BY (s.stato_scorta = 'ESAURITO') DESC,"
                " CAST(s.giacenza AS REAL) / s.scorta_minima, s.codice LIMIT 60")]
            ordini = [dict(r) for r in conn.execute(
                "SELECT o.numero, f.ragione_sociale AS fornitore, o.stato, o.data_emissione, o.data_consegna_prevista,"
                " o.origine, COUNT(r.id) AS righe, SUM(r.quantita_ordinata) AS ordinato, SUM(r.quantita_ricevuta) AS ricevuto"
                " FROM ordine_fornitore o JOIN fornitore f ON f.id = o.fornitore_id"
                " JOIN riga_ordine_fornitore r ON r.ordine_id = o.id"
                " WHERE o.stato IN ('BOZZA','INVIATO','PARZIALE') GROUP BY o.id ORDER BY o.data_consegna_prevista, o.numero")]
            for o in ordini:
                o["in_ritardo"] = o["stato"] in ("INVIATO", "PARZIALE") and date.fromisoformat(o["data_consegna_prevista"]) < oggi
            movimenti = [dict(r) for r in conn.execute(
                "SELECT m.data_ora, m.tipo, m.articolo_codice, m.quantita, m.ubicazione_codice, m.riferimento, m.causale,"
                " m.origine FROM movimento_magazzino m ORDER BY m.data_ora DESC, m.id DESC LIMIT 15")]
            totale = conn.execute("SELECT COUNT(*) FROM articolo").fetchone()[0]
        return {"data_riferimento": oggi.isoformat(), "articoli": totale,
                "esauriti": conteggi.get("ESAURITO", 0), "sotto_scorta": conteggi.get("SOTTO_SCORTA", 0),
                "ok": conteggi.get("OK", 0), "critici": critici, "ordini_aperti": ordini, "movimenti": movimenti}

    async def magazzino(request: Request):
        if not percorso_db.is_file():
            return _errore("Il database non esiste.", 404)
        return JSONResponse(await asyncio.to_thread(leggi_magazzino))

    async def azzera(request: Request):
        if stato["occupato_da_azzeramento"]:
            return _errore("Azzeramento già in corso.", 409)
        stato["occupato_da_azzeramento"] = True
        try:
            if stato["sessione"] is not None:
                await stato["sessione"].chiudi()
                stato["sessione"] = None
            funzione = cfg.azzera_database or rigenera_database
            await asyncio.to_thread(funzione, percorso_db, cfg.oggi)
        except Exception as e:
            return _errore(f"Rigenerazione non riuscita: {e}", 500)
        finally:
            stato["occupato_da_azzeramento"] = False
        return JSONResponse({"ok": True})

    @asynccontextmanager
    async def ciclo_di_vita(app):
        yield
        if stato["sessione"] is not None:       # allo spegnimento chiude il server MCP figlio
            await stato["sessione"].chiudi()

    return Starlette(
        routes=[Route("/", pagina), Route("/favicon.ico", favicon), Route("/api/config", config_), Route("/api/stato", stato_),
                Route("/api/sessione", nuova_sessione, methods=["POST"]),
                Route("/api/messaggio", messaggio, methods=["POST"]),
                Route("/api/conferma", conferma, methods=["POST"]),
                Route("/api/eventi", eventi), Route("/api/magazzino", magazzino),
                Route("/api/database/azzera", azzera, methods=["POST"])],
        lifespan=ciclo_di_vita)
