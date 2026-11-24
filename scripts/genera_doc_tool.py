"""Genera docs/tool_mcp.md: documentazione dei tool ricavata dal server MCP in esecuzione.

Nomi, descrizioni, annotazioni e schemi dei parametri sono letti dal server con `tools/list`; gli
esempi sono chiamate reali eseguite su un database temporaneo con data e seme fissi, quindi il
documento è riproducibile e non può discostarsi dal codice.

Uso:  python -m scripts.genera_doc_tool
"""
import asyncio
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from mcp import Client
from mcp.client.stdio import StdioServerParameters

RADICE = Path(__file__).resolve().parent.parent
USCITA = RADICE / "docs" / "tool_mcp.md"
MAX_RIGHE_ESEMPIO = 28

# (chiamata di esempio, effetti sui dati) in ordine di esecuzione: le scritture dipendono l'una dall'altra
ESEMPI = [
    ("cerca_articoli", {"testo": "magnetotermico C16 1P+N", "limite": 3}, "Nessuno (sola lettura)."),
    ("verifica_giacenza", {"codice_articolo": "FG16OR16-3G2.5-CVM", "quantita_richiesta": 200}, "Nessuno (sola lettura)."),
    ("trova_alternative", {"codice_articolo": "MT-1PN-C16-VLT"}, "Nessuno (sola lettura)."),
    ("articoli_sotto_scorta", {"fornitore": "Lucesud"}, "Nessuno (sola lettura)."),
    ("ordini_fornitore_aperti", {"solo_in_ritardo": True}, "Nessuno (sola lettura)."),
    ("crea_ordine_fornitore", {"fornitore": "Tirrenica", "note": "Riordino magnetotermici",
                               "righe": [{"codice_articolo": "MT-1PN-C16-VLT", "quantita": 12}]},
     "Inserisce una riga in `ordine_fornitore` (origine AGENTE, numero progressivo, consegna prevista = oggi + lead time) "
     "e una riga in `riga_ordine_fornitore` per articolo. Non modifica le giacenze."),
    ("registra_carico_merce", {"numero_ordine": "OF-2026-0182"},
     "Inserisce un movimento CARICO (origine AGENTE) per ogni riga, aumenta `giacenza` nell'ubicazione di prelievo, "
     "aggiorna `quantita_ricevuta` e porta l'ordine a PARZIALE o RICEVUTO."),
    ("registra_rettifica", {"codice_articolo": "FG16OR16-3G2.5-CVM", "quantita": -10, "causale": "Merce danneggiata"},
     "Inserisce un movimento RETTIFICA (origine AGENTE) e modifica `giacenza` dell'ubicazione indicata."),
    ("registra_vendita_banco", {"righe": [{"codice_articolo": "MT-1PN-C16-VLT", "quantita": 6}], "riferimento": "Rossi"},
     "Inserisce un movimento SCARICO (origine AGENTE, riferimento `Banco - <cliente>`, causale `Vendita al banco`) per "
     "ogni ubicazione di prelievo e riduce `giacenza`. Tutto o niente: se una riga non è coperta non scrive nulla."),
]
ERRORI = [
    ("crea_ordine_fornitore", {"fornitore": "Tirrenica", "righe": [{"codice_articolo": "MT-1PN-C16-VLT", "quantita": 7}]}),
    ("registra_carico_merce", {"numero_ordine": "OF-2026-0181"}),
    ("registra_vendita_banco", {"righe": [{"codice_articolo": "ID-2P-40-030-A-VLT", "quantita": 5}]}),
]


def _tipo(schema: dict, defs: dict) -> str:
    if "$ref" in schema:
        return _tipo(defs[schema["$ref"].split("/")[-1]], defs)
    if "anyOf" in schema:
        tipi = [_tipo(s, defs) for s in schema["anyOf"] if s.get("type") != "null"]
        return " | ".join(tipi) if tipi else "null"
    if schema.get("type") == "array":
        return f"lista di {_tipo(schema.get('items', {}), defs)}"
    if schema.get("type") == "object" and "properties" in schema:
        return "{" + ", ".join(f"{k}: {_tipo(v, defs)}" for k, v in schema["properties"].items()) + "}"
    if "enum" in schema:
        return " | ".join(map(str, schema["enum"]))
    return schema.get("type", "any")


def _tabella_parametri(tool) -> str:
    schema = tool.input_schema
    defs, obbligatori = schema.get("$defs", {}), set(schema.get("required", []))
    righe = ["| Parametro | Tipo | Obbligatorio | Descrizione |", "| --- | --- | --- | --- |"]
    for nome, s in schema.get("properties", {}).items():
        righe.append(f"| `{nome}` | {_tipo(s, defs)} | {'sì' if nome in obbligatori else 'no'} | {s.get('description', '')} |")
    return "\n".join(righe)


def _risolvi(schema: dict, defs: dict) -> dict:
    if "$ref" in schema:
        return _risolvi(defs[schema["$ref"].split("/")[-1]], defs)
    if "anyOf" in schema:
        non_null = [s for s in schema["anyOf"] if s.get("type") != "null"]
        if len(non_null) == 1:
            return _risolvi(non_null[0], defs)
    if schema.get("type") == "array":
        return _risolvi(schema.get("items", {}), defs)
    return schema


