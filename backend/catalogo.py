"""Anagrafiche e catalogo sintetico di Elettroforniture Sarde S.r.l.

Tutti i nomi di produttori, fornitori e persone sono INVENTATI.
Il catalogo e' generato combinando famiglie di prodotto e varianti tecniche
(poli, corrente, curva, sezione...), in modo da ottenere articoli realistici
e coerenti tra loro. Articoli con le stesse caratteristiche tecniche ma di
produttori diversi condividono il `gruppo_equivalenza`.
"""
from __future__ import annotations

from dataclasses import dataclass

# ---------------------------------------------------------------------------
# Anagrafiche
# ---------------------------------------------------------------------------
CATEGORIE = [
    # codice, nome, descrizione, zona di magazzino
    ("PROT", "Protezione", "Interruttori magnetotermici, differenziali e magnetotermici differenziali", "A"),
    ("AUTO", "Automazione e comando", "Contattori, rele', interruttori orari, crepuscolari", "A"),
    ("CIVI", "Apparecchi civili", "Frutti, placche e supporti per serie civili", "B"),
    ("MORS", "Morsetteria e accessori", "Morsetti, fascette, nastri isolanti", "B"),
    ("CAVI", "Cavi e conduttori", "Cavi unipolari e multipolari, cavi dati", "C"),
    ("QUAD", "Quadri e contenitori", "Centralini, scatole da incasso, cassette di derivazione", "D"),
    ("TUBI", "Tubi e canalizzazioni", "Tubi corrugati e rigidi, minicanali, canali", "D"),
    ("ILLU", "Illuminazione", "Lampadine, pannelli, proiettori, plafoniere e strisce LED", "E"),
]

PRODUTTORI = [
    ("VLT", "Voltaris"),
    ("PRC", "Protecta"),
    ("CVM", "Cavimar"),
    ("FLN", "Filanova"),
    ("MDS", "Modulo Sistemi"),
    ("LMN", "Lumena"),
    ("LXR", "Luxora"),
    ("CDF", "Conduflex"),
    ("MRT", "Morsatec"),
]

FORNITORI = [
    # chiave, ragione sociale, email, citta, lead time (giorni)
    ("TIR", "Tirrenica Distribuzione Elettrica S.p.A.", "ordini@tirrenica.example", "Livorno", 3),
    ("CCM", "Cavi & Conduttori Mediterraneo S.r.l.", "acquisti@ccmediterraneo.example", "Napoli", 5),
    ("LSF", "Lucesud Forniture S.r.l.", "ordini@lucesud.example", "Bari", 7),
    ("CEP", "Componenti Elettrici Padani S.r.l.", "vendite@cepadani.example", "Brescia", 4),
]

# fornitore abituale per categoria
FORNITORE_PER_CATEGORIA = {
    "PROT": "TIR", "AUTO": "TIR",
    "CAVI": "CCM", "TUBI": "CCM",
    "ILLU": "LSF",
    "CIVI": "CEP", "QUAD": "CEP", "MORS": "CEP",
}

OPERATORI = ["M. Pinna", "G. Sanna", "A. Melis"]  # persone fittizie


@dataclass
class ArticoloSpec:
    codice: str
    descrizione: str
    categoria: str
    produttore: str
    unita_misura: str          # PZ, M, CF
    prezzo: float              # prezzo di acquisto per unita' di misura
    lotto: int                 # multiplo d'ordine
    gruppo: str | None         # gruppo di equivalenza
    eventi_settimana: float    # frequenza media delle uscite (domanda)
    qta_evento: float          # quantita' media per uscita
    passo: int = 1             # granularita' delle uscite (es. 5 m per i cavi)


NOMI_PRODUTTORE = dict(PRODUTTORI)
BRAND_FACTOR = {"VLT": 1.0, "PRC": 0.9, "CVM": 1.0, "FLN": 0.95, "LMN": 1.0, "LXR": 0.88,
                "MDS": 1.0, "CDF": 1.0, "MRT": 1.0}


def _art(codice_base, brand, descr, cat, um, prezzo, lotto, eq, ev, qta, passo=1):
    return ArticoloSpec(
        codice=f"{codice_base}-{brand}",
        descrizione=f"{descr} - {NOMI_PRODUTTORE[brand]}",
        categoria=cat,
        produttore=brand,
        unita_misura=um,
        prezzo=round(prezzo * BRAND_FACTOR[brand], 2),
        lotto=lotto,
        gruppo=codice_base if eq else None,
        eventi_settimana=ev,
        qta_evento=qta,
        passo=passo,
    )


