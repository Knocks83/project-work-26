# Elettroforniture Sarde – Agente AI per la gestione del magazzino

**L'agente in magazzino: Model Context Protocol e AI agent per la gestione delle scorte in una PMI**

Project Work PW 26 – *Integrazione di AI agent nel sistema informativo di un'impresa*
(CdS Informatica per le Aziende Digitali, L-31).

Un distributore di materiale elettrico **fittizio** espone il proprio sistema di magazzino
tramite un server MCP; un harness agentico permette agli operatori di consultare e aggiornare
giacenze, scorte e ordini fornitore in linguaggio naturale.

> Tutti i dati sono sintetici. Nomi di aziende, produttori e persone sono inventati;
> le partite IVA hanno la cifra di controllo volutamente errata, le email usano il dominio `.example`.

## Stato del progetto

| Fase | Contenuto | Stato |
|---|---|---|
| 1 | Contesto, schema ER, base dati e dati sintetici | ✅ completata |
| 2 | Server MCP (tool di lettura e scrittura) | ⏳ |
| 3 | Harness agentico (ciclo, errori, conferme, log) | ⏳ |
| 4 | Astrazione dal fornitore del modello (Ollama + secondo provider) | ⏳ |
| 5 | Scenari di test | ⏳ |
| 6 | Diagrammi UML | ⏳ |
| 7 | Rapporto | ⏳ |

## Requisiti

- Python 3.10 o superiore
- Nessuna dipendenza esterna per la fase 1 (solo libreria standard: `sqlite3`)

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

## Struttura

```
backend/
  schema.sql         schema relazionale: tabelle, vincoli CHECK, viste
  db.py              connessione e inizializzazione del database
  catalogo.py        anagrafiche e generatore combinatorio del catalogo (388 articoli)
  seed.py            simulazione dell'attività di magazzino e popolamento
  verifica_dati.py   controlli di coerenza (giacenze = somma movimenti, ecc.)
docs/
  er_diagram.mmd     diagramma ER (sorgente Mermaid)
  er_diagram.png     diagramma ER renderizzato
data/                database generato (escluso da Git)
```

## Base dati

9 tabelle: `categoria`, `produttore`, `fornitore`, `articolo`, `ubicazione`, `giacenza`,
`movimento_magazzino`, `ordine_fornitore`, `riga_ordine_fornitore`;
3 viste: `v_giacenza_totale`, `v_quantita_in_arrivo`, `v_situazione_scorte`.

![Diagramma ER](docs/er_diagram.png)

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
