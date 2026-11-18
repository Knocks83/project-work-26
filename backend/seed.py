"""Popola la base dati del magazzino con dati sintetici realistici.

Il seed non inserisce giacenze "a caso": SIMULA l'attivita' del magazzino
negli ultimi N giorni lavorativi (uscite di merce, riordini ai fornitori,
arrivi con eventuali ritardi o consegne parziali, rettifiche inventariali,
trasferimenti dalla zona di riserva). Le giacenze finali sono quindi
esattamente la somma dei movimenti registrati e lo storico e' utilizzabile
per analisi dei consumi.

Negli ultimi giorni della simulazione i riordini automatici vengono sospesi
(il magazziniere e' in ferie): al termine ci sono quindi articoli sotto
scorta e ordini da emettere, cioe' il lavoro che l'agente dovra' supportare.

Infine vengono forzate alcune situazioni note, documentate nel README,
che servono come base per gli scenari di test.

Uso:
    python -m backend.seed                      # data di riferimento = oggi
    python -m backend.seed --oggi 2026-11-06    # data fissa, risultato identico a ogni esecuzione
"""
from __future__ import annotations

import argparse
import math
import random
from collections import defaultdict
from datetime import date, datetime, time, timedelta

from backend.catalogo import (CATEGORIE, FORNITORE_PER_CATEGORIA, FORNITORI, OPERATORI,
                              PRODUTTORI, genera_catalogo)
from backend.db import db_path, init_db, scrivi_data_riferimento

GIORNI_SIMULATI = 180
GIORNI_SENZA_RIORDINO = 7       # ultimi giorni in cui nessuno riordina
ARTICOLI_PER_RIPIANO = 6
RIPIANI_PER_SCAFFALE = 4


# ---------------------------------------------------------------------------
# Utilita'
# ---------------------------------------------------------------------------
def piva_fittizia(rng: random.Random) -> str:
    """Partita IVA di 11 cifre con cifra di controllo volutamente ERRATA,
    cosi' non puo' coincidere con quella di un'impresa reale."""
    cifre = [rng.randint(0, 9) for _ in range(10)]
    somma = 0
    for i, c in enumerate(cifre):
        if i % 2 == 0:
            somma += c
        else:
            d = c * 2
            somma += d - 9 if d > 9 else d
    controllo_corretto = (10 - somma % 10) % 10
    return "".join(map(str, cifre)) + str((controllo_corretto + 1) % 10)


def arrotonda_su(x: float, passo: int) -> int:
    return max(passo, int(math.ceil(x / passo)) * passo)


def giorno_lavorativo(d: date) -> bool:
    return d.weekday() < 5  # lun-ven


def prossimo_lavorativo(d: date) -> date:
    while not giorno_lavorativo(d):
        d += timedelta(days=1)
    return d


