"""POST JSON con la sola libreria standard, con errori tradotti in `ErroreProvider`.

Gli errori hanno un attributo `ripetibile`: rete, timeout, limiti di frequenza (429) e guasti del
server (5xx) meritano un nuovo tentativo; chiave non valida, richiesta errata o modello inesistente no.
"""
import json
import re
import socket
import urllib.error
import urllib.parse
import urllib.request

from harness.provider import ErroreProvider

USER_AGENT = "magazzino-harness/1.0 (progetto universitario PW26)"
_LOCALI = {"localhost", "127.0.0.1", "::1"}


def _apri(richiesta: urllib.request.Request, timeout: float):
    host = urllib.parse.urlparse(richiesta.full_url).hostname
    if host in _LOCALI:   # un servizio sul proprio PC non deve passare da eventuali proxy di rete
        return urllib.request.build_opener(urllib.request.ProxyHandler({})).open(richiesta, timeout=timeout)
    return urllib.request.urlopen(richiesta, timeout=timeout)


def _attesa_richiesta(intestazione: str | None, corpo: str) -> float | None:
    """Secondi di attesa chiesti dal fornitore: intestazione Retry-After, oppure il testo
    dell'errore ("Please try again in 1.4s", "...in 2m3.5s")."""
    if intestazione:
        try:
            return float(intestazione)
        except ValueError:
            pass
    m = re.search(r"try again in (?:(\d+)h)?(?:(\d+)m(?!s))?([\d.]+)s", corpo)
    if m:
        ore, minuti, secondi = (float(g) if g else 0.0 for g in m.groups())
        return ore * 3600 + minuti * 60 + secondi
    return None


def post_json(url: str, payload: dict, intestazioni: dict | None = None, timeout: float = 120.0) -> dict:
    """Chiamata bloccante: va eseguita con asyncio.to_thread."""
    richiesta = urllib.request.Request(
        url, data=json.dumps(payload).encode("utf-8"), method="POST",
        headers={"Content-Type": "application/json", "Accept": "application/json",
                 # senza un User-Agent proprio, urllib si presenta come "Python-urllib" e alcuni fornitori
                 # (Groq, tramite Cloudflare) rifiutano la richiesta con HTTP 403 "error code: 1010"
                 "User-Agent": USER_AGENT, **(intestazioni or {})})
    try:
        with _apri(richiesta, timeout) as risposta:
            corpo = risposta.read().decode("utf-8")
    except urllib.error.HTTPError as e:
        with e:   # la risposta di errore è un file aperto: va chiusa
            testo = e.read().decode("utf-8", errors="replace")[:600]
        ripetibile = e.code in (408, 409, 425, 429) or e.code >= 500
        raise ErroreProvider(f"HTTP {e.code}: {testo}", ripetibile,
                             _attesa_richiesta(e.headers.get("Retry-After"), testo) if e.code == 429 else None) from e
    except urllib.error.URLError as e:
        if isinstance(e.reason, (TimeoutError, socket.timeout)):
            raise ErroreProvider(f"nessuna risposta entro {timeout:g} secondi", True) from e
        raise ErroreProvider(f"connessione fallita verso {url}: {e.reason}", True) from e
    except (TimeoutError, socket.timeout) as e:
        raise ErroreProvider(f"nessuna risposta entro {timeout:g} secondi", True) from e
    try:
        return json.loads(corpo)
    except json.JSONDecodeError as e:
        raise ErroreProvider(f"risposta non in formato JSON: {corpo[:200]!r}", False) from e
