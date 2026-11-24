# Documentazione dei tool del server MCP

> Generato automaticamente da `python -m scripts.genera_doc_tool` leggendo il server in esecuzione: nomi, descrizioni, annotazioni e schemi sono quelli reali. Gli esempi sono chiamate eseguite su un database di prova con data di riferimento 2026-11-06.

Il server usa il trasporto **stdio** (`python -m mcp_server`) ed espone 8 tool. L'annotazione `readOnlyHint` distingue i 5 tool di lettura dai 3 che scrivono: l'harness chiede conferma all'operatore per questi ultimi.

| Tool | Tipo | Scrive | Descrizione sintetica |
| --- | --- | --- | --- |
| `cerca_articoli` | lettura | no | Cerca articoli a catalogo per parole chiave nella descrizione o nel codice (es. 'magnetotermico 16A', 'cavo 3x2,5', 'lampadina E27'). |
| `verifica_giacenza` | lettura | no | Mostra la disponibilità di un articolo: giacenza totale, ubicazioni a scaffale, scorta minima, stato della scorta e ordini ai fornitori in arrivo (con data prevista e ritardo). |
| `trova_alternative` | lettura | no | Elenca gli articoli equivalenti (stesse caratteristiche tecniche, altro produttore) di un articolo, con giacenza, merce in arrivo e prezzo di acquisto, i più disponibili per primi. |
| `articoli_sotto_scorta` | lettura | no | Elenca gli articoli con giacenza sotto la scorta minima, raggruppati per fornitore abituale, con la quantità di riordino suggerita (multiplo del lotto d'acquisto). |
| `ordini_fornitore_aperti` | lettura | no | Elenca gli ordini ai fornitori non ancora conclusi: BOZZA (non ancora inviati), INVIATO e PARZIALE (in attesa di merce), con righe, data di consegna prevista e segnalazione di ritardo. |
| `crea_ordine_fornitore` | scrittura | sì | Crea un ordine di acquisto a un fornitore. |
| `registra_carico_merce` | scrittura | sì | Registra l'arrivo della merce di un ordine fornitore già inviato: aumenta la giacenza e aggiorna l'ordine (PARZIALE o RICEVUTO). |
| `registra_rettifica` | scrittura (distruttivo) | sì | Corregge la giacenza di un articolo con un movimento di rettifica inventariale (merce danneggiata, differenza di conteggio...). |
| `registra_vendita_banco` | scrittura (distruttivo) | sì | Registra una vendita al banco: scarica dal magazzino la merce consegnata al cliente, con un movimento di scarico per ubicazione (prima il prelievo, poi la riserva). |

## `cerca_articoli`

**Cerca articoli.** Cerca articoli a catalogo per parole chiave nella descrizione o nel codice (es. 'magnetotermico 16A', 'cavo 3x2,5', 'lampadina E27'). Tutte le parole devono comparire. Restituisce codice, descrizione, giacenza e stato della scorta. Usalo per trovare il codice articolo prima di chiamare gli altri tool.

**Annotazioni MCP:** `readOnlyHint=true`, `destructiveHint=false`, `idempotentHint=true`

**Effetti sui dati:** Nessuno (sola lettura).

**Parametri di ingresso**

| Parametro | Tipo | Obbligatorio | Descrizione |
| --- | --- | --- | --- |
| `testo` | string | sì | Parole da cercare, separate da spazi. |
| `categoria` | string | no | Filtro opzionale: codice (PROT, CAVI, CIVI, ILLU, QUAD, TUBI, AUTO, MORS) o parte del nome. |
| `solo_disponibili` | boolean | no | Se true, esclude gli articoli con giacenza zero. |
| `limite` | integer | no | Numero massimo di risultati (1-50). |

**Uscita** (oggetto JSON strutturato)

| Campo | Tipo | Descrizione |
| --- | --- | --- |
| `totale_trovati` | integer |  |
| `mostrati` | integer |  |
| `articoli` | lista di {codice: string, descrizione: string, categoria: string, unita_misura: string, giacenza: integer, stato_scorta: OK | SOTTO_SCORTA | ESAURITO} |  |
| `suggerimento` | string | Indicazioni se i risultati sono troppi o nulli. |

**Esempio di invocazione**

```json
{
  "tool": "cerca_articoli",
  "arguments": {
    "testo": "magnetotermico C16 1P+N",
    "limite": 3
  }
}
```

Risposta:

```json
{
  "totale_trovati": 6,
  "mostrati": 3,
  "articoli": [
    {
      "codice": "MT-1PN-C16-PRC",
      "descrizione": "Interruttore magnetotermico 1P+N C16 6kA - Protecta",
      "categoria": "Protezione",
      "unita_misura": "PZ",
      "giacenza": 48,
      "stato_scorta": "OK"
    },
    {
      "codice": "MT-1PN-C16-VLT",
      "descrizione": "Interruttore magnetotermico 1P+N C16 6kA - Voltaris",
      "categoria": "Protezione",
      "unita_misura": "PZ",
      "giacenza": 0,
      "stato_scorta": "ESAURITO"
    },
    {
      "codice": "MTD-1PN-C16-030-A-PRC",
      "descrizione": "Magnetotermico differenziale 1P+N C16 30mA tipo A 4,5kA - Protecta",
      "categoria": "Protezione",
      "unita_misura": "PZ",
      "giacenza": 1,
      "stato_scorta": "SOTTO_SCORTA"
    }
  … (risposta abbreviata)
```

## `verifica_giacenza`

**Verifica giacenza.** Mostra la disponibilità di un articolo: giacenza totale, ubicazioni a scaffale, scorta minima, stato della scorta e ordini ai fornitori in arrivo (con data prevista e ritardo). Indica anche il fornitore abituale e, se l'articolo è sotto scorta, la quantità di riordino suggerita. Se si indica la quantità richiesta dice anche se è coperta e quanto manca.

**Annotazioni MCP:** `readOnlyHint=true`, `destructiveHint=false`, `idempotentHint=true`

**Effetti sui dati:** Nessuno (sola lettura).

**Parametri di ingresso**

| Parametro | Tipo | Obbligatorio | Descrizione |
| --- | --- | --- | --- |
| `codice_articolo` | string | sì | Codice articolo, es. 'FG16OR16-3G2.5-CVM'. |
| `quantita_richiesta` | integer | no | Quantità che serve al cliente, per verificarne la copertura. |

**Uscita** (oggetto JSON strutturato)

| Campo | Tipo | Descrizione |
| --- | --- | --- |
| `codice` | string |  |
| `descrizione` | string |  |
| `unita_misura` | string |  |
| `giacenza_totale` | integer |  |
| `ubicazioni` | lista di {ubicazione: string, quantita: integer} |  |
| `scorta_minima` | integer |  |
| `stato_scorta` | OK | SOTTO_SCORTA | ESAURITO |  |
| `in_arrivo_totale` | integer | Somma delle quantità residue sugli ordini inviati o parziali. |
| `ordini_in_arrivo` | lista di {numero: string, fornitore: string, stato: BOZZA | INVIATO | PARZIALE | RICEVUTO | ANNULLATO, quantita_residua: integer, data_consegna_prevista: string, in_ritardo: boolean} |  |
| `fornitore_abituale` | string | Fornitore da cui l'articolo si riordina di norma. |
| `lotto_riordino` | integer | L'articolo si ordina solo in multipli di questa quantità. |
| `quantita_suggerita` | integer | Quantità di riordino consigliata (multiplo del lotto). Presente solo se l'articolo è sotto scorta anche contando la merce già in arrivo. |
| `richiesta` | {quantita_richiesta: integer, disponibile: boolean, mancante: integer} | Presente solo se è stata indicata una quantità. |

**Esempio di invocazione**

```json
{
  "tool": "verifica_giacenza",
  "arguments": {
    "codice_articolo": "FG16OR16-3G2.5-CVM",
    "quantita_richiesta": 200
  }
}
```

Risposta:

```json
{
  "codice": "FG16OR16-3G2.5-CVM",
  "descrizione": "Cavo multipolare FG16OR16 0,6/1kV 3G2,5 mm² - Cavimar",
  "unita_misura": "M",
  "giacenza_totale": 150,
  "ubicazioni": [
    {
      "ubicazione": "C-02-3",
      "quantita": 150
    }
  ],
  "scorta_minima": 120,
  "stato_scorta": "OK",
  "in_arrivo_totale": 0,
  "ordini_in_arrivo": [],
  "fornitore_abituale": "Cavi & Conduttori Mediterraneo S.r.l.",
  "lotto_riordino": 100,
  "richiesta": {
    "quantita_richiesta": 200,
    "disponibile": false,
    "mancante": 50
  }
}
```

## `trova_alternative`

**Trova alternative.** Elenca gli articoli equivalenti (stesse caratteristiche tecniche, altro produttore) di un articolo, con giacenza, merce in arrivo e prezzo di acquisto, i più disponibili per primi. Da usare quando l'articolo richiesto è esaurito o non basta.

**Annotazioni MCP:** `readOnlyHint=true`, `destructiveHint=false`, `idempotentHint=true`

**Effetti sui dati:** Nessuno (sola lettura).

**Parametri di ingresso**

| Parametro | Tipo | Obbligatorio | Descrizione |
| --- | --- | --- | --- |
| `codice_articolo` | string | sì | Codice dell'articolo di cui cercare gli equivalenti. |
| `quantita` | integer | no | Quantità necessaria: indica quali equivalenti la coprono da soli. |

**Uscita** (oggetto JSON strutturato)

| Campo | Tipo | Descrizione |
| --- | --- | --- |
| `articolo` | string | Codice dell'articolo di partenza. |
| `giacenza_articolo` | integer |  |
| `alternative` | lista di {codice: string, descrizione: string, produttore: string, unita_misura: string, giacenza: integer, in_arrivo: integer, prezzo_acquisto: number, copre_richiesta: boolean} | Equivalenti tecnici, i più disponibili per primi. |
| `nota` | string |  |

**Esempio di invocazione**

```json
{
  "tool": "trova_alternative",
  "arguments": {
    "codice_articolo": "MT-1PN-C16-VLT"
  }
}
```

Risposta:

```json
{
  "articolo": "MT-1PN-C16-VLT",
  "giacenza_articolo": 0,
  "alternative": [
    {
      "codice": "MT-1PN-C16-PRC",
      "descrizione": "Interruttore magnetotermico 1P+N C16 6kA - Protecta",
      "produttore": "Protecta",
      "unita_misura": "PZ",
      "giacenza": 48,
      "in_arrivo": 0,
      "prezzo_acquisto": 9.38
    }
  ],
  "nota": "Equivalenti tecnici disponibili, ordinati per giacenza."
}
```

## `articoli_sotto_scorta`

**Articoli sotto scorta.** Elenca gli articoli con giacenza sotto la scorta minima, raggruppati per fornitore abituale, con la quantità di riordino suggerita (multiplo del lotto d'acquisto). Per impostazione predefinita esclude gli articoli già coperti da ordini in arrivo. Serve a preparare i riordini. Mostra al massimo `limite` articoli, i più urgenti per primi (esauriti, poi i meno coperti): la nota dice se ce ne sono altri. Per un solo articolo usa codice_articolo o verifica_giacenza.

**Annotazioni MCP:** `readOnlyHint=true`, `destructiveHint=false`, `idempotentHint=true`

**Effetti sui dati:** Nessuno (sola lettura).

**Parametri di ingresso**

| Parametro | Tipo | Obbligatorio | Descrizione |
| --- | --- | --- | --- |
| `fornitore` | string | no | Filtro opzionale: nome, anche parziale, del fornitore (es. 'Tirrenica'). |
| `categoria` | string | no | Filtro opzionale: codice o nome della categoria. |
| `includi_coperti_da_ordini` | boolean | no | Se true, include anche gli articoli sotto scorta per cui è già in arrivo merce sufficiente. |
| `codice_articolo` | string | no | Filtro opzionale: codice esatto di un solo articolo (es. 'MT-1PN-C16-VLT'). |
| `limite` | integer | no | Quanti articoli mostrare al massimo, i più urgenti per primi (default 20, massimo 60). |

**Uscita** (oggetto JSON strutturato)

| Campo | Tipo | Descrizione |
| --- | --- | --- |
| `totale_articoli` | integer | Quanti articoli rispondono ai filtri (anche oltre quelli mostrati). |
| `mostrati` | integer |  |
| `nota` | string | Presente solo se l'elenco è stato limitato. |
| `per_fornitore` | lista di {fornitore: string, lead_time_giorni: integer, articoli: lista di {codice: string, descrizione: string, unita_misura: string, giacenza: integer, scorta_minima: integer, in_arrivo: integer, quantita_suggerita: integer}} |  |

**Esempio di invocazione**

```json
{
  "tool": "articoli_sotto_scorta",
  "arguments": {
    "fornitore": "Lucesud"
  }
}
```

Risposta:

```json
{
  "totale_articoli": 2,
  "mostrati": 2,
  "per_fornitore": [
    {
      "fornitore": "Lucesud Forniture S.r.l.",
      "lead_time_giorni": 7,
      "articoli": [
        {
          "codice": "LED-E14-6W-3000K-LMN",
          "descrizione": "Lampadina LED E14 oliva 6W 3000K - Lumena",
          "unita_misura": "PZ",
          "giacenza": 2,
          "scorta_minima": 10,
          "quantita_suggerita": 20
        },
        {
          "codice": "LED-E27-6W-4000K-LMN",
          "descrizione": "Lampadina LED E27 goccia 6W 4000K - Lumena",
          "unita_misura": "PZ",
          "giacenza": 6,
          "scorta_minima": 12,
          "quantita_suggerita": 20
        }
      ]
    }
  ]
}
```

## `ordini_fornitore_aperti`

**Ordini fornitore aperti.** Elenca gli ordini ai fornitori non ancora conclusi: BOZZA (non ancora inviati), INVIATO e PARZIALE (in attesa di merce), con righe, data di consegna prevista e segnalazione di ritardo. Gli ordini in ritardo compaiono per primi.

**Annotazioni MCP:** `readOnlyHint=true`, `destructiveHint=false`, `idempotentHint=true`

**Effetti sui dati:** Nessuno (sola lettura).

**Parametri di ingresso**

| Parametro | Tipo | Obbligatorio | Descrizione |
| --- | --- | --- | --- |
| `fornitore` | string | no | Filtro opzionale: nome, anche parziale, del fornitore. |
| `solo_in_ritardo` | boolean | no | Se true, mostra solo gli ordini con consegna prevista già passata. |

**Uscita** (oggetto JSON strutturato)

| Campo | Tipo | Descrizione |
| --- | --- | --- |
| `totale` | integer |  |
| `ordini` | lista di {numero: string, fornitore: string, data_emissione: string, data_consegna_prevista: string, stato: BOZZA | INVIATO | PARZIALE | RICEVUTO | ANNULLATO, in_ritardo: boolean, note: string, origine: string, righe: lista di {codice_articolo: string, descrizione: string, unita_misura: string, quantita_ordinata: integer, quantita_ricevuta: integer, prezzo_unitario: number}} |  |

**Esempio di invocazione**

```json
{
  "tool": "ordini_fornitore_aperti",
  "arguments": {
    "solo_in_ritardo": true
  }
}
```

Risposta:

```json
{
  "totale": 2,
  "ordini": [
    {
      "numero": "OF-2026-0180",
      "fornitore": "Lucesud Forniture S.r.l.",
      "data_emissione": "2026-10-23",
      "data_consegna_prevista": "2026-10-30",
      "stato": "INVIATO",
      "in_ritardo": true,
      "note": "Sollecitato telefonicamente",
      "origine": "SEED",
      "righe": [
        {
          "codice_articolo": "PRJ-50W-LMN",
          "descrizione": "Proiettore LED IP65 50W 4000K - Lumena",
          "unita_misura": "PZ",
          "quantita_ordinata": 10,
          "quantita_ricevuta": 0,
          "prezzo_unitario": 23.0
        },
        {
          "codice_articolo": "PNL-6060-36W-LMN",
          "descrizione": "Pannello LED 60x60 36W 4000K UGR<19 - Lumena",
          "unita_misura": "PZ",
          "quantita_ordinata": 8,
          "quantita_ricevuta": 0,
          "prezzo_unitario": 19.0
  … (risposta abbreviata)
```

## `crea_ordine_fornitore`

**Crea ordine fornitore.** SCRIVE SUI DATI. Crea un ordine di acquisto a un fornitore. Ogni articolo deve essere fornito da quel fornitore e la quantità deve essere un multiplo del lotto di riordino. La consegna prevista è calcolata dal lead time del fornitore. La quantità suggerita la dà verifica_giacenza (un articolo) o articoli_sotto_scorta (elenco).

**Annotazioni MCP:** `readOnlyHint=false`, `destructiveHint=false`, `idempotentHint=false`

**Effetti sui dati:** Inserisce una riga in `ordine_fornitore` (origine AGENTE, numero progressivo, consegna prevista = oggi + lead time) e una riga in `riga_ordine_fornitore` per articolo. Non modifica le giacenze.

**Parametri di ingresso**

| Parametro | Tipo | Obbligatorio | Descrizione |
| --- | --- | --- | --- |
| `fornitore` | string | sì | Nome, anche parziale, del fornitore (es. 'Tirrenica'). |
| `righe` | lista di {codice_articolo: string, quantita: integer} | sì | Articoli e quantità da ordinare, un articolo per riga. |
| `note` | string | no | Nota libera sull'ordine. |
| `stato` | string | no | INVIATO (predefinito) oppure BOZZA per prepararlo senza inviarlo. |

**Uscita** (oggetto JSON strutturato)

| Campo | Tipo | Descrizione |
| --- | --- | --- |
| `numero` | string |  |
| `fornitore` | string |  |
| `data_emissione` | string |  |
| `data_consegna_prevista` | string |  |
| `stato` | BOZZA | INVIATO | PARZIALE | RICEVUTO | ANNULLATO |  |
| `in_ritardo` | boolean |  |
| `note` | string |  |
| `origine` | string | SEED, OPERATORE o AGENTE: chi ha creato l'ordine. |
| `righe` | lista di {codice_articolo: string, descrizione: string, unita_misura: string, quantita_ordinata: integer, quantita_ricevuta: integer, prezzo_unitario: number} |  |

**Esempio di invocazione**

```json
{
  "tool": "crea_ordine_fornitore",
  "arguments": {
    "fornitore": "Tirrenica",
    "note": "Riordino magnetotermici",
    "righe": [
      {
        "codice_articolo": "MT-1PN-C16-VLT",
        "quantita": 12
      }
    ]
  }
}
```

Risposta:

```json
{
  "numero": "OF-2026-0182",
  "fornitore": "Tirrenica Distribuzione Elettrica S.p.A.",
  "data_emissione": "2026-11-24",
  "data_consegna_prevista": "2026-11-27",
  "stato": "INVIATO",
  "in_ritardo": false,
  "note": "Riordino magnetotermici",
  "origine": "AGENTE",
  "righe": [
    {
      "codice_articolo": "MT-1PN-C16-VLT",
      "descrizione": "Interruttore magnetotermico 1P+N C16 6kA - Voltaris",
      "unita_misura": "PZ",
      "quantita_ordinata": 12,
      "quantita_ricevuta": 0,
      "prezzo_unitario": 10.42
    }
  ]
}
```

Esempio di errore di business (il messaggio viene restituito al modello con `isError=true`):

```text
Error executing tool crea_ordine_fornitore: La quantità per MT-1PN-C16-VLT deve essere un multiplo del lotto di riordino (6 PZ). Con 7 non è valida: prova con 12.
```

## `registra_carico_merce`

**Registra carico merce.** SCRIVE SUI DATI. Registra l'arrivo della merce di un ordine fornitore già inviato: aumenta la giacenza e aggiorna l'ordine (PARZIALE o RICEVUTO). Senza righe carica tutto il residuo; con le righe permette un ricevimento parziale. Non accetta ordini in bozza, già ricevuti o annullati.

**Annotazioni MCP:** `readOnlyHint=false`, `destructiveHint=false`, `idempotentHint=false`

**Effetti sui dati:** Inserisce un movimento CARICO (origine AGENTE) per ogni riga, aumenta `giacenza` nell'ubicazione di prelievo, aggiorna `quantita_ricevuta` e porta l'ordine a PARZIALE o RICEVUTO.

**Parametri di ingresso**

| Parametro | Tipo | Obbligatorio | Descrizione |
| --- | --- | --- | --- |
| `numero_ordine` | string | sì | Numero dell'ordine fornitore, es. 'OF-2026-0179'. |
| `righe` | lista di {codice_articolo: string, quantita: integer} | no | Quantità effettivamente arrivate per articolo. Ometti per caricare tutto il residuo. |

**Uscita** (oggetto JSON strutturato)

| Campo | Tipo | Descrizione |
| --- | --- | --- |
| `numero_ordine` | string |  |
| `stato_ordine` | BOZZA | INVIATO | PARZIALE | RICEVUTO | ANNULLATO |  |
| `ordine_completo` | boolean |  |
| `righe_caricate` | lista di {codice_articolo: string, descrizione: string, unita_misura: string, quantita_caricata: integer, quantita_residua: integer, ubicazione: string, giacenza_totale_dopo: integer} |  |

**Esempio di invocazione**

```json
{
  "tool": "registra_carico_merce",
  "arguments": {
    "numero_ordine": "OF-2026-0182"
  }
}
```

Risposta:

```json
{
  "numero_ordine": "OF-2026-0182",
  "stato_ordine": "RICEVUTO",
  "ordine_completo": true,
  "righe_caricate": [
    {
      "codice_articolo": "MT-1PN-C16-VLT",
      "descrizione": "Interruttore magnetotermico 1P+N C16 6kA - Voltaris",
      "unita_misura": "PZ",
      "quantita_caricata": 12,
      "quantita_residua": 0,
      "ubicazione": "A-01-1",
      "giacenza_totale_dopo": 12
    }
  ]
}
```

Esempio di errore di business (il messaggio viene restituito al modello con `isError=true`):

```text
Error executing tool registra_carico_merce: L'ordine OF-2026-0181 è ancora in bozza e non risulta inviato al fornitore: non può ricevere merce.
```

## `registra_rettifica`

**Registra rettifica.** SCRIVE SUI DATI. Corregge la giacenza di un articolo con un movimento di rettifica inventariale (merce danneggiata, differenza di conteggio...). Quantità negativa per ridurre, positiva per aumentare. La giacenza di un'ubicazione non può diventare negativa.

**Annotazioni MCP:** `readOnlyHint=false`, `destructiveHint=true`, `idempotentHint=false`

**Effetti sui dati:** Inserisce un movimento RETTIFICA (origine AGENTE) e modifica `giacenza` dell'ubicazione indicata.

**Parametri di ingresso**

| Parametro | Tipo | Obbligatorio | Descrizione |
| --- | --- | --- | --- |
| `codice_articolo` | string | sì | Codice dell'articolo da rettificare. |
| `quantita` | integer | sì | Variazione con segno: -2 toglie due unità, 5 ne aggiunge cinque. |
| `causale` | string | sì | Motivo della rettifica, es. 'Merce danneggiata'. |
| `ubicazione` | string | no | Ubicazione da rettificare (es. 'A-02-3'); se omessa, quella di prelievo. |

**Uscita** (oggetto JSON strutturato)

| Campo | Tipo | Descrizione |
| --- | --- | --- |
| `codice_articolo` | string |  |
| `descrizione` | string |  |
| `ubicazione` | string |  |
| `quantita_rettifica` | integer |  |
| `giacenza_ubicazione_dopo` | integer |  |
| `giacenza_totale_dopo` | integer |  |
| `stato_scorta` | OK | SOTTO_SCORTA | ESAURITO |  |
| `causale` | string |  |

**Esempio di invocazione**

```json
{
  "tool": "registra_rettifica",
  "arguments": {
    "codice_articolo": "FG16OR16-3G2.5-CVM",
    "quantita": -10,
    "causale": "Merce danneggiata"
  }
}
```

Risposta:

```json
{
  "codice_articolo": "FG16OR16-3G2.5-CVM",
  "descrizione": "Cavo multipolare FG16OR16 0,6/1kV 3G2,5 mm² - Cavimar",
  "ubicazione": "C-02-3",
  "quantita_rettifica": -10,
  "giacenza_ubicazione_dopo": 140,
  "giacenza_totale_dopo": 140,
  "stato_scorta": "OK",
  "causale": "Merce danneggiata"
}
```

## `registra_vendita_banco`

**Registra vendita al banco.** SCRIVE SUI DATI. Registra una vendita al banco: scarica dal magazzino la merce consegnata al cliente, con un movimento di scarico per ubicazione (prima il prelievo, poi la riserva). Tutto o niente: se un articolo non è disponibile nella quantità richiesta non viene scaricato nulla. Non emette fatture né gestisce incassi. La risposta segnala gli articoli rimasti sotto scorta.

**Annotazioni MCP:** `readOnlyHint=false`, `destructiveHint=true`, `idempotentHint=false`

**Effetti sui dati:** Inserisce un movimento SCARICO (origine AGENTE, riferimento `Banco - <cliente>`, causale `Vendita al banco`) per ogni ubicazione di prelievo e riduce `giacenza`. Tutto o niente: se una riga non è coperta non scrive nulla.

**Parametri di ingresso**

| Parametro | Tipo | Obbligatorio | Descrizione |
| --- | --- | --- | --- |
| `righe` | lista di {codice_articolo: string, quantita: integer} | sì | Articoli venduti e quantità, un articolo per riga. |
| `riferimento` | string | no | Cliente o numero di scontrino/bolla, facoltativo (es. 'Rossi', 'scontrino 1234'). |

**Uscita** (oggetto JSON strutturato)

| Campo | Tipo | Descrizione |
| --- | --- | --- |
| `riferimento` | string |  |
| `righe` | lista di {codice_articolo: string, descrizione: string, quantita: integer, unita_misura: string, prelevata_da: string, giacenza_dopo: integer, stato_scorta: OK | SOTTO_SCORTA | ESAURITO} |  |
| `articoli_sotto_scorta` | lista di string | Codici degli articoli che dopo la vendita risultano sotto scorta o esauriti. |

**Esempio di invocazione**

```json
{
  "tool": "registra_vendita_banco",
  "arguments": {
    "righe": [
      {
        "codice_articolo": "MT-1PN-C16-VLT",
        "quantita": 6
      }
    ],
    "riferimento": "Rossi"
  }
}
```

Risposta:

```json
{
  "riferimento": "Banco - Rossi",
  "righe": [
    {
      "codice_articolo": "MT-1PN-C16-VLT",
      "descrizione": "Interruttore magnetotermico 1P+N C16 6kA - Voltaris",
      "quantita": 6,
      "unita_misura": "PZ",
      "prelevata_da": "A-01-1: 6",
      "giacenza_dopo": 6,
      "stato_scorta": "SOTTO_SCORTA"
    }
  ],
  "articoli_sotto_scorta": [
    "MT-1PN-C16-VLT"
  ]
}
```

Esempio di errore di business (il messaggio viene restituito al modello con `isError=true`):

```text
Error executing tool registra_vendita_banco: Di ID-2P-40-030-A-VLT ci sono solo 0 PZ: non si possono vendere 5. Nessuna riga della vendita è stata registrata; vendi al massimo 0 o usa trova_alternative.
```

## Gestione degli errori

Le regole di business sono verificate dal server, non dal modello. Una violazione non interrompe nulla: il tool restituisce un risultato con `isError=true` e un messaggio in italiano che spiega il problema, così l'agente può correggersi o riferirlo all'operatore. Esempio su un ordine in bozza:

```text
Error executing tool registra_carico_merce: L'ordine OF-2026-0181 è ancora in bozza e non risulta inviato al fornitore: non può ricevere merce.
```

Parametri non conformi allo schema (tipo errato, campo mancante) e tool inesistenti sono rifiutati dall'SDK prima di raggiungere il codice del magazzino.