def ts(d: date, rng: random.Random, da: tuple[int, int], a: tuple[int, int]) -> str:
    inizio = da[0] * 60 + da[1]
    fine = a[0] * 60 + a[1]
    m = rng.randint(inizio, fine)
    return datetime.combine(d, time(m // 60, m % 60, rng.randint(0, 59))).isoformat(timespec="seconds")


# ---------------------------------------------------------------------------
# Simulatore
# ---------------------------------------------------------------------------
class Magazzino:
    def __init__(self, rng: random.Random, articoli, fornitori_lead, oggi: date):
        self.rng = rng
        self.art = {a["codice"]: a for a in articoli}
        self.lead = fornitori_lead
        self.oggi = oggi
        self.stock: dict[tuple[str, str], int] = defaultdict(int)
        self.movimenti: list[dict] = []
        self.ordini: list[dict] = []
        self.contatori_of: dict[int, int] = defaultdict(int)
        self.n_ddt = 0
        self.n_tr = 0

    # --- stato ---
    def totale(self, codice: str) -> int:
        a = self.art[codice]
        return self.stock[(codice, a["ubicazione"])] + (self.stock[(codice, a["riserva"])] if a["riserva"] else 0)

    def in_arrivo(self, codice: str) -> int:
        tot = 0
        for o in self.ordini:
            if o["stato"] in ("INVIATO", "PARZIALE"):
                for r in o["righe"]:
                    if r["articolo"] == codice:
                        tot += r["q_ord"] - r["q_ric"]
        return tot

    # --- movimenti ---
    def movimento(self, data_ora, tipo, codice, ubic, qta, rif, causale, operatore=None):
        self.stock[(codice, ubic)] += qta
        assert self.stock[(codice, ubic)] >= 0, (codice, ubic)
        self.movimenti.append(dict(data_ora=data_ora, tipo=tipo, articolo=codice, ubicazione=ubic,
                                   quantita=qta, riferimento=rif, causale=causale,
                                   operatore=operatore or self.rng.choice(OPERATORI)))

    def preleva(self, codice: str, qta: int, data_ora: str, rif: str, causale: str) -> int:
        """Scarica merce dall'ubicazione di prelievo, rifornendola dalla riserva se serve."""
        a = self.art[codice]
        prim, ris = a["ubicazione"], a["riserva"]
        qta = min(qta, self.totale(codice))
        if qta <= 0:
            return 0
        if self.stock[(codice, prim)] < qta and ris and self.stock[(codice, ris)] > 0:
            q = self.stock[(codice, ris)]
            self.n_tr += 1
            rif_tr = f"TR-{self.n_tr:05d}"
            t = (datetime.fromisoformat(data_ora) - timedelta(minutes=5)).isoformat(timespec="seconds")
            self.movimento(t, "TRASFERIMENTO", codice, ris, -q, rif_tr, "Rifornimento ubicazione di prelievo")
            self.movimento(t, "TRASFERIMENTO", codice, prim, q, rif_tr, "Rifornimento ubicazione di prelievo")
        self.movimento(data_ora, "SCARICO", codice, prim, -qta, rif, causale)
        return qta

    # --- ordini fornitore ---
    def nuovo_ordine(self, fornitore_id, righe, emissione: date, prevista: date, stato="INVIATO", note=None):
        self.contatori_of[emissione.year] += 1
        o = dict(numero=f"OF-{emissione.year}-{self.contatori_of[emissione.year]:04d}",
                 fornitore_id=fornitore_id, emissione=emissione, prevista=prevista, stato=stato,
                 note=note, righe=righe, arrivi=[])
        self.ordini.append(o)
        return o

    def emetti_riordino(self, fornitore_id: int, d: date):
        righe = []
        for codice, a in self.art.items():
            if a["fornitore_id"] != fornitore_id:
                continue
            posizione = self.totale(codice) + self.in_arrivo(codice)
            if posizione < a["scorta_minima"]:
                q = arrotonda_su(2 * a["scorta_minima"] + a["domanda_sett"] - posizione, a["lotto"])
                righe.append(dict(articolo=codice, q_ord=q, q_ric=0, prezzo=a["prezzo"]))
        if not righe:
            return
        prevista = d + timedelta(days=self.lead[fornitore_id])
        o = self.nuovo_ordine(fornitore_id, righe, d, prevista)
        r = self.rng.random()
        arrivo = prevista + timedelta(days=self.rng.randint(2, 7)) if r < 0.12 else (
            prevista - timedelta(days=1) if r < 0.22 else prevista)
        o["arrivi"].append((prossimo_lavorativo(arrivo), None))   # None = tutto il residuo

    def ricevi_arrivi(self, d: date):
        for o in self.ordini:
            for arrivo in [x for x in o["arrivi"] if x[0] == d]:
                o["arrivi"].remove(arrivo)
                righe = o["righe"]
                parziale = arrivo[1] is None and self.rng.random() < 0.08 and len(righe) > 1
                riga_parziale = self.rng.choice(righe) if parziale else None
                t = ts(d, self.rng, (7, 45), (9, 15))
                for r in righe:
                    residuo = r["q_ord"] - r["q_ric"]
                    if residuo <= 0:
                        continue
                    q = residuo
                    if r is riga_parziale:
                        lotto = self.art[r["articolo"]]["lotto"]
                        q = (residuo // 2 // lotto) * lotto
                        if q == 0:
                            continue
                    r["q_ric"] += q
                    self.movimento(t, "CARICO", r["articolo"], self.art[r["articolo"]]["ubicazione"], q,
                                   o["numero"], "Ricevimento merce da fornitore")
                if all(r["q_ric"] == r["q_ord"] for r in righe):
                    o["stato"] = "RICEVUTO"
                else:
                    o["stato"] = "PARZIALE"
                    seconda = prossimo_lavorativo(d + timedelta(days=self.rng.randint(3, 6)))
                    o["arrivi"].append((seconda, "residuo"))

    # --- giornata ---
    def simula_giorno(self, d: date, riordino_attivo: bool):
        self.ricevi_arrivi(d)
        for codice, a in self.art.items():
            ev = a["eventi_settimana"] / 5
            n = int(ev) + (1 if self.rng.random() < ev - int(ev) else 0)
            orari = sorted(ts(d, self.rng, (9, 30), (17, 45)) for _ in range(n))
            for t in orari:
                passo = a["passo"]
                q = max(passo, round(self.rng.gauss(a["qta_evento"], a["qta_evento"] * 0.5) / passo) * passo)
                if self.rng.random() < 0.4:
                    rif, caus = "Banco", "Vendita al banco"
                else:
                    self.n_ddt += 1
                    rif, caus = f"DDT V-{d.year}-{self.n_ddt:05d}", "Consegna a cliente"
                self.preleva(codice, int(q), t, rif, caus)
        # rettifiche occasionali (rotture, differenze inventariali)
        if self.rng.random() < 0.15:
            codice = self.rng.choice(list(self.art))
            a = self.art[codice]
            if self.stock[(codice, a["ubicazione"])] > 3:
                q = -self.rng.randint(1, 3) * a["passo"]
                q = max(q, -self.stock[(codice, a["ubicazione"])])
                caus = self.rng.choice(["Merce danneggiata", "Differenza inventariale"])
                self.movimento(ts(d, self.rng, (17, 50), (18, 20)), "RETTIFICA", codice,
                               a["ubicazione"], q, None, caus)
        # riordino: lunedi' e giovedi', se qualcuno se ne ricorda
        if riordino_attivo and d.weekday() in (0, 3) and self.rng.random() < 0.9:
            for fid in self.lead:
                self.emetti_riordino(fid, d)

    # --- situazioni forzate per gli scenari di test ---
    def imposta_giacenza(self, codice: str, target: int, d: date):
        diff = target - self.totale(codice)
        t = datetime.combine(d, time(18, 30)).isoformat(timespec="seconds")
        if diff < 0:
            self.preleva(codice, -diff, t, "Banco", "Vendita al banco")
            # se rimane merce in riserva (preleva svuota prima il prelievo)
            a = self.art[codice]
            if a["riserva"] and self.totale(codice) > target:
                q = self.totale(codice) - target
                self.movimento(t, "SCARICO", codice, a["riserva"], -q, "Banco", "Vendita al banco")
        elif diff > 0:
            self.movimento(t, "RETTIFICA", codice, self.art[codice]["ubicazione"], diff, None,
                           "Rettifica inventariale")

    def annulla_residui(self, codice: str):
        for o in list(self.ordini):
            if o["stato"] not in ("INVIATO", "PARZIALE", "BOZZA"):
                continue
            for r in list(o["righe"]):
                if r["articolo"] == codice:
                    if r["q_ric"] == 0:
                        o["righe"].remove(r)
                    else:
                        r["q_ord"] = r["q_ric"]
            if not o["righe"]:
                self.ordini.remove(o)
            elif all(r["q_ric"] == r["q_ord"] for r in o["righe"]):
                o["stato"] = "RICEVUTO"
                o["arrivi"].clear()


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------
def main():
    p = argparse.ArgumentParser(description="Genera il database sintetico del magazzino")
    p.add_argument("--oggi", type=date.fromisoformat, default=date.today(),
                   help="data di riferimento (default: oggi)")
    p.add_argument("--seed", type=int, default=2026, help="seme del generatore casuale")
    args = p.parse_args()

    rng = random.Random(args.seed)
    oggi: date = args.oggi
    conn = init_db()
    cur = conn.cursor()

    # --- anagrafiche ---
    cat_id, zona_cat = {}, {}
    for i, (cod, nome, descr, zona) in enumerate(CATEGORIE, 1):
        cur.execute("INSERT INTO categoria VALUES (?,?,?,?)", (i, cod, nome, descr))
        cat_id[cod], zona_cat[cod] = i, zona
    prod_id = {}
    for i, (sigla, nome) in enumerate(PRODUTTORI, 1):
        cur.execute("INSERT INTO produttore VALUES (?,?,?)", (i, sigla, nome))
        prod_id[sigla] = i
    forn_id, lead = {}, {}
    for i, (chiave, rs, email, citta, lt) in enumerate(FORNITORI, 1):
        cur.execute("INSERT INTO fornitore VALUES (?,?,?,?,?,?,?)",
                    (i, rs, piva_fittizia(rng), email, f"+39 000 {rng.randint(1000000, 9999999)}", citta, lt))
        forn_id[chiave], lead[i] = i, lt

    # --- articoli e parametri di riordino ---
    catalogo = genera_catalogo()
    articoli = []
    for s in catalogo:
        fid = forn_id[FORNITORE_PER_CATEGORIA[s.categoria]]
        domanda_sett = s.eventi_settimana * s.qta_evento
        giornaliera = domanda_sett / 5
        # copertura: lead time (in giorni lavorativi) + intervallo tra due controlli + sicurezza,
        # e comunque almeno due uscite tipiche (per gli articoli a bassa rotazione)
        scorta_min = arrotonda_su(max(giornaliera * (lead[fid] * 5 / 7 + 3), 2 * s.qta_evento), s.passo)
        articoli.append(dict(codice=s.codice, descrizione=s.descrizione, categoria=s.categoria,
                             produttore=s.produttore, fornitore_id=fid, um=s.unita_misura,
                             prezzo=s.prezzo, scorta_minima=scorta_min, lotto=s.lotto, gruppo=s.gruppo,
                             eventi_settimana=s.eventi_settimana, qta_evento=s.qta_evento, passo=s.passo,
                             domanda_sett=domanda_sett, ubicazione=None, riserva=None))

    # --- ubicazioni: ogni categoria nella sua zona, i piu' venduti anche in riserva (zona R) ---
    ubicazioni = {}
    per_zona = defaultdict(list)
    for a in articoli:
        per_zona[zona_cat[a["categoria"]]].append(a)
    for zona, lista in sorted(per_zona.items()):
        for k, a in enumerate(lista):
            scaffale = k // (ARTICOLI_PER_RIPIANO * RIPIANI_PER_SCAFFALE) + 1
            ripiano = (k // ARTICOLI_PER_RIPIANO) % RIPIANI_PER_SCAFFALE + 1
            cod = f"{zona}-{scaffale:02d}-{ripiano}"
            ubicazioni[cod] = (zona, scaffale, ripiano, "Area bobine a terra" if zona == "C" else None)
            a["ubicazione"] = cod
    veloci = sorted(articoli, key=lambda a: a["eventi_settimana"], reverse=True)[: len(articoli) // 8]
    for k, a in enumerate(veloci):
        scaffale, ripiano = k // 8 + 1, (k // 2) % 4 + 1
        cod = f"R-{scaffale:02d}-{ripiano}"
        ubicazioni[cod] = ("R", scaffale, ripiano, "Scaffalatura di riserva (piani alti)")
        a["riserva"] = cod

    for cod, (zona, sc, rip, descr) in sorted(ubicazioni.items()):
        cur.execute("INSERT INTO ubicazione VALUES (?,?,?,?,?)", (cod, zona, sc, rip, descr))
    for a in articoli:
        cur.execute("INSERT INTO articolo VALUES (?,?,?,?,?,?,?,?,?,?,1)",
                    (a["codice"], a["descrizione"], cat_id[a["categoria"]], prod_id[a["produttore"]],
                     a["fornitore_id"], a["um"], a["prezzo"], a["scorta_minima"], a["lotto"], a["gruppo"]))

    # --- simulazione ---
    mag = Magazzino(rng, articoli, lead, oggi)
    inizio = oggi - timedelta(days=GIORNI_SIMULATI)
    t0 = datetime.combine(inizio, time(7, 0)).isoformat(timespec="seconds")
    for a in articoli:
        tot = arrotonda_su(a["scorta_minima"] * rng.uniform(1.3, 2.4), a["passo"])
        if a["riserva"]:
            ris = (int(tot * 0.4) // a["passo"]) * a["passo"]
            if ris:
                mag.movimento(t0, "RETTIFICA", a["codice"], a["riserva"], ris, "INV-APERTURA", "Inventario di apertura")
            tot -= ris
        mag.movimento(t0, "RETTIFICA", a["codice"], a["ubicazione"], tot, "INV-APERTURA", "Inventario di apertura")

    d = inizio
    stop_riordino = oggi - timedelta(days=GIORNI_SENZA_RIORDINO)
    ultimo_lavorativo = inizio
    while d < oggi:
        if giorno_lavorativo(d):
            mag.simula_giorno(d, riordino_attivo=d < stop_riordino)
            ultimo_lavorativo = d
        d += timedelta(days=1)

    # --- situazioni note per gli scenari di test ---
    ieri = ultimo_lavorativo
    TIR, CCM, LSF, CEP = (forn_id[k] for k in ("TIR", "CCM", "LSF", "CEP"))
    # S1: articolo esaurito, nessun ordine in corso, equivalente disponibile
    for c, q in (("MT-1PN-C16-VLT", 0), ("MT-1PN-C16-PRC", 48)):
        mag.annulla_residui(c)
        mag.imposta_giacenza(c, q, ieri)
    # S2: articolo e suo equivalente entrambi esauriti; uno dei due e' in arrivo
    for c in ("ID-2P-40-030-A-VLT", "ID-2P-40-030-A-PRC"):
        mag.annulla_residui(c)
        mag.imposta_giacenza(c, 0, ieri)
    mag.nuovo_ordine(TIR, [dict(articolo="ID-2P-40-030-A-VLT", q_ord=12, q_ric=0,
                                prezzo=mag.art["ID-2P-40-030-A-VLT"]["prezzo"])],
                     oggi - timedelta(days=2), prossimo_lavorativo(oggi + timedelta(days=2)))
    # S3: disponibilita' parziale di un cavo (150 m), equivalente di altro produttore disponibile
    for c, q in (("FG16OR16-3G2.5-CVM", 150), ("FG16OR16-3G2.5-FLN", 300)):
        mag.annulla_residui(c)
        mag.imposta_giacenza(c, q, ieri)
    # S4: ordine fornitore in ritardo
    righe = []
    for c, q in (("PRJ-50W-LMN", 10), ("PNL-6060-36W-LMN", 8)):
        mag.annulla_residui(c)
        righe.append(dict(articolo=c, q_ord=q, q_ric=0, prezzo=mag.art[c]["prezzo"]))
    mag.imposta_giacenza("PRJ-50W-LMN", 2, ieri)
    mag.imposta_giacenza("PNL-6060-36W-LMN", 0, ieri)
    mag.nuovo_ordine(LSF, righe, oggi - timedelta(days=14), oggi - timedelta(days=7),
                     note="Sollecitato telefonicamente")
    # S5: ordine in bozza, non ancora inviato
    righe = []
    for c, q in (("CIV-PBP-BI-MDS", 50), ("CIV-PLC3M-BI-MDS", 40)):
        mag.annulla_residui(c)
        righe.append(dict(articolo=c, q_ord=q, q_ric=0, prezzo=mag.art[c]["prezzo"]))
    mag.nuovo_ordine(CEP, righe, ieri, oggi + timedelta(days=4), stato="BOZZA", note="Da confermare")

    # --- scrittura ---
    mag.movimenti.sort(key=lambda m: m["data_ora"])
    cur.executemany(
        "INSERT INTO movimento_magazzino (data_ora, tipo, articolo_codice, ubicazione_codice, quantita,"
        " riferimento, causale, operatore, origine) VALUES (?,?,?,?,?,?,?,?, 'SEED')",
        [(m["data_ora"], m["tipo"], m["articolo"], m["ubicazione"], m["quantita"], m["riferimento"],
          m["causale"], m["operatore"]) for m in mag.movimenti])
    cur.executemany("INSERT INTO giacenza VALUES (?,?,?)",
                    [(c, u, q) for (c, u), q in sorted(mag.stock.items()) if q > 0 or u == mag.art[c]["ubicazione"]])
    for o in sorted(mag.ordini, key=lambda o: o["numero"]):
        cur.execute("INSERT INTO ordine_fornitore (numero, fornitore_id, data_emissione, data_consegna_prevista,"
                    " stato, note, origine) VALUES (?,?,?,?,?,?, 'SEED')",
                    (o["numero"], o["fornitore_id"], o["emissione"].isoformat(), o["prevista"].isoformat(),
                     o["stato"], o["note"]))
        oid = cur.lastrowid
        cur.executemany("INSERT INTO riga_ordine_fornitore (ordine_id, articolo_codice, quantita_ordinata,"
                        " quantita_ricevuta, prezzo_unitario) VALUES (?,?,?,?,?)",
                        [(oid, r["articolo"], r["q_ord"], r["q_ric"], r["prezzo"]) for r in o["righe"]])
    scrivi_data_riferimento(conn, oggi)
    conn.commit()

    # --- riepilogo ---
    riepilogo = {
        "articoli": "SELECT COUNT(*) FROM articolo",
        "ubicazioni": "SELECT COUNT(*) FROM ubicazione",
        "movimenti": "SELECT COUNT(*) FROM movimento_magazzino",
        "ordini fornitore": "SELECT COUNT(*) FROM ordine_fornitore",
        "ordini aperti": "SELECT COUNT(*) FROM ordine_fornitore WHERE stato IN ('INVIATO','PARZIALE')",
        "articoli esauriti": "SELECT COUNT(*) FROM v_situazione_scorte WHERE stato_scorta='ESAURITO'",
        "articoli sotto scorta": "SELECT COUNT(*) FROM v_situazione_scorte WHERE stato_scorta='SOTTO_SCORTA'",
    }
    print(f"Database creato: {db_path()}  (data di riferimento {oggi}, seed {args.seed})")
    for etichetta, sql in riepilogo.items():
        print(f"  {etichetta:<22} {conn.execute(sql).fetchone()[0]}")
    conn.close()


if __name__ == "__main__":
    main()
