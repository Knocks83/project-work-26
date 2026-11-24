"""Logica di business del magazzino, indipendente dal protocollo MCP.

`MagazzinoService` implementa le operazioni che il server MCP espone come tool.
Le regole (lotti di riordino, giacenze non negative, stati degli ordini...) vivono qui e nel
database, mai nel modello linguistico: a ogni violazione il servizio solleva `ErroreMagazzino`
con un messaggio in italiano che l'agente può leggere e riferire all'operatore.
"""
from __future__ import annotations

import math
import os
import re
import sqlite3
from contextlib import contextmanager
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Iterator, Optional

from backend.db import connect, db_path
from mcp_server.modelli import (Alternativa, ArticoloDaRiordinare, ArticoloTrovato, Disponibilita,
                                ElencoOrdini, Giacenza, GruppoFornitore, Ordine, OrdineInArrivo,
                                RigaCaricata, RigaOrdine, RigaRichiesta, RisultatoAlternative,
                                RigaVenduta, RisultatoCarico, RisultatoRettifica, RisultatoRicerca,
                                RiepilogoSottoScorta, RisultatoVendita, UbicazioneGiacenza)

OPERATORE_AGENTE = "Agente AI"
ORIGINE_AGENTE = "AGENTE"
ZONA_RISERVA = "R"
MAX_RISULTATI_RICERCA = 50


LIMITE_SOTTO_SCORTA = 20        # articoli mostrati da articoli_sotto_scorta se non si chiede altro
MAX_LIMITE_SOTTO_SCORTA = 60


class ErroreMagazzino(Exception):
    """Violazione di una regola di business o richiesta non valida: il messaggio è per l'agente."""


PAROLE_VUOTE = {"di", "da", "il", "lo", "la", "un", "una", "per", "con", "e", "a", "tipo", "modello"}


def _parole_di_ricerca(testo: Optional[str]) -> tuple[list[str], Optional[str]]:
    """Divide il testo in parole utili. "curva C" non compare nelle descrizioni come tale (c'è "C16"):
    la lettera della curva viene tolta e usata per costruire le varianti dei valori in ampere."""
    testo = re.sub(r"(?<=\d)\s+(?=[aA]\b)", "", testo or "")      # '16 A' -> '16A'
    parole = [p for p in testo.split() if p.lower() not in PAROLE_VUOTE]
    curva = None
    minuscole = [p.lower() for p in parole]
    if "curva" in minuscole:
        i = minuscole.index("curva")
        if i + 1 < len(parole) and re.fullmatch(r"[A-Da-d]", parole[i + 1]):
            curva = parole[i + 1].upper()
            del parole[i:i + 2]
        else:
            del parole[i]
    return parole, curva


def _quantita_suggerita(giacenza: int, in_arrivo: int, scorta_minima: int, lotto: int) -> int:
    """Quantità che riporta la posizione (giacenza + in arrivo) a circa il doppio della scorta minima,
    arrotondata per eccesso a un multiplo del lotto di riordino."""
    necessario = 2 * scorta_minima - (giacenza + in_arrivo)
    return max(1, math.ceil(max(necessario, 1) / lotto)) * lotto


def _varianti_parola(parola: str, curva: Optional[str] = None) -> list[str]:
    """Scritture equivalenti di una parola cercata: '2.5' = '2,5'; '3x2,5' = '3G2,5' (cavi con terra);
    '16A' = 'C16' (i magnetotermici riportano curva e corrente insieme)."""
    varianti = {parola, parola.replace(".", ","), re.sub(r"(?<=\d)[xX](?=\d)", "G", parola.replace(".", ","))}
    corrente = re.fullmatch(r"(\d+)\s*[aA]", parola)
    if corrente:
        for lettera in ([curva] if curva else ["B", "C", "D"]):
            varianti.add(f"{lettera}{corrente.group(1)} ")
    return sorted(varianti)


