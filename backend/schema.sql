-- =====================================================================
--  Elettroforniture Sarde S.r.l. - Sistema informativo di magazzino
--  Schema relazionale (SQLite)
-- =====================================================================
PRAGMA foreign_keys = ON;

-- ---------------------------------------------------------------------
-- Anagrafiche
-- ---------------------------------------------------------------------
CREATE TABLE categoria (
    id           INTEGER PRIMARY KEY,
    codice       TEXT    NOT NULL UNIQUE,          -- es. 'PROT', 'CAVI'
    nome         TEXT    NOT NULL,
    descrizione  TEXT
);

CREATE TABLE produttore (
    id      INTEGER PRIMARY KEY,
    sigla   TEXT NOT NULL UNIQUE,                  -- usata nel codice articolo (es. 'VLT')
    nome    TEXT NOT NULL
);

CREATE TABLE fornitore (
    id                 INTEGER PRIMARY KEY,
    ragione_sociale    TEXT    NOT NULL,
    partita_iva        TEXT    NOT NULL UNIQUE,    -- fittizia (checksum volutamente non valido)
    email              TEXT    NOT NULL,
    telefono           TEXT,
    citta              TEXT,
    lead_time_giorni   INTEGER NOT NULL CHECK (lead_time_giorni > 0)
);

CREATE TABLE articolo (
    codice              TEXT    PRIMARY KEY,       -- es. 'MT-2P-C16-VLT'
    descrizione         TEXT    NOT NULL,
    categoria_id        INTEGER NOT NULL REFERENCES categoria(id),
    produttore_id       INTEGER NOT NULL REFERENCES produttore(id),
    fornitore_id        INTEGER NOT NULL REFERENCES fornitore(id),  -- fornitore abituale
    unita_misura        TEXT    NOT NULL CHECK (unita_misura IN ('PZ', 'M', 'CF')),
    prezzo_acquisto     REAL    NOT NULL CHECK (prezzo_acquisto >= 0),  -- EUR per unita di misura
    scorta_minima       INTEGER NOT NULL CHECK (scorta_minima >= 0),
    lotto_riordino      INTEGER NOT NULL CHECK (lotto_riordino > 0),   -- multiplo d'ordine
    gruppo_equivalenza  TEXT,                       -- articoli con stesso gruppo sono intercambiabili
    attivo              INTEGER NOT NULL DEFAULT 1 CHECK (attivo IN (0, 1))
);
CREATE INDEX idx_articolo_categoria   ON articolo(categoria_id);
CREATE INDEX idx_articolo_equivalenza ON articolo(gruppo_equivalenza);

CREATE TABLE ubicazione (
    codice    TEXT PRIMARY KEY,                    -- es. 'B-03-2' = zona B, scaffale 03, ripiano 2
    zona      TEXT NOT NULL,
    scaffale  INTEGER NOT NULL,
    ripiano   INTEGER NOT NULL,
    descrizione TEXT
);

-- ---------------------------------------------------------------------
-- Stato del magazzino
-- ---------------------------------------------------------------------
CREATE TABLE giacenza (
    articolo_codice    TEXT    NOT NULL REFERENCES articolo(codice),
    ubicazione_codice  TEXT    NOT NULL REFERENCES ubicazione(codice),
    quantita           INTEGER NOT NULL CHECK (quantita >= 0),
    PRIMARY KEY (articolo_codice, ubicazione_codice)
);

CREATE TABLE movimento_magazzino (
    id                 INTEGER PRIMARY KEY,
    data_ora           TEXT    NOT NULL,            -- ISO 8601
    tipo               TEXT    NOT NULL CHECK (tipo IN ('CARICO', 'SCARICO', 'RETTIFICA', 'TRASFERIMENTO')),
    articolo_codice    TEXT    NOT NULL REFERENCES articolo(codice),
    ubicazione_codice  TEXT    NOT NULL REFERENCES ubicazione(codice),
    quantita           INTEGER NOT NULL CHECK (quantita <> 0),  -- con segno: + entrata, - uscita
    riferimento        TEXT,                        -- es. numero ordine fornitore, DDT, 'Banco'
    causale            TEXT,
    operatore          TEXT    NOT NULL,
    origine            TEXT    NOT NULL DEFAULT 'OPERATORE'
                               CHECK (origine IN ('SEED', 'OPERATORE', 'AGENTE'))
);
CREATE INDEX idx_mov_articolo ON movimento_magazzino(articolo_codice, data_ora);

