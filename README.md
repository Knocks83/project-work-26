# Elettroforniture Sarde – Agente AI per la gestione del magazzino

**L'agente in magazzino: Model Context Protocol e AI agent per la gestione delle scorte in una PMI**

Project Work PW 26 – *Integrazione di AI agent nel sistema informativo di un'impresa*
(CdS Informatica per le Aziende Digitali, L-31).

> Video Demo: https://youtu.be/z39oioHXm74

Un distributore di materiale elettrico **fittizio** espone il proprio sistema di magazzino
tramite un server MCP; un harness agentico permette agli operatori di consultare e aggiornare
giacenze, scorte e ordini fornitore in linguaggio naturale.

> Tutti i dati sono sintetici. Nomi di aziende, produttori e persone sono inventati;
> le partite IVA hanno la cifra di controllo volutamente errata, le email usano il dominio `.example`.

## Stato del progetto

| Fase | Contenuto | Stato |
|---|---|---|
| 1 | Contesto, schema ER, base dati e dati sintetici | ✅ completata |
| 2 | Server MCP (9 tool: 5 di lettura, 4 di scrittura), test e documentazione | ✅ completata |
| 3 | Harness agentico (ciclo, limiti, errori, conferme, log), provato con un modello simulato | ✅ completata |
| 4 | Astrazione dal fornitore del modello: Ollama (`qwen3.5:4b`) e Groq, comando da terminale | ✅ completata |
| 5 | 14 scenari di collaudo con verifiche automatiche e registri | ✅ completata |
| 6 | Diagrammi UML (casi d'uso, classi, sequenza) | ✅ |
| 7 | Interfaccia grafica web per l'harness (`python -m gui`) | ✅ |
| 8 | Dockerizzazione dell'applicazione (Ollama esterno) | ✅ completata |
| 9 | Rapporto | ⏳ |

## Requisiti

- Python 3.10 o superiore
- Base dati: solo libreria standard (`sqlite3`)
- Server MCP e harness: SDK ufficiale `mcp`, `pydantic` e `jsonschema` (vedi `requirements.txt`)
- Interfaccia web: `starlette` e `uvicorn` (installati insieme a `mcp`); nessun framework per il frontend

```bash
pip install -r requirements.txt
```

## Installazione ed esecuzione

```bash
git clone https://github.com/Knocks83/project-work-26.git
cd project-work-26

# genera il database data/magazzino.db (simula 180 giorni di attività fino a oggi)
python -m backend.seed

# oppure con data di riferimento fissa: risultato identico a ogni esecuzione
python -m backend.seed --oggi 2026-11-06

# controlli di coerenza sui dati generati
python -m backend.verifica_dati
```

Il percorso del database si può cambiare con la variabile d'ambiente `MAGAZZINO_DB`.

### Server MCP e test

```bash
# avvia il server MCP (trasporto stdio; di solito lo avvia l'harness come processo figlio)
python -m mcp_server

# test automatici: livello servizi (scenari S1-S5, errori, scritture) ed end-to-end via stdio
python -m unittest discover tests

# rigenera la documentazione dei tool leggendola dal server in esecuzione
python -m scripts.genera_doc_tool
```

Il server espone 9 tool; i 4 di scrittura (`crea_ordine_fornitore`, `registra_carico_merce`,
`registra_rettifica`, `registra_vendita_banco`) sono annotati `readOnlyHint=false` e l'harness chiederà conferma prima di eseguirli.
Documentazione completa con schemi ed esempi: [`docs/tool_mcp.md`](docs/tool_mcp.md).
La data di lavoro (emissione degli ordini, data dei movimenti, ordini in ritardo) è quella reale del
giorno in cui si usa il server, non quella in cui è stato generato il database; si può fissare con
`MAGAZZINO_OGGI=AAAA-MM-GG` (lo fanno test e scenari). Il seed genera storico e ordini relativi alla data
di generazione: passati dei giorni, le consegne attese risultano in ritardo; per ripartire da dati freschi
basta rigenerare il database.

### Harness agentico

L'agente (`harness/agente.py`) esegue un ciclo modello → tool → modello. Per ogni chiamata ai tool
controlla che il tool esista e che i parametri rispettino lo schema, chiede conferma all'operatore se il
tool scrive (`readOnlyHint=false`), poi lo esegue sul server MCP e rimanda il risultato al modello.
Il turno si ferma per: risposta finale, massimo di iterazioni (8), massimo di chiamate ai tool (12),
budget di token (50 000), stessa chiamata ripetuta più di 2 volte, 3 errori di fila, errore del modello
(dopo 5 tentativi), risposta incompleta (vuota o interrotta per lunghezza, tipicamente contesto esaurito) o server non disponibile. I limiti sono in `LimitiAgente`. Ogni passo finisce nel
registro JSON Lines (`logs/`), con durate e token. Il modello si sceglie con un'implementazione di
`Provider` (Ollama e Groq; il modello simulato dei test sta in `tests/`).

```bash
# modello locale con Ollama (prima: ollama pull qwen3.5:4b)
python -m harness --provider ollama

# Groq: chiave API in .env (vedi .env.example) o nella variabile GROQ_API_KEY
python -m harness --provider groq

# una sola richiesta, poi esce; --conferma si|no risponde da solo alle conferme di scrittura
python -m harness --provider groq --conferma no "Ho 200 m di cavo 3G2,5 Cavimar?"
```

Opzioni utili: `--modello`, `--db`, `--log-dir` (registri in `logs/`), `--max-iterazioni`, `--max-token`,
`--num-ctx` e `--pensiero si|no` (Ollama). Per le scritture il terminale chiede conferma (`s/N`).
Ollama è interrogato con l'API nativa perché permette di impostare la finestra di contesto
(`num_ctx`, default 8192): con quella predefinita i tool verrebbero troncati in silenzio. Gli schemi dei tool
sono semplificati prima dell'invio (riferimenti espansi, titoli tolti) per risparmiare token.

Groq nel piano gratuito ha limiti stretti (per `openai/gpt-oss-120b`: circa 8 000 token al minuto e 200 000 al giorno, vedi la pagina
dei limiti nella console): ogni richiesta dell'agente invia circa 2 500-3 000 token, quindi un turno con più chiamate
può dover aspettare. Quando il fornitore risponde 429 l'agente attende il tempo indicato (fino a 90 s, poi si ferma)
e lo segnala a video. Il modello predefinito di Groq è `openai/gpt-oss-120b`.

## Interfaccia grafica

```bash
python -m backend.seed --oggi 2026-11-06     # una volta, per creare il database
python -m gui                                # poi apri http://127.0.0.1:8000
```

Pagina unica servita da Starlette (nessuna dipendenza nuova, nessun passo di build). A sinistra la conversazione con
l'agente: ogni richiesta mostra i **passi** (chiamate ai tool con parametri e risultati, token e tempi di ogni passo,
attese per i limiti del fornitore) e la risposta finale con stato, token e durata. Quando l'agente vuole scrivere
sul database compare la **richiesta di conferma** con i parametri esatti: Approva o Rifiuta (con motivo). A destra la
situazione del magazzino, che si aggiorna a ogni turno: scorte critiche, ordini aperti (con quelli in ritardo e quelli
creati dall'agente) e ultimi movimenti. In alto si sceglie il fornitore del modello (Ollama o Groq, che serve la chiave
nel `.env`) e il nome del modello, si avvia una nuova sessione o si **azzera il database** per ripartire dai dati di prova.