class MagazzinoService:
    def __init__(self, db_file: Optional[Path] = None, oggi: Optional[date] = None):
        self._db_file = db_file
        self._oggi = oggi

    # ------------------------------------------------------------------ infrastruttura
    @contextmanager
    def _transazione(self) -> Iterator[sqlite3.Connection]:
        """Connessione con transazione esplicita: commit se tutto va bene, altrimenti rollback."""
        conn = connect(self._db_file or db_path())
        conn.isolation_level = None  # gestiamo noi BEGIN/COMMIT
        try:
            conn.execute("BEGIN IMMEDIATE")
            try:
                yield conn
            except BaseException:
                conn.execute("ROLLBACK")
                raise
            else:
                conn.execute("COMMIT")
        finally:
            conn.close()

    @contextmanager
    def _lettura(self) -> Iterator[sqlite3.Connection]:
        conn = connect(self._db_file or db_path())
        try:
            yield conn
        finally:
            conn.close()

    def oggi(self) -> date:
        """Data corrente: parametro, variabile MAGAZZINO_OGGI oppure orologio reale.

        Non dipende dalla data in cui è stato generato il database: gli ordini creati e i movimenti
        registrati portano sempre la data vera (salvo la data fissata per i test e gli scenari).
        """
        if self._oggi:
            return self._oggi
        if os.environ.get("MAGAZZINO_OGGI"):
            return date.fromisoformat(os.environ["MAGAZZINO_OGGI"])
        return date.today()

    def _adesso(self) -> str:
        return datetime.combine(self.oggi(), datetime.now().time()).isoformat(timespec="seconds")

    # ------------------------------------------------------------------ ricerche di supporto
    @staticmethod
    def _articolo(conn: sqlite3.Connection, codice: str) -> sqlite3.Row:
        codice = (codice or "").strip()
        riga = conn.execute("SELECT * FROM articolo WHERE UPPER(codice) = UPPER(?)", (codice,)).fetchone()
        if riga:
            return riga
        simili = [r[0] for r in conn.execute(
            "SELECT codice FROM articolo WHERE codice LIKE ? ORDER BY codice LIMIT 5", (f"%{codice}%",))] if codice else []
        msg = f"Articolo '{codice}' non trovato."
        if simili:
            msg += " Codici simili: " + ", ".join(simili) + "."
        raise ErroreMagazzino(msg + " Usa cerca_articoli per trovare il codice corretto.")

    @staticmethod
    def _fornitore(conn: sqlite3.Connection, testo: str) -> sqlite3.Row:
        testo = (testo or "").strip()
        trovati = conn.execute(
            "SELECT * FROM fornitore WHERE ragione_sociale LIKE ? ORDER BY ragione_sociale", (f"%{testo}%",)).fetchall()
        if len(trovati) == 1:
            return trovati[0]
        elenco = ", ".join(r["ragione_sociale"] for r in (trovati or conn.execute(
            "SELECT * FROM fornitore ORDER BY ragione_sociale").fetchall()))
        if not trovati:
            raise ErroreMagazzino(f"Nessun fornitore corrisponde a '{testo}'. Fornitori disponibili: {elenco}.")
        raise ErroreMagazzino(f"'{testo}' corrisponde a più fornitori: {elenco}. Indica il nome in modo più preciso.")

    @staticmethod
    def _ordine_row(conn: sqlite3.Connection, numero: str) -> sqlite3.Row:
        numero = (numero or "").strip()
        riga = conn.execute("SELECT * FROM ordine_fornitore WHERE UPPER(numero) = UPPER(?)", (numero,)).fetchone()
        if not riga:
            raise ErroreMagazzino(f"Ordine '{numero}' non trovato. Usa ordini_fornitore_aperti per vedere i numeri validi.")
        return riga

    @staticmethod
    def _giacenza_totale(conn: sqlite3.Connection, codice: str) -> int:
        return conn.execute("SELECT quantita FROM v_giacenza_totale WHERE articolo_codice = ?", (codice,)).fetchone()[0]

    @staticmethod
    def _ubicazione_principale(conn: sqlite3.Connection, codice: str) -> str:
        """Ubicazione di prelievo: quella fuori dalla zona di riserva (dove entra la merce nuova)."""
        riga = conn.execute(
            "SELECT g.ubicazione_codice FROM giacenza g JOIN ubicazione u ON u.codice = g.ubicazione_codice "
            "WHERE g.articolo_codice = ? ORDER BY (u.zona = ?), g.ubicazione_codice LIMIT 1",
            (codice, ZONA_RISERVA)).fetchone()
        if not riga:
            raise ErroreMagazzino(f"L'articolo {codice} non ha alcuna ubicazione assegnata.")
        return riga[0]

    @staticmethod
    def _stato_scorta(conn: sqlite3.Connection, codice: str) -> str:
        return conn.execute("SELECT stato_scorta FROM v_situazione_scorte WHERE codice = ?", (codice,)).fetchone()[0]

    @staticmethod
    def _carica_giacenza(conn: sqlite3.Connection, codice: str, ubicazione: str, delta: int) -> int:
        """Somma `delta` alla giacenza dell'ubicazione (creandola se serve) e restituisce il nuovo valore."""
        # prima UPDATE, poi eventuale INSERT: un INSERT con quantità negativa violerebbe il CHECK
        # del database prima ancora di arrivare alla clausola ON CONFLICT
        aggiornate = conn.execute(
            "UPDATE giacenza SET quantita = quantita + ? WHERE articolo_codice = ? AND ubicazione_codice = ?",
            (delta, codice, ubicazione)).rowcount
        if not aggiornate:
            conn.execute("INSERT INTO giacenza (articolo_codice, ubicazione_codice, quantita) VALUES (?,?,?)",
                         (codice, ubicazione, delta))
        return conn.execute("SELECT quantita FROM giacenza WHERE articolo_codice = ? AND ubicazione_codice = ?",
                            (codice, ubicazione)).fetchone()[0]

    def _in_ritardo(self, stato: str, data_prevista: str) -> bool:
        return stato in ("INVIATO", "PARZIALE") and date.fromisoformat(data_prevista) < self.oggi()

    def _ordini_in_arrivo(self, conn: sqlite3.Connection, codice: str) -> list[OrdineInArrivo]:
        righe = conn.execute(
            "SELECT o.numero, f.ragione_sociale, o.stato, o.data_consegna_prevista, "
            "       r.quantita_ordinata - r.quantita_ricevuta AS residua "
            "FROM riga_ordine_fornitore r JOIN ordine_fornitore o ON o.id = r.ordine_id "
            "JOIN fornitore f ON f.id = o.fornitore_id "
            "WHERE r.articolo_codice = ? AND o.stato IN ('INVIATO','PARZIALE') "
            "  AND r.quantita_ordinata > r.quantita_ricevuta ORDER BY o.data_consegna_prevista",
            (codice,)).fetchall()
        return [OrdineInArrivo(numero=r["numero"], fornitore=r["ragione_sociale"], stato=r["stato"],
                               quantita_residua=r["residua"], data_consegna_prevista=r["data_consegna_prevista"],
                               in_ritardo=self._in_ritardo(r["stato"], r["data_consegna_prevista"]))
                for r in righe]

    def _ordine_completo(self, conn: sqlite3.Connection, ordine: sqlite3.Row) -> Ordine:
        righe = conn.execute(
            "SELECT r.*, a.descrizione, a.unita_misura FROM riga_ordine_fornitore r "
            "JOIN articolo a ON a.codice = r.articolo_codice WHERE r.ordine_id = ? ORDER BY r.id", (ordine["id"],)).fetchall()
        fornitore = conn.execute("SELECT ragione_sociale FROM fornitore WHERE id = ?", (ordine["fornitore_id"],)).fetchone()[0]
        return Ordine(
            numero=ordine["numero"], fornitore=fornitore, data_emissione=ordine["data_emissione"],
            data_consegna_prevista=ordine["data_consegna_prevista"], stato=ordine["stato"],
            in_ritardo=self._in_ritardo(ordine["stato"], ordine["data_consegna_prevista"]),
            note=ordine["note"], origine=ordine["origine"],
            righe=[RigaOrdine(codice_articolo=r["articolo_codice"], descrizione=r["descrizione"],
                              unita_misura=r["unita_misura"], quantita_ordinata=r["quantita_ordinata"],
                              quantita_ricevuta=r["quantita_ricevuta"], prezzo_unitario=r["prezzo_unitario"])
                   for r in righe])

    # ------------------------------------------------------------------ 1. cerca_articoli
    def cerca_articoli(self, testo: str, categoria: Optional[str] = None, solo_disponibili: bool = False,
                       limite: int = 10) -> RisultatoRicerca:
        parole, curva = _parole_di_ricerca(testo)
        if not parole and not categoria:
            raise ErroreMagazzino("Indica almeno una parola da cercare (es. 'magnetotermico 16A') o una categoria.")
        limite = max(1, min(int(limite), MAX_RISULTATI_RICERCA))

        condizioni, parametri = [], []
        for parola in parole:
            varianti = _varianti_parola(parola, curva)
            condizioni.append("(" + " OR ".join("(s.descrizione LIKE ? OR s.codice LIKE ?)" for _ in varianti) + ")")
            for v in varianti:
                parametri += [f"%{v}%", f"%{v}%"]
        if categoria:
            condizioni.append("(c.codice = UPPER(?) OR c.nome LIKE ?)")
            parametri += [categoria.strip(), f"%{categoria.strip()}%"]
        if solo_disponibili:
            condizioni.append("s.giacenza > 0")
        dove = " AND ".join(condizioni)

        with self._lettura() as conn:
            base = ("FROM v_situazione_scorte s JOIN articolo a ON a.codice = s.codice "
                    f"JOIN categoria c ON c.id = a.categoria_id WHERE {dove}")
            totale = conn.execute(f"SELECT COUNT(*) {base}", parametri).fetchone()[0]
            righe = conn.execute(
                f"SELECT s.codice, s.descrizione, c.nome AS categoria, s.unita_misura, s.giacenza, s.stato_scorta "
                f"{base} ORDER BY s.codice LIMIT ?", parametri + [limite]).fetchall()

        suggerimento = None
        if totale == 0:
            suggerimento = ("Nessun articolo trovato. Prova con meno parole o con altri termini "
                            "(es. solo il tipo di prodotto e la taglia).")
        elif totale > len(righe):
            suggerimento = f"Ci sono altri {totale - len(righe)} risultati: aggiungi parole alla ricerca per restringere."
        return RisultatoRicerca(
            totale_trovati=totale, mostrati=len(righe), suggerimento=suggerimento,
            articoli=[ArticoloTrovato(codice=r["codice"], descrizione=r["descrizione"], categoria=r["categoria"],
                                      unita_misura=r["unita_misura"], giacenza=r["giacenza"],
                                      stato_scorta=r["stato_scorta"]) for r in righe])

    # ------------------------------------------------------------------ 2. verifica_giacenza
    def verifica_giacenza(self, codice_articolo: str, quantita_richiesta: Optional[int] = None) -> Giacenza:
        if quantita_richiesta is not None and quantita_richiesta <= 0:
            raise ErroreMagazzino("La quantità richiesta deve essere maggiore di zero.")
        with self._lettura() as conn:
            art = self._articolo(conn, codice_articolo)
            codice = art["codice"]
            ubicazioni = conn.execute(
                "SELECT ubicazione_codice, quantita FROM giacenza WHERE articolo_codice = ? AND quantita > 0 "
                "ORDER BY ubicazione_codice", (codice,)).fetchall()
            totale = self._giacenza_totale(conn, codice)
            arrivi = self._ordini_in_arrivo(conn, codice)
            richiesta = None
            if quantita_richiesta is not None:
                mancante = max(0, quantita_richiesta - totale)
                richiesta = Disponibilita(quantita_richiesta=quantita_richiesta, disponibile=mancante == 0, mancante=mancante)
            in_arrivo = sum(a.quantita_residua for a in arrivi)
            fornitore = conn.execute("SELECT ragione_sociale FROM fornitore WHERE id = ?", (art["fornitore_id"],)).fetchone()[0]
            return Giacenza(
                codice=codice, descrizione=art["descrizione"], unita_misura=art["unita_misura"],
                giacenza_totale=totale,
                ubicazioni=[UbicazioneGiacenza(ubicazione=u["ubicazione_codice"], quantita=u["quantita"]) for u in ubicazioni],
                scorta_minima=art["scorta_minima"], stato_scorta=self._stato_scorta(conn, codice),
                in_arrivo_totale=in_arrivo, ordini_in_arrivo=arrivi, richiesta=richiesta,
                fornitore_abituale=fornitore, lotto_riordino=art["lotto_riordino"],
                quantita_suggerita=(_quantita_suggerita(totale, in_arrivo, art["scorta_minima"], art["lotto_riordino"])
                                    if totale + in_arrivo < art["scorta_minima"] else None))

    # ------------------------------------------------------------------ 3. trova_alternative
    def trova_alternative(self, codice_articolo: str, quantita: Optional[int] = None) -> RisultatoAlternative:
        if quantita is not None and quantita <= 0:
            raise ErroreMagazzino("La quantità deve essere maggiore di zero.")
        with self._lettura() as conn:
            art = self._articolo(conn, codice_articolo)
            codice = art["codice"]
            giacenza = self._giacenza_totale(conn, codice)
            if not art["gruppo_equivalenza"]:
                return RisultatoAlternative(articolo=codice, giacenza_articolo=giacenza, alternative=[],
                                            nota="L'articolo non ha equivalenti tecnici nel catalogo.")
            righe = conn.execute(
                "SELECT a.codice, a.descrizione, p.nome AS produttore, a.unita_misura, a.prezzo_acquisto, "
                "       s.giacenza, s.in_arrivo FROM articolo a JOIN produttore p ON p.id = a.produttore_id "
                "JOIN v_situazione_scorte s ON s.codice = a.codice "
                "WHERE a.gruppo_equivalenza = ? AND a.codice <> ? ORDER BY s.giacenza DESC, a.codice",
                (art["gruppo_equivalenza"], codice)).fetchall()
            alternative = [Alternativa(
                codice=r["codice"], descrizione=r["descrizione"], produttore=r["produttore"],
                unita_misura=r["unita_misura"], giacenza=r["giacenza"], in_arrivo=r["in_arrivo"],
                prezzo_acquisto=r["prezzo_acquisto"],
                copre_richiesta=None if quantita is None else r["giacenza"] >= quantita) for r in righe]
            if not alternative:
                nota = "Non esistono altri articoli equivalenti nel catalogo."
            elif not any(a.giacenza > 0 for a in alternative):
                nota = "Gli equivalenti sono tutti esauriti" + (
                    "; qualcuno è in arrivo." if any(a.in_arrivo > 0 for a in alternative) else ".")
            elif quantita is not None and not any(a.copre_richiesta for a in alternative):
                nota = f"Nessun equivalente copre da solo {quantita}: si può completare con più articoli."
            else:
                nota = "Equivalenti tecnici disponibili, ordinati per giacenza."
            return RisultatoAlternative(articolo=codice, giacenza_articolo=giacenza, alternative=alternative, nota=nota)

    # ------------------------------------------------------------------ 4. articoli_sotto_scorta
    def articoli_sotto_scorta(self, fornitore: Optional[str] = None, categoria: Optional[str] = None,
                              includi_coperti_da_ordini: bool = False,
                              codice_articolo: Optional[str] = None,
                              limite: int = LIMITE_SOTTO_SCORTA) -> RiepilogoSottoScorta:
        limite = max(1, min(int(limite), MAX_LIMITE_SOTTO_SCORTA))
        condizioni, parametri = ["s.giacenza < s.scorta_minima"], []
        if not includi_coperti_da_ordini:
            condizioni.append("s.giacenza + s.in_arrivo < s.scorta_minima")
        with self._lettura() as conn:
            if codice_articolo:
                condizioni.append("s.codice = ?")
                parametri.append(self._articolo(conn, codice_articolo)["codice"])
            if fornitore:
                condizioni.append("a.fornitore_id = ?")
                parametri.append(self._fornitore(conn, fornitore)["id"])
            if categoria:
                condizioni.append("(c.codice = UPPER(?) OR c.nome LIKE ?)")
                parametri += [categoria.strip(), f"%{categoria.strip()}%"]
            righe = conn.execute(
                "SELECT s.*, f.ragione_sociale, f.lead_time_giorni FROM v_situazione_scorte s "
                "JOIN articolo a ON a.codice = s.codice JOIN categoria c ON c.id = a.categoria_id "
                "JOIN fornitore f ON f.id = a.fornitore_id WHERE " + " AND ".join(condizioni) +
                " ORDER BY (s.giacenza = 0) DESC, CAST(s.giacenza + s.in_arrivo AS REAL) / s.scorta_minima, s.codice",
                parametri).fetchall()

        # i più urgenti per primi (esauriti, poi i meno coperti); oltre il limite l'elenco si accorcia
        totale, righe = len(righe), righe[:limite]
        gruppi: dict[str, GruppoFornitore] = {}
        for r in righe:
            suggerita = _quantita_suggerita(r["giacenza"], r["in_arrivo"], r["scorta_minima"], r["lotto_riordino"])
            gruppo = gruppi.setdefault(r["ragione_sociale"], GruppoFornitore(
                fornitore=r["ragione_sociale"], lead_time_giorni=r["lead_time_giorni"], articoli=[]))
            gruppo.articoli.append(ArticoloDaRiordinare(
                codice=r["codice"], descrizione=r["descrizione"], unita_misura=r["unita_misura"],
                giacenza=r["giacenza"], scorta_minima=r["scorta_minima"], in_arrivo=r["in_arrivo"] or None,
                quantita_suggerita=suggerita))
        nota = None
        if totale > len(righe):
            nota = (f"Mostrati i {len(righe)} più urgenti su {totale}: restringi con fornitore, categoria o "
                    f"codice_articolo, oppure aumenta limite (massimo {MAX_LIMITE_SOTTO_SCORTA}).")
        return RiepilogoSottoScorta(totale_articoli=totale, mostrati=len(righe), nota=nota,
                                    per_fornitore=sorted(gruppi.values(), key=lambda g: g.fornitore))

    # ------------------------------------------------------------------ 5. ordini_fornitore_aperti
    def ordini_fornitore_aperti(self, fornitore: Optional[str] = None, solo_in_ritardo: bool = False) -> ElencoOrdini:
        with self._lettura() as conn:
            condizioni, parametri = ["o.stato IN ('BOZZA','INVIATO','PARZIALE')"], []
            if fornitore:
                condizioni.append("o.fornitore_id = ?")
                parametri.append(self._fornitore(conn, fornitore)["id"])
            ordini = conn.execute(
                "SELECT o.* FROM ordine_fornitore o WHERE " + " AND ".join(condizioni) +
                " ORDER BY o.data_consegna_prevista, o.numero", parametri).fetchall()
            risultato = [self._ordine_completo(conn, o) for o in ordini]
        if solo_in_ritardo:
            risultato = [o for o in risultato if o.in_ritardo]
        # prima gli ordini in ritardo, poi per data di consegna prevista
        risultato.sort(key=lambda o: (not o.in_ritardo, o.data_consegna_prevista, o.numero))
        return ElencoOrdini(totale=len(risultato), ordini=risultato)

    # ------------------------------------------------------------------ 6. crea_ordine_fornitore
    def crea_ordine_fornitore(self, fornitore: str, righe: list[RigaRichiesta], note: Optional[str] = None,
                              stato: str = "INVIATO") -> Ordine:
        if stato not in ("BOZZA", "INVIATO"):
            raise ErroreMagazzino("Lo stato di un nuovo ordine può essere solo BOZZA o INVIATO.")
        if not righe:
            raise ErroreMagazzino("L'ordine deve contenere almeno una riga.")
        with self._transazione() as conn:
            forn = self._fornitore(conn, fornitore)
            visti: set[str] = set()
            righe_valide = []
            for riga in righe:
                art = self._articolo(conn, riga.codice_articolo)
                codice = art["codice"]
                if codice in visti:
                    raise ErroreMagazzino(f"L'articolo {codice} compare più volte: indicalo una sola volta con la quantità totale.")
                visti.add(codice)
                if not art["attivo"]:
                    raise ErroreMagazzino(f"L'articolo {codice} non è più a catalogo.")
                if art["fornitore_id"] != forn["id"]:
                    abituale = conn.execute("SELECT ragione_sociale FROM fornitore WHERE id = ?", (art["fornitore_id"],)).fetchone()[0]
                    raise ErroreMagazzino(f"L'articolo {codice} è fornito da {abituale}, non da {forn['ragione_sociale']}.")
                if riga.quantita <= 0:
                    raise ErroreMagazzino(f"La quantità per {codice} deve essere maggiore di zero.")
                lotto = art["lotto_riordino"]
                if riga.quantita % lotto:
                    arrotondata = math.ceil(riga.quantita / lotto) * lotto
                    raise ErroreMagazzino(
                        f"La quantità per {codice} deve essere un multiplo del lotto di riordino ({lotto} {art['unita_misura']}). "
                        f"Con {riga.quantita} non è valida: prova con {arrotondata}.")
                righe_valide.append((codice, riga.quantita, art["prezzo_acquisto"]))

            oggi = self.oggi()
            prefisso = f"OF-{oggi.year}-"
            ultimo = conn.execute("SELECT MAX(numero) FROM ordine_fornitore WHERE numero LIKE ?", (prefisso + "%",)).fetchone()[0]
            numero = f"{prefisso}{(int(ultimo.rsplit('-', 1)[1]) + 1) if ultimo else 1:04d}"
            prevista = oggi + timedelta(days=forn["lead_time_giorni"])
            cur = conn.execute(
                "INSERT INTO ordine_fornitore (numero, fornitore_id, data_emissione, data_consegna_prevista, stato, note, origine) "
                "VALUES (?,?,?,?,?,?,?)",
                (numero, forn["id"], oggi.isoformat(), prevista.isoformat(), stato, (note or "").strip() or None, ORIGINE_AGENTE))
            conn.executemany(
                "INSERT INTO riga_ordine_fornitore (ordine_id, articolo_codice, quantita_ordinata, quantita_ricevuta, prezzo_unitario) "
                "VALUES (?,?,?,0,?)", [(cur.lastrowid, c, q, p) for c, q, p in righe_valide])
            return self._ordine_completo(conn, self._ordine_row(conn, numero))

    # ------------------------------------------------------------------ 7. registra_carico_merce
    def registra_carico_merce(self, numero_ordine: str, righe: Optional[list[RigaRichiesta]] = None) -> RisultatoCarico:
        with self._transazione() as conn:
            ordine = self._ordine_row(conn, numero_ordine)
            numero = ordine["numero"]
            if ordine["stato"] == "BOZZA":
                raise ErroreMagazzino(f"L'ordine {numero} è ancora in bozza e non risulta inviato al fornitore: non può ricevere merce.")
            if ordine["stato"] == "RICEVUTO":
                raise ErroreMagazzino(f"L'ordine {numero} risulta già ricevuto completamente.")
            if ordine["stato"] == "ANNULLATO":
                raise ErroreMagazzino(f"L'ordine {numero} è annullato: non può ricevere merce.")

            residui = {r["articolo_codice"]: (r["id"], r["quantita_ordinata"] - r["quantita_ricevuta"])
                       for r in conn.execute("SELECT * FROM riga_ordine_fornitore WHERE ordine_id = ?", (ordine["id"],))}
            if righe is None:
                da_caricare = [(c, q) for c, (_, q) in residui.items() if q > 0]
            else:
                if not righe:
                    raise ErroreMagazzino("L'elenco delle righe è vuoto: ometti il parametro per caricare tutto il residuo.")
                da_caricare, visti = [], set()
                for riga in righe:
                    codice = self._articolo(conn, riga.codice_articolo)["codice"]
                    if codice in visti:
                        raise ErroreMagazzino(f"L'articolo {codice} compare più volte nel carico.")
                    visti.add(codice)
                    if codice not in residui:
                        raise ErroreMagazzino(f"L'articolo {codice} non fa parte dell'ordine {numero}.")
                    if riga.quantita <= 0:
                        raise ErroreMagazzino(f"La quantità per {codice} deve essere maggiore di zero.")
                    if riga.quantita > residui[codice][1]:
                        raise ErroreMagazzino(
                            f"Per {codice} restano da ricevere {residui[codice][1]}: non si può caricare {riga.quantita}.")
                    da_caricare.append((codice, riga.quantita))
            if not da_caricare:
                raise ErroreMagazzino(f"Sull'ordine {numero} non resta nulla da ricevere.")

            adesso, caricate = self._adesso(), []
            for codice, quantita in da_caricare:
                art = self._articolo(conn, codice)
                ubicazione = self._ubicazione_principale(conn, codice)
                conn.execute(
                    "INSERT INTO movimento_magazzino (data_ora, tipo, articolo_codice, ubicazione_codice, quantita, "
                    "riferimento, causale, operatore, origine) VALUES (?,?,?,?,?,?,?,?,?)",
                    (adesso, "CARICO", codice, ubicazione, quantita, numero, "Ricevimento merce da fornitore",
                     OPERATORE_AGENTE, ORIGINE_AGENTE))
                self._carica_giacenza(conn, codice, ubicazione, quantita)
                conn.execute("UPDATE riga_ordine_fornitore SET quantita_ricevuta = quantita_ricevuta + ? WHERE id = ?",
                             (quantita, residui[codice][0]))
                caricate.append(RigaCaricata(
                    codice_articolo=codice, descrizione=art["descrizione"], unita_misura=art["unita_misura"],
                    quantita_caricata=quantita, quantita_residua=residui[codice][1] - quantita, ubicazione=ubicazione,
                    giacenza_totale_dopo=self._giacenza_totale(conn, codice)))

            aperte = conn.execute("SELECT COUNT(*) FROM riga_ordine_fornitore WHERE ordine_id = ? "
                                  "AND quantita_ricevuta < quantita_ordinata", (ordine["id"],)).fetchone()[0]
            nuovo_stato = "PARZIALE" if aperte else "RICEVUTO"
            conn.execute("UPDATE ordine_fornitore SET stato = ? WHERE id = ?", (nuovo_stato, ordine["id"]))
            return RisultatoCarico(numero_ordine=numero, stato_ordine=nuovo_stato, ordine_completo=not aperte,
                                   righe_caricate=caricate)

    # ------------------------------------------------------------------ 9. registra_vendita_banco
    def registra_vendita_banco(self, righe: list[RigaRichiesta], riferimento: Optional[str] = None) -> RisultatoVendita:
        """Scarica la merce venduta al banco: movimenti SCARICO, tutto o niente."""
        if not righe:
            raise ErroreMagazzino("La vendita deve contenere almeno una riga.")
        riferimento = (riferimento or "").strip()[:60]
        etichetta = f"Banco - {riferimento}" if riferimento else "Banco"
        with self._transazione() as conn:
            visti: set[str] = set()
            richieste = []
            for riga in righe:
                art = self._articolo(conn, riga.codice_articolo)
                codice = art["codice"]
                if codice in visti:
                    raise ErroreMagazzino(f"L'articolo {codice} compare più volte: indicalo una sola volta con la quantità totale.")
                visti.add(codice)
                if riga.quantita <= 0:
                    raise ErroreMagazzino(f"La quantità venduta per {codice} deve essere maggiore di zero.")
                richieste.append((art, riga.quantita))
            # prima si controlla tutto: se una riga non è coperta, non si scarica nulla
            for art, quantita in richieste:
                disponibile = self._giacenza_totale(conn, art["codice"])
                if disponibile < quantita:
                    raise ErroreMagazzino(
                        f"Di {art['codice']} ci sono solo {disponibile} {art['unita_misura']}: non si possono vendere {quantita}. "
                        f"Nessuna riga della vendita è stata registrata; vendi al massimo {disponibile} o usa trova_alternative.")
            adesso = self._adesso()
            risultati, sotto = [], []
            for art, quantita in richieste:
                codice, residuo, prelievi = art["codice"], quantita, []
                ubicazioni = conn.execute(
                    "SELECT g.ubicazione_codice, g.quantita FROM giacenza g JOIN ubicazione u ON u.codice = g.ubicazione_codice "
                    "WHERE g.articolo_codice = ? AND g.quantita > 0 ORDER BY (u.zona = ?), g.ubicazione_codice",
                    (codice, ZONA_RISERVA)).fetchall()      # prima il prelievo, la riserva solo se non basta
                for ubicazione, presente in ubicazioni:
                    if residuo == 0:
                        break
                    prelevo = min(residuo, presente)
                    conn.execute(
                        "INSERT INTO movimento_magazzino (data_ora, tipo, articolo_codice, ubicazione_codice, quantita, "
                        "riferimento, causale, operatore, origine) VALUES (?,?,?,?,?,?,?,?,?)",
                        (adesso, "SCARICO", codice, ubicazione, -prelevo, etichetta, "Vendita al banco",
                         OPERATORE_AGENTE, ORIGINE_AGENTE))
                    self._carica_giacenza(conn, codice, ubicazione, -prelevo)
                    prelievi.append(f"{ubicazione}: {prelevo}")
                    residuo -= prelevo
                stato = self._stato_scorta(conn, codice)
                if stato != "OK":
                    sotto.append(codice)
                risultati.append(RigaVenduta(
                    codice_articolo=codice, descrizione=art["descrizione"], quantita=quantita,
                    unita_misura=art["unita_misura"], prelevata_da=", ".join(prelievi),
                    giacenza_dopo=self._giacenza_totale(conn, codice), stato_scorta=stato))
            return RisultatoVendita(riferimento=etichetta, righe=risultati, articoli_sotto_scorta=sotto or None)

    # ------------------------------------------------------------------ 8. registra_rettifica
    def registra_rettifica(self, codice_articolo: str, quantita: int, causale: str,
                           ubicazione: Optional[str] = None) -> RisultatoRettifica:
        causale = (causale or "").strip()
        if len(causale) < 3:
            raise ErroreMagazzino("Indica la causale della rettifica (es. 'Merce danneggiata', 'Differenza inventariale').")
        if quantita == 0:
            raise ErroreMagazzino("La quantità della rettifica non può essere zero: usa un numero negativo per ridurre la giacenza.")
        with self._transazione() as conn:
            art = self._articolo(conn, codice_articolo)
            codice = art["codice"]
            if ubicazione:
                ubicazione = ubicazione.strip().upper()
                if not conn.execute("SELECT 1 FROM ubicazione WHERE codice = ?", (ubicazione,)).fetchone():
                    raise ErroreMagazzino(f"L'ubicazione '{ubicazione}' non esiste.")
            else:
                ubicazione = self._ubicazione_principale(conn, codice)
            attuale = conn.execute("SELECT quantita FROM giacenza WHERE articolo_codice = ? AND ubicazione_codice = ?",
                                   (codice, ubicazione)).fetchone()
            attuale = attuale[0] if attuale else 0
            if attuale + quantita < 0:
                altre = ", ".join(f"{u['ubicazione_codice']} ({u['quantita']})" for u in conn.execute(
                    "SELECT ubicazione_codice, quantita FROM giacenza WHERE articolo_codice = ? AND quantita > 0 "
                    "ORDER BY ubicazione_codice", (codice,)))
                raise ErroreMagazzino(
                    f"In {ubicazione} ci sono {attuale} {art['unita_misura']} di {codice}: la rettifica di {quantita} "
                    f"renderebbe la giacenza negativa." + (f" Giacenze per ubicazione: {altre}." if altre else ""))
            conn.execute(
                "INSERT INTO movimento_magazzino (data_ora, tipo, articolo_codice, ubicazione_codice, quantita, "
                "riferimento, causale, operatore, origine) VALUES (?,?,?,?,?,?,?,?,?)",
                (self._adesso(), "RETTIFICA", codice, ubicazione, quantita, None, causale, OPERATORE_AGENTE, ORIGINE_AGENTE))
            dopo = self._carica_giacenza(conn, codice, ubicazione, quantita)
            return RisultatoRettifica(
                codice_articolo=codice, descrizione=art["descrizione"], ubicazione=ubicazione,
                quantita_rettifica=quantita, giacenza_ubicazione_dopo=dopo,
                giacenza_totale_dopo=self._giacenza_totale(conn, codice),
                stato_scorta=self._stato_scorta(conn, codice), causale=causale)