def _campi_uscita(tool) -> str:
    schema = tool.output_schema or {}
    defs = schema.get("$defs", {})
    righe = ["| Campo | Tipo | Descrizione |", "| --- | --- | --- |"]
    for nome, s in schema.get("properties", {}).items():
        descr = s.get("description") or _risolvi(s, defs).get("description", "")
        righe.append(f"| `{nome}` | {_tipo(s, defs)} | {descr} |")
    return "\n".join(righe)


def _json_breve(dato) -> str:
    righe = json.dumps(dato, ensure_ascii=False, indent=2).splitlines()
    if len(righe) > MAX_RIGHE_ESEMPIO:
        righe = righe[:MAX_RIGHE_ESEMPIO] + ["  … (risposta abbreviata)"]
    return "\n".join(righe)


async def _genera(db: Path) -> str:
    parametri = StdioServerParameters(command=sys.executable, args=["-m", "mcp_server"], cwd=RADICE,
                                      env={"MAGAZZINO_DB": str(db)})
    parti = [
        "# Documentazione dei tool del server MCP\n",
        "> Generato automaticamente da `python -m scripts.genera_doc_tool` leggendo il server in esecuzione: "
        "nomi, descrizioni, annotazioni e schemi sono quelli reali. Gli esempi sono chiamate eseguite su un database "
        "di prova con data di riferimento 2026-11-06.\n",
        "Il server usa il trasporto **stdio** (`python -m mcp_server`) ed espone 8 tool. L'annotazione `readOnlyHint` "
        "distingue i 5 tool di lettura dai 3 che scrivono: l'harness chiede conferma all'operatore per questi ultimi.\n",
    ]
    errori_testo: dict[str, str] = {}
    async with Client(parametri) as client:
        tools = {t.name: t for t in (await client.list_tools()).tools}
        for nome, argomenti in ERRORI:  # prima delle scritture: lo stato del database è quello di partenza
            r = await client.call_tool(nome, argomenti)
            errori_testo[nome] = r.content[0].text
        parti.append("| Tool | Tipo | Scrive | Descrizione sintetica |\n| --- | --- | --- | --- |")
        for nome, _, _ in ESEMPI:
            t = tools[nome]
            a = t.annotations
            tipo = "lettura" if a.read_only_hint else ("scrittura (distruttivo)" if a.destructive_hint else "scrittura")
            sintesi = re.split(r"(?<!\bes)\. ", (t.description or "").replace("SCRIVE SUI DATI. ", ""))[0].rstrip(".") + "."
            parti.append(f"| `{nome}` | {tipo} | {'no' if a.read_only_hint else 'sì'} | {sintesi} |")
        parti.append("")
        for nome, argomenti, effetti in ESEMPI:
            t = tools[nome]
            risultato = await client.call_tool(nome, argomenti)
            assert not risultato.is_error, (nome, risultato.content)
            parti += [
                f"## `{nome}`\n",
                f"**{t.title}.** {t.description}\n",
                f"**Annotazioni MCP:** `readOnlyHint={str(t.annotations.read_only_hint).lower()}`, "
                f"`destructiveHint={str(t.annotations.destructive_hint).lower()}`, "
                f"`idempotentHint={str(t.annotations.idempotent_hint).lower()}`\n",
                f"**Effetti sui dati:** {effetti}\n",
                "**Parametri di ingresso**\n", _tabella_parametri(t) + "\n",
                "**Uscita** (oggetto JSON strutturato)\n", _campi_uscita(t) + "\n",
                "**Esempio di invocazione**\n",
                "```json\n" + json.dumps({"tool": nome, "arguments": argomenti}, ensure_ascii=False, indent=2) + "\n```\n",
                "Risposta:\n",
                "```json\n" + _json_breve(risultato.structured_content) + "\n```\n",
            ]
            if nome in errori_testo:
                parti += ["Esempio di errore di business (il messaggio viene restituito al modello con `isError=true`):\n",
                          "```text\n" + errori_testo[nome] + "\n```\n"]
        errore_carico = errori_testo["registra_carico_merce"]
        parti += [
            "## Gestione degli errori\n",
            "Le regole di business sono verificate dal server, non dal modello. Una violazione non interrompe nulla: "
            "il tool restituisce un risultato con `isError=true` e un messaggio in italiano che spiega il problema, "
            "così l'agente può correggersi o riferirlo all'operatore. Esempio su un ordine in bozza:\n",
            "```text\n" + errore_carico + "\n```\n",
            "Parametri non conformi allo schema (tipo errato, campo mancante) e tool inesistenti sono rifiutati dall'SDK "
            "prima di raggiungere il codice del magazzino.\n",
        ]
    return "\n".join(parti)


def main() -> None:
    with tempfile.TemporaryDirectory(prefix="magazzino_doc_") as tmp:
        db = Path(tmp) / "doc.db"
        env = dict(os.environ, MAGAZZINO_DB=str(db))
        env.pop("MAGAZZINO_OGGI", None)
        subprocess.run([sys.executable, "-m", "backend.seed", "--oggi", "2026-11-06"], cwd=RADICE, env=env,
                       check=True, capture_output=True)
        os.environ["MAGAZZINO_OGGI"] = "2026-11-06"      # data fissa: gli esempi della documentazione restano stabili
        testo = asyncio.run(_genera(db))
    USCITA.write_text(testo, encoding="utf-8")
    print(f"Scritto {USCITA.relative_to(RADICE)} ({len(testo.splitlines())} righe)")


if __name__ == "__main__":
    main()