def _fmt(x: float) -> str:
    """Sezione in formato italiano: 2.5 -> '2,5', 4.0 -> '4'."""
    return (f"{x:g}").replace(".", ",")


def genera_catalogo() -> list[ArticoloSpec]:
    arts: list[ArticoloSpec] = []

    # ---------------- PROTEZIONE ----------------
    poli = {"1PN": ("1P+N", 1.0, 1.0), "2P": ("2P", 1.35, 0.7), "3P": ("3P", 2.3, 0.25), "4P": ("4P", 2.9, 0.3)}
    popolarita_A = {6: 0.4, 10: 1.2, 16: 1.5, 20: 0.9, 25: 0.7, 32: 0.5, 40: 0.3}
    for brand in ("VLT", "PRC"):
        for pk, (pnome, pf, pp) in poli.items():
            for amp, pa in popolarita_A.items():
                curve = ("C", "B") if pk in ("1PN", "2P") else ("C",)
                for curva in curve:
                    base = f"MT-{pk}-{curva}{amp}"
                    prezzo = (8.5 + 0.12 * amp) * pf
                    ev = 3.0 * pp * pa * (1.0 if curva == "C" else 0.3) * (1.0 if brand == "VLT" else 0.7)
                    arts.append(_art(base, brand, f"Interruttore magnetotermico {pnome} {curva}{amp} 6kA",
                                     "PROT", "PZ", prezzo, 6 if pk == "1PN" else 1, True, ev, 3))

        for pk, pnome, pf in (("2P", "2P", 1.0), ("4P", "4P", 2.0)):
            for amp in (25, 40, 63):
                for idn in ("030", "300"):
                    for tipo in ("AC", "A"):
                        base = f"ID-{pk}-{amp}-{idn}-{tipo}"
                        prezzo = 34 * pf * (1.2 if tipo == "A" else 1.0) * (1.25 if amp == 63 else 1.0)
                        ev = (1.2 if pk == "2P" else 0.4) * (1.0 if idn == "030" else 0.25) * (1.0 if amp == 40 else 0.5)
                        arts.append(_art(base, brand, f"Interruttore differenziale puro {pnome} {amp}A {int(idn)}mA tipo {tipo}",
                                         "PROT", "PZ", prezzo, 1, True, ev, 1.5))

        for amp in (6, 10, 16, 20, 25, 32):
            for tipo in ("AC", "A"):
                base = f"MTD-1PN-C{amp}-030-{tipo}"
                prezzo = 42 * (1.2 if tipo == "A" else 1.0)
                ev = 1.0 * popolarita_A[amp] * (1.0 if tipo == "A" else 0.6)
                arts.append(_art(base, brand, f"Magnetotermico differenziale 1P+N C{amp} 30mA tipo {tipo} 4,5kA",
                                 "PROT", "PZ", prezzo, 1, True, ev, 2))

    # ---------------- AUTOMAZIONE ----------------
    for brand in ("VLT", "PRC"):
        for base, descr, prezzo, ev in [
            ("CTM-2NA-25", "Contattore modulare 2NA 25A bobina 230V", 24.0, 0.6),
            ("CTM-4NA-25", "Contattore modulare 4NA 25A bobina 230V", 36.0, 0.4),
            ("CTM-4NA-40", "Contattore modulare 4NA 40A bobina 230V", 58.0, 0.2),
            ("RPP-1NA-16", "Rele' passo-passo modulare 1NA 16A 230V", 14.5, 0.8),
            ("RPP-2NA-16", "Rele' passo-passo modulare 2NA 16A 230V", 19.0, 0.3),
            ("IOD-1C", "Interruttore orario digitale settimanale 1 canale", 39.0, 0.4),
            ("IOD-2C", "Interruttore orario digitale settimanale 2 canali", 55.0, 0.15),
            ("CRP-MOD", "Interruttore crepuscolare modulare con sonda", 33.0, 0.3),
        ]:
            arts.append(_art(base, brand, descr, "AUTO", "PZ", prezzo, 1, True, ev, 1.5))
    arts.append(_art("TRC-81224", "VLT", "Trasformatore per campanello 8-12-24V 1A", "AUTO", "PZ", 12.0, 1, False, 0.3, 1))

    # ---------------- CAVI ----------------
    colori = {"BL": "blu", "MR": "marrone", "NR": "nero", "GR": "grigio", "GV": "giallo-verde"}
    fs17_prezzi = {1.5: 0.22, 2.5: 0.35, 4: 0.55, 6: 0.82, 10: 1.38, 16: 2.15}
    for sez, prezzo in fs17_prezzi.items():
        brands = ("CVM", "FLN") if sez in (1.5, 2.5) else ("CVM",)
        cols = list(colori) if sez in (1.5, 2.5) else ["BL", "NR", "GV"]
        for brand in brands:
            for c in cols:
                base = f"FS17-1X{_fmt(sez).replace(',', '.')}-{c}"
                ev = (3.0 if sez in (1.5, 2.5) else 0.6) * (1.0 if brand == "CVM" else 0.6)
                arts.append(_art(base, brand, f"Cavo unipolare FS17 450/750V 1x{_fmt(sez)} mm² {colori[c]}",
                                 "CAVI", "M", prezzo, 100, True, ev, 40, passo=5))

    fg16or16 = {"2X1.5": 0.72, "2X2.5": 1.05, "3G1.5": 0.95, "3G2.5": 1.40, "3G4": 2.10, "3G6": 3.05,
                "5G1.5": 1.50, "5G2.5": 2.30, "5G4": 3.40, "5G6": 4.90, "5G10": 7.90}
    for form, prezzo in fg16or16.items():
        for brand in ("CVM", "FLN"):
            ev = (1.8 if form in ("3G1.5", "3G2.5", "5G2.5") else 0.5) * (1.0 if brand == "CVM" else 0.7)
            arts.append(_art(f"FG16OR16-{form}", brand,
                             f"Cavo multipolare FG16OR16 0,6/1kV {form.replace('X', 'x').replace('.', ',')} mm²",
                             "CAVI", "M", prezzo, 100, True, ev, 50, passo=5))

    for sez, prezzo in {6: 1.0, 10: 1.6, 16: 2.4, 25: 3.7, 35: 5.1}.items():
        arts.append(_art(f"FG16R16-1X{sez}", "CVM", f"Cavo unipolare FG16R16 0,6/1kV 1x{sez} mm²",
                         "CAVI", "M", prezzo, 100, False, 0.4, 40, passo=5))
    arts.append(_art("UTP-CAT6", "FLN", "Cavo rete U/UTP Cat6 LSZH 4 coppie", "CAVI", "M", 0.38, 305, False, 1.0, 60, passo=5))
    arts.append(_art("FTP-CAT6A", "FLN", "Cavo rete F/UTP Cat6A LSZH 4 coppie", "CAVI", "M", 0.75, 305, False, 0.3, 50, passo=5))

    # ---------------- APPARECCHI CIVILI ----------------
    # serie di produttori diversi NON sono compatibili: nessun gruppo di equivalenza
    serie = {"MDS": "serie Linea", "VLT": "serie Arco"}
    colori_civ = {"BI": "bianco", "AN": "antracite"}
    frutti = [("INT", "Interruttore 1P 16A", 3.2, 1.5), ("DEV", "Deviatore 1P 16A", 3.6, 1.2),
              ("INV", "Invertitore 1P 16A", 6.8, 0.4), ("PUL", "Pulsante 1NA 10A", 3.9, 0.6),
              ("PBP", "Presa bipasso 2P+T 10/16A", 3.5, 1.5), ("PSK", "Presa Schuko + bipasso 2P+T 16A", 6.9, 1.2),
              ("RJ45", "Presa dati RJ45 Cat6 UTP", 9.5, 0.5), ("PTV", "Presa TV coassiale diretta", 5.5, 0.4)]
    for brand, snome in serie.items():
        for col, cnome in colori_civ.items():
            fcol = 1.0 if col == "BI" else 0.35
            for cod, descr, prezzo, ev in frutti:
                arts.append(_art(f"CIV-{cod}-{col}", brand, f"{descr} {snome} {cnome}", "CIVI", "PZ",
                                 prezzo * (1.0 if col == "BI" else 1.15), 10, False, ev * fcol, 6))
            for mod, prezzo, ev in ((3, 3.8, 1.5), (4, 4.9, 0.7), (7, 8.2, 0.3)):
                arts.append(_art(f"CIV-PLC{mod}M-{col}", brand, f"Placca {mod} moduli {snome} {cnome}", "CIVI", "PZ",
                                 prezzo * (1.0 if col == "BI" else 1.2), 10, False, ev * fcol, 5))
        for mod, prezzo, ev in ((3, 1.1, 1.5), (4, 1.4, 0.7), (7, 2.3, 0.3)):
            arts.append(_art(f"CIV-SUP{mod}M", brand, f"Supporto {mod} moduli {snome}", "CIVI", "PZ",
                             prezzo, 10, False, ev, 6))

    # ---------------- QUADRI E CONTENITORI ----------------
    for brand in ("VLT", "PRC"):
        for mod, prezzo in ((4, 9.0), (8, 14.0), (12, 21.0), (24, 39.0), (36, 58.0)):
            arts.append(_art(f"CEN-IP40-{mod}M", brand, f"Centralino da parete IP40 {mod} moduli DIN",
                             "QUAD", "PZ", prezzo, 1, True, 0.6 if mod in (8, 12) else 0.25, 1.5))
        for mod, prezzo in ((4, 14.0), (8, 22.0), (12, 31.0), (18, 44.0), (24, 59.0)):
            arts.append(_art(f"CEN-IP65-{mod}M", brand, f"Centralino da parete stagno IP65 {mod} moduli DIN",
                             "QUAD", "PZ", prezzo, 1, True, 0.4 if mod in (8, 12) else 0.15, 1.3))
    for tipo, prezzo, ev in (("503", 0.28, 2.5), ("504", 0.45, 1.0), ("506", 0.62, 0.5)):
        arts.append(_art(f"SCI-{tipo}", "CDF", f"Scatola da incasso rettangolare {tipo}", "QUAD", "PZ",
                         prezzo, 50, False, ev, 25))
    for dim, prezzo in (("100X100", 2.4), ("150X110", 3.6), ("190X140", 5.9), ("240X190", 8.7)):
        arts.append(_art(f"CDD-IP56-{dim}", "CDF", f"Cassetta di derivazione da parete IP56 {dim.lower()} mm",
                         "QUAD", "PZ", prezzo, 10, False, 0.6, 4))

    # ---------------- TUBI E CANALIZZAZIONI ----------------
    for d, prezzo, ev in ((16, 0.22, 1.2), (20, 0.28, 1.8), (25, 0.38, 1.0), (32, 0.55, 0.4), (40, 0.78, 0.2)):
        arts.append(_art(f"TCP-D{d}", "CDF", f"Tubo corrugato pesante Ø{d} mm grigio", "TUBI", "M",
                         prezzo, 50 if d >= 25 else 100, False, ev, 50, passo=25))
    for d, prezzo in ((16, 0.15), (20, 0.19), (25, 0.26)):
        arts.append(_art(f"TCL-D{d}", "CDF", f"Tubo corrugato leggero Ø{d} mm", "TUBI", "M",
                         prezzo, 100, False, 0.6, 50, passo=25))
    for d, prezzo in ((16, 0.52), (20, 0.66), (25, 0.92), (32, 1.35)):
        arts.append(_art(f"TRP-D{d}", "CDF", f"Tubo rigido PVC Ø{d} mm (barre da 3 m)", "TUBI", "M",
                         prezzo, 30, False, 0.4, 18, passo=3))
    for dim, prezzo in (("10X10", 0.55), ("15X10", 0.68), ("20X10", 0.82)):
        arts.append(_art(f"MNC-{dim}", "CDF", f"Minicanale autoadesivo {dim.lower()} mm bianco (barre da 2 m)",
                         "TUBI", "M", prezzo, 20, False, 0.7, 10, passo=2))
    for dim, prezzo in (("40X40", 2.9), ("60X40", 3.8), ("100X60", 6.2)):
        arts.append(_art(f"CNL-{dim}", "CDF", f"Canale portacavi in PVC {dim.lower()} mm (barre da 2 m)",
                         "TUBI", "M", prezzo, 20, False, 0.3, 10, passo=2))

    # ---------------- ILLUMINAZIONE ----------------
    for brand in ("LMN", "LXR"):
        bf = 1.0 if brand == "LMN" else 0.8
        for w, prezzo in ((6, 2.1), (9, 2.6), (12, 3.4)):
            for k in (3000, 4000):
                arts.append(_art(f"LED-E27-{w}W-{k}K", brand, f"Lampadina LED E27 goccia {w}W {k}K",
                                 "ILLU", "PZ", prezzo, 10, True, 1.0 * bf * (1.0 if w == 9 else 0.6), 6))
        for w, prezzo in ((4, 2.3), (6, 2.7)):
            arts.append(_art(f"LED-E14-{w}W-3000K", brand, f"Lampadina LED E14 oliva {w}W 3000K",
                             "ILLU", "PZ", prezzo, 10, True, 0.5 * bf, 5))
        for k in (3000, 4000):
            arts.append(_art(f"LED-GU10-5W-{k}K", brand, f"Lampadina LED GU10 5W {k}K 36°",
                             "ILLU", "PZ", 2.2, 10, True, 0.8 * bf, 8))
        for w, prezzo in ((36, 19.0), (40, 23.0)):
            arts.append(_art(f"PNL-6060-{w}W", brand, f"Pannello LED 60x60 {w}W 4000K UGR<19",
                             "ILLU", "PZ", prezzo, 4, True, 0.4 * bf, 4))
        for w, prezzo in ((10, 9.0), (20, 12.5), (30, 16.0), (50, 23.0), (100, 41.0)):
            arts.append(_art(f"PRJ-{w}W", brand, f"Proiettore LED IP65 {w}W 4000K", "ILLU", "PZ",
                             prezzo, 1, True, 0.5 * bf * (1.0 if w in (30, 50) else 0.5), 2))
        for lung, w, prezzo in ((120, 36, 21.0), (150, 50, 27.0)):
            arts.append(_art(f"PLS-{lung}-{w}W", brand, f"Plafoniera stagna LED IP65 {lung} cm {w}W 4000K",
                             "ILLU", "PZ", prezzo, 1, True, 0.4 * bf, 3))
    for k in (3000, 4000):
        arts.append(_art(f"STL-24V-5M-{k}K", "LMN", f"Striscia LED 24V 14,4W/m {k}K IP20 (rotolo 5 m)",
                         "ILLU", "CF", 18.0, 1, False, 0.4, 2))
    for w, prezzo in ((60, 16.0), (100, 22.0), (150, 29.0)):
        arts.append(_art(f"ALM-24V-{w}W", "LMN", f"Alimentatore per strisce LED 24V {w}W", "ILLU", "PZ",
                         prezzo, 1, False, 0.3, 1.5))

    # ---------------- MORSETTERIA ----------------
    for brand in ("MRT", "PRC"):
        for p, prezzo in ((2, 9.5), (3, 12.0), (5, 17.5)):
            arts.append(_art(f"MLV-{p}P-CF50", brand, f"Morsetto a leva {p} poli 4 mm² (confezione 50 pz)",
                             "MORS", "CF", prezzo, 1, True, 1.2 if p in (2, 3) else 0.6, 1.5))
    for sez, prezzo in ((2.5, 0.62), (4, 0.71), (6, 0.88), (10, 1.25)):
        arts.append(_art(f"MDN-{_fmt(sez).replace(',', '.')}", "MRT", f"Morsetto a vite su guida DIN {_fmt(sez)} mm² grigio",
                         "MORS", "PZ", prezzo, 50, False, 0.5, 20))
    for dim, prezzo in (("2.5X100", 1.2), ("3.6X200", 2.4), ("4.8X300", 4.3)):
        arts.append(_art(f"FSC-{dim}-CF100", "MRT", f"Fascette in nylon {dim.lower().replace('.', ',')} mm nere (confezione 100 pz)",
                         "MORS", "CF", prezzo, 10, False, 0.8, 3))
    for col, cnome in (("NR", "nero"), ("BL", "blu"), ("GV", "giallo-verde")):
        arts.append(_art(f"NST-19X25-{col}", "MRT", f"Nastro isolante PVC 19 mm x 25 m {cnome}",
                         "MORS", "PZ", 0.95, 10, False, 1.0 if col == "NR" else 0.4, 8))

    # un gruppo di equivalenza ha senso solo se contiene almeno due articoli
    membri: dict[str, int] = {}
    for a in arts:
        if a.gruppo:
            membri[a.gruppo] = membri.get(a.gruppo, 0) + 1
    for a in arts:
        if a.gruppo and membri[a.gruppo] < 2:
            a.gruppo = None

    codici = [a.codice for a in arts]
    assert len(codici) == len(set(codici)), "codici articolo duplicati"
    return arts
