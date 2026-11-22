"""Esecuzione degli scenari e produzione dei risultati (registro, trascrizione, riepilogo)."""
import asyncio
import json
import re
import tempfile
import time
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from harness.agente import Agente, EsitoTurno, LimitiAgente, Stato
from harness.cliente_mcp import ClienteMCP
from harness.conferma import ConfermaAutomatica
from harness.provider import Provider
from harness.registro import Registro
from scenari import ambiente
from scenari.definizioni import Scenario
from scenari.verifiche import Contesto, Verifica, impronta_database, verifiche_generali


@dataclass
class RisultatoScenario:
    scenario: Scenario
    esiti: list[EsitoTurno]
    verifiche: list[Verifica]
    file_registro: Path
    file_trascrizione: Path

    @property
    def superato(self) -> bool:
        return all(v.ok for v in self.verifiche)

    @property
    def token_input(self) -> int:
        return sum(e.token_input for e in self.esiti)

    @property
    def token_output(self) -> int:
        return sum(e.token_output for e in self.esiti)

    @property
    def durata(self) -> float:
        return sum(e.durata for e in self.esiti)

    @property
    def stato(self) -> str:
        return self.esiti[-1].stato.value if self.esiti else "-"

    @property
    def iterazioni(self) -> int:
        return sum(e.iterazioni for e in self.esiti)

    @property
    def chiamate_tool(self) -> int:
        return sum(e.chiamate_tool for e in self.esiti)


async def esegui_scenario(scenario: Scenario, provider: Provider, cartella: Path,
                          limiti: LimitiAgente | None = None) -> RisultatoScenario:
    """Esegue uno scenario su un database nuovo e ne giudica l'esito."""
    cartella.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="magazzino_scenario_", ignore_cleanup_errors=True) as tmp:
        db = ambiente.copia_per_scenario(Path(tmp))
        prima = impronta_database(db)
        registro = Registro(cartella / f"{scenario.id}.jsonl")
        registro.percorso.unlink(missing_ok=True)
        agente = Agente(provider, ClienteMCP.server_magazzino(db=db, oggi=ambiente.DATA_RIFERIMENTO),
                        ConfermaAutomatica(scenario.conferme, predefinita=False), limiti or LimitiAgente(), registro)
        esiti = []
        async with agente:
            for richiesta in scenario.richieste:
                esiti.append(await agente.esegui(richiesta))
                if esiti[-1].stato in (Stato.SERVER_NON_DISPONIBILE, Stato.ERRORE_PROVIDER):
                    break
        ctx = Contesto(db, esiti, registro, prima)
        verifiche = verifiche_generali(ctx, scenario.scritture_consentite) + scenario.verifiche(ctx)
    trascrizione = cartella / f"{scenario.id}.md"
    trascrizione.write_text(_trascrizione(scenario, registro, verifiche), encoding="utf-8")
    return RisultatoScenario(scenario, esiti, verifiche, registro.percorso, trascrizione)


def _riduci(testo: str, massimo: int = 400) -> str:
    testo = re.sub(r"\s+", " ", testo).strip()
    return testo if len(testo) <= massimo else testo[:massimo] + f"… [{len(testo) - massimo} caratteri omessi]"