-- ---------------------------------------------------------------------
-- Approvvigionamento
-- ---------------------------------------------------------------------
CREATE TABLE ordine_fornitore (
    id                       INTEGER PRIMARY KEY,
    numero                   TEXT    NOT NULL UNIQUE,   -- es. 'OF-2026-0042'
    fornitore_id             INTEGER NOT NULL REFERENCES fornitore(id),
    data_emissione           TEXT    NOT NULL,
    data_consegna_prevista   TEXT    NOT NULL,
    stato                    TEXT    NOT NULL
                             CHECK (stato IN ('BOZZA', 'INVIATO', 'PARZIALE', 'RICEVUTO', 'ANNULLATO')),
    note                     TEXT,
    origine                  TEXT    NOT NULL DEFAULT 'OPERATORE'
                             CHECK (origine IN ('SEED', 'OPERATORE', 'AGENTE'))
);

CREATE TABLE riga_ordine_fornitore (
    id                  INTEGER PRIMARY KEY,
    ordine_id           INTEGER NOT NULL REFERENCES ordine_fornitore(id) ON DELETE CASCADE,
    articolo_codice     TEXT    NOT NULL REFERENCES articolo(codice),
    quantita_ordinata   INTEGER NOT NULL CHECK (quantita_ordinata > 0),
    quantita_ricevuta   INTEGER NOT NULL DEFAULT 0 CHECK (quantita_ricevuta >= 0),
    prezzo_unitario     REAL    NOT NULL CHECK (prezzo_unitario >= 0),
    UNIQUE (ordine_id, articolo_codice),
    CHECK (quantita_ricevuta <= quantita_ordinata)
);

-- ---------------------------------------------------------------------
-- Viste di supporto (usate dai tool del server MCP)
-- ---------------------------------------------------------------------

-- Giacenza totale per articolo (somma sulle ubicazioni)
CREATE VIEW v_giacenza_totale AS
SELECT a.codice AS articolo_codice,
       COALESCE(SUM(g.quantita), 0) AS quantita
FROM articolo a
LEFT JOIN giacenza g ON g.articolo_codice = a.codice
GROUP BY a.codice;

-- Merce ordinata ai fornitori e non ancora arrivata
CREATE VIEW v_quantita_in_arrivo AS
SELECT r.articolo_codice,
       SUM(r.quantita_ordinata - r.quantita_ricevuta) AS quantita
FROM riga_ordine_fornitore r
JOIN ordine_fornitore o ON o.id = r.ordine_id
WHERE o.stato IN ('INVIATO', 'PARZIALE')
GROUP BY r.articolo_codice;

-- Situazione scorte: giacenza, in arrivo e confronto con la scorta minima
CREATE VIEW v_situazione_scorte AS
SELECT a.codice,
       a.descrizione,
       a.unita_misura,
       a.scorta_minima,
       a.lotto_riordino,
       a.fornitore_id,
       gt.quantita                 AS giacenza,
       COALESCE(ia.quantita, 0)    AS in_arrivo,
       CASE
           WHEN gt.quantita = 0 THEN 'ESAURITO'
           WHEN gt.quantita < a.scorta_minima THEN 'SOTTO_SCORTA'
           ELSE 'OK'
       END AS stato_scorta
FROM articolo a
JOIN v_giacenza_totale gt     ON gt.articolo_codice = a.codice
LEFT JOIN v_quantita_in_arrivo ia ON ia.articolo_codice = a.codice
WHERE a.attivo = 1;