Ricaricando la pagina la sessione in corso riprende con tutta la cronologia. I registri JSON Lines vanno in `logs/`
come con il comando da terminale. L'interfaccia non ha autenticazione e ascolta solo su `127.0.0.1`
(`--host 0.0.0.0` per esporla, ad esempio dentro un container).

![Interfaccia web](docs/gui.png)

## Docker

L'app (interfaccia web, harness e server MCP) gira in un contenitore; il modello è esterno e se ne indica solo l'host:

```bash
cp .env.example .env            # imposta OLLAMA_HOST (es. http://192.168.1.20:11434) e/o GROQ_API_KEY
docker compose up --build       # poi apri http://localhost:8000
```

Se `OLLAMA_HOST` non è impostato, l'app cerca Ollama sul computer che ospita Docker
(`http://host.docker.internal:11434`); in quel caso Ollama deve ascoltare anche fuori da `127.0.0.1`
(variabile `OLLAMA_HOST=0.0.0.0` lato Ollama). Il modello si sceglie dall'interfaccia (predefinito `qwen3.5:4b`) e
va già scaricato sul server Ollama (`ollama pull qwen3.5:4b`).

Al primo avvio l'app genera il database con il seed in `./data/magazzino.db`, la stessa cartella e lo stesso file
usati senza Docker (`python -m backend.seed`, `python -m gui`): il database si può quindi usare con o senza Docker
senza copiarlo, ma non da due modi insieme. Le cartelle `./data`, `./logs` e
`./risultati` sono montate dal computer, quindi database, registri JSON Lines ed esiti degli scenari restano nel
progetto e sopravvivono al riavvio (su Linux i file creati dal contenitore appartengono a root). Per ripartire da
dati nuovi si usa il pulsante "azzera database" della GUI oppure si cancella `./data/magazzino.db`.