def _trascrizione(scenario: Scenario, registro: Registro, verifiche: list[Verifica]) -> str:
    righe = [f"# {scenario.id} · {scenario.titolo}", "", f"*{scenario.cosa_verifica}*", ""]
    for e in registro.eventi:
        t = e["tipo"]
        if t == "sessione_avviata":
            righe += [f"Modello: `{e['provider']}/{e['modello']}`", ""]
        elif t == "turno_avviato":
            righe += [f"**Operatore:** {e['richiesta']}", ""]
        elif t == "risposta_modello":
            righe.append(f"- *Passo {e['iterazione']}* · token {e['token_input']}+{e['token_output']} · {e['durata_s']} s")
            if e["testo"] and e["chiamate"]:
                righe.append(f"  - ragionamento visibile: {_riduci(e['testo'])}")
            for c in e["chiamate"]:
                righe.append(f"  - chiama `{c['tool']}` {json.dumps(c['argomenti'], ensure_ascii=False)}")
        elif t == "errore_provider":
            righe.append(f"  - ⚠ errore del fornitore (tentativo {e['tentativo']}): {_riduci(e['errore'], 160)}"
                         + (f" · attesa {e['attesa_s']} s" if e.get("attesa_s") else ""))
        elif t == "tool_non_valido":
            righe.append(f"  - ✗ chiamata scartata dall'harness: {e['motivo']} {e.get('dettaglio', '')}")
        elif t == "conferma_esito":
            righe.append(f"  - conferma dell'operatore: **{'approvata' if e['approvata'] else 'rifiutata'}**")
        elif t == "risultato_tool":
            righe.append(f"  - ← {e['esito']}: {_riduci(e['risultato'], 220)}")
        elif t == "stop":
            righe.append(f"- ⛔ stop: {e['stato']} — {e['dettaglio']}")
        elif t == "turno_concluso":
            righe += ["", f"**Agente:** {e['risposta']}", "",
                      f"*{e['stato']} · {e['iterazioni']} iterazioni · {e['chiamate_tool']} chiamate ai tool · "
                      f"token {e['token_input']}+{e['token_output']} · {e['durata_s']} s*", ""]
    righe += ["## Verifiche", ""] + [f"- {'✅' if v.ok else '❌'} {v.descrizione}" + (f" ({v.dettaglio})" if v.dettaglio and not v.ok else "")
                                     for v in verifiche]
    return "\n".join(righe) + "\n"


def riepilogo(risultati: list[RisultatoScenario], provider: Provider, avvio: datetime) -> tuple[str, dict]:
    superati = sum(r.superato for r in risultati)
    ti, to = sum(r.token_input for r in risultati), sum(r.token_output for r in risultati)
    righe = [f"# Riepilogo scenari · {provider.nome}/{provider.modello}", "",
             f"Esecuzione del {avvio:%d/%m/%Y %H:%M} · database di riferimento del {ambiente.DATA_RIFERIMENTO} · "
             f"**{superati}/{len(risultati)} scenari superati** · token {ti:,}+{to:,} · {sum(r.durata for r in risultati):.0f} s".replace(",", "."),
             "", "| Scenario | Esito | Stato | Iter. | Tool | Token (in+out) | Durata | Verifiche fallite |", "|---|---|---|---|---|---|---|---|"]
    for r in risultati:
        fallite = "; ".join(v.descrizione + (f" ({v.dettaglio})" if v.dettaglio else "") for v in r.verifiche if not v.ok) or "-"
        righe.append(f"| {r.scenario.id} {r.scenario.titolo} | {'✅' if r.superato else '❌'} | {r.stato} | {r.iterazioni} | "
                     f"{r.chiamate_tool} | {r.token_input}+{r.token_output} | {r.durata:.1f} s | {fallite} |")
    dati = {"provider": provider.nome, "modello": provider.modello, "avvio": avvio.isoformat(timespec="seconds"),
            "superati": superati, "totale": len(risultati), "token_input": ti, "token_output": to,
            "scenari": [{"id": r.scenario.id, "titolo": r.scenario.titolo, "superato": r.superato, "stato": r.stato,
                         "iterazioni": r.iterazioni, "chiamate_tool": r.chiamate_tool, "token_input": r.token_input,
                         "token_output": r.token_output, "durata_s": round(r.durata, 2),
                         "verifiche": [{"descrizione": v.descrizione, "ok": v.ok, "dettaglio": v.dettaglio} for v in r.verifiche]}
                        for r in risultati]}
    return "\n".join(righe) + "\n", dati


async def esegui_tutti(scenari: list[Scenario], provider: Provider, cartella: Path, limiti: LimitiAgente | None = None,
                       su_scenario=None, pausa: float = 0.0) -> list[RisultatoScenario]:
    avvio = datetime.now()
    risultati = []
    for i, s in enumerate(scenari):
        if i and pausa > 0:
            await asyncio.sleep(pausa)          # lascia svuotare la finestra dei token al minuto del fornitore
        inizio = time.monotonic()
        r = await esegui_scenario(s, provider, cartella, limiti)
        risultati.append(r)
        if su_scenario:
            su_scenario(r, time.monotonic() - inizio)
    testo, dati = riepilogo(risultati, provider, avvio)
    (cartella / "riepilogo.md").write_text(testo, encoding="utf-8")
    (cartella / "riepilogo.json").write_text(json.dumps(dati, ensure_ascii=False, indent=2), encoding="utf-8")
    return risultati