```bash
docker compose run --rm app python -m unittest discover tests          # test dentro il contenitore
docker compose run --rm app python -m scenari --provider ollama        # scenari di collaudo (esiti in ./risultati)
docker compose run --rm app python -m harness --provider groq "Che prodotti abbiamo sotto scorta?"
```

**Attenzione:** la porta 8000 è pubblicata su tutte le interfacce e l'interfaccia non ha autenticazione:
chiunque nella stessa rete può usare l'agente (e confermare le scritture sul database). Da usare solo in reti fidate.

## Scenari di collaudo

14 scenari (`scenari/definizioni.py`): 6 di sola lettura, 2 di riordino (conferma data e negata), carico merce,
carico rifiutato dal server, rettifica, richiesta ambigua, richiesta fuori ambito e due vendite al banco (riuscita e su merce esaurita). Ogni scenario parte da un database nuovo
(data di riferimento 6 novembre 2026) e viene giudicato da verifiche oggettive: fatti nella risposta, stato del database,
assenza di codici inventati, nessuna scrittura non prevista, giacenze coerenti con i movimenti.

```bash
python -m scenari --provider ollama                       # tutti gli scenari
python -m scenari --provider groq --solo S01,S06,S07      # solo alcuni (con Groq 60 s di pausa tra scenari, `--pausa` per cambiarla)
python -m scenari --provider ollama --out risultati/prova1
```

Per ogni scenario si ottengono `Sxx.jsonl` (registro completo con token e durate), `Sxx.md` (trascrizione leggibile con le verifiche)
e, alla fine, `riepilogo.md` e `riepilogo.json`. Le conferme alle scritture sono automatiche e previste dallo scenario.
I test in `tests/test_scenari.py` verificano le verifiche stesse: un agente ideale a copione supera tutti i 14 scenari e
i comportamenti sbagliati noti vengono bocciati.

## Struttura

```
backend/
  schema.sql          schema relazionale: tabelle, vincoli CHECK, viste
  db.py               connessione e inizializzazione del database
  catalogo.py         anagrafiche e generatore combinatorio del catalogo (388 articoli)
  seed.py             simulazione dell'attività di magazzino e popolamento
  verifica_dati.py    controlli di coerenza (giacenze = somma movimenti, ecc.)
harness/
  agente.py           ciclo dell'agente: limiti, condizioni di stop, validazione, conferme
  __main__.py         comando da terminale: python -m harness
  provider.py         tipi neutri e interfaccia del fornitore di modelli
  provider_ollama.py  fornitore Ollama (API nativa, modelli locali)
  provider_openai.py  fornitore per API compatibili con OpenAI, con Groq già pronto
  fornitori.py        scelta del fornitore per nome
  schema.py           semplificazione degli schemi dei tool per il modello
  http_json.py        POST JSON con la sola libreria standard, errori classificati
  cliente_mcp.py      client MCP: avvia il server (stdio), elenca e chiama i tool
  conferma.py         conferma dell'operatore prima dei tool di scrittura
  registro.py         registro strutturato JSON Lines (passi, durate, token)
  prompt.py           istruzioni di sistema
mcp_server/
  __main__.py         punto di ingresso: python -m mcp_server
  server.py           definizione dei tool MCP, descrizioni e annotazioni
  servizi.py          regole di business e transazioni (livello servizi)
  modelli.py          modelli pydantic di ingresso e uscita dei tool
tests/
  utili.py            database di prova con data e seme fissi
  provider_simulato.py  modello simulato a copione, per collaudare l'harness
  test_servizi.py     test del livello servizi (scenari S1-S5, errori, scritture)
  test_mcp_stdio.py   test end-to-end: server avviato come processo, client MCP
  test_harness.py     test dell'agente: ciclo, limiti, errori, conferme, registro
  test_provider.py    test dei fornitori con un server HTTP locale finto
  test_scenari.py     test del lanciatore: agente ideale e comportamenti sbagliati
  test_gui.py         test dell'interfaccia web: server vero, flusso di eventi, conferme
  test_docker.py      test dell'avvio nel contenitore e dei file Docker
gui/
  app.py              API e flusso di eventi (SSE), pannello magazzino, azzeramento del database
  sessione.py         sessione: agente, registro e conferme date dal browser
  static/index.html   interfaccia (HTML, CSS e JavaScript in un solo file)
  __main__.py         comando da terminale: python -m gui
scenari/
  definizioni.py      i 14 scenari: richieste, conferme previste, verifiche
  verifiche.py        controlli generali e strumenti di verifica (numeri, date, codici, impronta del database)
  ambiente.py         database di riferimento e copia per scenario
  esecuzione.py       esecuzione, trascrizioni e riepilogo
  __main__.py         comando da terminale: python -m scenari
scripts/
  genera_doc_tool.py  genera docs/tool_mcp.md dal server in esecuzione
  avvio_contenitore.py  avvio nel contenitore: genera il database se manca, poi lancia la GUI
Dockerfile            immagine dell'applicazione
docker-compose.yml    app, con Ollama esterno (host nel .env); dati, registri ed esiti montati dal progetto
.dockerignore         file esclusi dall'immagine (.env, dati, registri)
docs/
  tool_mcp.md         documentazione dei tool (generata)
  er_diagram.mmd      diagramma ER (sorgente Mermaid)
  er_diagram.png      diagramma ER renderizzato
  gui.png             schermata dell'interfaccia web
  uml_casi_uso.mmd/png  UML: diagramma dei casi d'uso
  uml_classi.mmd/png    UML: diagramma delle classi (harness, provider, server MCP)
  uml_sequenza.mmd/png  UML: sequenza di una richiesta con scrittura confermata
data/                 database generato (escluso da Git)
requirements.txt      dipendenze Python
.env.example          modello del file .env con la chiave API (il vero .env non va nel repository)
```

## Base dati

9 tabelle: `categoria`, `produttore`, `fornitore`, `articolo`, `ubicazione`, `giacenza`,
`movimento_magazzino`, `ordine_fornitore`, `riga_ordine_fornitore`;
3 viste: `v_giacenza_totale`, `v_quantita_in_arrivo`, `v_situazione_scorte`.

![Diagramma ER](docs/er_diagram.png)

## Diagrammi UML

Sorgenti Mermaid in `docs/*.mmd`, immagini renderizzate accanto.

**Casi d'uso** — l'operatore consulta il magazzino (UC1–UC5) e chiede operazioni di scrittura (UC6–UC8), che includono sempre la conferma umana (UC9).

![Casi d'uso](docs/uml_casi_uso.png)

**Classi** — harness (agente, conferma, registro, client MCP), fornitori di modelli e server MCP con il livello servizi.

![Classi](docs/uml_classi.png)

**Sequenza** — richiesta di riordino: lettura, validazione, conferma dell'operatore, scrittura, risposta.

![Sequenza](docs/uml_sequenza.png)

## Situazioni note per i test

Il seed forza alcune situazioni, indipendenti dalla data di riferimento.
I codici articolo servono per verificare i risultati con query o tool.

| Id | Situazione | Articoli coinvolti | Codici |
|---|---|---|---|
| S1 | Esaurito, nessun ordine in corso, equivalente disponibile | Magnetotermico 16 A Voltaris (0 pz); equivalente Protecta (48 pz) | `MT-1PN-C16-VLT`, `MT-1PN-C16-PRC` |
| S2 | Articolo ed equivalente esauriti, uno in arrivo | Interruttore differenziale 40 A Voltaris (0 pz, 12 in arrivo); equivalente Protecta (0 pz) | `ID-2P-40-030-A-VLT`, `ID-2P-40-030-A-PRC` |
| S3 | Disponibilità parziale di un cavo | Cavo multipolare 3G2,5 Cavimar (150 m); equivalente Filanova (300 m) | `FG16OR16-3G2.5-CVM`, `FG16OR16-3G2.5-FLN` |
| S4 | Ordine fornitore in ritardo | Ordine a Lucesud, data prevista = oggi − 7 giorni (proiettori 50 W e pannelli 60x60) | `PRJ-50W-LMN`, `PNL-6060-36W-LMN` |
| S5 | Ordine in bozza non inviato | Ordine a Componenti Elettrici Padani (prese e placche) | `CIV-PBP-BI-MDS`, `CIV-PLC3M-BI-MDS` |

## Uso di assistenti AI

Lo sviluppo è stato svolto con il supporto di Claude come assistente alla
programmazione e alla stesura della documentazione; le scelte di progetto e la revisione
del codice sono dell'autore.
